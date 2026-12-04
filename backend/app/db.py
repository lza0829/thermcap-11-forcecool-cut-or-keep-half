from __future__ import annotations
import sqlite3
from contextlib import contextmanager
from app.config import DB_PATH


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


@contextmanager
def db():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA = '''
CREATE TABLE IF NOT EXISTS boards (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  active TEXT NOT NULL DEFAULT '否'
);
CREATE TABLE IF NOT EXISTS probes (
  id INTEGER PRIMARY KEY,
  board_id INTEGER NOT NULL,
  name TEXT NOT NULL,
  celsius REAL NOT NULL,
  alive TEXT NOT NULL DEFAULT '是',
  at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tier_state (
  board_id INTEGER PRIMARY KEY,
  tier TEXT NOT NULL,
  at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS budget (
  board_id INTEGER PRIMARY KEY,
  points_left INTEGER NOT NULL,
  points_cap INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS cool_state (
  board_id INTEGER PRIMARY KEY,
  remain_sec INTEGER NOT NULL,
  forced TEXT NOT NULL DEFAULT '否',
  fan TEXT NOT NULL DEFAULT '怠速'
);
CREATE TABLE IF NOT EXISTS rules (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  up_celsius REAL NOT NULL,
  down_celsius REAL NOT NULL,
  cool_seconds INTEGER NOT NULL,
  write_cost INTEGER NOT NULL,
  frozen TEXT NOT NULL DEFAULT '否'
);
CREATE TABLE IF NOT EXISTS write_log (
  id INTEGER PRIMARY KEY,
  board_id INTEGER NOT NULL,
  payload TEXT NOT NULL,
  result TEXT NOT NULL,
  tier_seen TEXT NOT NULL,
  budget_after INTEGER,
  at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS load_log (
  id INTEGER PRIMARY KEY,
  board_id INTEGER NOT NULL,
  action TEXT NOT NULL,
  delta_c REAL NOT NULL,
  result TEXT NOT NULL,
  at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS inflight (
  id INTEGER PRIMARY KEY,
  board_id INTEGER NOT NULL,
  payload TEXT NOT NULL,
  state TEXT NOT NULL,
  tier_at_start TEXT NOT NULL,
  at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY,
  board_id INTEGER NOT NULL,
  kind TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS verify_proj (
  id INTEGER PRIMARY KEY,
  board_id INTEGER NOT NULL,
  kind TEXT NOT NULL,
  projection TEXT NOT NULL,
  at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS store_kv (
  board_id INTEGER NOT NULL,
  key TEXT NOT NULL,
  value TEXT NOT NULL,
  PRIMARY KEY(board_id, key)
);
CREATE TABLE IF NOT EXISTS cool_undo (
  board_id INTEGER PRIMARY KEY,
  epoch INTEGER NOT NULL,
  prev_forced TEXT NOT NULL,
  prev_fan TEXT NOT NULL,
  prev_remain INTEGER NOT NULL,
  prev_state TEXT NOT NULL,
  prev_pending_write_id INTEGER,
  temps TEXT NOT NULL,
  max_before REAL NOT NULL,
  write_id INTEGER,
  at TEXT NOT NULL
);
'''

# Columns added after the first snapshot. SQLite has no "ADD COLUMN IF NOT
# EXISTS", so init_schema checks PRAGMA table_info and adds what is missing.
MIGRATIONS = (
    ("rules", "listening", "listening TEXT NOT NULL DEFAULT '打断'"),
    ("cool_state", "epoch", "epoch INTEGER NOT NULL DEFAULT 0"),
    ("cool_state", "pending", "pending TEXT NOT NULL DEFAULT '否'"),
    ("cool_state", "state", "state TEXT NOT NULL DEFAULT '无'"),
    ("cool_state", "listen", "listen TEXT NOT NULL DEFAULT '打断'"),
    ("cool_state", "max_before", "max_before REAL"),
    ("cool_state", "max_after", "max_after REAL"),
    ("cool_state", "pending_write_id", "pending_write_id INTEGER"),
    ("cool_state", "pre_left", "pre_left INTEGER"),
    ("cool_state", "at", "at TEXT"),
    ("write_log", "budget_before", "budget_before INTEGER"),
    ("write_log", "landing_before", "landing_before TEXT NOT NULL DEFAULT ''"),
    ("write_log", "interrupted", "interrupted TEXT NOT NULL DEFAULT '否'"),
    ("write_log", "note", "note TEXT NOT NULL DEFAULT ''"),
)


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    for table, column, ddl in MIGRATIONS:
        cols = [r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
        if column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")
