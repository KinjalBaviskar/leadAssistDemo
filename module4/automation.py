"""Automation engine: event rules, task resolution, follow-ups, SLA escalation, outbox delivery and the scheduler."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import smtplib
import threading
import time
import urllib.request
from collections import Counter
from datetime import datetime
from email.message import EmailMessage
from typing import Any

from fastapi import HTTPException

from . import changes, config, db, host, stages, store
from .db import one, rows

log = logging.getLogger("module4.automation")


def _first_name(lead: dict[str, Any]) -> str:
    return (lead.get("submitted_by") or lead.get("client_name") or "there").split()[0]


def comment_key(lead_id: str, comment: dict[str, Any]) -> str:
    return f"{lead_id}:{comment['at']}:{hashlib.sha1(comment.get('text', '').encode()).hexdigest()[:8]}"


# ------------------------------------------------------------------ event rules
def clarification_text(lead: dict[str, Any], questions: list[str]) -> str:
    numbered = "\n".join(f"{i}. {q}" for i, q in enumerate(questions, 1))
    return (f"Hi {_first_name(lead)},\n\nThanks for sharing the requirements for \"{lead['project_title']}\". To finalise "
            f"the estimate we need a few details:\n\n{numbered}\n\nReply here and we will update the estimate straight away.")


def on_lead_created(conn, lead: dict[str, Any], created: datetime) -> None:
    lid, title = lead["id"], lead["project_title"]
    rec, est = lead.get("recommendation") or {}, lead.get("estimate") or {}
    rule = store.rule(conn, "lead_received")
    if rule["enabled"]:
        store.add_task(conn, lid, "review_lead", f"Review lead: {title}", priority="HIGH" if (rec.get("score") or 0) >= 70 else "NORMAL",
                       due=created + store.hours(rule["params"]["sla_hours"]), rule_id="lead_received", key=f"review:{lid}",
                       detail=f"{lead['client_name']} - est. INR {est.get('cost', 0):,} - AI: "
                              f"{str(rec.get('category', 'n/a')).replace('_', ' ').title()} ({rec.get('score', '-')})")
        store.notify(conn, store.company_ids(conn), lid, "new_lead", f"New lead: {title}",
                     f"{lead['client_name']} - est. INR {est.get('cost', 0):,}", tab="overview", key=f"lead:{lid}:new")
    clar = store.rule(conn, "clarification")
    questions = (lead["extraction"].get("follow_up_questions") or [])[:6]
    if clar["enabled"] and questions:
        create_followup(conn, lead, "clarification", subject=f"Questions about {title}", body=clarification_text(lead, questions),
                        send_at=created + store.hours(clar["params"]["delay_hours"]), rule_id="clarification",
                        auto_send=clar["params"]["auto_send"], key=f"clar:{lid}")


def on_lead_approved(conn, lead: dict[str, Any], *, silent: bool = False) -> None:
    changes.ensure_baseline(conn, lead, source="approval")
    rule = store.rule(conn, "lead_approved")
    if not rule["enabled"]:
        return
    from . import proposals
    if not one(conn.execute("SELECT 1 AS x FROM m4_proposals WHERE lead_id = ?", (lead["id"],))):
        draft = proposals.create_draft(conn, lead, kind="initial")
        store.add_task(conn, lead["id"], "send_proposal", f"Review and send the proposal: {lead['project_title']}",
                       due=store.now() + store.hours(rule["params"]["sla_hours"]), ref_id=str(draft["id"]),
                       rule_id="lead_approved", key=f"sendprop:{draft['id']}")
    if not silent:
        store.notify(conn, store.client_ids(lead), lead["id"], "lead_approved", f"{lead['project_title']} was approved",
                     "We are preparing your proposal.", tab="overview", key=f"lead:{lead['id']}:approved:{store.iso()}")


def on_lead_closed(conn, lead: dict[str, Any]) -> None:
    conn.execute("UPDATE m4_tasks SET status = 'CANCELLED', completed_at = ? WHERE lead_id = ? AND status = 'OPEN' AND auto = 1",
                 (store.iso(), lead["id"]))
    conn.execute("UPDATE m4_followups SET status = 'SKIPPED' WHERE lead_id = ? AND status IN ('SCHEDULED', 'READY')", (lead["id"],))
    store.notify(conn, store.client_ids(lead), lead["id"], "lead_closed", f"{lead['project_title']} was not taken forward",
                 "See the discussion for details.", tab="discussion", key=f"lead:{lead['id']}:closed:{store.iso()}")


def on_stage_change(conn, lead: dict[str, Any], frm: str, to: str, actor: dict[str, Any] | None) -> None:
    lid, title = lead["id"], lead["project_title"]
    if to == "APPROVED" and frm in ("NEW", "UNDER_REVIEW", "CLOSED_LOST"):
        on_lead_approved(conn, lead)
    elif to == "CLOSED_LOST":
        on_lead_closed(conn, lead)
    elif to == "UNDER_REVIEW":
        rule = store.rule(conn, "lead_received")
        if rule["enabled"]:
            store.add_task(conn, lid, "review_lead", f"Review lead: {title}", due=store.now() + store.hours(rule["params"]["sla_hours"]),
                           rule_id="lead_received", key=f"review:{lid}:{store.iso()}")
    elif to == "CLIENT_ACCEPTED":
        store.add_task(conn, lid, "kickoff", f"Kick off delivery: {title}", due=store.now() + store.days(2), key=f"kickoff:{lid}")
    elif to == "COMPLETED":
        store.notify(conn, store.client_ids(lead), lid, "completed", f"{title} is complete", "Thank you for working with us.",
                     tab="overview", key=f"lead:{lid}:completed")


stages.LISTENERS.append(on_stage_change)


def on_comment(conn, lead: dict[str, Any], comment: dict[str, Any], index: int) -> None:
    lid, role, text = lead["id"], comment.get("role"), comment.get("text", "")
    at, key = store.parse(comment["at"]), comment_key(lead["id"], comment)
    store.log_event(conn, lid, f"comment.{role}", f"{comment['author']}: {text[:140]}", actor=comment["author"], role=role,
                    visibility="client", at=at, key=f"comment:{key}")
    if role == "client":
        rule = store.rule(conn, "client_reply")
        if rule["enabled"]:
            store.add_task(conn, lid, "reply_client", f"Reply to {lead['client_name']}: {lead['project_title']}", detail=text[:200],
                           due=at + store.hours(rule["params"]["sla_hours"]), ref_id=str(index), rule_id="client_reply",
                           key=f"reply:{key}")
        store.notify(conn, store.company_ids(conn), lid, "client_message", f"New message from {lead['client_name']}", text[:140],
                     tab="discussion", key=f"msg:{key}")
        try:
            changes.detect_from_message(conn, lead, comment)
        except HTTPException as exc:
            log.info("Change detection skipped for %s: %s", lid, exc.detail)
    elif role == "company" and not text.startswith(("Approved", "Not taken forward")):
        store.notify(conn, store.client_ids(lead), lid, "company_message", f"New message about {lead['project_title']}", text[:140],
                     tab="discussion", key=f"msg:{key}")


# ------------------------------------------------------------------ task resolution
def _resolved(conn, lead: dict[str, Any], state: dict[str, Any], task: dict[str, Any]) -> bool:
    kind, stage = task["kind"], state["stage"]
    comments = lead.get("comments", [])
    change = changes.get_change(conn, task["ref_id"]) if kind in (
        "triage_change", "approve_change", "client_change_response", "offline_client_acceptance", "chase_client") and task["ref_id"] else None
    if kind == "review_lead":
        return stage not in ("NEW", "UNDER_REVIEW")
    if kind == "send_proposal":
        proposal = one(conn.execute("SELECT status FROM m4_proposals WHERE id = ?", (task["ref_id"],))) if task["ref_id"] else None
        return stage == "CLOSED_LOST" or (proposal is not None and proposal["status"] != "DRAFT")
    if kind in ("reply_client", "clarify_answer"):
        later, after = ("company" if kind == "reply_client" else "client"), int(task["ref_id"] or -1)
        return any(i > after and c["role"] == later for i, c in enumerate(comments))
    if kind == "triage_change":
        return change is not None and change["status"] != "DETECTED"
    if kind == "approve_change":
        return change is not None and change["status"] != "IN_REVIEW"
    if kind in ("client_change_response", "offline_client_acceptance", "chase_client"):
        return change is not None and change["status"] != "AWAITING_CLIENT"
    if kind == "proposal_call":
        return stage in ("CLIENT_ACCEPTED", "IN_DELIVERY", "COMPLETED", "CLOSED_LOST")
    if kind == "approve_followup":
        fu = one(conn.execute("SELECT status FROM m4_followups WHERE id = ?", (task["ref_id"],)))
        return fu is None or fu["status"] not in ("SCHEDULED", "READY")
    if kind == "kickoff":
        return stage in ("IN_DELIVERY", "COMPLETED", "CLOSED_LOST")
    if kind == "stale_lead":
        last = store.last_activity(conn, lead["id"])
        return last is not None and last > store.parse(task["created_at"])
    return False


def resolve_tasks(conn, lead: dict[str, Any]) -> int:
    state = store.get_state(conn, lead["id"])
    if not state:
        return 0
    done = 0
    for task in rows(conn.execute("SELECT * FROM m4_tasks WHERE lead_id = ? AND status = 'OPEN' AND auto = 1", (lead["id"],))):
        try:
            if _resolved(conn, lead, state, task) and store.complete_task(conn, task["id"]):
                done += 1
        except HTTPException:
            store.complete_task(conn, task["id"])  # the referenced record is gone
    return done


def resolve_open(conn) -> int:
    done = 0
    for row in rows(conn.execute("SELECT DISTINCT lead_id FROM m4_tasks WHERE status = 'OPEN' AND auto = 1")):
        lead = host.get_lead(conn, row["lead_id"])
        if lead:
            done += resolve_tasks(conn, lead)
    return done


# ------------------------------------------------------------------ follow-ups
def create_followup(conn, lead: dict[str, Any], kind: str, *, subject: str, body: str, send_at: datetime, rule_id: str | None,
                    auto_send: bool, key: str, ref_id: str | None = None) -> int | None:
    cur = conn.execute(
        "INSERT OR IGNORE INTO m4_followups (lead_id, kind, subject, body, status, send_at, created_at, rule_id, auto_send, "
        "ref_id, dedupe_key) VALUES (?,?,?,?,'SCHEDULED',?,?,?,?,?,?)",
        (lead["id"], kind, subject, body, store.iso(send_at), store.iso(), rule_id, int(auto_send), ref_id, key))
    if not cur.rowcount:
        return None
    store.log_event(conn, lead["id"], "followup.scheduled", f"Follow-up scheduled for {send_at:%d %b %H:%M}: {subject}",
                    data={"followup_id": cur.lastrowid})
    return cur.lastrowid


def get_followup(conn, followup_id: int) -> dict[str, Any]:
    found = one(conn.execute("SELECT * FROM m4_followups WHERE id = ?", (followup_id,)))
    if not found:
        raise HTTPException(404, "Follow-up not found")
    return found


def edit_followup(conn, followup_id: int, subject: str | None, body: str | None) -> dict[str, Any]:
    fu = get_followup(conn, followup_id)
    if fu["status"] not in ("SCHEDULED", "READY"):
        raise HTTPException(409, "Only pending follow-ups can be edited.")
    conn.execute("UPDATE m4_followups SET subject = ?, body = ? WHERE id = ?", (subject or fu["subject"], body or fu["body"], followup_id))
    return get_followup(conn, followup_id)


def skip_followup(conn, followup_id: int) -> dict[str, Any]:
    fu = get_followup(conn, followup_id)
    if fu["status"] not in ("SCHEDULED", "READY"):
        raise HTTPException(409, "This follow-up is already closed.")
    conn.execute("UPDATE m4_followups SET status = 'SKIPPED' WHERE id = ?", (followup_id,))
    return get_followup(conn, followup_id)


def send_followup(conn, followup_id: int, actor: dict[str, Any] | None) -> dict[str, Any]:
    fu = get_followup(conn, followup_id)
    if fu["status"] not in ("SCHEDULED", "READY"):
        raise HTTPException(409, "This follow-up was already sent or skipped.")
    lead = host.get_lead(conn, fu["lead_id"])
    author = actor["name"] if actor else "LeadAssist"
    stages.post_comment(conn, lead, author, "company", fu["body"])
    conn.execute("UPDATE m4_followups SET status = 'SENT', sent_at = ?, sent_by = ? WHERE id = ?", (store.iso(), author, followup_id))
    store.log_event(conn, lead["id"], "followup.sent", f"Follow-up sent: {fu['subject']}", actor=author, role="company",
                    visibility="client", data={"followup_id": followup_id})
    store.notify(conn, store.client_ids(lead), lead["id"], "followup", fu["subject"], fu["body"][:200], tab="discussion",
                 key=f"fu:{followup_id}", email=True)
    if fu["kind"] == "clarification" and lead.get("owner_id"):
        store.add_task(conn, lead["id"], "clarify_answer", f"Answer our questions about {lead['project_title']}", role="client",
                       due=store.now() + store.days(2), ref_id=str(len(lead["comments"]) - 1), rule_id="clarification",
                       key=f"clarify:{lead['id']}")
    return get_followup(conn, followup_id)


def schedule_proposal_followups(conn, lead: dict[str, Any], proposal: dict[str, Any]) -> None:
    rule = store.rule(conn, "proposal_followup")
    if not rule["enabled"]:
        return
    sent = store.parse(proposal.get("sent_at"))
    est, params = lead["estimate"], rule["params"]
    body = (f"Hi {_first_name(lead)},\n\nJust checking in on the proposal for \"{lead['project_title']}\" shared on "
            f"{sent:%d %b}. Happy to walk you through the scope, the INR {est['cost']:,} estimate and the "
            f"{est['duration_days']}-day timeline. Any questions?")
    create_followup(conn, lead, "proposal_nudge", subject=f"Checking in on {lead['project_title']}", body=body,
                    send_at=sent + store.days(params["nudge_days"]), rule_id="proposal_followup",
                    auto_send=params["auto_send"], key=f"nudge:{proposal['id']}")
    store.add_task(conn, lead["id"], "proposal_call", f"Call the client about the proposal: {lead['project_title']}",
                   due=sent + store.days(params["escalate_days"]), rule_id="proposal_followup", ref_id=str(proposal["id"]),
                   key=f"call:{proposal['id']}", detail="No response yet - escalate with a phone call.")


# ------------------------------------------------------------------ time-based rules
RELEVANT = {"clarification": lambda stage: stage in ("NEW", "UNDER_REVIEW"), "proposal_nudge": lambda stage: stage == "PROPOSAL_SENT"}


def _due_followups(conn, now: datetime, summary: Counter) -> None:
    for fu in rows(conn.execute("SELECT * FROM m4_followups WHERE status = 'SCHEDULED' AND send_at <= ? ORDER BY send_at",
                                (store.iso(now),))):
        state, lead = store.get_state(conn, fu["lead_id"]), host.get_lead(conn, fu["lead_id"])
        if not state or not lead:
            continue
        if not RELEVANT.get(fu["kind"], lambda stage: stage != "CLOSED_LOST")(state["stage"]):
            conn.execute("UPDATE m4_followups SET status = 'SKIPPED' WHERE id = ?", (fu["id"],))
            summary["followups_skipped"] += 1
        elif fu["auto_send"]:
            send_followup(conn, fu["id"], None)
            summary["followups_sent"] += 1
        else:
            conn.execute("UPDATE m4_followups SET status = 'READY' WHERE id = ?", (fu["id"],))
            store.add_task(conn, fu["lead_id"], "approve_followup", f"Approve follow-up: {fu['subject']}", due=now + store.hours(4),
                           ref_id=str(fu["id"]), rule_id=fu["rule_id"], key=f"fu:{fu['id']}", detail=fu["body"][:200])
            store.notify(conn, store.company_ids(conn), fu["lead_id"], "followup_ready", f"Follow-up ready: {fu['subject']}",
                         "Review and send it from the Workflow tab.", tab="m4_workflow", key=f"fu:{fu['id']}:ready")
            summary["followups_ready"] += 1


def _stale_leads(conn, now: datetime, summary: Counter) -> None:
    rule = store.rule(conn, "stale_lead")
    if not rule["enabled"]:
        return
    limit = max(1, rule["params"]["days"])
    for state in rows(conn.execute("SELECT * FROM m4_state WHERE stage IN ('UNDER_REVIEW', 'APPROVED', 'PROPOSAL_SENT')")):
        last = store.last_activity(conn, state["lead_id"]) or store.parse(state["first_seen_at"])
        idle = (now - last).days
        lead = host.get_lead(conn, state["lead_id"]) if idle >= limit else None
        if lead and store.add_task(conn, lead["id"], "stale_lead", f"No activity for {idle} days: {lead['project_title']}",
                                   priority="HIGH", due=now, rule_id="stale_lead", key=f"stale:{lead['id']}:{idle // limit}"):
            summary["stale_leads"] += 1


def _task_alerts(conn, now: datetime, summary: Counter) -> None:
    rule = store.rule(conn, "sla_escalation")
    for task in rows(conn.execute("SELECT * FROM m4_tasks WHERE status = 'OPEN' AND due_at IS NOT NULL")):
        lead = host.get_lead(conn, task["lead_id"])
        if not lead:
            continue
        due = store.parse(task["due_at"])
        who = store.company_ids(conn) if task["assignee_role"] == "company" else store.client_ids(lead)
        if now < due:
            if due - now <= store.hours(4):
                summary["due_soon"] += store.notify(conn, who, lead["id"], "task_due_soon", f"Due soon: {task['title']}",
                                                    lead["project_title"], tab="m4_workflow", key=f"soon:{task['id']}")
        elif rule["enabled"] and not task["escalated"] and now - due >= store.hours(rule["params"]["grace_hours"]):
            conn.execute("UPDATE m4_tasks SET escalated = 1, priority = 'URGENT' WHERE id = ?", (task["id"],))
            store.notify(conn, store.company_ids(conn), lead["id"], "escalation", f"Overdue: {task['title']}",
                         f"{lead['project_title']} - was due {due:%d %b %H:%M}", tab="m4_workflow", key=f"esc:{task['id']}", email=True)
            store.log_event(conn, lead["id"], "task.escalated", f"Escalated: {task['title']}", data={"task_id": task["id"]})
            summary["escalations"] += 1


def _chase_clients(conn, now: datetime, summary: Counter) -> None:
    params = store.rule(conn, "change_approval")["params"]
    wait = max(1, params["client_sla_days"])
    for change in rows(conn.execute("SELECT id, lead_id, decided_at FROM m4_changes WHERE status = 'AWAITING_CLIENT' "
                                    "AND decided_at IS NOT NULL")):
        waited = (now - store.parse(change["decided_at"])).days
        lead = host.get_lead(conn, change["lead_id"]) if waited >= wait else None
        if lead and store.add_task(conn, lead["id"], "chase_client", f"Chase the client on a pending change: {lead['project_title']}",
                                   priority="HIGH", due=now, ref_id=change["id"], rule_id="change_approval",
                                   key=f"chase:{change['id']}:{waited // wait}"):
            store.notify(conn, store.client_ids(lead), lead["id"], "change_reminder",
                         f"Reminder: a change to {lead['project_title']} needs your decision", "Open the Changes tab to respond.",
                         tab="m4_changes", key=f"nudge:{change['id']}:{waited // wait}", email=True)
            summary["chases"] += 1


def tick() -> dict[str, int]:
    """Run every time-based rule once; idempotent, so cron, the scheduler thread and manual calls can overlap."""
    from . import workflow
    summary: Counter = Counter()
    with db.tx() as conn:
        workflow.sync_all(conn)
        now = store.now()
        for step in (_due_followups, _stale_leads, _task_alerts, _chase_clients):
            step(conn, now, summary)
        summary["tasks_resolved"] = resolve_open(conn)
    summary["messages_dispatched"] = dispatch_outbox()
    return dict(summary)


# ------------------------------------------------------------------ outbox delivery (email / webhook; simulated when unconfigured)
def _line(value: str) -> str:
    return " ".join((value or "").split())[:200]


def _smtp(message: dict[str, Any]) -> None:
    mail = EmailMessage()
    mail["Subject"], mail["To"] = _line(message["subject"]), _line(message["recipient"])
    mail["From"] = os.getenv("SMTP_FROM", "leadassist@localhost")
    mail.set_content(message["body"] or message["subject"])
    with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.getenv("SMTP_PORT", "587")), timeout=10) as server:
        if os.getenv("SMTP_STARTTLS", "1") != "0":
            server.starttls()
        if os.getenv("SMTP_USER"):
            server.login(os.environ["SMTP_USER"], os.getenv("SMTP_PASSWORD", ""))
        server.send_message(mail)


def _webhook(url: str, message: dict[str, Any]) -> None:
    if not url.lower().startswith(("https://", "http://")):
        raise ValueError("M4_WEBHOOK_URL must be an http(s) URL")
    payload = json.dumps({"text": f"{message['subject']}\n{message['body'] or ''}"}).encode()
    request = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    urllib.request.urlopen(request, timeout=10).close()  # noqa: S310 - URL comes from trusted server configuration


def _deliver(message: dict[str, Any]) -> tuple[str, str | None]:
    sent, errors = False, []
    if os.getenv("SMTP_HOST") and message["recipient"]:
        try:
            _smtp(message)
            sent = True
        except Exception as exc:  # noqa: BLE001
            errors.append(f"smtp: {exc}")
    if os.getenv("M4_WEBHOOK_URL"):
        try:
            _webhook(os.environ["M4_WEBHOOK_URL"], message)
            sent = True
        except Exception as exc:  # noqa: BLE001
            errors.append(f"webhook: {exc}")
    if sent:
        return "SENT", None
    return ("FAILED", "; ".join(errors)[:300]) if errors else ("SIMULATED", None)


def dispatch_outbox() -> int:
    with db.reader() as conn:
        queued = rows(conn.execute("SELECT * FROM m4_outbox WHERE status = 'QUEUED' ORDER BY id LIMIT 50"))
    for message in queued:
        status, error = _deliver(message)  # network I/O stays outside the write transaction
        with db.tx() as conn:
            conn.execute("UPDATE m4_outbox SET status = ?, sent_at = ?, error = ? WHERE id = ?",
                         (status, store.iso(), error, message["id"]))
    return len(queued)


# ------------------------------------------------------------------ background scheduler (always-on hosting)
_thread: threading.Thread | None = None


def _loop(seconds: int) -> None:
    while True:
        time.sleep(seconds)
        try:
            tick()
        except Exception:  # noqa: BLE001
            log.exception("Module 4 scheduled tick failed")


def start_scheduler() -> None:
    global _thread
    seconds = config.tick_seconds()
    if seconds > 0 and not (_thread and _thread.is_alive()):
        _thread = threading.Thread(target=_loop, args=(seconds,), name="module4-tick", daemon=True)
        _thread.start()
