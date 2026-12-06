# -*- coding: utf-8 -*-
"""玉衡策略库（stratlib.py）用的指标、日线数据（Bars）、持仓状态机和 34 条日线策略（STRATEGIES）。"""
from __future__ import annotations

import math


START = "2017-01-01"   # 日线从 2016-11 开始，前 260 根用来算 200 日线等指标，实际回测约从 2017-11 起


# ================================================================ 指标

def sma(x, n):
    out, s = [None] * len(x), 0.0
    for i, v in enumerate(x):
        s += v
        if i >= n:
            s -= x[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def ema(x, n):
    k, out, e = 2 / (n + 1), [], None
    for v in x:
        e = v if e is None else e + k * (v - e)
        out.append(e)
    return out


def wilder(x, n):
    out, a = [], None
    for v in x:
        a = v if a is None else (a * (n - 1) + v) / n
        out.append(a)
    return out


def stdev(x, n):
    out = [None] * len(x)
    for i in range(n - 1, len(x)):
        w = x[i - n + 1:i + 1]
        m = sum(w) / n
        out[i] = math.sqrt(sum((v - m) ** 2 for v in w) / n)
    return out


def rsi(c, n):
    up = [0.0] + [max(c[i] - c[i - 1], 0) for i in range(1, len(c))]
    dn = [0.0] + [max(c[i - 1] - c[i], 0) for i in range(1, len(c))]
    au, ad = wilder(up, n), wilder(dn, n)
    return [None if i < n else (100.0 if ad[i] == 0 else 100 - 100 / (1 + au[i] / ad[i])) for i in range(len(c))]


def true_range(h, l, c):
    return [h[0] - l[0]] + [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(1, len(c))]


def atr(h, l, c, n=14):
    return wilder(true_range(h, l, c), n)


def adx(h, l, c, n=14):
    pdm = [0.0] + [max(h[i] - h[i - 1], 0) if h[i] - h[i - 1] > l[i - 1] - l[i] else 0.0 for i in range(1, len(c))]
    mdm = [0.0] + [max(l[i - 1] - l[i], 0) if l[i - 1] - l[i] > h[i] - h[i - 1] else 0.0 for i in range(1, len(c))]
    tr = wilder(true_range(h, l, c), n)
    p, m = wilder(pdm, n), wilder(mdm, n)
    pdi = [100 * p[i] / tr[i] if tr[i] else 0 for i in range(len(c))]
    mdi = [100 * m[i] / tr[i] if tr[i] else 0 for i in range(len(c))]
    dx = [100 * abs(pdi[i] - mdi[i]) / (pdi[i] + mdi[i]) if pdi[i] + mdi[i] else 0 for i in range(len(c))]
    return wilder(dx, n), pdi, mdi


def kdj(h, l, c, n=9):
    k = d = 50.0
    K, D = [], []
    for i in range(len(c)):
        lo, hi = min(l[max(0, i - n + 1):i + 1]), max(h[max(0, i - n + 1):i + 1])
        rsv = 50.0 if hi == lo else (c[i] - lo) / (hi - lo) * 100
        k = 2 / 3 * k + 1 / 3 * rsv
        d = 2 / 3 * d + 1 / 3 * k
        K.append(k)
        D.append(d)
    return K, D


def wma(x, n):
    out = [None] * len(x)
    w = n * (n + 1) / 2
    for i in range(n - 1, len(x)):
        seg = x[i - n + 1:i + 1]
        if None in seg:
            continue
        out[i] = sum(v * (k + 1) for k, v in enumerate(seg)) / w
    return out


def hma(x, n):
    a, b = wma(x, n // 2), wma(x, n)
    diff = [None if a[i] is None or b[i] is None else 2 * a[i] - b[i] for i in range(len(x))]
    first = next(i for i, v in enumerate(diff) if v is not None)
    tail = wma(diff[first:], int(math.sqrt(n)))
    return [None] * first + tail


def psar(h, l, step=0.02, mx=0.2):
    n = len(h)
    up, sar, ep, af = True, l[0], h[0], step
    out, trend = [sar], [True]
    for i in range(1, n):
        sar = sar + af * (ep - sar)
        if up:
            sar = min(sar, l[i - 1], l[i - 2] if i > 1 else l[i - 1])
            if l[i] < sar:
                up, sar, ep, af = False, ep, l[i], step
            elif h[i] > ep:
                ep, af = h[i], min(af + step, mx)
        else:
            sar = max(sar, h[i - 1], h[i - 2] if i > 1 else h[i - 1])
            if h[i] > sar:
                up, sar, ep, af = True, ep, h[i], step
            elif l[i] < ep:
                ep, af = l[i], min(af + step, mx)
        out.append(sar)
        trend.append(up)
    return out, trend


def supertrend(h, l, c, n=10, m=3.0):
    a = atr(h, l, c, n)
    up_b, dn_b, line, trend = [], [], [], []
    for i in range(len(c)):
        mid = (h[i] + l[i]) / 2
        ub, lb = mid + m * a[i], mid - m * a[i]
        if i:
            lb = max(lb, dn_b[-1]) if c[i - 1] > dn_b[-1] else lb
            ub = min(ub, up_b[-1]) if c[i - 1] < up_b[-1] else ub
            t = trend[-1]
            if t and c[i] < dn_b[-1]:
                t = False
            elif not t and c[i] > up_b[-1]:
                t = True
        else:
            t = True
        up_b.append(ub)
        dn_b.append(lb)
        trend.append(t)
        line.append(lb if t else ub)
    return line, trend


def atr_trail(c, a, m):
    """收盘价版 ATR 追踪线：在价格下方 m×ATR，只上不下；收盘跌破就翻空（反之亦然）。"""
    line, trend = [c[0] - m * a[0]], [True]
    for i in range(1, len(c)):
        prev, t = line[-1], trend[-1]
        if t:
            if c[i] < prev:
                t, nl = False, c[i] + m * a[i]
            else:
                nl = max(prev, c[i] - m * a[i])
        else:
            if c[i] > prev:
                t, nl = True, c[i] - m * a[i]
            else:
                nl = min(prev, c[i] + m * a[i])
        line.append(nl)
        trend.append(t)
    return line, trend


def roll_max(x, n):
    return [max(x[max(0, i - n + 1):i + 1]) for i in range(len(x))]


def roll_min(x, n):
    return [min(x[max(0, i - n + 1):i + 1]) for i in range(len(x))]


def trailing_pct(x, n=252):
    """x[i] 在过去 n 天里的分位（0~1），只用过去数据。"""
    out = [None] * len(x)
    for i in range(len(x)):
        if x[i] is None or i < 60:
            continue
        w = [v for v in x[max(0, i - n + 1):i + 1] if v is not None]
        out[i] = sum(v <= x[i] for v in w) / len(w)
    return out


class Bars:
    """一只标的的日线 + 按需计算、缓存的指标。"""

    def __init__(self, rows, vix=None):
        self.d = [r["date"] for r in rows]
        self.o = [r["open"] for r in rows]
        self.h = [r["high"] for r in rows]
        self.l = [r["low"] for r in rows]
        self.c = [r["close"] for r in rows]
        self.v = [r.get("volume", 0) for r in rows]
        self.n = len(self.c)
        vix = vix or {}
        last = None
        self.vix = []
        for day in self.d:
            last = vix.get(day, last)
            self.vix.append(last)
        self._k = {}

    def get(self, key, fn):
        if key not in self._k:
            self._k[key] = fn()
        return self._k[key]

    def sma(self, n): return self.get(("sma", n), lambda: sma(self.c, n))
    def ema(self, n): return self.get(("ema", n), lambda: ema(self.c, n))
    def rsi(self, n): return self.get(("rsi", n), lambda: rsi(self.c, n))
    def atr(self, n=14): return self.get(("atr", n), lambda: atr(self.h, self.l, self.c, n))
    def std(self, n): return self.get(("std", n), lambda: stdev(self.c, n))
    def adx(self): return self.get(("adx",), lambda: adx(self.h, self.l, self.c, 14))
    def kdj(self): return self.get(("kdj",), lambda: kdj(self.h, self.l, self.c, 9))
    def hma(self, n): return self.get(("hma", n), lambda: hma(self.c, n))
    def psar(self): return self.get(("psar",), lambda: psar(self.h, self.l))
    def st(self): return self.get(("st",), lambda: supertrend(self.h, self.l, self.c, 10, 3.0))
    def hh(self, n): return self.get(("hh", n), lambda: roll_max(self.h, n))
    def ll(self, n): return self.get(("ll", n), lambda: roll_min(self.l, n))
    def chand(self): return self.get(("chand",), lambda: [self.hh(22)[i] - 3 * self.atr(22)[i] for i in range(self.n)])

    def boll(self, n=20, k=2.0):
        def f():
            m, s = self.sma(n), self.std(n)
            return ([None if m[i] is None else m[i] + k * s[i] for i in range(self.n)], m,
                    [None if m[i] is None else m[i] - k * s[i] for i in range(self.n)])
        return self.get(("boll", n, k), f)

    def macd(self):
        def f():
            dif = [a - b for a, b in zip(ema(self.c, 12), ema(self.c, 26))]
            return dif, ema(dif, 9)
        return self.get(("macd",), f)

    def wvf(self):
        """Williams VIX Fix：离 22 天最高收盘跌了多深（恐慌度）。"""
        def f():
            hc = roll_max(self.c, 22)
            return [(hc[i] - self.l[i]) / hc[i] * 100 for i in range(self.n)]
        return self.get(("wvf",), f)

    def start_index(self, start=START, warm=260):
        return max(warm, next(i for i, t in enumerate(self.d) if t >= start))


# ================================================================ 统一的执行器：收盘出信号 → 次日开盘成交

def machine(b: Bars, target, start=None):
    """target(i, pos) 返回收盘后想要的仓位：1 多 / 0 空仓 / -1 空。
    pos 是当前持仓 dict（含 side/e/entry/sig/hi/lo/days，以及策略自己存的状态）。
    返回 (trades, 当前持仓, 明天开盘待执行的目标仓位或 None)。"""
    n = b.n
    start = b.start_index() if start is None else start
    trades, pos, pending = [], None, None
    for i in range(start, n):
        if pos and i >= pos["e"]:
            pos["hi"] = max(pos["hi"], b.h[i])
            pos["lo"] = min(pos["lo"], b.l[i])
            pos["hc"] = max(pos["hc"], b.c[i])
            pos["days"] = i - pos["e"] + 1
        want = target(i, pos)
        cur = pos["side"] if pos else 0
        if want == cur:
            continue
        if i == n - 1:
            pending = want
            break
        x = i + 1
        if pos:
            trades.append(_trade(pos, x, b.o[x]))
            pos = None
        if want:
            pos = {"side": want, "e": x, "entry": b.o[x], "sig": i, "hi": b.o[x], "lo": b.o[x],
                   "hc": b.o[x], "days": 0}
    return trades, pos, pending


def _trade(pos, x, px, open_=False):
    return {"side": pos["side"], "e": pos["e"], "entry": pos["entry"], "x": x, "exit": px, "open": open_}


def state_rule(enter, exit_, side=1):
    """把「入场条件 / 出场条件」写成 target 函数。"""
    def t(i, pos):
        if pos is None:
            return side if enter(i) else 0
        return 0 if exit_(i, pos) else side
    return t


def flip_rule(direction):
    """direction(i) → 1/0/-1，直接就是目标仓位。"""
    return lambda i, pos: direction(i)


# ================================================================ 策略定义

def s_buyhold(b):
    return machine(b, lambda i, p: 1)


def s_ma_cross(b):
    f, s = b.sma(10), b.sma(20)
    return machine(b, flip_rule(lambda i: 1 if f[i] > s[i] else 0))


def s_ema_cross(b):
    f, s = b.ema(10), b.ema(20)
    return machine(b, flip_rule(lambda i: 1 if f[i] > s[i] else 0))


def s_macd(b):
    dif, dea = b.macd()
    return machine(b, flip_rule(lambda i: 1 if dif[i] > dea[i] else 0))


def s_ma200(b):
    s = b.sma(200)
    return machine(b, flip_rule(lambda i: 1 if b.c[i] > s[i] else 0))


def s_tsmom(b):
    return machine(b, flip_rule(lambda i: 1 if b.c[i] > b.c[i - 252] else 0))


def s_kunge(b):
    """坤哥期权价差规则在正股上的翻译：出信号就按方向持有 30 个交易日（≈ 45DTE 到 14DTE 的持有期）。"""
    m5, m10, m20, m60, m120, r = b.sma(5), b.sma(10), b.sma(20), b.sma(60), b.sma(120), b.rsi(14)

    def sig(i):
        above = b.c[i] > m120[i]
        if above and (r[i] <= 35 or (m5[i] > m10[i] > m20[i] > m60[i] and r[i] < 65)):
            return 1
        if not above and (r[i] >= 65 or (m5[i] < m10[i] < m20[i] < m60[i] and r[i] > 35)):
            return -1
        return 0

    def t(i, pos):
        if pos is None:
            return sig(i)
        return 0 if pos["days"] >= 30 else pos["side"]
    return machine(b, t)


def s_rsi35(b):
    r = b.rsi(14)
    return machine(b, state_rule(lambda i: r[i] <= 35, lambda i, p: p["days"] >= 20))


def s_supertrend(b):
    _, tr = b.st()
    return machine(b, flip_rule(lambda i: 1 if tr[i] else 0))


def s_atr_trail(b):
    line, tr = b.get(("atrtrail", 1), lambda: atr_trail(b.c, b.atr(14), 1.0))
    return machine(b, flip_rule(lambda i: 1 if tr[i] else 0))


def s_chandelier(b):
    ch = b.chand()
    lo_line = [b.ll(22)[i] + 3 * b.atr(22)[i] for i in range(b.n)]
    state = {"t": 1}

    def d(i):
        if b.c[i] < ch[i - 1]:
            state["t"] = 0
        elif b.c[i] > lo_line[i - 1]:
            state["t"] = 1
        return state["t"]
    return machine(b, flip_rule(d))


def s_psar(b):
    _, tr = b.psar()
    return machine(b, flip_rule(lambda i: 1 if tr[i] else 0))


def s_hma(b):
    h = b.hma(40)
    return machine(b, flip_rule(lambda i: 1 if h[i] > h[i - 2] else 0))


def s_adx(b):
    ad, p, m = b.adx()
    return machine(b, state_rule(lambda i: ad[i] >= 25 and p[i] > m[i], lambda i, pos: ad[i] < 20 or m[i] > p[i]))


def _turtle(b, n_in, n_out):
    hh, ll = b.hh(n_in), b.ll(n_in)
    xh, xl = b.hh(n_out), b.ll(n_out)
    a = b.atr(20)

    def t(i, pos):
        if pos is None:
            if b.c[i] > hh[i - 1]:
                return 1
            if b.c[i] < ll[i - 1]:
                return -1
            return 0
        s = pos["side"]
        n0 = a[pos["sig"]]
        if s == 1 and (b.c[i] < xl[i - 1] or b.c[i] < pos["entry"] - 2 * n0):
            return 0
        if s == -1 and (b.c[i] > xh[i - 1] or b.c[i] > pos["entry"] + 2 * n0):
            return 0
        return s
    return machine(b, t)


def s_turtle20(b): return _turtle(b, 20, 10)
def s_turtle55(b): return _turtle(b, 55, 20)


def s_boll_break(b):
    up, mid, _ = b.boll()
    return machine(b, state_rule(lambda i: b.c[i] > up[i], lambda i, p: b.c[i] < mid[i]))


def s_box_break(b):
    m = b.sma(20)
    return machine(b, state_rule(lambda i: b.c[i] > m[i] * 1.03, lambda i, p: b.c[i] < m[i]))


def s_box_bottom(b):
    m = b.sma(20)
    return machine(b, state_rule(lambda i: b.c[i] <= m[i] * 0.97, lambda i, p: b.c[i] >= m[i] * 1.03))


def s_boll_bottom(b):
    up, _, lo = b.boll()
    return machine(b, state_rule(lambda i: b.c[i] <= lo[i], lambda i, p: b.c[i] >= up[i]))


def s_rsi_30_70(b):
    r = b.rsi(14)
    return machine(b, state_rule(lambda i: r[i] < 30, lambda i, p: r[i] > 70))


def s_rsi2(b):
    r, s200, s5 = b.rsi(2), b.sma(200), b.sma(5)
    return machine(b, state_rule(lambda i: b.c[i] > s200[i] and r[i] < 10, lambda i, p: b.c[i] > s5[i]))


def s_kdj(b):
    K, D = b.kdj()
    return machine(b, state_rule(lambda i: K[i] < 20 and D[i] < 20 and K[i - 1] <= D[i - 1] and K[i] > D[i],
                                 lambda i, p: K[i] > 80 and D[i] > 80 and K[i - 1] >= D[i - 1] and K[i] < D[i]))


def s_rsi_dual(b):
    f, s = b.rsi(6), b.rsi(24)
    return machine(b, state_rule(lambda i: f[i] < 50 and s[i] < 50 and f[i - 1] <= s[i - 1] and f[i] > s[i],
                                 lambda i, p: f[i] > 50 and s[i] > 50 and f[i - 1] >= s[i - 1] and f[i] < s[i]))


def s_panic(b):
    w = b.wvf()
    m, sd = sma(w, 20), stdev(w, 20)
    mx = roll_max(w, 50)

    def enter(i):
        return w[i] >= m[i] + 2 * sd[i] or w[i] >= 0.85 * mx[i - 1]

    def exit_(i, p):
        return w[i] < m[i] or b.c[i] <= p["entry"] * 0.95 or b.c[i] >= p["entry"] * 1.15
    return machine(b, state_rule(enter, exit_))


def s_bear_trend(b):
    e20, e21, e55, e144 = b.ema(20), b.ema(21), b.ema(55), b.ema(144)
    return machine(b, state_rule(lambda i: e21[i] < e55[i] < e144[i] and b.c[i] < e20[i],
                                 lambda i, p: b.c[i] > e20[i], side=-1))


def s_ma200_short(b):
    s = b.sma(200)
    return machine(b, flip_rule(lambda i: -1 if b.c[i] < s[i] else 0))


def s_boll_upper_short(b):
    up, mid, _ = b.boll()
    return machine(b, state_rule(lambda i: b.c[i] >= up[i], lambda i, p: b.c[i] <= mid[i], side=-1))


# ---- 用到以前写好的回测模块（盘中止损 / 止盈的打法）

def _from_pa(name):
    def f(b: Bars, rows):
        import pa_backtest as pa
        pb = pa.Bars(rows)
        fn = pa.SIGNALS[name][1]
        ts = pa.simulate(pb, fn, START)
        trades = []
        n = b.n
        pos = None
        for t in ts:
            tr = {"side": 1 if t["side"] == "long" else -1, "e": t["i_entry"], "entry": t["entry"],
                  "x": t["i_exit"], "exit": t["exit"], "open": False}
            if t["reason"] == "到时平仓" and t["i_exit"] == n - 1 and t["i_entry"] + pa.MAX_DAYS - 1 > n - 1:
                tr["open"] = True
                pos = {"side": tr["side"], "e": tr["e"], "entry": tr["entry"], "days": n - tr["e"]}
            trades.append(tr)
        s = fn(pb, n - 1) if pos is None else None
        pending = (1 if s[0] == "long" else -1) if s else None
        if pos:
            trades = trades[:-1]
        return trades, pos, pending
    return f


def _from_h2(sides):
    def f(b: Bars, rows):
        import h2_backtest as h2
        ts = h2.run_h2(h2.Series(rows), START, False, sides=sides)
        trades, pos = [], None
        for t in ts:
            tr = {"side": 1 if t["side"] == "long" else -1, "e": t["e"], "entry": t["entry"],
                  "x": t["x"], "exit": t["exit"], "open": False}
            if t["why"] == "数据结束":
                pos = {"side": tr["side"], "e": tr["e"], "entry": tr["entry"], "days": b.n - tr["e"]}
            else:
                trades.append(tr)
        return trades, pos, None
    return f


FAMILIES = {
    "benchmark": "基准",
    "trend": "趋势跟踪",
    "breakout": "突破",
    "meanrev": "均值回归 / 低吸",
    "pa": "价格行为",
    "bear": "看跌 / 做空",
}

# fit：按规则本身的设计意图，它「应该」适合哪些行情（不是回测挑出来的）
STRATEGIES = [
    dict(id="buyhold", name="买入持有", family="benchmark", dir="多", source="基准", fn=s_buyhold,
         fit=["up_strong", "up_mild"],
         entry="第一天买入，一直不卖。", exit="不卖。", stop="无。",
         fears="长期熊市（2000–2002、2008 这类，回撤 50% 以上、几年才回本）。",
         options="长期看涨：远月深度实值看涨期权（LEAPS）可近似持股，但有时间损耗。"),
    dict(id="kunge", name="坤哥规则（MA120 + RSI）", family="trend", dir="多空", source="期权坤哥", fn=s_kunge,
         fit=["up_mild", "up_strong", "down_mild", "down_strong"],
         entry="站上 MA120 且（RSI ≤ 35 或 均线多头排列且 RSI < 65）→ 看涨；跌破 MA120 镜像 → 看跌。",
         exit="正股版：持有 30 个交易日（≈ 期权从 45DTE 拿到 14DTE）。", stop="期权版：价差亏 50% 止损、赚 50% 止盈、14DTE 平仓。",
         fears="震荡市（信号来回切换）；期权版还怕买卖价差和小预算。",
         options="原版用 45 天左右的牛市看涨价差 / 熊市看跌价差（价差要保证金账户和价差权限）。"),
    dict(id="ma_cross", name="均线金叉（10/20）", family="trend", dir="多", source="VicAlpha E01", fn=s_ma_cross,
         fit=["up_strong", "up_mild"],
         entry="10 日线上穿 20 日线。", exit="10 日线下穿 20 日线（死叉就是止损）。", stop="无单独止损。",
         fears="窄幅震荡：两线缠绕、反复金叉死叉。", options="金叉后买 30–60 天、Delta 0.5 左右的看涨期权。"),
    dict(id="ema_cross", name="EMA 金叉（10/20）", family="trend", dir="多", source="VicAlpha E03", fn=s_ema_cross,
         fit=["up_strong", "up_mild"],
         entry="EMA10 上穿 EMA20（近期价格权重更大，更灵敏）。", exit="EMA10 下穿 EMA20。", stop="无单独止损。",
         fears="窄幅震荡。", options="同上。"),
    dict(id="macd", name="MACD 金叉（12/26/9）", family="trend", dir="多", source="VicAlpha E03", fn=s_macd,
         fit=["up_strong", "up_mild"],
         entry="DIF 上穿 DEA。", exit="DIF 下穿 DEA。", stop="无单独止损。",
         fears="窄幅震荡：快慢线贴得最紧，磨损最重。", options="同上。"),
    dict(id="ma200", name="200 日线过滤", family="trend", dir="多", source="主流（Faber 等）", fn=s_ma200,
         fit=["up_strong", "up_mild"],
         entry="收盘站上 200 日线。", exit="收盘跌破 200 日线。", stop="无单独止损。",
         fears="在 200 日线附近来回穿（2018、2022 年那种）。",
         options="作为大方向过滤：线上只考虑看涨结构，线下只考虑看跌 / 观望。"),
    dict(id="tsmom", name="12 个月时间序列动量", family="trend", dir="多", source="学术（Moskowitz 等）", fn=s_tsmom,
         fit=["up_strong", "up_mild"],
         entry="收盘高于 252 个交易日前。", exit="收盘低于 252 个交易日前。", stop="无单独止损。",
         fears="V 形反转（2020 年 3 月那种），信号滞后很多。", options="同上，作为大方向过滤。"),
    dict(id="supertrend", name="SuperTrend（10, 3）", family="trend", dir="多", source="VicAlpha E04", fn=s_supertrend,
         fit=["up_strong", "up_mild"],
         entry="收盘突破 SuperTrend 上轨（线翻到价格下方）。", exit="收盘跌破下方的 SuperTrend 线。",
         stop="SuperTrend 线本身就是移动止损（3×ATR，只上不下）。",
         fears="震荡：离得远（3 ATR），每次被扫都亏得深。", options="翻多买看涨，翻空平仓；线的位置可当期权止损参考。"),
    dict(id="atr_trail", name="ATR 追踪线（1×ATR）", family="trend", dir="多", source="VicAlpha E04", fn=s_atr_trail,
         fit=["up_strong"],
         entry="收盘上穿追踪线。", exit="收盘跌破追踪线（价格下方 1×ATR，只上不下）。", stop="追踪线本身。",
         fears="震荡：离得近，被止损次数最多，但每刀浅。", options="短线方向单，止损很紧，适合单买期权的小仓位。"),
    dict(id="chandelier", name="吊灯止损翻转（22, 3）", family="trend", dir="多", source="VicAlpha E04", fn=s_chandelier,
         fit=["up_strong", "up_mild"],
         entry="收盘上穿 22 日最低 + 3ATR。", exit="收盘跌破 22 日最高 − 3ATR（吊在最高点下方）。", stop="吊灯线本身。",
         fears="窄幅盘整或波动骤增。", options="同上。"),
    dict(id="psar", name="抛物线 SAR", family="trend", dir="多", source="VicAlpha E05", fn=s_psar,
         fit=["up_strong"],
         entry="价格上穿 SAR。", exit="价格跌破 SAR（越涨越快地贴近价格）。", stop="SAR 点本身。",
         fears="大趋势里的正常回调（被甩下车再追高）。", options="短波段方向单。"),
    dict(id="hma", name="赫尔均线方向（40）", family="trend", dir="多", source="VicAlpha E05", fn=s_hma,
         fit=["up_strong", "up_mild"],
         entry="HMA40 比两天前高（拐头向上）。", exit="HMA40 比两天前低。", stop="无单独止损。",
         fears="无趋势震荡：频繁拐头。", options="同上。"),
    dict(id="adx", name="ADX 趋势确认", family="trend", dir="多", source="主流（Wilder）", fn=s_adx,
         fit=["up_strong"],
         entry="ADX ≥ 25 且 +DI > −DI。", exit="ADX < 20 或 −DI > +DI。", stop="无单独止损。",
         fears="ADX 滞后：确认时行情常已走了大半。", options="ADX 高时买方向期权，ADX 低时考虑卖方结构（需保证金）。"),
    dict(id="turtle20", name="海龟系统 1（20/10）", family="trend", dir="多空", source="海龟交易法", fn=s_turtle20,
         fit=["up_strong", "down_strong"],
         entry="收盘创 20 日新高做多 / 20 日新低做空。", exit="反向 10 日突破。", stop="入场价 ∓ 2N（N = 20 日 ATR）。",
         fears="单一品种的震荡；它本来是为 20+ 个期货品种同时做设计的。",
         options="新高买看涨 / 新低买看跌，2N 作为止损参考。"),
    dict(id="turtle55", name="海龟系统 2（55/20）", family="trend", dir="多空", source="海龟交易法", fn=s_turtle55,
         fit=["up_strong", "down_strong"],
         entry="收盘创 55 日新高做多 / 55 日新低做空。", exit="反向 20 日突破。", stop="入场价 ∓ 2N。",
         fears="同上，信号更少更慢。", options="同上。"),
    dict(id="h2", name="高二进场 + EMA20 移动止盈", family="pa", dir="多", source="熊猫交易讲堂", fn=_from_h2(("long",)),
         fit=["up_strong", "up_mild"], needs_rows=True,
         entry="EMA21>55>144 多头排列中，回调里第二次「高点高于前一根」，下一根突破信号 K 高点入场。",
         exit="整根 K 线跑到 EMA20 下方按收盘离场。", stop="回调最低点；EMA20 附近出现强底分型就上移。",
         fears="日线上信号少；样本外（2022 年后）失效。", options="入场买看涨，止损位当期权止损参考。"),
    dict(id="trend_pullback", name="趋势回踩 MA20", family="pa", dir="多空", source="杰明（价格行为）", fn=_from_pa("trend_pullback"),
         fit=["up_mild", "down_mild"], needs_rows=True,
         entry="200 日线向上时，回踩 MA20 收阳；向下时镜像做空。", exit="2R 止盈或 20 天到期。", stop="信号 K 低点 − 0.5ATR（盘中触发）。",
         fears="趋势末端的深回调。", options="回踩买看涨 / 反抽买看跌。"),
    dict(id="sweep", name="假突破 / 流动性扫荡", family="pa", dir="多空", source="杰明（价格行为）", fn=_from_pa("sweep"),
         fit=["range_narrow", "range_wide"], needs_rows=True,
         entry="刺破 20 日低点后收回 → 做多；刺破高点后收回 → 做空。", exit="2R 止盈或 20 天到期。", stop="刺破的极点外 0.5ATR。",
         fears="真突破（刺破后继续走）。", options="箱体边缘的反向单。"),
    dict(id="capitulation", name="投降反转", family="pa", dir="多空", source="杰明（价格行为）", fn=_from_pa("capitulation"),
         fit=["panic"], needs_rows=True,
         entry="放量长阴砸穿支撑后 5 天内，出现强势收复的大阳线。", exit="2R 止盈或 20 天到期。", stop="恐慌低点外 0.5ATR。",
         fears="下跌中继（反弹后继续跌）。", options="恐慌后买看涨，但隐含波动率很高，期权很贵。"),
    dict(id="boll_break", name="布林开口追涨", family="breakout", dir="多", source="VicAlpha E06", fn=s_boll_break,
         fit=["up_strong"],
         entry="收盘升破布林上轨（20, 2）。", exit="收盘跌回中轨。", stop="中轨就是止损。",
         fears="慢牛小波动：刚冲出上轨就回落，一刀一刀磨。", options="突破买看涨。"),
    dict(id="box_break", name="箱体突破（20 日线 +3%）", family="breakout", dir="多", source="VicAlpha E07", fn=s_box_break,
         fit=["up_strong"],
         entry="收盘高于 20 日线 3%。", exit="收盘跌回 20 日线。", stop="20 日线。",
         fears="固定百分比在高波动标的上信号过多。", options="突破买看涨。"),
    dict(id="squeeze", name="波动压缩后大 K 突破", family="breakout", dir="多空", source="杰明（价格行为）", fn=_from_pa("squeeze"),
         fit=["range_narrow"], needs_rows=True,
         entry="ATR10/ATR50 < 0.7（压缩）后，大 K 线收在 20 日高点上方（或低点下方）。", exit="2R 止盈或 20 天到期。",
         stop="突破 K 线另一端外 0.5ATR。", fears="假突破。",
         options="压缩期隐含波动率低，买跨式 / 宽跨式（同时买 Call 和 Put）赌大波动。"),
    dict(id="box_bottom", name="箱体底部低吸（20 日线 ±3%）", family="meanrev", dir="多", source="VicAlpha E07（A 股天梯榜第一）", fn=s_box_bottom,
         fit=["range_narrow", "range_wide", "up_mild"],
         entry="收盘 ≤ 20 日线 × 97%。", exit="收盘 ≥ 20 日线 × 103%。", stop="无（加止损的效果见「止损实验」）。",
         fears="单边下跌（接飞刀）；大牛市里大部分时间空仓。", options="下轨附近买看涨；或卖看跌（需保证金 / 现金担保）。"),
    dict(id="boll_bottom", name="布林下轨低吸", family="meanrev", dir="多", source="VicAlpha E06", fn=s_boll_bottom,
         fit=["range_narrow", "range_wide"],
         entry="收盘碰到布林下轨。", exit="收盘碰到布林上轨。", stop="无。",
         fears="沿下轨一路阴跌。", options="同上。"),
    dict(id="rsi_30_70", name="RSI 超跌反弹（30/70）", family="meanrev", dir="多", source="VicAlpha E08", fn=s_rsi_30_70,
         fit=["range_wide"],
         entry="RSI14 < 30。", exit="RSI14 > 70。", stop="无。",
         fears="单边行情：下跌时买早、上涨时卖早，然后长期空仓。", options="同上。"),
    dict(id="rsi35", name="RSI ≤ 35 回调做多（持有 20 天）", family="meanrev", dir="多", source="本项目信号研究", fn=s_rsi35,
         fit=["up_mild", "range_wide"],
         entry="RSI14 ≤ 35。", exit="持有 20 个交易日。", stop="无。",
         fears="熊市里的连续超卖。", options="玉衡在 SPY/QQQ 上的研究里，唯一样本内外都为正的期权信号（但小预算价差扣成本后仍亏）。"),
    dict(id="rsi2", name="RSI(2) 两日超跌（Connors）", family="meanrev", dir="多", source="主流 / VicAlpha E08", fn=s_rsi2,
         fit=["up_mild", "range_narrow"],
         entry="收盘在 200 日线上方且 RSI2 < 10。", exit="收盘站上 5 日线。", stop="无。",
         fears="很少在场，收益薄。", options="持有期只有几天，期权的买卖价差占比太高，不适合。"),
    dict(id="kdj", name="KDJ 低位金叉", family="meanrev", dir="多", source="VicAlpha E08", fn=s_kdj,
         fit=["range_narrow", "range_wide"],
         entry="K、D 都 < 20 且 K 上穿 D。", exit="K、D 都 > 80 且 K 下穿 D。", stop="无。",
         fears="单边行情钝化。", options="同上。"),
    dict(id="rsi_dual", name="RSI 双线金叉（6/24）", family="meanrev", dir="多", source="VicAlpha E08", fn=s_rsi_dual,
         fit=["range_wide", "up_mild"],
         entry="两条 RSI 都 < 50 且快线上穿慢线。", exit="两条都 > 50 且快线下穿慢线（等掉头再卖，拿得更久）。", stop="无。",
         fears="极端单边。", options="同上。"),
    dict(id="panic", name="恐慌指数反转（WVF）", family="meanrev", dir="多", source="VicAlpha E09", fn=s_panic,
         fit=["panic", "range_wide"],
         entry="恐慌度（离 22 日最高收盘的跌幅）碰到自己的布林上轨或 50 日高位的 85%。",
         exit="恐慌度回到 20 日均值以下；或收盘 +15% 止盈。", stop="收盘 −5%。",
         fears="一路新高的主升浪里没有恐慌，长期不在场。", options="恐慌时 IV 很高，买期权很贵；卖看跌更合适但需要保证金。"),
    dict(id="bear_trend", name="空头排列做空（EMA20 离场）", family="bear", dir="空", source="熊猫（镜像）", fn=s_bear_trend,
         fit=["down_strong", "down_mild"],
         entry="EMA21 < 55 < 144 且收盘在 EMA20 下方。", exit="收盘站上 EMA20。", stop="EMA20 本身。",
         fears="空头排列里的暴力反弹；长期向上的股票做空天然逆风。", options="买看跌期权（Put）。"),
    dict(id="ma200_short", name="跌破 200 日线做空", family="bear", dir="空", source="主流（镜像）", fn=s_ma200_short,
         fit=["down_strong", "down_mild", "panic"],
         entry="收盘跌破 200 日线。", exit="收盘站回 200 日线。", stop="200 日线。",
         fears="熊市里的反弹和 V 形反转。", options="买看跌；或持股时买保护性看跌。"),
    dict(id="boll_upper_short", name="布林上轨做空", family="bear", dir="空", source="均值回归（镜像）", fn=s_boll_upper_short,
         fit=["range_wide", "down_mild"],
         entry="收盘碰到布林上轨。", exit="收盘回到中轨。", stop="无。",
         fears="上涨趋势里沿上轨一路走（会被轧空）。", options="买看跌；或卖看涨价差（需保证金）。"),
    dict(id="l2", name="低二做空（熊猫镜像）", family="bear", dir="空", source="熊猫交易讲堂", fn=_from_h2(("short",)),
         fit=["down_strong", "down_mild"], needs_rows=True,
         entry="空头排列中反弹里第二次「低点低于前一根」，跌破信号 K 低点入场。", exit="整根 K 线在 EMA20 上方按收盘离场。",
         stop="反弹最高点，EMA20 附近强顶分型下移。", fears="指数长期向上，做空回测里一直亏。", options="买看跌。"),
]
