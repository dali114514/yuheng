# -*- coding: utf-8 -*-
"""
本地数据库（SQLite）：路径、全部建表语句、打开方式只写在这里。
  history.db       K 线（bars_1m / bars_5m / bars_1d），history.py 抓取、收盘复盘写入
  history_long.db  研究用的长期 1 分钟K（longhist.py 写入），表结构和 history.db 一样
  trading.db       成交、交易、纪律事件、盘感判断、形态记录、早盘监测、训练记录、设置修改记录
只读打开用 osutil.db_ro(路径)。老的 K 线库想省空间：控制台工具「K 线库省空间」，或 python store.py --compact。
"""
import sqlite3
import sys
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
HISTORY = DATA / "history.db"
LONG = DATA / "history_long.db"
TRADING = DATA / "trading.db"
BAR_TABLES = {"1m": "bars_1m", "5m": "bars_5m", "1d": "bars_1d"}

# WITHOUT ROWID：K 线直接按（代码, 时间）排好存一份，不再另存一份「行号 → 数据」再加一份主键索引，库更小、按代码读更快
BARS = """CREATE TABLE IF NOT EXISTS {t} (code TEXT, ts TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL,
    PRIMARY KEY (code, ts)) WITHOUT ROWID"""

TRADING_SCHEMA = [
    # 成交和交易（journal.py）
    """CREATE TABLE IF NOT EXISTS fills (
        deal_id TEXT PRIMARY KEY, acc_id TEXT, ts TEXT, code TEXT, name TEXT, side TEXT, qty REAL, price REAL,
        order_id TEXT, status TEXT)""",
    """CREATE TABLE IF NOT EXISTS trades (
        trade_id TEXT PRIMARY KEY, date TEXT, contract TEXT, underlying TEXT, kind TEXT, opt_type TEXT, strike REAL,
        expiry TEXT, direction TEXT, open_ts TEXT, close_ts TEXT, qty REAL, avg_open REAL, avg_close REAL,
        pnl REAL, hold_min REAL, signal_id TEXT, tag TEXT, plan_note TEXT, your_reason TEXT)""",
    """CREATE TABLE IF NOT EXISTS daily_plan (
        date TEXT PRIMARY KEY, ts TEXT, bias TEXT, max_trades INTEGER, text TEXT)""",
    "CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT)",
    # 纪律程序的提醒（guard.py）：同一天同一条只记一次
    """CREATE TABLE IF NOT EXISTS discipline_events (
        date TEXT, ts TEXT, kind TEXT, code TEXT, detail TEXT, PRIMARY KEY (date, kind, code, detail))""",
    # 盘感判断和收盘后的事后评估（engine.py）
    """CREATE TABLE IF NOT EXISTS engine_calls (
        ts TEXT, date TEXT, t TEXT, code TEXT, n INTEGER, verdict TEXT, lean TEXT, sig INTEGER, price REAL, atr REAL,
        long_shrunk REAL, short_shrunk REAL, long_lo REAL, short_lo REAL, n_analogs INTEGER,
        r_long REAL, r_short REAL, evaluated INTEGER DEFAULT 0)""",
    # 盘中认出的形态和 15 分钟后的结果（patterns.py）
    """CREATE TABLE IF NOT EXISTS pattern_live (
        date TEXT, t TEXT, code TEXT, frame TEXT, name TEXT, dir INTEGER, grade TEXT, price REAL, stop_usd REAL,
        notified INTEGER, f15 REAL, PRIMARY KEY (date, t, code, frame, name))""",
    # 早盘 C2 监测的信号（c2watch.py）
    """CREATE TABLE IF NOT EXISTS c2_live (
        date TEXT, code TEXT, ts TEXT, phase TEXT, dir TEXT, entry REAL, stop REAL, target REAL, reasons TEXT,
        ai_stance TEXT, ai_reason TEXT, r_result REAL, hit TEXT, PRIMARY KEY (date, code, phase))""",
    # 盘感训练的答题记录（trainer.py）
    """CREATE TABLE IF NOT EXISTS drills (
        drill_id TEXT PRIMARY KEY, ts TEXT, source TEXT, code TEXT, date TEXT, start TEXT, call TEXT, stop REAL,
        target REAL, hit TEXT, mfe_r REAL, mae_r REAL, close_r REAL, rule_play TEXT, rule_dir TEXT, rule_hit TEXT,
        correct INTEGER, mode TEXT, wait_bars INTEGER, entry_px REAL, r_result REAL)""",
    # 控制台改设置的记录（console.py）
    "CREATE TABLE IF NOT EXISTS param_changes (ts TEXT, key TEXT, old TEXT, new TEXT, reason TEXT)",
]
DRILLS_ADDED = {"mode": "TEXT", "wait_bars": "INTEGER", "entry_px": "REAL", "r_result": "REAL"}   # 老库的 drills 没有这几列


def _open(path, timeout):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(p), timeout=timeout)
    con.execute("PRAGMA journal_mode=WAL;")
    return con


def bars(path=None):
    """打开 K 线库（默认 history.db；history_long.db 也用它），表不在就建。"""
    con = _open(path or HISTORY, 20)
    for t in BAR_TABLES.values():
        con.execute(BARS.format(t=t))
    return con


def connect(path=None):
    """打开 trading.db，表不在就建、老表缺的列补上。"""
    con = _open(path or TRADING, 10)
    for s in TRADING_SCHEMA:
        con.execute(s)
    have = {r[1] for r in con.execute("PRAGMA table_info(drills)")}
    for c, t in DRILLS_ADDED.items():
        if c not in have:
            con.execute(f"ALTER TABLE drills ADD COLUMN {c} {t}")
    return con


def compact(path):
    """把老的 K 线表换成 WITHOUT ROWID 再压缩文件；数据一行不变。返回 (之前字节, 之后字节)。
    别在收盘复盘（美东 16:20）正在写 K 线时跑，那边会等锁超时；看盘的程序照常能读。磁盘要再空出约一个库的大小。"""
    p = Path(path)
    before = p.stat().st_size
    con = sqlite3.connect(str(p), timeout=60, isolation_level=None)    # 自己管事务：每张表要么整张换好，要么原样不动
    try:
        for t in BAR_TABLES.values():
            row = con.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (t,)).fetchone()
            if not row or "WITHOUT ROWID" in row[0].upper():
                continue
            con.execute("BEGIN IMMEDIATE")
            try:
                con.execute(f"ALTER TABLE {t} RENAME TO {t}_old")
                con.execute(BARS.format(t=t))
                con.execute(f"INSERT INTO {t} SELECT code, ts, open, high, low, close, volume FROM {t}_old ORDER BY code, ts")
                con.execute(f"DROP TABLE {t}_old")
                con.execute("COMMIT")
            except Exception:
                con.execute("ROLLBACK")
                raise
        con.execute("VACUUM")
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        con.close()
    return before, p.stat().st_size


if __name__ == "__main__":
    if "--compact" in sys.argv:
        for db in (HISTORY, LONG):
            if not db.exists():
                print(f"{db.name}：没有这个库，跳过")
                continue
            print(f"{db.name}：转换中……", flush=True)
            a, b = compact(db)
            print(f"{db.name}：{a / 1e6:.0f} MB → {b / 1e6:.0f} MB（数据不变）")
    else:
        print(__doc__)
