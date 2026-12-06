"""Adapter between Module 4 and the host app: the only file to touch if the host's functions or tables change."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class Host:
    db: Callable[[], sqlite3.Connection]
    current_user: Callable[..., dict[str, Any]]
    estimate: Callable[[list, list], dict[str, Any]]
    feasibility: Callable[[Any, dict[str, Any]], dict[str, Any]]
    recommend: Callable[[dict[str, Any], Any, dict[str, Any]], dict[str, Any]]
    extract_text: Callable[[str, bytes], str]
    gemini: Callable[..., str]
    gemini_json: Callable[[str, type], Any]
    Extraction: type
    Feature: type
    hourly_rate: float = 1800.0
    complexity_hours: dict[str, int] = field(default_factory=lambda: {"low": 16, "medium": 36, "high": 72})
    create_user: Callable[..., dict[str, Any]] | None = None


_host: Host | None = None


def set_host(host: Host) -> None:
    global _host
    _host = host


def get() -> Host:
    if _host is None:
        raise RuntimeError("module4.install() has not been called")
    return _host


# Storage contract: leads(id TEXT PRIMARY KEY, created_at TEXT, data TEXT[JSON]) and users(id, email, name, company, role).
def get_lead(conn: sqlite3.Connection, lead_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT data FROM leads WHERE id = ?", (lead_id,)).fetchone()
    return json.loads(row["data"]) if row else None


def put_lead(conn: sqlite3.Connection, lead: dict[str, Any]) -> None:
    conn.execute("INSERT OR REPLACE INTO leads VALUES (?, ?, ?)", (lead["id"], lead["created_at"], json.dumps(lead)))


def all_leads(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    return [(r["id"], r["data"]) for r in conn.execute("SELECT id, data FROM leads ORDER BY created_at")]


def company_users(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute("SELECT id, email, name FROM users WHERE role = 'company'")]


def get_user(conn: sqlite3.Connection, user_id: str | None) -> dict[str, Any] | None:
    if not user_id:
        return None
    row = conn.execute("SELECT id, email, name, company, role FROM users WHERE id = ?", (user_id,)).fetchone()
    return dict(row) if row else None


def visible_to(user: dict[str, Any], lead: dict[str, Any]) -> bool:
    return user["role"] == "company" or lead.get("owner_id") == user["id"]


def ext_of(lead: dict[str, Any]) -> Any:
    return get().Extraction.model_validate(lead["extraction"])
