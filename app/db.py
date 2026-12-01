"""SQLite: wszystko, co aplikacja widziała w Librusie i co wysłała do kalendarza."""
import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from .config import DATA_DIR

DB_PATH = Path(DATA_DIR) / "librus-kalendarz.db"
_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id TEXT PRIMARY KEY,          -- agenda:<klucz> / homework:<klucz>
    kind TEXT NOT NULL,           -- agenda | homework
    date TEXT,                    -- YYYY-MM-DD
    summary TEXT,
    raw TEXT,                     -- JSON z Librusa
    hash TEXT,
    status TEXT DEFAULT 'active', -- active | gone
    first_seen TEXT,
    last_seen TEXT
);
CREATE TABLE IF NOT EXISTS messages (
    href TEXT PRIMARY KEY,
    author TEXT, title TEXT, date TEXT,
    allowed INTEGER DEFAULT 0,
    content TEXT,
    processed INTEGER DEFAULT 0,  -- 0 nowa, 1 przetworzona, 2 pominięta
    ai_result TEXT,
    first_seen TEXT, fetched_at TEXT
);
CREATE TABLE IF NOT EXISTS events (
    key TEXT PRIMARY KEY,         -- agenda:<k> / homework:<k> / msg:<href>:<n>
    source TEXT,                  -- id pozycji z items albo msg:<href>
    date TEXT, time TEXT,
    kind TEXT,                    -- sprawdzian | kartkowka | zadanie | ...
    payload TEXT,                 -- JSON: title, description, reminders, ...
    hash TEXT,
    status TEXT,                  -- proposed | sent | merged | skipped | cancelled | error
    action TEXT,                  -- create | update | cancel (co trzeba zrobić w kalendarzu)
    gcal_id TEXT, gcal_link TEXT,
    error TEXT,
    created_at TEXT, updated_at TEXT, sent_at TEXT
);
CREATE TABLE IF NOT EXISTS senders (
    name TEXT PRIMARY KEY,
    source TEXT,                  -- wychowawca | zadania | terminarz | ręcznie
    allowed INTEGER DEFAULT 1,
    manual INTEGER DEFAULT 0,     -- 1 = ustawione ręcznie w panelu (automat nie nadpisuje)
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started TEXT, finished TEXT, trigger TEXT,
    ok INTEGER, summary TEXT
);
CREATE TABLE IF NOT EXISTS ai_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT, backend TEXT, model TEXT, message_href TEXT,
    input_tokens INTEGER, cache_read_tokens INTEGER, output_tokens INTEGER,
    cost_usd REAL, ok INTEGER, note TEXT
);
CREATE TABLE IF NOT EXISTS log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT, level TEXT, msg TEXT
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
"""


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def conn() -> sqlite3.Connection:
    Path(DATA_DIR).mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


_conn = None


def db() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        _conn = conn()
        _conn.executescript(SCHEMA)
        _conn.commit()
    return _conn


def q(sql: str, args=()) -> list[sqlite3.Row]:
    with _lock:
        return db().execute(sql, args).fetchall()


def q1(sql: str, args=()):
    rows = q(sql, args)
    return rows[0] if rows else None


def x(sql: str, args=()) -> int:
    with _lock:
        cur = db().execute(sql, args)
        db().commit()
        return cur.lastrowid


def log(msg: str, level: str = "info") -> None:
    print(f"[{level}] {msg}", flush=True)
    x("INSERT INTO log (ts, level, msg) VALUES (?,?,?)", (now(), level, msg))
    x("DELETE FROM log WHERE id < (SELECT MAX(id) - 3000 FROM log)")


def get_setting(key: str, default=None):
    row = q1("SELECT value FROM settings WHERE key=?", (key,))
    if row is None:
        return default
    return json.loads(row["value"])


def set_setting(key: str, value) -> None:
    x("INSERT INTO settings (key, value) VALUES (?,?) "
      "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))
