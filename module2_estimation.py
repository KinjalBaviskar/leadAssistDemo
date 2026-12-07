"""Module 2 - AI-Powered Estimation & Feasibility Analysis.

Takes structured requirements from Module 1 (Extraction) and produces:
1. Hybrid AI + baseline effort, cost (PERT range), team composition, and timeline prediction
2. Multi-dimensional feasibility prediction (technical, budget, timeline, overall) and risk matrix
3. Manager opportunity recommendation and rationale
4. Structured + Markdown Manager Estimation & Feasibility Report
"""

from __future__ import annotations

import json
import math
import os
from datetime import datetime
from typing import Any, Callable

from pydantic import BaseModel, Field

HOURLY_RATE = float(os.getenv("HOURLY_RATE", "1800"))  # INR, blended
COMPLEXITY_HOURS = {"low": 16, "medium": 36, "high": 72}


# --------------------------------------------------------------------------- shared Module 1 -> 2 schemas
class Feature(BaseModel):
    name: str
    complexity: str = "medium"  # low | medium | high


class Extraction(BaseModel):
    project_type: str | None = None
    summary: str = ""
    features: list[Feature] = Field(default_factory=list)
    integrations: list[str] = Field(default_factory=list)
    technologies: list[str] = Field(default_factory=list)
    budget_inr: float | None = None
    timeline_days: int | None = None
    missing_fields: list[str] = Field(default_factory=list)
    follow_up_questions: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------- Module 2 AI prediction schemas
class FeatureEstimate(BaseModel):
    name: str
    complexity: str = "medium"
    hours: int = 36
    rationale: str = ""


class TeamRole(BaseModel):
    role: str
    count: int = 1
    hours: int = 0


class RiskFactor(BaseModel):
    area: str  # Technical | Budget | Timeline | Scope | Security
    severity: str = "medium"  # low | medium | high | critical
    description: str
    mitigation: str


class AIPrediction(BaseModel):
    optimistic_hours: int
    likely_hours: int
    pessimistic_hours: int
    recommended_team_size: int
    predicted_duration_days: int
    confidence: str = "medium"  # low | medium | high
    feature_estimates: list[FeatureEstimate] = Field(default_factory=list)
    team_roles: list[TeamRole] = Field(default_factory=list)
    cost_drivers: list[str] = Field(default_factory=list)
    technical_feasibility: float
    budget_feasibility: float
    timeline_feasibility: float
    overall_feasibility: float
    feasibility_notes: list[str] = Field(default_factory=list)
    risk_factors: list[RiskFactor] = Field(default_factory=list)
    ai_assessment: str = ""
    assumptions: list[str] = Field(default_factory=list)
    manager_rationale: str = ""
    next_best_action: str = ""


PREDICT_PROMPT = """You are a principal software delivery estimator and solutions architect in India.
Given the structured Module 1 client requirements and a deterministic baseline anchor below, predict realistic project effort, cost drivers, team composition, timeline, and feasibility.

Rules:
- Ground your numbers in the scope, technical stack, integrations, complexity, and missing information.
- Provide 3-point PERT hours: optimistic_hours <= likely_hours <= pessimistic_hours.
- likely_hours should stay realistic relative to the baseline anchor (adjust up for complex AI/ML, payments, real-time sync, compliance, or ambiguous scope; adjust down for simple CRUD/templates).
- Include every feature from Module 1 in feature_estimates with its predicted hours and brief rationale.
- Break down total likely_hours across team_roles (e.g., Backend Engineer, Frontend Engineer, UI/UX Designer, QA Engineer, Tech Lead / PM).
- Score technical_feasibility, budget_feasibility, timeline_feasibility, and overall_feasibility from 0 to 100 (higher = more feasible).
- Identify 3 to 5 concrete risk_factors with practical mitigations.
- Write manager_rationale (2-3 crisp sentences explaining viability to a delivery manager) and one concrete next_best_action.

Input context:
{context}"""


# --------------------------------------------------------------------------- deterministic baseline engines
def smooth(ratio: float, mid: float, k: float) -> float:
    return round(100 / (1 + math.exp(-k * (ratio - mid))), 1)


def estimate(
    features: list[Feature],
    integrations: list[str],
    hourly_rate: float = HOURLY_RATE,
) -> dict[str, Any]:
    """Deterministic baseline effort, cost, team size, and calendar duration."""
    feature_hours = sum(COMPLEXITY_HOURS.get(f.complexity.lower(), 36) for f in features)
    dev = 60 + feature_hours + 32 * len(integrations)  # base setup + features + integrations
    total = round(dev * 1.35)  # + QA, PM, design, deployment overhead
    team = max(2, min(8, round(math.sqrt(total / 160)) + 1))
    duration = math.ceil(total / (6 * team * 0.8) * 7 / 5)  # calendar days
    return {
        "hours": total,
        "cost": round(total * hourly_rate),
        "hourly_rate": hourly_rate,
        "team_size": team,
        "duration_days": duration,
        "breakdown": {
            "base": 60,
            "features": feature_hours,
            "integrations": 32 * len(integrations),
            "overhead_35pct": total - dev,
        },
    }


def feasibility(ext: Extraction, est: dict[str, Any]) -> dict[str, Any]:
    """Deterministic baseline feasibility scores across technical, budget, and timeline."""
    high = sum(1 for f in ext.features if f.complexity.lower() == "high")
    technical = max(20.0, 92 - 4 * high - 3 * max(0, len(ext.integrations) - 2))
    budget = smooth(ext.budget_inr / est["cost"], 0.8, 6) if ext.budget_inr else 55.0
    needed = est["duration_days"] * 1.15
    timeline = smooth(ext.timeline_days / needed, 0.9, 7) if ext.timeline_days else 60.0
    overall = round(0.35 * technical + 0.35 * budget + 0.30 * timeline, 1)
    notes = []
    if ext.budget_inr:
        notes.append(f"Budget covers {ext.budget_inr / est['cost']:.0%} of the estimated cost.")
    if ext.timeline_days:
        notes.append(f"Requested {ext.timeline_days} days vs ~{needed:.0f} days needed (incl. 15% buffer).")
    return {"technical": technical, "budget": budget, "timeline": timeline, "overall": overall, "notes": notes}


def recommend(feas: dict[str, Any], ext: Extraction, est: dict[str, Any]) -> dict[str, Any]:
    """Compute manager opportunity score, decision category, and commercial metrics."""
    revenue = ext.budget_inr or est["cost"]
    delivery_cost = est["cost"] * 0.6  # internal cost assumed at 60% of billing
    margin = (revenue - delivery_cost) / revenue
    profitability = max(0.0, min(100.0, (margin + 0.2) / 0.6 * 100))
    clarity = max(0, 100 - 10 * len(ext.missing_fields))
    score = round(0.45 * feas["overall"] + 0.35 * profitability + 0.20 * clarity, 1)
    order = ["PRIORITIZE", "PURSUE_WITH_CONDITIONS", "REVIEW", "DEPRIORITIZE"]
    category = (
        "PRIORITIZE" if score >= 70
        else "PURSUE_WITH_CONDITIONS" if score >= 55
        else "REVIEW" if score >= 40
        else "DEPRIORITIZE"
    )
    # Guardrail: one very weak feasibility dimension (e.g. impossible deadline) caps the category.
    weakest = min(feas["technical"], feas["budget"], feas["timeline"])
    cap = "REVIEW" if weakest < 20 else "PURSUE_WITH_CONDITIONS" if weakest < 40 else "PRIORITIZE"
    cap_reason = None
    if order.index(category) < order.index(cap):
        category = cap
        score = min(score, 69.0 if cap == "PURSUE_WITH_CONDITIONS" else 54.0)
        weak = min(
            (("technical", feas["technical"]), ("budget", feas["budget"]), ("timeline", feas["timeline"])),
            key=lambda kv: kv[1],
        )
        cap_reason = f"Capped at {cap.replace('_', ' ').lower()}: {weak[0]} feasibility is only {weak[1]:.0f}/100."
    return {
        "score": score,
        "category": category,
        "cap_reason": cap_reason,
        "expected_revenue": round(revenue),
        "delivery_cost": round(delivery_cost),
        "profit_margin": round(margin, 3),
        "profitability_score": round(profitability, 1),
        "clarity_score": clarity,
    }


# --------------------------------------------------------------------------- AI-powered prediction & helpers
def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _default_team_roles(total_hours: int, team_size: int) -> list[dict[str, Any]]:
    weights = [
        ("Tech Lead / Architect", 0.15),
        ("Backend Engineer", 0.35),
        ("Frontend Engineer", 0.25),
        ("QA & DevOps Engineer", 0.15),
        ("UI/UX & PM", 0.10),
    ]
    roles = []
    allocated = 0
    for idx, (role, w) in enumerate(weights):
        if idx >= max(2, min(len(weights), team_size)):
            continue
        hrs = round(total_hours * w)
        allocated += hrs
        roles.append({"role": role, "count": 1, "hours": hrs})
    if roles and allocated != total_hours:
        roles[0]["hours"] = max(1, roles[0]["hours"] + (total_hours - allocated))
    return roles


def _default_risks(ext: Extraction, feas: dict[str, Any]) -> list[dict[str, Any]]:
    risks: list[dict[str, Any]] = []
    if feas["budget"] < 45:
        risks.append({
            "area": "Budget",
            "severity": "high" if feas["budget"] < 25 else "medium",
            "description": "Client budget is below the estimated delivery cost.",
            "mitigation": "Propose phased MVP delivery or descope non-critical features.",
        })
    if feas["timeline"] < 45:
        risks.append({
            "area": "Timeline",
            "severity": "critical" if feas["timeline"] < 20 else "high",
            "description": "Requested delivery deadline is tighter than capacity allows.",
            "mitigation": "Negotiate phased milestones or expand parallel engineering tracks.",
        })
    if ext.missing_fields:
        risks.append({
            "area": "Scope",
            "severity": "medium",
            "description": f"Missing specifications: {', '.join(ext.missing_fields[:4])}.",
            "mitigation": "Conduct a discovery call to lock down requirements before signing.",
        })
    for r in ext.risks[:3]:
        risks.append({
            "area": "Technical",
            "severity": "medium",
            "description": r,
            "mitigation": "Address with early technical spike and architecture sign-off.",
        })
    return risks


def _apply_ai_prediction(
    pred: AIPrediction,
    ext: Extraction,
    base_est: dict[str, Any],
    base_feas: dict[str, Any],
    hourly_rate: float,
) -> tuple[dict[str, Any], dict[str, Any], str]:
    """Sanity-check and blend Gemini's AI prediction with the deterministic baseline."""
    base_h = max(40, base_est["hours"])
    likely_h = round(_clamp(pred.likely_hours, base_h * 0.65, base_h * 2.1))
    opt_h = round(_clamp(pred.optimistic_hours, likely_h * 0.65, likely_h * 0.95))
    pess_h = round(_clamp(pred.pessimistic_hours, likely_h * 1.1, likely_h * 1.75))

    team = int(_clamp(pred.recommended_team_size, 2, 10))
    min_days = max(5, math.ceil(likely_h / (6 * team * 0.85) * 7 / 5))
    duration = int(_clamp(pred.predicted_duration_days, min_days, max(min_days * 2, base_est["duration_days"] * 2)))

    # Keep breakdown proportional so existing UI & scope-change calculations stay coherent.
    scale = likely_h / base_h
    b = base_est["breakdown"]
    base_part = round(b["base"] * scale)
    feat_part = round(b["features"] * scale)
    integ_part = round(b["integrations"] * scale)
    overhead_part = max(0, likely_h - (base_part + feat_part + integ_part))

    feature_estimates = [fe.model_dump() for fe in pred.feature_estimates]
    if not feature_estimates:
        feature_estimates = [
            {
                "name": f.name,
                "complexity": f.complexity,
                "hours": COMPLEXITY_HOURS.get(f.complexity.lower(), 36),
                "rationale": "Baseline complexity estimate",
            }
            for f in ext.features
        ]

    team_roles = [tr.model_dump() for tr in pred.team_roles] or _default_team_roles(likely_h, team)

    est = {
        "hours": likely_h,
        "cost": round(likely_h * hourly_rate),
        "hourly_rate": hourly_rate,
        "team_size": team,
        "duration_days": duration,
        "source": "ai_hybrid",
        "confidence": pred.confidence if pred.confidence in ("low", "medium", "high") else "medium",
        "pert": {
            "optimistic_hours": opt_h,
            "likely_hours": likely_h,
            "pessimistic_hours": pess_h,
            "cost_min": round(opt_h * hourly_rate),
            "cost_expected": round(likely_h * hourly_rate),
            "cost_max": round(pess_h * hourly_rate),
        },
        "breakdown": {
            "base": base_part,
            "features": feat_part,
            "integrations": integ_part,
            "overhead_35pct": overhead_part,
        },
        "feature_estimates": feature_estimates,
        "team_roles": team_roles,
        "cost_drivers": pred.cost_drivers,
        "assumptions": pred.assumptions,
        "baseline": {
            "hours": base_est["hours"],
            "cost": base_est["cost"],
            "team_size": base_est["team_size"],
            "duration_days": base_est["duration_days"],
        },
    }

    # Blend AI feasibility with anchored budget/timeline checks so hard constraints stay honest.
    tech_f = round(_clamp(pred.technical_feasibility, 10.0, 98.0), 1)
    bud_anchor = smooth(ext.budget_inr / est["cost"], 0.8, 6) if ext.budget_inr else 55.0
    bud_f = round(0.5 * _clamp(pred.budget_feasibility, 5.0, 98.0) + 0.5 * bud_anchor, 1)
    needed_days = duration * 1.15
    time_anchor = smooth(ext.timeline_days / needed_days, 0.9, 7) if ext.timeline_days else 60.0
    time_f = round(0.5 * _clamp(pred.timeline_feasibility, 5.0, 98.0) + 0.5 * time_anchor, 1)
    overall_f = round(0.35 * tech_f + 0.35 * bud_f + 0.30 * time_f, 1)

    notes = list(pred.feasibility_notes)
    if ext.budget_inr and not any("budget" in n.lower() for n in notes):
        notes.append(f"Budget covers {ext.budget_inr / est['cost']:.0%} of the AI-predicted cost.")
    if ext.timeline_days and not any("day" in n.lower() for n in notes):
        notes.append(f"Requested {ext.timeline_days} days vs ~{needed_days:.0f} days needed (incl. 15% buffer).")

    feas = {
        "technical": tech_f,
        "budget": bud_f,
        "timeline": time_f,
        "overall": overall_f,
        "notes": notes,
        "source": "ai_hybrid",
        "confidence": est["confidence"],
        "ai_assessment": pred.ai_assessment,
        "risk_factors": [rf.model_dump() for rf in pred.risk_factors] or _default_risks(ext, {
            "technical": tech_f, "budget": bud_f, "timeline": time_f
        }),
    }

    rationale_parts = [p.strip() for p in (pred.manager_rationale, pred.next_best_action) if p and p.strip()]
    rationale = " ".join(rationale_parts)
    return est, feas, rationale


def _enrich_baseline(ext: Extraction, base_est: dict[str, Any], base_feas: dict[str, Any], hourly_rate: float) -> tuple[dict[str, Any], dict[str, Any]]:
    """Attach PERT range, team roles, feature breakdown, and risk matrix to deterministic baseline."""
    h = base_est["hours"]
    opt_h = round(h * 0.85)
    pess_h = round(h * 1.25)
    est = {
        **base_est,
        "source": "baseline",
        "confidence": "medium" if not ext.missing_fields else "low",
        "pert": {
            "optimistic_hours": opt_h,
            "likely_hours": h,
            "pessimistic_hours": pess_h,
            "cost_min": round(opt_h * hourly_rate),
            "cost_expected": base_est["cost"],
            "cost_max": round(pess_h * hourly_rate),
        },
        "feature_estimates": [
            {
                "name": f.name,
                "complexity": f.complexity,
                "hours": COMPLEXITY_HOURS.get(f.complexity.lower(), 36),
                "rationale": f"Rule-based {f.complexity.lower()} complexity weight",
            }
            for f in ext.features
        ],
        "team_roles": _default_team_roles(h, base_est["team_size"]),
        "cost_drivers": [
            f"{len(ext.features)} extracted features ({sum(1 for f in ext.features if f.complexity.lower() == 'high')} high complexity)",
            f"{len(ext.integrations)} external integration(s)",
            "35% delivery overhead (QA, PM, UI/UX, deployment)",
        ],
        "assumptions": [
            f"Blended billing rate of INR {hourly_rate:,.0f}/hour.",
            "Standard 6 productive engineering hours per developer per working day.",
            "Client provides timely access to third-party APIs and review feedback.",
        ],
        "baseline": {
            "hours": base_est["hours"],
            "cost": base_est["cost"],
            "team_size": base_est["team_size"],
            "duration_days": base_est["duration_days"],
        },
    }
    feas = {
        **base_feas,
        "source": "baseline",
        "confidence": est["confidence"],
        "ai_assessment": "Generated using deterministic baseline formulas (AI prediction unavailable or disabled).",
        "risk_factors": _default_risks(ext, base_feas),
    }
    return est, feas


def _fallback_rationale(project_title: str, rec: dict[str, Any], feas: dict[str, Any], est: dict[str, Any]) -> str:
    weakest_dim, weakest_val = min(
        (("technical", feas["technical"]), ("budget", feas["budget"]), ("timeline", feas["timeline"])),
        key=lambda kv: kv[1],
    )
    action = (
        "Schedule a scoping call to resolve open questions and lock commercial terms."
        if rec["category"] in ("PRIORITIZE", "PURSUE_WITH_CONDITIONS")
        else f"Review {weakest_dim} constraints ({weakest_val:.0f}/100) with the client before committing."
    )
    return (
        f"{project_title or 'This project'} scores {rec['score']}/100 ({rec['category'].replace('_', ' ')}) "
        f"with an estimated cost of INR {est['cost']:,} ({est['hours']} hours over {est['duration_days']} days) "
        f"and {rec['profit_margin'] * 100:.0f}% projected margin. "
        f"Overall feasibility is {feas['overall']}/100, with {weakest_dim} feasibility ({weakest_val:.0f}/100) as the main constraint. "
        f"Next step: {action}"
    )


def generate_estimation_report(
    *,
    project_title: str,
    client_name: str,
    extraction: Extraction | dict[str, Any],
    est: dict[str, Any],
    feas: dict[str, Any],
    rec: dict[str, Any],
) -> dict[str, Any]:
    """Build a structured + Markdown Manager Estimation & Feasibility Report."""
    ext = extraction if isinstance(extraction, Extraction) else Extraction.model_validate(extraction)
    generated_at = datetime.now().isoformat(timespec="seconds")
    pert = est.get("pert", {})
    roles = est.get("team_roles", [])
    feat_est = est.get("feature_estimates", [])
    risks = feas.get("risk_factors", [])
    assumptions = est.get("assumptions") or [
        f"Blended rate of INR {est.get('hourly_rate', HOURLY_RATE):,.0f}/hr.",
        "Scope is limited to features extracted in Module 1.",
    ]

    actions: list[str] = []
    if ext.missing_fields:
        actions.append(f"Clarify {len(ext.missing_fields)} missing requirement(s): {', '.join(ext.missing_fields[:4])}.")
    if feas["budget"] < 50:
        actions.append("Align client budget expectations or propose a phased MVP scope.")
    if feas["timeline"] < 50:
        actions.append("Negotiate delivery timeline buffer or increase parallel engineering capacity.")
    if rec.get("cap_reason"):
        actions.append(rec["cap_reason"])
    if not actions:
        actions.append("Proceed to commercial proposal generation and sprint-0 kickoff planning.")

    def fmt_inr(v: Any) -> str:
        return f"INR {round(v):,}" if v is not None else "Not specified"

    lines = [
        f"# Manager Estimation & Feasibility Report",
        f"**Project:** {project_title}  ",
        f"**Client:** {client_name}  ",
        f"**Generated:** {generated_at}  ",
        f"**Engine Mode:** {'AI-Powered Hybrid Prediction' if est.get('source') == 'ai_hybrid' else 'Deterministic Baseline'} "
        f"(Confidence: {str(est.get('confidence', 'medium')).upper()})",
        "",
        "---",
        "",
        "## 1. Executive Summary & Decision Metrics",
        f"- **Recommendation:** `{rec['category']}` (Opportunity Score: **{rec['score']}/100**)",
        f"- **Estimated Billing:** **{fmt_inr(est['cost'])}** (PERT Range: {fmt_inr(pert.get('cost_min'))} – {fmt_inr(pert.get('cost_max'))})",
        f"- **Estimated Effort:** **{est['hours']} hours** (Optimistic: {pert.get('optimistic_hours', est['hours'])}h · Likely: {pert.get('likely_hours', est['hours'])}h · Pessimistic: {pert.get('pessimistic_hours', est['hours'])}h)",
        f"- **Timeline & Staffing:** **{est['duration_days']} calendar days** with a team of **{est['team_size']}**",
        f"- **Internal Commercials:** Expected Revenue {fmt_inr(rec['expected_revenue'])} · Internal Delivery Cost {fmt_inr(rec['delivery_cost'])} · Projected Margin **{rec['profit_margin'] * 100:.1f}%**",
        "",
        f"> **Manager Rationale:** {rec.get('rationale', '')}",
        "",
    ]

    if rec.get("cap_reason"):
        lines += [f"> **Guardrail Applied:** {rec['cap_reason']}", ""]

    lines += [
        "## 2. Feasibility Analysis",
        "| Dimension | Score | Assessment |",
        "|---|---|---|",
        f"| **Overall Feasibility** | **{feas['overall']}/100** | {feas.get('ai_assessment') or 'Weighted composite score'} |",
        f"| Technical Feasibility | {feas['technical']}/100 | {sum(1 for f in ext.features if f.complexity.lower() == 'high')} high-complexity features, {len(ext.integrations)} integrations |",
        f"| Budget Fit | {feas['budget']}/100 | Client budget: {fmt_inr(ext.budget_inr)} vs Est: {fmt_inr(est['cost'])} |",
        f"| Timeline Fit | {feas['timeline']}/100 | Client target: {f'{ext.timeline_days} days' if ext.timeline_days else 'Not specified'} vs Est: {est['duration_days']} days |",
        "",
    ]
    if feas.get("notes"):
        lines.append("**Key Feasibility Observations:**")
        lines.extend(f"- {n}" for n in feas["notes"])
        lines.append("")

    if est.get("baseline"):
        b = est["baseline"]
        lines += [
            "## 3. Effort, Cost & Team Breakdown",
            f"Baseline formula anchor: **{b['hours']}h / {fmt_inr(b['cost'])} / {b['duration_days']}d (team of {b['team_size']})**.",
            "",
        ]
    else:
        lines += ["## 3. Effort, Cost & Team Breakdown", ""]

    if feat_est:
        lines += [
            "### Feature-Level Estimate",
            "| Feature | Complexity | Est. Hours | Notes |",
            "|---|---|---:|---|",
        ]
        for fe in feat_est:
            lines.append(f"| {fe['name']} | {fe['complexity'].capitalize()} | {fe['hours']}h | {fe.get('rationale', '—')} |")
        lines.append("")

    if roles:
        lines += [
            "### Recommended Team Allocation",
            "| Role | Headcount | Allocated Hours |",
            "|---|---:|---:|",
        ]
        for r in roles:
            lines.append(f"| {r['role']} | {r['count']} | {r['hours']}h |")
        lines.append("")

    if est.get("cost_drivers"):
        lines.append("### Primary Cost Drivers")
        lines.extend(f"- {d}" for d in est["cost_drivers"])
        lines.append("")

    lines += ["## 4. Risk Matrix & Mitigations"]
    if risks:
        lines += [
            "| Area | Severity | Risk | Recommended Mitigation |",
            "|---|---|---|---|",
        ]
        for rk in risks:
            lines.append(f"| {rk['area']} | {rk['severity'].upper()} | {rk['description']} | {rk['mitigation']} |")
    else:
        lines.append("- No major delivery risks flagged.")
    lines.append("")

    lines += ["## 5. Assumptions & Next Actions", "### Key Assumptions"]
    lines.extend(f"- {a}" for a in assumptions)
    lines.append("")
    lines.append("### Recommended Manager Actions")
    lines.extend(f"1. {a}" for a in actions)

    if ext.follow_up_questions:
        lines += ["", "### Client Discovery Questions (from Module 1)"]
        lines.extend(f"- {q}" for q in ext.follow_up_questions)

    return {
        "generated_at": generated_at,
        "mode": est.get("source", "baseline"),
        "confidence": est.get("confidence", "medium"),
        "project_title": project_title,
        "client_name": client_name,
        "summary_metrics": {
            "cost_expected": est["cost"],
            "cost_min": pert.get("cost_min", est["cost"]),
            "cost_max": pert.get("cost_max", est["cost"]),
            "hours_expected": est["hours"],
            "hours_optimistic": pert.get("optimistic_hours", est["hours"]),
            "hours_pessimistic": pert.get("pessimistic_hours", est["hours"]),
            "duration_days": est["duration_days"],
            "team_size": est["team_size"],
            "overall_feasibility": feas["overall"],
            "opportunity_score": rec["score"],
            "recommendation": rec["category"],
            "profit_margin_pct": round(rec["profit_margin"] * 100, 1),
        },
        "assumptions": assumptions,
        "recommended_actions": actions,
        "markdown": "\n".join(lines),
    }


def run_module2(
    extraction: Extraction | dict[str, Any],
    *,
    project_title: str = "Untitled Project",
    client_name: str = "Client",
    hourly_rate: float = HOURLY_RATE,
    use_ai: bool = True,
    gemini_json_fn: Callable[[str, type[BaseModel]], Any] | None = None,
    fallback_to_baseline: bool = True,
) -> dict[str, Any]:
    """Execute full Module 2 pipeline from Module 1 Extraction -> Estimation, Feasibility, Recommendation, Report."""
    ext = extraction if isinstance(extraction, Extraction) else Extraction.model_validate(extraction)
    base_est = estimate(ext.features, ext.integrations, hourly_rate=hourly_rate)
    base_feas = feasibility(ext, base_est)

    ai_rationale = ""
    fallback_reason: str | None = None

    if use_ai and gemini_json_fn is not None:
        context = {
            "project_title": project_title,
            "client_name": client_name,
            "hourly_rate_inr": hourly_rate,
            "module1_requirements": ext.model_dump(),
            "baseline_anchor": {"estimate": base_est, "feasibility": base_feas},
        }
        try:
            pred: AIPrediction = gemini_json_fn(
                PREDICT_PROMPT.format(context=json.dumps(context)),
                AIPrediction,
            )
            est, feas, ai_rationale = _apply_ai_prediction(pred, ext, base_est, base_feas, hourly_rate)
        except Exception as exc:  # noqa: BLE001
            if not fallback_to_baseline:
                raise
            fallback_reason = str(getattr(exc, "detail", None) or exc)
            est, feas = _enrich_baseline(ext, base_est, base_feas, hourly_rate)
    else:
        est, feas = _enrich_baseline(ext, base_est, base_feas, hourly_rate)

    rec = recommend(feas, ext, est)
    rec["rationale"] = ai_rationale or _fallback_rationale(project_title, rec, feas, est)

    if fallback_reason:
        est["fallback_reason"] = fallback_reason

    report = generate_estimation_report(
        project_title=project_title,
        client_name=client_name,
        extraction=ext,
        est=est,
        feas=feas,
        rec=rec,
    )

    return {
        "extraction": ext.model_dump(),
        "estimate": est,
        "feasibility": feas,
        "recommendation": rec,
        "estimation_report": report,
    }
