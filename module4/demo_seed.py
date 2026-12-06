"""Demo data so Module 4 can be shown without an API key: three leads that mirror the sample requirement PDFs."""
from __future__ import annotations

import sqlite3
from datetime import timedelta
from typing import Any

from . import host, store, workflow
from .db import reader, tx

MANAGER = {"email": "manager@leadassist.local", "password": "manager123", "name": "Arjun Rao", "company": "Straveda Tech"}

LEADS: list[dict[str, Any]] = [
    {"id": "demo-clinic", "title": "Clinic Appointment Booking Portal", "client": "MediCare Clinics", "age": timedelta(days=6),
     "status": "APPROVED", "doc": "1_clinic_booking_strong.pdf", "type": "Web portal", "budget": 1_800_000, "timeline_days": 150,
     "summary": "Web portal for six clinics where patients register, book, reschedule and cancel appointments with reminders; "
                "doctors get a daily schedule view and admins manage doctors, timings and holidays.",
     "features": [("Patient registration", "low"), ("Appointment booking with doctors", "medium"),
                  ("Reschedule or cancel appointments", "low"), ("SMS and email reminders", "medium"),
                  ("Doctor daily schedule view", "medium"), ("Admin management of doctors, clinic timings and holidays", "medium")],
     "integrations": ["Google Workspace", "SMS and email gateway"], "technologies": ["Web portal", "AWS hosting"],
     "missing": [], "questions": [], "risks": ["SMS delivery costs are not part of the estimate"],
     "brief": "We run 6 clinics and want a simple web portal where patients can register, book appointments with doctors, "
              "reschedule or cancel, and get SMS/email reminders. Budget is INR 18 lakh and we need it live in 5 months.",
     "rationale": "Simple scope with a healthy budget and a realistic five-month window. Confirm the SMS gateway, then send the proposal.",
     "comments": [("company", "Priya Sharma", timedelta(days=5), "Approved: great fit, we will share the proposal shortly.")]},
    {"id": "demo-food", "title": "Food Delivery Mobile App", "client": "Spice Route Foods", "age": timedelta(hours=30),
     "status": "PENDING_REVIEW", "doc": "2_food_delivery_low_budget.pdf", "type": "Mobile app", "budget": 300_000, "timeline_days": 60,
     "summary": "Customer and rider mobile apps with online ordering, UPI payments and live tracking, plus a restaurant "
                "dashboard, coupons, ratings and an owner sales report for three restaurants.",
     "features": [("Customer mobile apps (Android and iOS)", "high"), ("Menu browsing and ordering", "medium"),
                  ("Online payments with UPI", "medium"), ("Live rider tracking on a map", "high"),
                  ("Rider app with navigation", "high"), ("Restaurant dashboard for orders and menu", "medium"),
                  ("Coupons", "low"), ("Ratings and reviews", "low"), ("Push notifications", "low"),
                  ("Owner sales report", "medium")],
     "integrations": ["UPI payment gateway", "Google Maps"], "technologies": ["Android", "iOS"],
     "missing": ["Payment gateway provider", "Expected number of riders and restaurants"],
     "questions": ["Which payment gateway should we use for UPI payments?", "How many riders and orders per day do you expect at launch?",
                   "Should the rider app use Google Maps for navigation?"],
     "risks": ["Scope is large for the stated budget", "Two mobile platforms and a rider app in two months"],
     "brief": "We want a food delivery app like Swiggy for our 3 restaurants. Android and iOS apps for customers, a rider app, "
              "a restaurant dashboard, coupons, ratings, push notifications and a sales report. Budget is around Rs 3 lakh, "
              "launch in 2 months.",
     "rationale": "The requested scope is far larger than a INR 3 lakh budget allows. Consider proposing a phased MVP before committing.",
     "comments": []},
    {"id": "demo-credit", "title": "AI-Powered Credit Risk Platform", "client": "FinEdge Capital", "age": timedelta(hours=2),
     "status": "PENDING_REVIEW", "doc": "3_ai_credit_risk_tight_deadline.pdf", "type": "AI platform", "budget": 4_000_000,
     "timeline_days": 42,
     "summary": "Credit risk scoring platform for an NBFC with e-KYC, CIBIL integration, an explainable default-risk model, "
                "an underwriter workbench, RBAC, a full audit trail and real-time dashboards.",
     "features": [("Loan application with document upload", "medium"), ("e-KYC verification", "high"),
                  ("ML default-risk prediction model", "high"), ("Model explainability for regulators", "high"),
                  ("Underwriter workbench", "high"), ("Role-based access control", "medium"),
                  ("Audit trail for RBI compliance", "medium"), ("Real-time dashboards", "high")],
     "integrations": ["CIBIL credit bureau", "Core lending system APIs", "e-KYC provider"],
     "technologies": ["Machine learning", "Role-based access control"],
     "missing": ["e-KYC provider", "Regulatory reporting formats"],
     "questions": ["Which e-KYC provider does FinEdge use today?", "Which regulators need the model explainability reports?"],
     "risks": ["Six-week deadline is not realistic for this scope", "Regulatory compliance needs"],
     "brief": "Build an AI-powered credit risk scoring platform for our NBFC with e-KYC, CIBIL integration, an ML model with "
              "explainability, an underwriter workbench, RBAC, audit trail and real-time dashboards. Production in 6 weeks. "
              "Budget is INR 40 lakh.",
     "rationale": "High commercial value but the 6-week deadline is not feasible for this scope. Negotiate a phased delivery or a longer timeline.",
     "comments": []},
]

CLIENT_MESSAGE = ("Thanks for approving! Can we also add a patient loyalty program with reward points, membership tiers and "
                  "referral tracking? We would also like to bring the go-live two weeks earlier.")


def ensure_manager() -> dict[str, Any] | None:
    """A second company login so the four-eyes rule for major changes can be demonstrated."""
    create = host.get().create_user
    if not create:
        return None
    with reader() as conn:
        if conn.execute("SELECT 1 FROM users WHERE email = ?", (MANAGER["email"],)).fetchone():
            return MANAGER
    try:
        create(MANAGER["email"], MANAGER["password"], MANAGER["name"], MANAGER["company"], "company")
    except sqlite3.IntegrityError:
        pass
    return MANAGER


def _build(spec: dict[str, Any], owner: str | None) -> dict[str, Any]:
    H = host.get()
    ext = H.Extraction(project_type=spec["type"], summary=spec["summary"], budget_inr=spec["budget"],
                       timeline_days=spec["timeline_days"], missing_fields=spec["missing"], follow_up_questions=spec["questions"],
                       risks=spec["risks"], integrations=spec["integrations"], technologies=spec["technologies"],
                       features=[H.Feature(name=n, complexity=c) for n, c in spec["features"]])
    est = H.estimate(ext.features, ext.integrations)
    feas = H.feasibility(ext, est)
    rec = H.recommend(feas, ext, est)
    rec["rationale"] = spec["rationale"]
    created = store.now() - spec["age"]
    return {"id": spec["id"], "created_at": store.iso(created), "owner_id": owner, "client_name": spec["client"],
            "submitted_by": "Rahul Mehta", "project_title": spec["title"], "documents": [spec["doc"]],
            "client_inputs": {"budget_min": None, "budget_max": spec["budget"],
                              "delivery_date": (created.date() + timedelta(days=spec["timeline_days"])).isoformat()},
            "requirement_text": spec["brief"], "extraction": ext.model_dump(), "estimate": est, "feasibility": feas,
            "recommendation": rec, "status": spec["status"], "scope_changes": [], "proposal": None,
            "comments": [{"author": a, "role": r, "at": store.iso(created + gap), "text": t} for r, a, gap, t in spec["comments"]]}


def seed() -> dict[str, Any]:
    manager = ensure_manager()
    with reader() as conn:
        client = conn.execute("SELECT id FROM users WHERE email = 'client@leadassist.local'").fetchone()
    created: list[str] = []
    with tx() as conn:
        for spec in LEADS:
            if not host.get_lead(conn, spec["id"]):
                host.put_lead(conn, _build(spec, client["id"] if client else None))
                created.append(spec["id"])
        workflow.sync_all(conn)
        clinic = host.get_lead(conn, "demo-clinic")
        if "demo-clinic" in created and clinic:
            clinic["comments"].append({"author": "Rahul Mehta", "role": "client", "at": store.iso(store.now() - timedelta(hours=1)),
                                       "text": CLIENT_MESSAGE})
            host.put_lead(conn, clinic)
            workflow.sync_one(conn, "demo-clinic")
    return {"created": created, "leads": [s["id"] for s in LEADS],
            "manager_login": {"email": manager["email"], "password": manager["password"]} if manager else None}
