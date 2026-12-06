"""Reconciler: mirrors the host's leads into Module 4 state, emitting events, tasks and notifications for what changed."""
from __future__ import annotations

import hashlib
import json
import logging
import time
from contextlib import contextmanager
from typing import Any

from . import automation, host, proposals, stages, store
from .db import tx

log = logging.getLogger("module4.workflow")
THROTTLE_SECONDS = 0.5
_last_run = 0.0
STAGE_FOR_HOST_STATUS = {"PENDING_REVIEW": "UNDER_REVIEW", "REJECTED": "CLOSED_LOST"}


@contextmanager
def _guard(conn, what: str):
    """One bad lead must not block the others: roll back only its own writes."""
    conn.execute("SAVEPOINT m4_sync")
    try:
        yield
    except Exception:  # noqa: BLE001
        conn.execute("ROLLBACK TO m4_sync")
        log.exception("Module 4 could not sync %s", what)
    finally:
        conn.execute("RELEASE m4_sync")


def _digest(raw: str) -> str:
    return hashlib.blake2b(raw.encode(), digest_size=8).hexdigest()


def sync_all(conn) -> int:
    return sum(1 for lead_id, raw in host.all_leads(conn) if sync_raw(conn, lead_id, raw))


def sync_one(conn, lead_id: str) -> bool:
    row = conn.execute("SELECT data FROM leads WHERE id = ?", (lead_id,)).fetchone()
    return sync_raw(conn, lead_id, row["data"]) if row else False


def sync_raw(conn, lead_id: str, raw: str) -> bool:
    state, digest = store.get_state(conn, lead_id), _digest(raw)
    if state and state["data_hash"] == digest:
        return False
    with _guard(conn, lead_id):
        _sync_lead(conn, json.loads(raw), state, digest)
    return True


def _sync_lead(conn, lead: dict[str, Any], state: dict[str, Any] | None, digest: str) -> None:
    lid, status = lead["id"], lead.get("status", "PENDING_REVIEW")
    comments, proposal = lead.get("comments", []), lead.get("proposal") or ""
    if state is None:
        created = store.parse(lead["created_at"])
        stage = STAGE_FOR_HOST_STATUS.get(status, "PROPOSAL_SENT" if proposal else "APPROVED")
        conn.execute("INSERT INTO m4_state (lead_id, stage, host_status, data_hash, comments_seen, proposal_hash, "
                     "first_seen_at, stage_changed_at) VALUES (?,?,?,?,?,?,?,?)",
                     (lid, stage, status, digest, len(comments), proposals.phash(proposal), store.iso(), store.iso(created)))
        store.log_event(conn, lid, "lead.created", f"Lead received: {lead['project_title']}", actor=lead.get("submitted_by"),
                        visibility="client", at=created, key=f"created:{lid}")
        if stage == "UNDER_REVIEW":
            automation.on_lead_created(conn, lead, created)
        elif stage in ("APPROVED", "PROPOSAL_SENT"):
            if proposal:
                proposals.import_host_proposal(conn, lead)
            automation.on_lead_approved(conn, lead, silent=True)
        return
    if status != state["host_status"]:
        stage = state["stage"]
        target = ("APPROVED" if status == "APPROVED" and stage in ("NEW", "UNDER_REVIEW", "CLOSED_LOST")
                  else "CLOSED_LOST" if status == "REJECTED" and stage != "CLOSED_LOST"
                  else "UNDER_REVIEW" if status == "PENDING_REVIEW" and stage not in ("NEW", "UNDER_REVIEW") else None)
        conn.execute("UPDATE m4_state SET host_status = ? WHERE lead_id = ?", (status, lid))
        if target:
            stages.set_stage(conn, lid, target, note="Decision recorded in the lead review", mirror=False, force=True)
    for index, comment in enumerate(comments[state["comments_seen"]:], start=state["comments_seen"]):
        automation.on_comment(conn, lead, comment, index)
    if proposal and proposals.phash(proposal) != state["proposal_hash"]:
        proposals.import_host_proposal(conn, lead)
    conn.execute("UPDATE m4_state SET data_hash = ?, comments_seen = ?, proposal_hash = ? WHERE lead_id = ?",
                 (digest, len(comments), proposals.phash(proposal), lid))


def run(*, force: bool = False, only: str | None = None, throttle: bool = False) -> None:
    """Sync host leads into Module 4 and resolve finished tasks; `throttle` skips the pass if one ran moments ago."""
    global _last_run
    if throttle and only is None and not force and time.monotonic() - _last_run < THROTTLE_SECONDS:
        return
    with tx() as conn:
        if only:
            sync_one(conn, only)
        else:
            sync_all(conn)
        automation.resolve_open(conn)
    _last_run = time.monotonic()


def reset_throttle() -> None:
    global _last_run
    _last_run = 0.0
