# -*- coding: utf-8 -*-
"""
宏观数据公布日回测（研究专用，只读数据库）：CPI、非农、美联储议息会议对 QQQ / SPY 的影响

问题（交易者 2026-11-29）：消费者物价、加息降息这些报告会影响 QQQ，能不能据此判断趋势、跟着做？
日期：程序/data/macro_events.json（bls.gov、federalreserve.gov 官网抓的，不含临时会议）。
没有「市场预期值」数据，所以测不了「比预期好 / 差」，只测：
  1. 波动：公布日的跳空、全天区间、开盘到收盘，和普通日子比（倍日线 ATR）。
  2. 方向：公布日收涨的比例；CPI / 非农跳空之后是延续还是回补；10:30 早盘方向延续到收盘（v5.14 之后的发现）在公布日是否更强。
  3. 议息：13:00–14:00 和 14:00–16:00 的波动；14:00 后第一波（到 14:05 / 14:15 / 14:30）之后是延续还是反转；
     会前漂移（开盘 → 13:59）；按加息 / 降息 / 不变、有没有点阵图分。
  4. 照着做（正股，倍 ATR，每笔扣 0.01 ATR 成本）：议息第一波之后顺着做 / 反着做到收盘；CPI / 非农跳空顺着 / 反着做到收盘。
     期权没算：公布前隐含波动率抬高、公布后回落（IV crush），手上没有历史期权价，算不了，只会比正股更差。
时间：K 线结束时间，美东。「14:00 的价」= 13:59–14:00 那根的收盘。普通日子 = 不是三种公布日、也不是它们后一天。
用法：macro_bt.py           → 写 data/macro_bt.json 和 报告/宏观数据公布日回测_<日期>.md
"""
import datetime as dt
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "程序" / "data"
sys.path.insert(0, str(ROOT / "程序"))
import version  # noqa: E402
VER = version.get()

CODES = ["QQQ", "SPY"]
TIMES = ["09:31:00", "10:30:00", "13:00:00", "14:00:00", "14:05:00", "14:15:00", "14:30:00", "16:00:00"]
COST = 0.01          # 每笔正股成本，倍日线 ATR
OUT_START = "2024-01-01"


def _db(name):
    import sqlite3
    return sqlite3.connect(Path(DATA / name).resolve().as_uri() + "?mode=ro", uri=True)


def load(code):
    parts = []
    for db in ("history_long.db", "history.db"):
        if not (DATA / db).exists():
            continue
        c = _db(db)
        try:
            pts = pd.read_sql("SELECT substr(ts,1,10) d, substr(ts,12) t, open, close FROM bars_1m WHERE code=? AND substr(ts,12) IN ({})"
                              .format(",".join("?" * len(TIMES))), c, params=[code] + TIMES)
            hl = pd.read_sql("SELECT substr(ts,1,10) d, max(high) hi, min(low) lo, "
                             "max(CASE WHEN substr(ts,12)>'13:00:00' AND substr(ts,12)<='14:00:00' THEN high END) hi_pre, "
                             "min(CASE WHEN substr(ts,12)>'13:00:00' AND substr(ts,12)<='14:00:00' THEN low END) lo_pre, "
                             "max(CASE WHEN substr(ts,12)>'14:00:00' THEN high END) hi_post, "
                             "min(CASE WHEN substr(ts,12)>'14:00:00' THEN low END) lo_post, count(*) n "
                             "FROM bars_1m WHERE code=? AND substr(ts,12) BETWEEN '09:31:00' AND '16:00:00' GROUP BY d", c, params=[code])
        finally:
            c.close()
        parts.append((pts, hl))
    if not parts:
        return pd.DataFrame()
    if len(parts) == 1:
        pts, hl = parts[0]
    else:
        cut = parts[1][1].d.min() if len(parts[1][1]) else "9999"
        pts = pd.concat([parts[0][0][parts[0][0].d < cut], parts[1][0]])
        hl = pd.concat([parts[0][1][parts[0][1].d < cut], parts[1][1]])
    if pts.empty or hl.empty:
        return pd.DataFrame()
    p = pts.pivot_table(index="d", columns="t", values="close")
    p["o"] = pts[pts.t == "09:31:00"].set_index("d").open
    df = p.join(hl.set_index("d")).sort_index()
    df = df[df.n >= 385].copy()                       # 只要完整交易日（半天市去掉）
    df["pc"] = df["16:00:00"].shift()                 # 前一天收盘
    df["atr"] = ((df.hi - df.lo) / df.o).rolling(14).mean().shift()   # 前 14 天平均日内区间（比例）
    return df.dropna(subset=["atr", "pc", "16:00:00", "14:00:00", "10:30:00"]).copy()


def feats(df):
    a = df.atr
    C = df["16:00:00"]
    f = pd.DataFrame(index=df.index)
    f["gap"] = (df.o - df.pc) / df.pc / a
    f["oc"] = (C - df.o) / df.o / a
    f["rng"] = (df.hi - df.lo) / df.o / a
    f["m1030"] = (df["10:30:00"] - df.o) / df.o / a
    f["r1030"] = (C - df["10:30:00"]) / df["10:30:00"] / a
    f["pre"] = (df["14:00:00"] - df.o) / df.o / a                 # 开盘 → 14:00（会前漂移）
    f["rng_pre"] = (df.hi_pre - df.lo_pre) / df.o / a             # 13:00–14:00 区间
    f["rng_post"] = (df.hi_post - df.lo_post) / df.o / a          # 14:00–16:00 区间
    for t in ["14:05:00", "14:15:00", "14:30:00"]:
        k = t[:5].replace(":", "")
        f["f" + k] = (df[t] - df["14:00:00"]) / df["14:00:00"] / a      # 第一波
        f["a" + k] = (C - df[t]) / df[t] / a                             # 之后到收盘
    f["next_oc"] = f.oc.shift(-1)
    return f


def mean_se(x):
    x = pd.Series(x).dropna()
    if len(x) < 2:
        return dict(n=int(len(x)), mean=None, se=None)
    return dict(n=int(len(x)), mean=float(x.mean()), se=float(x.std() / np.sqrt(len(x))))


def share(b):
    b = pd.Series(b).dropna()
    return dict(n=int(len(b)), p=float(b.mean()) if len(b) else None)


def analyse(code, ev):
    df = load(code)
    f = feats(df)
    days = f.index
    cpi = set(ev["CPI"]); nfp = set(ev["NFP"]); fomc = ev["FOMC"]
    allev = cpi | nfp | set(fomc)
    nxt = {days[i + 1] for i, d in enumerate(days[:-1]) if d in allev}
    grp = {
        "普通日子": [d for d in days if d not in allev and d not in nxt],
        "CPI": [d for d in days if d in cpi],
        "非农": [d for d in days if d in nfp],
        "议息": [d for d in days if d in fomc],
    }
    for k in ["加息", "降息", "不变"]:
        grp["议息·" + k] = [d for d in days if d in fomc and fomc[d]["决定"] == k]
    grp["议息·有点阵图"] = [d for d in days if d in fomc and fomc[d].get("sep")]
    grp["议息·无点阵图"] = [d for d in days if d in fomc and not fomc[d].get("sep")]
    res = {"days": int(len(days)), "first": days[0], "last": days[-1], "groups": {}}
    for g, ds in grp.items():
        x = f.loc[ds]
        bigGap = x[x.gap.abs() >= 0.3]
        big1030 = x[x.m1030.abs() >= 0.3]
        r = dict(
            n=len(x),
            abs_gap=mean_se(x.gap.abs()), rng=mean_se(x.rng), abs_oc=mean_se(x.oc.abs()),
            rng_pre=mean_se(x.rng_pre), rng_post=mean_se(x.rng_post),
            up=share(x.oc > 0), oc=mean_se(x.oc),
            gap_cont=share(np.sign(bigGap.gap) == np.sign(bigGap.oc)), gap_cont_r=mean_se(np.sign(bigGap.gap) * bigGap.oc),
            c1030=share(np.sign(x.m1030) == np.sign(x.r1030)), c1030_r=mean_se(np.sign(x.m1030) * x.r1030),
            c1030_big=share(np.sign(big1030.m1030) == np.sign(big1030.r1030)), c1030_big_r=mean_se(np.sign(big1030.m1030) * big1030.r1030),
            pre=mean_se(x.pre), pre_up=share(x.pre > 0),
            next_same=share(np.sign(x.oc) == np.sign(x.next_oc)), next_r=mean_se(np.sign(x.oc) * x.next_oc),
        )
        for k in ["1405", "1415", "1430"]:
            fx, ax = x["f" + k], x["a" + k]
            r["cont" + k] = share(np.sign(fx) == np.sign(ax))
            r["cont" + k + "_r"] = mean_se(np.sign(fx) * ax)
        res["groups"][g] = r
    # 照着做：议息第一波（14:15）之后顺 / 反，到收盘；CPI / 非农大跳空（≥0.3 ATR）顺 / 反做到收盘
    trades = {}
    for name, ds, sig, ret in [
        ("议息 14:15 顺第一波", grp["议息"], "f1415", "a1415"),
        ("议息 14:30 顺第一波（看完发布会开头）", grp["议息"], "f1430", "a1430"),
        ("普通日子 14:15 顺 14:00–14:15", grp["普通日子"], "f1415", "a1415"),
        ("CPI 大跳空顺跳空", grp["CPI"], "gap", "oc"),
        ("非农 大跳空顺跳空", grp["非农"], "gap", "oc"),
        ("普通日子 大跳空顺跳空", grp["普通日子"], "gap", "oc"),
        ("CPI 10:30 顺早盘", grp["CPI"], "m1030", "r1030"),
        ("非农 10:30 顺早盘", grp["非农"], "m1030", "r1030"),
        ("议息 10:30 顺早盘", grp["议息"], "m1030", "r1030"),
        ("普通日子 10:30 顺早盘", grp["普通日子"], "m1030", "r1030"),
    ]:
        x = f.loc[ds]
        if sig == "gap":
            x = x[x.gap.abs() >= 0.3]
        pnl = np.sign(x[sig]) * x[ret]
        pnl = pnl[x[sig] != 0]
        ins, out = pnl[pnl.index < OUT_START], pnl[pnl.index >= OUT_START]
        for side, s in [("顺", 1), ("反", -1)]:
            p = s * pnl - COST
            trades[f"{name}｜{side}"] = dict(all=mean_se(p), win=share(p > 0),
                                             ins=mean_se(s * ins - COST), out=mean_se(s * out - COST))
    res["trades"] = trades
    # 议息逐次（看每次第一波和之后）
    res["fomc_list"] = [dict(d=d, 决定=fomc[d]["决定"], sep=bool(fomc[d].get("sep")),
                             pre=round(float(f.at[d, "pre"]), 3), f1415=round(float(f.at[d, "f1415"]), 3),
                             a1415=round(float(f.at[d, "a1415"]), 3), oc=round(float(f.at[d, "oc"]), 3))
                        for d in grp["议息"]]
    return res


# ---------------------------------------------------------------- 报告
def _f(m, k="mean", nd=3):
    v = m.get(k) if isinstance(m, dict) else None
    return "—" if v is None else f"{v:+.{nd}f}" if k == "mean" else f"{v:.{nd}f}"


def _t(m):
    if not m or m.get("se") in (None, 0) or m.get("mean") is None:
        return ""
    return f"（t={m['mean'] / m['se']:.1f}）"


def _p(s):
    return "—" if s.get("p") is None else f"{s['p']:.0%}"


def report(all_res, path):
    L = [f"# 宏观数据公布日回测（CPI / 非农 / 议息）", "",
         f"玉衡 {VER} · {dt.date.today()} · `程序/macro_bt.py` · 日期来自 bls.gov / federalreserve.gov（`程序/data/macro_events.json`）", "",
         "单位：倍日线 ATR（前 14 天平均日内区间）。t 是均值除以标准误，|t| 小于 2 当作看不出差别。",
         "普通日子 = 不是 CPI / 非农 / 议息当天，也不是它们的后一天。没有「市场预期值」数据，所以测不了「比预期好还是差」。", ""]
    for code, res in all_res.items():
        G = res["groups"]
        L += [f"## {code}（{res['first']} → {res['last']}，{res['days']} 个完整交易日）", "",
              "### 1. 波动", "",
              "| 日子 | 天数 | 跳空大小 | 全天区间 | 开盘→收盘大小 | 13–14 点区间 | 14 点后区间 |", "|---|---:|---:|---:|---:|---:|---:|"]
        for g, r in G.items():
            L.append(f"| {g} | {r['n']} | {_f(r['abs_gap']).lstrip('+')} | {_f(r['rng']).lstrip('+')} | {_f(r['abs_oc']).lstrip('+')} | {_f(r['rng_pre']).lstrip('+')} | {_f(r['rng_post']).lstrip('+')} |")
        L += ["", "### 2. 方向", "",
              "| 日子 | 收涨比例 | 开盘→收盘平均 | 大跳空后延续比例 | 10:30 早盘方向延续 | 早盘走 ≥0.3 ATR 后延续 | 第二天同向 |", "|---|---:|---:|---:|---:|---:|---:|"]
        for g, r in G.items():
            L.append(f"| {g} | {_p(r['up'])} | {_f(r['oc'])}{_t(r['oc'])} | {_p(r['gap_cont'])}（{r['gap_cont']['n']}） | {_p(r['c1030'])} | {_p(r['c1030_big'])}（{r['c1030_big']['n']}） | {_p(r['next_same'])} |")
        L += ["", "### 3. 议息：14:00 第一波之后", "",
              "| 日子 | 会前漂移（开盘→14:00） | 14:05 后延续 | 14:15 后延续 | 14:30 后延续 | 14:15 后顺着走的平均 |", "|---|---:|---:|---:|---:|---:|"]
        for g, r in G.items():
            if g.startswith("议息") or g == "普通日子":
                L.append(f"| {g} | {_f(r['pre'])}{_t(r['pre'])}，收涨 {_p(r['pre_up'])} | {_p(r['cont1405'])} | {_p(r['cont1415'])} | {_p(r['cont1430'])} | {_f(r['cont1415_r'])}{_t(r['cont1415_r'])} |")
        L += ["", "### 4. 照着做（正股，每笔扣 0.01 ATR，拿到收盘）", "",
              "| 做法 | 笔数 | 平均每笔 | 胜率 | 2019–2023 | 2024 起 |", "|---|---:|---:|---:|---:|---:|"]
        for k, v in res["trades"].items():
            L.append(f"| {k} | {v['all']['n']} | {_f(v['all'])}{_t(v['all'])} | {_p(v['win'])} | {_f(v['ins'])} | {_f(v['out'])}（{v['out']['n']}） |")
        L.append("")
    L += ["## 没测的", "",
          "- 「比预期好 / 差」：没有历史预期值数据。价格反应的是预期差，所以「数据好就涨」本身就不成立。",
          "- 期权：公布前隐含波动率抬高、公布后回落（IV crush），手上没有历史期权价。买期权赌公布结果，只会比上面正股的数字更差。",
          "- CPI / 非农 8:30 公布，常规时段之前的反应在跳空里；盘前那段的K线（history_long.db 没有盘前）没测。", ""]
    path.write_text("\n".join(L), encoding="utf-8")


def main():
    ev_path = DATA / "macro_events.json"
    if not ev_path.exists():
        print(f"找不到宏观日期文件：{ev_path}（公开仓库未附带 程序/data/，请先准备该文件再运行）")
        return
    ev = json.loads(ev_path.read_text(encoding="utf-8"))
    out = {c: analyse(c, ev) for c in CODES}
    (DATA / "macro_bt.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    rp = ROOT / "报告" / f"宏观数据公布日回测_{dt.date.today()}.md"
    report(out, rp)
    print(f"写好：{rp.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
