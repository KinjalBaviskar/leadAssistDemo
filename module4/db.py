"""SQLite access: Module 4 tables (m4_*) live in the host's database file."""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from typing import Any, Iterator

from . import host

LOCK = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS m4_state (
  lead_id TEXT PRIMARY KEY, stage TEXT NOT NULL, host_status TEXT, data_hash TEXT DEFAULT '',
  comments_seen INTEGER DEFAULT 0, proposal_hash TEXT DEFAULT '', first_seen_at TEXT, stage_changed_at TEXT);
CREATE TABLE IF NOT EXISTS m4_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id TEXT, type TEXT, actor TEXT, actor_role TEXT, at TEXT,
  visibility TEXT DEFAULT 'internal', text TEXT, data TEXT, dedupe_key TEXT UNIQUE);
CREATE INDEX IF NOT EXISTS m4_events_lead ON m4_events (lead_id, at);
CREATE TABLE IF NOT EXISTS m4_tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id TEXT, kind TEXT, title TEXT, detail TEXT, assignee_role TEXT,
  priority TEXT, status TEXT, due_at TEXT, created_at TEXT, completed_at TEXT, completed_by TEXT, auto INTEGER DEFAULT 1,
  rule_id TEXT, ref_id TEXT, escalated INTEGER DEFAULT 0, snoozed_until TEXT, dedupe_key TEXT UNIQUE);
CREATE INDEX IF NOT EXISTS m4_tasks_lead ON m4_tasks (lead_id, status);
CREATE TABLE IF NOT EXISTS m4_notifications (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT, lead_id TEXT, kind TEXT, title TEXT, body TEXT, tab TEXT,
  created_at TEXT, read_at TEXT, dedupe_key TEXT UNIQUE);
CREATE INDEX IF NOT EXISTS m4_notifications_user ON m4_notifications (user_id, read_at);
CREATE TABLE IF NOT EXISTS m4_followups (
  id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id TEXT, kind TEXT, subject TEXT, body TEXT, status TEXT, send_at TEXT,
  created_at TEXT, sent_at TEXT, sent_by TEXT, rule_id TEXT, auto_send INTEGER DEFAULT 0, ref_id TEXT,
  dedupe_key TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS m4_baselines (
  lead_id TEXT, version INTEGER, created_at TEXT, source TEXT, change_id TEXT, scope TEXT, estimate TEXT,
  budget REAL, timeline_days INTEGER, PRIMARY KEY (lead_id, version));
CREATE TABLE IF NOT EXISTS m4_changes (
  id TEXT PRIMARY KEY, lead_id TEXT NOT NULL, source TEXT, source_ref TEXT UNIQUE, text TEXT, mode TEXT, status TEXT,
  severity TEXT, created_at TEXT, created_by TEXT, created_by_id TEXT, created_by_role TEXT, analyst_id TEXT,
  analyst_name TEXT, diff TEXT, impact TEXT, decided_by TEXT, decided_by_id TEXT, decided_at TEXT,
  decision_comment TEXT, client_response TEXT, client_comment TEXT, client_responded_at TEXT,
  applied_version INTEGER, updated_at TEXT);
CREATE INDEX IF NOT EXISTS m4_changes_lead ON m4_changes (lead_id, status);
CREATE TABLE IF NOT EXISTS m4_proposals (
  id INTEGER PRIMARY KEY AUTOINCREMENT, lead_id TEXT, version INTEGER, kind TEXT, title TEXT, body TEXT, status TEXT,
  source TEXT, baseline_version INTEGER, change_id TEXT, created_at TEXT, created_by TEXT, sent_at TEXT,
  responded_at TEXT, response_comment TEXT);
CREATE INDEX IF NOT EXISTS m4_proposals_lead ON m4_proposals (lead_id, version);
CREATE TABLE IF NOT EXISTS m4_outbox (
  id INTEGER PRIMARY KEY AUTOINCREMENT, channel TEXT, recipient TEXT, subject TEXT, body TEXT, lead_id TEXT,
  status TEXT, created_at TEXT, sent_at TEXT, error TEXT, dedupe_key TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS m4_rules (id TEXT PRIMARY KEY, enabled INTEGER, params TEXT);
CREATE TABLE IF NOT EXISTS m4_settings (key TEXT PRIMARY KEY, value TEXT);
"""


def connect() -> sqlite3.Connection:
    conn = host.get().db()
    conn.executescript(SCHEMA)
    return conn


@contextmanager
def tx() -> Iterator[sqlite3.Connection]:
    """One write transaction; never nest it (a second writer connection would wait on the first)."""
    with LOCK:
        conn = connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()


@contextmanager
def reader() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def jd(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)


def jl(text: str | None, default: Any = None) -> Any:
    if not text:
        return default
    try:
        return json.loads(text)
    except ValueError:
        return default


def rows(cur: sqlite3.Cursor) -> list[dict[str, Any]]:
    return [dict(r) for r in cur.fetchall()]


def one(cur: sqlite3.Cursor) -> dict[str, Any] | None:
    row = cur.fetchone()
    return dict(row) if row else None
