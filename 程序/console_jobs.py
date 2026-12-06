# -*- coding: utf-8 -*-
"""控制台（console.py）的进程守护（Supervisor：常驻程序挂了自动重启）和后台工具任务（TOOLS：控制台「工具」区的按钮）。"""

import datetime as dt
import os
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
import osutil

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
REPORT_DIR = BASE / "报告"
PY = sys.executable
load_cfg = osutil.load_cfg


def log(text):
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    with (REPORT_DIR / "控制台日志.txt").open("a", encoding="utf-8") as f:
        f.write(f"[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {text}\n")


# ================================================================ 进程管理
def _arch():
    """M 芯片的 Mac：子进程强制用原生模式运行（避免被当成 Intel 程序，导致 numpy 等库加载失败）。"""
    if sys.platform != "darwin":
        return []
    try:
        r = subprocess.run(["sysctl", "-n", "hw.optional.arm64"], capture_output=True, text=True, timeout=3)
        return ["arch", "-arm64"] if r.stdout.strip() == "1" else []
    except Exception:
        return []


ARCH = _arch()


def find_procs(script):
    """正在用 Python 运行「程序/<script>」的进程（包括套在外面的 caffeinate）。macOS / Windows / Linux 都能用（osutil）。"""
    return osutil.find_script(script)


def kill_all(script, wait=4.0):
    return osutil.terminate(find_procs(script), wait)


CHILD_ENV = dict(PYTHONWARNINGS="ignore", PYTHONUNBUFFERED="1", PYTHONUTF8="1")   # UTF-8 模式：Windows 上读写中文文件不出错


def spawn(script, outname):
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    lp = REPORT_DIR / outname
    try:
        if lp.exists() and lp.stat().st_size > 10 * 1024 * 1024:
            with lp.open("rb") as f:
                f.seek(-2 * 1024 * 1024, os.SEEK_END)
                tail = f.read()
            nl = tail.find(b"\n")
            if nl != -1:
                tail = tail[nl + 1:]
            lp.write_bytes(tail)
    except OSError:
        pass
    logf = lp.open("a", encoding="utf-8")
    pre = osutil.caffeinate_prefix() + ARCH
    return subprocess.Popen(pre + [PY, str(HERE / script)], cwd=str(BASE), stdout=logf, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, env=dict(os.environ, **CHILD_ENV), **osutil.detach_kwargs())


class Supervisor:
    """守护常驻程序：没在跑就启动，挂了就重启。"""

    def __init__(self):
        self.fails = {"bot.py": [], "c2watch.py": [], "guard.py": [], "hot.py": [], "dash.py": [], "stratwatch.py": []}
        self.given_up = {}
        self.started = {}
        self.stop = threading.Event()
        self.synced_at = 0.0

    def bot_wanted(self):
        b = load_cfg().get("Discord机器人") or {}
        return bool(b.get("启用")) and bool(str(b.get("机器人令牌") or "").strip())

    def strat_wanted(self):
        return ((load_cfg().get("策略提醒") or {}).get("模式", "提醒")) != "关"

    def c2_wanted(self):
        return ((load_cfg().get("盘中C2") or {}).get("模式", "影子")) != "关"

    def ensure(self, script, outname):
        if self.given_up.get(script):
            return
        if find_procs(script):
            return
        now = time.time()
        f = [t for t in self.fails[script] if now - t < 600]
        if script in self.started:           # 之前启动过、现在没了 = 意外退出
            f.append(now)
            log(f"{script} 退出了，重新启动（10 分钟内第 {len(f)} 次）")
        self.fails[script] = f
        if len(f) >= 5:
            self.given_up[script] = f"10 分钟内连续退出 {len(f)} 次，已停止自动重启。看「报告/{outname}」最后几行。"
            log(f"{script}：{self.given_up[script]}")
            return
        spawn(script, outname)
        self.started[script] = now

    def tick(self):
        try:                                     # 定时同步到主机 E 盘（后台跑，不卡守护）
            import sync
            ss = sync.settings(load_cfg())
            if ss.get("启用") and time.time() - self.synced_at > float(ss.get("同步间隔_分钟") or 15) * 60:
                self.synced_at = time.time()
                run_job("E盘同步", lambda: sync.run(load_cfg()))
        except Exception:
            log("同步出错：" + traceback.format_exc())
        if self.bot_wanted():
            self.ensure("bot.py", "机器人窗口输出.txt")
        self.ensure("guard.py", "纪律程序_窗口输出.txt")
        self.ensure("hot.py", "热数据_窗口输出.txt")
        self.ensure("dash.py", "盯盘界面_窗口输出.txt")      # 盯盘界面常驻，同事随时能打开
        if self.c2_wanted():
            self.ensure("c2watch.py", "C2监测_窗口输出.txt")
        elif find_procs("c2watch.py"):
            kill_all("c2watch.py")
            self.started.pop("c2watch.py", None)
        if self.strat_wanted():                          # 策略提醒：按选定策略弹入场 / 出场
            self.ensure("stratwatch.py", "策略提醒_窗口输出.txt")
        elif find_procs("stratwatch.py"):
            kill_all("stratwatch.py")
            self.started.pop("stratwatch.py", None)

    def run(self):
        while not self.stop.is_set():
            try:
                self.tick()
            except Exception:
                log("守护出错：" + traceback.format_exc())
            self.stop.wait(20)

    def reset(self, script):
        self.fails[script] = []
        self.given_up.pop(script, None)
        self.started.pop(script, None)


SUP = Supervisor()


def restart_bot():
    SUP.started.pop("bot.py", None)
    kill_all("bot.py")
    SUP.reset("bot.py")
    if SUP.bot_wanted():
        SUP.ensure("bot.py", "机器人窗口输出.txt")


# ================================================================ 后台任务
_CFG_LOCK = threading.Lock()
_JOBS_LOCK = threading.Lock()
JOBS = {}


def run_job(name, fn):
    with _JOBS_LOCK:
        if JOBS.get(name, {}).get("running"):
            return False
        JOBS[name] = dict(running=True, start=dt.datetime.now().strftime("%H:%M:%S"), out="")

    def go():
        try:
            out = fn()
            with _JOBS_LOCK:
                JOBS[name].update(running=False, ok=True, out=str(out or "完成"), end=dt.datetime.now().strftime("%H:%M:%S"))
        except Exception as e:
            with _JOBS_LOCK:
                JOBS[name].update(running=False, ok=False, out=f"出错：{type(e).__name__}: {e}", end=dt.datetime.now().strftime("%H:%M:%S"))
            log(f"任务 {name} 出错：" + traceback.format_exc())
    threading.Thread(target=go, daemon=True).start()
    return True


# ================================================================ 工具（原来的 .command 和 Discord 命令）
_PRE = "import sys; sys.path.insert(0, '程序'); import osutil; cfg = osutil.load_cfg(); "
# key: (分组, 按钮名, 参数, 说明, 是否动 K 线库)。参数是 ("脚本.py", 参数…) 或 ("-c", 代码)
TOOLS = {
    "pack":     ("盘前", "生成盘前报告", ("today.py", "--full"),
                 "抓新闻、补夜盘和 Grok 推特（今天没跑过才跑，按用量收费）、读 Reddit，写「今日/日期/盘前资料.md」", False),
    "judge":    ("盘中", "盘感判断", ("engine.py", "{code}"), "现在这只股票：相似情形的概率 + 追 / 等 / 观察 / 不做，并画相似走势图（先填代码）", False),
    "walls":    ("盘前", "期权墙", ("flows.py", "{code}"), "这只股票最近 7 天到期期权的看涨墙 / 看跌墙、净 gamma，和现在的资金流向（先填代码）", False),
    "patstat":  ("维护", "形态概率重算", ("patterns.py", "--build"), "用历史 1 分钟K重算信号K / 组合K / 震荡突破的概率，写 报告/形态概率_日期.md（约 2 分钟；收盘后自动）", True),
    "review":   ("收盘后", "收盘复盘", ("review.py",), "K 线入库、拉成交、对照纪律、评估今天的盘感判断；平时美东 16:20 自动", True),
    "weekly":   ("收盘后", "周报", ("-c", _PRE + "import weekly; print(weekly.build(None, None, False, cfg)[0].replace('**', ''))"),
                 "本周交易、纪律、盘感引擎和 C2 的结果；平时周五 17:00 自动", False),
    "report":   ("报告", "Word 报告", ("macro_report.py",), "宏观 + 自选股 Word 报告，存进「报告」；开着网站分享时会上传并推送", False),
    "brief":    ("报告", "开盘前快讯", ("-c", _PRE + "import briefing; print('\\n\\n'.join(briefing.build(cfg)).replace('**', ''))"),
                 "日历、宏观、自选股行情和消息（只显示在这里，不发 Discord）", False),
    "grok":     ("报告", "Grok 推特雷达", ("-c", _PRE + "import grokscan, news; r = grokscan.run(cfg, print); "
                                            "print(r.get('msg') or f\"{len(r.get('posts') or [])} 条帖子，约 ${r.get('cost', 0):.2f}\"); "
                                            "print(news.collect(cfg, 24, print, ('grok',)))"),
                 "重新扫一遍关注的 X 账号并归档；按 Grok 用量收费", False),
    "news":     ("维护", "归档新闻", ("news.py",), "平时每 20 分钟自动", False),
    "night":    ("维护", "夜盘复盘", ("nightly.py",), "平时美东 4:10 自动", False),
    "reddit":   ("维护", "散户热度", ("-c", _PRE + "import reddit_watch as RW; print('\\n\\n'.join(RW.snapshot_text(cfg, None, print)))"),
                 "Reddit 热度榜和自选股热度", False),
    "cold":     ("维护", "导出冷数据", ("cold.py",), "收盘复盘时自动", True),
    "compact":  ("维护", "K 线库省空间", ("store.py", "--compact"),
                 "把老的 K 线库（history.db、history_long.db）换成省空间的格式，数据一行不变；只要做一次，要几分钟，别在收盘复盘（美东 16:20）时点", True),
    "c2bt":     ("维护", "C2 回测", ("-c", "import sys; sys.path.insert(0, '程序'); import c2; d = c2.backtest(); print(c2.summary(d))"),
                 "全部有 1 分钟 K 的股票跑一遍 C1/C2/C3 规则", False),
    "intraday": ("收盘后", "日内策略库重算", ("intraday.py",),
                 "1 分钟K × 12 条入场（多空）× 7 种止损 × 8 种止盈，换算成期权收益（约 2 分钟；收盘复盘后自动）。结果看「策略库」页的日内部分", False),
    "dtbt":     ("维护", "盘中认形态回测", ("daytype_bt.py",),
                 "9:45 / 10:00 / 10:30 / 11:00 只用当时的K线认今天的形态，照着做期权赚不赚（约 1 分钟）。写 报告/盘中认形态回测_日期.md", False),
    "regbt":    ("维护", "按形态匹配打法回测", ("regime_bt.py",),
                 "盘中认出形态后，用这种形态下最好的入场 + 止损 + 止盈去做，样本外赚不赚（约 6 分钟）。写 报告/按形态匹配打法回测_日期.md", True),
    "structbt": ("维护", "市场结构回测", ("structure_bt.py",),
                 "B 站视频的「外部结构定方向 + 内部结构转回顺势进场」（箱体法、收盘为准），34 只股票 2019 起，和随机时间比（约 5 分钟）。写 报告/市场结构回测_日期.md", True),
    "scalp80":  ("维护", "80% 胜率剥头皮回测", ("scalp80_bt.py",),
                 "B 站「Crypto-阿洋」两个「80% 胜率剥头皮」（1 分钟 CE + ZLSMA；3 分钟 SMMA + 分形 + RSI），普通K线 / 平均K线图对比，和随机时间比（约 2 分钟）。写 报告/80胜率剥头皮回测_日期.md", True),
    "vafailbt": ("维护", "价值区上探下探失败回测", ("vafail_bt.py",),
                 "Yush 的平衡市模型：价格冲出当天正在形成的价值区又收回来就反着做，目标 POC / 另一侧；QQQ、SPY 和全部自选股 2019 起，和随机时间比（约 2–3 分钟）。订单流部分测不了。写 报告/价值区上探下探失败回测_日期.md", True),
    "macrobt":  ("维护", "宏观数据公布日回测", ("macro_bt.py",),
                 "CPI / 非农 / 议息会议那天 QQQ、SPY 的波动和方向，议息 14:00 第一波之后延续还是反转，和普通日子比（几秒）。日期在 程序/data/macro_events.json，新的公布日要手动加。写 报告/宏观数据公布日回测_日期.md", False),
    "scstats":  ("收盘后", "打分卡统计", ("scorecard.py", "--stats"),
                 "把盯盘界面记的「进场前打分卡」和真实成交对上，按每一项看胜率和平均盈亏（不到 40 天只看不信）。写 报告/打分卡统计_日期.md", False),
    "sizing":   ("收盘后", "仓位方案回测", ("sizing.py",),
                 "只做 1 张 / 固定美元风险 / 金字塔 / 分批出场 / 广撒网滚仓 + 熔断，只用 2019–2023 挑组合、2024 起检验（约 2 分钟；收盘复盘后自动）。写 报告/仓位方案回测_日期.md", False),
    "playbook": ("盘前", "今日预案", ("-c", "import sys; sys.path.insert(0, '程序'); import playbook; playbook.build(live=True)"),
                 "按开盘类型和行情从策略库挑策略，写 今日/日期/预案.md；读实时期权 Delta（要 OpenD）。盘前报告时自动", False),
    "stratlib": ("收盘后", "策略库重算", ("stratlib.py",),
                 "玉衡策略库：全部自选股的日线 × 34 条策略回测、行情分类、今天触发的信号（约 10 秒；收盘复盘后自动）。结果看「策略库」页", False),
    "engcheck": ("维护", "盘感引擎体检", ("engine.py", "--validate"), "走前验证：只用过去预测未来，看概率准不准（约 10 秒）", False),
    "engbuild": ("维护", "重建引擎缓存", ("engine.py", "--build"), "收盘复盘时自动；改了 Kill Zone 或引擎参数后会自动重建", True),
    "backfill": ("维护", "回填历史 K 线", ("review.py", "--backfill"), "很慢（几十分钟），请在收盘后点", True),
    "check":    ("维护", "检查行情和账户", ("review.py", "--check"), "OpenD、交易账户（只读）、成交、K 线能不能读到", False),
    "share":    ("维护", "测试网站和推送", ("share.py", "--test"), "用最新一份报告测试上传网站和群推送（会真的推送）", False),
}


def run_tool(key, code=None):
    """在后台跑一个工具，输出一行行写进 JOBS[key]。返回 (是否开始, 说明)。"""
    if key not in TOOLS:
        return False, "未知工具"
    group, label, args, _, heavy = TOOLS[key]
    if "{code}" in args:
        code = str(code or "").strip().upper().lstrip("$")
        if not code or len(code) > 10 or not all(ch.isalnum() or ch == "." for ch in code):
            return False, "先填股票代码，例如 NVDA"
        args = tuple(code if a == "{code}" else a for a in args)
    title = label + (f" {code}" if code and "{code}" in TOOLS[key][2] else "")
    with _JOBS_LOCK:
        if JOBS.get(key, {}).get("running"):
            return False, f"「{label}」正在运行"
        if heavy:
            busy = [TOOLS[k][1] for k, j in JOBS.items() if k in TOOLS and TOOLS[k][4] and j.get("running")]
            if busy:
                return False, f"「{busy[0]}」正在用 K 线库，等它跑完再点"
        JOBS[key] = dict(running=True, label=title, start=dt.datetime.now().strftime("%H:%M:%S"), out="")
    cmd = osutil.caffeinate_prefix(heavy) + ARCH + [PY]
    cmd += ["-c", args[1]] if args[0] == "-c" else [str(HERE / args[0])] + list(args[1:])

    def go():
        try:
            p = subprocess.Popen(cmd, cwd=str(BASE), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                 text=True, encoding="utf-8", errors="replace",
                                 env=dict(os.environ, **CHILD_ENV), **osutil.detach_kwargs())
            with _JOBS_LOCK:
                JOBS[key]["pid"] = p.pid
            for line in p.stdout:
                with _JOBS_LOCK:
                    JOBS[key]["out"] = (JOBS[key]["out"] + line)[-30000:]
            rc = p.wait()
            with _JOBS_LOCK:
                JOBS[key].update(running=False, ok=rc == 0, end=dt.datetime.now().strftime("%H:%M:%S"),
                                 out=JOBS[key]["out"].strip() or ("完成" if rc == 0 else f"出错（退出码 {rc}）"))
        except Exception as e:
            with _JOBS_LOCK:
                JOBS[key].update(running=False, ok=False, out=f"出错：{type(e).__name__}: {e}", end=dt.datetime.now().strftime("%H:%M:%S"))
            log(f"工具 {label} 出错：" + traceback.format_exc())
        with _JOBS_LOCK:
            ok_flag = JOBS[key].get("ok")
        log(f"工具 {title}：{'完成' if ok_flag else '失败'}")
    threading.Thread(target=go, daemon=True).start()
    log(f"工具 {title}：开始")
    return True, f"开始：{title}"


def stop_tool(key):
    with _JOBS_LOCK:
        j = JOBS.get(key) or {}
        pid = j.get("pid") if j.get("running") else None
    if pid:
        osutil.kill_tree(pid)
        return True
    return False


def tools_view():
    return [dict(key=k, group=g, label=lab, help=h, input="{code}" in a) for k, (g, lab, a, h, _) in TOOLS.items()]
