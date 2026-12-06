# -*- coding: utf-8 -*-
"""
玉衡5.0 · 控制台（双击「玉衡5.0.app」打开）

  一个程序管全部：
  · 守护常驻程序：Discord 机器人（全部定时任务）、纪律程序、热数据、早盘 C2 监测
  · 进程意外退出会自动重启（10 分钟内连续失败 5 次就停下，状态灯变红）
  · 「工具」区：一键生成盘前报告、盘感判断、收盘复盘、周报、各种报告；不常用的收在「维护」里
  · 运行期间电脑不睡眠；点控制台右上角「退出」才停止全部任务
只监听本机（127.0.0.1），别的电脑访问不了。
"""
import datetime as dt
import json
import os
import signal
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

from flask import request

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import osutil  # noqa: E402
import web     # noqa: E402
from console_jobs import (ARCH, CHILD_ENV, JOBS, SUP, _CFG_LOCK, _JOBS_LOCK, find_procs, kill_all, log,  # noqa: E402
                          restart_bot, run_job, run_tool, stop_tool, tools_view)

BASE = HERE.parent
REPORT_DIR = BASE / "报告"
CONFIG = BASE / "设置.json"
PY = sys.executable
PORT = 8760


et_now = osutil.et_now
load_cfg = osutil.load_cfg


# ================================================================ 状态

def c2_status():
    """早盘 C2 监测的状态（c2watch.py 写的文件）+ 历史回测摘要。"""
    d = {}
    try:
        d = json.loads((HERE / "data" / ".c2_status.json").read_text(encoding="utf-8"))
    except Exception:
        pass
    try:
        d["backtest"] = json.loads((HERE / "data" / ".c2_backtest.json").read_text(encoding="utf-8")).get("text")
    except Exception:
        d["backtest"] = None
    codes = d.get("codes") or {}
    n_in = [c for c, v in codes.items() if v.get("phase") == "入场"]
    n_pb = [c for c, v in codes.items() if v.get("phase") == "回踩中"]
    if codes:
        d["brief"] = (f"入场 {len(n_in)} 只" + (f"（{'、'.join(n_in[:4])}）" if n_in else "")
                      + f"，回踩中 {len(n_pb)} 只，更新 {d.get('at', '')}")
    return d


def _port(host, port):
    return osutil.port_open(host, port, timeout=1)


def _tail(path, n=400):
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 60000))
            return f.read().decode("utf-8", "ignore").splitlines()[-n:]
    except Exception:
        return []


def session_name(n=None):
    n = n or et_now()
    m = n.hour * 60 + n.minute
    td = osutil.is_trading_day(n.date())
    if (m >= 1200 and osutil.is_trading_day(n.date() + dt.timedelta(days=1))) or (m < 240 and td):
        return "夜盘"
    if not td:
        return "休市"
    close_m = osutil.market_close_min(n.date())
    if 240 <= m < 570:
        return "盘前"
    if 570 <= m < close_m:
        return "盘中"
    if close_m <= m < 1200:
        return "盘后"
    return "休市"


def status():
    cfg = load_cfg()
    m = cfg.get("moomoo") or {}
    out = []
    opend = _port(m.get("OpenD地址", "127.0.0.1"), m.get("OpenD端口", 11111))
    out.append(dict(key="opend", name="moomoo OpenD", ok=opend,
                    text="已连接" if opend else "没有运行：请打开 OpenD 并登录（行情、期权、成交都靠它）"))
    bot = find_procs("bot.py")
    last = next((l for l in reversed(_tail(REPORT_DIR / "机器人日志.txt", 50)) if l.startswith("[")), "")
    if SUP.given_up.get("bot.py"):
        out.append(dict(key="bot", name="Discord 机器人", ok=False, text=SUP.given_up["bot.py"]))
    elif not SUP.bot_wanted():
        out.append(dict(key="bot", name="Discord 机器人", ok=False, warn=True, text="设置里没启用或没填令牌"))
    else:
        out.append(dict(key="bot", name="Discord 机器人", ok=bool(bot),
                        text=("运行中" if bot else "没有运行，正在启动……") + (f"　最近：{last[1:20]}" if last else "")))
    try:
        gs = json.loads((HERE / "data" / ".guard_status.json").read_text(encoding="utf-8"))
    except Exception:
        gs = {}
    gw = find_procs("guard.py")
    if SUP.given_up.get("guard.py"):
        out.append(dict(key="guard", name="今日纪律", ok=False, text=SUP.given_up["guard.py"]))
    elif not gw:
        out.append(dict(key="guard", name="今日纪律", ok=False, text="纪律程序没有运行，正在启动……"))
    elif gs.get("note"):
        out.append(dict(key="guard", name="今日纪律", ok=False, warn=True, text=gs["note"]))
    elif not gs.get("names"):
        out.append(dict(key="guard", name="今日纪律", ok=False, warn=True,
                        text="还没定今天的打法：在 Claude 里说「开始今天」"))
    else:
        ev = gs.get("events") or []
        out.append(dict(key="guard", name="今日纪律", ok=bool(gs.get("locked")) and not ev, warn=not gs.get("locked") or bool(ev),
                        text=(f"{'已锁定' if gs.get('locked') else '草稿'}：{gs.get('bias')}，{'、'.join(gs.get('names') or [])}；"
                              f"已开 {gs.get('opens')}/{gs.get('max') or '—'} 笔" + (f"；最近：{ev[-1]}" if ev else ""))[:120]))
    c2m = (cfg.get("盘中C2") or {}).get("模式", "影子")
    if c2m == "关":
        out.append(dict(key="c2", name="早盘 C2 监测", ok=False, warn=True, off=True, text="已关闭（设置里打开）"))
    elif SUP.given_up.get("c2watch.py"):
        out.append(dict(key="c2", name="早盘 C2 监测", ok=False, text=SUP.given_up["c2watch.py"]))
    else:
        cw = find_procs("c2watch.py")
        cs = c2_status()
        out.append(dict(key="c2", name="早盘 C2 监测", ok=bool(cw), text=(f"{c2m}模式：" + (cs.get("note") or cs.get("brief") or "运行中"))
                        if cw else "没有运行，正在启动……"))
    sm = (cfg.get("策略提醒") or {}).get("模式", "提醒")
    if sm == "关":
        out.append(dict(key="strat", name="策略提醒", ok=False, warn=True, off=True, text="已关闭（设置.json → 策略提醒 → 模式）"))
    elif SUP.given_up.get("stratwatch.py"):
        out.append(dict(key="strat", name="策略提醒", ok=False, text=SUP.given_up["stratwatch.py"]))
    else:
        sp = find_procs("stratwatch.py")
        try:
            ss_ = json.loads((HERE / "data" / ".strat_status.json").read_text(encoding="utf-8"))
        except Exception:
            ss_ = {}
        out.append(dict(key="strat", name="策略提醒", ok=bool(sp), text=(f"{sm}模式：" + (ss_.get("note") or f"盯 {len(ss_.get('stocks') or {})} 只"))[:120]
                        if sp else "没有运行，正在启动……"))
    if SUP.given_up.get("hot.py"):
        out.append(dict(key="hot", name="热数据", ok=False, text=SUP.given_up["hot.py"]))
    else:
        hp = find_procs("hot.py")
        out.append(dict(key="hot", name="热数据", ok=bool(hp),
                        text=("运行中（盘中每分钟写「数据/热数据」）" if hp else "没有运行，正在启动……")))
    try:
        import sync
        ss, sst = sync.settings(cfg), sync.status()
        if not ss.get("启用"):
            out.append(dict(key="sync", name="E 盘同步", ok=False, warn=True, off=True,
                            text="没开启（设置 → 数据 → 同步到主机 E 盘）"))
        else:
            last = (sst.get("last_ok") or "")[5:16].replace("T", " ")
            failed = sst.get("last_err") and (sst.get("last_try") or "") > (sst.get("last_ok") or "")
            partial = sst.get("partial") and sst.get("last_err")
            out.append(dict(key="sync", name="E 盘同步", ok=bool(last) and not failed, warn=bool(failed or partial),
                            text=(f"上次成功 {last}" if last else "还没同步过")
                            + (f"（{sst['route']}）" if sst.get("route") and sst.get("route") != "连不上" else "")
                            + (f"；最近一次失败：{sst['last_err'][:50]}" if failed else
                               f"；个别文件没传上，下一轮自动补（{sst['last_err'][:40]}）" if partial else "")))
    except Exception as e:
        out.append(dict(key="sync", name="E 盘同步", ok=False, warn=True, text=f"读不到状态：{e}"))
    try:
        import history
        con = history.connect()
        try:
            r = con.execute("SELECT COUNT(DISTINCT code), MAX(ts) FROM bars_1d").fetchone()
            r5 = con.execute("SELECT MIN(ts) FROM bars_5m").fetchone()
        finally:
            con.close()
        if r and r[0]:
            out.append(dict(key="data", name="历史 K 线", ok=True,
                            text=f"{r[0]} 只，日线到 {str(r[1])[:10]}" + (f"，5 分钟从 {str(r5[0])[:10]}" if r5 and r5[0] else "")))
        else:
            out.append(dict(key="data", name="历史 K 线", ok=False, warn=True, text="还没有：收盘后在 Discord 发「回填历史」"))
    except Exception as e:
        out.append(dict(key="data", name="历史 K 线", ok=False, warn=True, text=f"读不到：{e}"))
    n = et_now()
    with _JOBS_LOCK:
        jobs_snap = {k: dict(v, out=v.get("out", "")[-20000:]) for k, v in JOBS.items()}
    return dict(lights=out, et=n.strftime("%m-%d %H:%M"), session=session_name(n),
                local=dt.datetime.now().strftime("%H:%M"), jobs=jobs_snap)


# ================================================================ 今日数据
def today():
    import store
    import today as T
    day = T.session_day()
    res = dict(day=str(day))
    p = T.load_plan(day)
    if p:
        res["plan"] = dict(state=p.get("状态"), bias=p.get("偏向"), style=p.get("打法"), one=p.get("一句话"),
                           names=[dict(code=w["代码"], dir=w.get("方向"), entry=w.get("入场"), stop=w.get("认错价"),
                                       levels=[f"{x.get('价格')} {x.get('说明') or ''}" for x in w.get("关键价位") or []])
                                  for w in p["观察名单"]],
                           lim=p.get("限制") or {})
    rp = T.ROOT / str(day) / "盘前资料.md"
    res["pack"] = dt.datetime.fromtimestamp(rp.stat().st_mtime).strftime("%m-%d %H:%M") if rp.exists() else None
    try:
        cfg = load_cfg()
        m = cfg.get("moomoo") or {}
        if _port(m.get("OpenD地址", "127.0.0.1"), m.get("OpenD端口", 11111)):
            import risk
            res["risk"] = risk.text(risk.today(cfg), day).replace("**", "")
    except Exception as e:
        res["risk"] = f"今日盈亏：读不到（{e}）"
    con = store.connect()
    try:
        tr = con.execute("SELECT contract, direction, open_ts, close_ts, qty, pnl, tag, your_reason, plan_note FROM trades "
                         "WHERE date = ? ORDER BY open_ts", (str(day),)).fetchall()
        res["trades"] = [dict(c=t[0], dir=t[1], open=(t[2] or "")[11:16], close=(t[3] or "")[11:16], qty=t[4], pnl=t[5],
                              tag=t[6], reason=t[7], note=t[8]) for t in tr]
        try:
            res["calls"] = [dict(t=r[0], code=r[1], v=r[2], px=r[3]) for r in con.execute(
                "SELECT t, code, verdict, price FROM engine_calls WHERE date = ? ORDER BY ts DESC LIMIT 8", (str(day),))]
        except Exception:
            res["calls"] = []
    except Exception as e:
        res["db_err"] = str(e)
    finally:
        con.close()
    return res


# ================================================================ 设置
FIELDS = [
    ("早盘 C2", "盘中C2.模式", "早盘 C2 监测（1 分钟图）", "select", ["影子", "提醒", "关"], "影子 = 只记录、在控制台显示；提醒 = 入场时弹通知"),
    ("数据", "工作流.研究名单", "研究名单（逗号分隔，留空 = 全部自选）", "list", None, "存 K 线的范围"),
    ("数据", "存储.启用", "同步到主机 E 盘", "bool", None, "要先在主机上装存储服务（host_setup → install_storage.cmd）"),
    ("数据", "存储.同步间隔_分钟", "同步间隔（分钟）", "number", None, "历史 K 线库每天收盘复盘后同步一次"),
    ("数据", "存储.主机地址", "主机地址（局域网 IP）", "text", None, "在家时走这个"),
    ("数据", "存储.外网地址", "主机外网地址（Tailscale）", "text", None, "100. 开头；不在家时自动走这个"),
    ("自动任务", "Discord机器人.今日简报.启用", "每天自动盘前报告", "bool", None, "美东 8:45，精简版发到 #快讯"),
    ("自动任务", "Discord机器人.自动收盘复盘.启用", "每天收盘自动复盘", "bool", None, "美东 16:20"),
    ("自动任务", "Discord机器人.自动周报.启用", "每周五自动发周报", "bool", None, "美东 17:00，收盘复盘之后"),
    ("自动任务", "Discord机器人.自动夜盘复盘.启用", "每天自动夜盘复盘", "bool", None, "美东 4:10"),
    ("自动任务", "Discord机器人.自动快讯.启用", "每天自动开盘前快讯", "bool", None, "悉尼 01:00"),
    ("自动任务", "Grok盘前.发到Discord", "Grok 雷达结果发到 Discord", "bool", None, "关 = 只归档，内容合进盘前报告"),
    ("自动任务", "Discord机器人.自动夜盘复盘.发到Discord", "夜盘复盘发到 Discord", "bool", None, "关 = 只存进今日文件夹"),
    ("自动任务", "Reddit散户.发到Discord", "散户热度提醒发到 Discord", "bool", None, "要先在 #散户 发「开启散户监测」"),
]


def _get(d, path):
    for k in path.split("."):
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def settings_view():
    cfg = load_cfg()
    return [dict(group=g, path=p, label=lab, type=t, options=o, help=h, value=_get(cfg, p)) for g, p, lab, t, o, h in FIELDS]


def settings_save(path, value):
    spec = {p: (t, o) for _, p, _, t, o, _ in FIELDS}
    if path not in spec:
        raise ValueError("不能修改这一项")
    t, opts = spec[path]
    if t == "bool":
        value = bool(value)
    elif t == "number":
        value = None if value in (None, "") else float(value)
        if value is not None and value == int(value):
            value = int(value)
    elif t == "select":
        if value not in opts:
            raise ValueError(f"只能选 {'/'.join(opts)}")
    elif t == "list":
        value = [x.strip().upper() for x in str(value or "").replace("，", ",").split(",") if x.strip()]
    else:
        value = str(value or "").strip()
    with _CFG_LOCK:
        raw = json.loads(CONFIG.read_text(encoding="utf-8"))
        d = raw
        keys = path.split(".")
        for k in keys[:-1]:
            if not isinstance(d.get(k), dict):
                d[k] = {}
            d = d[k]
        old = d.get(keys[-1])
        d[keys[-1]] = value
        tmp = CONFIG.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, CONFIG)
    log(f"设置 {path}：{old!r} → {value!r}")
    try:
        import store
        con = store.connect()
        try:
            with con:
                con.execute("INSERT INTO param_changes VALUES (?,?,?,?,?)", (dt.datetime.now().isoformat(timespec="seconds"),
                            path, json.dumps(old, ensure_ascii=False), json.dumps(value, ensure_ascii=False), "控制台"))
        finally:
            con.close()
    except Exception:
        pass
    return value


def open_path(p):
    p.mkdir(parents=True, exist_ok=True)
    osutil.open_path(p)


def _trainer_current():
    """正在跑的盘感训练是不是最新版（程序更新后旧进程还在跑，新页面会调用旧程序没有的接口 → not found）。"""
    try:
        import urllib.request
        with urllib.request.urlopen("http://127.0.0.1:8765/api/version", timeout=2) as r:
            v = json.loads(r.read().decode("utf-8")).get("version")
        return v == int((HERE / "trainer.py").stat().st_mtime)
    except Exception:
        return False


def open_trainer():
    if find_procs("trainer.py") and not _trainer_current():
        log("盘感训练程序已更新，重启它")
        kill_all("trainer.py")
    if not find_procs("trainer.py"):
        subprocess.Popen(ARCH + [PY, str(HERE / "trainer.py"), "--no-browser"], cwd=str(BASE),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=dict(os.environ, **CHILD_ENV), **osutil.detach_kwargs())
        time.sleep(1.5)
    open_url("http://127.0.0.1:8765/")


def _dash_current():
    try:
        import urllib.request
        with urllib.request.urlopen("http://127.0.0.1:8767/api/version", timeout=2) as r:
            v = json.loads(r.read().decode("utf-8")).get("version")
        return v == int((HERE / "dash.py").stat().st_mtime)
    except Exception:
        return False


def open_dash():
    """盯盘界面（dash.py，网页 8767）：没开就开，程序更新过就通过守护重启。"""
    if find_procs("dash.py") and not _dash_current():
        log("盯盘界面程序已更新，重启它")
        SUP.reset("dash.py")
        kill_all("dash.py")
    if not find_procs("dash.py"):
        SUP.reset("dash.py")
        SUP.ensure("dash.py", "盯盘界面_窗口输出.txt")
        time.sleep(2)
    open_url("http://127.0.0.1:8767/")


def open_url(url, app=False):
    chrome = "/Applications/Google Chrome.app"
    if sys.platform == "darwin" and app and os.path.exists(chrome):
        subprocess.Popen(["open", "-na", chrome, "--args", f"--app={url}", "--window-size=1320,900"])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", url])
    else:
        webbrowser.open(url)


_QUITTING = threading.Event()


def quit_all():
    log("退出：停止机器人、纪律程序、热数据、C2 监测、盘感训练")
    try:                                         # 退出前最后同步一次
        import sync
        if sync.settings(load_cfg()).get("启用"):
            log(sync.run(load_cfg()))
    except Exception:
        pass
    SUP.stop.set()
    for s in ("bot.py", "trainer.py", "dash.py", "c2watch.py", "guard.py", "hot.py", "stratwatch.py"):
        kill_all(s)
    threading.Timer(0.5, lambda: os._exit(0)).start()


# ================================================================ 网页（地址在这里，Flask 外壳在 web.py）
WEB = web.app("console", web.local_only(PORT), files=("cyber.js", "yuheng.css", "report.css"), on_error=log)


def _data_json(*parts):
    f = HERE.joinpath("data", *parts)
    return web.reply(f.read_bytes() if f.exists() else {"missing": True})


@WEB.get("/")
@WEB.get("/index.html")
def _home():
    return web.page("console.html")


@WEB.get("/pre")
@WEB.get("/premarket.html")
def _pre_page():                        # 盘前分析：每只股票一块，点开看形态概率
    return web.page("premarket.html")


@WEB.get("/lib")
@WEB.get("/lib.html")
def _lib_page():
    return web.page("lib.html")


@WEB.get("/api/pre")
def _pre():
    import premarket
    return web.reply(premarket.build(max_age=0 if request.args.get("force") == "1" else 60))


for _path, _parts in {"/api/intraday": ("日内策略库", "index.json"),    # 日内策略库汇总（intraday.py 生成）
                      "/api/sizing": ("日内策略库", "sizing.json"),     # 仓位方案回测（sizing.py）
                      "/api/playbook": ("策略库", "playbook.json"),     # 今日预案（playbook.py）
                      "/api/lib": ("策略库", "index.json")}.items():    # 策略库汇总（stratlib.py）
    WEB.add_url_rule(_path, _path, lambda p=_parts: _data_json(*p))
for _path, _fn in {"/api/ping": lambda: {"ok": True}, "/api/status": status, "/api/c2": c2_status, "/api/today": today,
                   "/api/settings": settings_view, "/api/tools": tools_view}.items():
    WEB.add_url_rule(_path, _path, lambda f=_fn: web.reply(f()))


@WEB.get("/api/lib/<code>")             # 策略库：单只股票
def _lib_code(code):
    code = code.upper()
    f = HERE / "data" / "策略库" / f"{code}.json"
    if not code.replace(".", "").isalnum() or code == "INDEX" or not f.exists():
        return web.reply({"error": f"没有 {code} 的策略库结果"}, 404)
    return web.reply(f.read_bytes())


@WEB.get("/api/job")                    # 单个工具的输出（策略库页轮询用）
def _job():
    with _JOBS_LOCK:
        j = dict(JOBS.get(request.args.get("key", "")) or {})
    return web.reply({"running": bool(j.get("running")), "ok": j.get("ok"), "out": j.get("out", "")[-20000:]})


@WEB.get("/api/pos")
def _pos():
    import roll
    return web.reply(roll.snapshot(None))


@WEB.post("/api/settings")
def _settings_save():
    d = web.body()
    return web.reply({"value": settings_save(d.get("path"), d.get("value"))})


def _open_today():
    import today as T
    open_path(T.folder())


def _sync_now():
    import sync
    run_job("E盘同步", lambda: sync.run(load_cfg()))


ACTIONS = {"restart_bot": restart_bot, "data": lambda: open_path(BASE / "数据"), "today_dir": _open_today,
           "trainer": lambda: threading.Thread(target=open_trainer, daemon=True).start(),
           "dash": lambda: threading.Thread(target=open_dash, daemon=True).start(),
           "sync_now": _sync_now, "reports": lambda: open_path(REPORT_DIR)}


@WEB.post("/api/action")
def _action():
    d = web.body()
    a = d.get("name")
    if a == "tool":
        ok, msg = run_tool(d.get("key"), d.get("code"))
        return web.reply({"ok": True, "msg": msg} if ok else {"error": msg}, 200 if ok else 400)
    if a == "tool_stop":
        return web.reply({"ok": stop_tool(d.get("key"))})
    if a == "quit":
        if not _QUITTING.is_set():
            _QUITTING.set()
            threading.Thread(target=quit_all, daemon=True).start()     # 先同步再关，响应先回去
        return web.reply({"ok": True})
    if a not in ACTIONS:
        return web.reply({"error": "未知操作"}, 400)
    ACTIONS[a]()
    return web.reply({"ok": True})


def clean_start():
    """打开新的控制台前清场：先让旧控制台正常退出（它会先同步一次 E 盘），再关掉所有还在跑的 程序/ 进程。"""
    keep = {os.getpid(), os.getppid()}
    if _port("127.0.0.1", PORT):
        try:
            import urllib.request
            req = urllib.request.Request(f"http://127.0.0.1:{PORT}/api/action", data=b'{"name": "quit"}', method="POST",
                                         headers={"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{PORT}"})
            urllib.request.urlopen(req, timeout=5).read()
        except Exception:
            pass
        t0 = time.time()
        while time.time() - t0 < 30 and _port("127.0.0.1", PORT):
            time.sleep(0.5)

    # 程序/ 下的脚本（常驻程序、工具任务、旧控制台）、控制台「工具」里用 -c 跑的任务、套在外面的 caffeinate
    found = osutil.find_all_program_procs(exclude=keep)
    pids = [p for p, _ in found]
    names = [n for _, n in found]
    osutil.terminate(pids, wait=5.0)
    log("打开时清场：" + (f"关掉 {len(pids)} 个旧进程（{'、'.join(sorted(set(names)))}）" if pids else "没有旧进程"))


def main(open_window=True, supervise=True):
    url = f"http://127.0.0.1:{PORT}/"
    clean_start()                                # 每次打开都从干净的状态开始
    srv = web.server(WEB, "127.0.0.1", PORT)
    log("控制台启动")
    osutil.keep_awake()                          # 控制台开着时电脑不睡眠（macOS caffeinate / Windows 系统接口）
    signal.signal(signal.SIGTERM, lambda *a: quit_all())
    if supervise:
        threading.Thread(target=SUP.run, daemon=True).start()
    if open_window:
        threading.Timer(1.0, lambda: open_url(url, app=True)).start()
    import version
    print(f"玉衡5.0 v{version.get()} 控制台：{url}")
    srv.serve_forever()


if __name__ == "__main__":
    main(open_window="--no-window" not in sys.argv, supervise="--no-supervise" not in sys.argv)
