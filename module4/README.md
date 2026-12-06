# LeadAssist Module 4: Automated Workflow and Change Management

Full documentation (how it works, demo script, API, hosting checklist): [../README_MODULE4.md](../README_MODULE4.md). This file is the short integration contract.

Self-contained package that adds follow-ups, tasks, notifications, proposal versions, lifecycle tracking, scope-creep
detection, impact analysis and approval of major changes. It works **without a Gemini key** (offline NLP engine); Gemini,
when configured, only refines the analysis and writes the proposal overview.

## Integration (3 hook points, all marked `MODULE4 HOOK`)

| File | Change |
|---|---|
| `app.py` | After `seed_users()`: `module4.install(app, module4.Host(...))` (passes the host's functions in) |
| `static/index.html` | `<script src="/static/module4.js">`; one line in `renderLead()` (`M4.adjustTabs`) and one in `tabBody()` (`M4.owns`) |
| `Dockerfile` | `COPY module4 ./module4` |

No new dependencies (`requirements.txt` is unchanged). Tests need `requirements-dev.txt`.

## Contract with the other modules (`module4/host.py` is the only file to edit if these change)

Functions injected through `Host`:

| Host function | Used for |
|---|---|
| `estimate(features, integrations) -> {hours, cost, team_size, duration_days, breakdown}` | Impact of a change = estimate of the new scope minus the old scope |
| `feasibility(extraction, estimate)`, `recommend(feasibility, extraction, estimate)` | Re-scoring after an approved change, before/after view |
| `extract_text(filename, bytes)` | Revised-document upload |
| `gemini`, `gemini_json` | Optional AI refinement (never required) |
| `db`, `current_user`, `Extraction`, `Feature`, `create_user` | Storage connection, auth, models, demo manager login |

Storage contract: `leads(id, created_at, data JSON)` and `users(id, email, name, company, role)`.
Lead fields **read**: `status, owner_id, client_name, project_title, submitted_by, created_at, comments[], proposal,
extraction{features, integrations, technologies, budget_inr, timeline_days, follow_up_questions}, estimate, feasibility,
recommendation, client_inputs`.
Lead fields **written** (only on approval of a change, a stage move, a follow-up or a proposal send): `status, comments,
proposal, extraction.features/integrations/budget_inr/timeline_days, estimate, feasibility, recommendation, scope_changes`.
Module 4 observes the host's own actions (lead created, approved or rejected in `/review`, new comments, proposals) by
reconciling the lead blobs, so the host endpoints need no changes.

## What it adds

- **Lifecycle**: New, Under review, Approved, Proposal sent, Client accepted, In delivery, Completed, Closed (validated
  transitions, audit trail, mirrored to the host `status`).
- **Automation rules** (9, togglable with parameters in the UI): lead intake SLA, clarification drafts, approval
  hand-off (baseline + proposal draft), proposal follow-ups, reply SLA, change detection, approval routing, stale lead
  check, SLA escalation. Idempotent; time-based rules run from `POST /api/m4/automation/tick`.
- **Tasks, notifications (bell), outbox**: in-app first; email via `SMTP_*` and chat via `M4_WEBHOOK_URL` when set,
  otherwise messages are recorded as `SIMULATED`.
- **Change management**: immutable baselines (v1 at approval, +1 per approved change), change detection from client
  messages (TF-IDF, fuzzy matching, intent cues; explainable `why` per item), revised-document diff, impact on cost,
  effort, delivery date, feasibility and margin, creep meter, approval policy (severity bands; major changes need a second
  approver and client acceptance), editable analysis, change-order download.
- **Proposals**: versioned drafts from the approved scope, refreshed after every approved change, send, client accept.

## Configuration (environment)

`M4_DEMO_MODE=1` demo seed + time travel (off by default), `M4_TICK_SECONDS` background scheduler (default 60, `0` off),
`M4_TICK_KEY` secret for an external cron calling the tick endpoint, `M4_FOUR_EYES=0` disable the second-approver rule,
`M4_LLM=off` ignore the Gemini key, `SMTP_HOST/PORT/USER/PASSWORD/FROM/STARTTLS`, `M4_WEBHOOK_URL`.

## Hosting notes

- The host keeps SQLite at `leadassist.db` inside the container; on Render's ephemeral disk data resets on redeploy.
- A sleeping instance cannot run the scheduler thread: call `POST /api/m4/automation/tick` with header
  `X-M4-Tick-Key: $M4_TICK_KEY` from an external cron (for example every 15 minutes). Module 4 also syncs on every request.
- Do not enable `M4_DEMO_MODE` on a public deployment; remove the seeded demo accounts before going live.
- All writes use one short transaction at a time; the host's own read-modify-write of a lead is not locked.

## Run and test

```bash
python3.11 -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-dev.txt
M4_DEMO_MODE=1 .venv/bin/uvicorn app:app --reload     # log in as company, open Workflow, Load demo data
.venv/bin/python -m pytest tests -q                    # 42 tests, no network, no API key
```

Demo logins: `company@leadassist.local / company123`, `client@leadassist.local / client123`, and (after loading demo
data) `manager@leadassist.local / manager123` for the second approver.
