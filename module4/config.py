"""Module 4 constants: lifecycle, severity bands, impact assumptions and default automation rules."""
from __future__ import annotations

import os

STAGES = ["NEW", "UNDER_REVIEW", "APPROVED", "PROPOSAL_SENT", "CLIENT_ACCEPTED", "IN_DELIVERY", "COMPLETED", "CLOSED_LOST"]
STAGE_LABEL = {"NEW": "New", "UNDER_REVIEW": "Under review", "APPROVED": "Approved", "PROPOSAL_SENT": "Proposal sent",
               "CLIENT_ACCEPTED": "Client accepted", "IN_DELIVERY": "In delivery", "COMPLETED": "Completed",
               "CLOSED_LOST": "Closed"}
CLIENT_STAGE_LABEL = {**STAGE_LABEL, "NEW": "Received", "UNDER_REVIEW": "In review", "PROPOSAL_SENT": "Proposal ready",
                      "CLIENT_ACCEPTED": "Accepted"}
TRANSITIONS = {
    "NEW": ["UNDER_REVIEW", "CLOSED_LOST"],
    "UNDER_REVIEW": ["APPROVED", "CLOSED_LOST"],
    "APPROVED": ["PROPOSAL_SENT", "UNDER_REVIEW", "CLOSED_LOST"],
    "PROPOSAL_SENT": ["CLIENT_ACCEPTED", "APPROVED", "CLOSED_LOST"],
    "CLIENT_ACCEPTED": ["IN_DELIVERY", "CLOSED_LOST"],
    "IN_DELIVERY": ["COMPLETED", "CLOSED_LOST"],
    "COMPLETED": [],
    "CLOSED_LOST": ["UNDER_REVIEW"],
}
NEXT_ACTION = {
    "NEW": "Triage the new lead",
    "UNDER_REVIEW": "Review the AI analysis and approve or reject the lead",
    "APPROVED": "Review and send the proposal",
    "PROPOSAL_SENT": "Waiting for the client's decision on the proposal",
    "CLIENT_ACCEPTED": "Kick off delivery",
    "IN_DELIVERY": "Deliver and track changes against the baseline",
    "COMPLETED": "Project completed",
    "CLOSED_LOST": "Closed - reopen to continue",
}
# Stages from which scope changes are tracked against a baseline.
CHANGE_STAGES = ("APPROVED", "PROPOSAL_SENT", "CLIENT_ACCEPTED", "IN_DELIVERY")

# Host lead.status mirrored for each stage (every stage not listed is APPROVED).
HOST_STATUS = {"NEW": "PENDING_REVIEW", "UNDER_REVIEW": "PENDING_REVIEW", "CLOSED_LOST": "REJECTED"}

SEVERITY_ORDER = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]
SEVERITY_BANDS = [(0.50, "CRITICAL"), (0.25, "HIGH"), (0.10, "MEDIUM")]

REMOVAL_RECOVERY = 0.7  # share of the effort recovered when scope is removed; the rest is sunk work
REWORK_COMPLEXITY = {"high": "medium", "medium": "low", "low": "low"}  # rework costs about half the feature effort
PROJECT_BUFFER = 1.15  # same schedule buffer the host's feasibility() applies

OPEN_CHANGE_STATUSES = ("DETECTED", "IN_REVIEW", "AWAITING_CLIENT")

RULES: list[dict] = [
    {"id": "lead_received", "name": "New lead intake", "kind": "Event",
     "description": "Creates a review task with an SLA and alerts the company team when a lead arrives.",
     "params": {"sla_hours": 24}},
    {"id": "clarification", "name": "Clarification request", "kind": "Event",
     "description": "Drafts a message with the open questions found in the requirements.",
     "params": {"delay_hours": 2, "auto_send": False}},
    {"id": "lead_approved", "name": "Approval hand-off", "kind": "Event",
     "description": "Freezes the scope baseline, drafts the proposal and tasks the team to send it.",
     "params": {"sla_hours": 24}},
    {"id": "proposal_followup", "name": "Proposal follow-ups", "kind": "Time",
     "description": "Schedules a nudge and an escalation after a proposal is sent.",
     "params": {"nudge_days": 3, "escalate_days": 7, "auto_send": False}},
    {"id": "client_reply", "name": "Client reply SLA", "kind": "Event",
     "description": "Creates a reply task when the client writes in the discussion.",
     "params": {"sla_hours": 8}},
    {"id": "change_detection", "name": "Change detection", "kind": "Event",
     "description": "Flags client messages that look like scope changes once a baseline exists.",
     "params": {"min_confidence": 0.5}},
    {"id": "change_approval", "name": "Change approval routing", "kind": "Event",
     "description": "Routes major changes to a second approver and asks the client to accept cost and time impact.",
     "params": {"approver_sla_hours": 24, "client_sla_days": 2, "creep_threshold": 0.25}},
    {"id": "stale_lead", "name": "Stale lead check", "kind": "Time",
     "description": "Raises a task when an active lead has no activity.",
     "params": {"days": 7}},
    {"id": "sla_escalation", "name": "SLA escalation", "kind": "Time",
     "description": "Escalates tasks that stay overdue past a grace period.",
     "params": {"grace_hours": 4}},
]
RULES_BY_ID = {r["id"]: r for r in RULES}


def _flag(name: str, default: bool) -> bool:
    value = os.getenv(name)
    return default if value is None else value.strip().lower() in {"1", "true", "yes", "on"}


def demo_mode() -> bool:
    return _flag("M4_DEMO_MODE", False)


def four_eyes() -> bool:
    return _flag("M4_FOUR_EYES", True)


def llm_enabled() -> bool:
    return bool(os.getenv("GEMINI_API_KEY", "").strip()) and os.getenv("M4_LLM", "auto").strip().lower() != "off"


def tick_seconds() -> int:
    try:
        return max(0, int(os.getenv("M4_TICK_SECONDS", "60")))
    except ValueError:
        return 60


def severity_for(ratio: float) -> str:
    for limit, name in SEVERITY_BANDS:
        if ratio >= limit:
            return name
    return "LOW"


def severity_max(a: str, b: str) -> str:
    return a if SEVERITY_ORDER.index(a) >= SEVERITY_ORDER.index(b) else b
