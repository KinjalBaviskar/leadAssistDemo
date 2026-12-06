"""Access control, demo-mode gating and the optional Gemini path (stubbed; no API key is used)."""
from __future__ import annotations

import pytest

from conftest import login
from module4 import changes, host as m4_host, llm


def test_unauthenticated_and_client_access_is_blocked(client, company, customer, seeded):
    assert client.get("/api/m4/tasks").status_code == 401
    for path in ("/api/m4/dashboard", "/api/m4/rules", "/api/m4/outbox", "/api/m4/followups"):
        assert client.get(path, headers=customer).status_code == 403, path
    assert client.post("/api/m4/automation/tick", headers=customer).status_code == 403
    assert client.post("/api/m4/demo/seed", headers=customer).status_code == 403
    assert client.post("/api/m4/leads/demo-clinic/stage", headers=customer, json={"to": "COMPLETED"}).status_code == 403


def test_clients_only_reach_their_own_leads(client, company, seeded):
    other = client.post("/api/register", json={"name": "Mallory Test", "company": "Other Co", "email": "mallory@example.com",
                                               "password": "secret123"}).json()
    headers = {"Authorization": "Bearer " + other["token"]}
    for path in ("/api/m4/leads/demo-clinic/workflow", "/api/m4/leads/demo-clinic/changes",
                 "/api/m4/leads/demo-clinic/proposals"):
        assert client.get(path, headers=headers).status_code == 404, path
    assert client.post("/api/m4/leads/demo-clinic/changes", headers=headers, json={"text": "Add a loyalty program."}).status_code == 404
    assert client.get("/api/m4/tasks", headers=headers).json() == []
    assert client.get("/api/m4/notifications", headers=headers).json()["items"] == []


def test_client_view_hides_internal_analysis_until_released(client, company, customer, seeded):
    own = client.post("/api/m4/leads/demo-clinic/changes", headers=customer,
                      json={"text": "Please add a WhatsApp reminder option for patients."})
    assert own.status_code == 200
    view = own.json()
    assert view["status"] == "DETECTED" and view["status_label"] == "Under review"
    assert not {"impact", "diff", "added", "summary", "analyst_id", "severity"} & view.keys()
    listed = client.get("/api/m4/leads/demo-clinic/changes", headers=customer).json()["changes"]
    assert [c["id"] for c in listed] == [view["id"]]  # the auto-detected message is not shown, their own request is
    assert client.post(f"/api/m4/changes/{view['id']}/withdraw", headers=customer).json()["status"] == "WITHDRAWN"


def test_client_cannot_answer_changes_or_proposals_of_other_leads(client, company, manager, seeded):
    detected = next(c for c in client.get("/api/m4/leads/demo-clinic/changes", headers=company).json()["changes"]
                    if c["status"] == "DETECTED")
    client.post(f"/api/m4/changes/{detected['id']}/confirm", headers=company)
    client.post(f"/api/m4/changes/{detected['id']}/decision", headers=manager, json={"decision": "approve"})
    other = client.post("/api/register", json={"name": "Eve Other", "company": "Eve Co", "email": "eve@example.com",
                                               "password": "secret123"}).json()
    eve = {"Authorization": "Bearer " + other["token"]}
    assert client.post(f"/api/m4/changes/{detected['id']}/client-response", headers=eve, json={"accept": True}).status_code == 404
    assert client.get(f"/api/m4/changes/{detected['id']}/document", headers=eve).status_code == 404


def test_demo_endpoints_are_disabled_outside_demo_mode(client, company, monkeypatch):
    monkeypatch.setenv("M4_DEMO_MODE", "0")
    assert client.post("/api/m4/demo/seed", headers=company).status_code == 404
    assert client.post("/api/m4/demo/time-travel", headers=company, json={"days": 1}).status_code == 404
    assert client.get("/api/m4/meta", headers=company).json()["demo_mode"] is False


def test_tick_accepts_an_external_cron_key(client, monkeypatch):
    monkeypatch.setenv("M4_TICK_KEY", "cron-secret")
    assert client.post("/api/m4/automation/tick", headers={"X-M4-Tick-Key": "wrong"}).status_code == 401
    assert client.post("/api/m4/automation/tick", headers={"X-M4-Tick-Key": "cron-secret"}).status_code == 200


def test_input_validation(client, company, seeded):
    assert client.post("/api/m4/leads/demo-clinic/stage", headers=company, json={"to": "NOPE"}).status_code == 422
    assert client.post("/api/m4/leads/demo-clinic/changes", headers=company, json={"text": "x"}).status_code == 422
    assert client.post("/api/m4/tasks", headers=company, json={"lead_id": "demo-food", "title": "ab"}).status_code == 422
    assert client.post("/api/m4/changes/doesnotexist/decision", headers=company, json={"decision": "approve"}).status_code == 404
    huge = {"files": ("big.txt", b"x" * (5 * 1024 * 1024 + 1), "text/plain")}
    assert client.post("/api/m4/leads/demo-clinic/changes/from-document", headers=company, files=huge).status_code == 400
    odd = {"files": ("notes.exe", b"binary", "application/octet-stream")}
    assert client.post("/api/m4/leads/demo-clinic/changes/from-document", headers=company, files=odd).status_code == 400


def test_html_and_sql_metacharacters_are_stored_verbatim_not_executed(client, company, customer, seeded):
    payload = "Add <script>alert(1)</script> '; DROP TABLE m4_tasks; -- reports for doctors"
    created = client.post("/api/m4/leads/demo-clinic/changes", headers=company, json={"text": payload})
    assert created.status_code == 200 and created.json()["text"] == payload
    assert client.get("/api/m4/tasks", headers=company).status_code == 200


# ------------------------------------------------------------------ optional Gemini path (stubbed)
@pytest.fixture()
def gemini_stub(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")
    monkeypatch.setenv("M4_LLM", "auto")
    calls = {"n": 0}
    return calls


def _clinic_lead(client, company):
    return client.get("/api/leads/demo-clinic", headers=company).json()


def test_gemini_result_is_snapped_to_the_approved_scope(client, company, seeded, gemini_stub, monkeypatch):
    def fake_json(prompt, schema):
        gemini_stub["n"] += 1
        assert "untrusted data" in prompt and "SMS and email reminders" in prompt
        return llm.LLMDiff(added=[llm.LLMItem(name="Waiting list for fully booked doctors", complexity="High"),
                                  llm.LLMItem(name="Booking calendar for doctors", complexity="medium"),
                                  llm.LLMItem(name="Appointment booking with doctor", complexity="medium")],
                           removed=["sms/email reminder", "Blockchain ledger"], integrations_added=["Twilio"],
                           deadline_shift_days=-10, summary="Client wants a waiting list and no reminders.")

    monkeypatch.setattr(m4_host.get(), "gemini_json", fake_json)
    diff = changes.analyze("Add a waiting list and drop the reminders", _clinic_lead(client, company), use_llm=True)
    assert gemini_stub["n"] == 1 and diff.engine == "gemini"
    assert [i.name for i in diff.added] == ["Waiting list for fully booked doctors"] and diff.added[0].complexity == "high"
    assert [i.name for i in diff.removed] == ["SMS and email reminders"]
    assert [i.name for i in diff.modified] == ["Appointment booking with doctors"]
    assert diff.integrations_added == ["Twilio"] and diff.timeline_days == 140
    assert any("Blockchain ledger" in w for w in diff.warnings)
    assert any("already in scope" in w and "Appointment booking with doctor" in w for w in diff.warnings)


def test_gemini_failure_falls_back_to_the_offline_engine(client, company, seeded, gemini_stub, monkeypatch):
    def broken(prompt, schema):
        raise RuntimeError("quota exceeded")

    monkeypatch.setattr(m4_host.get(), "gemini_json", broken)
    diff = changes.analyze("Please add a dark mode toggle.", _clinic_lead(client, company), use_llm=True)
    assert diff.engine == "offline" and [i.name for i in diff.added] == ["Dark mode toggle"]


def test_client_submissions_never_call_gemini(client, customer, company, seeded, gemini_stub, monkeypatch):
    def forbidden(prompt, schema):
        raise AssertionError("Gemini must not be called for client-submitted text")

    monkeypatch.setattr(m4_host.get(), "gemini_json", forbidden)
    response = client.post("/api/m4/leads/demo-clinic/changes", headers=customer, json={"text": "Please add a dark mode toggle."})
    assert response.status_code == 200


def test_gemini_overview_is_used_for_proposals_when_available(client, company, seeded, gemini_stub, monkeypatch):
    monkeypatch.setattr(m4_host.get(), "gemini", lambda prompt, json_mode=True: "A concise AI written overview.")
    draft = client.post("/api/m4/leads/demo-clinic/proposals", headers=company, json={"use_ai": True}).json()
    assert "A concise AI written overview." in draft["body"] and draft["source"] == "gemini" and draft["version"] == 2


def test_manager_can_log_in_and_company_users_share_notifications(client, company, manager, seeded):
    assert client.get("/api/m4/notifications", headers=manager).json()["unread"] >= 3
    me = client.get("/api/me", headers=manager).json()
    assert me["role"] == "company" and me["email"] == "manager@leadassist.local"
    assert login(client, "company@leadassist.local", "company123")
