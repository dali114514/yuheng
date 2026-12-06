# -*- coding: utf-8 -*-
"""
本地数据库（SQLite，程序/data/trading.db）
"""
import sqlite3
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB_DIR = HERE / "data"
DB_PATH = DB_DIR / "trading.db"

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS signals (
        signal_id TEXT PRIMARY KEY, date TEXT, source TEXT, code TEXT, name TEXT, kind TEXT, play TEXT,
        direction TEXT, first_ts TEXT, last_ts TEXT, grade_first TEXT, grade_best TEXT, grade_last TEXT,
        status_first TEXT, status_last TEXT, spot_first REAL, entry REAL, stop REAL, target1 REAL, target2 REAL,
        rr REAL, align INTEGER, contract TEXT, qty INTEGER, macro TEXT, alerted_ts TEXT, alert_count INTEGER DEFAULT 0,
        detail TEXT)""",
    """CREATE TABLE IF NOT EXISTS signal_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, date TEXT, signal_id TEXT, event TEXT, payload TEXT)""",
    "CREATE INDEX IF NOT EXISTS ix_events_sig ON signal_events(signal_id)",
    "CREATE INDEX IF NOT EXISTS ix_signals_date ON signals(date)",
    """CREATE TABLE IF NOT EXISTS alert_state (
        date TEXT, kind TEXT, key TEXT, value TEXT, PRIMARY KEY (date, kind, key))""",
]


def connect(path=None):
    p = Path(path) if path else DB_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(p), timeout=10)
    con.execute("PRAGMA journal_mode=WAL;")
    for s in SCHEMA:
        con.execute(s)
    return con
