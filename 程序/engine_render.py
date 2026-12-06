# -*- coding: utf-8 -*-
"""盘感引擎（engine.py）的 Kill Zone 时段、相似日叠图（plot_analogs）和给人看的文字结论（render）。"""

import math
from pathlib import Path
import numpy as np
import pandas as pd
import osutil

BASE = Path(__file__).resolve().parent.parent


HOT = BASE / "数据" / "热数据"


def zones(cfg=None):
    """Kill Zone（美东，分钟数区间 (a, b]，K 线结束时间在里面就算）。和盘感训练共用 设置.json → 盘感训练 → Kill_Zone。"""
    if cfg is None:
        cfg = osutil.load_cfg()
    out = []
    for z in (cfg.get("盘感训练") or {}).get("Kill_Zone") or ["09:30-11:00", "13:30-16:00"]:
        try:
            a, b = [int(x[:2]) * 60 + int(x[3:5]) for x in str(z).replace("–", "-").split("-")]
            if 570 <= a < b <= 960:
                out.append((a, b))
        except Exception:
            pass
    return out or [(570, 660), (810, 960)]


def zone_name(z):
    return f"{z[0] // 60:02d}:{z[0] % 60:02d}–{z[1] // 60:02d}:{z[1] % 60:02d}"


def in_zone(minute, zs):
    return any(a < minute <= b for a, b in zs)


def plot_analogs(code, b, f, top, st, verdict, out_dir=None, k=10):
    """画图：上 = 今天到现在的 5 分钟K + VWAP；下 = 今天和最像的 k 天，都按（价格 - 开盘价）÷ 日线 ATR 画在同一张图上。"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import c2
    import history
    plt.rcParams["font.sans-serif"] = ["PingFang SC", "Heiti TC", "Arial Unicode MS", "STHeiti", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    A = f["atr"]
    t_now = f["t"]
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(11, 8.5), gridspec_kw=dict(height_ratios=[1, 1.25]))
    # 上：今天 5 分钟K
    bb = c2.session(b)
    t = bb.index.hour * 60 + bb.index.minute
    g = bb.groupby((t - 571) // 5).agg(open=("open", "first"), high=("high", "max"), low=("low", "min"), close=("close", "last"))
    hh, ll, cc, vv = (bb[x].values.astype(float) for x in ("high", "low", "close", "volume"))
    vw = np.cumsum((hh + ll + cc) / 3 * vv) / np.maximum(np.cumsum(vv), 1e-9)
    for i, (_, r) in enumerate(g.iterrows()):
        up = r.close >= r.open
        col = "#2a9d55" if up else "#d1453b"
        ax1.vlines(i, r.low, r.high, color=col, lw=1)
        ax1.add_patch(plt.Rectangle((i - 0.35, min(r.open, r.close)), 0.7, max(abs(r.close - r.open), 1e-6), color=col))
    xv = (np.arange(len(vw)) + 1) / 5 - 1
    ax1.plot(xv, vw, color="#7a5af5", lw=1.2, label="VWAP")
    ax1.axhline(float(bb["open"].iloc[0]), color="#999", lw=0.8, ls=":", label="开盘价")
    ax1.set_xlim(-1, 78)
    ax1.set_xticks(range(0, 79, 6))
    ax1.set_xticklabels([f"{(570 + 5 * (x + 1)) // 60}:{(570 + 5 * (x + 1)) % 60:02d}" for x in range(0, 79, 6)], fontsize=8)
    ax1.set_title(f"{code} 今天 · 5 分钟K（到 {t_now:%H:%M}）　现价 {f['price']:.2f}　VWAP {f['vwap']:.2f}　日线 ATR {A:.2f}", fontsize=11)
    ax1.legend(loc="upper left", fontsize=8)
    ax1.grid(alpha=0.2)
    # 下：相似日叠图
    n_now = len(bb)
    o0 = float(bb["open"].iloc[0])
    paths = []
    for _, r in top.head(k).iterrows():
        d = pd.Timestamp(r["date"])
        try:
            m = c2.session(history.load(r["code"], "1m", start=f"{d:%Y-%m-%d} 09:30:00", end=f"{d:%Y-%m-%d} 16:00:00"))
            a = c2.daily_atr(r["code"], f"{d:%Y-%m-%d}")
        except Exception:
            continue
        if not len(m) or not a:
            continue
        y = (m["close"].values.astype(float) - float(m["open"].iloc[0])) / a
        x = np.arange(1, len(y) + 1)
        ax2.plot(x[:n_now], y[:n_now], color="#9aa5b1", lw=0.8, alpha=0.8)
        ax2.plot(x[n_now - 1:], y[n_now - 1:], color="#c4c9cf", lw=0.8, alpha=0.9)
        ax2.annotate(f"{r['code']} {d:%m-%d}", (x[-1], y[-1]), fontsize=6.5, color="#6b7480")
        paths.append(np.pad(y, (0, max(0, 390 - len(y))), constant_values=np.nan)[:390])
    if paths:
        P = np.vstack(paths)
        med = np.nanmedian(P, axis=0)
        xs = np.arange(1, 391)
        ax2.plot(xs[n_now - 1:], med[n_now - 1:], color="#e08a1e", lw=2, ls="--", label="相似日的中位数（之后）")
    y_now = (cc - o0) / A
    ax2.plot(np.arange(1, len(y_now) + 1), y_now, color="#1f6feb", lw=2.2, label=f"今天 {code}")
    ax2.axvline(n_now, color="#1f6feb", lw=0.8, ls=":")
    ax2.axhline(0, color="#999", lw=0.6)
    ax2.set_xlim(0, 391)
    ticks = list(range(0, 391, 30))
    ax2.set_xticks(ticks)
    ax2.set_xticklabels([f"{(570 + x) // 60}:{(570 + x) % 60:02d}" for x in ticks], fontsize=8)
    ax2.set_ylabel("（价格 - 开盘价）÷ 日线 ATR")
    L, S = st["long"], st["short"]
    cu = st["close_up"]
    ax2.set_title(f"最像的 {min(k, len(top))} 天（共比了 {st['N']} 个）：做多平均 {L['mean']:+.2f}R（基准 {L['base']:+.2f}），"
                  f"做空 {S['mean']:+.2f}R（基准 {S['base']:+.2f}），到收盘上涨 {cu[0] * 100:.0f}%（基准 {cu[2] * 100:.0f}%）",
                  fontsize=10)
    ax2.legend(loc="upper left", fontsize=8)
    ax2.grid(alpha=0.2)
    fig.text(0.5, 0.005, f"引擎结论：{verdict}。2026-11-17 走前验证：相似匹配对后续走势没有预测力，图只说明「历史上这种走势通常怎么样」，不是信号。",
             ha="center", fontsize=8.5, color="#8a3b12")
    fig.tight_layout(rect=(0, 0.02, 1, 1))
    out_dir = Path(out_dir or HOT)
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / f"盘感_{code}_{t_now:%H%M}.png"
    fig.savefig(p, dpi=110)
    plt.close(fig)
    return p


def _p(x):
    return "—" if x is None or x != x else f"{x * 100:.0f}%"


def _r(x):
    return "—" if x is None or x != x else f"{x:+.2f}R"


def render(code, f, n, st, top, ctx, verdict, why, lv, s, cfg):
    A = f["atr"]
    L, S = st["long"], st["short"]
    risk = float(s["止损_ATR"])
    cu = st["close_up"]
    lines = [f"# 盘感判断 · {code} · {f['t']:%Y-%m-%d %H:%M}（美东）", "",
             f"## 结论：{verdict}", ""]
    lines += [f"- {x}" for x in why] or []
    if lv and verdict.startswith(("可以追", "等回", "等反")):
        d = "多" if "多" in verdict else "空"
        lines += [f"- 衡量用的价位：现价约 {lv['entry']:.2f}，止损 {lv['stop']:.2f}（{risk} 倍 ATR），"
                  f"目标 {lv['target']:.2f}（{s['目标_R']}R）。这是统计用的尺子，实际按你的打法（C2 极值外止损）来"]
        if verdict.startswith(("等回", "等反")):
            lines.append(f"- 等的位置：VWAP {f['vwap']:.2f} 附近出现确认组合（收盘越过前一根高点 / 吞没）再进；"
                         f"回踩时如果{'跌破' if d == '多' else '站上'} VWAP 后收不回来，这次就算了")
    # 现在
    lines += ["", "## 现在是什么情况", "",
              f"- 现价 {f['price']:.2f}，VWAP {f['vwap']:.2f}，日线 ATR {A:.2f}（前一天的 14 日 ATR）",
              f"- 对开盘 {f['ret']:+.2f} 倍 ATR，离 VWAP {f['vw']:+.2f}，最近 15 分钟 {f['r15']:+.2f}、5 分钟 {f['r5']:+.2f}，"
              f"跳空 {f['gap']:+.2f}，今日振幅 {f['rng']:.2f}，在今日区间的 {f['pos'] * 100:.0f}% 位置",
              "- 成交量：" + (f"约是平时同一时刻的 {math.exp(f['rv']):.1f} 倍" if f.get("rv") == f.get("rv") and f.get("rv") is not None else "没有足够历史比较"),
              ("- QQQ：对开盘 {:+.2f} 倍 ATR，离 VWAP {:+.2f}".format(f["q_ret"], f["q_vw"]) if f.get("q_ret") is not None
               and f.get("q_ret") == f.get("q_ret") else "- QQQ：读不到（不参与比较）")]
    c2 = ctx.get("c2") or {}
    if c2:
        lines.append(f"- 早盘 C2 监测：{c2.get('phase', '')}{(' · ' + c2['dir']) if c2.get('dir') else ''}　{c2.get('reason', '')}")
    zs = zones(cfg)
    lines.append(f"- Kill Zone：{'在里面' if in_zone(570 + f['n_live'], zs) else '不在'}（{'、'.join(zone_name(z) for z in zs)}）")
    # 统计
    lines += ["", f"## 历史上最像的 {st['N']} 个情形后来怎么走", "",
              f"同一时刻（开盘后约 {n} 分钟）、只用 {f['t']:%Y-%m-%d} 之前的日子；每个日期只取最像的一只股票。"
              f"基准 = 同一时刻所有 {st['N_base']:,} 个样本。", "",
              "| 从下一根开盘进场（止损 {0} 倍 ATR，目标 {1}R，扣成本 {2}R） | 相似情形 | 95% 区间 | 基准 | 收缩后 |".format(
                  risk, s["目标_R"], s["成本_R"]),
              "| --- | --- | --- | --- | --- |",
              f"| 做多：赢率（先到目标） | {_p(L['win'])} | {_p(L['win_ci'][0])}–{_p(L['win_ci'][1])} | {_p(L['win_base'])} | |",
              f"| 做多：平均每笔 | {_r(L['mean'])} | {_r(L['lo'])} ~ {_r(L['hi'])} | {_r(L['base'])} | **{_r(L['shrunk'])}** |",
              f"| 做空：赢率（先到目标） | {_p(S['win'])} | {_p(S['win_ci'][0])}–{_p(S['win_ci'][1])} | {_p(S['win_base'])} | |",
              f"| 做空：平均每笔 | {_r(S['mean'])} | {_r(S['lo'])} ~ {_r(S['hi'])} | {_r(S['base'])} | **{_r(S['shrunk'])}** |",
              f"| 到收盘上涨的比例 | {_p(cu[0])} | {_p(cu[1][0])}–{_p(cu[1][1])} | {_p(cu[2])} | |",
              f"| 到收盘涨跌（中位数，倍 ATR） | {st['to_close'][0]:+.2f} | | {st['to_close'][1]:+.2f} | |",
              f"| 30 / 60 分钟后（中位数，倍 ATR） | {st['m30'][0]:+.2f} / {st['m60'][0]:+.2f} | | {st['m30'][1]:+.2f} / {st['m60'][1]:+.2f} | |",
              f"| 之后最多往上 / 往下（平均，倍 ATR） | {st['up']:.2f} / {st['down']:.2f} | | | |", "",
              f"怎么读：赢率 = 先碰到目标的比例；有一部分单子到收盘都没碰到止损或目标、按收盘价平，所以看「平均每笔」最准。"
              f"「收缩后」= 把相似情形的平均 R 往基准拉（样本越少拉得越多），结论只看它和 95% 区间："
              f"收缩后 ≥ {s['追单最小优势_R']}R 而且区间下沿 > 0 才算有优势。"]
    # 信息面
    lines += ["", "## 信息面（列出来给你判断，不进概率）", ""]
    news = ctx.get("news") or []
    lines += [f"- {d[5:]} {t} {title}" for d, t, title in news] or ["- 今天和昨天没有这只股票的新闻"]
    tw, heat = ctx.get("tw"), ctx.get("heat")
    if tw:
        lines.append(f"- 推特（今天 Grok 雷达）：看涨 {tw[0]}、看跌 {tw[1]}")
    if heat:
        lines.append(f"- Reddit：提及 {heat[0]}，是 24 小时前的 {heat[1]:.1f} 倍")
    w = ctx.get("w")
    if ctx.get("plan"):
        p = ctx["plan"]
        lines.append(f"- 今天的计划（{p.get('状态')}）：{p.get('偏向')}，{p.get('一句话') or ''}"
                     + (f"；{code} 方向 {w.get('方向')}，认错价 {w.get('认错价')}" if w else f"；{code} 不在名单里"))
    # 什么情况说明错了
    lines += ["", "## 哪种情况说明判断错了", ""]
    if verdict.startswith(("可以追", "等回", "等反")):
        d = "多" if "多" in verdict else "空"
        lines.append(f"- 价格碰到 {lv['stop']:.2f}（衡量用止损）就是错了，不要加仓摊平")
        lines.append(f"- {'跌回 VWAP 下方' if d == '多' else '站回 VWAP 上方'}并收稳 2–3 根：动能没了")
        if f.get("q_vw") is not None and f.get("q_vw") == f.get("q_vw"):
            lines.append(f"- QQQ {'跌破' if d == '多' else '站上'}自己的 VWAP：大盘不配合，相似情形的前提变了")
    elif verdict.startswith("观察"):
        lines.append("- 不用认错（没进场）。过 5–10 分钟再问一次；走出 C2 回踩确认，或者离 VWAP 的位置明显变化时，结论可能会变")
    elif verdict == "不做":
        lines.append("- 上面挡住的条件不变，就一直不做；不要为了这个统计结论去改纪律")
    # 相似明细
    lines += ["", "## 最像的 10 个情形", "", "| 股票 | 日期 | 距离 | 当时对开盘 | 离 VWAP | 做多 R | 做空 R | 到收盘 |", "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for _, r in top.head(10).iterrows():
        lines.append(f"| {r['code']} | {pd.Timestamp(r['date']):%Y-%m-%d} | {r['dist']:.2f} | {r['ret']:+.2f} | {r['vw']:+.2f} | "
                     f"{r['R_long']:+.2f} | {r['R_short']:+.2f} | {r['to_close']:+.2f} |")
    lines += ["", "说明：样本是历史里「看起来像」的情形，不是同一件事重演；同一时期的样本彼此相关，真实的不确定性比区间显示的还大一些。"
                  "历史新闻存档时间还很短，所以相似日当天有没有消息暂时对照不了。"]
    return "\n".join(lines) + "\n"
