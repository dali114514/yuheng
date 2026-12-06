# -*- coding: utf-8 -*-
"""自选股（stocks.py 算出的结果）写进 Word 报告：每只一段（add_to_doc）和数据来源表（source_rows）。"""

import datetime as dt
import numpy as np


def trend_txt(r):
    if r["last"] > r["ma20"] > r["ma50"]:
        t = "上升趋势"
    elif r["last"] < r["ma20"] < r["ma50"]:
        t = "下降趋势"
    else:
        t = "震荡"
    if not np.isnan(r["ma200"]):
        t += "，200日线" + ("上方" if r["last"] > r["ma200"] else "下方")
    return t


def macd_state(r):
    pos = "零轴上" if r["dif"] > 0 else "零轴下"
    if r["cross"]:
        ago, kind, p = r["cross"]
        return f"{pos}，{'今日' if ago == 0 else f'{ago}天前'}{kind}"
    return f"{pos}，{'多头' if r['dif'] > r['dea'] else '空头'}排列"


def link_txt(r):
    cr = r.get("corr", np.nan)
    if np.isnan(cr):
        return "—"
    if cr >= 0.7:
        return f"高度同步（相关 {cr:.2f}）"
    if cr >= 0.4:
        return f"较同步（相关 {cr:.2f}）"
    return f"走势较独立（相关 {cr:.2f}）"


# ================================================================ 写入报告
def add_to_doc(S, h):
    """h：报告的排版工具（para / table / heading / colors）。"""
    para, table, heading = h["para"], h["table"], h["heading"]
    RED, GREEN, GREY, ORANGE = h["RED"], h["GREEN"], h["GREY"], h["ORANGE"]
    R = S["results"]

    def f1(x, unit="%"):
        return "—" if x is None or (isinstance(x, float) and np.isnan(x)) else f"{x:+.1f}{unit}"

    def col(x):
        return None if x is None or np.isnan(x) else (GREEN if x < 0 else RED if x > 0 else None)   # 红涨绿跌，与 moomoo 一致

    heading("七、自选股总览", 1)
    para(f"共 {len(R)} 只（列表来源：{S['watch_src']}；关键位：自定义 {S['n_lines']} 条 + moomoo 价格提醒 {S['n_reminders']} 条）。"
         "按板块分组（▌开头的是板块汇总行：成员平均涨跌和上涨家数），组内按今日信号数量排序。", color=GREY, size=9)
    if S["missing"]:
        para("没有拿到数据：" + "、".join(S["missing"]), color=RED, size=9)
    import sectors as SEC
    R = sorted(R, key=lambda r: (SEC.order(r["sector"]), -sum(1 for s in r["signals"] if s[0] == "高"), -len(r["signals"])))
    rows, cols = [], []
    cur = object()
    for r in R:
        if r["sector"] != cur:
            cur = r["sector"]
            mem = [x for x in R if x["sector"] == cur]
            a1 = float(np.nanmean([x["c1"] for x in mem]))
            a5 = float(np.nanmean([x["c5"] for x in mem]))
            rows.append([f"▌{SEC.label(cur)}", "", f1(a1), f1(a5), "", "", "",
                         f"{sum(1 for x in mem if x['c1'] > 0)}/{len(mem)} 只上涨", ""])
            cols.append([ORANGE, None, col(a1), col(a5), None, None, None, None, None])
        rsi_c = RED if r["rsi"] < 30 or r["rsi"] > 70 else None
        vr_c = ORANGE if r["vr"] >= 1.5 else None
        lv = [l for l in r["levels"] if l["state"] and not l["state"].startswith("已在")]
        lv_txt = "；".join(f"{l['type']}{l['price']:.2f} {l['state'].split('（')[0]}" for l in lv) or "—"
        rows.append([f"{r['name']}\n{r['code']}", f"{r['last']:.2f}", f1(r["c1"]), f1(r["c5"]),
                     f"{r['rsi']:.0f}", macd_state(r), f"{r['vr']:.1f}x", lv_txt, f1(r.get("rs5"))])
        cols.append([None, None, col(r["c1"]), col(r["c5"]), rsi_c,
                     RED if "金叉" in macd_state(r) else GREEN if "死叉" in macd_state(r) else None,
                     vr_c, ORANGE if lv else None, col(r.get("rs5"))])
    table(["股票", "收盘", "1日", "5日", "RSI14", "MACD", "量比", "关键位", "5日相对板块"],
          rows, widths=[2.4, 1.5, 1.4, 1.4, 1.2, 2.6, 1.2, 3.6, 1.7], colors=cols, size=8.5)
    para("量比 = 当日成交量 ÷ 过去 20 日平均成交量。5日相对板块 = 个股5日涨跌幅 − 对比ETF 5日涨跌幅，正数表示跑赢板块。"
         "颜色与 moomoo 一致：红涨绿跌。", color=GREY, size=8.5)

    heading("八、个股信号", 1)
    any_sig = False
    cmap = {"高": RED, "中": ORANGE, "提示": GREY}
    srows, scols = [], []
    for r in R:
        for lvl, txt in r["signals"]:
            srows.append([lvl, f"{r['name']} {r['code']}", txt])
            scols.append([cmap[lvl], None, None])
            any_sig = True
    if any_sig:
        order = {"高": 0, "中": 1, "提示": 2}
        z = sorted(zip(srows, scols), key=lambda t: order[t[0][0]])
        table(["级别", "股票", "信号"], [a for a, _ in z], widths=[1.4, 3.4, 12.2], colors=[b for _, b in z], size=9)
    else:
        para("今日自选股没有触发 RSI、MACD、放量或关键位信号。")

    heading("九、板块联动", 1)
    para("每个板块用对比ETF代表板块方向。「同涨同跌」看近60日个股与ETF日涨跌的相关系数："
         "0.7 以上高度同步（主要受板块和大环境驱动），0.4 以下走势独立（主要看个股自身消息）。", color=GREY, size=9)
    rows, cols = [], []
    for s in S["sectors"]:
        rows.append([s["name"], s["etf"], f1(s["e1"]), f1(s["e5"]), f1(s["s1"]),
                     f"{s['ups']}/{s['n']}", "—" if np.isnan(s["corr"]) else f"{s['corr']:.2f}",
                     "、".join(m["code"] for m in s["members"])])
        cols.append([None, None, col(s["e1"]), col(s["e5"]), col(s["s1"]), None, None, None])
    table(["板块", "ETF", "ETF 1日", "ETF 5日", "成员平均1日", "上涨家数", "平均相关", "成员"],
          rows, widths=[2.6, 1.3, 1.5, 1.5, 1.9, 1.5, 1.5, 5.2], colors=cols, size=9)
    lines_ = []
    for s in S["sectors"]:
        if np.isnan(s["e1"]):
            continue
        same = all(np.sign(m["c1"]) == np.sign(s["e1"]) for m in s["members"])
        diverge = [m for m in s["members"] if np.sign(m["c1"]) != np.sign(s["e1"]) and abs(m["c1"] - s["e1"]) >= 1.5]
        if same and s["n"] > 1:
            lines_.append(f"{s['name']}：成员与 {s['etf']} 今日同向（{'同涨' if s['e1'] > 0 else '同跌'}），板块效应明显。")
        elif diverge:
            lines_.append(f"{s['name']}：{'、'.join(m['name'] for m in diverge)} 与板块方向相反，留意个股消息。")
    groups = SEC.group([(r["sector"], r["c1"], r) for r in S["results"]])
    for a in SEC.anomalies(groups):
        lines_.insert(0, "⚡ 板块集体异动：" + SEC.anomaly_text(a))
    for t in lines_:
        para(t)

    heading("十、个股档案", 1)
    para("业务、优势、催化剂和利好/利空来自你在「个股设置.xlsx → 公司档案」里写的内容；财报日和新闻标题为自动获取（英文原标题，未做利好利空判断）。",
         color=GREY, size=9)
    for r in R:
        heading(f"{r['name']}（{r['code']}）　{r['last']:.2f}　{f1(r['c1'])}", 2)
        pr, ex = r["profile"], r["extra"]
        para(f"板块：{r['sector'] or '未分类'}（对比 {r['etf']}，{link_txt(r)}）　趋势：{trend_txt(r)}", size=9.5, space_after=2)
        for label in ("基本业务", "核心产品/优势", "未来动作/催化剂", "利好", "利空", "我的观点"):
            if pr.get(label):
                para(f"{label}：{pr[label]}", size=9.5, space_after=2)
        ed = ex.get("earnings")
        if ed:
            from zoneinfo import ZoneInfo
            days = (ed - dt.datetime.now(ZoneInfo("America/New_York")).date()).days
            warn = days >= 0 and days <= 14
            para(f"下次财报：{ed}（{'还有 ' + str(days) + ' 天' if days >= 0 else '已过'}）" +
                 ("　⚠ 两周内发财报，注意波动和指引" if warn else ""),
                 color=ORANGE if warn else None, size=9.5, space_after=2)
        if r["levels"]:
            para("关键位：" + "；".join(
                f"{l['type']} {l['price']:.2f}（{l['src']}{'，' + l['note'] if l['note'] else ''}）距 {l['dist']:+.1f}%"
                for l in r["levels"]), size=9.5, space_after=2)
        for n in ex.get("news", []):
            para(f"· {n['date']} {n['title']}" + (f"（{n['src']}）" if n["src"] else ""), color=GREY, size=9, space_after=2)
        if not any(pr.get(k) for k in ("基本业务", "核心产品/优势", "未来动作/催化剂", "利好", "利空")):
            para("（公司档案还没填写）", color=GREY, size=9, space_after=2)


def source_rows(S):
    from collections import Counter
    cnt = Counter(S["ksrc"].values())
    return "，".join(f"{k} {v} 个" for k, v in cnt.items())
