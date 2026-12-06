"""Shared persistence helpers: clock, audit events, tasks, notifications, outbox, rules and per-lead state."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from typing import Any

from . import config, host
from .db import jd, jl, one, reader, rows, tx

# ------------------------------------------------------------------ clock (offset exists only for demo time-travel)
_clock: dict[str, float | None] = {"offset": None}


def _offset() -> float:
    if _clock["offset"] is None:
        with reader() as conn:
            row = conn.execute("SELECT value FROM m4_settings WHERE key = 'clock_offset_s'").fetchone()
        _clock["offset"] = float(row["value"]) if row else 0.0
    return float(_clock["offset"])


def now() -> datetime:
    return datetime.now().replace(microsecond=0) + timedelta(seconds=_offset())


def iso(dt: datetime | None = None) -> str:
    return (dt or now()).isoformat(timespec="seconds")


def parse(value: str | None) -> datetime:
    return datetime.fromisoformat(value) if value else now()


def hours(n: float) -> timedelta:
    return timedelta(hours=n)


def days(n: float) -> timedelta:
    return timedelta(days=n)


def reset_clock_cache() -> None:
    _clock["offset"] = None


def clock_offset_days() -> float:
    return round(_offset() / 86400, 2)


def shift_clock(delta_days: float | None) -> float:
    """Move the module clock forward (None resets it); returns the new offset in days."""
    value = 0.0 if delta_days is None else _offset() + delta_days * 86400
    with tx() as conn:
        conn.execute("INSERT OR REPLACE INTO m4_settings VALUES ('clock_offset_s', ?)", (str(value),))
    _clock["offset"] = value
    return clock_offset_days()


# ------------------------------------------------------------------ per-lead state
def get_state(conn: sqlite3.Connection, lead_id: str) -> dict[str, Any] | None:
    return one(conn.execute("SELECT * FROM m4_state WHERE lead_id = ?", (lead_id,)))


def label(stage: str) -> str:
    return config.STAGE_LABEL.get(stage, stage)


# ------------------------------------------------------------------ audit events
def log_event(conn: sqlite3.Connection, lead_id: str, type_: str, text: str, *, actor: str | None = None,
              role: str | None = None, visibility: str = "internal", data: Any = None, at: datetime | None = None,
              key: str | None = None) -> bool:
    cur = conn.execute(
        "INSERT OR IGNORE INTO m4_events (lead_id, type, actor, actor_role, at, visibility, text, data, dedupe_key) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (lead_id, type_, actor, role, iso(at), visibility, text, jd(data) if data is not None else None, key))
    return cur.rowcount > 0


def events_for(conn: sqlite3.Connection, lead_id: str, *, client: bool = False, limit: int = 200) -> list[dict[str, Any]]:
    sql = "SELECT * FROM m4_events WHERE lead_id = ?" + (" AND visibility = 'client'" if client else "")
    out = rows(conn.execute(sql + " ORDER BY at DESC, id DESC LIMIT ?", (lead_id, limit)))
    for event in out:
        event["data"] = None if client else jl(event.get("data"))
        event.pop("dedupe_key", None)
    return out


ACTIVITY_TYPES = ("lead.created", "stage.changed", "comment.client", "comment.company", "proposal.sent",
                  "followup.sent", "change.created", "change.decided", "change.applied", "proposal.responded")


def last_activity(conn: sqlite3.Connection, lead_id: str) -> datetime | None:
    marks = ",".join("?" * len(ACTIVITY_TYPES))
    row = conn.execute(f"SELECT MAX(at) AS at FROM m4_events WHERE lead_id = ? AND type IN ({marks})",
                       (lead_id, *ACTIVITY_TYPES)).fetchone()
    return parse(row["at"]) if row and row["at"] else None


# ------------------------------------------------------------------ tasks
def add_task(conn: sqlite3.Connection, lead_id: str, kind: str, title: str, *, role: str = "company",
             due: datetime | None = None, priority: str = "NORMAL", detail: str = "", rule_id: str | None = None,
             ref_id: str | None = None, key: str | None = None, auto: bool = True) -> int | None:
    cur = conn.execute(
        "INSERT OR IGNORE INTO m4_tasks (lead_id, kind, title, detail, assignee_role, priority, status, due_at, "
        "created_at, auto, rule_id, ref_id, dedupe_key) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (lead_id, kind, title, detail, role, priority, "OPEN", iso(due) if due else None, iso(), int(auto), rule_id,
         ref_id, key))
    if not cur.rowcount:
        return None
    log_event(conn, lead_id, "task.created", title, data={"task_id": cur.lastrowid, "kind": kind, "role": role})
    return cur.lastrowid


def complete_task(conn: sqlite3.Connection, task_id: int, by: str = "auto") -> bool:
    cur = conn.execute("UPDATE m4_tasks SET status = 'DONE', completed_at = ?, completed_by = ? "
                       "WHERE id = ? AND status = 'OPEN'", (iso(), by, task_id))
    if cur.rowcount:
        task = one(conn.execute("SELECT lead_id, title FROM m4_tasks WHERE id = ?", (task_id,)))
        if task:
            log_event(conn, task["lead_id"], "task.completed", task["title"], actor=by, data={"task_id": task_id})
    return cur.rowcount > 0


# ------------------------------------------------------------------ notifications and outbox
def company_ids(conn: sqlite3.Connection, exclude: str | None = None) -> list[str]:
    return [u["id"] for u in host.company_users(conn) if u["id"] != exclude]


def client_ids(lead: dict[str, Any]) -> list[str]:
    return [lead["owner_id"]] if lead.get("owner_id") else []


def queue_email(conn: sqlite3.Connection, to: str, subject: str, body: str, lead_id: str | None, key: str | None) -> None:
    conn.execute("INSERT OR IGNORE INTO m4_outbox (channel, recipient, subject, body, lead_id, status, created_at, "
                 "dedupe_key) VALUES ('email', ?, ?, ?, ?, 'QUEUED', ?, ?)", (to, subject, body, lead_id, iso(), key))


def notify(conn: sqlite3.Connection, user_ids: list[str], lead_id: str | None, kind: str, title: str, body: str = "", *,
           tab: str | None = None, key: str | None = None, email: bool = False) -> int:
    created = 0
    for uid in user_ids:
        cur = conn.execute(
            "INSERT OR IGNORE INTO m4_notifications (user_id, lead_id, kind, title, body, tab, created_at, dedupe_key) "
            "VALUES (?,?,?,?,?,?,?,?)", (uid, lead_id, kind, title, body, tab, iso(), f"{key}:{uid}" if key else None))
        if not cur.rowcount:
            continue
        created += 1
        user = email and host.get_user(conn, uid)
        if user and user.get("email"):
            queue_email(conn, user["email"], title, body or title, lead_id, f"{key}:{uid}:mail" if key else None)
    return created


# ------------------------------------------------------------------ automation rules (defaults + overrides)
def rule(conn: sqlite3.Connection, rule_id: str) -> dict[str, Any]:
    base = config.RULES_BY_ID[rule_id]
    row = conn.execute("SELECT enabled, params FROM m4_rules WHERE id = ?", (rule_id,)).fetchone()
    return {**base, "enabled": bool(row["enabled"]) if row else True,
            "params": {**base["params"], **(jl(row["params"], {}) if row else {})}}


def all_rules(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [rule(conn, r["id"]) for r in config.RULES]


def set_rule(conn: sqlite3.Connection, rule_id: str, enabled: bool | None, params: dict[str, Any] | None) -> dict[str, Any]:
    current = rule(conn, rule_id)
    defaults = config.RULES_BY_ID[rule_id]["params"]
    merged = dict(current["params"])
    for name, value in (params or {}).items():
        if name not in defaults:
            raise ValueError(f"Unknown parameter '{name}'")
        kind = type(defaults[name])
        value = bool(value) if kind is bool else kind(value)
        if kind is not bool and value < 0:
            raise ValueError(f"'{name}' cannot be negative")
        merged[name] = min(value, 1.0) if name == "min_confidence" else value
    conn.execute("INSERT OR REPLACE INTO m4_rules VALUES (?, ?, ?)",
                 (rule_id, int(current["enabled"] if enabled is None else enabled), jd(merged)))
    return rule(conn, rule_id)
