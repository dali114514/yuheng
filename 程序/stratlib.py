"""玉衡 · 策略库 + 行情分类 + 止损实验（控制台「策略库」页的数据来源）。

从玉衡（yuheng 仓库的 optbot/library.py）搬过来，原来只算 SPY / QQQ，这里改成算 history.db 里
全部有足够日线的自选股。

做的事：
  1. 行情分类：每天收盘后，把每只股票归到 7 种行情之一（只用当天及以前的数据），外加若干标签。
  2. 策略库：34 条规则，全部写成同一种格式：收盘出信号，下一个交易日开盘成交。
     每条都在每只股票的日线上回测，给出：年化、回撤、在场时间、样本内外、随机入场分位、
     以及「在每一种行情里」的表现。
  3. 今日状态：每条策略现在是持有、空仓，还是今天收盘刚触发、明天开盘执行。
  4. 止损实验：同一个入场（趋势突破 / 低吸），换 13 种止损，看各自的代价。
  5. 全部自选股汇总：每条策略在多少只股票上跑赢持有（全期 / 样本内 / 样本外）、今天哪些股票触发了信号。

只读 history.db（不写），结果写到 程序/data/策略库/。只做研究和展示，不下单。

用法：
  arch -arm64 程序/.venv/bin/python 程序/stratlib.py            # 全部股票重算（几分钟）
  arch -arm64 程序/.venv/bin/python 程序/stratlib.py NVDA AMD   # 只重算这几只（汇总也会更新）
  加 --no-vix 不联网更新 VIX（用本地缓存）
"""
from __future__ import annotations

import datetime as dt
import json
import math
import random
import statistics as st
import sys
from pathlib import Path

from stratlib_rules import Bars, FAMILIES, START, STRATEGIES, machine, roll_max, trailing_pct  # noqa: E402
import store  # noqa: E402

HERE = Path(__file__).resolve().parent
DB = store.HISTORY
OUT_DIR = HERE / "data" / "策略库"
VIX_FILE = HERE / "data" / "vix_daily.json"
COST = 0.0003          # 单边成本（个股价差比 ETF 大，按 0.03% 算）；来回 0.06%
SPLIT = "2022-01-01"   # 样本内 / 样本外分界
MIN_BARS = 520         # 少于这么多根日线（约两年）的股票不算：热身 260 根后剩下的太少


# ================================================================ 行情分类

REGIMES = [
    {"id": "up_strong", "name": "强势上涨", "desc": "ADX ≥ 25（趋势强）、+DI > −DI、收盘在 50 日线上方。单边上攻，回调浅。"},
    {"id": "up_mild", "name": "温和上涨", "desc": "收盘在 50 日、200 日线上方，50 日线向上，ADX 18–25。慢牛、边涨边震。"},
    {"id": "range_narrow", "name": "窄幅震荡", "desc": "没有明确趋势，布林带宽处在过去一年的低 35%。波动小、来回磨。"},
    {"id": "range_wide", "name": "宽幅震荡", "desc": "没有明确趋势，但布林带宽处在过去一年的高 65%。大起大落、方向反复。"},
    {"id": "down_mild", "name": "温和下跌", "desc": "收盘在 50 日线下方、50 日线向下，ADX 不到 25。阴跌、反弹无力。"},
    {"id": "down_strong", "name": "强势下跌", "desc": "ADX ≥ 25、−DI > +DI、收盘在 50 日线下方。单边下杀。"},
    {"id": "panic", "name": "恐慌急跌", "desc": "VIX ≥ 30，或离 60 日高点跌超 10% 且波动率处在一年内最高 10%。"},
]
RID = [r["id"] for r in REGIMES]

TAGS = {
    "squeeze": "波动收缩（布林带宽一年内最低 10%，常在大行情之前）",
    "overbought": "超买（RSI14 ≥ 70）",
    "oversold": "超卖（RSI14 ≤ 30）",
    "high_vol": "高波动（VIX ≥ 25）",
    "below_200": "跌破 200 日线（长期趋势转弱）",
    "new_high": "创一年新高",
}


def classify(b: Bars):
    up, mid, lo = b.boll(20, 2.0)
    bw = [None if mid[i] is None else (up[i] - lo[i]) / mid[i] for i in range(b.n)]
    bwp = trailing_pct(bw)
    a14 = b.atr(14)
    atrp = trailing_pct([a14[i] / b.c[i] for i in range(b.n)])
    ad, pdi, mdi = b.adx()
    s50, s200, r14 = b.sma(50), b.sma(200), b.rsi(14)
    hi60, hi252 = roll_max(b.c, 60), roll_max(b.c, 252)
    out = []
    for i in range(b.n):
        if s200[i] is None or bwp[i] is None or atrp[i] is None:
            out.append(None)
            continue
        vix = b.vix[i]
        dd60 = b.c[i] / hi60[i] - 1
        slope = s50[i] - s50[i - 10]
        if (vix is not None and vix >= 30) or (dd60 <= -0.10 and atrp[i] >= 0.9):
            r = "panic"
        elif ad[i] >= 25 and pdi[i] > mdi[i] and b.c[i] > s50[i]:
            r = "up_strong"
        elif ad[i] >= 25 and mdi[i] > pdi[i] and b.c[i] < s50[i]:
            r = "down_strong"
        elif ad[i] >= 18 and b.c[i] > s50[i] and slope > 0 and b.c[i] > s200[i]:
            r = "up_mild"
        elif ad[i] >= 18 and b.c[i] < s50[i] and slope < 0:
            r = "down_mild"
        else:
            r = "range_narrow" if bwp[i] <= 0.35 else "range_wide"
        tags = []
        if bwp[i] <= 0.10:
            tags.append("squeeze")
        if r14[i] is not None and r14[i] >= 70:
            tags.append("overbought")
        if r14[i] is not None and r14[i] <= 30:
            tags.append("oversold")
        if vix is not None and vix >= 25:
            tags.append("high_vol")
        if b.c[i] < s200[i]:
            tags.append("below_200")
        if b.c[i] >= hi252[i]:
            tags.append("new_high")
        out.append({"r": r, "tags": tags, "adx": round(ad[i], 1), "bw_pct": round(bwp[i], 2),
                    "atr_pct": round(atrp[i], 2), "vix": vix, "rsi": round(r14[i], 1),
                    "vs50": round(b.c[i] / s50[i] - 1, 4), "vs200": round(b.c[i] / s200[i] - 1, 4),
                    "dd60": round(dd60, 4)})
    return out


# ================================================================ 评估

def daily_returns(b: Bars, trades, pos_open=None):
    """把交易摊成每天的收益和持仓方向。最后一笔未平仓按最新收盘盯市。"""
    n = b.n
    dr, side = [0.0] * n, [0] * n
    allt = list(trades)
    if pos_open:
        allt.append({"side": pos_open["side"], "e": pos_open["e"], "entry": pos_open["entry"],
                     "x": n - 1, "exit": b.c[n - 1], "open": True})
    for t in allt:
        s, e, x = t["side"], t["e"], t["x"]
        if e >= n:
            continue
        for j in range(e, x + 1):
            if j == e and j == x:
                r = t["exit"] / t["entry"] - 1
            elif j == e:
                r = b.c[j] / t["entry"] - 1
            elif j == x:
                r = t["exit"] / b.c[j - 1] - 1
            else:
                r = b.c[j] / b.c[j - 1] - 1
            dr[j] += s * r
            if j < x or t.get("open"):
                side[j] = s
        dr[e] -= COST
        if not t.get("open"):
            dr[x] -= COST
    return dr, side, allt


def perf(dr, i0, i1):
    eq = peak = 1.0
    mdd = 0.0
    for j in range(i0, i1 + 1):
        eq *= 1 + dr[j]
        peak = max(peak, eq)
        mdd = min(mdd, eq / peak - 1)
    yrs = (i1 - i0 + 1) / 252
    return eq, (eq ** (1 / yrs) - 1 if eq > 0 else -1.0), mdd


def random_pctile(b: Bars, allt, i0, i1, real_mult, draws=300, seed=11):
    if not allt:
        return None
    rng = random.Random(seed)
    lens = [max(1, t["x"] - t["e"]) for t in allt]
    sides = [t["side"] for t in allt]
    free = (i1 - i0) - sum(lens)
    if free <= 0:
        return None
    sims = []
    for _ in range(draws):
        cuts = sorted(rng.randint(0, free) for _ in lens)
        order = list(zip(lens, sides))
        rng.shuffle(order)
        eq, cur, last = 1.0, i0, 0
        for cut, (L, s) in zip(cuts, order):
            cur += cut - last
            last = cut
            e, x = min(cur + 1, i1), min(cur + 1 + L, i1)
            eq *= 1 + s * (b.o[x] / b.o[e] - 1) - 2 * COST
            cur += L
        sims.append(eq)
    return round(sum(v < real_mult for v in sims) / len(sims), 3)


def regime_perf(dr, side, reg, i0, i1):
    """每种行情里：策略的年化（按这些天整体算，含空仓的 0 收益）、在场比例、天数。行情用前一天收盘时的分类。"""
    acc = {r: [0.0, 0, 0] for r in RID}
    for j in range(max(i0, 1), i1 + 1):
        g = reg[j - 1]
        if not g:
            continue
        a = acc[g["r"]]
        a[0] += math.log(max(1e-9, 1 + dr[j]))
        a[1] += 1
        a[2] += 1 if side[j] else 0
    return {r: {"ann": round(math.exp(v[0] / v[1] * 252) - 1, 4) if v[1] else None,
                "days": v[1], "in": round(v[2] / v[1], 3) if v[1] else None} for r, v in acc.items()}


def evaluate(b: Bars, reg, trades, pos, i0, i1, split_i, with_random=True):
    dr, side, allt = daily_returns(b, trades, pos)
    mult, cagr, mdd = perf(dr, i0, i1)
    # 新股（回测起点已经在分界之后）没有样本内；任何一段不到半年就不算
    cin = perf(dr, i0, split_i - 1)[1] if split_i - i0 >= 126 else None
    so = max(split_i, i0)
    _, cout, mout = perf(dr, so, i1) if i1 - so >= 126 else (None, None, None)
    rets = [t["side"] * (t["exit"] / t["entry"] - 1) - 2 * COST for t in allt if not t.get("open")]
    in_days = sum(1 for j in range(i0, i1 + 1) if side[j])
    return {
        "n": len(allt), "per_year": round(len(allt) / ((i1 - i0 + 1) / 252), 1),
        "win": round(sum(r > 0 for r in rets) / len(rets), 3) if rets else None,
        "avg": round(st.mean(rets), 4) if rets else None,
        "worst": round(min(rets), 4) if rets else None,
        "avg_days": round(st.mean(max(1, t["x"] - t["e"]) for t in allt), 1) if allt else None,
        "exposure": round(in_days / (i1 - i0 + 1), 3),
        "mult": round(mult, 3), "cagr": round(cagr, 4), "mdd": round(mdd, 3),
        "cagr_in": _r(cin, 4), "cagr_out": _r(cout, 4), "mdd_out": _r(mout, 3),
        "rand": random_pctile(b, allt, i0, i1, mult) if with_random else None,
        "regimes": regime_perf(dr, side, reg, i0, i1),
        # 同一种行情里，样本内 / 样本外分开算：预案挑策略时要求两段都成立（见 playbook.py）
        "regimes_in": regime_perf(dr, side, reg, i0, split_i - 1) if split_i - i0 >= 126 else None,
        "regimes_out": regime_perf(dr, side, reg, max(split_i, i0), i1) if i1 - max(split_i, i0) >= 126 else None,
        "equity": _equity_series(b, dr, i0, i1),
    }


def _r(v, d):
    return None if v is None else round(v, d)


def _equity_series(b, dr, i0, i1, step=10):
    eq, out = 1.0, []
    for j in range(i0, i1 + 1):
        eq *= 1 + dr[j]
        if (j - i0) % step == 0 or j == i1:
            out.append([b.d[j], round(eq, 4)])
    return out


def live_state(b: Bars, trades, pos, pending):
    n = b.n
    st_ = {"position": 0, "pending": pending, "entry_date": None, "entry": None, "days": None, "pnl": None,
           "last_exit": None}
    if pos:
        st_.update(position=pos["side"], entry_date=b.d[pos["e"]] if pos["e"] < n else None,
                   entry=round(pos["entry"], 2), days=pos.get("days"),
                   pnl=round(pos["side"] * (b.c[-1] / pos["entry"] - 1), 4))
    closed = [t for t in trades if not t.get("open")]
    if closed:
        t = closed[-1]
        st_["last_exit"] = {"date": b.d[t["x"]], "ret": round(t["side"] * (t["exit"] / t["entry"] - 1), 4)}
    return st_


# ================================================================ 止损实验

STOPS = [
    dict(id="none", name="不加止损（原出场）",
         how="只靠入场规则自带的出场：突破入场 → 收盘跌破 50 日线；低吸入场 → 收盘回到 20 日线 +3%。",
         good="不会被正常波动洗出去。", bad="单笔亏损没有上限，靠扛。"),
    dict(id="fix5", name="固定 5%", how="收盘比买入价跌超 5%。", good="简单、亏损可预期。",
         bad="不看波动率：波动大时太紧、波动小时太松。"),
    dict(id="fix10", name="固定 10%", how="收盘比买入价跌超 10%。", good="很少被洗。", bad="一刀很深。"),
    dict(id="atr2", name="初始 2×ATR（海龟 2N）", how="买入价 − 2×ATR(20)，固定不动。",
         good="距离跟着波动率走。", bad="赚了钱也不上移，利润会还回去。"),
    dict(id="atr3trail", name="3×ATR 追踪", how="持仓以来最高收盘 − 3×ATR(14)，只上不下。",
         good="能锁利润，又不太容易被正常回调扫掉。", bad="回吐 3 个 ATR 才走。"),
    dict(id="chandelier", name="吊灯止损（22, 3）", how="22 日最高价 − 3×ATR(22)，持仓期间只上不下。",
         good="跟着新高往上提。", bad="窄幅盘整里容易被扫。"),
    dict(id="supertrend", name="SuperTrend 线", how="SuperTrend(10, 3) 翻到价格上方。",
         good="趋势里很稳。", bad="震荡里每次都亏得深。"),
    dict(id="psar", name="抛物线 SAR", how="价格跌破 SAR（越涨越贴近）。",
         good="趋势后段锁利润快。", bad="大趋势的正常回调就会被甩下车。"),
    dict(id="ema20", name="跌破 EMA20（熊猫）", how="收盘跌破 EMA20。", good="直观。", bad="震荡里反复。"),
    dict(id="donchian10", name="10 日低点（海龟出场）", how="收盘跌破前 10 日最低价。",
         good="结构清晰。", bad="窄幅箱体里频繁触发。"),
    dict(id="structure", name="结构止损（前 10 日低点）", how="买入前 10 日最低价，固定不动。",
         good="放在「市场证明你错了」的位置。", bad="离得可能很远。"),
    dict(id="time20", name="时间止损（20 天）", how="持有满 20 个交易日就走，不管盈亏。",
         good="不让资金卡在不动的仓位里。", bad="可能刚好卖在行情启动前。"),
    dict(id="breakeven", name="保本止损", how="浮盈超过 1×ATR 后，止损移到买入价。",
         good="赚过的单不让它变亏。", bad="正常回踩就被保本出局，错过后面的趋势。"),
]


def _stop_hit(b: Bars, sid, i, pos):
    c = b.c[i]
    a14 = b.atr(14)
    if sid == "none":
        return False
    if sid == "fix5":
        return c <= pos["entry"] * 0.95
    if sid == "fix10":
        return c <= pos["entry"] * 0.90
    if sid == "atr2":
        return c <= pos["entry"] - 2 * b.atr(20)[pos["sig"]]
    if sid == "atr3trail":
        return c <= pos["hc"] - 3 * a14[i]
    if sid == "chandelier":
        pos["ch"] = max(pos.get("ch", -1e9), b.chand()[i])
        return c < pos["ch"]
    if sid == "supertrend":
        return not b.st()[1][i]
    if sid == "psar":
        return not b.psar()[1][i]
    if sid == "ema20":
        return c < b.ema(20)[i]
    if sid == "donchian10":
        return c < b.ll(10)[i - 1]
    if sid == "structure":
        return c < b.ll(10)[pos["sig"]]
    if sid == "time20":
        return pos["days"] >= 20
    if sid == "breakeven":
        if pos["hc"] >= pos["entry"] + a14[pos["sig"]]:
            pos["be"] = True
        return pos.get("be", False) and c <= pos["entry"]
    return False


def stop_test(b: Bars, entry_kind, sid):
    m20, m50, hh20 = b.sma(20), b.sma(50), b.hh(20)
    if entry_kind == "breakout":
        enter = lambda i: b.c[i] > hh20[i - 1]
        native = lambda i, p: b.c[i] < m50[i]
    else:
        enter = lambda i: b.c[i] <= m20[i] * 0.97
        native = lambda i, p: b.c[i] >= m20[i] * 1.03
    armed = {"ok": True}

    def t(i, pos):
        if pos is None:
            if not armed["ok"]:
                if not enter(i):
                    armed["ok"] = True
                return 0
            return 1 if enter(i) else 0
        if native(i, pos):
            return 0
        if _stop_hit(b, sid, i, pos):
            armed["ok"] = False
            return 0
        return 1
    return machine(b, t)


# ================================================================ 期权结构（静态资料）

OPTION_STRUCTURES = [
    dict(name="买入看涨 Long Call", view="看涨", fit=["up_strong", "up_mild"], cash=True,
         loss="最多亏掉权利金", gain="理论上不封顶",
         note="方向对还得快：时间损耗每天在吃。波段选 30–60 天、Delta 0.4–0.6；日内用近月平值。"),
    dict(name="买入看跌 Long Put", view="看跌", fit=["down_strong", "down_mild", "panic"], cash=True,
         loss="最多亏掉权利金", gain="到 0 为止",
         note="不融券时最直接的做空工具。恐慌时 IV 高、Put 最贵，最好在平静时买。"),
    dict(name="牛市看涨价差 Bull Call Spread", view="温和看涨", fit=["up_mild"], cash=False,
         loss="净权利金", gain="两个行权价之差 − 成本",
         note="风险和收益都封顶、时间损耗小。需要保证金账户（价差权限）。"),
    dict(name="熊市看跌价差 Bear Put Spread", view="温和看跌", fit=["down_mild"], cash=False,
         loss="净权利金", gain="行权价之差 − 成本", note="同上。"),
    dict(name="买入跨式 / 宽跨式 Long Straddle / Strangle", view="要大波动、不知方向", fit=["range_narrow"], cash=True,
         loss="两份权利金", gain="大幅单边时不封顶",
         note="适合「波动收缩」标签：IV 低时买。两腿都付权利金，成本高。"),
    dict(name="铁鹰 Iron Condor", view="不涨不跌", fit=["range_narrow"], cash=False,
         loss="翼宽 − 收到的权利金", gain="收到的权利金",
         note="窄幅震荡的经典卖方结构，需要保证金账户。小赚多次、偶尔大亏。"),
    dict(name="卖出宽跨式 Short Strangle", view="不涨不跌", fit=["range_narrow"], cash=False,
         loss="理论上不封顶", gain="收到的权利金", note="风险极大，新手不要碰。"),
    dict(name="现金担保卖看跌 Cash-Secured Put", view="愿意在低位买入", fit=["range_wide", "up_mild", "panic"], cash=True,
         loss="行权价 × 100 − 权利金（相当于在行权价买入 100 股）", gain="收到的权利金",
         note="需要准备「行权价 × 100」的现金。高价股一张要几万美元。"),
    dict(name="备兑看涨 Covered Call", view="持股、温和看涨", fit=["up_mild", "range_narrow"], cash=True,
         loss="同持股（减去权利金）", gain="封顶在行权价", note="需要先有 100 股。"),
    dict(name="保护性看跌 Protective Put", view="持股、怕暴跌", fit=["down_mild", "panic"], cash=True,
         loss="封底在行权价", gain="同持股（减去权利金）", note="给持仓买保险。平静时买便宜，恐慌时买很贵。"),
    dict(name="日历价差 Calendar", view="短期不动、长期有波动", fit=["range_narrow"], cash=False,
         loss="净权利金", gain="有限", note="卖近月买远月，赚近月时间损耗。需要价差权限。"),
]


# ================================================================ 单只股票

def meta() -> dict:
    """策略、止损、行情这些「说明书」部分，所有股票共用。"""
    return {"regimes": REGIMES, "tags": TAGS, "families": FAMILIES,
            "strategies": [{k: v for k, v in s.items() if k not in ("fn", "needs_rows")} for s in STRATEGIES],
            "stops": STOPS, "options": OPTION_STRUCTURES, "cost_roundtrip": COST * 2, "start": START, "split": SPLIT}


def build_symbol(code: str, rows: list[dict], vix: dict[str, float]) -> dict:
    b = Bars(rows, vix)
    reg = classify(b)
    i0 = b.start_index()
    i1 = b.n - 1
    si = next((i for i, t in enumerate(b.d) if t >= SPLIT), b.n)
    sym = {"code": code, "last_date": b.d[-1], "last_close": b.c[-1], "start_date": b.d[i0], "bars": b.n,
           "split_date": b.d[max(si, i0)] if si < b.n else None, "has_in": si - i0 >= 126,
           "now": reg[-1],
           "history": [[b.d[i], reg[i]["r"] if reg[i] else None, round(b.c[i], 2)] for i in range(max(i0, b.n - 260), b.n)],
           "share": {}, "bh_regime": None, "strategies": {}, "stops": {}}
    cnt = {r: 0 for r in RID}
    for i in range(i0, b.n):
        if reg[i]:
            cnt[reg[i]["r"]] += 1
    tot = sum(cnt.values()) or 1
    sym["share"] = {r: round(v / tot, 3) for r, v in cnt.items()}
    cur, k = reg[-1]["r"], b.n - 1                   # 当前行情已经持续了多少天
    while k > 0 and reg[k - 1] and reg[k - 1]["r"] == cur:
        k -= 1
    sym["now_since"] = b.d[k]
    for s in STRATEGIES:
        trades, pos, pending = s["fn"](b, rows) if s.get("needs_rows") else s["fn"](b)
        ev = evaluate(b, reg, trades, pos, i0, i1, si, with_random=s["id"] != "buyhold")
        ev["live"] = live_state(b, trades, pos, pending)
        sym["strategies"][s["id"]] = ev
    sym["bh_regime"] = sym["strategies"]["buyhold"]["regimes"]
    for kind in ("breakout", "dip"):
        for stp in STOPS:
            trades, pos, _ = stop_test(b, kind, stp["id"])
            ev = evaluate(b, reg, trades, pos, i0, i1, si, with_random=False)
            ev.pop("equity")
            ev.pop("regimes")
            ev.pop("regimes_in")
            ev.pop("regimes_out")
            sym["stops"][f"{kind}:{stp['id']}"] = ev
    return sym


# ================================================================ 数据：history.db 日线 + VIX

def load_bars(codes=None) -> dict[str, list[dict]]:
    import osutil
    con = osutil.db_ro(DB)      # 只读打开
    try:
        q = "SELECT code, substr(ts,1,10), open, high, low, close, volume FROM bars_1d"
        args = ()
        if codes:
            q += " WHERE code IN (%s)" % ",".join("?" * len(codes))
            args = tuple(codes)
        out: dict[str, list[dict]] = {}
        for code, d, o, h, l, c, v in con.execute(q + " ORDER BY code, ts", args):
            if None in (o, h, l, c) or c <= 0:
                continue
            out.setdefault(code, []).append({"date": d, "open": o, "high": h, "low": l, "close": c, "volume": v or 0})
        return out
    finally:
        con.close()


def load_vix(update=True, log=print) -> dict[str, float]:
    """VIX 日线收盘：本地缓存（玉衡带来的 2009 年起的数据）+ 用 yfinance 补最近的。拉不到就用缓存。"""
    vix = {}
    if VIX_FILE.exists():
        vix = dict(json.loads(VIX_FILE.read_text("utf-8")))
    if update:
        try:
            import logging
            import warnings
            warnings.filterwarnings("ignore")
            import yfinance as yf
            logging.getLogger("yfinance").setLevel(logging.CRITICAL)
            since = (max(vix) if vix else "2009-01-01")
            start = (dt.date.fromisoformat(since) - dt.timedelta(days=10)).isoformat()
            df = yf.download("^VIX", start=start, progress=False, auto_adjust=False)
            if df is not None and len(df):
                col = df["Close"]
                if hasattr(col, "columns"):
                    col = col.iloc[:, 0]
                n0 = len(vix)
                for ts, v in col.items():
                    if v == v:
                        vix[ts.strftime("%Y-%m-%d")] = round(float(v), 2)
                VIX_FILE.write_text(json.dumps(sorted(vix.items())), "utf-8")
                log(f"VIX 更新到 {max(vix)}（新增 {len(vix) - n0} 天）")
        except Exception as e:
            log(f"VIX 没拉到，用本地缓存（截至 {max(vix) if vix else '无'}）：{type(e).__name__}: {e}")
    return vix


# ================================================================ 全部自选股汇总

def summarize(syms: dict[str, dict]) -> dict:
    """每条策略在全部股票上的表现分布 + 今天触发的信号。syms 里只需要 strategies / now / live 这些字段。"""
    def med(xs):
        xs = [x for x in xs if x is not None]
        return round(st.median(xs), 4) if xs else None

    rows = []
    for s in STRATEGIES:
        if s["id"] == "buyhold":
            continue
        d_all, d_in, d_out, rnd, mdd, win_all, win_in, win_out, n_in, n_out = [], [], [], [], [], 0, 0, 0, 0, 0
        for y in syms.values():
            e, bh = y["strategies"][s["id"]], y["strategies"]["buyhold"]
            d_all.append(e["cagr"] - bh["cagr"])
            win_all += e["cagr"] > bh["cagr"]
            if e["cagr_in"] is not None and bh["cagr_in"] is not None:
                n_in += 1
                d_in.append(e["cagr_in"] - bh["cagr_in"])
                win_in += e["cagr_in"] > bh["cagr_in"]
            if e["cagr_out"] is not None and bh["cagr_out"] is not None:
                n_out += 1
                d_out.append(e["cagr_out"] - bh["cagr_out"])
                win_out += e["cagr_out"] > bh["cagr_out"]
            rnd.append(e["rand"])
            mdd.append(e["mdd"] - bh["mdd"])
        both = sum(1 for y in syms.values()
                   if y["strategies"][s["id"]]["cagr_in"] is not None and y["strategies"]["buyhold"]["cagr_in"] is not None
                   and y["strategies"][s["id"]]["cagr_out"] is not None
                   and y["strategies"][s["id"]]["cagr_in"] > y["strategies"]["buyhold"]["cagr_in"]
                   and y["strategies"][s["id"]]["cagr_out"] > y["strategies"]["buyhold"]["cagr_out"])
        pos_out = sum(1 for y in syms.values() if (y["strategies"][s["id"]]["cagr_out"] or 0) > 0)
        rows.append({"id": s["id"], "n": len(syms), "d_med": med(d_all), "d_in_med": med(d_in), "d_out_med": med(d_out),
                     "beat": win_all, "beat_in": win_in, "n_in": n_in, "beat_out": win_out, "n_out": n_out,
                     "beat_both": both, "pos_out": pos_out, "rand_med": med(rnd), "mdd_vs_bh_med": med(mdd)})
    signals = []
    for code, y in syms.items():
        for s in STRATEGIES:
            if s["id"] == "buyhold":
                continue
            lv = y["strategies"][s["id"]]["live"]
            if lv["pending"] is None:
                continue
            if lv["pending"] in (1, -1) and not lv["position"]:
                kind = "做多" if lv["pending"] == 1 else "做空"
            elif lv["pending"] == 0 and lv["position"]:
                kind = "平仓"
            else:
                continue
            e = y["strategies"][s["id"]]
            signals.append({"code": code, "sid": s["id"], "kind": kind, "date": y["last_date"],
                            "fit_now": y["now"]["r"] in s["fit"], "cagr_vs_bh": round(e["cagr"] - y["strategies"]["buyhold"]["cagr"], 4),
                            "cagr_out": e["cagr_out"], "rand": e["rand"]})
    return {"strategies": rows, "signals": signals}


def _index_entry(y: dict) -> dict:
    bh = y["strategies"]["buyhold"]
    return {"code": y["code"], "last_date": y["last_date"], "last_close": y["last_close"], "start_date": y["start_date"],
            "bars": y["bars"], "now": y["now"], "now_since": y["now_since"], "has_in": y["has_in"],
            "bh_cagr": bh["cagr"], "bh_mdd": bh["mdd"],
            "strategies": {k: {kk: e[kk] for kk in ("cagr", "cagr_in", "cagr_out", "mdd", "rand", "live")}
                           for k, e in y["strategies"].items()}}


def _work(args):
    code, rows, vix = args
    try:
        return code, build_symbol(code, rows, vix), None
    except Exception as e:                       # 一只股票出错不影响其他
        import traceback
        return code, None, f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=3)}"


def run(codes=None, update_vix=True, log=print) -> dict:
    """重算（全部或指定股票）→ 写 data/策略库/<代码>.json 和 index.json。返回 {ok, message}。"""
    import time
    t0 = time.time()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    vix = load_vix(update_vix, log)
    data = load_bars([c.upper() for c in codes] if codes else None)
    skipped = {c: len(r) for c, r in data.items() if len(r) < MIN_BARS}
    todo = {c: r for c, r in data.items() if len(r) >= MIN_BARS}
    if codes:
        miss = [c.upper() for c in codes if c.upper() not in data]
        if miss:
            log(f"K 线库里没有：{', '.join(miss)}")
    log(f"开始算 {len(todo)} 只股票 × {len(STRATEGIES)} 条策略 + {len(STOPS) * 2} 组止损实验"
        + (f"；日线不到 {MIN_BARS} 根、跳过：{', '.join(f'{c}({n})' for c, n in skipped.items())}" if skipped else ""))
    errors = {}
    jobs = [(c, r, vix) for c, r in sorted(todo.items())]
    try:
        import multiprocessing as mp
        import os
        with mp.get_context("spawn").Pool(max(1, min(len(jobs), (os.cpu_count() or 2) - 1))) as pool:
            results = pool.imap_unordered(_work, jobs)
            for k, (code, sym, err) in enumerate(results, 1):
                _save(code, sym, err, errors, k, len(jobs), log)
    except (OSError, ImportError) as e:          # 多进程不可用就一只只算
        log(f"（多进程不可用，改成逐只计算：{e}）")
        for k, j in enumerate(jobs, 1):
            _save(*_work(j), errors, k, len(jobs), log)

    # 重新汇总：读全部已存的结果（只重算几只时，其他股票用上次的结果）
    syms = {}
    for f in sorted(OUT_DIR.glob("*.json")):
        if f.name in ("index.json", "playbook.json"):
            continue
        try:
            y = json.loads(f.read_text("utf-8"))
        except Exception:
            continue
        if not isinstance(y, dict) or "strategies" not in y or "code" not in y:
            continue                              # 不是单只股票的结果（例如今日预案）
        if y.get("code") in skipped or (data and codes is None and y.get("code") not in todo):
            continue                              # 全量重算时，不在库里的旧股票不再汇总
        syms[y["code"]] = _index_entry(y)
    idx = {"generated": dt.datetime.now().isoformat(timespec="seconds"), **meta(),
           "symbols": syms, "skipped": skipped, "errors": errors, "summary": summarize(syms)}
    (OUT_DIR / "index.json").write_text(json.dumps(idx, ensure_ascii=False), "utf-8")
    last = max((y["last_date"] for y in syms.values()), default="—")
    msg = (f"策略库已更新：{len(syms)} 只股票，数据截至 {last}，用时 {time.time() - t0:.0f} 秒"
           + (f"；出错 {len(errors)} 只：{', '.join(errors)}" if errors else ""))
    log(msg)
    sig = idx["summary"]["signals"]
    if sig:
        log(f"今天收盘触发的信号 {len(sig)} 个（下个交易日开盘执行，只是规则状态，不是建议）")
    return {"ok": not errors, "message": msg}


def _save(code, sym, err, errors, k, n, log):
    if err:
        errors[code] = err.splitlines()[0]
        log(f"[{k}/{n}] {code} 出错：{err}")
        return
    (OUT_DIR / f"{code}.json").write_text(json.dumps(sym, ensure_ascii=False), "utf-8")
    bh = sym["strategies"]["buyhold"]
    log(f"[{k}/{n}] {code}：{sym['start_date']} → {sym['last_date']}，持有年化 {bh['cagr'] * 100:+.1f}%，现在「"
        + next(r["name"] for r in REGIMES if r["id"] == sym["now"]["r"]) + "」")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    r = run(args or None, update_vix="--no-vix" not in sys.argv)
    sys.exit(0 if r["ok"] else 1)
