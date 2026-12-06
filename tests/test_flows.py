"""End-to-end flows through the HTTP API with the demo data (no Gemini key)."""
from __future__ import annotations


def changes_of(client, headers, lead="demo-clinic"):
    response = client.get(f"/api/m4/leads/{lead}/changes", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def tasks_of(client, headers, **params):
    return client.get("/api/m4/tasks", headers=headers, params=params).json()


def test_seed_is_idempotent_and_creates_manager(client, company, seeded):
    assert sorted(seeded["created"]) == ["demo-clinic", "demo-credit", "demo-food"]
    again = client.post("/api/m4/demo/seed", headers=company).json()
    assert again["created"] == [] and again["manager_login"]["email"] == "manager@leadassist.local"


def test_seeded_lead_gets_baseline_draft_proposal_and_detected_change(client, company, seeded):
    data = changes_of(client, company)
    assert data["can_raise"] and data["baseline"]["version"] == 1 and data["creep"]["level"] == "GREEN"
    detected = [c for c in data["changes"] if c["status"] == "DETECTED"]
    assert len(detected) == 1 and detected[0]["source"] == "client_message"
    diff = detected[0]["diff"]
    assert [i["name"] for i in diff["added"]][:1] == ["Patient loyalty program"]
    assert detected[0]["impact"]["policy"]["second_approver"] is True
    assert detected[0]["impact"]["delta"]["hours"] > 0 and diff["timeline_days"] == 136
    proposals = client.get("/api/m4/leads/demo-clinic/proposals", headers=company).json()
    assert proposals["stage"] == "APPROVED" and [p["status"] for p in proposals["proposals"]] == ["DRAFT"]
    kinds = {t["kind"] for t in tasks_of(client, company) if t["lead_id"] == "demo-clinic"}
    assert {"send_proposal", "triage_change"} <= kinds


def test_major_change_needs_second_approver_then_client_acceptance(client, company, manager, customer, seeded):
    change = next(c for c in changes_of(client, company)["changes"] if c["status"] == "DETECTED")
    before = client.get("/api/leads/demo-clinic", headers=company).json()["estimate"]
    confirmed = client.post(f"/api/m4/changes/{change['id']}/confirm", headers=company).json()
    assert confirmed["status"] == "IN_REVIEW" and confirmed["can_decide"] is False
    assert "second approver" in confirmed["decide_block"]
    refused = client.post(f"/api/m4/changes/{change['id']}/decision", headers=company, json={"decision": "approve"})
    assert refused.status_code == 403
    assert client.post(f"/api/m4/changes/{change['id']}/decision", headers=customer, json={"decision": "approve"}).status_code == 403

    approved = client.post(f"/api/m4/changes/{change['id']}/decision", headers=manager,
                           json={"decision": "approve", "comment": "Agreed with the client"}).json()
    assert approved["status"] == "AWAITING_CLIENT"
    shown = changes_of(client, customer)["changes"][0]
    assert shown["needs_response"] and shown["impact"]["delta"]["cost"] > 0 and "recommendation" not in str(shown)
    assert any(t["kind"] == "client_change_response" for t in tasks_of(client, customer))

    accepted = client.post(f"/api/m4/changes/{change['id']}/client-response", headers=customer, json={"accept": True}).json()
    assert accepted["status"] == "APPROVED" and "impact" in accepted and "applied_version" not in accepted
    final = next(c for c in changes_of(client, company)["changes"] if c["id"] == change["id"])
    assert final["applied_version"] == 2 and final["client_response"] == "ACCEPTED"
    lead = client.get("/api/leads/demo-clinic", headers=company).json()
    assert lead["estimate"]["hours"] == final["impact"]["after"]["hours"] > before["hours"]
    assert any(f["name"] == "Patient loyalty program" for f in lead["extraction"]["features"])
    assert lead["scope_changes"][0]["status"] == "APPROVED" and "Re-scored after approved change" in lead["recommendation"]["rationale"]
    data = changes_of(client, company)
    assert data["baseline"]["version"] == 2 and data["creep"]["hours_pct"] > 0 and data["creep"]["approved_changes"] == 1
    assert not any(t["kind"] in ("approve_change", "triage_change", "client_change_response")
                   for t in tasks_of(client, company) + tasks_of(client, customer))
    drafts = client.get("/api/m4/leads/demo-clinic/proposals", headers=company).json()["proposals"]
    assert drafts[0]["status"] == "DRAFT" and drafts[0]["change_id"] == change["id"]


def test_removal_recovers_only_part_of_the_effort(client, company, seeded):
    import app as host_app
    created = client.post("/api/m4/leads/demo-clinic/changes", headers=company,
                          json={"text": "Please remove the SMS and email reminders."})
    assert created.status_code == 200, created.text
    change = created.json()
    assert change["status"] == "IN_REVIEW" and [i["name"] for i in change["diff"]["removed"]] == ["SMS and email reminders"]
    lead = client.get("/api/leads/demo-clinic", headers=company).json()
    feats = [host_app.Feature(**f) for f in lead["extraction"]["features"]]
    gross = host_app.estimate(feats, lead["extraction"]["integrations"])["hours"] - host_app.estimate(
        [f for f in feats if f.name != "SMS and email reminders"], lead["extraction"]["integrations"])["hours"]
    assert change["impact"]["delta"]["hours"] == -round(0.7 * gross)
    assert change["impact"]["delta"]["cost"] == change["impact"]["delta"]["hours"] * 1800
    assert change["impact"]["policy"]["second_approver"] is False


def test_minor_change_is_applied_without_client_acceptance(client, company, seeded):
    change = client.post("/api/m4/leads/demo-clinic/changes", headers=company, json={"text": "Add a dark mode toggle."}).json()
    assert change["impact"]["policy"]["severity"] == "LOW" and change["can_decide"] is True
    done = client.post(f"/api/m4/changes/{change['id']}/decision", headers=company, json={"decision": "approve"}).json()
    assert done["status"] == "APPROVED" and done["applied_version"] == 2


def test_empty_or_pre_approval_changes_are_rejected(client, company, seeded):
    assert client.post("/api/m4/leads/demo-clinic/changes", headers=company, json={"text": "Thanks, looks good to us."}).status_code == 422
    early = client.post("/api/m4/leads/demo-food/changes", headers=company, json={"text": "Add a loyalty program."})
    assert early.status_code == 409


def test_revise_validates_against_the_approved_scope(client, company, seeded):
    change = next(c for c in changes_of(client, company)["changes"] if c["status"] == "DETECTED")
    diff = change["diff"]
    bad = client.post(f"/api/m4/changes/{change['id']}/revise", headers=company,
                      json={"diff": {**diff, "removed": [{"name": "Blockchain ledger", "complexity": "high"}]}})
    assert bad.status_code == 422
    smaller = {**diff, "added": diff["added"][:1], "modified": [], "timeline_days": None}
    revised = client.post(f"/api/m4/changes/{change['id']}/revise", headers=company, json={"diff": smaller}).json()
    assert revised["impact"]["delta"]["hours"] < change["impact"]["delta"]["hours"]


def test_review_sla_escalation_and_clarification_followup(client, company, customer, seeded):
    food = next(t for t in tasks_of(client, company) if t["lead_id"] == "demo-food" and t["kind"] == "review_lead")
    assert food["overdue"] is True
    summary = client.post("/api/m4/automation/tick", headers=company).json()
    assert summary["escalations"] >= 1 and summary["followups_ready"] >= 1
    assert next(t for t in tasks_of(client, company) if t["id"] == food["id"])["priority"] == "URGENT"
    ready = next(f for f in client.get("/api/m4/followups", headers=company).json() if f["lead_id"] == "demo-food")
    assert ready["status"] == "READY" and "Which payment gateway" in ready["body"]
    assert client.post(f"/api/m4/followups/{ready['id']}/send", headers=company).json()["status"] == "SENT"
    thread = client.get("/api/leads/demo-food", headers=customer).json()["comments"]
    assert thread[-1]["role"] == "company" and "Which payment gateway" in thread[-1]["text"]
    assert any(t["kind"] == "clarify_answer" for t in tasks_of(client, customer))
    notes = client.get("/api/m4/notifications", headers=customer).json()
    assert any(n["kind"] == "followup" for n in notes["items"]) and notes["unread"] >= 1
    again = client.post("/api/m4/automation/tick", headers=company).json()
    assert again.get("escalations", 0) == 0 and again.get("followups_ready", 0) == 0
    mail = client.get("/api/m4/outbox", headers=company).json()
    assert any(m["recipient"] == "client@leadassist.local" and m["status"] == "SIMULATED" for m in mail)


def test_client_reply_resolves_clarification_and_creates_reply_task(client, company, customer, seeded):
    client.post("/api/m4/automation/tick", headers=company)
    fu = next(f for f in client.get("/api/m4/followups", headers=company).json() if f["lead_id"] == "demo-food")
    client.post(f"/api/m4/followups/{fu['id']}/send", headers=company)
    reply = client.post("/api/leads/demo-food/comments", headers=customer, json={"text": "Use Razorpay. About 50 orders a day."})
    assert reply.status_code == 200
    assert any(t["kind"] == "reply_client" and t["lead_id"] == "demo-food" for t in tasks_of(client, company))
    assert not any(t["kind"] == "clarify_answer" for t in tasks_of(client, customer))


def test_host_review_drives_stage_baseline_and_proposal_flow(client, company, customer, seeded):
    review = client.post("/api/leads/demo-credit/review", headers=company, json={"decision": "approve", "comment": "Phased plan agreed"})
    assert review.status_code == 200
    flow = client.get("/api/m4/leads/demo-credit/workflow", headers=company).json()
    assert flow["stage"] == "APPROVED" and "PROPOSAL_SENT" in flow["allowed"]
    assert changes_of(client, company, "demo-credit")["baseline"]["version"] == 1
    draft = client.get("/api/m4/leads/demo-credit/proposals", headers=company).json()["proposals"][0]
    assert draft["status"] == "DRAFT" and "# Project Proposal" in draft["body"]
    assert not client.get("/api/m4/leads/demo-credit/proposals", headers=customer).json()["proposals"]

    sent = client.post(f"/api/m4/proposals/{draft['id']}/send", headers=company).json()
    assert sent["status"] == "SENT"
    assert client.get("/api/m4/leads/demo-credit/workflow", headers=company).json()["stage"] == "PROPOSAL_SENT"
    assert client.get("/api/leads/demo-credit", headers=customer).json()["proposal"].startswith("# Project Proposal")
    pending = client.get("/api/m4/followups", headers=company).json()
    assert any(f["kind"] == "proposal_nudge" and f["status"] == "SCHEDULED" for f in pending)

    advanced = client.post("/api/m4/demo/time-travel", headers=company, json={"days": 4}).json()
    assert advanced["tick"]["followups_ready"] >= 1
    nudge = next(f for f in client.get("/api/m4/followups", headers=company).json()
                 if f["kind"] == "proposal_nudge" and f["lead_id"] == "demo-credit")
    assert nudge["status"] == "READY"

    seen = client.get("/api/m4/leads/demo-credit/proposals", headers=customer).json()["proposals"]
    assert [p["status"] for p in seen] == ["SENT"]
    accepted = client.post(f"/api/m4/proposals/{sent['id']}/respond", headers=customer, json={"accept": True}).json()
    assert accepted["status"] == "ACCEPTED"
    assert client.get("/api/m4/leads/demo-credit/workflow", headers=company).json()["stage"] == "CLIENT_ACCEPTED"
    assert not any(t["kind"] == "proposal_call" for t in tasks_of(client, company))
    assert any(t["kind"] == "kickoff" for t in tasks_of(client, company))


def test_rejection_closes_the_lead_and_cancels_automation(client, company, customer, seeded):
    client.post("/api/leads/demo-food/review", headers=company, json={"decision": "reject", "comment": "Budget too low"})
    flow = client.get("/api/m4/leads/demo-food/workflow", headers=company).json()
    assert flow["stage"] == "CLOSED_LOST" and flow["closed"]
    assert not [t for t in tasks_of(client, company) if t["lead_id"] == "demo-food"]
    assert all(f["status"] == "SKIPPED" for f in client.get("/api/m4/followups", headers=company, params={"status": "done"}).json())
    reopened = client.post("/api/m4/leads/demo-food/stage", headers=company, json={"to": "UNDER_REVIEW", "note": "Client raised budget"})
    assert reopened.status_code == 200 and reopened.json()["stage"] == "UNDER_REVIEW"
    assert client.get("/api/leads/demo-food", headers=company).json()["status"] == "PENDING_REVIEW"


def test_stage_machine_rejects_invalid_jumps_and_posts_client_message(client, company, customer, seeded):
    jump = client.post("/api/m4/leads/demo-food/stage", headers=company, json={"to": "COMPLETED"})
    assert jump.status_code == 409
    ok = client.post("/api/m4/leads/demo-food/stage", headers=company,
                     json={"to": "APPROVED", "message_to_client": "Approved as a phased MVP."})
    assert ok.status_code == 200 and ok.json()["stage"] == "APPROVED"
    host_view = client.get("/api/leads/demo-food", headers=customer).json()
    assert host_view["status"] == "APPROVED" and host_view["comments"][-1]["text"] == "Approved as a phased MVP."


def test_time_based_rules_are_idempotent_and_stale_leads_are_flagged(client, company, seeded):
    client.post("/api/m4/demo/time-travel", headers=company, json={"days": 9})
    stale = [t for t in tasks_of(client, company) if t["kind"] == "stale_lead"]
    assert {t["lead_id"] for t in stale} >= {"demo-clinic", "demo-food", "demo-credit"}
    count = len(tasks_of(client, company))
    client.post("/api/m4/automation/tick", headers=company)
    assert len(tasks_of(client, company)) == count


def test_notifications_outbox_and_rules(client, company, customer, seeded):
    notes = client.get("/api/m4/notifications", headers=company).json()
    assert notes["unread"] >= 3 and any(n["kind"] == "change_detected" for n in notes["items"])
    assert client.post("/api/m4/notifications/read-all", headers=company).status_code == 200
    assert client.get("/api/m4/notifications", headers=company).json()["unread"] == 0
    client.post("/api/m4/automation/tick", headers=company)
    outbox = client.get("/api/m4/outbox", headers=company).json()
    assert all(m["status"] in ("SIMULATED", "SENT") for m in outbox)
    rules = client.get("/api/m4/rules", headers=company).json()
    assert {r["id"] for r in rules} >= {"lead_received", "change_approval", "proposal_followup"}
    changed = client.patch("/api/m4/rules/stale_lead", headers=company, json={"enabled": False, "params": {"days": 3}}).json()
    assert changed["enabled"] is False and changed["params"]["days"] == 3
    assert client.patch("/api/m4/rules/stale_lead", headers=company, json={"params": {"nope": 1}}).status_code == 400
    assert client.patch("/api/m4/rules/stale_lead", headers=company, json={"params": {"days": -2}}).status_code == 400


def test_manual_tasks_and_dashboard(client, company, seeded):
    task = client.post("/api/m4/tasks", headers=company, json={"lead_id": "demo-food", "title": "Call Spice Route", "due_in_hours": 2}).json()
    assert task["auto"] == 0 and task["lead_title"] == "Food Delivery Mobile App"
    assert client.post(f"/api/m4/tasks/{task['id']}/snooze", headers=company, json={"hours": 5}).json()["due_in_hours"] > 6
    assert client.post(f"/api/m4/tasks/{task['id']}/complete", headers=company).json()["status"] == "DONE"
    board = client.get("/api/m4/dashboard", headers=company).json()
    assert board["kpis"]["open_tasks"] >= 4 and board["kpis"]["changes_open"] == 1
    assert {f["stage"]: f["count"] for f in board["funnel"]}["UNDER_REVIEW"] == 2


def test_change_document_and_revised_document_upload(client, company, seeded):
    change = next(c for c in changes_of(client, company)["changes"] if c["status"] == "DETECTED")
    doc = client.get(f"/api/m4/changes/{change['id']}/document", headers=company).json()["markdown"]
    assert doc.startswith("# Change Order") and "| Cost (INR) |" in doc
    files = {"files": ("revised.txt", b"- Add a patient feedback form\n- Remove the doctor daily schedule view\n", "text/plain")}
    uploaded = client.post("/api/m4/leads/demo-clinic/changes/from-document", headers=company, files=files)
    assert uploaded.status_code == 200, uploaded.text
    body = uploaded.json()
    assert body["source"] == "document" and [i["name"] for i in body["diff"]["removed"]] == ["Doctor daily schedule view"]
    assert [i["name"] for i in body["diff"]["added"]] == ["Patient feedback form"]
