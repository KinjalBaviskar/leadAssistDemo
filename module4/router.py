"""HTTP API for Module 4, mounted under /api/m4."""
from __future__ import annotations

import hmac
import os
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from . import automation, changes, config, demo_seed, host, llm, proposals, stages, store, workflow
from .db import reader, rows, tx

router = APIRouter(prefix="/api/m4", tags=["module4"])
MAX_FILE_BYTES = 5 * 1024 * 1024
PRIORITY_RANK = {"URGENT": 0, "HIGH": 1, "NORMAL": 2, "LOW": 3}
MAIN_PATH = ["UNDER_REVIEW", "APPROVED", "PROPOSAL_SENT", "CLIENT_ACCEPTED", "IN_DELIVERY", "COMPLETED"]


# ------------------------------------------------------------------ auth and lookups
def _user(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    return host.get().current_user(authorization)


def _company(user: dict[str, Any] = Depends(_user)) -> dict[str, Any]:
    if user["role"] != "company":
        raise HTTPException(403, "Company access only.")
    return user


def _demo(user: dict[str, Any] = Depends(_company)) -> dict[str, Any]:
    if not config.demo_mode():
        raise HTTPException(404, "Demo controls are disabled. Set M4_DEMO_MODE=1 to enable them.")
    return user


def _lead_for(conn, lead_id: str, user: dict[str, Any]) -> dict[str, Any]:
    lead = host.get_lead(conn, lead_id)
    if lead is None or not host.visible_to(user, lead):
        raise HTTPException(404, "Lead not found")
    return lead


def _change_for(conn, change_id: str, user: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    change = changes.get_change(conn, change_id)
    return change, _lead_for(conn, change["lead_id"], user)


# ------------------------------------------------------------------ request models
class StageIn(BaseModel):
    to: str
    note: str = Field(default="", max_length=500)
    message_to_client: str = Field(default="", max_length=3000)


class TaskIn(BaseModel):
    lead_id: str = Field(max_length=40)
    title: str = Field(min_length=3, max_length=200)
    detail: str = Field(default="", max_length=1000)
    due_in_hours: float | None = Field(default=24, ge=0, le=24 * 365)
    priority: str = Field(default="NORMAL", pattern="^(LOW|NORMAL|HIGH|URGENT)$")
    assignee_role: str = Field(default="company", pattern="^(company|client)$")


class SnoozeIn(BaseModel):
    hours: float = Field(default=24, gt=0, le=24 * 30)


class FollowupEditIn(BaseModel):
    subject: str | None = Field(default=None, max_length=200)
    body: str | None = Field(default=None, max_length=5000)


class ProposalIn(BaseModel):
    use_ai: bool = True


class ProposalEditIn(BaseModel):
    body: str = Field(min_length=20, max_length=60000)


class RespondIn(BaseModel):
    accept: bool
    comment: str = Field(default="", max_length=2000)


class ChangeIn(BaseModel):
    text: str = Field(min_length=5, max_length=10000)
    mode: str = Field(default="incremental", pattern="^(incremental|document)$")


class ReviseIn(BaseModel):
    diff: changes.ChangeDiff


class DecisionIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    comment: str = Field(default="", max_length=2000)


class ReasonIn(BaseModel):
    reason: str = Field(default="", max_length=1000)


class RuleIn(BaseModel):
    enabled: bool | None = None
    params: dict[str, Any] | None = None


class ClockIn(BaseModel):
    days: float = Field(gt=0, le=365)


# ------------------------------------------------------------------ serializers
def _task_out(conn, task: dict[str, Any], cache: dict[str, dict[str, Any]]) -> dict[str, Any]:
    lead = cache.setdefault(task["lead_id"], host.get_lead(conn, task["lead_id"]) or {})
    due = store.parse(task["due_at"]) if task["due_at"] else None
    now = store.now()
    out = {k: v for k, v in task.items() if k != "dedupe_key"}
    return out | {"lead_title": lead.get("project_title"), "client_name": lead.get("client_name"),
                  "overdue": bool(due and due < now and task["status"] == "OPEN"),
                  "due_in_hours": round((due - now).total_seconds() / 3600, 1) if due else None}


def _sorted_tasks(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(items, key=lambda t: (not t["overdue"], PRIORITY_RANK.get(t["priority"], 2), t["due_at"] or "9999"))


def _visible_tasks(conn, user: dict[str, Any], where: str = "", args: tuple = ()) -> list[dict[str, Any]]:
    cache: dict[str, dict[str, Any]] = {}
    out = []
    for task in rows(conn.execute(f"SELECT * FROM m4_tasks WHERE 1 = 1 {where}", args)):
        view = _task_out(conn, task, cache)
        lead = cache[task["lead_id"]]
        if user["role"] == "company" and task["assignee_role"] == "company":
            out.append(view)
        elif user["role"] == "client" and task["assignee_role"] == "client" and lead.get("owner_id") == user["id"]:
            out.append(view)
    return out


def _stepper(stage: str) -> list[dict[str, str]]:
    index = MAIN_PATH.index(stage) if stage in MAIN_PATH else 0 if stage == "NEW" else -1
    labels = config.STAGE_LABEL
    return [{"key": s, "label": labels[s], "state": "done" if index > i else "current" if index == i else "todo"}
            for i, s in enumerate(MAIN_PATH)]


def _followup_out(item: dict[str, Any]) -> dict[str, Any]:
    item.pop("dedupe_key", None)
    item["send_in_hours"] = round((store.parse(item["send_at"]) - store.now()).total_seconds() / 3600, 1)
    return item


def _workflow_view(conn, lead: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    lid, client = lead["id"], user["role"] == "client"
    state = store.get_state(conn, lid) or {"stage": "NEW", "stage_changed_at": lead["created_at"]}
    stage = state["stage"]
    tasks = _sorted_tasks(_visible_tasks(conn, user, "AND lead_id = ? AND status = 'OPEN'", (lid,)))
    out: dict[str, Any] = {
        "lead_id": lid, "stage": stage, "stage_label": (config.CLIENT_STAGE_LABEL if client else config.STAGE_LABEL)[stage],
        "since": state["stage_changed_at"], "stepper": _stepper(stage), "closed": stage == "CLOSED_LOST", "tasks": tasks,
        "next_action": tasks[0]["title"] if tasks else config.NEXT_ACTION.get(stage, ""),
        "events": store.events_for(conn, lid, client=client, limit=60)}
    if not client:
        cache = {lid: lead}
        out |= {"allowed": stages.allowed(stage),
                "done_tasks": [_task_out(conn, t, cache) for t in rows(conn.execute(
                    "SELECT * FROM m4_tasks WHERE lead_id = ? AND status IN ('DONE', 'CANCELLED') ORDER BY completed_at DESC LIMIT 6", (lid,)))],
                "followups": [_followup_out(f) for f in rows(conn.execute(
                    "SELECT * FROM m4_followups WHERE lead_id = ? ORDER BY send_at DESC LIMIT 20", (lid,)))]}
    return out


def _change_out(change: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    policy = change["impact"]["policy"]
    block = ("Major change: a second approver (not the analyst) must approve this." if change["status"] == "IN_REVIEW"
             and policy["second_approver"] and config.four_eyes() and change["analyst_id"] == user["id"] else None)
    return {k: v for k, v in change.items() if k != "source_ref"} | {
        "can_decide": change["status"] == "IN_REVIEW" and block is None, "decide_block": block}


def _changes_view(conn, lead: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    state = store.get_state(conn, lead["id"])
    baseline = changes.current_baseline(conn, lead["id"])
    can_raise = bool(state and baseline and state["stage"] in config.CHANGE_STAGES)
    items = changes.list_changes(conn, lead["id"])
    if user["role"] == "client":
        return {"can_raise": can_raise, "changes": [changes.client_view(c) for c in items if changes.visible_to_client(c)]}
    return {"can_raise": can_raise, "four_eyes": config.four_eyes(), "creep": changes.creep(conn, lead),
            "baseline": baseline, "baselines": [{k: b[k] for k in ("version", "created_at", "source", "change_id", "estimate")}
                                                for b in changes.baselines(conn, lead["id"])],
            "changes": [_change_out(c, user) for c in items]}


def _refresh(conn, lead_id: str) -> None:
    workflow.sync_one(conn, lead_id)
    automation.resolve_open(conn)


# ------------------------------------------------------------------ meta and dashboard
@router.get("/meta")
def meta(user: dict[str, Any] = Depends(_user)) -> dict[str, Any]:
    return {"demo_mode": config.demo_mode(), "llm": "gemini" if llm.enabled() else "offline", "now": store.iso(),
            "clock_offset_days": store.clock_offset_days(), "four_eyes": config.four_eyes(),
            "stages": [{"key": s, "label": config.STAGE_LABEL[s]} for s in config.STAGES]}


@router.get("/dashboard")
def dashboard(user: dict[str, Any] = Depends(_company)) -> dict[str, Any]:
    workflow.run()
    now = store.now()
    with reader() as conn:
        counts = {r["stage"]: r["n"] for r in rows(conn.execute("SELECT stage, COUNT(*) AS n FROM m4_state GROUP BY stage"))}
        tasks = _visible_tasks(conn, user, "AND status = 'OPEN'")
        open_changes = [changes.get_change(conn, r["id"]) for r in rows(conn.execute(
            "SELECT id FROM m4_changes WHERE status IN ('DETECTED', 'IN_REVIEW', 'AWAITING_CLIENT')"))]
        creeping = []
        for lead_id in [r["lead_id"] for r in rows(conn.execute("SELECT DISTINCT lead_id FROM m4_baselines"))]:
            lead = host.get_lead(conn, lead_id)
            info = changes.creep(conn, lead) if lead else None
            if info and (info["approved_changes"] or info["open_changes"]):
                creeping.append({"lead_id": lead_id, "title": lead["project_title"], "client_name": lead["client_name"],
                                 "hours_pct": info["hours_pct"], "level": info["level"], "open_changes": info["open_changes"]})
        followups = {r["status"]: r["n"] for r in rows(conn.execute(
            "SELECT status, COUNT(*) AS n FROM m4_followups WHERE status IN ('SCHEDULED', 'READY') GROUP BY status"))}
        recent = rows(conn.execute("SELECT lead_id, type, text, at, actor FROM m4_events WHERE type NOT LIKE 'task.%' "
                                   "ORDER BY id DESC LIMIT 12"))
    return {
        "funnel": [{"stage": s, "label": config.STAGE_LABEL[s], "count": counts.get(s, 0)} for s in config.STAGES],
        "kpis": {"open_tasks": len(tasks), "overdue_tasks": sum(1 for t in tasks if t["overdue"]),
                 "due_today": sum(1 for t in tasks if t["due_in_hours"] is not None and 0 <= t["due_in_hours"] <= 24),
                 "changes_open": len(open_changes),
                 "awaiting_approver": sum(1 for c in open_changes if c["status"] == "IN_REVIEW"),
                 "awaiting_client": sum(1 for c in open_changes if c["status"] == "AWAITING_CLIENT"),
                 "followups_ready": followups.get("READY", 0), "followups_scheduled": followups.get("SCHEDULED", 0)},
        "top_tasks": _sorted_tasks(tasks)[:6], "creep": sorted(creeping, key=lambda c: -c["hours_pct"])[:5],
        "recent": recent, "now": now.isoformat(timespec="seconds")}


# ------------------------------------------------------------------ tasks
@router.get("/tasks")
def list_tasks(status: str = "open", lead_id: str | None = None, user: dict[str, Any] = Depends(_user)) -> list[dict[str, Any]]:
    workflow.run()
    where, args = ("AND status = 'OPEN'" if status == "open" else "AND status != 'OPEN'" if status == "done" else ""), ()
    if lead_id:
        where, args = where + " AND lead_id = ?", (lead_id,)
    with reader() as conn:
        items = _visible_tasks(conn, user, where, args)
    return _sorted_tasks(items)[:200] if status == "open" else sorted(items, key=lambda t: t["completed_at"] or "", reverse=True)[:50]


@router.post("/tasks")
def create_task(body: TaskIn, user: dict[str, Any] = Depends(_company)) -> dict[str, Any]:
    with tx() as conn:
        lead = _lead_for(conn, body.lead_id, user)
        due = store.now() + store.hours(body.due_in_hours) if body.due_in_hours is not None else None
        task_id = store.add_task(conn, lead["id"], "manual", body.title, role=body.assignee_role, due=due,
                                 priority=body.priority, detail=body.detail, auto=False)
        return _task_out(conn, dict(conn.execute("SELECT * FROM m4_tasks WHERE id = ?", (task_id,)).fetchone()), {})


def _task_for(conn, task_id: int, user: dict[str, Any]) -> dict[str, Any]:
    task = conn.execute("SELECT * FROM m4_tasks WHERE id = ?", (task_id,)).fetchone()
    if task is None:
        raise HTTPException(404, "Task not found")
    task = dict(task)
    lead = host.get_lead(conn, task["lead_id"]) or {}
    allowed = (user["role"] == "company" and task["assignee_role"] == "company") or (
        user["role"] == "client" and task["assignee_role"] == "client" and lead.get("owner_id") == user["id"])
    if not allowed:
        raise HTTPException(404, "Task not found")
    return task


@router.post("/tasks/{task_id}/complete")
def complete_task(task_id: int, user: dict[str, Any] = Depends(_user)) -> dict[str, Any]:
    with tx() as conn:
        _task_for(conn, task_id, user)
        store.complete_task(conn, task_id, by=user["name"])
        return _task_out(conn, dict(conn.execute("SELECT * FROM m4_tasks WHERE id = ?", (task_id,)).fetchone()), {})


@router.post("/tasks/{task_id}/reopen")
def reopen_task(task_id: int, user: dict[str, Any] = Depends(_company)) -> dict[str, Any]:
    with tx() as conn:
        _task_for(conn, task_id, user)
        conn.execute("UPDATE m4_tasks SET status = 'OPEN', completed_at = NULL, completed_by = NULL, auto = 0 WHERE id = ?", (task_id,))
        return _task_out(conn, dict(conn.execute("SELECT * FROM m4_tasks WHERE id = ?", (task_id,)).fetchone()), {})


@router.post("/tasks/{task_id}/snooze")
def snooze_task(task_id: int, body: SnoozeIn, user: dict[str, Any] = Depends(_company)) -> dict[str, Any]:
    with tx() as conn:
        task = _task_for(conn, task_id, user)
        base = max(store.parse(task["due_at"]) if task["due_at"] else store.now(), store.now())
        conn.execute("UPDATE m4_tasks SET due_at = ?, escalated = 0 WHERE id = ?", (store.iso(base + store.hours(body.hours)), task_id))
        return _task_out(conn, dict(conn.execute("SELECT * FROM m4_tasks WHERE id = ?", (task_id,)).fetchone()), {})


# ------------------------------------------------------------------ notifications
@router.get("/notifications")
def notifications(unread: bool = False, limit: int = 40, user: dict[str, Any] = Depends(_user)) -> dict[str, Any]:
    workflow.run(throttle=True)
    with reader() as conn:
        base = "FROM m4_notifications WHERE user_id = ?"
        items = rows(conn.execute(f"SELECT * {base}{' AND read_at IS NULL' if unread else ''} ORDER BY id DESC LIMIT ?",
                                  (user["id"], max(1, min(limit, 100)))))
        count = conn.execute(f"SELECT COUNT(*) AS n {base} AND read_at IS NULL", (user["id"],)).fetchone()["n"]
    for item in items:
        item.pop("dedupe_key", None)
    return {"unread": count, "items": items}


@router.post("/notifications/read-all")
def read_all(user: dict[str, Any] = Depends(_user)) -> dict[str, str]:
    with tx() as conn:
        conn.execute("UPDATE m4_notifications SET read_at = ? WHERE user_id = ? AND read_at IS NULL", (store.iso(), user["id"]))
    return {"status": "ok"}


@router.post("/notifications/{notification_id}/read")
def read_one(notification_id: int, user: dict[str, Any] = Depends(_user)) -> dict[str, str]:
    with tx() as conn:
        conn.execute("UPDATE m4_notifications SET read_at = COALESCE(read_at, ?) WHERE id = ? AND user_id = ?",
                     (store.iso(), notification_id, user["id"]))
    return {"status": "ok"}


# ------------------------------------------------------------------ lead workflow
@router.get("/leads/{lead_id}/workflow")
def lead_workflow(lead_id: str, user: dict[str, Any] = Depends(_user)) -> dict[str, Any]:
    workflow.run(only=lead_id)
    with reader() as conn:
        return _workflow_view(conn, _lead_for(conn, lead_id, user), user)


@router.post("/leads/{lead_id}/stage")
def move_stage(lead_id: str, body: StageIn, user: dict[str, Any] = Depends(_company)) -> dict[str, Any]:
    if body.to not in config.STAGES:
        raise HTTPException(422, "Unknown stage")
    with tx() as conn:
        _lead_for(conn, lead_id, user)
        workflow.sync_one(conn, lead_id)
        stages.set_stage(conn, lead_id, body.to, actor=user, note=body.note, client_message=body.message_to_client or None)
        _refresh(conn, lead_id)
        return _workflow_view(conn, host.get_lead(conn, lead_id), user)


# ------------------------------------------------------------------ follow-ups
@router.get("/followups")
def list_followups(status: str = "pending", user: dict[str, Any] = Depends(_company)) -> list[dict[str, Any]]:
    workflow.run()
    where = "status IN ('SCHEDULED', 'READY')" if status == "pending" else "status IN ('SENT', 'SKIPPED')"
    with reader() as conn:
        items = rows(conn.execute(f"SELECT * FROM m4_followups WHERE {where} ORDER BY send_at LIMIT 100"))
        for item in items:
            lead = host.get_lead(conn, item["lead_id"]) or {}
            _followup_out(item)
            item["lead_title"], item["client_name"] = lead.get("project_title"), lead.get("client_name")
    return items


@router.patch("/followups/{followup_id}")
def edit_followup(followup_id: int, body: FollowupEditIn, user: dict[str, Any] = Depends(_company)) -> dict[str, Any]:
    with tx() as conn:
        return automation.edit_followup(conn, followup_id, body.subject, body.body)


@router.post("/followups/{followup_id}/send")
def send_followup(followup_id: int, user: dict[str, Any] = Depends(_company)) -> dict[str, Any]:
    with tx() as conn:
        fu = automation.get_followup(conn, followup_id)
        workflow.sync_one(conn, fu["lead_id"])
        out = automation.send_followup(conn, followup_id, user)
        automation.resolve_open(conn)
        return out


@router.post("/followups/{followup_id}/skip")
def skip_followup(followup_id: int, user: dict[str, Any] = Depends(_company)) -> dict[str, Any]:
    with tx() as conn:
        out = automation.skip_followup(conn, followup_id)
        automation.resolve_open(conn)
        return out


# ------------------------------------------------------------------ proposals
@router.get("/leads/{lead_id}/proposals")
def lead_proposals(lead_id: str, user: dict[str, Any] = Depends(_user)) -> dict[str, Any]:
    workflow.run(only=lead_id)
    with reader() as conn:
        _lead_for(conn, lead_id, user)
        state = store.get_state(conn, lead_id)
        items = proposals.list_for(conn, lead_id, client=user["role"] == "client")
    return {"stage": state["stage"] if state else None, "can_create": bool(state and state["stage"] in config.CHANGE_STAGES),
            "proposals": items}


@router.post("/leads/{lead_id}/proposals")
def create_proposal(lead_id: str, body: ProposalIn, user: dict[str, Any] = Depends(_company)) -> dict[str, Any]:
    with reader() as conn:
        lead = _lead_for(conn, lead_id, user)
    overview = proposals.prepare_overview(lead) if body.use_ai else None
    with tx() as conn:
        workflow.sync_one(conn, lead_id)
        state = store.get_state(conn, lead_id)
        if not state or state["stage"] not in config.CHANGE_STAGES:
            raise HTTPException(409, "Approve the lead before drafting a proposal.")
        sent = conn.execute("SELECT 1 FROM m4_proposals WHERE lead_id = ? AND sent_at IS NOT NULL", (lead_id,)).fetchone()
        return proposals.create_draft(conn, host.get_lead(conn, lead_id), kind="revised" if sent else "initial",
                                      overview=overview, actor=user)


@router.patch("/proposals/{proposal_id}")
def edit_proposal(proposal_id: int, body: ProposalEditIn, user: dict[str, Any] = Depends(_company)) -> dict[str, Any]:
    with tx() as conn:
        return proposals.edit(conn, proposal_id, body.body)


@router.post("/proposals/{proposal_id}/send")
def send_proposal(proposal_id: int, user: dict[str, Any] = Depends(_company)) -> dict[str, Any]:
    with tx() as conn:
        workflow.sync_one(conn, proposals.get_proposal(conn, proposal_id)["lead_id"])
        out = proposals.send(conn, proposal_id, user)
        automation.resolve_open(conn)
        return out


@router.post("/proposals/{proposal_id}/respond")
def respond_proposal(proposal_id: int, body: RespondIn, user: dict[str, Any] = Depends(_user)) -> dict[str, Any]:
    with tx() as conn:
        workflow.sync_one(conn, proposals.get_proposal(conn, proposal_id)["lead_id"])
        out = proposals.respond(conn, proposal_id, body.accept, body.comment, user)
        automation.resolve_open(conn)
        return out


# ------------------------------------------------------------------ change management
@router.get("/leads/{lead_id}/changes")
def lead_changes(lead_id: str, user: dict[str, Any] = Depends(_user)) -> dict[str, Any]:
    workflow.run(only=lead_id)
    with reader() as conn:
        return _changes_view(conn, _lead_for(conn, lead_id, user), user)


def _raise_change(lead_id: str, text: str, mode: str, source: str, user: dict[str, Any]) -> dict[str, Any]:
    with reader() as conn:
        lead = _lead_for(conn, lead_id, user)
    diff = changes.analyze(text, lead, mode=mode, use_llm=user["role"] == "company")  # Gemini runs outside the write lock
    with tx() as conn:
        workflow.sync_one(conn, lead_id)
        lead = host.get_lead(conn, lead_id)
        change = changes.create_change(conn, lead, text=text, source=source, user=user, diff=diff, mode=mode)
        automation.resolve_open(conn)
    return _change_out(change, user) if user["role"] == "company" else changes.client_view(change)


@router.post("/leads/{lead_id}/changes")
def raise_change(lead_id: str, body: ChangeIn, user: dict[str, Any] = Depends(_user)) -> dict[str, Any]:
    return _raise_change(lead_id, body.text, body.mode, "company" if user["role"] == "company" else "client", user)


def _document_change(lead_id: str, uploads: list[tuple[str, bytes]], notes: str, user: dict[str, Any]) -> dict[str, Any]:
    texts = [f"--- {name} ---\n{host.get().extract_text(name, data)}" for name, data in uploads]
    if notes.strip():
        texts.append(notes)
    text = "\n\n".join(texts).strip()[:20000]
    if len(text) < 10:
        raise HTTPException(400, "Upload a document with readable text or add notes.")
    return _raise_change(lead_id, text, "document", "document" if user["role"] == "company" else "client_document", user)


@router.post("/leads/{lead_id}/changes/from-document")
async def change_from_document(lead_id: str, notes: str = Form(default="", max_length=5000),
                               files: list[UploadFile] = File(default=[]), user: dict[str, Any] = Depends(_user)) -> dict[str, Any]:
    uploads = []
    for upload in files:
        data = await upload.read()
        if len(data) > MAX_FILE_BYTES:
            raise HTTPException(400, f"{upload.filename} is larger than 5 MB.")
        if data:
            uploads.append((upload.filename or "document", data))
    return await run_in_threadpool(_document_change, lead_id, uploads, notes, user)


@router.post("/changes/{change_id}/confirm")
def confirm_change(change_id: str, user: dict[str, Any] = Depends(_company)) -> dict[str, Any]:
    with reader() as conn:
        change, lead = _change_for(conn, change_id, user)
    refined = changes.analyze(change["text"], lead) if llm.enabled() and change["source"] != "company" else None
    with tx() as conn:
        out = changes.confirm(conn, change_id, user, diff=refined if refined and not refined.is_empty() else None)
        automation.resolve_open(conn)
    return _change_out(out, user)


@router.post("/changes/{change_id}/dismiss")
def dismiss_change(change_id: str, body: ReasonIn, user: dict[str, Any] = Depends(_company)) -> dict[str, Any]:
    with tx() as conn:
        out = changes.dismiss(conn, change_id, body.reason, user)
        automation.resolve_open(conn)
    return _change_out(out, user)


@router.post("/changes/{change_id}/revise")
def revise_change(change_id: str, body: ReviseIn, user: dict[str, Any] = Depends(_company)) -> dict[str, Any]:
    with tx() as conn:
        return _change_out(changes.revise(conn, change_id, body.diff, user), user)


@router.post("/changes/{change_id}/decision")
def decide_change(change_id: str, body: DecisionIn, user: dict[str, Any] = Depends(_company)) -> dict[str, Any]:
    with tx() as conn:
        out = changes.decide(conn, change_id, body.decision, body.comment, user)
        automation.resolve_open(conn)
    return _change_out(out, user)


@router.post("/changes/{change_id}/client-response")
def client_response(change_id: str, body: RespondIn, user: dict[str, Any] = Depends(_user)) -> dict[str, Any]:
    with tx() as conn:
        _change_for(conn, change_id, user)
        out = changes.client_respond(conn, change_id, body.accept, body.comment, user)
        automation.resolve_open(conn)
    return _change_out(out, user) if user["role"] == "company" else changes.client_view(out)


@router.post("/changes/{change_id}/withdraw")
def withdraw_change(change_id: str, user: dict[str, Any] = Depends(_user)) -> dict[str, Any]:
    with tx() as conn:
        _change_for(conn, change_id, user)
        out = changes.withdraw(conn, change_id, user)
        automation.resolve_open(conn)
    return _change_out(out, user) if user["role"] == "company" else changes.client_view(out)


@router.get("/changes/{change_id}/document")
def change_document(change_id: str, user: dict[str, Any] = Depends(_user)) -> dict[str, str]:
    with reader() as conn:
        change, lead = _change_for(conn, change_id, user)
    if user["role"] == "client" and not changes.visible_to_client(change):
        raise HTTPException(404, "Change request not found")
    return {"markdown": changes.document_markdown(lead, change)}


# ------------------------------------------------------------------ automation, outbox and rules
@router.get("/rules")
def list_rules(user: dict[str, Any] = Depends(_company)) -> list[dict[str, Any]]:
    with reader() as conn:
        return store.all_rules(conn)


@router.patch("/rules/{rule_id}")
def update_rule(rule_id: str, body: RuleIn, user: dict[str, Any] = Depends(_company)) -> dict[str, Any]:
    if rule_id not in config.RULES_BY_ID:
        raise HTTPException(404, "Rule not found")
    with tx() as conn:
        try:
            return store.set_rule(conn, rule_id, body.enabled, body.params)
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc


@router.get("/outbox")
def outbox(limit: int = 40, user: dict[str, Any] = Depends(_company)) -> list[dict[str, Any]]:
    with reader() as conn:
        items = rows(conn.execute("SELECT * FROM m4_outbox ORDER BY id DESC LIMIT ?", (max(1, min(limit, 100)),)))
    for item in items:
        item.pop("dedupe_key", None)
    return items


@router.post("/automation/tick")
def run_tick(authorization: str | None = Header(default=None), x_m4_tick_key: str | None = Header(default=None)) -> dict[str, Any]:
    """Time-based rules. Call it from an external cron (header X-M4-Tick-Key = M4_TICK_KEY) or as a company user."""
    secret = os.getenv("M4_TICK_KEY", "")
    if not (secret and x_m4_tick_key and hmac.compare_digest(secret, x_m4_tick_key)):
        if host.get().current_user(authorization)["role"] != "company":
            raise HTTPException(403, "Company access only.")
    return automation.tick()


# ------------------------------------------------------------------ demo controls (M4_DEMO_MODE=1 only)
@router.post("/demo/seed")
def seed(user: dict[str, Any] = Depends(_demo)) -> dict[str, Any]:
    return demo_seed.seed()


@router.post("/demo/time-travel")
def time_travel(body: ClockIn, user: dict[str, Any] = Depends(_demo)) -> dict[str, Any]:
    offset = store.shift_clock(body.days)
    return {"clock_offset_days": offset, "tick": automation.tick()}


@router.post("/demo/reset-clock")
def reset_clock(user: dict[str, Any] = Depends(_demo)) -> dict[str, Any]:
    return {"clock_offset_days": store.shift_clock(None)}
