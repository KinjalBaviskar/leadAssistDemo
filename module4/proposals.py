"""Proposal versions: template draft (Gemini only writes the overview), send, client response and post-change revisions."""
from __future__ import annotations

import hashlib
import math
from datetime import date, timedelta
from typing import Any

from fastapi import HTTPException

from . import changes, config, host, llm, stages, store
from .db import jl, one, rows

CLIENT_VISIBLE = ("SENT", "ACCEPTED", "DECLINED", "SUPERSEDED")


def phash(text: str | None) -> str:
    return hashlib.sha1(text.encode()).hexdigest()[:12] if text else ""


def prepare_overview(lead: dict[str, Any]) -> str:
    """Gemini overview when available; otherwise the stored summary. Call outside a transaction (network)."""
    x = lead["extraction"]
    return llm.overview(lead["project_title"], x.get("summary", ""), [f["name"] for f in x.get("features", [])]) \
        or x.get("summary") or f"{lead['project_title']} for {lead['client_name']}."


def build_markdown(conn, lead: dict[str, Any], *, version: int, kind: str, company: str = "Our team",
                   overview: str | None = None) -> str:
    x, e = lead["extraction"], lead["estimate"]
    base = changes.current_baseline(conn, lead["id"])
    start = date.fromisoformat((base["created_at"] if base else store.iso())[:10])
    delivery = start + timedelta(days=math.ceil(e["duration_days"] * config.PROJECT_BUFFER))
    scope = [f"| {i} | {f['name']} | {(f.get('complexity') or 'medium').title()} |" for i, f in enumerate(x["features"], 1)]
    lines = [f"# Project Proposal: {lead['project_title']}",
             f"_Prepared for {lead['client_name']} by {company} - version {version} - {store.now():%d %b %Y}_", "",
             "## Overview", overview or x.get("summary") or lead["project_title"], "", "## Scope of work", "",
             "| # | Feature | Complexity |", "|---|---|---|", *scope, ""]
    if x.get("integrations"):
        lines += [f"**Integrations:** {', '.join(x['integrations'])}", ""]
    if x.get("technologies"):
        lines += [f"**Technology:** {', '.join(x['technologies'])}", ""]
    if kind == "revised":
        previous = one(conn.execute("SELECT baseline_version FROM m4_proposals WHERE lead_id = ? AND sent_at IS NOT NULL "
                                    "ORDER BY version DESC LIMIT 1", (lead["id"],)))
        since = previous["baseline_version"] if previous and previous["baseline_version"] else 1
        applied = rows(conn.execute("SELECT id, impact, diff FROM m4_changes WHERE lead_id = ? AND status = 'APPROVED' "
                                    "AND applied_version > ? ORDER BY applied_version", (lead["id"], since)))
        if applied:
            lines += ["## Changes since the previous version"]
            for c in applied:
                impact, diff = jl(c["impact"], {}), jl(c["diff"], {})
                lines.append(f"- Change {c['id']}: {diff.get('summary', '')} ({impact['delta']['cost']:+,} INR, "
                             f"{impact['delta']['duration_days']:+d} days)")
            lines.append("")
    lines += ["## Deliverables", "- Working software covering the scope above, deployed to the agreed environment",
              "- Source code and technical documentation", "- User acceptance testing support and handover", "",
              "## Timeline", f"Estimated duration is {e['duration_days']} calendar days with a team of {e['team_size']}. "
              f"Projected delivery: {delivery:%d %b %Y} (assuming a start on {start:%d %b %Y}).", "",
              "## Estimated effort and cost", "", "| Item | Value |", "|---|---|", f"| Effort | {e['hours']} hours |",
              f"| Team | {e['team_size']} |", f"| Duration | {e['duration_days']} days |", f"| **Total** | **INR {e['cost']:,}** |", "",
              "## Assumptions", f"- The estimate covers the {len(x['features'])} features listed above and nothing else.",
              "- The client provides timely feedback, content and access to required systems.",
              "- Changes after approval follow the change-request process and are priced separately.", "",
              "## Exclusions", "- Anything not listed under Scope of work.",
              "- Third-party licence or usage fees (SMS, payments, maps, cloud hosting).", "",
              "## Validity", f"This proposal is valid for 30 days from {store.now():%d %b %Y}.", "", "## Approval",
              "Reply to this proposal or use the Accept button in the portal to confirm.", ""]
    return "\n".join(lines)


def get_proposal(conn, proposal_id: int) -> dict[str, Any]:
    found = one(conn.execute("SELECT * FROM m4_proposals WHERE id = ?", (proposal_id,)))
    if not found:
        raise HTTPException(404, "Proposal not found")
    return found


def list_for(conn, lead_id: str, *, client: bool = False) -> list[dict[str, Any]]:
    sql = "SELECT * FROM m4_proposals WHERE lead_id = ?"
    if client:
        sql += " AND sent_at IS NOT NULL AND status IN (" + ",".join(f"'{s}'" for s in CLIENT_VISIBLE) + ")"
    return rows(conn.execute(sql + " ORDER BY version DESC", (lead_id,)))


def create_draft(conn, lead: dict[str, Any], *, kind: str = "initial", change_id: str | None = None,
                 actor: dict[str, Any] | None = None, overview: str | None = None) -> dict[str, Any]:
    previous = one(conn.execute("SELECT MAX(version) AS v FROM m4_proposals WHERE lead_id = ?", (lead["id"],)))
    version = (previous["v"] or 0) + 1
    conn.execute("UPDATE m4_proposals SET status = 'SUPERSEDED' WHERE lead_id = ? AND status = 'DRAFT'", (lead["id"],))
    base = changes.current_baseline(conn, lead["id"])
    body = build_markdown(conn, lead, version=version, kind=kind, overview=overview,
                          company=(actor or {}).get("company") or "Our team")
    cur = conn.execute(
        "INSERT INTO m4_proposals (lead_id, version, kind, title, body, status, source, baseline_version, change_id, "
        "created_at, created_by) VALUES (?,?,?,?,?,'DRAFT',?,?,?,?,?)",
        (lead["id"], version, kind, f"{lead['project_title']} - proposal v{version}", body,
         "gemini" if overview and llm.enabled() else "template", base["version"] if base else None, change_id,
         store.iso(), actor["name"] if actor else "LeadAssist"))
    store.log_event(conn, lead["id"], "proposal.drafted", f"Proposal v{version} drafted ({kind})",
                    actor=actor["name"] if actor else "LeadAssist", role="company" if actor else None,
                    data={"proposal_id": cur.lastrowid})
    return get_proposal(conn, cur.lastrowid)


def edit(conn, proposal_id: int, body: str) -> dict[str, Any]:
    proposal = get_proposal(conn, proposal_id)
    if proposal["status"] != "DRAFT":
        raise HTTPException(409, "Only drafts can be edited.")
    conn.execute("UPDATE m4_proposals SET body = ? WHERE id = ?", (body, proposal_id))
    return get_proposal(conn, proposal_id)


def send(conn, proposal_id: int, actor: dict[str, Any]) -> dict[str, Any]:
    proposal = get_proposal(conn, proposal_id)
    if proposal["status"] != "DRAFT":
        raise HTTPException(409, "Only drafts can be sent.")
    state = store.get_state(conn, proposal["lead_id"])
    if not state or state["stage"] not in config.CHANGE_STAGES:
        raise HTTPException(409, "Approve the lead before sending a proposal.")
    lead = host.get_lead(conn, proposal["lead_id"])
    conn.execute("UPDATE m4_proposals SET status = 'SUPERSEDED' WHERE lead_id = ? AND status = 'SENT'", (lead["id"],))
    conn.execute("UPDATE m4_proposals SET status = 'SENT', sent_at = ? WHERE id = ?", (store.iso(), proposal_id))
    lead["proposal"] = proposal["body"]
    host.put_lead(conn, lead)
    conn.execute("UPDATE m4_state SET proposal_hash = ? WHERE lead_id = ?", (phash(proposal["body"]), lead["id"]))
    store.log_event(conn, lead["id"], "proposal.sent", f"Proposal v{proposal['version']} sent to the client",
                    actor=actor["name"], role="company", visibility="client", data={"proposal_id": proposal_id})
    if state["stage"] == "APPROVED":
        stages.set_stage(conn, lead["id"], "PROPOSAL_SENT", actor=actor, note=f"Proposal v{proposal['version']} sent")
    store.notify(conn, store.client_ids(lead), lead["id"], "proposal_sent", f"Proposal ready: {lead['project_title']}",
                 f"Version {proposal['version']} is available in your portal.", tab="m4_proposals",
                 key=f"prop:{proposal_id}", email=True)
    from . import automation
    sent = get_proposal(conn, proposal_id)
    automation.schedule_proposal_followups(conn, lead, sent)
    return sent


def respond(conn, proposal_id: int, accept: bool, comment: str, user: dict[str, Any]) -> dict[str, Any]:
    proposal = get_proposal(conn, proposal_id)
    lead = host.get_lead(conn, proposal["lead_id"])
    if user["role"] == "client" and lead.get("owner_id") != user["id"]:
        raise HTTPException(404, "Proposal not found")
    if proposal["status"] != "SENT":
        raise HTTPException(409, "This proposal is not waiting for a response.")
    status = "ACCEPTED" if accept else "DECLINED"
    conn.execute("UPDATE m4_proposals SET status = ?, responded_at = ?, response_comment = ? WHERE id = ?",
                 (status, store.iso(), comment, proposal_id))
    store.log_event(conn, lead["id"], "proposal.responded", f"Client {status.lower()} proposal v{proposal['version']}. {comment}".strip(),
                    actor=user["name"], role=user["role"], visibility="client", data={"proposal_id": proposal_id})
    state = store.get_state(conn, lead["id"])
    if proposal["kind"] != "revised" and state and state["stage"] == "PROPOSAL_SENT":
        stages.set_stage(conn, lead["id"], "CLIENT_ACCEPTED" if accept else "CLOSED_LOST", actor=user, note=comment)
    store.notify(conn, store.company_ids(conn), lead["id"], "proposal_response",
                 f"Proposal {status.lower()}: {lead['project_title']}", comment, tab="m4_proposals",
                 key=f"prop:{proposal_id}:response")
    return get_proposal(conn, proposal_id)


def import_host_proposal(conn, lead: dict[str, Any]) -> None:
    """A proposal written through the host's own endpoint becomes version N, already visible to the client."""
    body = lead.get("proposal") or ""
    if not body or one(conn.execute("SELECT 1 AS x FROM m4_proposals WHERE lead_id = ? AND body = ?", (lead["id"], body))):
        return
    previous = one(conn.execute("SELECT MAX(version) AS v FROM m4_proposals WHERE lead_id = ?", (lead["id"],)))
    conn.execute("UPDATE m4_proposals SET status = 'SUPERSEDED' WHERE lead_id = ? AND status IN ('SENT', 'DRAFT')",
                 (lead["id"],))
    now = store.iso()
    base = changes.current_baseline(conn, lead["id"])
    cur = conn.execute("INSERT INTO m4_proposals (lead_id, version, kind, title, body, status, source, baseline_version, "
                       "created_at, created_by, sent_at) VALUES (?,?,?,?,?,'SENT','host',?,?,?,?)",
                       (lead["id"], (previous["v"] or 0) + 1, "imported", f"{lead['project_title']} - proposal", body,
                        base["version"] if base else None, now, "Host app", now))
    state = store.get_state(conn, lead["id"])
    if state and state["stage"] == "APPROVED":
        stages.set_stage(conn, lead["id"], "PROPOSAL_SENT", note="Proposal generated in the host app")
    from . import automation
    automation.schedule_proposal_followups(conn, lead, get_proposal(conn, cur.lastrowid))


def refresh_after_change(conn, lead: dict[str, Any], change: dict[str, Any]) -> None:
    """After a change is applied, draft an updated proposal so the client-facing document matches the new baseline."""
    state = store.get_state(conn, lead["id"])
    if not state or state["stage"] not in config.CHANGE_STAGES:
        return
    sent_before = one(conn.execute("SELECT 1 AS x FROM m4_proposals WHERE lead_id = ? AND sent_at IS NOT NULL", (lead["id"],)))
    draft = create_draft(conn, lead, kind="revised" if sent_before else "initial", change_id=change["id"])
    store.add_task(conn, lead["id"], "send_proposal", f"Review and send the updated proposal: {lead['project_title']}",
                   due=store.now() + store.hours(store.rule(conn, "lead_approved")["params"]["sla_hours"]),
                   ref_id=str(draft["id"]), rule_id="lead_approved", key=f"sendprop:{draft['id']}")
