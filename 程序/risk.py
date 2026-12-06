# -*- coding: utf-8 -*-
"""
当日风控：今天亏了多少、做了几笔，用来执行「单日最大亏损」和「单日最多交易笔数」

  今日盈亏（美元，按成交价，未扣费用）=
    还持有的仓位：moomoo 持仓里的「今日盈亏」
    今天已经平掉的仓位：今天卖出金额 − 今天买入金额 − 昨天就持有那部分的昨收价值
  今日笔数 = 今天开仓买入的订单数（同一张合约分几次成交、同一个订单算一笔）

  设置.json → 工作流
    单日最大亏损_美元   亏到这个数，当天剩下的信号只记录、不弹窗（留空 = 不限制）
    单日最多交易笔数    做到这个数弹窗提醒「已达今日计划笔数」（留空 = 用盘前计划里写的「最多 N 笔」）
  只读：不下单、不撤单，也不会替你平仓。
"""
import datetime as dt
import json
import time

_CACHE = {"t": 0.0, "v": None}
SCHEMA = """CREATE TABLE IF NOT EXISTS risk_events (
    date TEXT, ts TEXT, kind TEXT, value REAL, limit_ REAL, note TEXT, PRIMARY KEY (date, kind))"""


def _num(x):
    try:
        v = float(x)
        return v if v == v else 0.0
    except Exception:
        return 0.0


def compute(positions, deals, prev_close):
    """纯计算，方便测试。
    positions：[{code, qty, today_pl_val}]；deals：今天的成交 [{code, side, qty, price, order_id}]；
    prev_close：{code: 昨收价}（只需要今天已平仓、昨天就持有的合约）。返回 dict。"""
    import journal
    held = {p["code"]: p for p in positions}
    by = {}
    for d in deals:
        by.setdefault(d["code"], []).append(d)
    open_pl = sum(_num(p.get("today_pl_val")) for p in positions if _num(p.get("qty")) != 0)
    closed_pl, detail, missing = 0.0, [], []
    for code, ds in by.items():
        if code in held and _num(held[code].get("qty")) != 0:
            continue                                  # 还持有：已经算在持仓的今日盈亏里
        if code in held:                              # 有的券商当天平掉的仓位还留在持仓里（数量 0）：直接用它的今日盈亏
            closed_pl += _num(held[code].get("today_pl_val"))
            detail.append((code, _num(held[code].get("today_pl_val"))))
            continue
        mult = journal.parse(code)["mult"]
        buy_q = sum(d["qty"] for d in ds if str(d["side"]).upper() in ("BUY", "BUY_BACK"))
        sell_q = sum(d["qty"] for d in ds if str(d["side"]).upper() not in ("BUY", "BUY_BACK"))
        buy_v = sum(d["qty"] * d["price"] for d in ds if str(d["side"]).upper() in ("BUY", "BUY_BACK")) * mult
        sell_v = sum(d["qty"] * d["price"] for d in ds if str(d["side"]).upper() not in ("BUY", "BUY_BACK")) * mult
        overnight = sell_q - buy_q                    # 不等于 0 = 包含昨天就持有的部分（>0 隔夜多仓，<0 隔夜空仓）
        pl = sell_v - buy_v
        if overnight != 0:
            pc = prev_close.get(code)
            if not pc:
                missing.append(code)
                continue
            pl -= overnight * pc * mult
        closed_pl += pl
        detail.append((code, pl))
    opens = {d.get("order_id") or f"{d['code']}|{i}" for i, d in enumerate(deals)
             if str(d["side"]).upper() in ("BUY", "SELL_SHORT")}
    return dict(total=open_pl + closed_pl, open_pl=open_pl, closed_pl=closed_pl, n_trades=len(opens),
                detail=detail, missing=missing)


def today(cfg, max_age=120):
    """读 moomoo（只读）算今天的盈亏和笔数，缓存 2 分钟。失败返回 dict(ok=False, err=…)。"""
    if _CACHE["v"] is not None and time.time() - _CACHE["t"] < max_age:
        return _CACHE["v"]
    import journal
    out = dict(ok=False, err="", total=0.0, n_trades=0, at=dt.datetime.now().strftime("%H:%M"))
    con = journal.connect()
    try:
        ft, ctx, accs = journal.open_trade_ctx(cfg, lambda *a: None, con)
    finally:
        con.close()
    if ctx is None:
        out["err"] = str(accs)
        _CACHE.update(t=time.time(), v=out)
        return out
    try:
        positions, deals = [], []
        for acc in accs:
            ret, d = ctx.position_list_query(trd_env=ft.TrdEnv.REAL, acc_id=int(acc), refresh_cache=True)
            if ret == ft.RET_OK:
                for _, r in d.iterrows():
                    if str(r.get("code", "")).startswith("US."):
                        positions.append(dict(code=str(r["code"]), qty=_num(r.get("qty")), today_pl_val=_num(r.get("today_pl_val"))))
            ret, d = ctx.deal_list_query(trd_env=ft.TrdEnv.REAL, acc_id=int(acc), refresh_cache=True)
            if ret == ft.RET_OK:
                for _, r in d.iterrows():
                    if str(r.get("code", "")).startswith("US.") and "CANCEL" not in str(r.get("status", "")).upper():
                        deals.append(dict(code=str(r["code"]), side=str(r["trd_side"]), qty=_num(r["qty"]),
                                          price=_num(r["price"]), order_id=str(r.get("order_id") or "")))
    finally:
        ctx.close()
    prev = {}
    res = compute(positions, deals, prev)
    if res["missing"]:                                # 今天平掉的隔夜仓：查昨收价补上
        try:
            import stocks
            mm = stocks.Moomoo(cfg.get("moomoo") or {}, lambda *a, **k: None)
            if mm.ok:
                try:
                    ret, d = mm.ctx.get_market_snapshot(res["missing"])
                    if ret == mm.ft.RET_OK:
                        prev = {str(r["code"]): v for _, r in d.iterrows() if (v := _num(r.get("prev_close_price"))) > 0}
                finally:
                    mm.close()
        except Exception:
            pass
        res = compute(positions, deals, prev)
    out.update(res, ok=True, err="" if not res["missing"] else f"{len(res['missing'])} 张隔夜仓查不到昨收价，没算进去")
    _CACHE.update(t=time.time(), v=out)
    return out


def limits(day=None):
    """返回 (单日最大亏损, 单日最多笔数)，没设的为 None。以当天「纪律设置.json」的限制为准。"""
    try:
        import today
        p = today.load_plan(day)
        if p:
            lim = p.get("限制") or {}
            ml = lim.get("单日最大亏损_美元")
            mt = lim.get("最多笔数")
            return (float(ml) if ml else None), (int(mt) if mt else None)
    except Exception:
        pass
    return None, None


def text(r, day=None):
    """一行文字：今日盈亏、剩余亏损额度、笔数。"""
    if not r or not r.get("ok"):
        return "今日盈亏：读不到（" + ((r or {}).get("err") or "OpenD 没连上") + "）"
    ml, mt = limits(day)
    s = f"今日盈亏 {'+' if r['total'] >= 0 else '-'}${abs(r['total']):,.0f}（{r['at']}，未扣费用）"
    if ml:
        left = ml + r["total"]
        s += f"，单日上限 ${ml:,.0f}，" + (f"还剩 ${left:,.0f}" if left > 0 else "**已到上限**")
    s += f"；今天 {r['n_trades']} 笔" + (f" / 上限 {mt} 笔" if mt else "")
    return s


def record(day, kind, value, limit_, note=""):
    """记一次「到上限」事件（每天每种只记第一次），周报统计用。"""
    try:
        import store
        con = store.connect()
        try:
            con.execute(SCHEMA)
            with con:
                con.execute("INSERT OR IGNORE INTO risk_events VALUES (?,?,?,?,?,?)",
                            (str(day), dt.datetime.now().isoformat(timespec="seconds"), kind, value, limit_, note))
        finally:
            con.close()
    except Exception:
        pass


if __name__ == "__main__":
    # ① 当天开当天平（期权 2 张，买 2.0 卖 2.5 → +$100）
    r1 = compute([], [
        dict(code="US.NVDA261120C180000", side="BUY", qty=2, price=2.0, order_id="o1"),
        dict(code="US.NVDA261120C180000", side="SELL", qty=2, price=2.5, order_id="o2"),
    ], {})
    assert abs(r1["total"] - 100.0) < 1e-6 and r1["n_trades"] == 1 and not r1["missing"], r1

    # ② 隔夜多仓今日平（昨收 120，今卖 122 × 100 股 → +$200）
    r2 = compute([], [dict(code="US.NVDA", side="SELL", qty=100, price=122.0, order_id="o3")], {"US.NVDA": 120.0})
    assert abs(r2["total"] - 200.0) < 1e-6 and not r2["missing"], r2

    # ③ 隔夜空仓今日买回平仓（昨收 120，今买回 118 × 100 股 → +$200；期权卖方昨收 3.0 今买回 2.5 × 2 张 → +$100）
    r3 = compute([], [
        dict(code="US.NVDA", side="BUY_BACK", qty=100, price=118.0, order_id="o4"),
        dict(code="US.AAPL261120C200000", side="BUY_BACK", qty=2, price=2.5, order_id="o5"),
    ], {"US.NVDA": 120.0, "US.AAPL261120C200000": 3.0})
    assert abs(r3["total"] - 300.0) < 1e-6 and not r3["missing"], r3

    # ④ 隔夜仓查不到昨收价：进 missing，且不把整笔卖出金额计入 closed_pl
    r4 = compute([], [dict(code="US.NVDA", side="SELL", qty=100, price=122.0, order_id="o6")], {})
    assert r4["missing"] == ["US.NVDA"] and abs(r4["closed_pl"]) < 1e-6, r4

    # ⑤ 仍在持仓的今日盈亏 + SELL_SHORT 计入开仓笔数
    r5 = compute(
        [dict(code="US.TSLA", qty=-10, today_pl_val=-45.0)],
        [dict(code="US.TSLA", side="SELL_SHORT", qty=10, price=250.0, order_id="o7")],
        {},
    )
    assert abs(r5["total"] - (-45.0)) < 1e-6 and r5["n_trades"] == 1, r5
    print("risk.compute 自检通过")
