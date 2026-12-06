# -*- coding: utf-8 -*-
"""Discord 机器人（bot.py）的公共小工具：日志、命令表和频道路由、「今天做过没有」、定时判断（_due）、找 / 关进程、长消息分段。"""

import datetime as dt
import os
import re
from pathlib import Path
import osutil
import version

HERE = Path(__file__).resolve().parent
REPORT_DIR = HERE.parent / "报告"


BOT_LOG = REPORT_DIR / "机器人日志.txt"

CMDS = {
    "judge": ("盘感",),
    "plan": ("计划",),
    "reason": ("原因",),
    "review": ("复盘", "收盘复盘"),
    "backfill": ("回填历史",),
    "weekly": ("周报",),
    "news": ("归档新闻", "新闻归档"),
    "pack": ("简报", "今日资料", "盘前资料", "今日简报", "盘前报告"),
    "reddit_on": ("开启散户监测", "开始散户监测", "打开散户监测"),
    "reddit_off": ("停止散户监测", "关闭散户监测"),
    "reddit": ("散户",),
    "grok": ("grok", "雷达", "盘前消息", "盘前雷达"),
    "night": ("夜盘复盘", "夜盘"),
    "brief": ("快讯", "早报", "新闻", "盘前快讯"),
    "report": ("给我报告", "生成报告", "出报告", "报告"),
    "status": ("状态",),
    "help": ("帮助", "help", "命令"),
}


def log(text):
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    with BOT_LOG.open("a", encoding="utf-8") as fh:
        fh.write(f"[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {text}\n")
    print(text)


# ---------------------------------------------------------------- 定时任务「今天做过没有」：记在文件里，重启机器人也不会再跑一遍
JOBS_FILE = HERE / "data" / ".bot_jobs.json"


def job_done(name, day):
    try:
        import json
        return json.loads(JOBS_FILE.read_text(encoding="utf-8")).get(name) == str(day)
    except Exception:
        return False


def job_mark(name, day):
    import json
    try:
        d = json.loads(JOBS_FILE.read_text(encoding="utf-8"))
    except Exception:
        d = {}
    d[name] = str(day)
    try:
        JOBS_FILE.parent.mkdir(parents=True, exist_ok=True)
        JOBS_FILE.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        log(f"记录定时任务状态失败：{e!r}")


def settings():
    cfg = osutil.load_cfg()
    s = dict(cfg.get("Discord机器人") or {})
    return cfg, s


def match(text):
    t = re.sub(r"<@!?\d+>", "", text).strip().lower()
    for cmd, words in CMDS.items():
        if any(t == w or t.startswith(w) for w in words):
            return cmd
    return None


def opend_running():
    m = osutil.load_cfg().get("moomoo") or {}
    host = m.get("OpenD地址") or m.get("host") or "127.0.0.1"
    port = int(m.get("OpenD端口") or m.get("port") or 11111)
    return osutil.port_open(host, port, timeout=1.0)


def latest_report():
    files = sorted(set(REPORT_DIR.glob("赚钱小助手_*.docx")) | set(REPORT_DIR.glob("玉衡5.0_*.docx")), key=lambda p: p.stat().st_mtime)
    return files[-1] if files else None


# 每个命令属于哪个频道（设置.json → Discord机器人 → 频道分工）
CMD_CHANNEL = {"reddit_on": "散户", "reddit_off": "散户", "reddit": "散户", "grok": "快讯", "night": "快讯", "brief": "快讯", "report": "报告"}
CMD_WORD = {"reddit_on": "开启散户监测", "reddit_off": "停止散户监测", "reddit": "散户", "grok": "雷达", "night": "夜盘", "brief": "快讯", "report": "给我报告"}


def route(s):
    """{"快讯": [id…], "报告": […], "监测": […]}，都转成字符串。"""
    r = s.get("频道分工") or {}
    return {k: [str(x).strip() for x in (v if isinstance(v, list) else [v]) if str(x).strip()]
            for k, v in r.items() if k != "说明"}


def channel_for(s, kind):
    ids = route(s).get(kind) or []
    return ids[0] if ids else None


def wrong_channel(msg, s, cmd):
    """命令发错频道时返回该去的频道 ID，否则返回 None。"""
    kind = CMD_CHANNEL.get(cmd)
    ids = route(s).get(kind) or []
    if kind and ids and str(msg.channel.id) not in ids:
        return ids[0]
    return None


def help_text(s):
    r = route(s)
    ch = lambda k: f"<#{r[k][0]}>" if r.get(k) else "任意频道"
    return (f"**玉衡5.0 机器人 · v{version.get()}** 常用命令（直接发文字）：\n"
            "· `简报`：一键生成今天的盘前报告（新闻、夜盘、Grok、Reddit、全部自选股、Kill Zone 数据），精简版回到这里（几分钟）\n"
            "· `盘感 NVDA`：这只股票现在的盘感判断——历史相似情形的概率 + 追 / 等 / 观察 / 不做（盘中用，几秒）\n"
            "· `复盘`：收盘复盘　· `周报`：本周总结　· `状态`：看连接情况\n"
            "· `计划 …` / `原因 …`：快速记一句计划 / 给计划外交易补原因\n"
            f"· {ch('报告')} `给我报告`：Word 报告　{ch('快讯')} `快讯` / `雷达` / `夜盘`　{ch('散户')} `散户` / `散户 TSLA`\n"
            "完整说明见电脑上的「Discord机器人使用说明.md」。程序只读行情，不下单；结论仅供参考，不构成投资建议。")


def allowed(msg, s):
    chans = [str(c).strip() for c in (s.get("允许的频道ID") or []) if str(c).strip()]
    chans += [c for ids in route(s).values() for c in ids]
    if chans and str(msg.channel.id) not in chans:
        return False
    roles = [str(r).strip() for r in (s.get("允许的身份组") or []) if str(r).strip()]
    if roles:
        names = {r.name for r in getattr(msg.author, "roles", [])} | {str(r.id) for r in getattr(msg.author, "roles", [])}
        if not names & set(roles):
            return False
    return True


def _due(job, hhmm, now, sent_on, window=600, weekday_ok=True):
    """固定时间定时任务检查：工作日、时间窗、今天是否已跑。该跑时返回 due datetime，否则 None。"""
    if not weekday_ok or sent_on == now.date() or job_done(job, now.date()):
        return None
    hh, mm = [int(x) for x in str(hhmm).split(":")]
    due = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    dt_sec = (now - due).total_seconds()
    if dt_sec < 0 or (window is not None and dt_sec >= window):
        return None
    return due


def find_procs(script):
    """这台电脑上所有运行「程序/<script>」的进程（不含自己和自己的父进程）。macOS / Windows / Linux 都能用。"""
    import osutil
    return osutil.find_script(script, exclude={os.getpid(), os.getppid()})


def kill_all(script, wait=3.0):
    """先礼后兵：先请它退出，等几秒还在就强制结束。返回清理掉的进程数。"""
    import osutil
    return osutil.terminate(find_procs(script), wait)


def _chunks(text, n=1900):
    out, cur = [], ""
    for line in text.split("\n"):
        if len(line) + 1 > n:
            if cur.strip():
                out.append(cur)
                cur = ""
            for i in range(0, len(line), n):
                part = line[i:i + n]
                if part.strip():
                    out.append(part)
            continue
        if cur and len(cur) + len(line) + 1 > n:
            out.append(cur)
            cur = ""
        cur += line + "\n"
    if cur.strip():
        out.append(cur)
    return out
