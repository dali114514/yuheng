# -*- coding: utf-8 -*-
"""期权模型（日内策略库和各个回测共用）：平值期权 Black-Scholes（利率 0）、按交易时间算的剩余时间、买进卖出的权利金收益率。"""
from __future__ import annotations

import numpy as np

HALF_SPREAD = 0.01                               # 买卖各扣权利金的 1%


def _ncdf(x):
    from scipy.special import ndtr
    return ndtr(x)


def bs(S, K, T, iv, call):
    """S、T 可以是数组。返回 (价格, Delta)。"""
    S = np.asarray(S, float)
    T = np.maximum(np.asarray(T, float), 1e-6)
    sd = iv * np.sqrt(T)
    d1 = (np.log(S / K) + 0.5 * sd * sd) / sd
    d2 = d1 - sd
    if call:
        return S * _ncdf(d1) - K * _ncdf(d2), _ncdf(d1)
    return K * _ncdf(-d2) - S * _ncdf(-d1), _ncdf(d1) - 1


YEAR_MIN = 252 * 390          # 「交易时间」时钟：一年 252 个交易日 × 390 分钟。期权的时间损耗和波动都按交易分钟算，
                              # 否则盘中只扣几小时日历时间的损耗、却拿到一整天的波动，会系统性高估拿得久的期权
DTE_TRADING = 2               # 到期 3 天（日历）≈ 今天剩下的时间 + 2 个完整交易日


def years_left(tmin_e):
    """入场那一分钟（从午夜算起的分钟数）离到期还有几年，按交易时间：DTE_TRADING 个整天 + 当天剩下的。"""
    return (DTE_TRADING * 390 + 16 * 60 - tmin_e + 1) / YEAR_MIN


def option_return(day_df, e, x, px_in, px_out, d, iv):
    """平值、DTE_DAYS 天到期；入场 e 根开盘、出场 x 根（价 px_out）。x、px_out 可以是数组。返回 (权利金收益率, 入场 Delta, 入场权利金)。"""
    return opt_ret(day_df.index.hour.values * 60 + day_df.index.minute.values, e, x, px_in, px_out, d, iv)


def opt_ret(tmin, e, x, px_in, px_out, d, iv):
    """同 option_return，只是直接给每根K线的分钟数 tmin。"""
    T0 = years_left(tmin[e])
    T1 = T0 - (tmin[np.asarray(x)] - tmin[e] + 1) / YEAR_MIN
    p0, dl = bs(px_in, px_in, T0, iv, d == 1)
    p1, _ = bs(px_out, px_in, T1, iv, d == 1)
    p0 = float(p0)
    if p0 <= 0:
        return None, None, None
    return np.asarray(p1) * (1 - HALF_SPREAD) / (p0 * (1 + HALF_SPREAD)) - 1, float(dl), p0
