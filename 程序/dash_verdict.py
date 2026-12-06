# -*- coding: utf-8 -*-
"""盯盘界面（dash.py）的判断部分：大字结论卡（verdict）、选定策略（读 / 改 / 结论）、持仓的止损止盈和「快到了没有」。
只读，不碰实时行情连接（要连接的部分留在 dash.py）。"""

import json
from pathlib import Path
import c2
import osutil
import patterns

HERE = Path(__file__).resolve().parent
cfg_all = osutil.load_cfg
et_now = osutil.et_now


NEAR_DEFAULT = 0.3          # 离止损（或止盈）只剩不到 0.3R 就算「快到了」


def near_r():
    try:
        return float((cfg_all().get("盯盘界面") or {}).get("接近止损止盈_R") or NEAR_DEFAULT)
    except Exception:
        return NEAR_DEFAULT


def pos_levels(p, strat, und_px, near):
    """一笔持仓的止损 / 止盈和「快到了没有」。
       选了策略且策略那笔还在场（方向一致）：按策略的正股止损价 / 止盈价，用正股现价判断；
       否则：权利金止损 = 成本 − min(0.5, 成本 × 50%)（基本纪律），止盈 = 成本 + 2 × 止损距离，用期权现价判断。"""
    d = 1 if p.get("dir") == "多" else -1
    tr = None
    for t in (strat or {}).get("trades") or []:
        if t.get("state") == "持仓中" and t.get("dir") == d:
            tr = t
    out = dict(src=None, stop=None, tgt=None, unit="", near=None, left_stop=None, left_tgt=None)
    if tr and und_px:
        e, sp, tp = tr["entry"], tr["stop_px"], tr.get("tgt_px")
        risk = abs(e - sp)
        ls = (und_px - sp) * d / risk if risk else None                   # 离止损还有几 R
        lt = ((tp - und_px) * d / risk) if (tp is not None and risk) else None
        out.update(src=f"按选定策略（{tr['name']}，{tr['stop_name']} / {tr['tgt_name']}）", stop=sp, tgt=tp, unit="正股",
                   left_stop=None if ls is None else round(ls, 2), left_tgt=None if lt is None else round(lt, 2),
                   opt_stop=(tr.get("opt") or {}).get("stop"), opt_tgt=(tr.get("opt") or {}).get("tgt"))
        if ls is not None and ls <= near:
            out["near"] = "stop_hit" if ls <= 0 else "stop"
        elif lt is not None and lt <= near:
            out["near"] = "tgt_hit" if lt <= 0 else "tgt"
        return out
    cost, now, stop = p.get("cost"), p.get("now"), p.get("stop")
    if cost is None or now is None or stop is None:
        return out
    risk = cost - stop
    if p.get("kind") == "正股":
        R = p.get("R") or 0
        return dict(out, src="正股：按每股 $1 算 1R", stop=stop, tgt=cost + 2 * (cost - stop) if risk else None, unit="正股",
                    near=("stop_hit" if R <= -1 else "stop") if R <= -(1 - near) else ("tgt_hit" if R >= 2 else "tgt") if R >= 2 - near else None)
    tgt = cost + 2 * risk if risk > 0 else None
    R = p.get("R") or 0
    out.update(src="默认：权利金亏 min(0.5, 50%) 止损，2R 止盈", stop=round(stop, 2), tgt=None if tgt is None else round(tgt, 2), unit="权利金",
               left_stop=round(R + 1, 2), left_tgt=round(2 - R, 2) if tgt else None)
    if R <= -(1 - near):
        out["near"] = "stop_hit" if R <= -1 else "stop"
    elif tgt and R >= 2 - near:
        out["near"] = "tgt_hit" if R >= 2 else "tgt"
    return out


def pos_label(p):
    if p.get("kind") != "期权":
        return f"{p.get('und')} 正股"
    ex = str(p.get("expiry") or "")[5:].replace("-", "/")
    k = p.get("strike")
    return f"{p.get('und')} {('%g' % k) if k else ''}{'C' if p.get('opt') != 'PUT' else 'P'} {ex}".strip()


def _money(x):
    if x is None:
        return "—"
    a = abs(x)
    t = f"{a / 1e8:.2f} 亿" if a >= 1e8 else f"{a / 1e4:.0f} 万"
    return ("+" if x >= 0 else "-") + "$" + t


# ================================================================ 一眼看懂的结论

# ================================================================ 选定策略（stratlive.py，和策略提醒程序同一套）
def preopen_strat(code, pday, items):
    """开盘前：K 线还是上一个交易日的，不能拿它判断今天的开盘类型。改成列出今天的预案在每种开盘下会用哪组，并标出盘前估计的开盘类型。"""
    it = items.get(code)
    if not it:
        return None
    import stratlive
    sn, tn, gn = stratlive.names()
    gnames = {"big_down": "大幅低开", "down": "低开", "flat": "平开", "up": "高开", "big_up": "大幅高开"}
    est, gap = None, None
    try:
        pb = json.loads((HERE / "data" / "策略库" / "playbook.json").read_text(encoding="utf-8"))
        if str(pb.get("day")) == str(pday):
            s = next((x for x in (pb.get("intraday") or {}).get("stocks") or [] if x["code"] == code), None)
            if s:
                est, gap = s.get("gap_now_class"), s.get("gap_now")
    except Exception:
        pass
    rows = []
    for g in ("big_down", "down", "flat", "up", "big_up"):
        ch = stratlive.choices(it, g, str(pday))
        for d, c in ch.items():
            rows.append(dict(gap=g, gap_name=gnames[g], est=(g == est), dir=("L" if d == 1 else "S"),
                             name=sn.get(c["sid"]), stop_name=tn.get(c["stop"]), tgt_name=gn.get(c["tgt"]), level=c["level"], src=c["src"]))
    note = (f"还没开盘（{pday}）。开盘后按 9:30 的真实跳空选组合；盘前估计是「{gnames.get(est, '—')}」"
            + (f"（{gap:+.2f} 倍 ATR）" if gap is not None else "") + "。")
    return dict(preopen=True, note=note, rows=rows, choices={}, trades=[])


def strat_opts(code, day):
    import stratlive
    sn, tn, gn = stratlive.names()
    pb = stratlive.playbook_branches(day)
    br = [dict(gap=g, dir=d, name=b["name"], stop=b["stop_name"], tgt=b["tgt_name"], level=b["level"], sid=b["sid"], stop_id=b["stop"], tgt_id=b["tgt"])
          for (c, g, d), b in pb.items() if c == code]
    return dict(entries=sn, stops=tn, targets=gn, schemes=stratlive.SCHEME_NAMES, playbook=br)


def strat_verdict(strat, tmin):
    """有选定策略时，结论卡按它说；返回 (label, tone, reason) 或 None（没选策略，走原来的判断）。"""
    if strat and strat.get("preopen"):
        return "等开盘", "wait", strat["note"]
    if not strat or not strat.get("choices"):
        return None
    import stratlive
    cands = []
    for tr in strat.get("trades") or []:
        for ev in tr["events"]:
            h, m = map(int, ev["t"].split(":"))
            cands.append((h * 60 + m, ev, tr))
    cands.sort(key=lambda x: x[0])
    if cands:
        t, ev, tr = cands[-1]
        recent = tmin - t <= 2
        k = ev["kind"]
        first = ev["text"].splitlines()
        body = "；".join(first)
        if recent:
            lab = {"入场": f"现在进 · {tr['dir_name']}", "不做": "信号出现 · 按仓位方案不做", "出场": "该走了", "砍": "该砍了",
                   "加仓": "可以加仓", "走一半": "先走一半", "走出来": "挪止损到保本", "挪止损": "挪止损"}.get(k, k)
            tone = {"入场": "go", "加仓": "go", "走一半": "go", "出场": "stop", "砍": "stop", "不做": "no"}.get(k, "wait")
            return lab, tone, body
        live = [x for x in strat["trades"] if x["state"] == "持仓中"]
        if live:
            tr = live[-1]
            return f"持仓中 · {tr['dir_name']}", "wait", stratlive.describe(tr) + "。按选定的止损和止盈管，到了会提醒。"
    names = "；".join(f"{'做多' if d == 'L' else '做空'}：{c['name']} + {c['stop_name']} + {c['tgt_name']}（{c['src']}）"
                      for d, c in strat["choices"].items())
    if any(x["state"] == "已出场" for x in strat.get("trades") or []):
        done = [x for x in strat["trades"] if x["state"] == "已出场"]
        if tmin > 660 or len(done) == len(strat["choices"]):
            return "今天这笔结束了", "no", "；".join(stratlive.describe(x) for x in done)
    if tmin > 660:
        return "今天没出信号", "no", f"选定的策略（{names}）11:00 前没出信号：今天不做"
    return "等信号", "wait", f"选定：{names}。还没出信号；出了会弹窗。"


def set_strategy(d):
    """盯盘界面改选定策略 / 仓位方案（只限本机）：写今天的纪律设置；锁定后必须写理由，记进修改记录。"""
    import today
    import stratlive
    day = today.session_day()
    p = today.folder(day) / "纪律设置.json"
    if not p.exists():
        raise ValueError("今天还没有纪律设置（盘前报告会建一份，或在 Claude 里说「开始今天」）")
    raw = json.loads(p.read_text(encoding="utf-8"))
    locked = raw.get("状态") == "已锁定"
    why = str(d.get("理由") or "").strip()
    if locked and not why:
        raise ValueError("纪律已经锁定：改策略或仓位要写理由（会记进修改记录）")
    sn, tn, gn = stratlive.names()
    changes = []
    code = str(d.get("代码") or "").upper()
    if code:
        it = next((w for w in raw.get("观察名单") or [] if str(w.get("代码", "")).upper() == code), None)
        if it is None:
            raise ValueError(f"{code} 不在今天纪律设置的观察名单里")
        if d.get("用预案"):
            it.pop("策略", None)
            changes.append(f"{code} 策略改回按预案")
        else:
            e, s, t = d.get("入场"), d.get("止损"), d.get("止盈")
            if e not in sn or s not in tn or t not in gn:
                raise ValueError("入场 / 止损 / 止盈 没选全")
            it["策略"] = {"入场": e, "止损": s, "止盈": t}
            changes.append(f"{code} 策略 → {sn[e]} + {tn[s]} + {gn[t]}")
    if d.get("仓位方案"):
        if d["仓位方案"] not in stratlive.SCHEME_NAMES:
            raise ValueError("仓位方案不认识")
        raw.setdefault("仓位", json.loads(json.dumps(stratlive.DEFAULT_POS)))["方案"] = d["仓位方案"]
        changes.append(f"仓位方案 → {stratlive.SCHEME_NAMES[d['仓位方案']]}")
    if not changes:
        raise ValueError("没有要改的")
    raw.setdefault("修改记录", []).append({"时间": f"{et_now():%H:%M}", "改了什么": "；".join(changes) + "（盯盘界面）",
                                         "理由": why or "（草稿阶段，未写）"})
    p.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    return dict(ok=True, changes=changes)


def verdict(code, b, an, qb, plan, items, live, opt, flow, guard, strat=None):
    """返回 dict(label, tone, reason, grade, checks, chips)。tone：go 可以进 / wait 等 / no 不做 / stop 停手或认错。"""
    s = patterns.settings(cfg_all())
    a, r = an["atr"], an["refs"]
    it = items.get(code)
    pdir = (it or {}).get("方向")
    px = float(b.close.iloc[-1])
    vw = an["vwap"][-1]
    tmin = b.index[-1].hour * 60 + b.index[-1].minute
    st = an["c2"]
    q_dir = 0
    if qb is not None and len(qb):
        qh, ql, qc, qv = (qb[x].values.astype(float) for x in ("high", "low", "close", "volume"))
        qvw = patterns.vwap(qh, ql, qc, qv)
        q_dir = 1 if (qc[-1] > qvw[-1] and qc[-1] > float(qb.open.iloc[0])) else -1 if (qc[-1] < qvw[-1] and qc[-1] < float(qb.open.iloc[0])) else 0
    chips = []
    if guard and not guard.get("note"):
        bad = (guard.get("max") and guard.get("opens", 0) >= int(guard["max"])) or \
              (guard.get("max_loss") and guard.get("pnl") is not None and guard["pnl"] <= -float(guard["max_loss"]))
        chips.append(dict(k="纪律", v=f"{guard.get('opens', 0)}/{guard.get('max') or '不限'} 笔 · " +
                          ("盈亏读不到" if guard.get("pnl") is None else f"${guard['pnl']:,.0f}"), tone="bad" if bad else ""))
    elif not live:
        chips.append(dict(k="纪律", v="回放时没有成交记录", tone=""))
    chips.append(dict(k="QQQ", v={1: "在开盘价和 VWAP 上方", -1: "在开盘价和 VWAP 下方", 0: "方向不明"}[q_dir],
                      tone="up" if q_dir > 0 else "down" if q_dir < 0 else ""))
    if flow and flow.get("d15") is not None:
        chips.append(dict(k="资金 15 分钟", v=_money(flow["d15"]), tone="up" if flow["d15"] > 0 else "down"))
    if opt:
        chips.append(dict(k="gamma", v="正 · 偏震荡" if opt["gex"] > 0 else "负 · 易单边", tone=""))
        if opt.get("vol_call_top") or opt.get("vol_put_top"):
            chips.append(dict(k="今日期权成交最多", v=f"看涨 {opt.get('vol_call_top') or '—':g} · 看跌 {opt.get('vol_put_top') or '—':g}"
                              if opt.get("vol_call_top") and opt.get("vol_put_top") else "—", tone=""))
        wl = []
        if opt.get("call_wall"):
            wl.append(f"上 {opt['call_wall']:g}（{(opt['call_wall'] / px - 1) * 100:+.1f}%）")
        if opt.get("put_wall"):
            wl.append(f"下 {opt['put_wall']:g}（{(opt['put_wall'] / px - 1) * 100:+.1f}%）")
        if wl:
            chips.append(dict(k="期权墙", v=" ".join(wl), tone=""))
    if an.get("box"):
        bx = an["box"]
        chips.append(dict(k="震荡", v=f"{bx[1]:.2f}–{bx[0]:.2f}", tone="box"))

    def out(label, tone, reason, grade=None, checks=None):
        return dict(label=label, tone=tone, reason=reason, grade=grade, checks=checks or [], chips=chips)

    # ① 纪律停手
    if guard and not guard.get("note"):
        if guard.get("max_loss") and guard.get("pnl") is not None and guard["pnl"] <= -float(guard["max_loss"]):
            return out("停手", "stop", f"今日盈亏 ${guard['pnl']:,.0f}，已到单日上限 ${float(guard['max_loss']):,.0f}：今天不再开仓")
        if guard.get("max") and guard.get("opens", 0) >= int(guard["max"]):
            return out("停手", "stop", f"今天已经开了 {guard['opens']} 笔，上限 {guard['max']} 笔：不再开新仓")
    # ② 认错价
    stop_px = (it or {}).get("认错价")
    if stop_px:
        if (pdir == "多" and float(b.low.min()) <= stop_px) or (pdir == "空" and float(b.high.max()) >= stop_px):
            return out("认错", "stop", f"今天已经碰到认错价 {stop_px}：计划的前提不成立，按计划认错，不再按原方向做")
    # ③ 名单
    if plan and not it:
        return out("不做", "no", "不在今天的观察名单里：只看不做")
    # ④ 时间
    if tmin < 576:
        return out("等", "wait", "开盘前 5 根不做：等第 6 根（9:35–9:36）收盘定 C1 方向")
    sv = strat_verdict(strat, tmin)                     # ④½ 选定了策略：按选定的策略说（和策略提醒同一套）
    if sv:
        return out(*sv)
    if tmin > 660:
        return out("不开新仓", "no", "11:00 以后不开新仓；手上有仓按原来的止损和目标管")
    ph, d = st.get("phase"), st.get("dir")
    dd = 1 if d == "多" else -1 if d == "空" else 0
    clash = pdir in ("多", "空") and d in ("多", "空") and pdir != d
    # ⑤ 个人策略 B（VWAP 回踩）入场：确认K收盘后 2 分钟内才算「可以进」；之后报这次信号的结果
    if ph == "入场" and not clash and st.get("trig_t"):
        th, tm = map(int, st["trig_t"].split(":"))
        ago = tmin - (th * 60 + tm)
        if ago > 2:
            res = c2.outcome(b, dict(st, dir=d)) if st.get("trig_idx") is not None else None
            hit = (res or {}).get("hit")
            done = hit in ("目标", "止损", "开盘价已过止损")
            what = {"目标": f"已经到目标（{(res or {}).get('R', 0):+.1f}R）", "止损": "已经止损（-1R）", "开盘价已过止损": "开盘价已过止损"}.get(hit, "还在进行中")
            return out("信号已过", "no", f"{st['trig_t']} 出过个人策略 B（VWAP 回踩）信号（{'做多' if dd > 0 else '做空'}，入场约 {st['entry']:.2f}，"
                                         f"止损 {st['stop']:.2f}，目标 {st['target']:.2f}），{what}。" +
                       ("今天的个人策略 B 结束了。" if done else "没上车就别追；在车上的按原止损和目标管。"))
    if ph == "入场" and not clash:
        stop_usd = abs((st.get("entry") or px) - (st.get("stop") or px))
        g, checks = patterns.grade(dd, pdir if plan else "双向", (px - vw) * dd > 0, dd, q_dir == dd, "VWAP", stop_usd, s, tmin)
        tone = "go" if g in ("A", "B") else "wait"
        return out(f"可以{'做多' if dd > 0 else '做空'} · {g} 级" if g in ("A", "B") else f"信号出现 · {g} 级", tone,
                   f"个人策略 B（VWAP 回踩）确认K出现：入场约 {st['entry']:.2f}，止损 {st['stop']:.2f}，目标 {st['target']:.2f}（2R）" +
                   ("" if g in ("A", "B") else "；条件差太多，按纪律不做"), g, checks)
    # ⑥ 个人策略 A：爆发（只做多）
    if pdir in ("多", "双向", None) and (pdir is not None or not plan):
        for k in range(3):
            bb = b.iloc[:len(b) - k] if k else b
            sig = c2.scan_b(bb, a, qqq=qb[qb.index <= bb.index[-1]] if qb is not None else None, prev_high=r.get("ph"))
            if sig:
                stop_usd = 1.0
                g, checks = patterns.grade(1, pdir if plan else "双向", True, dd, q_dir == 1, "VWAP", stop_usd, s, tmin)
                return out(f"个人策略 A 爆发 · 可以做多 · {g} 级" if g in ("A", "B") else f"个人策略 A 爆发信号 · {g} 级", "go" if g in ("A", "B") else "wait",
                           f"{'刚才' if k else '这一根'}大实体阳线站上 VWAP，目标前高 {sig['target']:.2f}（距离 ${sig['dist']:.2f}）；"
                           "止损按权利金亏 0.5。回测：有希望、没被证实", g, checks)
    if clash and ph in ("C1", "回踩中"):
        return out("不做", "no", f"C1 是{'向上' if dd > 0 else '向下'}，和今天计划方向「{pdir}」相反")
    # ⑦ 震荡（个人策略 B 还在进行中才说「等」）
    if an.get("box") and ph in ("C1", "回踩中", "等信号"):
        bx = an["box"]
        return out("等 · 震荡中", "wait", f"挤在 {bx[1]:.2f}–{bx[0]:.2f}（高 ${bx[0] - bx[1]:.2f}）：区间里不做，等收盘站出去、下一根不收回")
    if ph == "C1":
        return out("等回踩 VWAP", "wait", f"C1 {'向上' if dd > 0 else '向下'}，还没回到 VWAP {vw:.2f}（差 {abs(px - vw):.2f}）；碰到的那一根不进")
    if ph == "回踩中":
        return out("等确认 K", "wait", f"已经回踩到 VWAP：等{'收盘越过前一根高点或看涨吞没' if dd > 0 else '收盘跌破前一根低点或看跌吞没'}，"
                                     f"并收在 VWAP {'上方' if dd > 0 else '下方'}")
    if ph == "等信号":
        return out("等", "wait", "等第 6 根收盘定 C1 方向")
    why = {"不做": "个人策略 B 今天不成立（" + ((an.get("c2_reason") or "") or "条件不满足") + "）",
           "作废": "回调越过 C1 起点，这一波作废", "过时": "等太久没出确认，个人策略 B 今天放弃"}.get(ph, ph or "")
    if an.get("box"):
        why += "；另外现在在震荡区间里"
    return out("不做", "no", why)
