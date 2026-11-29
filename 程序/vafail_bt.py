# -*- coding: utf-8 -*-
"""
Yush Capital「价值区上探失败 / 下探失败」（平衡市模型）回测（研究专用，只读数据库）

来源：B 站合集「yush」（油管中文配音阅览室，2026-11-30 读字幕整理，笔记 报告/Yush订单流合集学习_2026-11-30.md），
主视频 BV1XGsU6REa6（IQ Capital 访谈）。他做 ES / NQ 期货、2 分钟图；这里用 1 分钟K，QQQ / SPY 当 NQ / ES，另测全部自选股。

规则口径（做多 = 价值区低点 VAL 下探失败；做空把价格取负，VAH 上探失败，完全对称）：
  成交量分布：纽约常规时段 9:30 起「正在形成」的分布。每根 1 分钟K的成交量平均摊到它的最高最低价之间，
    价格格子 = 0.02 倍日线 ATR。价值区 = 包含 70% 成交量的最短连续区间（标准做法是从 POC 往两边扩，结果很接近），
    POC = 成交最多的格子。每根K收盘后更新。
  位置：10:00 以后（开盘 30 分钟后）用当天正在形成的分布；open30 版本在 9:36–10:00 用前一天整天分布的价值区（他说的前 30 分钟做法）。
  跌破：这根收盘 < 上一根收盘后的 VAL，且上一根收盘还在 VAL 上方。L = 跌破前的 VAL（冻结）。X = 跌破以后最低点。
  收回（K 根以内，主做法 K=5）：
    A1 碰回就进：之后某根最高价碰到 L，按 L 成交（开盘就在 L 上方按开盘价），出场从下一根开始算——他说「收复那一刻市价进」。
    A2 收盘收回：之后某根收盘 > L，下一根开盘进（主做法）。
    C  保守：A2 收回以后 15 根内回踩——最低价到 L + 0.05 ATR 以内、没跌破 X、收盘仍在 L 上方 = 更高的低点守住，下一根开盘进，止损这根最低点下方。
  止损：swing = X 下方 1 美分；half = 跌破那段的一半（L − 0.5×(L − X)），他说跌得太深时用。
  目标：poc = 入场时的 POC 全走；poc_half = POC 走一半、止损挪保本、另一半到入场时的 VAH（他的做法）；r2 = 2R 全走。
    POC 已经在入场价下面（没有空间）不做。最晚 15:59 收盘平。
  另外记两个过滤标记（不改变出手顺序）：big = 跌破那段有一根成交量 ≥ 前 20 根平均的 1.5 倍（代替「大单 / 激进」，没有逐笔数据）；
    rr2 = 到 VAH 的距离 ≥ 2 倍止损（他说至少要 2R）。
  他的规矩：同一天同一边止损 3 次就不再做；一次只拿一笔；议息日 13:50–14:20 不进（新闻前后不做）；时段 all = 10:00–15:30，am = 12:00 前。
  成本：正股每笔 0.01 倍日线 ATR（我们一贯口径）；另给「期货口径」0.002 倍 ATR（NQ 来回约 1 跳 + 手续费，按 NQ 日线 ATR 约 1.5% 估）。
  期权：intraday 的口径（平值、约 3 天到期、Black-Scholes、交易时间时钟、每边 1% 价差）。
  对照 rand：同一天、同一边、10:00–15:30 随机时间进，止损距离和真信号一样，目标距离一样（poc / poc_half 的两段、r2）。
  订单流（大单在买价 / 卖价成交、delta、吸收、冰山单）没有逐笔数据，测不了。规则没按数据调过参数。
数据：history_long.db（2019-01 起）+ history.db，只用完整交易日（390 根）。样本外 2024 起。
用法：vafail_bt.py              全部股票，写 data/.vafail_bt.pkl、报告/价值区上探下探失败回测_<日期>.md
      vafail_bt.py --test QQQ   只跑一只，打印主表
"""
import datetime as dt
import json
import sys
import zlib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import intraday   # noqa: E402

COST, COST_FUT = 0.01, 0.002
SKIP = {"ANT", "CRWV"}
SPLIT = "2024-01-01"
MIN_RISK = 0.02
OUT = HERE / "data" / ".vafail_bt.pkl"
BIN = 0.02
K_RECLAIM = 5
FIRST, OPEN30, LAST_AM, LAST_ALL = 600, 576, 720, 930        # 10:00、9:36、12:00、15:30（这根K开始的分钟）

ENTRIES = ("A1", "A2", "C")
STOPS = ("swing", "half")
TARGETS = ("poc", "poc_half", "r2")
VARIANTS = []                                                  # (入场, 止损, 目标, 时段来源, K)
for _e in ENTRIES:
    for _s in STOPS:
        if _e == "C" and _s == "half":
            continue
        for _t in TARGETS:
            VARIANTS.append((_e, _s, _t, "dev", K_RECLAIM))
MAIN = ("A2", "swing", "poc_half", "dev", K_RECLAIM)
for _k in (3, 10):
    VARIANTS.append(("A2", "swing", "poc_half", "dev", _k))
VARIANTS.append(("A2", "swing", "poc_half", "prev", K_RECLAIM))    # 9:36–10:00 用前一天价值区

FOMC = set()
try:
    FOMC = set(json.loads((HERE / "data" / "macro_events.json").read_text(encoding="utf-8"))["FOMC"])
except Exception:
    pass


# ================================================================ 成交量分布

def profiles(h, l, v, A):
    """一天 390 根 → 每根收盘后的 (VAL, VAH, POC)，以及整天的。"""
    base = l.min() - A * BIN
    b = A * BIN
    nb = int((h.max() - base) / b) + 2
    lo = np.clip(((l - base) / b).astype(int), 0, nb - 1)
    hi = np.clip(((h - base) / b).astype(int), 0, nb - 1)
    k = hi - lo + 1
    D = np.zeros((len(h), nb + 1))
    w = v / k
    rows = np.arange(len(h))
    np.add.at(D, (rows, lo), w)
    np.add.at(D, (rows, hi + 1), -w)
    M = np.cumsum(D[:, :nb], axis=1)
    CM = np.cumsum(M, axis=0)                                  # 每根收盘后的分布
    S = np.cumsum(CM, axis=1)                                  # 前缀和（按价格）
    n = len(h)
    val = np.full(n, np.nan); vah = np.full(n, np.nan); poc = np.full(n, np.nan)
    for t in range(n):
        s = S[t]
        T = s[-1]
        if T <= 0:
            continue
        s0 = np.r_[0.0, s[:-1]]                                # 第 i 格之前的累计
        j = np.searchsorted(s, s0 + 0.7 * T)                   # 从 i 开始最短到 j 能装下 70%
        j = np.minimum(j, nb - 1)
        width = j - np.arange(nb)
        width[s0 + 0.7 * T > T + 1e-9] = 10 ** 9
        i = int(np.argmin(width))
        val[t] = base + i * b
        vah[t] = base + (j[i] + 1) * b
        poc[t] = base + (int(np.argmax(CM[t])) + 0.5) * b
    return val, vah, poc


# ================================================================ 走一笔（做多口径）

def walk(o, h, l, c, e, px, stop, tgt, end):
    """从第 e 根（含）开始拿，止损 stop、目标 tgt（None = 没目标），到 end-1 根收盘平。同一根两边都碰算止损。"""
    BIG = 10 ** 9
    a = np.nonzero(l[e:end] <= stop)[0]
    s = a[0] if len(a) else BIG
    t = BIG
    if tgt is not None:
        a = np.nonzero(h[e:end] >= tgt)[0]
        t = a[0] if len(a) else BIG
    m = min(s, t)
    if m == BIG:
        return end - 1, c[end - 1], False
    k = e + m
    if s == m:
        return k, (o[k] if (k > e and o[k] < stop) else stop), False
    return k, (o[k] if (k > e and o[k] > tgt) else tgt), True


def exit_trade(o, h, l, c, e, px, stop, mode, poc, vah, end):
    """返回 [(出场根, 出场价, 权重)], 是否到第一目标。"""
    risk = px - stop
    if mode == "r2":
        x, p, hit = walk(o, h, l, c, e, px, stop, px + 2 * risk, end)
        return [(x, p, 1.0)], hit
    x1, p1, hit = walk(o, h, l, c, e, px, stop, poc, end)
    if mode == "poc":
        return [(x1, p1, 1.0)], hit
    if not hit:                                                 # poc_half：没到 POC，两半一起走
        return [(x1, p1, 1.0)], False
    if x1 + 1 >= end:
        return [(x1, p1, 1.0)], True
    x2, p2, _ = walk(o, h, l, c, x1 + 1, px, px, max(vah, poc), end)   # 另一半止损挪保本，看 VAH
    return [(x1, p1, 0.5), (x2, p2, 0.5)], True


def opt_ret(tmin, e, x, px_in, px_out, d, iv):
    T0 = (intraday.DTE_TRADING * 390 + 16 * 60 - tmin[e] + 1) / intraday.YEAR_MIN
    T1 = T0 - (tmin[x] - tmin[e] + 1) / intraday.YEAR_MIN
    p0, _ = intraday.bs(px_in, px_in, T0, iv, d == 1)
    p1, _ = intraday.bs(px_out, px_in, T1, iv, d == 1)
    p0, p1 = float(p0), float(p1)
    if p0 <= 0:
        return np.nan
    return p1 * (1 - intraday.HALF_SPREAD) / (p0 * (1 + intraday.HALF_SPREAD)) - 1


# ================================================================ 一天、一边

def candidates(o, h, l, c, v, val, vah, poc, tmin, A, src, K, pv):
    """找跌破 → 收回。src='dev' 用当天正在形成的分布（10:00 起）；'prev' 用前一天的 pv=(VAL, VAH, POC)（9:36–10:00）。
    返回每个跌破的记录（不管有没有收回，用来算收回比例）。"""
    n = len(c)
    out = []
    t0 = (FIRST - 570) if src == "dev" else (OPEN30 - 570)
    t1 = (LAST_ALL - 570) if src == "dev" else (FIRST - 570)
    vm = pd.Series(v).rolling(20, min_periods=5).mean().shift().values
    t = max(t0, 1)
    while t <= t1 and t < n - 1:
        if src == "dev":
            Lp, Lc = val[t - 1], val[t - 1]
            Lprev = val[t - 2] if t >= 2 else np.nan
        else:
            Lp = Lc = Lprev = pv[0]
        if not (np.isfinite(Lc) and np.isfinite(Lprev)) or not (c[t] < Lc and c[t - 1] >= Lprev):
            t += 1
            continue
        L = Lc
        X = l[t]
        big = bool(v[t] >= 1.5 * vm[t]) if np.isfinite(vm[t]) else False
        rec = dict(tb=t, L=L, big=big, a1=None, a2=None, c=None)
        for u in range(t + 1, min(t + K + 1, n - 1)):
            if rec["a1"] is None and h[u] >= L:
                rec["a1"] = (u, max(L, o[u]), min(X, l[u]))     # 碰回 L 那根；止损用到这根为止的最低
            X = min(X, l[u])
            big = big or (bool(v[u] >= 1.5 * vm[u]) if np.isfinite(vm[u]) else False)
            if c[u] > L:
                rec["a2"] = (u, X)
                for w in range(u + 1, min(u + 16, n - 1)):
                    if l[w] <= X:
                        break
                    if l[w] <= L + 0.05 * A and c[w] > L:
                        rec["c"] = (w, l[w])
                        break
                break
        rec["X"] = X
        rec["big"] = big
        out.append(rec)
        t = (rec["a2"][0] if rec["a2"] else t + 1) + 1 if rec["a2"] else t + 1
    return out


def run_side(o, h, l, c, v, val, vah, poc, tmin, A, iv, d, rng, date, pv, fomc):
    """做多口径的一天（做空已经取负）。返回成交记录。"""
    n = len(c)
    rows = []
    cache = {}
    for vi, (ent, stp, tg, src, K) in enumerate(VARIANTS):
        key = (src, K)
        if key not in cache:
            cache[key] = candidates(o, h, l, c, v, val, vah, poc, tmin, A, src, K, pv)
        busy, losses = -1, 0
        for rec in cache[key]:
            if losses >= 3:
                break
            if ent == "A1":
                if rec["a1"] is None:
                    continue
                u, px, X = rec["a1"]
                e = u + 1                                        # 出场从下一根算
                stop = X - 0.01 if stp == "swing" else rec["L"] - 0.5 * (rec["L"] - X)
                ref = u                                          # 用这根之前的分布当目标
            elif ent == "A2":
                if rec["a2"] is None:
                    continue
                u, X = rec["a2"]
                e = u + 1
                px = o[e]
                stop = X - 0.01 if stp == "swing" else rec["L"] - 0.5 * (rec["L"] - X)
                ref = u
            else:
                if rec["c"] is None:
                    continue
                w, lw = rec["c"]
                e = w + 1
                px = o[e]
                stop = lw - 0.01
                ref = w
            if e >= n - 1 or e <= busy:
                continue
            st = tmin[e] - 1
            if src == "dev" and (st < FIRST or st > LAST_ALL):
                continue
            if fomc and 830 <= st <= 860:
                continue
            if src == "dev":
                P, VH = poc[ref], vah[ref]
            else:
                P, VH = pv[2], pv[1]
            if not (px > stop) or not np.isfinite(P) or (tg != "r2" and P <= px):
                continue
            risk = px - stop
            legs, hit = exit_trade(o, h, l, c, e, px, stop, tg, P, VH, n)
            R = sum(wt * (p - px) for x, p, wt in legs) / risk
            op = sum(wt * opt_ret(tmin, e, x, px * d, p * d, d, iv) for x, p, wt in legs)
            busy = max(x for x, _, _ in legs)
            if R < 0 and not hit:
                losses += 1
            rr2 = (VH - px) / risk >= 2
            rows.append((vi, 0, date, st <= LAST_AM, d, risk / A, R, op, hit, rec["big"], rr2))
            # 随机对照：同一天同一边，随机时间，止损距离一样，目标距离一样
            lo_k, hi_k = FIRST - 570 + 1, LAST_ALL - 570 + 1
            r0 = int(rng.integers(lo_k, hi_k))
            rp = o[r0]
            rlegs, rhit = exit_trade(o, h, l, c, r0, rp, rp - risk, tg, rp + (P - px), rp + (VH - px), n)
            rR = sum(wt * (p - rp) for x, p, wt in rlegs) / risk
            rop = sum(wt * opt_ret(tmin, r0, x, rp * d, p * d, d, iv) for x, p, wt in rlegs)
            rows.append((vi, 1, date, (tmin[r0] - 1) <= LAST_AM, d, risk / A, rR, rop, rhit, rec["big"], rr2))
    # 描述统计：主做法口径的跌破 → 收回比例、收回后先到 POC 还是先到止损
    for rec in cache.get(("dev", K_RECLAIM), []):
        rows.append((-1, 0, date, tmin[rec["tb"]] - 1 <= LAST_AM, d, np.nan, float(rec["a2"] is not None), np.nan,
                     False, rec["big"], False))
    return rows


def run_code(code):
    df = intraday.load_1m(code)
    if df.empty:
        return code, None
    days = intraday.daily_from_1m(df)
    rng = np.random.default_rng(zlib.crc32(code.encode()))
    rows = []
    prev_full = None
    for dd, g in df.groupby(df.index.date):
        if len(g) != 390 or dd not in days.index:
            prev_full = None
            continue
        A, iv = float(days.loc[dd, "atr_prev"]), float(days.loc[dd, "iv"])
        o, h, l, c, v = (g[k].values for k in ("open", "high", "low", "close", "volume"))
        if not (A > 0 and iv > 0) or v.sum() <= 0:
            prev_full = None
            continue
        val, vah, poc = profiles(h, l, v, A)
        tmin = (g.index.hour.values * 60 + g.index.minute.values).astype(int)
        date = str(dd)
        fomc = date in FOMC
        for d in (1, -1):
            if d == 1:
                args = (o, h, l, c, v, val, vah, poc)
                pv = prev_full
            else:
                args = (-o, -l, -h, -c, v, -vah, -val, -poc)
                pv = None if prev_full is None else (-prev_full[1], -prev_full[0], -prev_full[2])
            if pv is None:
                pv = (np.nan, np.nan, np.nan)
            rows += run_side(*args, tmin, A, iv, d, rng, date, pv, fomc)
        prev_full = (val[-1], vah[-1], poc[-1])
    if not rows:
        return code, None
    t = pd.DataFrame(rows, columns=["vid", "rand", "date", "am", "d", "risk_atr", "R", "opt", "hit", "big", "rr2"])
    desc = t[t.vid == -1].groupby(["date", "am", "d", "big"], as_index=False).agg(n=("R", "size"), reclaim=("R", "sum"))
    desc["code"] = code
    t = t[t.vid >= 0].copy()
    t["ok"] = t.risk_atr >= MIN_RISK
    t["Rn"] = t.R - COST / t.risk_atr
    t["Rf"] = t.R - COST_FUT / t.risk_atr
    t["Rn_c"] = t.Rn.clip(-20, None)
    t["win"] = (t.R > 0).astype(int)
    t["hit"] = t.hit.astype(int)
    t["has_opt"] = t.opt.notna().astype(int)
    t["opt"] = t.opt.fillna(0.0)
    t["n"] = 1
    g = t.groupby(["vid", "rand", "date", "am", "d", "ok", "big", "rr2"], as_index=False)[
        ["n", "R", "Rn", "Rf", "Rn_c", "opt", "has_opt", "win", "hit", "risk_atr"]].sum()
    g["code"] = code
    return code, (g, desc)


def run(codes=None, log=print):
    codes = codes or [c for c in intraday.all_codes() if c not in SKIP]
    parts, descs = [], []
    with ProcessPoolExecutor(max_workers=8) as ex:
        for code, res in ex.map(run_code, codes):
            if res is not None:
                parts.append(res[0]); descs.append(res[1])
                log(f"{code}: {int(res[0][(res[0].rand == 0) & (res[0].vid == 0)].n.sum())} 笔（第一组）")
    df = pd.concat(parts, ignore_index=True)
    ds = pd.concat(descs, ignore_index=True)
    pd.to_pickle((df, ds), OUT)
    return df, ds


# ================================================================ 汇总

def _ci(g, col, ncol="n"):
    s = g.groupby("date")[[col, ncol]].sum()
    s = s[s[ncol] > 0]
    if s[ncol].sum() == 0:
        return np.nan, np.nan, np.nan
    m = s[col].sum() / s[ncol].sum()
    per = s[col] / s[ncol]
    w = s[ncol] / s[ncol].sum()
    se = np.sqrt(((per - m) ** 2 * w ** 2).sum()) if len(per) > 1 else np.nan
    return m, m - 1.96 * se, m + 1.96 * se


def _stats(g):
    n = int(g.n.sum())
    if n < 20:
        return None
    m, lo, hi = _ci(g, "Rn")
    om, olo, ohi = _ci(g, "opt", "has_opt") if g.has_opt.sum() > 20 else (np.nan,) * 3
    return dict(n=n, days=int(g.date.nunique()), R=g.R.sum() / n, Rn=m, Rn_lo=lo, Rn_hi=hi, Rf=g.Rf.sum() / n,
                win=g.win.sum() / n, hit=g.hit.sum() / n, risk_atr=g.risk_atr.sum() / n, opt=om, opt_lo=olo, opt_hi=ohi,
                long=g[g.d == 1].Rn.sum() / max(g[g.d == 1].n.sum(), 1), short=g[g.d == -1].Rn.sum() / max(g[g.d == -1].n.sum(), 1))


UNIV = {"index": ("QQQ", "SPY"), "QQQ": ("QQQ",), "SPY": ("SPY",)}


def summary(df):
    df = df[df.ok].copy()
    df["oos"] = df.date >= SPLIT
    df["year"] = df.date.str[:4]
    out = []
    for uname in ("index", "stocks", "all", "QQQ"):
        if uname == "stocks":
            gu = df[~df.code.isin(["QQQ", "SPY"])]
        elif uname == "all":
            gu = df
        else:
            gu = df[df.code.isin(UNIV[uname])]
        for vi, v in enumerate(VARIANTS):
            for rnd in (0, 1):
                g0 = gu[(gu.vid == vi) & (gu.rand == rnd)]
                if not len(g0):
                    continue
                for flt in ("all", "am", "big", "rr2"):
                    g1 = {"all": g0, "am": g0[g0.am], "big": g0[g0.big], "rr2": g0[g0.rr2]}[flt]
                    rec = dict(univ=uname, vid=vi, rand=rnd, flt=flt, full=_stats(g1), ins=_stats(g1[~g1.oos]), oos=_stats(g1[g1.oos]))
                    if flt == "all" and v == MAIN:
                        rec["years"] = {y: (lambda s: s and dict(n=s["n"], Rn=s["Rn"], R=s["R"], opt=s["opt"]))(_stats(gy))
                                        for y, gy in g1.groupby("year")}
                    out.append(rec)
    return out


def describe(ds, df):
    """跌破以后 K 根内收回的比例；主做法收回后先到 POC 的比例（= 到目标比例）。"""
    res = {}
    for uname, sel in (("index", ds.code.isin(["QQQ", "SPY"])), ("stocks", ~ds.code.isin(["QQQ", "SPY"]))):
        x = ds[sel]
        res[uname] = dict(breaks=int(x.n.sum()), reclaim=float(x.reclaim.sum() / max(x.n.sum(), 1)))
    return res


ENAME = {"A1": "碰回就进（按 VAL/VAH 价成交）", "A2": "收盘收回、下一根进", "C": "保守：回踩守住再进"}
SNAME = {"swing": "突破段极值外", "half": "突破段一半"}
TNAME = {"poc": "POC 全走", "poc_half": "POC 走一半 + 保本看另一侧", "r2": "2R"}


def vname(v):
    e, s, t, src, k = v
    extra = []
    if k != K_RECLAIM:
        extra.append(f"{k} 根内收回")
    if src == "prev":
        extra.append("9:36–10:00 用前一天价值区")
    return f"{ENAME[e]} · {SNAME[s]} · {TNAME[t]}" + (f"（{'，'.join(extra)}）" if extra else "")


def _f(x, pct=False):
    if x is None or x != x:
        return "—"
    return f"{x * 100:+.1f}%" if pct else f"{x:+.3f}"


def report(s, desc, path=None):
    import version
    ver = version.get()
    today = dt.date.today().isoformat()
    path = path or (HERE.parent / "报告" / f"价值区上探下探失败回测_{today}.md")
    idx = {(r["univ"], r["vid"], r["rand"], r["flt"]): r for r in s}
    mi = VARIANTS.index(MAIN)
    L = [f"# Yush「价值区上探 / 下探失败」回测 · {today}", "",
         f"玉衡 {ver} · `程序/vafail_bt.py`（规则口径写在程序开头）· 学习笔记 `报告/Yush订单流合集学习_2026-11-30.md`", "",
         "1 分钟K 2019-01 起；QQQ / SPY 代替他做的 NQ / ES，另测其他自选股。多空都做，10:00–15:30 进场、收盘前平。",
         f"只算止损 ≥ {MIN_RISK} 倍日线 ATR 的笔。R = 每笔以止损距离为 1；「扣成本 R」扣 0.01 倍日线 ATR（正股口径），"
         "「期货口径」扣 0.002 倍 ATR。期权 = 平值约 3 天到期模型估算，扣价差。95% 区间按日期聚合。样本外 = 2024 起。",
         "**测不了的**：订单流（大单、delta、吸收）。「big」只用成交量放大代替。", ""]
    L += ["## 跌破 / 突破价值区之后，5 根内收回的比例", "",
          f"- QQQ / SPY：{desc['index']['breaks']} 次跌破或突破，{desc['index']['reclaim']:.0%} 在 5 根内收盘收回。",
          f"- 其他股票：{desc['stocks']['breaks']} 次，{desc['stocks']['reclaim']:.0%} 收回。", ""]
    for uname, title in (("index", "QQQ + SPY（他做的指数）"), ("stocks", "其他自选股")):
        L += [f"## {title}", "",
              "| 做法 | 笔数 | 胜率 | 到第一目标 | 毛 R | 期货口径 R | 扣成本 R（95% 区间） | 期权每笔 | 随机：扣成本 R | 随机：期权 | 2019–2023 R | 2024 起 R | 2024 起期权 |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for vi, v in enumerate(VARIANTS):
            r, rr = idx.get((uname, vi, 0, "all")), idx.get((uname, vi, 1, "all"))
            if not r or not r["full"]:
                continue
            a, ra = r["full"], (rr["full"] if rr else None)
            i_, o_ = r["ins"], r["oos"]
            mark = "**" if vi == mi else ""
            L.append(f"| {mark}{vname(v)}{mark} | {a['n']} | {a['win']:.0%} | {a['hit']:.0%} | {_f(a['R'])} | {_f(a['Rf'])} | "
                     f"{_f(a['Rn'])}（{_f(a['Rn_lo'])} ~ {_f(a['Rn_hi'])}） | {_f(a['opt'], True)} | "
                     f"{_f(ra['Rn']) if ra else '—'} | {_f(ra['opt'], True) if ra else '—'} | "
                     f"{_f(i_['Rn']) if i_ else '—'} | {_f(o_['Rn']) if o_ else '—'} | {_f(o_['opt'], True) if o_ else '—'} |")
        L.append("")
        L += [f"### {title}：主做法加过滤", "",
              "| 过滤 | 笔数 | 胜率 | 毛 R | 期货口径 R | 扣成本 R（95% 区间） | 期权每笔 | 随机：扣成本 R | 2024 起 R |", "|---|---|---|---|---|---|---|---|---|"]
        for flt, fn in (("all", "不过滤"), ("am", "只做 12:00 前"), ("big", "突破段成交量放大（代替大单）"), ("rr2", "到另一侧 ≥ 2R")):
            r, rr = idx.get((uname, mi, 0, flt)), idx.get((uname, mi, 1, flt))
            if not r or not r["full"]:
                continue
            a = r["full"]
            ra = rr["full"] if rr else None
            L.append(f"| {fn} | {a['n']} | {a['win']:.0%} | {_f(a['R'])} | {_f(a['Rf'])} | {_f(a['Rn'])}（{_f(a['Rn_lo'])} ~ {_f(a['Rn_hi'])}） | "
                     f"{_f(a['opt'], True)} | {_f(ra['Rn']) if ra else '—'} | {_f(r['oos']['Rn']) if r['oos'] else '—'} |")
        L.append("")
    r = idx.get(("index", mi, 0, "all"))
    if r and r.get("years"):
        L += ["## 主做法逐年（QQQ + SPY）", "", "| 年 | 笔数 | 毛 R | 扣成本 R | 期权 |", "|---|---|---|---|---|"]
        for y, x in sorted(r["years"].items()):
            if x:
                L.append(f"| {y} | {x['n']} | {_f(x['R'])} | {_f(x['Rn'])} | {_f(x['opt'], True)} |")
        L.append("")
    Path(path).write_text("\n".join(L) + "\n", encoding="utf-8")
    return path


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0] == "--test":
        code = args[1] if len(args) > 1 else "QQQ"
        _, (g, ds) = run_code(code)
        g = g[g.ok]
        print(f"{code}：跌破 / 突破 {int(ds.n.sum())} 次，5 根内收回 {ds.reclaim.sum() / ds.n.sum():.0%}")
        for vi, v in enumerate(VARIANTS):
            for rnd in (0, 1):
                x = g[(g.vid == vi) & (g.rand == rnd)]
                if x.n.sum():
                    n = x.n.sum()
                    print(("随机 " if rnd else "信号 ") + vname(v), int(n), f"胜率 {x.win.sum() / n:.0%} 到目标 {x.hit.sum() / n:.0%}",
                          f"R {x.R.sum() / n:+.3f} 期货 {x.Rf.sum() / n:+.3f} 扣成本 {x.Rn.sum() / n:+.3f} 期权 {x.opt.sum() / max(x.has_opt.sum(), 1) * 100:+.1f}%")
        sys.exit(0)
    df, ds = run()
    s = summary(df)
    desc = describe(ds, df)
    (HERE / "data" / ".vafail_bt_summary.json").write_text(json.dumps(dict(s=s, desc=desc), ensure_ascii=False, indent=1, default=float),
                                                         encoding="utf-8")
    print(int(df[(df.rand == 0)].n.sum()), "笔 ->", OUT)
    print("报告 ->", report(s, desc))
