"""SQLite 存储层（小范围自用，直接用标准库 sqlite3 + 一把锁）。"""
from __future__ import annotations

import sqlite3
import threading
import time

from . import config

_lock = threading.RLock()
_conn = sqlite3.connect(config.DATA_DIR / "app.db", check_same_thread=False)
_conn.row_factory = sqlite3.Row

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT UNIQUE NOT NULL,
  created_at INTEGER NOT NULL,
  last_login_at INTEGER,
  notify_punch INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS login_codes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT NOT NULL,
  code TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL,
  used INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  created_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id INTEGER NOT NULL,
  label TEXT NOT NULL DEFAULT '',
  xh TEXT NOT NULL,
  password_enc TEXT NOT NULL,
  dk_type TEXT NOT NULL DEFAULT 'PA',
  lat REAL NOT NULL,
  lng REAL NOT NULL,
  address TEXT NOT NULL DEFAULT '',
  punch_time TEXT NOT NULL DEFAULT '21:00',
  punch_time_end TEXT NOT NULL DEFAULT '',
  enabled INTEGER NOT NULL DEFAULT 1,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS punch_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  account_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  ts INTEGER NOT NULL,
  day TEXT NOT NULL,
  trigger TEXT NOT NULL DEFAULT 'auto',
  status TEXT NOT NULL,
  message TEXT NOT NULL DEFAULT '',
  detail TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_logs_account_day ON punch_logs(account_id, day);
CREATE INDEX IF NOT EXISTS idx_logs_user ON punch_logs(user_id);
"""


def init_db() -> None:
    with _lock:
        _conn.executescript(SCHEMA)
        # 老库补列：accounts.punch_time_end（随机打卡时间段的结束时间；空 = 不随机）
        cols = {r[1] for r in _conn.execute("PRAGMA table_info(accounts)").fetchall()}
        if "punch_time_end" not in cols:
            _conn.execute("ALTER TABLE accounts ADD COLUMN punch_time_end TEXT NOT NULL DEFAULT ''")
        # 老库补列：users.notify_punch（自动打卡成功 / 当天最终失败时发邮件通知，默认开）
        ucols = {r[1] for r in _conn.execute("PRAGMA table_info(users)").fetchall()}
        if "notify_punch" not in ucols:
            _conn.execute("ALTER TABLE users ADD COLUMN notify_punch INTEGER NOT NULL DEFAULT 1")
        _conn.commit()


def housekeeping(log_retention_days: int = 0, now_ts: int | None = None) -> dict:
    """清掉已经没用的旧数据：过期验证码、过期会话、超过保留天数的打卡记录（0 = 记录永久保留）。"""
    now = int(time.time()) if now_ts is None else int(now_ts)
    with _lock:
        codes = _conn.execute("DELETE FROM login_codes WHERE expires_at < ?", (now - 86400,)).rowcount
        sessions = _conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now,)).rowcount
        logs = 0
        if log_retention_days and log_retention_days > 0:
            logs = _conn.execute(
                "DELETE FROM punch_logs WHERE ts < ?", (now - log_retention_days * 86400,)
            ).rowcount
        _conn.commit()
    return {"login_codes": codes, "sessions": sessions, "logs": logs}


def query(sql: str, args: tuple = ()) -> list[dict]:
    with _lock:
        cur = _conn.execute(sql, args)
        return [dict(r) for r in cur.fetchall()]


def query_one(sql: str, args: tuple = ()) -> dict | None:
    rows = query(sql, args)
    return rows[0] if rows else None


def execute(sql: str, args: tuple = ()) -> int:
    with _lock:
        cur = _conn.execute(sql, args)
        _conn.commit()
        return cur.lastrowid


def now() -> int:
    return int(time.time())
