# -*- coding: utf-8 -*-
"""宏观 + 自选股 Word 报告（macro_report.py）的指标表、文字结论（narrative）、走势图和 Word 文档（build_doc）。"""

import os
import tempfile
import traceback
import datetime as dt
from pathlib import Path
import numpy as np

REPORT_DIR = Path(__file__).resolve().parent.parent / "报告"


# risk = +1：上涨偏避险；risk = -1：上涨偏风险偏好
# tv：TradingView 导出文件名里用来识别品种的关键词
INDICATORS = [
    dict(key="VIX",   name="VIX 恐慌指数",     ticker="^VIX",     tv=["VIX"],                   tvsym="CBOE:VIX",  risk=+1, fmt="{:.2f}"),
    dict(key="VXN",   name="VXN 纳指波动率",   ticker="^VXN",     tv=["VXN"],                   tvsym="CBOE:VXN",  risk=+1, fmt="{:.2f}"),
    dict(key="QQQ",   name="QQQ 纳指100 ETF",  ticker="QQQ",      tv=["QQQ"],                   tvsym="NASDAQ:QQQ", risk=-1, fmt="{:.2f}"),
    dict(key="BRENT", name="布伦特原油",       ticker="BZ=F",     tv=["BRN1", "BRN", "UKOIL", "BRENT", "布伦特"], tvsym="ICE:BRN1!", risk=+1, fmt="{:.2f}"),
    dict(key="US10Y", name="美债10年期收益率", ticker="^TNX",     tv=["US10Y"],                 tvsym="TVC:US10Y", risk=+1, fmt="{:.3f}%"),
    dict(key="DXY",   name="美元指数",         ticker="DX-Y.NYB", tv=["DXY"],                   tvsym="TVC:DXY",   risk=+1, fmt="{:.2f}"),
]
IND = {d["key"]: d for d in INDICATORS}


def sgn(x):
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return 0
    return 1 if x > 0 else (-1 if x < 0 else 0)


def f(key, v):
    return IND[key]["fmt"].format(v)


def trend_word(s):
    if s["last"] > s["ma20"] and s["ma20"] > s["ma50"]:
        return "处于上升趋势（高于20日均线，且20日线在50日线之上）"
    if s["last"] < s["ma20"] and s["ma20"] < s["ma50"]:
        return "处于下降趋势（低于20日均线，且20日线在50日线之下）"
    return "趋势不明确（均线交织）"


def chg_txt(s, field="c1"):
    v = s[field]
    if np.isnan(v):
        return "—"
    return f"{v:+.1f}bp" if s["unit"] == "bp" else f"{v:+.2f}%"


def range_text(key, x, lo, hi):
    """描述当前值相对上下关键位的位置，返回以“，”结尾的短句（无关键位时为空）。"""
    lo, hi = (lo or 0), (hi or 0)

    def fv(v):
        return f(key, v)

    def dist(a, b):
        return f"{abs(a - b) * 100:.0f}bp" if key == "US10Y" else f"{abs(a / b - 1) * 100:.1f}%"

    if lo and hi:
        if x > hi:
            return f"已在上方关键位 {fv(hi)} 之上（高出 {dist(x, hi)}），"
        if x < lo:
            return f"已跌破下方关键位 {fv(lo)}（低于 {dist(x, lo)}），"
        pos = (x - lo) / (hi - lo) * 100 if hi > lo else 50
        return (f"处于关键区间 {fv(lo)}–{fv(hi)} 内（区间 {pos:.0f}% 位置，"
                f"距上沿 {dist(x, hi)}、距下沿 {dist(x, lo)}），")
    if hi:
        return f"位于上方关键位 {fv(hi)} {'之上' if x >= hi else '之下'}，"
    if lo:
        return f"位于下方关键位 {fv(lo)} {'之上' if x >= lo else '之下'}，"
    return ""


def narrative(A):
    st = A["st"]
    L = A["cfg"]["关键位"]
    out = {}

    # 第 1 步：情绪
    p = []
    if "VIX" in st:
        v = st["VIX"]
        p.append(f"VIX 最新 {f('VIX', v['last'])}，单日 {chg_txt(v)}，5日 {chg_txt(v, 'c5')}，"
                 f"处于「{A['regime']}」区间：{A['regime_desc']}。在过去一年中处于 {v['pctile']:.0f}% 分位。")
        if v["c1"] >= 10:
            p.append("单日涨幅较大，情绪变化速度比绝对水平更值得警惕。")
    if "VXN" in st:
        x = st["VXN"]
        p.append(f"VXN 最新 {f('VXN', x['last'])}，单日 {chg_txt(x)}。")
    if A["spread"]:
        sp = A["spread"]
        diff = sp["last"] - sp["mean60"]
        if diff > 1.5:
            p.append(f"VXN 比 VIX 高 {sp['last']:.2f}，明显高于60日均值 {sp['mean60']:.2f}：恐慌更集中在科技股。")
        elif diff < -1.5:
            p.append(f"VXN 与 VIX 差值 {sp['last']:.2f}，低于60日均值 {sp['mean60']:.2f}：科技股情绪相对大盘更稳。")
        else:
            p.append(f"VXN 与 VIX 差值 {sp['last']:.2f}，接近60日均值，科技股与大盘情绪同步。")
    out["情绪"] = p

    # 第 2 步：利率与资金
    p = []
    if "US10Y" in st:
        y = st["US10Y"]
        rng = range_text("US10Y", y["last"], L.get("US10Y_下方关键位"), L.get("US10Y_上方关键位"))
        p.append(f"US10Y 最新 {f('US10Y', y['last'])}，单日 {chg_txt(y)}，5日 {chg_txt(y, 'c5')}，"
                 f"{rng}{trend_word(y)}。")
        if y["c5"] > 0:
            p.append("近5日收益率上行，对高估值科技股构成估值压力。")
        elif y["c5"] < 0:
            p.append("近5日收益率下行，估值压力缓解；但若同时股市下跌，可能是衰退担忧带来的避险买债。")
    if "DXY" in st:
        d = st["DXY"]
        p.append(f"美元指数最新 {f('DXY', d['last'])}，单日 {chg_txt(d)}，5日 {chg_txt(d, 'c5')}，{trend_word(d)}。")
        if d["c5"] > 0 and "US10Y" in st and st["US10Y"]["c5"] > 0:
            p.append("利率与美元同步上行，资金面在收紧。")
        elif d["c5"] < 0 and "US10Y" in st and st["US10Y"]["c5"] < 0:
            p.append("利率与美元同步回落，流动性环境偏宽松。")
    out["利率与资金"] = p

    # 第 3 步：通胀
    p = []
    if "BRENT" in st:
        b = st["BRENT"]
        rng = range_text("BRENT", b["last"], L.get("布伦特_下方关键位"), L.get("布伦特_上方关键位"))
        p.append(f"布伦特最新 {f('BRENT', b['last'])}，单日 {chg_txt(b)}，5日 {chg_txt(b, 'c5')}，"
                 f"20日 {chg_txt(b, 'c20')}，{rng}{trend_word(b)}。")
        if "US10Y" in st:
            y5, b5 = sgn(st["US10Y"]["c5"]), sgn(b["c5"])
            if b5 > 0 and y5 > 0:
                p.append("油价与利率同涨：利率上行有通胀预期在推动。")
            elif b5 > 0 and y5 < 0:
                p.append("油价涨但利率跌：利率变化不是通胀驱动，更可能是避险或增长担忧。")
            elif b5 < 0 and y5 > 0:
                p.append("油价跌但利率涨：利率上行来自通胀以外的因素（如美联储表态、供给），需另外关注。")
            elif b5 < 0 and y5 < 0:
                p.append("油价与利率同跌：通胀压力缓解，有利于降息预期。")
        p.append("注意区分：需求旺盛带来的油价上涨与供给冲击（减产、地缘）带来的上涨，对股市影响不同，需结合新闻判断。")
    out["通胀"] = p

    # 第 4 步：价格确认
    p = []
    if "QQQ" in st:
        q = st["QQQ"]
        rng_pos = (q["last"] - q["lo"]) / (q["hi"] - q["lo"]) * 100 if q["hi"] > q["lo"] else 50
        p.append(f"QQQ 最新 {f('QQQ', q['last'])}，单日 {chg_txt(q)}，5日 {chg_txt(q, 'c5')}，20日 {chg_txt(q, 'c20')}，"
                 f"{trend_word(q)}；处于一年高低区间的 {rng_pos:.0f}% 位置。")
        macro_off = A["off5"] - A["on5"]
        if macro_off >= 2 and q["c5"] >= 0:
            p.append("宏观指标偏避险，但 QQQ 价格尚未下跌：价格还没确认，可能存在滞后或分歧。")
        elif macro_off <= -2 and q["c5"] <= 0:
            p.append("宏观指标偏友好，但 QQQ 未跟涨：价格尚未确认，需观察是否有个股/行业层面的拖累。")
        elif macro_off >= 2:
            p.append("宏观偏避险，QQQ 同步走弱：价格已确认避险方向。")
        elif macro_off <= -2:
            p.append("宏观偏友好，QQQ 同步走强：价格已确认风险偏好方向。")
        else:
            p.append("宏观信号不集中，QQQ 走势主要看自身驱动。")
    out["价格确认"] = p
    return out


def summary_points(A):
    pts = []
    st = A["st"]
    pts.append(f"今日 {A['n']} 个传导指标中，{A['off1']} 个指向避险、{A['on1']} 个指向风险偏好；"
               f"近5日为 {A['off5']} 比 {A['on5']}。")
    if "VIX" in st:
        pts.append(f"VIX {f('VIX', st['VIX']['last'])}（{A['regime']}），"
                   f"US10Y {f('US10Y', st['US10Y']['last']) if 'US10Y' in st else '—'}，"
                   f"DXY {f('DXY', st['DXY']['last']) if 'DXY' in st else '—'}。")
    ok = [c for c in A["chain"] if c["c5"] is True]
    pts.append(f"传导链（5日）{len(ok)}/{len(A['chain'])} 个环节符合典型方向"
               + ("，链条通畅，信号可信度较高。" if len(ok) >= 4 else "，链条不完整，信号存在分歧。"))
    high = [a for a in A["alerts"] if a[0] == "高"]
    pts.append(f"触发 {len(A['alerts'])} 条警报，其中高级别 {len(high)} 条。" if A["alerts"] else "今日无警报触发。")
    if A["verdict"] == "分歧 / 中性":
        pts.append("按你的工作流规则：指标方向矛盾时，适合降低仓位、等待方向明确。")
    return pts


# ---------------------------------------------------------------- 图表
def make_chart(data, cfg, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    L = cfg["关键位"]
    levels = {
        "VIX": [L["VIX_紧张线"], L["VIX_恐慌线"]],
        "VXN": [L["VXN_紧张线"], L["VXN_恐慌线"]],
        "QQQ": [L["QQQ_下方支撑"]],
        "BRENT": [L["布伦特_上方关键位"], L.get("布伦特_下方关键位")],
        "US10Y": [L["US10Y_上方关键位"], L.get("US10Y_下方关键位")],
        "DXY": [L["DXY_上方关键位"]],
    }
    titles = dict(VIX="VIX", VXN="VXN", QQQ="QQQ", BRENT="Brent", US10Y="US10Y (%)", DXY="DXY")
    fig, axes = plt.subplots(3, 2, figsize=(10, 9))
    for ax, d in zip(axes.flat, INDICATORS):
        k = d["key"]
        s = data.get(k)
        ax.set_title(titles[k], fontsize=11, loc="left")
        if s is None:
            ax.text(0.5, 0.5, "No data", ha="center", va="center", transform=ax.transAxes)
            continue
        s = s.tail(126)
        ax.plot(s.index, s.values, color="#1f4e79", lw=1.4)
        ax.plot(s.index, s.rolling(20).mean(), color="#e69138", lw=1, alpha=0.9, label="MA20")
        lo, hi = s.min(), s.max()
        for lv in levels[k]:
            if lv and lo * 0.8 <= lv <= hi * 1.2:
                ax.axhline(lv, color="#c00000", ls="--", lw=0.9, alpha=0.7)
        ax.grid(alpha=0.25)
        ax.tick_params(labelsize=8)
        for lab in ax.get_xticklabels():
            lab.set_rotation(30)
    axes.flat[0].legend(fontsize=8, loc="upper left")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


# ---------------------------------------------------------------- Word
def build_doc(A, data, src, out_path, extra=None, stock_src="", top_lines=None):
    from docx import Document
    from docx.shared import Pt, RGBColor, Cm
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.oxml.ns import qn

    FONT = "PingFang SC"
    RED, GREEN, GREY, ORANGE = RGBColor(0xC0, 0, 0), RGBColor(0, 0x80, 0x3C), RGBColor(0x66, 0x66, 0x66), RGBColor(0xB4, 0x5F, 0x06)

    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    for side in ("left_margin", "right_margin"):
        setattr(sec, side, Cm(2))
    sec.top_margin = sec.bottom_margin = Cm(2)

    def set_font(style_name, size=None, bold=None, color=None):
        stl = doc.styles[style_name]
        stl.font.name = FONT
        stl.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
        if size:
            stl.font.size = Pt(size)
        if bold is not None:
            stl.font.bold = bold
        if color is not None:
            stl.font.color.rgb = color

    set_font("Normal", 10.5)
    for h, sz in (("Title", 22), ("Heading 1", 15), ("Heading 2", 12.5)):
        set_font(h, sz, True, RGBColor(0x1F, 0x3A, 0x5F))

    def run_font(r):
        r.font.name = FONT
        r._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), FONT)
        return r

    def para(text="", bold=False, color=None, size=None, style=None, space_after=None):
        p = doc.add_paragraph(style=style)
        if space_after is not None:
            p.paragraph_format.space_after = Pt(space_after)
        if text:
            r = run_font(p.add_run(text))
            r.bold = bold
            if color is not None:
                r.font.color.rgb = color
            if size:
                r.font.size = Pt(size)
        return p

    def table(headers, rows, widths=None, colors=None, size=9.5):
        t = doc.add_table(rows=1, cols=len(headers))
        t.style = "Light Grid Accent 1"
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        for i, h in enumerate(headers):
            c = t.rows[0].cells[i]
            c.text = ""
            hr = run_font(c.paragraphs[0].add_run(h))
            hr.bold = True
            if size < 9.5:
                hr.font.size = Pt(size)
        for ri, row in enumerate(rows):
            cells = t.add_row().cells
            for i, v in enumerate(row):
                cells[i].text = ""
                r = run_font(cells[i].paragraphs[0].add_run(str(v)))
                r.font.size = Pt(size)
                if colors and colors[ri] and colors[ri][i] is not None:
                    r.font.color.rgb = colors[ri][i]
        if widths:
            t.autofit = False
            for i, w in enumerate(widths):
                t.columns[i].width = Cm(w)
            for row in t.rows:
                for i, w in enumerate(widths):
                    row.cells[i].width = Cm(w)
        return t

    st = A["st"]
    last_date = max(s["date"] for s in st.values())
    now = dt.datetime.now()

    # 标题
    import version
    tp = doc.add_paragraph(style="Title")
    run_font(tp.add_run(f"玉衡5.0 日报 · v{version.get()}"))
    para(f"数据截至 {last_date}（最近交易日收盘 / 盘中最新）　·　生成于 {now:%Y-%m-%d %H:%M}", color=GREY, size=9)
    import osutil
    et_d = osutil.et_now().date()
    if et_d > last_date and not osutil.is_trading_day(et_d):
        para("今天休市，数据为上一个交易日。", color=GREY, size=9)
    kinds = [src[d["key"]]["kind"] for d in INDICATORS]
    parts = [f"{k} {kinds.count(k)} 个" for k in ("TradingView", "Yahoo", "模拟", "缺失") if kinds.count(k)]
    para("数据来源：" + "，".join(parts) + "（明细见文末「数据来源」）", color=GREY, size=9)

    # 1. 结论
    doc.add_heading("一、结论速览", level=1)
    vcolor = RED if "避险" in A["verdict"] else (GREEN if "风险偏好" in A["verdict"] else ORANGE)
    p = para()
    run_font(p.add_run("市场环境：")).bold = True
    r = run_font(p.add_run(A["verdict"]))
    r.bold, r.font.color.rgb, r.font.size = True, vcolor, Pt(14)
    run_font(p.add_run(f"　（综合分 {A['score']:+d}，正数偏避险，负数偏风险偏好）")).font.color.rgb = GREY
    for t_ in summary_points(A) + list(top_lines or []):
        para(t_, style="List Bullet")

    # 2. 警报
    doc.add_heading("二、警报", level=1)
    if A["alerts"]:
        cmap = {"高": RED, "中": ORANGE, "提示": GREY}
        table(["级别", "内容"], [[a[0], a[1]] for a in A["alerts"]], widths=[2, 15],
              colors=[[cmap[a[0]], None] for a in A["alerts"]])
    else:
        para("今日没有指标临近或突破关键位，也没有单日异动和共振。")

    # 3. 概览表
    doc.add_heading("三、六指标概览", level=1)
    rows, cols = [], []
    for d in INDICATORS:
        k = d["key"]
        if k not in st:
            rows.append([d["name"], "数据缺失", "", "", "", "", "", ""])
            cols.append(None)
            continue
        s = st[k]
        state = A["level_status"].get(k, "正常")
        rows.append([d["name"], f(k, s["last"]), chg_txt(s), chg_txt(s, "c5"), chg_txt(s, "c20"),
                     f"{s['vs_ma20']:+.1f}%", f"{s['pctile']:.0f}%", state])
        day_risk = sgn(s["c1"]) * d["risk"]
        c_day = RED if day_risk > 0 else (GREEN if day_risk < 0 else None)
        c_state = RED if ("突破" in state or "跌破" in state) else (ORANGE if "临近" in state else None)
        cols.append([None, None, c_day, None, None, None, None, c_state])
    table(["指标", "最新", "1日", "5日", "20日", "相对MA20", "1年分位", "状态"], rows,
          widths=[3.6, 1.9, 1.7, 1.7, 1.7, 1.9, 1.6, 2.6], colors=cols)
    para("「1日」颜色：红 = 当日变动指向避险，绿 = 指向风险偏好（例如 VIX 上涨记红，QQQ 上涨记绿）。",
         color=GREY, size=8.5)

    # 4. 看盘顺序
    doc.add_heading("四、按看盘顺序分析", level=1)
    nar = narrative(A)
    titles = [("情绪", "第 1 步　情绪：VIX / VXN"),
              ("利率与资金", "第 2 步　原因：US10Y / 美元指数"),
              ("通胀", "第 3 步　通胀：布伦特原油"),
              ("价格确认", "第 4 步　结果：QQQ 是否确认")]
    for key, title in titles:
        doc.add_heading(title, level=2)
        for line in nar.get(key) or ["数据缺失，本步跳过。"]:
            para(line)

    # 5. 传导链
    doc.add_heading("五、传导链检查", level=1)
    para("典型避险链：油价↑ → 通胀预期↑ → US10Y↑ → 美元↑ → QQQ↓ → VIX/VXN↑（风险偏好时方向全部相反）。"
         "下表检查每个环节今天和近5日是否按典型方向联动。")

    def mark(v):
        return "—" if v is None else ("✓ 符合" if v else "✗ 背离")

    def mcol(v):
        return None if v is None else (GREEN if v else RED)

    table(["环节", "逻辑", "1日", "5日"],
          [[c["title"], c["why"], mark(c["c1"]), mark(c["c5"])] for c in A["chain"]],
          widths=[3.5, 6.5, 3.5, 3.5],
          colors=[[None, None, mcol(c["c1"]), mcol(c["c5"])] for c in A["chain"]])
    ok5 = sum(1 for c in A["chain"] if c["c5"] is True)
    para(f"近5日 {ok5}/{len(A['chain'])} 个环节符合典型方向。符合越多，说明当前行情由宏观主线驱动，信号越可信；"
         "背离多则说明有其他因素（财报、个股、政策事件）在主导。")

    # 6. 图表
    doc.add_heading("六、近半年走势", level=1)
    with tempfile.TemporaryDirectory() as td:
        png = os.path.join(td, "chart.png")
        make_chart(data, A["cfg"], png)
        doc.add_picture(png, width=Cm(17))
        doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
    para("蓝线为收盘价，橙线为20日均线，红色虚线为你设置的关键位。", color=GREY, size=8.5)

    # 7–10. 第二个平台：自选股
    if extra is not None:
        try:
            extra(dict(para=para, table=table, heading=lambda t, lv: doc.add_heading(t, level=lv),
                       page_break=lambda: doc.add_page_break(),
                       RED=RED, GREEN=GREEN, GREY=GREY, ORANGE=ORANGE))
        except Exception:
            doc.add_heading("自选股", level=1)
            para("自选股部分生成失败，详情见「报告/错误日志.txt」。", color=RED)
            (REPORT_DIR / "错误日志.txt").write_text(traceback.format_exc(), encoding="utf-8")

    # 数据来源
    doc.add_heading("数据来源", level=1)
    kcol = {"TradingView": GREEN, "Yahoo": ORANGE, "缺失": RED}
    table(["指标", "来源", "数据截至", "备注"],
          [[d["name"], src[d["key"]]["label"],
            str(st[d["key"]]["date"]) if d["key"] in st else "—", src[d["key"]]["note"]]
           for d in INDICATORS],
          widths=[3.4, 3.8, 2.4, 7.4],
          colors=[[None, kcol.get(src[d["key"]]["kind"]), None, None] for d in INDICATORS])
    para("程序优先使用「TradingView数据」文件夹中未过期的 CSV（与你看盘的数值一致）；没有或过期时改用 Yahoo Finance。"
         "Yahoo 的布伦特（BZ=F）、美元指数（DX-Y.NYB）、美债（^TNX）与 TradingView 的 ICE:BRN1!、TVC:DXY、TVC:US10Y "
         "因合约与收盘时间不同会有小幅差异，但不影响方向和趋势判断。", color=GREY, size=9)
    if stock_src:
        para("自选股日K来源：" + stock_src + "。moomoo 来源需要本机运行 OpenD；未运行时自动改用 Yahoo。", color=GREY, size=9)

    # 说明
    doc.add_heading("说明", level=1)
    for t_ in [
        "宏观关键位与阈值在项目文件夹的「设置.json」中修改。VIX/VXN 区间为经验值；US10Y、DXY、布伦特、QQQ 的关键位请按自己的判断设置。",
        "个股关键位、板块ETF、放量倍数、RSI 阈值和公司档案在项目文件夹的「个股设置.xlsx」中修改。",
        "本报告由程序按固定规则生成，仅用于辅助复盘，不构成投资建议。",
    ]:
        para(t_, color=GREY, size=9)

    doc.save(out_path)


# ---------------------------------------------------------------- 主程序
