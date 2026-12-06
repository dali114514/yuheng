# -*- coding: utf-8 -*-
"""
盯盘界面（网页 http://127.0.0.1:8767）：左边今天盯的股票（最多 10 只），右边选中那只的 1 分钟K、
「现在像什么」（形态 + 历史概率 + 理由 + 纪律五条核对）、可选的「相似的历史日子」

  行情：盘中用 moomoo 订阅的实时 1 分钟K（只读）；不在交易时段时回放 history.db 里最近一个交易日，也可以指定日期和时间回放
  形态和概率都来自 patterns.py（和早盘监测同一份代码），相似日来自 engine.py
  盯的名单存在 数据/今日/<日期>/盯盘.json；没有时用今天纪律设置的观察名单
  只读，不下单。没有弹窗。
"""
import datetime as dt
import json
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
sys.path.insert(0, str(HERE))
import c2        # noqa: E402
import ladder    # noqa: E402
import osutil    # noqa: E402
import patterns  # noqa: E402
import store     # noqa: E402
from dash_verdict import near_r, pos_label, pos_levels, preopen_strat, set_strategy, strat_opts, verdict  # noqa: E402

PORT = 8767
VERSION = int(Path(__file__).stat().st_mtime)
ET = ZoneInfo("America/New_York")
HOT = BASE / "数据" / "热数据"
REPLAY_DIR = HERE / "data" / "盯盘回放图"            # 回放时的相似日图放这里，不碰热数据
MAXN = 10

# 我们识别的形态 ≈ 交易者那张「92 个形态」图里的哪几个（只是对照名字，不代表那张图说的「高胜率」）
CHEAT = {
    "锤子线": "图里的 Pin Bar（拒绝）", "流星线": "图里的 Pin Bar（拒绝）",
    "看涨吞没": "图里的 Engulfing", "看跌吞没": "图里的 Engulfing",
    "回调后越过前高": "#89 Retest & Continuation / #82 BOS", "反弹后跌破前低": "#89 Retest & Continuation / #82 BOS",
    "大阳线": "#48 Displacement", "大阴线": "#48 Displacement",
    "内包线向上突破": "图里的 Inside Bar / #25 Inside Range", "内包线向下突破": "图里的 Inside Bar / #25 Inside Range",
    "三连阳": "#73 Stepping Highs", "三连阴": "#74 Stepping Lows",
    "十字星（涨后）": "Doji（图里没有单列）", "十字星（跌后）": "Doji（图里没有单列）",
    "双顶跌破颈线": "#59 Double Top", "双底升破颈线": "#60 Double Bottom",
    "震荡向上突破": "#19 Compression / #69 Rectangle", "震荡向下突破": "#19 Compression / #69 Rectangle",
    "向上假突破": "#13 Fakeout / #40 SFP / #39 Liquidity Sweep", "向下假突破": "#13 Fakeout / #40 SFP / #39 Liquidity Sweep",
}


cfg_all = osutil.load_cfg
et_now = osutil.et_now


def market_open(n=None):
    n = n or et_now()
    return osutil.market_open(n, end_min=osutil.market_close_min(n.date()) + 2)


# ================================================================ 名单
def watch_file(day):
    import today
    return today.folder(day) / "盯盘.json"


def get_watch(day):
    p = watch_file(day)
    try:
        lst = json.loads(p.read_text(encoding="utf-8")).get("代码") or []
    except Exception:
        lst = []
    if not lst:
        import today
        lst = today.watch_codes(day) or []
    return [c for c in lst if c][:MAXN]


def set_watch(day, codes):
    out = []
    for c in codes:
        c = str(c).strip().upper().lstrip("$")
        if c and len(c) <= 10 and all(ch.isalnum() or ch == "." for ch in c) and c not in out:
            out.append(c)
    out = out[:MAXN]
    p = watch_file(day)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"代码": out, "更新": et_now().strftime("%H:%M")}, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


# ================================================================ 行情
class Live:
    """盘中：moomoo 订阅 1 分钟K（只读）。每只 8 秒内重复请求用缓存。"""

    def __init__(self):
        self.feed, self.codes, self.cache, self.lock = None, set(), {}, threading.Lock()

    def close(self):
        with self.lock:
            if self.feed is not None:
                self.feed.close()
            self.feed, self.codes, self.cache = None, set(), {}

    def bars(self, code):
        with self.lock:
            hit = self.cache.get(code)
            if hit and time.time() - hit[0] < 8:
                return hit[1]
            if self.feed is None or not self.feed.ok:
                import c2watch
                want = set(self.codes) | {code, "QQQ"}
                if self.feed is not None:
                    self.feed.close()
                self.feed = c2watch.Feed(cfg_all(), sorted(want))
                self.codes = want if self.feed.ok else set()
            elif code not in self.codes:
                try:
                    ret, _ = self.feed.mm.ctx.subscribe(["US." + code], [self.feed.mm.ft.SubType.K_1M], subscribe_push=False)
                except Exception:
                    self.feed.close()
                    self.feed, self.codes = None, set()
                    return None
                if ret == self.feed.mm.ft.RET_OK:
                    self.codes.add(code)
            if not self.feed.ok:
                return None
            try:
                b = self.feed.bars(code, et_now())
            except Exception:
                self.feed.close()
                self.feed, self.codes = None, set()
                return None
            self.cache[code] = (time.time(), b)
            return b


LIVE = Live()


def _hist_day(code, day):
    import history
    b = history.load(code, "1m", start=f"{day} 09:30:00", end=f"{day} 16:00:00")
    return c2.session(b)


def last_hist_day():
    p = store.HISTORY
    if not p.exists():
        return None
    con = osutil.db_ro(p)
    try:
        r = con.execute("SELECT substr(ts,1,10) d FROM bars_1m WHERE code='QQQ' AND (ts LIKE '% 15:59:00' OR ts LIKE '% 12:59:00') ORDER BY ts DESC LIMIT 1").fetchone()
    finally:
        con.close()
    return r[0] if r else None


def mode_of(q):
    """返回 (day 字符串, 截止时间 'HH:MM' 或 None, 说明)。"""
    d, t = (q.get("date") or [""])[0], (q.get("time") or [""])[0]
    if d:
        return d, (t or None), f"回放 {d}" + (f" 到 {t}" if t else "")
    if market_open():
        return str(et_now().date()), None, "实时"
    ld = last_hist_day()
    import today
    return ld, (t or None), (f"现在不在交易时段，K 线是最近一个交易日 {ld}" + (f" 到 {t}" if t else "")
                             + f"；纪律和名单是今天（{today.session_day()}）的")


def get_bars(code, day, cut, live):
    b = LIVE.bars(code) if live else _hist_day(code, day)
    if b is None or not len(b):
        return None
    if cut:
        h, m = map(int, cut.split(":"))
        b = b[b.index <= pd.Timestamp(day) + pd.Timedelta(minutes=h * 60 + m)]
    return b


_REF = {}


def refs(code, day):
    """前一天 ATR、昨收、昨高、昨低（每天每只算一次）。"""
    k = (code, day)
    if k not in _REF:
        import history
        d1 = history.load(code, "1d", end=f"{day} 00:00:00")
        d1 = d1[d1.index.normalize() < pd.Timestamp(day)]
        last = d1.iloc[-1] if len(d1) else None
        _REF[k] = dict(atr=c2.daily_atr(code, day), pc=float(last.close) if last is not None else None,
                       ph=float(last.high) if last is not None else None, pl=float(last.low) if last is not None else None)
    return _REF[k]


def plan_day(q, day):
    """开盘前自动回放昨天时，纪律和名单用今天的（交易者要看今天的计划）；手动选了回放日期就用那天的。"""
    if not (q.get("date") or [""])[0] and not market_open():
        import today
        return str(today.session_day())
    return day


def plan_for(day):
    import today
    try:
        p = today.load_plan(dt.date.fromisoformat(day)) or {}
    except Exception:
        p = {}
    return p, {w["代码"]: w for w in p.get("观察名单") or []}


# ================================================================ 分析
def analyze(code, b, day, qb, plan, items, recent=15):
    """最近 recent 根K里出现的形态（每根都只用它自己之前的K线），加上现在的状态。"""
    r = refs(code, day)
    a = r["atr"]
    if b is None or not len(b) or not a:
        return dict(err="数据不足（没有 K 线或日线 ATR）")
    it = items.get(code)
    pdir = (it or {}).get("方向") if plan else "双向"
    st = c2.scan(b, a, cfg=cfg_all(), prev_close=r["pc"])
    c1 = (1 if st.get("dir") == "多" else -1) if st["phase"] in ("C1", "回踩中", "入场", "过时") else None
    events, box = [], None
    n = len(b)
    for j in range(max(6, n - recent), n + 1):
        res = patterns.live(code, b.iloc[:j], a, qb[qb.index <= b.index[j - 1]] if qb is not None else None,
                            it, pdir, c1, (r["ph"], r["pl"]), cfg_all())
        for e in res["events"]:
            e["ago"] = n - j
            e["cheat"] = CHEAT.get(e["name"], "")
            e["card"] = card(e["frame"], e["name"])
            if not plan:
                e["checks"] = e["checks"] + ["（今天的纪律设置还没定，没核对名单和方向）"]
            events.append(e)
        if j == n:
            box = res.get("box")
    events.reverse()                                  # 新的在前
    h, l, c, v = (b[x].values.astype(float) for x in ("high", "low", "close", "volume"))
    vw = patterns.vwap(h, l, c, v)
    px = float(c[-1])
    lines = []
    if box:
        lines.append(f"震荡中：{box[2]} 根挤在 {box[1]:.2f}–{box[0]:.2f}（高 ${box[0] - box[1]:.2f}）。区间里不做，等收盘站出去、下一根不收回。")
    lines.append(f"C1/C2：{st['phase']}{(' · ' + st['dir']) if st.get('dir') else ''}　{(st.get('reasons') or [''])[0]}")
    lines.append(f"现价 {px:.2f}，VWAP {vw[-1]:.2f}（{'上方' if px > vw[-1] else '下方'} {abs(px - vw[-1]) / a:.2f} 倍 ATR）")
    if it:
        lines.append(f"今天的计划：{it.get('方向')}，入场「{it.get('入场') or ''}」，认错价 {it.get('认错价')}")
    elif plan:
        lines.append("不在今天的观察名单里：按纪律只看不做")
    lad = ladder.rows(b, a)
    summ = ""                                     # 由 detail() 填成结论卡的那句话
    return dict(c2_reason=(st.get("reasons") or [""])[0], ladder=lad, summary=summ, events=events, lines=lines, box=box, c2=dict(phase=st["phase"], dir=st.get("dir"), entry=st.get("entry"),
                                                             stop=st.get("stop"), target=st.get("target"), trig_t=st.get("trig_t"), trig_idx=st.get("trig_idx")),
                vwap=[round(float(x), 4) for x in vw], atr=a, refs=r, plan_item=it)


def card(frame, name):
    stt = patterns.load_stats()
    if not stt:
        return None
    F = stt["frames"].get(frame) or {}
    cd = (F.get("cards") or {}).get(name)
    if not cd:
        return None
    rows = []
    for cx in patterns.CTX:
        c = cd["ctx"].get(cx) or {}
        if c.get("n"):
            rows.append(dict(ctx=cx, n=c["n"], win=c["win"], base=c["base_win"], mean=c["mean"], base_mean=c["base_mean"],
                             R=(c.get("R") or {}).get("mean")))
    return dict(why=cd["why"], verdict=cd["verdict"], hz=F["hz"][1], rows=rows)


def levels(code, day, it, r, b):
    out = []
    if r.get("ph"):
        out.append(dict(p=r["ph"], name="昨高"))
    if r.get("pl"):
        out.append(dict(p=r["pl"], name="昨低"))
    if b is not None and len(b):
        out.append(dict(p=float(b.open.iloc[0]), name="开盘价"))
    for x in (it or {}).get("关键价位") or []:
        try:
            out.append(dict(p=float(x["价格"]), name=x.get("说明") or "关键价位"))
        except Exception:
            pass
    if it and it.get("认错价"):
        out.append(dict(p=float(it["认错价"]), name="认错价"))
    try:
        txt = (patterns.BASE / "数据" / "今日" / day / "期权墙.md").read_text(encoding="utf-8")
        for line in txt.splitlines():
            if line.startswith(f"| {code} |"):
                cells = [x.strip() for x in line.strip("|").split("|")]
                for k, nm in ((2, "看涨墙"), (3, "看跌墙")):
                    try:
                        out.append(dict(p=float(cells[k]), name=nm))
                    except Exception:
                        pass
    except Exception:
        pass
    return out


def detail(code, q):
    day, cut, note = mode_of(q)
    live = note == "实时"
    b = get_bars(code, day, cut, live)
    qb = get_bars("QQQ", day, cut, live)
    plan, items = plan_for(plan_day(q, day))
    if b is None or not len(b):
        return dict(code=code, note=note, err=f"读不到 {code} {day} 的 1 分钟K" + ("（代码不对，或 OpenD 没连上）" if live else "（代码不对，或历史库里没有这一天）"))
    an = analyze(code, b, day, qb, plan, items)
    if an.get("err"):
        return dict(code=code, note=note, err=an["err"])
    px = float(b.close.iloc[-1])
    opt = options_of(code, px, ttl=120) if live else None          # 点开的这只 2 分钟刷新一次（今日成交量在变）
    flow = flow_of(code) if live else None
    guard = guard_state(day) if live else None
    pday = plan_day(q, day)
    strat = preopen_strat(code, pday, items) if str(pday) != str(day) else strat_eval(code, b, qb, day, plan, items, live)
    vd = verdict(code, b, an, qb, plan, items, live, opt, flow, guard, strat)
    an["summary"] = f"{vd['label']}：{vd['reason']}"            # 「合起来」和结论卡说同一句话
    lv = levels(code, day, an["plan_item"], an["refs"], b)
    if opt:
        lv = [x for x in lv if "墙" not in x["name"]] + [dict(p=opt[k], name=n) for k, n in (("call_wall", "看涨墙"), ("put_wall", "看跌墙")) if opt.get(k)]
    bars = [[f"{t:%H:%M}", round(float(r.open), 4), round(float(r.high), 4), round(float(r.low), 4), round(float(r.close), 4),
             float(r.volume)] for t, r in b.iterrows()]
    # 今天出现过的全部形态（K 线上标记用）：整段一次识别，每根都只用它之前的K线
    o, h, l, c = (b[x].values.astype(float) for x in ("open", "high", "low", "close"))
    marks = []
    for nm, arr in patterns.detect(o, h, l, c).items():
        for i in np.where(arr)[0]:
            if i >= 5:
                marks.append(dict(i=int(i), name=nm, dir=patterns.CARDS[nm][0]))
    for (j, nm, d, bh, bl, L) in patterns.range_events(h, l, c, an["atr"], patterns.settings(cfg_all())):
        marks.append(dict(i=int(j), name=nm, dir=d, box=[float(bh), float(bl), int(j - 1 - L), int(j - 1)]))
    return dict(code=code, day=day, note=note, t=bars[-1][0], bars=bars, vwap=an["vwap"], atr=an["atr"],
                levels=lv, marks=marks, box=an["box"],
                lines=an["lines"], events=an["events"], ladder=an["ladder"], summary=an["summary"], verdict=vd, opt=opt, flow=flow, guard=guard, c2=an["c2"], plan_locked=(plan or {}).get("状态"),
                strat=strat, strat_opts=strat_opts(code, pday) if strat is not None else None, scorecard=card_info(code, str(pday)),
                pos_scheme=((plan or {}).get("仓位") or {}).get("方案"), in_plan=code in items)


# ================================================================ 持仓（期权盯盘）：买了什么就放最前面，快到止损 / 止盈整块标黄

def positions_now(live):
    """moomoo 实时持仓（roll.snapshot：只读）。不在交易时段 / 回放时没有。返回 [持仓 dict]。"""
    if not live:
        return []
    try:
        import roll
        s = roll.snapshot(LIVE.bars)
        return s.get("positions") or [] if s.get("ok") else []
    except Exception:
        return []


def overview(q):
    day, cut, note = mode_of(q)
    live = note == "实时"
    plan, items = plan_for(plan_day(q, day))
    import today
    codes = get_watch(today.session_day())
    qb = get_bars("QQQ", day, cut, live)
    rows = []
    pos = positions_now(live)
    held = []                                       # 买了的放最前面（QQQ 仍在第一行当参照）
    for p in pos:
        u = str(p.get("und") or "").upper()
        if u and u not in held:
            held.append(u)
    order = ["QQQ"] + [x for x in held if x != "QQQ"] + [x for x in codes if x != "QQQ" and x not in held]
    near = near_r()
    for code in order:
        try:
            b = get_bars(code, day, cut, live)
            r = refs(code, day)
            if b is None or not len(b):
                rows.append(dict(code=code, err="没有数据"))
                continue
            h, l, c, v = (b[x].values.astype(float) for x in ("high", "low", "close", "volume"))
            vw = patterns.vwap(h, l, c, v)
            px = float(c[-1])
            pday = plan_day(q, day)
            strat = (preopen_strat(code, pday, items) if str(pday) != str(day) else strat_eval(code, b, qb, day, plan, items, live)) if items.get(code) else None
            row = dict(code=code, last=px, chg=(px / r["pc"] - 1) * 100 if r.get("pc") else None,
                       side=1 if px > vw[-1] else -1, dist=(px - vw[-1]) / r["atr"] if r.get("atr") else None,
                       spark=[round(float(x), 3) for x in c[-60:]], plan=(items.get(code) or {}).get("方向"))
            if code != "QQQ" and r.get("atr"):
                box = patterns.current_box(h, l, r["atr"], patterns.settings(cfg_all())) if len(b) >= 6 else None
                st = c2.scan(b, r["atr"], cfg=cfg_all(), prev_close=r["pc"])
                lite = dict(atr=r["atr"], refs=r, vwap=vw, box=box, c2_reason=(st.get("reasons") or [""])[0],
                            c2=dict(phase=st["phase"], dir=st.get("dir"), entry=st.get("entry"), stop=st.get("stop"), target=st.get("target"),
                                    trig_t=st.get("trig_t"), trig_idx=st.get("trig_idx")))
                vd = verdict(code, b, lite, qb, plan, items, live, options_of(code, px, refresh=False) if live else None,
                             flow_of(code, fetch=False) if live else None, guard_state(day) if live else None, strat)
                row["vd"] = dict(label=vd["label"], tone=vd["tone"], reason=vd["reason"])
            mine = [p for p in pos if str(p.get("und") or "").upper() == code]
            if mine:
                row["pos"] = []
                for p in mine:
                    lv = pos_levels(p, strat, px, near)
                    row["pos"].append(dict(label=pos_label(p), dir=p.get("dir"), qty=p.get("qty"), cost=p.get("cost"), now=p.get("now"),
                                           pl=p.get("pl"), R=p.get("R"), state=p.get("state"), **lv))
                row["held"] = True
                row["near"] = next((k for k in ("stop_hit", "stop", "tgt_hit", "tgt") if any(x["near"] == k for x in row["pos"])), None)
                row["in_watch"] = code in codes or code == "QQQ"
            rows.append(row)
        except Exception as e:
            rows.append(dict(code=code, err=f"{type(e).__name__}"))
    return dict(day=day, note=note, t=f"{et_now():%H:%M}", rows=rows, watch=codes, max=MAXN, near_r=near,
                n_pos=len(pos),
                share=dict(on=share_on(), url=ts_url() if share_on() else None),
                plan=dict(状态=plan.get("状态"), 偏向=plan.get("偏向"), 一句话=plan.get("一句话")) if plan else None)


def similar(code, q):
    import engine
    day, cut, note = mode_of(q)
    if note == "实时":
        text, res = engine.judge(code, cfg=cfg_all())
    else:
        text, res = engine.judge(code, date=day, time_=cut or "16:00", cfg=cfg_all(), log_call=False, out_dir=REPLAY_DIR)
    if res is None:
        return dict(err=str(text))
    L, S = res["long"], res["short"]
    return dict(verdict=res["verdict"], n=res["N"], png=Path(res.get("png") or "").name, src="" if note == "实时" else "r",
                long=dict(mean=L["mean"], lo=L["lo"], hi=L["hi"], base=L["base"], win=L["win"], win_base=L["win_base"]),
                short=dict(mean=S["mean"], lo=S["lo"], hi=S["hi"], base=S["base"], win=S["win"], win_base=S["win_base"]))


# ================================================================ 实时期权（gamma / delta）和资金流向
OPT, FLOW, OLOCK = {}, {}, threading.Lock()


def _mm():
    """盘中用盯盘自己的 moomoo 连接（和 K 线共用）。"""
    if LIVE.feed is None or not LIVE.feed.ok:
        LIVE.bars("QQQ")
    return LIVE.feed.mm if LIVE.feed is not None and LIVE.feed.ok else None


def options_of(code, spot, refresh=True, ttl=300):
    """期权墙 + 净 gamma + delta 对比：期权链一天抓一次，快照每 5 分钟刷新（gamma、delta 是 moomoo 实时算的；未平仓量是昨天收盘的）。"""
    import flows
    day = str(et_now().date())
    with OLOCK:
        x = OPT.get(code) or {}
        if x.get("day") != day:
            x = dict(day=day)
        if not refresh or (x.get("t") and time.time() - x["t"] < ttl):
            return x.get("w")
        mm = _mm()
        if mm is None:
            return x.get("w")
        try:
            if not x.get("chain"):
                x["chain"] = flows.option_chain(mm, code, spot)
            if x.get("chain"):
                w = flows.walls_from(mm, x["chain"][0], spot)
                if w:
                    w["exps"], w["at"] = x["chain"][1], et_now().strftime("%H:%M")
                    x["w"] = w
        except Exception:
            pass
        x["t"] = time.time()
        OPT[code] = x
        return x.get("w")


def flow_of(code, fetch=True):
    """资金流向：先用热数据每分钟存的（data/.flow_status.json），没有才自己查（只查点开的那只，避免两边重复调用接口碰到频率上限）。"""
    import flows
    try:
        h = json.loads((HERE / "data" / ".flow_status.json").read_text(encoding="utf-8"))
        if time.time() - h.get("t", 0) < 150 and code in (h.get("codes") or {}):
            return h["codes"][code]
    except Exception:
        pass
    if not fetch:
        return None
    x = FLOW.get(code)
    if x and time.time() - x[0] < 60:
        return x[1]
    mm = _mm()
    v = flows.capital(mm, code) if mm is not None else None
    FLOW[code] = (time.time(), v)
    return v


def warm(codes_fn):
    """盘中后台每 5 分钟把名单里每只的期权数据刷新一遍（界面打开时就不用等）。收盘后自动关掉行情连接。"""
    while True:
        try:
            if market_open():
                for c in codes_fn():
                    b = LIVE.bars(c)
                    if b is not None and len(b):
                        options_of(c, float(b.close.iloc[-1]))
                    time.sleep(2)
            elif LIVE.feed is not None:
                with OLOCK:
                    LIVE.close()
        except Exception:
            pass
        time.sleep(60)


def guard_state(day):
    try:
        g = json.loads((HERE / "data" / ".guard_status.json").read_text(encoding="utf-8"))
        return g if g.get("day") == day else None
    except Exception:
        return None


def strat_eval(code, b, qb, day, plan, items, live=False):
    it = items.get(code)
    if not it:
        return None
    try:
        import stratlive
        dd = dt.date.fromisoformat(str(day))
        lim = (plan or {}).get("限制") or {}
        mm = None
        if live:
            try:
                mm = _mm()
            except Exception:
                mm = None
        return stratlive.evaluate(code, b, qb, stratlive.prev_row(code, dd, mm), it, dd, (plan or {}).get("仓位"),
                                  int(lim.get("每笔最多张数") or 4))
    except Exception as e:
        return dict(err=f"{type(e).__name__}: {e}", trades=[], choices={})


# ================================================================ 打分记录卡（scorecard.py）：进场前记一张，40 天后再定分值
def card_info(code, day):
    import scorecard
    t = scorecard.load_tags(day)
    return dict(tag=((t or {}).get("个股") or {}).get(code), tag_time=(t or {}).get("标记时间"), day=day,
                cards=[c for c in scorecard.load_cards(day) if c.get("代码") == code][-6:], live=market_open(),
                news=scorecard.MANUAL_NEWS, data=scorecard.MANUAL_DATA)


def scorecard_add(d):
    """盯盘界面「记一张」（只限本机、只在盘中）：你填的 + 程序在这一刻自动算的客观项。"""
    import scorecard
    if not market_open():
        raise ValueError("只在盘中（9:30–16:00）记：卡要留下单那一刻的情况")
    day = str(et_now().date())
    code = str(d.get("代码") or "").upper()
    if not code:
        raise ValueError("没有股票代码")
    b = get_bars(code, day, None, True)
    qb = get_bars("QQQ", day, None, True)
    plan, items = plan_for(day)
    r = refs(code, day)
    auto = scorecard.auto_items(code, day, b, qb, plan, items, r["atr"], r["pc"])
    return dict(ok=True, card=scorecard.add_card(day, code, d, auto))


# ================================================================ 共享（只对 Tailscale）
import ipaddress  # noqa: E402

TS_NETS = [ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48")]


def share_on():
    return bool((cfg_all().get("盯盘界面") or {}).get("共享给Tailscale"))


def allowed(ip):
    """本机永远可以；开了共享时，Tailscale 地址也可以。局域网其他设备、公网一律不行。"""
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
    except Exception:
        return False
    if a.is_loopback:
        return True
    return share_on() and any(a in n for n in TS_NETS)


_TS = {}


def ts_url():
    if time.time() - _TS.get("t", 0) < 300:
        return _TS.get("url")
    url = None
    try:                                   # 直接看网卡上有没有 Tailscale 的 100.x 地址（命令行工具有时读不到 App 的状态）
        import osutil
        ips = [x for x in osutil.local_ipv4() if x.startswith("100.") and ipaddress.ip_address(x) in TS_NETS[0]]
        url = f"http://{ips[0]}:{PORT}/" if ips else None
    except Exception:
        url = None
    _TS.update(t=time.time(), url=url)
    return url


def _host_ok(host_hdr):
    """防 DNS 重绑定：只认本机地址；开了共享时，再认 Tailscale IP 和 .ts.net 机器名。"""
    if not host_hdr or any(ch in host_hdr for ch in ("@", "/", "\\", " ", "\t", "\r", "\n")):
        return False
    try:
        from urllib.parse import urlsplit
        h = (urlsplit("//" + host_hdr).hostname or "").lower()
    except Exception:
        return False
    if h in ("127.0.0.1", "localhost", "::1"):
        return True
    if not share_on():
        return False
    if h.endswith(".ts.net"):
        return True
    try:
        a = ipaddress.ip_address(h.split("%")[0])
        return any(a in n for n in TS_NETS)
    except Exception:
        return False


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _ok(self):
        if allowed(self.client_address[0]) and _host_ok(self.headers.get("Host")):
            return True
        self._send(403, {"error": "只对本机和 Tailscale 共享的设备开放"})
        return False

    def _local(self):
        try:
            return ipaddress.ip_address(self.client_address[0].split("%")[0]).is_loopback
        except Exception:
            return False

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        b = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, default=lambda x: None if x != x else str(x)).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if not self._ok():
            return
        try:
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if u.path in ("/", "/index.html"):
                import version
                self._send(200, version.page(HERE / "dash.html"), "text/html; charset=utf-8")
            elif u.path in ("/cyber.js", "/yuheng.css"):
                self._send(200, (HERE / u.path[1:]).read_bytes(),
                           "text/css; charset=utf-8" if u.path.endswith(".css") else "application/javascript; charset=utf-8")
            elif u.path.startswith("/brand/"):          # 玉衡标志素材（只认 brand 目录下的文件名）
                name = u.path.removeprefix("/brand/")
                brand = (HERE / "brand").resolve()
                f = (brand / name).resolve()
                if "/" in name or "\\" in name or ".." in name or f.parent != brand or not f.is_file():
                    return self._send(404, {"error": "not found"})
                self._send(200, f.read_bytes(), "image/png" if name.endswith(".png") else "image/x-icon")
            elif u.path == "/api/version":
                self._send(200, dict(version=VERSION))
            elif u.path == "/api/list":
                self._send(200, overview(q))
            elif u.path == "/api/detail":
                res = detail((q.get("code") or ["QQQ"])[0].upper(), q)
                res["can_edit"] = self._local()
                self._send(200, res)
            elif u.path == "/api/pos":
                import roll
                self._send(200, roll.snapshot(LIVE.bars if market_open() else None))
            elif u.path == "/api/similar":
                self._send(200, similar((q.get("code") or ["QQQ"])[0].upper(), q))
            elif u.path == "/png":
                f = Path((q.get("f") or [""])[0]).name
                p = (REPLAY_DIR if (q.get("src") or [""])[0] == "r" else HOT) / f
                if f.endswith(".png") and p.exists():
                    self._send(200, p.read_bytes(), "image/png")
                else:
                    self._send(404, {"error": "not found"})
            else:
                self._send(404, {"error": "not found"})
        except Exception as e:
            print(traceback.format_exc(), flush=True)
            self._send(500, {"error": f"{type(e).__name__}: {e}"})

    def do_POST(self):
        if not self._ok():
            return
        o = self.headers.get("Origin")
        if o is not None and o != f"http://{self.headers.get('Host')}":       # 只接受本页面自己发的修改
            return self._send(403, {"error": "forbidden"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            d = json.loads(self.rfile.read(n) or b"{}")
            if self.path == "/api/strategy":                 # 改选定策略：只限本机（共享给同事的设备不能改纪律）
                if not self._local():
                    return self._send(403, {"error": "只能在本机改策略"})
                try:
                    return self._send(200, set_strategy(d))
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
            if self.path == "/api/scorecard":                # 打分卡：只限本机
                if not self._local():
                    return self._send(403, {"error": "只能在本机记打分卡"})
                try:
                    return self._send(200, scorecard_add(d))
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
            if self.path == "/api/watch":
                if not self._local():
                    return self._send(403, {"error": "只能在本机改观察名单"})
                import today
                return self._send(200, {"watch": set_watch(today.session_day(), d.get("codes") or [])})
            self._send(404, {"error": "not found"})
        except Exception as e:
            self._send(500, {"error": f"{type(e).__name__}: {e}"})


def main(open_browser=False):
    import today
    threading.Thread(target=warm, args=(lambda: get_watch(today.session_day()),), daemon=True).start()
    host = "0.0.0.0" if share_on() else "127.0.0.1"         # 开了共享才对外监听；每个请求还会再查一次来源
    srv = ThreadingHTTPServer((host, PORT), H)
    url = f"http://127.0.0.1:{PORT}/"
    print(f"盯盘界面：{url}", flush=True)
    if open_browser:
        import webbrowser
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    srv.serve_forever()


if __name__ == "__main__":
    main("--open" in sys.argv)
