import json
import sqlite3
import time
from contextlib import contextmanager

from .config import DATA

SCHEMA = """
CREATE TABLE IF NOT EXISTS trends(
  id INTEGER PRIMARY KEY, run INTEGER, title TEXT, url TEXT, source TEXT, summary TEXT,
  niche TEXT, score REAL, analysis TEXT, used INTEGER DEFAULT 0, created REAL, top INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS posts(
  id INTEGER PRIMARY KEY, trend_id INTEGER, status TEXT, niche TEXT, hook_style TEXT,
  script TEXT, video TEXT, duration REAL, warnings TEXT, created REAL);
CREATE TABLE IF NOT EXISTS publications(
  id INTEGER PRIMARY KEY, post_id INTEGER, platform TEXT, status TEXT, due REAL,
  remote_id TEXT, url TEXT, error TEXT, UNIQUE(post_id, platform));
CREATE TABLE IF NOT EXISTS metrics(
  publication_id INTEGER PRIMARY KEY, fetched REAL, views INTEGER, likes INTEGER,
  comments INTEGER, shares INTEGER, saves INTEGER, watch_pct REAL);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS jobs(
  id INTEGER PRIMARY KEY, label TEXT, videos INTEGER, post_id INTEGER, state TEXT, step TEXT,
  percent INTEGER, item INTEGER, started REAL, finished REAL, error TEXT);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, ts REAL, job_id INTEGER, message TEXT);
"""


@contextmanager
def connect():
    conn = sqlite3.connect(DATA / "agent.db", timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init():
    with connect() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA)
        if "top" not in [r["name"] for r in c.execute("PRAGMA table_info(trends)")]:  # older database
            c.execute("ALTER TABLE trends ADD COLUMN top INTEGER DEFAULT 1")


def query(sql, args=()):
    with connect() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def execute(sql, args=()):
    """Run a write; returns (lastrowid, rowcount)."""
    with connect() as c:
        cur = c.execute(sql, args)
        return cur.lastrowid, cur.rowcount


def insert(table, **values):
    values = {k: json.dumps(v) if isinstance(v, (dict, list)) else v for k, v in values.items()}
    values.setdefault("created", time.time()) if table in ("trends", "posts") else None
    cols = ",".join(values)
    marks = ",".join("?" * len(values))
    return execute(f"INSERT INTO {table}({cols}) VALUES({marks})", tuple(values.values()))[0]


def get_meta(key, default=None):
    rows = query("SELECT value FROM meta WHERE key=?", (key,))
    return rows[0]["value"] if rows else default


def set_meta(key, value):
    execute("INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)", (key, str(value)))
