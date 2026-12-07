"""LeadAssist prototype - AI lead analysis with Gemini.

Roles: client (uploads requirement documents, sees its estimate) and company (sees all leads,
approves / rejects / comments). Flow: documents -> text -> Gemini extraction -> deterministic estimate & feasibility
-> recommendation (numbers by backend, rationale by Gemini) -> scope change -> proposal.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import math
import os
import re
import secrets
import sqlite3
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from module2_estimation import (
    COMPLEXITY_HOURS,
    HOURLY_RATE,
    Extraction,
    Feature,
    estimate,
    feasibility,
    generate_estimation_report,
    recommend,
    run_module2,
    smooth,
)

BASE = Path(__file__).parent
ENV_PATH = BASE / ".env"
DB_PATH = BASE / "leadassist.db"


def reload_env() -> None:
    """Reload .env so edits to GEMINI_API_KEY / GEMINI_MODEL take effect without restarting."""
    load_dotenv(ENV_PATH, override=True)


reload_env()
GEMINI_MODEL = os.getenv("GEMINI_MODEL") or "gemini-3.5-flash"
# Tried in order if the configured model is retired / not found for this API key.
FALLBACK_MODELS = ["gemini-3.5-flash", "gemini-3.6-flash", "gemini-2.5-flash"]

app = FastAPI(title="LeadAssist Prototype")


# --------------------------------------------------------------------------- storage
def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS leads (id TEXT PRIMARY KEY, created_at TEXT, data TEXT);
        CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, email TEXT UNIQUE, name TEXT, company TEXT,
                                          role TEXT, pw_hash TEXT);
        CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, user_id TEXT, created_at TEXT);
    """)
    return conn


def save_lead(lead: dict[str, Any]) -> None:
    with db() as conn:
        conn.execute("INSERT OR REPLACE INTO leads VALUES (?, ?, ?)", (lead["id"], lead["created_at"], json.dumps(lead)))


def load_lead(lead_id: str, user: dict[str, Any] | None = None) -> dict[str, Any]:
    with db() as conn:
        row = conn.execute("SELECT data FROM leads WHERE id = ?", (lead_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Lead not found")
    lead = json.loads(row["data"])
    if user and user["role"] == "client" and lead.get("owner_id") != user["id"]:
        raise HTTPException(404, "Lead not found")  # clients only ever see their own leads
    return lead


# --------------------------------------------------------------------------- auth
def hash_pw(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 200_000).hex()
    return f"{salt}${digest}"


def check_pw(password: str, stored: str) -> bool:
    salt = stored.split("$", 1)[0]
    return hmac.compare_digest(hash_pw(password, salt), stored)


def create_user(email: str, password: str, name: str, company: str, role: str) -> dict[str, Any]:
    user = {"id": uuid.uuid4().hex[:10], "email": email.lower().strip(), "name": name, "company": company, "role": role}
    with db() as conn:
        conn.execute("INSERT INTO users VALUES (?, ?, ?, ?, ?, ?)",
                     (user["id"], user["email"], name, company, role, hash_pw(password)))
    return user


def seed_users() -> None:
    """Demo accounts (development only)."""
    with db() as conn:
        exists = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    if not exists:
        create_user("company@leadassist.local", "company123", "Priya Sharma", "Straveda Tech", "company")
        create_user("client@leadassist.local", "client123", "Rahul Mehta", "UrbanCart Retail Pvt Ltd", "client")


def current_user(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    token = (authorization or "").removeprefix("Bearer ").strip()
    with db() as conn:
        row = conn.execute("SELECT u.id, u.email, u.name, u.company, u.role FROM sessions s "
                           "JOIN users u ON u.id = s.user_id WHERE s.token = ?", (token,)).fetchone()
    if not token or row is None:
        raise HTTPException(401, "Please log in.")
    return dict(row)


def company_only(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
    if user["role"] != "company":
        raise HTTPException(403, "Company access only.")
    return user


# --------------------------------------------------------------------------- documents
MAX_FILE_BYTES = 5 * 1024 * 1024


def extract_text(name: str, data: bytes) -> str:
    ext = Path(name).suffix.lower()
    if ext in (".txt", ".md"):
        return data.decode("utf-8", errors="ignore")
    if ext == ".pdf":
        from pypdf import PdfReader

        return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)
    if ext == ".docx":
        from docx import Document

        return "\n".join(p.text for p in Document(io.BytesIO(data)).paragraphs)
    raise HTTPException(400, f"Unsupported file type '{ext}'. Upload PDF, DOCX, TXT or MD.")


# --------------------------------------------------------------------------- Gemini (Module 1 extraction & scope diff)
class ScopeDiff(BaseModel):
    added: list[Feature] = Field(default_factory=list)
    removed: list[str] = Field(default_factory=list)
    modified: list[Feature] = Field(default_factory=list)
    summary: str = ""


_client = None
_client_key = ""


def gemini(prompt: str, json_mode: bool = True) -> str:
    """Call Gemini. Falls back to available models on 404; raises HTTP 503 with a clear message otherwise."""
    global _client, _client_key, GEMINI_MODEL
    reload_env()
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        raise HTTPException(503, "GEMINI_API_KEY is not set. Add it to .env and save the file.")
    configured_model = (os.getenv("GEMINI_MODEL") or "").strip()
    if configured_model:
        GEMINI_MODEL = configured_model
    from google import genai
    from google.genai import types

    if _client is None or _client_key != key:
        _client = genai.Client(api_key=key)
        _client_key = key
    config = types.GenerateContentConfig(
        temperature=0.2, response_mime_type="application/json" if json_mode else "text/plain")
    last_error: Exception | None = None
    for model in [GEMINI_MODEL] + [m for m in FALLBACK_MODELS if m != GEMINI_MODEL]:
        try:
            resp = _client.models.generate_content(model=model, contents=prompt, config=config)
        except Exception as exc:  # noqa: BLE001
            if "404" in str(exc) or "NOT_FOUND" in str(exc):
                last_error = exc
                continue  # model retired / unavailable -> try the next one
            raise HTTPException(503, f"Gemini request failed: {exc}") from exc
        GEMINI_MODEL = model  # remember the model that works
        return (resp.text or "").strip()
    raise HTTPException(503, f"Gemini request failed: {last_error}")


def gemini_json(prompt: str, schema: type[BaseModel]) -> Any:
    text = gemini(f"{prompt}\n\nReturn ONLY JSON matching this schema:\n{json.dumps(schema.model_json_schema())}")
    text = re.sub(r"^```(?:json)?|```$", "", (text or "").strip(), flags=re.M).strip()
    if not text:
        raise HTTPException(502, "The AI returned an empty response. Please try again.")
    try:
        return schema.model_validate_json(text)
    except ValidationError as exc:
        raise HTTPException(502, f"Gemini returned invalid JSON: {exc.errors()[:3]}") from exc


EXTRACT_PROMPT = """You are a business analyst at a software services company in India.
Extract structured requirements from the client text below.
Rules: only use facts in the text; never invent budget or timeline (use null);
budget_inr is a number in INR (1 lakh = 100000, 1 crore = 10000000);
timeline_days in calendar days (1 month = 30); feature complexity is low, medium or high;
list missing information needed for a reliable estimate and practical follow-up questions.

Client requirement:
\"\"\"{text}\"\"\""""


# --------------------------------------------------------------------------- input validation helpers (Module 1 -> Module 2)


def parse_client_inputs(min_lakh: str, max_lakh: str, delivery: str) -> dict[str, Any]:
    """Validate the optional budget range (in lakh) and expected delivery date from the form."""
    def lakh(value: str, label: str) -> float | None:
        if not value.strip():
            return None
        try:
            amount = float(value)
        except ValueError as exc:
            raise HTTPException(400, f"{label} must be a number (in lakh).") from exc
        if amount <= 0 or amount > 100000:
            raise HTTPException(400, f"{label} must be between 0 and 1,00,000 lakh.")
        return round(amount * 100000)

    budget_min, budget_max = lakh(min_lakh, "Minimum budget"), lakh(max_lakh, "Maximum budget")
    if budget_min and budget_max and budget_min > budget_max:
        raise HTTPException(400, "Minimum budget cannot be more than the maximum budget.")
    due = None
    if delivery.strip():
        try:
            due = date.fromisoformat(delivery.strip())
        except ValueError as exc:
            raise HTTPException(400, "Expected delivery date must be a valid date.") from exc
        if due <= date.today():
            raise HTTPException(400, "Expected delivery date must be in the future.")
    parts = []
    if budget_min or budget_max:
        rng = " to ".join(f"INR {v:,}" for v in (budget_min, budget_max) if v)
        parts.append(f"Budget range: {rng}.")
    if due:
        parts.append(f"Expected delivery date: {due.isoformat()} ({(due - date.today()).days} days from today).")
    return {"budget_min": budget_min, "budget_max": budget_max,
            "delivery_date": due.isoformat() if due else None,
            "timeline_days": (due - date.today()).days if due else None, "summary": " ".join(parts)}


def apply_client_inputs(ext: Extraction, inputs: dict[str, Any]) -> None:
    """Explicit form values override what the AI extracted from the documents."""
    if inputs["budget_min"] or inputs["budget_max"]:
        ext.budget_inr = float(inputs["budget_max"] or inputs["budget_min"])  # upper bound = client's ceiling
        ext.missing_fields = [m for m in ext.missing_fields if "budget" not in m.lower()]
    if inputs["timeline_days"]:
        ext.timeline_days = inputs["timeline_days"]
        ext.missing_fields = [m for m in ext.missing_fields
                              if not any(w in m.lower() for w in ("timeline", "deadline", "delivery date", "launch"))]


# --------------------------------------------------------------------------- API
class LoginIn(BaseModel):
    email: str
    password: str


class RegisterIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    company: str = Field(min_length=2, max_length=200)
    email: str = Field(min_length=5, max_length=200, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=6, max_length=100)


class ScopeIn(BaseModel):
    change_text: str = Field(min_length=5, max_length=10000)


class ReviewIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    comment: str = Field(default="", max_length=3000)


class CommentIn(BaseModel):
    text: str = Field(min_length=1, max_length=3000)


class Module2In(BaseModel):
    requirements: Extraction
    project_title: str = Field(default="Standalone Estimation", min_length=1, max_length=200)
    client_name: str = Field(default="Prospective Client", min_length=1, max_length=200)
    hourly_rate: float = Field(default=HOURLY_RATE, gt=0, le=100000)
    use_ai: bool = True
    save_as_lead: bool = False


class ReestimateIn(BaseModel):
    hourly_rate: float = Field(default=HOURLY_RATE, gt=0, le=100000)
    use_ai: bool = True
    requirements: Extraction | None = None


INTERNAL_KEYS = ("recommendation", "scope_changes", "estimation_report")


def client_view(lead: dict[str, Any]) -> dict[str, Any]:
    """What a client may see: their analysis and estimate, not internal profitability, rationale, or manager reports."""
    view = {k: v for k, v in lead.items() if k not in INTERNAL_KEYS}
    est = view.get("estimate") or {}
    view["estimate"] = {k: est[k] for k in ("hours", "cost", "team_size", "duration_days", "breakdown") if k in est}
    feas = view.get("feasibility") or {}
    view["feasibility"] = {k: feas[k] for k in ("technical", "budget", "timeline", "overall", "notes") if k in feas}
    if lead.get("status") != "APPROVED":
        view["proposal"] = None
    return view


def session_for(user: dict[str, Any]) -> dict[str, Any]:
    token = secrets.token_urlsafe(32)
    with db() as conn:
        conn.execute("INSERT INTO sessions VALUES (?, ?, ?)", (token, user["id"], datetime.now().isoformat()))
    return {"token": token, "user": {k: user[k] for k in ("id", "email", "name", "company", "role")}}


@app.post("/api/login")
def login(body: LoginIn) -> dict[str, Any]:
    with db() as conn:
        row = conn.execute("SELECT * FROM users WHERE email = ?", (body.email.lower().strip(),)).fetchone()
    if row is None or not check_pw(body.password, row["pw_hash"]):
        raise HTTPException(401, "Invalid email or password.")
    return session_for(dict(row))


@app.post("/api/register")
def register(body: RegisterIn) -> dict[str, Any]:
    """Self-registration always creates a CLIENT account."""
    try:
        user = create_user(body.email, body.password, body.name, body.company, "client")
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "An account with this email already exists.") from exc
    return session_for(user)


@app.post("/api/logout")
def logout(authorization: str | None = Header(default=None)) -> dict[str, str]:
    with db() as conn:
        conn.execute("DELETE FROM sessions WHERE token = ?", ((authorization or "").removeprefix("Bearer ").strip(),))
    return {"status": "ok"}


@app.get("/api/me")
def me(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
    return user


@app.post("/api/leads")
async def submit_lead(
    project_title: str = Form(..., min_length=1, max_length=200),
    notes: str = Form(default="", max_length=5000),
    client_name: str = Form(default="", max_length=200),
    budget_min_lakh: str = Form(default="", max_length=20),
    budget_max_lakh: str = Form(default="", max_length=20),
    delivery_date: str = Form(default="", max_length=10),
    files: list[UploadFile] = File(default=[]),
    user: dict[str, Any] = Depends(current_user),
) -> dict[str, Any]:
    """Upload requirement document(s) -> text extraction -> Gemini analysis -> estimate.

    Optional form inputs (budget range in lakh, expected delivery date) take precedence over values
    the AI finds in the documents.
    """
    inputs = parse_client_inputs(budget_min_lakh, budget_max_lakh, delivery_date)
    texts, names = [], []
    for upload in files:
        data = await upload.read()
        if len(data) > MAX_FILE_BYTES:
            raise HTTPException(400, f"{upload.filename} is larger than 5 MB.")
        if data:
            texts.append(f"--- {upload.filename} ---\n{extract_text(upload.filename or '', data)}")
            names.append(upload.filename)
    if notes.strip():
        texts.append(f"--- Additional notes ---\n{notes}")
    if inputs["summary"]:
        texts.append(f"--- Client-provided details ---\n{inputs['summary']}")
    requirement = "\n\n".join(texts).strip()[:20000]
    if len(requirement) < 20:
        raise HTTPException(400, "Upload at least one document with readable text (or add notes).")

    ext: Extraction = gemini_json(EXTRACT_PROMPT.format(text=requirement), Extraction)
    apply_client_inputs(ext, inputs)
    is_client = user["role"] == "client"
    resolved_client = user["company"] if is_client else (client_name or "Walk-in client")
    m2 = run_module2(
        ext,
        project_title=project_title,
        client_name=resolved_client,
        hourly_rate=HOURLY_RATE,
        use_ai=True,
        gemini_json_fn=gemini_json,
    )
    lead = {
        "id": uuid.uuid4().hex[:10],
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "owner_id": user["id"] if is_client else None,
        "client_name": resolved_client,
        "submitted_by": user["name"],
        "project_title": project_title,
        "documents": names,
        "client_inputs": {k: inputs[k] for k in ("budget_min", "budget_max", "delivery_date")},
        "requirement_text": requirement,
        "extraction": m2["extraction"],
        "estimate": m2["estimate"],
        "feasibility": m2["feasibility"],
        "recommendation": m2["recommendation"],
        "estimation_report": m2["estimation_report"],
        "status": "PENDING_REVIEW",
        "comments": [],
        "scope_changes": [],
        "proposal": None,
    }
    save_lead(lead)
    return client_view(lead) if is_client else lead


@app.get("/api/leads")
def list_leads(user: dict[str, Any] = Depends(current_user)) -> list[dict[str, Any]]:
    with db() as conn:
        rows = conn.execute("SELECT data FROM leads ORDER BY created_at DESC").fetchall()
    out = []
    for r in rows:
        lead = json.loads(r["data"])
        if user["role"] == "client" and lead.get("owner_id") != user["id"]:
            continue
        item = {k: lead.get(k) for k in ("id", "client_name", "project_title", "created_at", "status")}
        item |= {"estimated_cost": lead["estimate"]["cost"], "hours": lead["estimate"]["hours"],
                 "duration_days": lead["estimate"]["duration_days"], "feasibility": lead["feasibility"]["overall"],
                 "documents": len(lead.get("documents", [])), "comments": len(lead.get("comments", [])),
                 "project_type": lead["extraction"].get("project_type")}
        if user["role"] == "company":
            item |= {"category": lead["recommendation"]["category"], "score": lead["recommendation"]["score"]}
        out.append(item)
    return out


@app.get("/api/leads/{lead_id}")
def get_lead(lead_id: str, user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
    lead = load_lead(lead_id, user)
    return client_view(lead) if user["role"] == "client" else lead


@app.post("/api/leads/{lead_id}/review")
def review(lead_id: str, body: ReviewIn, user: dict[str, Any] = Depends(company_only)) -> dict[str, Any]:
    lead = load_lead(lead_id)
    lead["status"] = "APPROVED" if body.decision == "approve" else "REJECTED"
    lead["comments"].append({"author": user["name"], "role": "company", "at": datetime.now().isoformat(timespec="seconds"),
                             "text": (("Approved" if body.decision == "approve" else "Not taken forward")
                                      + (f": {body.comment}" if body.comment.strip() else "."))})
    save_lead(lead)
    return lead


@app.post("/api/leads/{lead_id}/comments")
def comment(lead_id: str, body: CommentIn, user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
    lead = load_lead(lead_id, user)
    lead["comments"].append({"author": user["name"], "role": user["role"],
                             "at": datetime.now().isoformat(timespec="seconds"), "text": body.text})
    save_lead(lead)
    return client_view(lead) if user["role"] == "client" else lead


@app.post("/api/leads/{lead_id}/scope-change")
def scope_change(lead_id: str, body: ScopeIn, user: dict[str, Any] = Depends(company_only)) -> dict[str, Any]:
    lead = load_lead(lead_id)
    current = [f["name"] for f in lead["extraction"]["features"]]
    diff: ScopeDiff = gemini_json(
        "Compare the approved project scope with a client change request. Identify features that are added, "
        "removed, or modified (give complexity low/medium/high for added and modified). Only report real changes.\n"
        f"Approved features: {json.dumps(current)}\nChange request:\n\"\"\"{body.change_text}\"\"\"", ScopeDiff)
    added = sum(COMPLEXITY_HOURS.get(f.complexity.lower(), 36) for f in diff.added)
    modified = 0.5 * sum(COMPLEXITY_HOURS.get(f.complexity.lower(), 36) for f in diff.modified)
    removed = 0.7 * 36 * len(diff.removed)
    hours = round((added + modified - removed) * 1.35)
    team = lead["estimate"]["team_size"]
    days = math.ceil(hours / (6 * team * 0.8) * 7 / 5) if hours > 0 else 0
    ratio = hours / lead["estimate"]["hours"]
    severity = "CRITICAL" if ratio >= 0.5 else "HIGH" if ratio >= 0.25 else "MEDIUM" if ratio >= 0.1 else "LOW"
    change = {"id": uuid.uuid4().hex[:8], "created_at": datetime.now().isoformat(timespec="seconds"),
              "change_text": body.change_text, "diff": diff.model_dump(), "additional_hours": hours,
              "additional_cost": round(hours * HOURLY_RATE), "additional_days": days, "severity": severity,
              "status": "PENDING"}
    lead["scope_changes"].insert(0, change)
    save_lead(lead)
    return change


@app.post("/api/leads/{lead_id}/scope-change/{change_id}/{decision}")
def decide_scope(lead_id: str, change_id: str, decision: str,
                 user: dict[str, Any] = Depends(company_only)) -> dict[str, Any]:
    if decision not in ("approve", "reject"):
        raise HTTPException(400, "decision must be approve or reject")
    lead = load_lead(lead_id)
    change = next((c for c in lead["scope_changes"] if c["id"] == change_id), None)
    if change is None or change["status"] != "PENDING":
        raise HTTPException(400, "Change not found or already decided")
    change["status"] = "APPROVED" if decision == "approve" else "REJECTED"
    if decision == "approve":  # update scope + estimate + estimation report
        removed = {n.lower() for n in change["diff"]["removed"]}
        feats = [f for f in lead["extraction"]["features"] if f["name"].lower() not in removed]
        feats += change["diff"]["added"]
        lead["extraction"]["features"] = feats
        rate = lead["estimate"].get("hourly_rate", HOURLY_RATE)
        for key, add in (("hours", "additional_hours"), ("cost", "additional_cost"), ("duration_days", "additional_days")):
            lead["estimate"][key] += change[add]
        if "pert" in lead["estimate"]:
            lead["estimate"]["pert"]["likely_hours"] = lead["estimate"]["hours"]
            lead["estimate"]["pert"]["cost_expected"] = lead["estimate"]["cost"]
            lead["estimate"]["pert"]["optimistic_hours"] = round(lead["estimate"]["hours"] * 0.85)
            lead["estimate"]["pert"]["pessimistic_hours"] = round(lead["estimate"]["hours"] * 1.25)
            lead["estimate"]["pert"]["cost_min"] = round(lead["estimate"]["pert"]["optimistic_hours"] * rate)
            lead["estimate"]["pert"]["cost_max"] = round(lead["estimate"]["pert"]["pessimistic_hours"] * rate)
        lead["estimation_report"] = generate_estimation_report(
            project_title=lead["project_title"],
            client_name=lead["client_name"],
            extraction=lead["extraction"],
            est=lead["estimate"],
            feas=lead["feasibility"],
            rec=lead["recommendation"],
        )
    save_lead(lead)
    return lead


@app.post("/api/module2/estimate")
def module2_standalone(body: Module2In, user: dict[str, Any] = Depends(company_only)) -> dict[str, Any]:
    """Standalone Module 2 endpoint: accepts Module 1 Extraction JSON -> estimation, feasibility & report."""
    m2 = run_module2(
        body.requirements,
        project_title=body.project_title,
        client_name=body.client_name,
        hourly_rate=body.hourly_rate,
        use_ai=body.use_ai,
        gemini_json_fn=gemini_json,
    )
    if body.save_as_lead:
        lead = {
            "id": uuid.uuid4().hex[:10],
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "owner_id": None,
            "client_name": body.client_name,
            "submitted_by": user["name"],
            "project_title": body.project_title,
            "documents": ["Module 1 JSON"],
            "client_inputs": {"budget_min": None, "budget_max": None, "delivery_date": None},
            "requirement_text": m2["extraction"].get("summary", ""),
            "extraction": m2["extraction"],
            "estimate": m2["estimate"],
            "feasibility": m2["feasibility"],
            "recommendation": m2["recommendation"],
            "estimation_report": m2["estimation_report"],
            "status": "PENDING_REVIEW",
            "comments": [],
            "scope_changes": [],
            "proposal": None,
        }
        save_lead(lead)
        m2["lead_id"] = lead["id"]
    return m2


@app.post("/api/leads/{lead_id}/reestimate")
def reestimate_lead(lead_id: str, body: ReestimateIn, user: dict[str, Any] = Depends(company_only)) -> dict[str, Any]:
    """Re-run Module 2 estimation, feasibility, and report for an existing lead."""
    lead = load_lead(lead_id)
    ext = body.requirements or Extraction.model_validate(lead["extraction"])
    m2 = run_module2(
        ext,
        project_title=lead["project_title"],
        client_name=lead["client_name"],
        hourly_rate=body.hourly_rate,
        use_ai=body.use_ai,
        gemini_json_fn=gemini_json,
    )
    lead["extraction"] = m2["extraction"]
    lead["estimate"] = m2["estimate"]
    lead["feasibility"] = m2["feasibility"]
    lead["recommendation"] = m2["recommendation"]
    lead["estimation_report"] = m2["estimation_report"]
    save_lead(lead)
    return lead


@app.post("/api/leads/{lead_id}/estimation-report")
def estimation_report(lead_id: str, user: dict[str, Any] = Depends(company_only)) -> dict[str, Any]:
    """Generate or refresh the Manager Estimation & Feasibility Report for an existing lead."""
    lead = load_lead(lead_id)
    lead["estimation_report"] = generate_estimation_report(
        project_title=lead["project_title"],
        client_name=lead["client_name"],
        extraction=lead["extraction"],
        est=lead["estimate"],
        feas=lead["feasibility"],
        rec=lead["recommendation"],
    )
    save_lead(lead)
    return lead


@app.post("/api/leads/{lead_id}/proposal")
def proposal(lead_id: str, user: dict[str, Any] = Depends(company_only)) -> dict[str, Any]:
    lead = load_lead(lead_id)
    est = lead["estimate"]
    lead["proposal"] = gemini(
        "Write a concise, professional project proposal in Markdown for the client below. Sections: Overview, Scope "
        "(feature list), Deliverables, Technology, Timeline, Estimated Effort & Cost, Assumptions, Exclusions, "
        "Validity (30 days), Approval. Use ONLY these numbers: "
        f"cost INR {est['cost']:,}, effort {est['hours']} hours, team of {est['team_size']}, "
        f"duration {est['duration_days']} calendar days.\n"
        + json.dumps({"client": lead["client_name"], "project": lead["project_title"],
                      "summary": lead["extraction"]["summary"], "features": lead["extraction"]["features"],
                      "technologies": lead["extraction"]["technologies"],
                      "integrations": lead["extraction"]["integrations"]}),
        json_mode=False)
    save_lead(lead)
    return lead


@app.get("/api/health")
def health() -> dict[str, Any]:
    reload_env()
    model = (os.getenv("GEMINI_MODEL") or "").strip() or GEMINI_MODEL
    return {"status": "ok", "gemini_key_configured": bool(os.getenv("GEMINI_API_KEY", "").strip()),
            "model": model}


seed_users()

# MODULE4 HOOK (1 of 3): workflow automation and change management, see module4/README.md
import module4  # noqa: E402

module4.install(app, module4.Host(
    db=db, current_user=current_user, estimate=estimate, feasibility=feasibility, recommend=recommend,
    extract_text=extract_text, gemini=gemini, gemini_json=gemini_json, Extraction=Extraction, Feature=Feature,
    hourly_rate=HOURLY_RATE, complexity_hours=COMPLEXITY_HOURS, create_user=create_user))

app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(BASE / "static" / "index.html")
