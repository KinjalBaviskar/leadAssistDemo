"""Lead lifecycle state machine with an audit trail; mirrors the host's status so both views stay consistent."""
from __future__ import annotations

from typing import Any, Callable

from fastapi import HTTPException

from . import config, host, store

# Automation registers here so a stage change triggers rules without this module importing it.
LISTENERS: list[Callable[..., None]] = []


def allowed(stage: str) -> list[str]:
    return config.TRANSITIONS.get(stage, [])


def post_comment(conn, lead: dict[str, Any], author: str, role: str, text: str) -> dict[str, Any]:
    """Append a message to the lead's discussion and mark it as already processed when state is in sync."""
    before = len(lead.setdefault("comments", []))
    comment = {"author": author, "role": role, "at": store.iso(), "text": text}
    lead["comments"].append(comment)
    host.put_lead(conn, lead)
    conn.execute("UPDATE m4_state SET comments_seen = ? WHERE lead_id = ? AND comments_seen = ?",
                 (before + 1, lead["id"], before))
    return comment


def set_stage(conn, lead_id: str, to: str, *, actor: dict[str, Any] | None = None, note: str = "",
              client_message: str | None = None, mirror: bool = True, force: bool = False) -> dict[str, Any]:
    state = store.get_state(conn, lead_id)
    if state is None:
        raise HTTPException(404, "Lead is not tracked yet")
    frm = state["stage"]
    if frm == to:
        return state
    if not force and to not in allowed(frm):
        raise HTTPException(409, f"Cannot move from {store.label(frm)} to {store.label(to)}.")
    lead = host.get_lead(conn, lead_id)
    host_status = state["host_status"]
    if mirror:
        want = config.HOST_STATUS.get(to, "APPROVED")
        if lead["status"] != want:
            lead["status"] = want
            host_status = want
            host.put_lead(conn, lead)
        if client_message:
            post_comment(conn, lead, actor["name"] if actor else "LeadAssist", "company", client_message)
            store.notify(conn, store.client_ids(lead), lead_id, "stage", f"{lead['project_title']}: {store.label(to)}",
                         client_message[:200], tab="discussion", key=f"stage:{lead_id}:{to}:{store.iso()}", email=True)
    conn.execute("UPDATE m4_state SET stage = ?, stage_changed_at = ?, host_status = ? WHERE lead_id = ?",
                 (to, store.iso(), host_status, lead_id))
    store.log_event(conn, lead_id, "stage.changed", f"{store.label(frm)} → {store.label(to)}" + (f": {note}" if note else ""),
                    actor=actor["name"] if actor else "LeadAssist", role=actor["role"] if actor else None,
                    visibility="client", data={"from": frm, "to": to})
    for listener in LISTENERS:
        listener(conn, lead, frm, to, actor)
    return store.get_state(conn, lead_id)
