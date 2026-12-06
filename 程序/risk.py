# -*- coding: utf-8 -*-
"""
当日风控：今天的持仓和成交、今日盈亏、做了几笔。纪律程序（guard.py）、持仓监测（roll.py）、控制台都用这一份。

  今日盈亏（美元，按成交价，未扣费用）=
    还持有的仓位：moomoo 持仓里的「今日盈亏」
    今天已经平掉的仓位：今天卖出金额 − 今天买入金额 − 昨天就持有那部分的昨收价值（昨收查 moomoo 快照）
  今日笔数 = 今天开仓的订单数（同一个订单分几次成交算一笔；开仓还是平仓看仓位，见 journal.mark_opens）
  上限（单日最大亏损、最多笔数）以当天「纪律设置.json」的限制为准。
  只读：不下单、不撤单，也不会替你平仓。
"""
import datetime as dt
import threading
import time

import osutil

_LOCK = threading.Lock()
_CTX = {"ctx": None, "ft": None, "accs": None, "err_t": 0.0}
_PREV = {"day": None, "map": {}, "fail": {}}
_CACHE = {"t": 0.0, "v": None}


# ================================================================ 读 moomoo（只读）
def _trade_ctx(cfg):
    """一直开着的交易连接（只读查询用）；连不上时 20 秒内不再试。"""
    if _CTX["ctx"] is not None:
        return _CTX["ft"], _CTX["ctx"], _CTX["accs"]
    if time.time() - _CTX["err_t"] < 20:
        return None, None, "OpenD 刚才连不上，20 秒后再试"
    import journal
    import store
    con = store.connect()
    try:
        ft, ctx, accs = journal.open_trade_ctx(cfg, lambda *a: None, con)
    finally:
        con.close()
    if ctx is None:
        _CTX["err_t"] = time.time()
        return None, None, str(accs)
    _CTX.update(ctx=ctx, ft=ft, accs=accs)
    return ft, ctx, accs


def _reset():
    try:
        if _CTX["ctx"] is not None:
            _CTX["ctx"].close()
    except Exception:
        pass
    _CTX.update(ctx=None, ft=None, accs=None)


def fetch_today(cfg):
    """今天的美股持仓和成交：(positions, deals)。读不到抛 RuntimeError。
    positions：{code, name, qty（空头为负）, cost, now, pl, today_pl_val}；deals：{code, side, qty, price, order_id, time}。"""
    with _LOCK:
        ft, ctx, accs = _trade_ctx(cfg)
        if ctx is None:
            raise RuntimeError(accs)
        pos, deals = [], []
        try:
            for acc in accs:
                ret, d = ctx.position_list_query(trd_env=ft.TrdEnv.REAL, acc_id=int(acc), refresh_cache=True)
                if ret != ft.RET_OK:
                    raise RuntimeError(f"读持仓失败：{d}")
                for _, r in d.iterrows():
                    code = str(r.get("code", ""))
                    if not code.startswith("US."):
                        continue
                    q = osutil.num(r.get("qty"))
                    if str(r.get("position_side") or "").upper() == "SHORT":
                        q = -abs(q)
                    pos.append(dict(code=code, name=str(r.get("stock_name", "")), qty=q,
                                    cost=osutil.num(r.get("average_cost")) or osutil.num(r.get("cost_price")), now=osutil.num(r.get("nominal_price")),
                                    pl=osutil.num(r.get("pl_val")), today_pl_val=osutil.num(r.get("today_pl_val"))))
                ret, d = ctx.deal_list_query(trd_env=ft.TrdEnv.REAL, acc_id=int(acc), refresh_cache=True)
                if ret != ft.RET_OK:
                    raise RuntimeError(f"读成交失败：{d}")
                for _, r in d.iterrows():
                    code = str(r.get("code", ""))
                    if code.startswith("US.") and "CANCEL" not in str(r.get("status", "")).upper():
                        deals.append(dict(code=code, side=str(r["trd_side"]).upper(), qty=osutil.num(r["qty"]), price=osutil.num(r["price"]),
                                          order_id=str(r.get("order_id") or ""), time=str(r.get("create_time") or "")))
        except RuntimeError:
            raise
        except Exception as e:
            _reset()
            raise RuntimeError(f"读持仓 / 成交出错：{e}") from e
        return pos, deals


def _fill_prev(cfg, need):
    """查今天平掉的隔夜仓的昨收（moomoo 快照）。同一天查到的记住；查不到的 60 秒后再查。"""
    now_t = time.time()
    need = [c for c in need if c not in _PREV["map"] and now_t - _PREV["fail"].get(c, 0.0) >= 60]
    if not need:
        return
    got = set()
    try:
        import stocks
        mm = stocks.Moomoo(cfg.get("moomoo") or {}, lambda *a, **k: None)
        if mm.ok:
            try:
                ret, d = mm.ctx.get_market_snapshot(need)
                if ret == mm.ft.RET_OK:
                    for _, r in d.iterrows():
                        v = osutil.num(r.get("prev_close_price"))
                        if v > 0:
                            _PREV["map"][str(r["code"])] = v
                            got.add(str(r["code"]))
            finally:
                mm.close()
    except Exception:
        pass
    for c in need:
        if c in got:
            _PREV["fail"].pop(c, None)
        else:
            _PREV["fail"][c] = now_t


def pnl(cfg, positions, deals):
    """今日盈亏（compute 的结果）；今天平掉的隔夜仓自动查昨收补上。"""
    day = osutil.et_now().date()
    if _PREV["day"] != day:
        _PREV.update(day=day, map={}, fail={})
    res = compute(positions, deals, _PREV["map"])
    if res["missing"]:
        _fill_prev(cfg, res["missing"])
        res = compute(positions, deals, _PREV["map"])
    return res


# ================================================================ 纯计算
def compute(positions, deals, prev_close):
    """纯计算，方便测试。
    positions：[{code, qty, today_pl_val}]；deals：今天的成交 [{code, side, qty, price, order_id, time}]；
    prev_close：{code: 昨收价}（只需要今天已平仓、昨天就持有的合约）。返回 dict。"""
    import journal
    held = {p["code"]: p for p in positions}
    by = {}
    for d in deals:
        by.setdefault(d["code"], []).append(d)
    open_pl = sum(osutil.num(p.get("today_pl_val")) for p in positions if osutil.num(p.get("qty")) != 0)
    closed_pl, detail, missing = 0.0, [], []
    for code, ds in by.items():
        if code in held and osutil.num(held[code].get("qty")) != 0:
            continue                                  # 还持有：已经算在持仓的今日盈亏里
        if code in held:                              # 有的券商当天平掉的仓位还留在持仓里（数量 0）：直接用它的今日盈亏
            closed_pl += osutil.num(held[code].get("today_pl_val"))
            detail.append((code, osutil.num(held[code].get("today_pl_val"))))
            continue
        mult = journal.parse(code)["mult"]
        flow = sum(journal.side_sign(d["side"]) * d["qty"] for d in ds)          # 买入为正
        pl = -sum(journal.side_sign(d["side"]) * d["qty"] * d["price"] for d in ds) * mult
        if flow != 0:                                 # 不等于 0 = 包含昨天就持有的部分（<0 隔夜多仓，>0 隔夜空仓）
            pc = prev_close.get(code)
            if not pc:
                missing.append(code)
                continue
            pl += flow * pc * mult
        closed_pl += pl
        detail.append((code, pl))
    marked = journal.mark_opens(deals, journal.start_positions(positions, deals))
    opens = {d.get("order_id") or f"{d['code']}|{i}" for i, (d, is_open, _) in enumerate(marked) if is_open}
    return dict(total=open_pl + closed_pl, open_pl=open_pl, closed_pl=closed_pl, n_trades=len(opens),
                detail=detail, missing=missing)


# ================================================================ 控制台用
def today(cfg, max_age=120):
    """今天的盈亏和笔数，缓存 2 分钟。失败返回 dict(ok=False, err=…)。"""
    if _CACHE["v"] is not None and time.time() - _CACHE["t"] < max_age:
        return _CACHE["v"]
    out = dict(ok=False, err="", total=0.0, n_trades=0, at=dt.datetime.now().strftime("%H:%M"))
    try:
        positions, deals = fetch_today(cfg)
        res = pnl(cfg, positions, deals)
        out.update(res, ok=True, err="" if not res["missing"] else f"{len(res['missing'])} 张隔夜仓查不到昨收价，没算进去")
    except Exception as e:
        out["err"] = str(e)[:200]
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


if __name__ == "__main__":
    # ① 当天开当天平（期权 2 张，买 2.0 卖 2.5 → +$100）
    r1 = compute([], [
        dict(code="US.NVDA261120C180000", side="BUY", qty=2, price=2.0, order_id="o1", time="2026-11-20 10:00:00"),
        dict(code="US.NVDA261120C180000", side="SELL", qty=2, price=2.5, order_id="o2", time="2026-11-20 10:05:00"),
    ], {})
    assert abs(r1["total"] - 100.0) < 1e-6 and r1["n_trades"] == 1 and not r1["missing"], r1

    # ② 隔夜多仓今日平（昨收 120，今卖 122 × 100 股 → +$200）
    r2 = compute([], [dict(code="US.NVDA", side="SELL", qty=100, price=122.0, order_id="o3")], {"US.NVDA": 120.0})
    assert abs(r2["total"] - 200.0) < 1e-6 and not r2["missing"] and r2["n_trades"] == 0, r2

    # ③ 隔夜空仓今日买回平仓（昨收 120，今买回 118 × 100 股 → +$200；期权卖方昨收 3.0 今买回 2.5 × 2 张 → +$100）
    r3 = compute([], [
        dict(code="US.NVDA", side="BUY_BACK", qty=100, price=118.0, order_id="o4"),
        dict(code="US.AAPL261120C200000", side="BUY_BACK", qty=2, price=2.5, order_id="o5"),
    ], {"US.NVDA": 120.0, "US.AAPL261120C200000": 3.0})
    assert abs(r3["total"] - 300.0) < 1e-6 and not r3["missing"] and r3["n_trades"] == 0, r3

    # ④ 隔夜仓查不到昨收价：进 missing，且不把整笔卖出金额计入 closed_pl
    r4 = compute([], [dict(code="US.NVDA", side="SELL", qty=100, price=122.0, order_id="o6")], {})
    assert r4["missing"] == ["US.NVDA"] and abs(r4["closed_pl"]) < 1e-6, r4

    # ⑤ 仍在持仓的今日盈亏；做空不管成交写 SELL_SHORT 还是 SELL，都算开仓
    for side in ("SELL_SHORT", "SELL"):
        r5 = compute([dict(code="US.TSLA", qty=-10, today_pl_val=-45.0)],
                     [dict(code="US.TSLA", side=side, qty=10, price=250.0, order_id="o7")], {})
        assert abs(r5["total"] - (-45.0)) < 1e-6 and r5["n_trades"] == 1, (side, r5)

    # ⑥ 隔夜 100 股先卖掉（平仓，不算笔数），再开一轮 10 股：只算 1 笔；持仓监测也只记新那一轮（亏 $10）
    d6 = [dict(code="US.NVDA", side="SELL", qty=100, price=122.0, order_id="a", time="2026-11-20 09:40:00"),
          dict(code="US.NVDA", side="BUY", qty=10, price=120.0, order_id="b", time="2026-11-20 10:00:00"),
          dict(code="US.NVDA", side="SELL", qty=10, price=119.0, order_id="c", time="2026-11-20 10:10:00")]
    r6 = compute([], d6, {"US.NVDA": 120.0})
    assert r6["n_trades"] == 1 and abs(r6["total"] - 190.0) < 1e-6, r6
    import journal
    import roll
    _, closed = roll.rounds(d6, journal.start_positions([], d6))
    assert len(closed) == 1 and abs(closed[0][2] + 10.0) < 1e-6, closed
    print("risk.compute 自检通过")
