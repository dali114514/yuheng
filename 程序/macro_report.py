# -*- coding: utf-8 -*-
"""
玉衡5.0：自动拉取 VIX / VXN / QQQ / 布伦特 / US10Y / DXY，
按工作流规则分析，生成 Word 报告到项目文件夹的「报告」。

数据来源：Yahoo Finance（通过 yfinance），日线。
关键位、异动阈值都在项目文件夹的「设置.json」里改。
"""
import json
import os
import sys
import subprocess
import traceback
import datetime as dt
from pathlib import Path

import numpy as np
import pandas as pd
import logging
import warnings

from macro_text import IND, INDICATORS, build_doc, sgn

warnings.filterwarnings("ignore")                       # yfinance / pandas 的弃用提示
logging.getLogger("yfinance").setLevel(logging.CRITICAL)  # ETF 没有财报日时的 404 提示

BASE = Path(__file__).resolve().parent.parent          # 项目文件夹（桌面上的「玉衡5.0」）
REPORT_DIR = BASE / "报告"
CONFIG_PATH = BASE / "设置.json"
TV_DIR = BASE / "TradingView数据"

DEFAULT_CONFIG = {
    "说明": "改完保存即可，下次运行生效。关键位填 0 表示不启用。",
    "临近预警距离_百分比": 5,
    "关键位": {
        "VIX_紧张线": 20,
        "VIX_恐慌线": 30,
        "VXN_紧张线": 25,
        "VXN_恐慌线": 35,
        "VXN减VIX_警戒差值": 8,
        "US10Y_上方关键位": 4.5,
        "US10Y_下方关键位": 0,
        "DXY_上方关键位": 105,
        "布伦特_上方关键位": 90,
        "布伦特_下方关键位": 0,
        "QQQ_下方支撑": 0
    },
    "单日异动": {
        "VIX_涨幅_百分比": 15,
        "QQQ_跌幅_百分比": 2,
        "US10Y_变动_bp": 10,
        "DXY_涨幅_百分比": 0.8,
        "布伦特_变动_百分比": 4
    },
    "共振_同向指标数量": 4,
    "TradingView_CSV_有效天数": 3,
    "自选股": {
        "启用": True,
        "说明": "个股关键位和参数在「个股设置.xlsx」里改"
    },
    "moomoo": {
        "启用": True,
        "OpenD地址": "127.0.0.1",
        "OpenD端口": 11111,
        "自选分组": "全部",
        "读取价格提醒作为关键位": True
    },
    "生成后自动打开报告": True,
    "网站分享": {
        "启用": False,
        "说明": "填好 Cloudflare 的三项后把「启用」改成 true。API令牌只放在你自己电脑上，不要发给别人。",
        "Cloudflare账户ID": "",
        "Cloudflare_API令牌": "",
        "网站项目名": "macro-fengxiangbiao",
        "保留报告份数": 60,
        "群推送": {
            "类型": "",
            "Webhook地址": "",
            "钉钉加签密钥": "",
            "推送报告摘要": True,
            "说明": "类型填：企业微信 / 飞书 / 钉钉 / Slack / Discord 之一；不需要推送就留空。"
        }
    },
    "Discord机器人": {
        "启用": False,
        "说明": "机器人令牌只放在你自己电脑上，不要发给别人。允许的频道ID 留空 = 所有频道都响应；允许的身份组 留空 = 所有人都能用。",
        "机器人令牌": "",
        "允许的频道ID": [],
        "允许的身份组": [],
        "自动快讯": {
            "启用": True,
            "时间": "01:00",
            "时区": "Australia/Sydney",
            "只在美股交易日": True,
            "说明": "每天到点自动把快讯发到「允许的频道ID」里的第一个频道；机器人窗口要开着、电脑不能睡眠。"
        }
    }
}


# ---------------------------------------------------------------- 配置

def load_config():
    def merge(default, user):
        out = dict(default)
        for k, v in (user or {}).items():
            if isinstance(v, dict) and isinstance(default.get(k), dict):
                out[k] = merge(default[k], v)
            else:
                out[k] = v
        return out

    user = {}
    if CONFIG_PATH.exists():
        try:
            user = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            print("⚠ 设置.json 格式有误，本次使用默认设置（文件未改动）。")
    return merge(DEFAULT_CONFIG, user)


# ---------------------------------------------------------------- 数据：Yahoo
def fetch_yahoo():
    try:
        import yfinance as yf
    except Exception as e:
        print(f"  ✗ yfinance 不可用：{e}")
        return {d["key"]: None for d in INDICATORS}
    data = {}
    for d in INDICATORS:
        try:
            hist = yf.Ticker(d["ticker"]).history(period="1y", interval="1d", auto_adjust=False)
            s = hist["Close"].dropna()
            s.index = pd.to_datetime(s.index).tz_localize(None).normalize()
            s = s[~s.index.duplicated(keep="last")]
            if d["key"] == "US10Y" and len(s) and s.median() > 20:   # 兼容 ×10 报价
                s = s / 10
            if len(s) < 25:
                raise ValueError("数据太少")
            data[d["key"]] = s
        except Exception as e:
            print(f"  · Yahoo {d['name']} 获取失败：{str(e)[:80]}")
            data[d["key"]] = None
    return data


# ---------------------------------------------------------------- 数据：TradingView CSV
TV_README = """TradingView 数据文件夹

把 TradingView 导出的 CSV 放在这里，程序会优先使用它们（比 Yahoo 更贴近你看盘的数值）。
没有放、或者文件超过「设置.json」里的有效天数（默认 3 天），程序会自动改用 Yahoo 数据。

【导出方法】
1. 在 TradingView 打开品种，周期选「1 天」（日线）。
2. 点图表顶部布局名称旁的箭头（或右上角菜单）→「导出图表数据…」。
3. 时间格式选 UNIX 或 ISO 都可以，点「导出」。
4. 把下载的 CSV 拖进这个文件夹。

需要的 6 个品种：
  CBOE:VIX   CBOE:VXN   NASDAQ:QQQ   ICE:BRN1!   TVC:US10Y   TVC:DXY

文件名保持 TradingView 默认的即可（里面带品种代码，程序靠它识别）。
如果自己改名，文件名里包含 VIX / VXN / QQQ / BRN1 / US10Y / DXY 即可。
同一品种有多个文件时，用最新导出的那个；旧文件可以留着，不影响。

建议导出时图表上显示至少 1 年的K线，这样「1年分位」才准确。
「导出图表数据」需要 TradingView 付费账户。
"""


def _tokens(name):
    import re
    return set(re.split(r"[^0-9A-Z一-鿿]+", name.upper()))


def _match_tv(path):
    """根据文件名判断是哪个品种。"""
    toks = _tokens(path.stem)
    for d in INDICATORS:
        for kw in d["tv"]:
            if kw.upper() in toks or (len(kw) > 3 and any(t.startswith(kw.upper()) for t in toks)):
                return d["key"]
    return None


def read_tv_csv(path):
    df = pd.read_csv(path)
    cols = {c.strip().lower(): c for c in df.columns}
    tcol = cols.get("time") or cols.get("date") or list(df.columns)[0]
    ccol = cols.get("close")
    if ccol is None:
        raise ValueError("找不到 close 列")
    t = df[tcol]
    if pd.api.types.is_numeric_dtype(t):
        unit = "ms" if t.abs().median() > 1e11 else "s"   # TradingView 为秒，兼容毫秒
        ts = pd.to_datetime(t, unit=unit, utc=True)
    else:
        ts = pd.to_datetime(t, utc=True, errors="coerce")
    s = pd.Series(pd.to_numeric(df[ccol], errors="coerce").values, index=ts).dropna()
    s = s[s.index.notna()].sort_index()
    if len(s) < 2:
        raise ValueError("数据太少")
    step = pd.Series(s.index).diff().median()
    if step >= pd.Timedelta(hours=20):
        # 日线：K线时间戳是交易时段开始（UTC），+6 小时后取日期可统一对齐到交易日
        idx = (s.index + pd.Timedelta(hours=6)).tz_localize(None).normalize()
        s = pd.Series(s.values, index=idx)
    else:
        # 盘中周期：按纽约时间合成日线收盘
        idx = s.index.tz_convert("America/New_York").tz_localize(None).normalize()
        s = pd.Series(s.values, index=idx)
    s = s[~s.index.duplicated(keep="last")]
    return s


def load_tradingview(cfg):
    TV_DIR.mkdir(parents=True, exist_ok=True)
    readme = TV_DIR / "导出方法.txt"
    if not readme.exists():
        readme.write_text(TV_README, encoding="utf-8")
    max_age = float(cfg.get("TradingView_CSV_有效天数", 3))
    now = dt.datetime.now().timestamp()
    best = {}   # key -> (mtime, path)
    for p in TV_DIR.glob("*.csv"):
        key = _match_tv(p)
        if key is None:
            continue
        m = p.stat().st_mtime
        if key not in best or m > best[key][0]:
            best[key] = (m, p)
    out = {}
    for key, (m, p) in best.items():
        age = (now - m) / 86400
        try:
            s = read_tv_csv(p)
            if key == "US10Y" and s.median() > 20:
                s = s / 10
            out[key] = dict(series=s, path=p, age=age, fresh=age <= max_age,
                            exported=dt.datetime.fromtimestamp(m))
        except Exception as e:
            print(f"  · TradingView 文件 {p.name} 读取失败：{e}")
    return out


def fetch_data(cfg):
    """TradingView CSV 优先（未过期且够长），否则 Yahoo；Yahoo 失败时退回过期 CSV。"""
    tv = load_tradingview(cfg)
    yahoo = fetch_yahoo()
    data, src = {}, {}
    for d in INDICATORS:
        k = d["key"]
        t, y = tv.get(k), yahoo.get(k)
        tv_ok = t is not None and len(t["series"]) >= 25
        if tv_ok and t["fresh"]:
            data[k] = t["series"]
            src[k] = dict(kind="TradingView", label=f"TradingView {d['tvsym']}",
                          note=f"{t['path'].name}，导出于 {t['exported']:%m-%d %H:%M}")
        elif y is not None:
            data[k] = y
            if tv_ok:
                note = f"TradingView 文件已过期（{t['age']:.0f} 天前导出），改用 Yahoo"
            elif t is not None:
                note = "TradingView 文件K线太少（少于25根），改用 Yahoo"
            else:
                note = "未提供 TradingView 文件"
            src[k] = dict(kind="Yahoo", label=f"Yahoo {d['ticker']}", note=note)
        elif tv_ok:
            data[k] = t["series"]
            src[k] = dict(kind="TradingView", label=f"TradingView {d['tvsym']}",
                          note=f"Yahoo 获取失败，使用 {t['age']:.0f} 天前导出的旧文件")
        else:
            data[k] = None
            src[k] = dict(kind="缺失", label="缺失", note="两个来源都没有拿到数据")
        s = data[k]
        mark = "✓" if s is not None else "✗"
        last = f"最新 {s.iloc[-1]:.2f}（{s.index[-1].date()}）" if s is not None else ""
        print(f"  {mark} {d['name']:<14} [{src[k]['kind']}] {last}")
    return data, src


def fetch_fake():
    """测试用模拟数据（环境变量 MACRO_FAKE=1）。"""
    rng = np.random.default_rng(7)
    idx = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=252)
    base = dict(VIX=17, VXN=22, QQQ=480, BRENT=76, US10Y=4.2, DXY=101)
    vol = dict(VIX=0.06, VXN=0.055, QQQ=0.012, BRENT=0.018, US10Y=0.012, DXY=0.004)
    data = {}
    for k, b in base.items():
        r = rng.normal(0, vol[k], len(idx))
        data[k] = pd.Series(b * np.exp(np.cumsum(r) - np.cumsum(r).mean() * 0), index=idx)
    # 制造一个避险日：VIX 跳涨、QQQ 大跌、利率美元上行
    data["VIX"].iloc[-1] = data["VIX"].iloc[-2] * 1.22
    data["VXN"].iloc[-1] = data["VXN"].iloc[-2] * 1.25
    data["QQQ"].iloc[-1] = data["QQQ"].iloc[-2] * 0.973
    data["US10Y"].iloc[-1] = data["US10Y"].iloc[-2] + 0.12
    data["DXY"].iloc[-1] = data["DXY"].iloc[-2] * 1.009
    return data


# ---------------------------------------------------------------- 计算
def stats(key, s):
    bp = key == "US10Y"

    def chg(n):
        if len(s) <= n:
            return np.nan
        a, b = s.iloc[-1], s.iloc[-1 - n]
        return (a - b) * 100 if bp else (a / b - 1) * 100

    last = float(s.iloc[-1])
    ma20 = float(s.tail(20).mean())
    ma50 = float(s.tail(50).mean())
    return dict(
        last=last, prev=float(s.iloc[-2]), date=s.index[-1].date(),
        c1=chg(1), c5=chg(5), c20=chg(20),
        ma20=ma20, ma50=ma50,
        vs_ma20=(last / ma20 - 1) * 100,
        pctile=float((s <= last).mean() * 100),
        hi=float(s.max()), lo=float(s.min()),
        unit="bp" if bp else "%",
    )


def vix_regime(v):
    if v < 15:
        return "平静", "市场平静，偏乐观"
    if v < 20:
        return "正常", "情绪正常"
    if v < 30:
        return "紧张", "情绪紧张，资金开始避险"
    return "恐慌", "恐慌区间，常伴随集中抛售"


def zone_up(x, lvl, near):
    if not lvl:
        return 0
    if x >= lvl:
        return 2
    return 1 if x >= lvl * (1 - near / 100) else 0


def zone_dn(x, lvl, near):
    if not lvl:
        return 0
    if x <= lvl:
        return 2
    return 1 if x <= lvl * (1 + near / 100) else 0


def analyze(data, cfg):
    near = float(cfg["临近预警距离_百分比"])
    L = cfg["关键位"]
    J = cfg["单日异动"]
    st = {k: stats(k, s) for k, s in data.items() if s is not None}
    alerts = []   # (级别, 文本)

    def add(level, text):
        alerts.append((level, text))

    # --- 关键位 ---
    level_rules = [
        ("VIX", "恐慌线", L["VIX_恐慌线"], "up"),
        ("VIX", "紧张线", L["VIX_紧张线"], "up"),
        ("VXN", "恐慌线", L["VXN_恐慌线"], "up"),
        ("VXN", "紧张线", L["VXN_紧张线"], "up"),
        ("US10Y", "上方关键位", L["US10Y_上方关键位"], "up"),
        ("US10Y", "下方关键位", L["US10Y_下方关键位"], "dn"),
        ("DXY", "上方关键位", L["DXY_上方关键位"], "up"),
        ("BRENT", "上方关键位", L["布伦特_上方关键位"], "up"),
        ("BRENT", "下方关键位", L["布伦特_下方关键位"], "dn"),
        ("QQQ", "支撑", L["QQQ_下方支撑"], "dn"),
    ]
    done = set()
    level_status = {}
    for key, label, lvl, way in level_rules:
        # 同一指标同一方向只报最严重的一条（如 VIX 恐慌线优先于紧张线）；上下方向各自独立
        if key not in st or not lvl or (key, way) in done:
            continue
        s = st[key]
        z = zone_up(s["last"], lvl, near) if way == "up" else zone_dn(s["last"], lvl, near)
        zp = zone_up(s["prev"], lvl, near) if way == "up" else zone_dn(s["prev"], lvl, near)
        if z == 0:
            continue
        name = IND[key]["name"]
        lv = IND[key]["fmt"].format(lvl)
        cur = IND[key]["fmt"].format(s["last"])
        verb = "突破" if way == "up" else "跌破"
        if z == 2:
            new = f"（今日新{verb}）" if zp < 2 else ""
            sev = "高" if label in ("恐慌线", "支撑") else "中"
            add(sev, f"{name} 已{verb}{label} {lv}，现 {cur}{new}")
            txt = f"已{verb}{label}"
        else:
            dist = (f"{abs(s['last'] - lvl) * 100:.0f}bp" if key == "US10Y"
                    else f"{abs(s['last'] / lvl - 1) * 100:.1f}%")
            add("提示", f"{name} 临近{label} {lv}，现 {cur}，距离 {dist}")
            txt = f"临近{label}"
        level_status[key] = level_status[key] + "；" + txt if key in level_status else txt
        done.add((key, way))

    # --- 单日异动 ---
    def jump(key, cond, text, sev="中"):
        if key in st and cond(st[key]):
            add(sev, text.format(**st[key]))

    jump("VIX", lambda s: s["c1"] >= J["VIX_涨幅_百分比"], "VIX 单日跳涨 {c1:.1f}%", "高")
    jump("QQQ", lambda s: s["c1"] <= -J["QQQ_跌幅_百分比"], "QQQ 单日下跌 {c1:.2f}%", "高")
    jump("US10Y", lambda s: abs(s["c1"]) >= J["US10Y_变动_bp"], "US10Y 单日变动 {c1:+.1f}bp")
    jump("DXY", lambda s: s["c1"] >= J["DXY_涨幅_百分比"], "美元指数单日上涨 {c1:.2f}%")
    jump("BRENT", lambda s: abs(s["c1"]) >= J["布伦特_变动_百分比"], "布伦特单日变动 {c1:+.2f}%")

    # --- VXN − VIX 差值 ---
    spread = None
    if "VIX" in st and "VXN" in st:
        sp = (data["VXN"] - data["VIX"]).dropna()
        spread = dict(last=float(sp.iloc[-1]), mean60=float(sp.tail(60).mean()))
        if spread["last"] >= L["VXN减VIX_警戒差值"]:
            add("中", f"VXN − VIX 差值 {spread['last']:.2f}（60日均值 {spread['mean60']:.2f}），恐慌集中在科技股")

    # --- 共振（5 个指标：VIX、US10Y、DXY、布伦特、QQQ）---
    reso_keys = [k for k in ("VIX", "US10Y", "DXY", "BRENT", "QQQ") if k in st]

    def count(field):
        off = sum(1 for k in reso_keys if sgn(st[k][field]) * IND[k]["risk"] > 0)
        on = sum(1 for k in reso_keys if sgn(st[k][field]) * IND[k]["risk"] < 0)
        return off, on

    off1, on1 = count("c1")
    off5, on5 = count("c5")
    need = int(cfg["共振_同向指标数量"])
    if off1 >= need:
        add("高", f"避险共振：{off1}/{len(reso_keys)} 个指标今日同时指向避险")
    if on1 >= need:
        add("提示", f"风险偏好共振：{on1}/{len(reso_keys)} 个指标今日同时指向风险偏好")

    # --- 传导链 ---
    links = [
        ("BRENT", "US10Y", +1, "油价 → 利率", "通胀预期推动利率"),
        ("US10Y", "DXY",   +1, "利率 → 美元", "利差吸引资金流入美元"),
        ("US10Y", "QQQ",   -1, "利率 → 科技股", "利率上行压制估值"),
        ("DXY",   "QQQ",   -1, "美元 → 科技股", "美元走强收紧流动性"),
        ("QQQ",   "VIX",   -1, "价格 → 大盘情绪", "下跌推升恐慌"),
        ("QQQ",   "VXN",   -1, "价格 → 科技情绪", "下跌推升科技股恐慌"),
    ]
    chain = []
    for a, b, rel, title, why in links:
        if a not in st or b not in st:
            continue
        row = dict(title=title, why=why)
        for f in ("c1", "c5"):
            sa, sb = sgn(st[a][f]), sgn(st[b][f])
            row[f] = None if sa == 0 or sb == 0 else (sa * sb == rel)
        chain.append(row)

    # --- 综合判断 ---
    regime, regime_desc = vix_regime(st["VIX"]["last"]) if "VIX" in st else ("未知", "")
    regime_pts = {"平静": -1, "正常": 0, "紧张": 1, "恐慌": 2}.get(regime, 0)
    score = (off1 - on1) + (off5 - on5) + regime_pts
    if score >= 6:
        verdict = "明显避险"
    elif score >= 3:
        verdict = "偏避险"
    elif score > -3:
        verdict = "分歧 / 中性"
    elif score > -6:
        verdict = "偏风险偏好"
    else:
        verdict = "风险偏好强"

    order = {"高": 0, "中": 1, "提示": 2}
    alerts.sort(key=lambda a: order[a[0]])

    return dict(st=st, alerts=alerts, level_status=level_status, spread=spread,
                off1=off1, on1=on1, off5=off5, on5=on5, n=len(reso_keys),
                chain=chain, regime=regime, regime_desc=regime_desc,
                score=score, verdict=verdict, cfg=cfg)


# ---------------------------------------------------------------- 文字分析
def main():
    import version
    print("=" * 46)
    print(f"  玉衡5.0 v{version.get()}：正在拉取数据……")
    print("=" * 46)
    cfg = load_config()
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    if os.environ.get("MACRO_FAKE") == "1":
        data = fetch_fake()
        src = {k: dict(kind="模拟", label="模拟数据", note="测试用") for k in data}
    else:
        data, src = fetch_data(cfg)
    if sum(1 for s in data.values() if s is not None) < 3:
        raise RuntimeError("超过一半的指标没有拿到数据。请检查网络，或把 TradingView 导出的 CSV 放进「TradingView数据」文件夹后重试。")
    A = analyze(data, cfg)

    # 第二个平台：自选股（出错不影响宏观部分）
    S, extra, stock_src = None, None, ""
    if cfg.get("自选股", {}).get("启用", True):
        print()
        print("  自选股：")
        try:
            import stocks
            import stocks_doc
            S = stocks.run(cfg, log=print, fake=os.environ.get("MACRO_FAKE") == "1")
            if S["results"]:
                stock_src = stocks_doc.source_rows(S)

                def extra(h, S=S):
                    stocks_doc.add_to_doc(S, h)
            if S.get("mm") is not None:
                S["mm"].close()
        except Exception:
            REPORT_DIR.mkdir(parents=True, exist_ok=True)
            (REPORT_DIR / "错误日志.txt").write_text(traceback.format_exc(), encoding="utf-8")
            print("  ✗ 自选股部分出错，已跳过（详情见 报告/错误日志.txt）")

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    out = REPORT_DIR / f"玉衡5.0_{dt.datetime.now():%Y-%m-%d_%H%M}.docx"
    top = []
    build_doc(A, data, src, out, extra=extra, stock_src=stock_src, top_lines=top)
    print()
    print(f"  结论：{A['verdict']}（综合分 {A['score']:+d}）")
    for lvl, txt in A["alerts"]:
        print(f"  [{lvl}] {txt}")
    if S:
        hi = [(r["name"], t) for r in S["results"] for l, t in r["signals"] if l == "高"]
        for n, t in hi:
            print(f"  [高] {n}：{t}")
    print()
    print(f"  ✓ 报告已生成：{out}")
    try:
        import share
        share.after_report(cfg, out, A, top_lines=top)
    except Exception:
        with (REPORT_DIR / "错误日志.txt").open("a", encoding="utf-8") as fh:
            fh.write(traceback.format_exc())
        print("  ✗ 网站分享出错，已跳过（详情见 报告/错误日志.txt）")
    if cfg.get("生成后自动打开报告") and sys.platform == "darwin" and not os.environ.get("NO_OPEN_REPORT"):
        subprocess.run(["open", str(out)])
    return out


if __name__ == "__main__":
    try:
        main()
    except Exception:
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        log = REPORT_DIR / "错误日志.txt"
        log.write_text(traceback.format_exc(), encoding="utf-8")
        print("\n  ✗ 运行出错，详情见：", log)
        print(traceback.format_exc())
        sys.exit(1)
