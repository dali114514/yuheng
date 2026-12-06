# -*- coding: utf-8 -*-
"""
信号结果评估：判断单条信号先到第一目标还是先到失效位，供盘感训练使用。
"""
import pandas as pd


def evaluate_one(sig, bars, ambiguous="失效"):
    """sig: dict(direction, entry, stop, target1, status_first, start)；bars：当天常规时段K线（index=结束时间）。
    ambiguous：同一根K线里目标和失效位都碰到时记什么（分钟K默认保守记失效；用日线评估时记「不确定」）。"""
    d = 1 if sig["direction"] == "多" else -1
    entry, stop, tg = sig["entry"], sig["stop"], sig["target1"]
    b = bars[bars.index > pd.Timestamp(sig["start"])]
    if not len(b) or entry is None or stop is None or tg is None:
        return None
    out = dict(start_ts=str(sig["start"]), ref_price=float(b["open"].iloc[0]), close_price=float(b["close"].iloc[-1]),
               triggered=1, trigger_ts=None, hit="都没到", hit_ts=None, minutes_to_hit=None)
    if str(sig.get("status_first") or "").startswith("待扫"):
        touch = b[b["high"] >= entry] if d == -1 else b[b["low"] <= entry]
        if not len(touch):
            out.update(triggered=0, hit="未触发")
        else:
            out["trigger_ts"] = str(touch.index[0])
            b = b[b.index >= touch.index[0]]
            out["ref_price"] = entry
    risk = abs(entry - stop) or None
    if out["triggered"]:
        for ts, r in b.iterrows():
            up, dn = r["high"], r["low"]
            hit_stop = (dn <= stop) if d == 1 else (up >= stop)
            hit_tg = (up >= tg) if d == 1 else (dn <= tg)
            if hit_stop or hit_tg:
                out["hit"] = (ambiguous if hit_tg else "失效") if hit_stop else "目标"
                out["hit_ts"] = str(ts)
                out["minutes_to_hit"] = (ts - pd.Timestamp(out["trigger_ts"] or sig["start"])).total_seconds() / 60
                break
        ref = out["ref_price"]
        fav = (b["high"].max() - ref) if d == 1 else (ref - b["low"].min())
        adv = (ref - b["low"].min()) if d == 1 else (b["high"].max() - ref)
        out.update(mfe_pct=fav / ref * 100, mae_pct=adv / ref * 100,
                   mfe_r=fav / risk if risk else None, mae_r=adv / risk if risk else None)
    out["close_ret_pct"] = d * (out["close_price"] - out["ref_price"]) / out["ref_price"] * 100
    return out
