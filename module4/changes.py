"""Change management: baselines, scope-change analysis, impact, approval policy and applying approved changes."""
from __future__ import annotations

import hashlib
import math
import uuid
from datetime import date, timedelta
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, Field

from . import config, host, llm, nlp, store
from .db import jd, jl, one, rows

CLIENT_SOURCES = ("client", "client_document")


class Item(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    complexity: str = Field(default="medium", pattern="^(low|medium|high)$")
    was: str | None = None
    why: str = Field(default="", max_length=400)


class ChangeDiff(BaseModel):
    added: list[Item] = Field(default_factory=list, max_length=30)
    removed: list[Item] = Field(default_factory=list, max_length=30)
    modified: list[Item] = Field(default_factory=list, max_length=30)
    integrations_added: list[str] = Field(default_factory=list, max_length=15)
    integrations_removed: list[str] = Field(default_factory=list, max_length=15)
    budget_inr: float | None = Field(default=None, ge=0, le=1e10)
    timeline_days: int | None = Field(default=None, ge=1, le=3650)
    warnings: list[str] = Field(default_factory=list, max_length=20)
    summary: str = Field(default="", max_length=800)
    confidence: float = Field(default=0.0, ge=0, le=1)
    engine: str = "offline"

    def is_empty(self) -> bool:
        return not (self.added or self.removed or self.modified or self.integrations_added or self.integrations_removed
                    or self.budget_inr is not None or self.timeline_days is not None)


# ------------------------------------------------------------------ scope and baselines
def scope_of(lead: dict[str, Any]) -> dict[str, Any]:
    x = lead["extraction"]
    return {"features": [{"name": f["name"], "complexity": (f.get("complexity") or "medium").lower()}
                         for f in x.get("features", [])],
            "integrations": list(x.get("integrations", [])), "technologies": list(x.get("technologies", []))}


def apply_diff(scope: dict[str, Any], diff: ChangeDiff) -> dict[str, Any]:
    removed = {nlp.norm(i.name) for i in diff.removed}
    features = [dict(f) for f in scope["features"] if nlp.norm(f["name"]) not in removed]
    for item in diff.modified:
        for f in features:
            if nlp.norm(f["name"]) == nlp.norm(item.name):
                f["complexity"] = item.complexity
    have = {nlp.norm(f["name"]) for f in features}
    for item in diff.added:
        if nlp.norm(item.name) not in have:
            features.append({"name": item.name, "complexity": item.complexity})
            have.add(nlp.norm(item.name))
    gone = {nlp.norm(n) for n in diff.integrations_removed}
    integrations = [i for i in scope["integrations"] if nlp.norm(i) not in gone]
    for name in diff.integrations_added:
        if nlp.norm(name) not in {nlp.norm(i) for i in integrations}:
            integrations.append(name)
    return {"features": features, "integrations": integrations, "technologies": scope["technologies"]}


def _snapshot(estimate: dict[str, Any]) -> dict[str, Any]:
    return {k: estimate[k] for k in ("hours", "cost", "duration_days", "team_size")}


def baselines(conn, lead_id: str) -> list[dict[str, Any]]:
    out = rows(conn.execute("SELECT * FROM m4_baselines WHERE lead_id = ? ORDER BY version", (lead_id,)))
    for b in out:
        b["scope"], b["estimate"] = jl(b["scope"]), jl(b["estimate"])
    return out


def current_baseline(conn, lead_id: str) -> dict[str, Any] | None:
    found = baselines(conn, lead_id)
    return found[-1] if found else None


def original_baseline(conn, lead_id: str) -> dict[str, Any] | None:
    found = baselines(conn, lead_id)
    return found[0] if found else None


def ensure_baseline(conn, lead: dict[str, Any], source: str = "approval", change_id: str | None = None) -> dict[str, Any]:
    """Freeze the agreed scope and estimate: version 1 at approval, +1 for every approved change."""
    existing = baselines(conn, lead["id"])
    if existing and source != "change":
        return existing[-1]
    x = lead["extraction"]
    conn.execute("INSERT INTO m4_baselines VALUES (?,?,?,?,?,?,?,?,?)",
                 (lead["id"], existing[-1]["version"] + 1 if existing else 1, store.iso(), source, change_id,
                  jd(scope_of(lead)), jd(_snapshot(lead["estimate"])), x.get("budget_inr"), x.get("timeline_days")))
    return baselines(conn, lead["id"])[-1]


def creep(conn, lead: dict[str, Any]) -> dict[str, Any] | None:
    base = original_baseline(conn, lead["id"])
    if not base:
        return None
    cur, orig = lead["estimate"], base["estimate"]

    def pct(now: float, was: float) -> float:
        return round((now - was) / was * 100, 1) if was else 0.0

    changes = rows(conn.execute("SELECT status, impact FROM m4_changes WHERE lead_id = ?", (lead["id"],)))
    open_ = [c for c in changes if c["status"] in config.OPEN_CHANGE_STATUSES]
    threshold = store.rule(conn, "change_approval")["params"]["creep_threshold"] * 100
    hours_pct = pct(cur["hours"], orig["hours"])
    return {"baseline_version": current_baseline(conn, lead["id"])["version"], "original": orig,
            "current": _snapshot(cur), "hours_pct": hours_pct, "cost_pct": pct(cur["cost"], orig["cost"]),
            "duration_pct": pct(cur["duration_days"], orig["duration_days"]), "threshold_pct": round(threshold, 1),
            "approved_changes": sum(1 for c in changes if c["status"] == "APPROVED"), "open_changes": len(open_),
            "pending_hours": sum((jl(c["impact"], {}).get("delta") or {}).get("hours", 0) for c in open_),
            "features_original": len(base["scope"]["features"]), "features_now": len(lead["extraction"]["features"]),
            "level": "RED" if hours_pct >= threshold else "AMBER" if hours_pct >= 10 else "GREEN"}


# ------------------------------------------------------------------ analysis (offline engine, optional Gemini refinement)
def describe(diff: ChangeDiff) -> str:
    def names(items: list[Item]) -> str:
        return ", ".join(i.name for i in items[:3]) + ("..." if len(items) > 3 else "")

    bits = []
    if diff.added:
        bits.append(f"adds {len(diff.added)} feature(s) ({names(diff.added)})")
    if diff.modified:
        bits.append(f"changes {len(diff.modified)} feature(s) ({names(diff.modified)})")
    if diff.removed:
        bits.append(f"removes {len(diff.removed)} feature(s) ({names(diff.removed)})")
    if diff.integrations_added:
        bits.append("adds integration(s): " + ", ".join(diff.integrations_added[:3]))
    if diff.integrations_removed:
        bits.append("removes integration(s): " + ", ".join(diff.integrations_removed[:3]))
    if diff.budget_inr is not None:
        bits.append(f"sets the client budget to INR {diff.budget_inr:,.0f}")
    if diff.timeline_days is not None:
        bits.append(f"moves the client's delivery window to {diff.timeline_days} days")
    return ("This request " + "; ".join(bits) + ".") if bits else "No scope change identified."


def _today() -> date:
    return store.now().date()


def _resolve_constraints(off: dict[str, Any], lead: dict[str, Any]) -> tuple[float | None, int | None, list[str]]:
    x, notes = lead["extraction"], []
    created = date.fromisoformat(lead["created_at"][:10])
    budget = timeline = None
    if (b := off.get("budget")):
        if b["mode"] == "abs":
            budget = b["value"]
        elif x.get("budget_inr"):
            budget = max(0.0, x["budget_inr"] + b["value"])
        else:
            notes.append("Budget change ignored: the original budget is unknown.")
    if (t := off.get("timeline")):
        if t["mode"] == "date":
            timeline = (date.fromisoformat(t["date"]) - created).days
        elif t["mode"] == "window":
            timeline = (_today() - created).days + t["days"]
        elif x.get("timeline_days"):
            timeline = x["timeline_days"] + t["days"]
        else:
            notes.append("Timeline shift ignored: the original timeline is unknown.")
        timeline = None if timeline is None else max(1, timeline)
    return budget, timeline, notes


def _item(raw: dict[str, Any]) -> Item:
    level = raw.get("complexity") if raw.get("complexity") in nlp.LEVELS else "medium"
    return Item(name=raw["name"][:120], complexity=level, was=raw.get("was"), why=(raw.get("why") or "")[:400])


def _from_offline(off: dict[str, Any], lead: dict[str, Any]) -> ChangeDiff:
    budget, timeline, notes = _resolve_constraints(off, lead)
    diff = ChangeDiff(added=[_item(i) for i in off["added"]][:30], removed=[_item(i) for i in off["removed"]][:30],
                      modified=[_item(i) for i in off["modified"]][:30], integrations_added=off["integrations_added"][:15],
                      integrations_removed=off["integrations_removed"][:15], budget_inr=budget, timeline_days=timeline,
                      warnings=(off["warnings"] + notes)[:20],
                      confidence=off["confidence"] or (0.6 if budget is not None or timeline is not None else 0.0))
    diff.summary = describe(diff)
    return diff


def _from_llm(res: llm.LLMDiff, lead: dict[str, Any], fallback: ChangeDiff) -> ChangeDiff | None:
    scope = scope_of(lead)
    names = [f["name"] for f in scope["features"]]
    level = {f["name"]: f["complexity"] for f in scope["features"]}
    clean = lambda c: c.lower() if c.lower() in nlp.LEVELS else "medium"  # noqa: E731
    added, modified, removed, warnings = [], [], [], []
    for it in res.added:
        match, score = nlp.best_match(it.name, names)
        if match and score >= nlp.DUPLICATE:
            warnings.append(f'"{it.name}" is already in scope as "{match}".')
        elif match and score >= nlp.MATCH:
            modified.append(Item(name=match, complexity=level[match], was=level[match], why="AI: extends an existing feature"))
        else:
            added.append(Item(name=it.name[:120], complexity=clean(it.complexity), why="AI: new request"))
    for it in res.modified:
        match, score = nlp.best_match(it.name, names)
        if match and score >= nlp.MATCH:
            modified.append(Item(name=match, complexity=clean(it.complexity), was=level[match], why="AI: changes an existing feature"))
        else:
            warnings.append(f'Could not map "{it.name}" to an approved feature.')
    for name in res.removed:
        match, score = nlp.best_match(name, names)
        if match and score >= nlp.MATCH:
            removed.append(Item(name=match, complexity=level[match], why="AI: removed by the client"))
        else:
            warnings.append(f'Could not find "{name}" in the approved scope.')
    budget = res.new_budget_inr if res.new_budget_inr else fallback.budget_inr
    timeline = fallback.timeline_days
    x = lead["extraction"]
    if res.deadline_shift_days and x.get("timeline_days"):
        timeline = max(1, x["timeline_days"] + res.deadline_shift_days)
    diff = ChangeDiff(added=added[:30], removed=removed[:30], modified=modified[:30],
                      integrations_added=[n[:80] for n in res.integrations_added][:15],
                      integrations_removed=[n[:80] for n in res.integrations_removed][:15], budget_inr=budget,
                      timeline_days=timeline, warnings=warnings[:20], confidence=0.85, engine="gemini")
    diff.summary = (res.summary or describe(diff))[:800]
    return None if diff.is_empty() else diff


def analyze(text: str, lead: dict[str, Any], *, mode: str = "incremental", use_llm: bool = True) -> ChangeDiff:
    scope = scope_of(lead)
    off = nlp.analyze(text, scope["features"], scope["integrations"], mode=mode, today=_today())
    diff = _from_offline(off, lead)
    if use_llm and llm.enabled():
        res = llm.diff(text, [f["name"] for f in scope["features"]], scope["integrations"])
        if res is not None and res.is_scope_change and (merged := _from_llm(res, lead, diff)):
            return merged
    return diff


def normalize_diff(lead: dict[str, Any], diff: ChangeDiff) -> ChangeDiff:
    """Validate an edited diff: removed and modified items must exist in the approved scope; names are snapped to it."""
    scope = scope_of(lead)
    names = [f["name"] for f in scope["features"]]
    level = {f["name"]: f["complexity"] for f in scope["features"]}

    def snap(item: Item, keep_level: bool) -> Item:
        match, score = nlp.best_match(item.name, names)
        if not match or score < nlp.MATCH:
            raise HTTPException(422, f"'{item.name}' is not in the approved scope.")
        return item.model_copy(update={"name": match, "was": level[match],
                                       "complexity": item.complexity if keep_level else level[match]})

    def snap_integration(name: str) -> str:
        match, score = nlp.best_match(name, scope["integrations"])
        if not match or score < nlp.MATCH:
            raise HTTPException(422, f"Integration '{name}' is not in the approved scope.")
        return match

    fixed = diff.model_copy(update={
        "removed": [snap(i, False) for i in diff.removed], "modified": [snap(i, True) for i in diff.modified],
        "integrations_removed": [snap_integration(n) for n in diff.integrations_removed]})
    fixed.summary = diff.summary or describe(fixed)
    return fixed


# ------------------------------------------------------------------ impact and approval policy
def _features(items: list[dict[str, Any]]) -> list:
    return [host.get().Feature(name=f["name"], complexity=f["complexity"]) for f in items]


def compute_impact(conn, lead: dict[str, Any], diff: ChangeDiff) -> dict[str, Any]:
    """Cost, effort and timeline impact. Additions cost 100% of their effort, removals recover only part of it."""
    H = host.get()
    scope, final = scope_of(lead), apply_diff(scope_of(lead), diff)
    rework = [H.Feature(name=f"Rework: {m.name}", complexity=config.REWORK_COMPLEXITY[m.complexity]) for m in diff.modified]
    base_est = H.estimate(_features(scope["features"]), scope["integrations"])
    gross = apply_diff(scope, ChangeDiff(added=diff.added, modified=diff.modified, integrations_added=diff.integrations_added))
    add_est = H.estimate(_features(gross["features"]) + rework, gross["integrations"])
    shrunk = apply_diff(scope, ChangeDiff(removed=diff.removed, integrations_removed=diff.integrations_removed))
    rem_est = H.estimate(_features(shrunk["features"]), shrunk["integrations"])
    final_est = H.estimate(_features(final["features"]) + rework, final["integrations"])
    recovery = config.REMOVAL_RECOVERY

    def part(key: str) -> float:
        return (add_est[key] - base_est[key]) - recovery * (base_est[key] - rem_est[key])

    dh, dd = round(part("hours")), round(part("duration_days"))
    dc = round(dh * H.hourly_rate)
    stored = lead["estimate"]
    before = _snapshot(stored)
    after = {"hours": max(1, before["hours"] + dh), "cost": max(1, before["cost"] + dc),
             "duration_days": max(1, before["duration_days"] + dd), "team_size": final_est["team_size"]}
    after["breakdown"] = {**final_est["breakdown"], "change_adjustments": after["hours"] - final_est["hours"]}

    ext = host.ext_of(lead)
    budget = diff.budget_inr if diff.budget_inr is not None else ext.budget_inr
    window = diff.timeline_days if diff.timeline_days is not None else ext.timeline_days
    ext_after = ext.model_copy(update={"features": _features(final["features"]), "integrations": final["integrations"],
                                       "budget_inr": budget, "timeline_days": window})
    feas_after = H.feasibility(ext_after, after)
    rec_after = H.recommend(feas_after, ext_after, after)
    rec_before = lead.get("recommendation") or {}

    gap = round(after["cost"] - budget) if budget else None
    over_before = bool(ext.budget_inr and before["cost"] > ext.budget_inr)
    budget_block = {"client_budget": budget, "gap": gap, "gap_pct": round(gap / budget * 100, 1) if budget else None,
                    "breach": bool(gap and gap > 0), "worsened": bool(gap and gap > 0 and (not over_before or dc > 0))}

    created = date.fromisoformat(lead["created_at"][:10])
    base = current_baseline(conn, lead["id"])
    start = date.fromisoformat((base["created_at"] if base else lead["created_at"])[:10])
    delivery = (lead.get("client_inputs") or {}).get("delivery_date")
    target = (created + timedelta(days=diff.timeline_days) if diff.timeline_days is not None
              else date.fromisoformat(delivery) if delivery else created + timedelta(days=window) if window else None)
    needed, needed_before = (math.ceil(e["duration_days"] * config.PROJECT_BUFFER) for e in (after, before))
    projected, projected_before = start + timedelta(days=needed), start + timedelta(days=needed_before)
    slip = max(0, (projected - target).days) if target else 0
    slip_before = max(0, (projected_before - target).days) if target else 0
    timeline_block = {"target_delivery": target.isoformat() if target else None, "projected_delivery": projected.isoformat(),
                      "projected_before": projected_before.isoformat(), "slip_days": slip, "slip_before": slip_before,
                      "risk": bool(slip and (slip > slip_before or dd > 0))}

    orig = original_baseline(conn, lead["id"])
    orig_hours = (orig["estimate"]["hours"] if orig else before["hours"]) or 1
    change_ratio, cumulative = dh / orig_hours, (after["hours"] - orig_hours) / orig_hours
    severity = config.severity_for(max(abs(change_ratio), max(cumulative, 0)))
    params = store.rule(conn, "change_approval")["params"]
    reasons, flags = [], []
    if dh:
        reasons.append(f"{'Adds' if dh > 0 else 'Removes'} {abs(dh)} h ({abs(change_ratio):.0%} of the original effort).")
    if cumulative > 0:
        reasons.append(f"Cumulative creep after this change: {cumulative:.0%} (second-approver threshold "
                       f"{params['creep_threshold']:.0%}).")
    if budget_block["worsened"]:
        severity = config.severity_max(severity, "MEDIUM")
        flags.append("BUDGET")
        reasons.append(f"New cost exceeds the client's budget by INR {gap:,}.")
    if timeline_block["risk"]:
        severity = config.severity_max(severity, "MEDIUM")
        flags.append("DEADLINE")
        reasons.append(f"Projected delivery slips {slip} day(s) past the client's target.")
    second = severity in ("HIGH", "CRITICAL") or cumulative >= params["creep_threshold"]
    policy = {"severity": severity, "second_approver": second, "client_acceptance": severity != "LOW", "flags": flags,
              "reasons": reasons}
    return {
        "before": before, "after": after, "delta": {"hours": dh, "cost": dc, "duration_days": dd},
        "ratio": {"change": round(change_ratio, 3), "cumulative_after": round(cumulative, 3)},
        "feasibility": {"before": lead.get("feasibility"), "after": feas_after},
        "recommendation": {"before": {k: rec_before.get(k) for k in ("score", "category", "profit_margin")},
                           "after": {k: rec_after.get(k) for k in ("score", "category", "profit_margin")}},
        "budget": budget_block, "timeline": timeline_block, "policy": policy,
        "assumptions": [f"Added or changed scope costs 100% of its effort; removed scope recovers {recovery:.0%} (sunk work).",
                        "Each modified feature adds a rework allowance of about half its effort.",
                        "Numbers use the same estimation and feasibility formulas as the original estimate."]}


# ------------------------------------------------------------------ persistence
def _row(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    if raw:
        raw["diff"], raw["impact"] = jl(raw["diff"], {}), jl(raw["impact"], {})
    return raw


def get_change(conn, change_id: str) -> dict[str, Any]:
    found = _row(one(conn.execute("SELECT * FROM m4_changes WHERE id = ?", (change_id,))))
    if not found:
        raise HTTPException(404, "Change request not found")
    return found


def list_changes(conn, lead_id: str) -> list[dict[str, Any]]:
    return [_row(r) for r in rows(conn.execute("SELECT * FROM m4_changes WHERE lead_id = ? ORDER BY created_at DESC",
                                                (lead_id,)))]


def _actor(user: dict[str, Any] | None) -> tuple[str, str | None, str | None]:
    return (user["name"], user["role"], user["id"]) if user else ("Auto-detected", None, None)


def _save_analysis(conn, change_id: str, diff: ChangeDiff, impact: dict[str, Any]) -> None:
    conn.execute("UPDATE m4_changes SET diff = ?, impact = ?, severity = ?, updated_at = ? WHERE id = ?",
                 (jd(diff.model_dump()), jd(impact), impact["policy"]["severity"], store.iso(), change_id))


def create_change(conn, lead: dict[str, Any], *, text: str, source: str, user: dict[str, Any] | None, diff: ChangeDiff,
                  mode: str = "incremental", source_ref: str | None = None) -> dict[str, Any]:
    state = store.get_state(conn, lead["id"])
    if not state or state["stage"] not in config.CHANGE_STAGES or not current_baseline(conn, lead["id"]):
        raise HTTPException(409, "Scope changes can be raised once the lead is approved and has a baseline.")
    if diff.is_empty():
        raise HTTPException(422, "No scope, budget or timeline change could be identified. Describe what should "
                                 "change, for example: 'Add a loyalty points feature'.")
    impact = compute_impact(conn, lead, diff)
    name, role, uid = _actor(user)
    change_id = uuid.uuid4().hex[:8]
    by_company = role == "company"
    now = store.iso()
    conn.execute(
        "INSERT INTO m4_changes (id, lead_id, source, source_ref, text, mode, status, severity, created_at, created_by, "
        "created_by_id, created_by_role, analyst_id, analyst_name, diff, impact, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (change_id, lead["id"], source, source_ref, text[:10000], mode, "IN_REVIEW" if by_company else "DETECTED",
         impact["policy"]["severity"], now, name, uid, role, uid if by_company else None, name if by_company else None,
         jd(diff.model_dump()), jd(impact), now))
    store.log_event(conn, lead["id"], "change.created", f"Change request ({source.replace('_', ' ')}): {diff.summary}",
                    actor=name, role=role, visibility="client" if source in CLIENT_SOURCES else "internal",
                    data={"change_id": change_id, "severity": impact["policy"]["severity"]})
    change = get_change(conn, change_id)
    if by_company:
        _route_for_approval(conn, lead, change)
    else:
        _announce_detected(conn, lead, change)
    return change


def _announce_detected(conn, lead: dict[str, Any], change: dict[str, Any]) -> None:
    params = store.rule(conn, "change_approval")["params"]
    short = change["diff"].get("summary", "")
    store.add_task(conn, lead["id"], "triage_change", f"Triage possible scope change on {lead['project_title']}",
                   due=store.now() + store.hours(params["approver_sla_hours"]), ref_id=change["id"], detail=short,
                   rule_id="change_detection", key=f"triage:{change['id']}")
    store.notify(conn, store.company_ids(conn), lead["id"], "change_detected",
                 f"Possible scope change: {lead['project_title']}", short, tab="m4_changes", key=f"chg:{change['id']}:new")
    if change["created_by_role"] == "client":
        store.notify(conn, store.client_ids(lead), lead["id"], "change_received",
                     "We received your change request", "Our team will review it and share the impact on cost and time.",
                     tab="m4_changes", key=f"chg:{change['id']}:ack")


def _route_for_approval(conn, lead: dict[str, Any], change: dict[str, Any]) -> None:
    params = store.rule(conn, "change_approval")["params"]
    policy = change["impact"]["policy"]
    second = policy["second_approver"]
    store.add_task(conn, lead["id"], "approve_change",
                   f"{'Second approval needed' if second else 'Review change'}: {lead['project_title']}",
                   due=store.now() + store.hours(params["approver_sla_hours"]), priority="HIGH" if second else "NORMAL",
                   ref_id=change["id"], detail=change["diff"].get("summary", ""), rule_id="change_approval",
                   key=f"approve:{change['id']}")
    store.notify(conn, store.company_ids(conn, exclude=change["analyst_id"]), lead["id"], "approval_needed",
                 f"{policy['severity'].title()} change awaiting approval: {lead['project_title']}",
                 "; ".join(policy["reasons"][:2]), tab="m4_changes", key=f"chg:{change['id']}:approve")


def detect_from_message(conn, lead: dict[str, Any], comment: dict[str, Any]) -> dict[str, Any] | None:
    rule = store.rule(conn, "change_detection")
    state = store.get_state(conn, lead["id"])
    if not rule["enabled"] or not state or state["stage"] not in config.CHANGE_STAGES \
            or not current_baseline(conn, lead["id"]):
        return None
    probability, _ = nlp.signal(comment["text"], _today())
    if probability < rule["params"]["min_confidence"]:
        return None
    ref = f"msg:{lead['id']}:{comment['at']}:{hashlib.sha1(comment['text'].encode()).hexdigest()[:10]}"
    if conn.execute("SELECT 1 FROM m4_changes WHERE source_ref = ?", (ref,)).fetchone():
        return None
    diff = analyze(comment["text"], lead, use_llm=False)
    if diff.is_empty():
        return None
    diff.confidence = probability
    return create_change(conn, lead, text=comment["text"], source="client_message", user=None, diff=diff, source_ref=ref)


# ------------------------------------------------------------------ lifecycle transitions
def _lead_of(conn, change: dict[str, Any]) -> dict[str, Any]:
    return host.get_lead(conn, change["lead_id"])


def confirm(conn, change_id: str, user: dict[str, Any], diff: ChangeDiff | None = None) -> dict[str, Any]:
    change = get_change(conn, change_id)
    if change["status"] != "DETECTED":
        raise HTTPException(409, "Only changes awaiting triage can be confirmed.")
    lead = _lead_of(conn, change)
    if diff is not None:
        _save_analysis(conn, change_id, diff, compute_impact(conn, lead, diff))
    conn.execute("UPDATE m4_changes SET status = 'IN_REVIEW', analyst_id = ?, analyst_name = ?, updated_at = ? WHERE id = ?",
                 (user["id"], user["name"], store.iso(), change_id))
    store.log_event(conn, lead["id"], "change.triaged", "Change confirmed for review", actor=user["name"], role="company",
                    data={"change_id": change_id})
    change = get_change(conn, change_id)
    _route_for_approval(conn, lead, change)
    return change


def revise(conn, change_id: str, diff: ChangeDiff, user: dict[str, Any]) -> dict[str, Any]:
    change = get_change(conn, change_id)
    if change["status"] not in ("DETECTED", "IN_REVIEW"):
        raise HTTPException(409, "Only open changes can be edited.")
    lead = _lead_of(conn, change)
    diff = normalize_diff(lead, diff)
    if diff.is_empty():
        raise HTTPException(422, "The change is empty. Dismiss it instead.")
    _save_analysis(conn, change_id, diff, compute_impact(conn, lead, diff))
    conn.execute("UPDATE m4_changes SET analyst_id = ?, analyst_name = ? WHERE id = ?", (user["id"], user["name"], change_id))
    store.log_event(conn, lead["id"], "change.revised", "Impact recalculated after editing the change", actor=user["name"],
                    role="company", data={"change_id": change_id})
    return get_change(conn, change_id)


def dismiss(conn, change_id: str, reason: str, user: dict[str, Any]) -> dict[str, Any]:
    change = get_change(conn, change_id)
    if change["status"] != "DETECTED":
        raise HTTPException(409, "Only changes awaiting triage can be dismissed.")
    conn.execute("UPDATE m4_changes SET status = 'DISMISSED', decision_comment = ?, decided_by = ?, decided_by_id = ?, "
                 "decided_at = ?, updated_at = ? WHERE id = ?",
                 (reason, user["name"], user["id"], store.iso(), store.iso(), change_id))
    store.log_event(conn, change["lead_id"], "change.decided", f"Dismissed as not a scope change. {reason}".strip(),
                    actor=user["name"], role="company", data={"change_id": change_id})
    return get_change(conn, change_id)


def withdraw(conn, change_id: str, user: dict[str, Any]) -> dict[str, Any]:
    change = get_change(conn, change_id)
    if change["status"] not in config.OPEN_CHANGE_STATUSES:
        raise HTTPException(409, "This change is already closed.")
    if user["role"] != "company" and change["created_by_id"] != user["id"]:
        raise HTTPException(403, "Only the requester or the company can withdraw a change.")
    conn.execute("UPDATE m4_changes SET status = 'WITHDRAWN', updated_at = ? WHERE id = ?", (store.iso(), change_id))
    store.log_event(conn, change["lead_id"], "change.decided", "Change request withdrawn", actor=user["name"],
                    role=user["role"], visibility="client", data={"change_id": change_id})
    return get_change(conn, change_id)


def decide(conn, change_id: str, decision: str, comment: str, user: dict[str, Any]) -> dict[str, Any]:
    change = get_change(conn, change_id)
    if change["status"] != "IN_REVIEW":
        raise HTTPException(409, "Only changes in review can be decided.")
    policy = change["impact"]["policy"]
    if decision == "approve" and policy["second_approver"] and config.four_eyes() and change["analyst_id"] == user["id"]:
        raise HTTPException(403, "This is a major change: a second approver (not the analyst) must approve it.")
    lead = _lead_of(conn, change)
    now = store.iso()
    status = "REJECTED" if decision == "reject" else "AWAITING_CLIENT" if policy["client_acceptance"] else "APPROVED"
    conn.execute("UPDATE m4_changes SET status = ?, decided_by = ?, decided_by_id = ?, decided_at = ?, decision_comment = ?, "
                 "updated_at = ? WHERE id = ?", (status, user["name"], user["id"], now, comment, now, change_id))
    verb = {"REJECTED": "Rejected", "AWAITING_CLIENT": "Approved internally, awaiting client acceptance",
            "APPROVED": "Approved"}[status]
    store.log_event(conn, lead["id"], "change.decided", f"{verb}. {comment}".strip(), actor=user["name"], role="company",
                    visibility="client" if (change["created_by_role"] == "client" or status == "AWAITING_CLIENT")
                    else "internal",
                    data={"change_id": change_id, "status": status})
    change = get_change(conn, change_id)
    if status == "REJECTED":
        _mirror_legacy(conn, lead, change, "REJECTED")
        host.put_lead(conn, lead)
        if change["created_by_role"] == "client":
            store.notify(conn, store.client_ids(lead), lead["id"], "change_rejected", "Your change request was not approved",
                         comment or "Please contact the team for details.", tab="m4_changes",
                         key=f"chg:{change_id}:rejected", email=True)
    elif status == "AWAITING_CLIENT":
        _request_client_acceptance(conn, lead, change)
    else:
        apply_change(conn, change)
    return get_change(conn, change_id)


def _request_client_acceptance(conn, lead: dict[str, Any], change: dict[str, Any]) -> None:
    params = store.rule(conn, "change_approval")["params"]
    impact = change["impact"]
    due = store.now() + store.days(params["client_sla_days"])
    if lead.get("owner_id"):
        store.add_task(conn, lead["id"], "client_change_response", f"Review change request for {lead['project_title']}",
                       role="client", due=due, ref_id=change["id"], rule_id="change_approval",
                       detail=f"Impact: {impact['delta']['cost']:+,} INR, {impact['delta']['duration_days']:+d} days",
                       key=f"clientresp:{change['id']}")
        store.notify(conn, store.client_ids(lead), lead["id"], "change_for_acceptance",
                     f"Please review a change to {lead['project_title']}",
                     f"Cost {impact['delta']['cost']:+,} INR, timeline {impact['delta']['duration_days']:+d} days.",
                     tab="m4_changes", key=f"chg:{change['id']}:accept", email=True)
    else:
        store.add_task(conn, lead["id"], "offline_client_acceptance", f"Record client acceptance: {lead['project_title']}",
                       due=due, ref_id=change["id"], rule_id="change_approval", key=f"offline:{change['id']}",
                       detail="No client account is linked to this lead; record the client's decision manually.")


def client_respond(conn, change_id: str, accept: bool, comment: str, user: dict[str, Any]) -> dict[str, Any]:
    change = get_change(conn, change_id)
    if change["status"] != "AWAITING_CLIENT":
        raise HTTPException(409, "This change is not waiting for the client.")
    lead = _lead_of(conn, change)
    if user["role"] == "client" and lead.get("owner_id") != user["id"]:
        raise HTTPException(404, "Change request not found")
    now = store.iso()
    answer = "ACCEPTED_OFFLINE" if accept and user["role"] == "company" else "ACCEPTED" if accept else "DECLINED"
    conn.execute("UPDATE m4_changes SET client_response = ?, client_comment = ?, client_responded_at = ?, status = ?, "
                 "updated_at = ? WHERE id = ?", (answer, comment, now, "AWAITING_CLIENT" if accept else "DECLINED", now, change_id))
    store.log_event(conn, lead["id"], "change.decided", f"Client {'accepted' if accept else 'declined'} the change. {comment}".strip(),
                    actor=user["name"], role=user["role"], visibility="client", data={"change_id": change_id})
    change = get_change(conn, change_id)
    if accept:
        apply_change(conn, change)
    else:
        _mirror_legacy(conn, lead, change, "REJECTED")
        host.put_lead(conn, lead)
        store.notify(conn, store.company_ids(conn), lead["id"], "change_declined",
                     f"Client declined a change: {lead['project_title']}", comment, tab="m4_changes",
                     key=f"chg:{change_id}:declined")
    return get_change(conn, change_id)


def _mirror_legacy(conn, lead: dict[str, Any], change: dict[str, Any], status: str) -> None:
    """Keep the host's own scope_changes list in step (final states only, so its buttons never double-apply)."""
    diff, impact = change["diff"], change["impact"]
    lead.setdefault("scope_changes", []).insert(0, {
        "id": change["id"], "created_at": change["created_at"], "change_text": change["text"],
        "diff": {"added": [{"name": i["name"], "complexity": i["complexity"]} for i in diff.get("added", [])],
                 "removed": [i["name"] for i in diff.get("removed", [])],
                 "modified": [{"name": i["name"], "complexity": i["complexity"]} for i in diff.get("modified", [])],
                 "summary": diff.get("summary", "")},
        "additional_hours": impact["delta"]["hours"], "additional_cost": impact["delta"]["cost"],
        "additional_days": impact["delta"]["duration_days"], "severity": impact["policy"]["severity"], "status": status})


def apply_change(conn, change: dict[str, Any]) -> None:
    """Write an approved change into the lead: scope, estimate, feasibility, recommendation and a new baseline."""
    H = host.get()
    lead = _lead_of(conn, change)
    diff = ChangeDiff.model_validate(change["diff"])
    after = change["impact"]["after"]
    final = apply_diff(scope_of(lead), diff)
    ext = host.ext_of(lead)
    x = lead["extraction"]
    budget = diff.budget_inr if diff.budget_inr is not None else ext.budget_inr
    window = diff.timeline_days if diff.timeline_days is not None else ext.timeline_days
    ext_after = ext.model_copy(update={"features": _features(final["features"]), "integrations": final["integrations"],
                                       "budget_inr": budget, "timeline_days": window})
    feasibility = H.feasibility(ext_after, after)
    recommendation = H.recommend(feasibility, ext_after, after)
    previous = lead.get("recommendation") or {}
    recommendation["rationale"] = (f"{previous.get('rationale', '')} [Re-scored after approved change {change['id']}: "
                                   f"{previous.get('score')} -> {recommendation['score']}.]").strip()
    x["features"], x["integrations"] = final["features"], final["integrations"]
    if diff.budget_inr is not None:
        x["budget_inr"] = diff.budget_inr
    if diff.timeline_days is not None:
        x["timeline_days"] = diff.timeline_days
        lead.setdefault("client_inputs", {})["delivery_date"] = (
            date.fromisoformat(lead["created_at"][:10]) + timedelta(days=diff.timeline_days)).isoformat()
    lead["estimate"] = {k: after[k] for k in ("hours", "cost", "team_size", "duration_days", "breakdown")}
    lead["feasibility"], lead["recommendation"] = feasibility, recommendation
    _mirror_legacy(conn, lead, change, "APPROVED")
    host.put_lead(conn, lead)
    baseline = ensure_baseline(conn, lead, source="change", change_id=change["id"])
    conn.execute("UPDATE m4_changes SET status = 'APPROVED', applied_version = ?, updated_at = ? WHERE id = ?",
                 (baseline["version"], store.iso(), change["id"]))
    delta = change["impact"]["delta"]
    store.log_event(conn, lead["id"], "change.applied",
                    f"Change applied: baseline v{baseline['version']} ({delta['cost']:+,} INR, {delta['duration_days']:+d} days)",
                    visibility="client", data={"change_id": change["id"], "baseline": baseline["version"]})
    notice = f"Scope updated: cost {delta['cost']:+,} INR, timeline {delta['duration_days']:+d} days."
    store.notify(conn, store.client_ids(lead) + store.company_ids(conn), lead["id"], "change_applied",
                 f"Change approved: {lead['project_title']}", notice, tab="m4_changes", key=f"chg:{change['id']}:applied",
                 email=False)
    from . import proposals
    proposals.refresh_after_change(conn, lead, change)


# ------------------------------------------------------------------ presentation
STATUS_FOR_CLIENT = {"DETECTED": "Under review", "IN_REVIEW": "Under review", "AWAITING_CLIENT": "Needs your decision",
                     "APPROVED": "Approved", "REJECTED": "Not approved", "DECLINED": "Declined", "WITHDRAWN": "Withdrawn",
                     "DISMISSED": "Closed"}


def visible_to_client(change: dict[str, Any]) -> bool:
    if change["status"] in ("DISMISSED", "WITHDRAWN") and change["created_by_role"] != "client":
        return False
    return (change["created_by_role"] == "client"
            or change["status"] in ("AWAITING_CLIENT", "APPROVED", "DECLINED"))


def client_view(change: dict[str, Any]) -> dict[str, Any]:
    diff, impact = change["diff"], change["impact"]
    released = change["status"] in ("AWAITING_CLIENT", "APPROVED", "DECLINED")
    view = {"id": change["id"], "status": change["status"], "status_label": STATUS_FOR_CLIENT.get(change["status"], ""),
            "created_at": change["created_at"], "text": change["text"], "source": change["source"],
            "needs_response": change["status"] == "AWAITING_CLIENT", "decision_comment": change.get("decision_comment"),
            "client_response": change.get("client_response"), "client_comment": change.get("client_comment")}
    if released:
        view |= {"summary": diff.get("summary"), "added": [i["name"] for i in diff.get("added", [])],
                 "removed": [i["name"] for i in diff.get("removed", [])],
                 "modified": [i["name"] for i in diff.get("modified", [])],
                 "integrations_added": diff.get("integrations_added", []),
                 "integrations_removed": diff.get("integrations_removed", []),
                 "impact": {"before": impact["before"], "after": {k: impact["after"][k] for k in ("hours", "cost", "duration_days")},
                            "delta": impact["delta"],
                            "timeline": {k: impact["timeline"][k] for k in ("projected_delivery", "target_delivery", "slip_days")}}}
    return view


def document_markdown(lead: dict[str, Any], change: dict[str, Any]) -> str:
    diff, impact = change["diff"], change["impact"]
    b, a, d = impact["before"], impact["after"], impact["delta"]

    def bullets(title: str, items: list[str]) -> list[str]:
        return [f"**{title}**", *[f"- {i}" for i in items], ""] if items else []

    lines = [f"# Change Order {change['id']}: {lead['project_title']}",
             f"_Client: {lead['client_name']} - raised {change['created_at'][:10]} - status: {change['status'].replace('_', ' ').title()}_",
             "", "## Requested change", f"> {change['text'][:1500]}", "", "## Scope impact",
             *bullets("Added", [f"{i['name']} ({i['complexity']})" for i in diff.get("added", [])]),
             *bullets("Changed", [f"{i['name']} ({i['complexity']})" for i in diff.get("modified", [])]),
             *bullets("Removed", [i["name"] for i in diff.get("removed", [])]),
             *bullets("Integrations added", diff.get("integrations_added", [])),
             *bullets("Integrations removed", diff.get("integrations_removed", [])),
             "## Cost, effort and timeline", "", "| | Current | Revised | Change |", "|---|---|---|---|",
             f"| Effort (hours) | {b['hours']} | {a['hours']} | {d['hours']:+d} |",
             f"| Cost (INR) | {b['cost']:,} | {a['cost']:,} | {d['cost']:+,} |",
             f"| Duration (days) | {b['duration_days']} | {a['duration_days']} | {d['duration_days']:+d} |", "",
             f"Projected delivery: {impact['timeline']['projected_delivery']}.", "", "## Approval",
             f"- Reviewed by: {change.get('decided_by') or 'pending'}",
             f"- Client decision: {(change.get('client_response') or 'pending').replace('_', ' ').title()}", ""]
    return "\n".join(lines)
