# LeadAssist - Module 4: Automated Workflow and Change Management

Read this first. It explains what Module 4 does, how it works inside, how to run and demo it, how to merge it with the
other modules, and what is still open. A shorter integration-only summary is in [module4/README.md](module4/README.md).

## Contents

1. [Project context](#1-project-context)
2. [Quick start](#2-quick-start)
3. [Guided demo (10 minutes)](#3-guided-demo-10-minutes)
4. [What is in this folder](#4-what-is-in-this-folder)
5. [How Module 4 works](#5-how-module-4-works)
6. [UI guide](#6-ui-guide)
7. [API reference](#7-api-reference)
8. [Configuration](#8-configuration)
9. [Testing](#9-testing)
10. [Merging and hosting guide](#10-merging-and-hosting-guide)
11. [Assumptions, limitations and next steps](#11-assumptions-limitations-and-next-steps)
12. [Troubleshooting](#12-troubleshooting)

---

## 1. Project context

LeadAssist (Group 14, AI and Data Science) is an AI assistant for lead management. Traditional lead handling is manual
and shallow: leads are labelled Cold/Warm/Hot without client history, feasibility checks, structured estimates or
control over changing scope. The project is split into four modules:

| # | Module | Role |
|---|---|---|
| 01 | Requirement Analysis and Client Intelligence | Extract and structure requirements, find missing or conflicting information |
| 02 | Estimation and Feasibility Analysis | Estimate cost, effort and time, assess technical, budget and timeline feasibility |
| 03 | Multi-Factor Decision and Recommendation Engine | Score the lead and recommend what to pursue, with explanations |
| **04** | **Automated Workflow and Change Management** | **This module** |

This folder is the team's prototype (a FastAPI backend, one HTML page, SQLite and Gemini, written by a teammate) **plus
Module 4 on top of it**. The original app runs unchanged; Module 4 plugs in through a few small hooks (section 4).

### What Module 4 must deliver and where it lives

| Requirement | Implementation |
|---|---|
| Automate follow-ups, tasks, notifications and proposals | Rule engine, tasks, follow-up drafts, in-app notifications, email/webhook outbox, versioned proposals (`automation.py`, `proposals.py`) |
| Track lead and project status and pending actions | 8-stage lifecycle with audit timeline and a pending-actions queue (`stages.py`, `workflow.py`, `router.py`) |
| Detect scope creep and requirement changes | Frozen baselines, change detection from client messages and revised documents, creep meter (`changes.py`, `nlp.py`) |
| Analyse impact on cost, effort and timeline | Before/after cost, effort, delivery date, feasibility and margin using the host's own formulas (`changes.compute_impact`) |
| Support review and approval of major changes | Severity bands, second approver (four-eyes), client acceptance, audit trail (`changes.decide`, `client_respond`) |

Module 4 consumes what the other modules produce: Module 1's `extraction` (features, questions, budget, deadline),
Module 2's `estimate` and `feasibility`, and Module 3's `recommendation` (score, margin). It takes over after approval,
when scope starts to change.

---

## 2. Quick start

Requirements: Python 3.10 or newer (tested with 3.11, which the Dockerfile also uses). No Gemini key is needed.

macOS / Linux:

```bash
cd leadassist-module4
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env
printf '\nM4_DEMO_MODE=1\n' >> .env  # enables "Load demo data" and time travel; never use in production
uvicorn app:app --reload
```

Windows (PowerShell): `python -m venv .venv`, `.venv\Scripts\Activate.ps1`, `pip install -r requirements.txt -r requirements-dev.txt`,
`copy .env.example .env`, add the line `M4_DEMO_MODE=1` to `.env`, then `uvicorn app:app --reload`.

Open http://localhost:8000.

| Account | Email | Password | Notes |
|---|---|---|---|
| Company | company@leadassist.local | company123 | Created by the host on first start |
| Client | client@leadassist.local | client123 | Created by the host on first start |
| Manager | manager@leadassist.local | manager123 | Created by "Load demo data"; second company user for the four-eyes rule |

Without a Gemini key the original upload flow (Module 1 extraction) does not work, so use **Workflow, Load demo data** to
get three realistic leads. With a key (`GEMINI_API_KEY` in `.env`, free from Google AI Studio) uploads work and Module 4
also uses Gemini to refine change analysis (section 5.8). Anything the host creates is picked up by Module 4
automatically; no seeding is required.

Run the tests: `python -m pytest tests -q` (42 tests, about 5 seconds, no network).

---

## 3. Guided demo (10 minutes)

Use two browser profiles (or one normal and one private window): the login token is stored per browser, so you cannot be
company and manager in the same window at once.

1. Log in as **company**. Left menu, **Workflow**, click **Load demo data**. Three leads are created: an approved clinic
   portal, a food-delivery app waiting for review (30 hours old) and a credit-risk platform (2 hours old).
2. On **Workflow** look at the KPI cards and **Pending actions**: the food lead's review is already overdue (SLA 24 h) and
   becomes Urgent at the next automation run (within a minute, or press **Run automation now**); two clarification
   follow-ups are drafted from Module 1's open questions and become ready to send at that run; a "Triage possible scope
   change" task exists for the clinic. The bell shows notifications.
3. Open the clinic lead, tab **Changes**. The client's message ("Can we also add a patient loyalty program with reward
   points, membership tiers and referral tracking? ... bring the go-live two weeks earlier") was detected automatically.
   Read the analysis: added items with a "why", +113 h, about +INR 2.0 lakh, +11 days, margin 76% to 69%, severity High,
   second approver and client acceptance required. Try **Edit** (change a complexity, recalculate), then **Confirm for review**.
4. Try **Approve**: it is disabled because you are the analyst and this is a major change (four-eyes rule).
5. In the second browser log in as **manager**, open the same Changes tab, add a comment and **Approve**. Status becomes
   "Awaiting client".
6. In a client session (**client** login) open the lead, tab **Changes**: the client sees only the released facts
   (summary, cost, time, new delivery date), not margin or AI score. Click **Accept change**. The estimate is now INR 9.3
   lakh, 518 h, 51 days, the baseline moves to v2 and the delivery date shifts.
7. As company, open **Proposals**: a revised draft (v2) was generated automatically. Click **Send to client**. The stage
   moves to "Proposal sent" and a follow-up is scheduled for +3 days and a "Call the client" task for +7 days.
8. On **Workflow** press **+3 days** (demo controls). The follow-up becomes ready, tasks go overdue and escalate. Open
   the lead's **Workflow** tab, preview the follow-up and **Send now**; the client sees it in Discussion and in **Updates**.
9. Back on **Workflow**: toggle a rule or change its parameters (for example the SLA hours) and check **Message outbox**
   (emails are simulated unless SMTP is configured).

---

## 4. What is in this folder

```
leadassist-module4/
|-- app.py                     Original backend + 1 hook (module4.install)
|-- static/
|   |-- index.html             Original UI + 2 hook lines + 1 script tag
|   `-- module4.js             Module 4 UI (new)
|-- module4/                   Module 4 backend (new)
|   |-- __init__.py            install(app, host): mounts the router, starts the scheduler
|   |-- host.py                Adapter/contract with the host app (the only file to touch when modules 1-3 change)
|   |-- config.py              Lifecycle, thresholds, default rules, environment flags
|   |-- db.py                  m4_* schema, transactions
|   |-- store.py               Clock, audit events, tasks, notifications, outbox, rules, per-lead state
|   |-- nlp.py                 Offline NLP engine (similarity, intent, amounts, dates, change signal)
|   |-- llm.py                 Optional Gemini helpers (always with an offline fallback)
|   |-- changes.py             Baselines, analysis, impact, approval policy, applying changes
|   |-- stages.py              Lifecycle state machine
|   |-- proposals.py           Proposal versions
|   |-- automation.py          Rules, follow-ups, task resolution, escalation, outbox delivery, scheduler
|   |-- workflow.py            Reconciler that notices what the host app did
|   |-- router.py              HTTP API under /api/m4
|   |-- demo_seed.py           Demo data
|   `-- README.md              Short integration contract
|-- tests/                     42 automated tests
|-- samples/                   Original sample requirement PDFs
|-- README.md                  Original README
|-- README_MODULE4.md          This document
|-- requirements.txt           Unchanged
|-- requirements-dev.txt       pytest, httpx (tests only)
`-- Dockerfile, .env.example, .gitignore, .dockerignore
```

### Changes to files that existed before

| File | Change |
|---|---|
| `app.py` | `import module4` and `module4.install(app, module4.Host(...))` after `seed_users()` (marked `MODULE4 HOOK 1 of 3`) |
| `static/index.html` | `renderLead()`: the tabs array is passed through `M4.adjustTabs` (hook 2 of 3); `tabBody()`: first line delegates Module 4 tabs to `M4.tabBody` (hook 3 of 3); a `<script src="/static/module4.js">` before the closing style block |
| `Dockerfile` | `COPY module4 ./module4` |
| `.gitignore` | `.pytest_cache/` |
| `README.md` | One pointer line to this document |

The folder is a git clone of the team repository (upstream first commit `56d9a75`) on the local branch
`module4-workflow-change-management`. Nothing is committed. `git status` and `git diff` show exactly what changed.

Module 4 is removable: delete the hook in `app.py` and the original app behaves as before. If the backend router is
missing, `module4.js` disables itself silently when `/api/m4/meta` fails.

---

## 5. How Module 4 works

### 5.1 Big picture

```mermaid
flowchart LR
  UI["Browser: index.html + module4.js"] -->|"/api/*"| HOST["Host endpoints (app.py)"]
  UI -->|"/api/m4/*"| M4["module4.router"]
  HOST --> DB[("SQLite: leads, users, sessions")]
  M4 --> SVC["changes, proposals, automation, stages, workflow"]
  SVC --> M4DB[("Same SQLite file: m4_* tables")]
  SVC -->|"estimate, feasibility, recommend"| HOST
  SVC -.->|"optional"| GEM["Gemini"]
  CRON["Scheduler thread or external cron"] -->|"tick"| M4
```

Design principles:

- **Self-contained.** All logic lives in `module4/`; the host only passes its functions in (dependency injection, no imports
  of `app.py`, no circular imports).
- **Numbers are deterministic.** Cost, effort and dates always come from the host's formulas. Gemini never decides numbers.
- **Offline first.** Everything works without an API key; Gemini only refines text analysis and writes a proposal overview.
- **Own tables.** State lives in `m4_*` tables, not inside the lead's JSON blob (avoids lost updates). The only writes into
  the lead are deliberate write-throughs (5.6.7).
- **Idempotent.** Every automatic task, notification, follow-up, event and outbox message has a unique key, so running
  the same rule twice never duplicates anything.

### 5.2 How Module 4 notices what the original app does

The host endpoints are not modified. Instead the **reconciler** (`workflow.py`) runs at the start of every Module 4 read
and on every scheduler tick:

1. It loads each lead's JSON and computes a hash. Unchanged leads are skipped.
2. For changed leads it compares status, number of comments and proposal text with what it saw last (`m4_state`).
3. It fires the matching rule: new lead, approved or rejected in the host's Review buttons, new client or company comment,
   a proposal generated with the host's own button (imported as a proposal version).
4. Each lead is synced inside a SAVEPOINT, so one broken lead cannot block the others.

Comments are processed by index, so nothing is lost if several arrive between two runs. Notification polling (every 30 s
from the browser) is throttled to one reconcile per 0.5 s.

### 5.3 Data model (tables created automatically in the same SQLite file)

| Table | Purpose |
|---|---|
| `m4_state` | One row per lead: stage, last seen host status, hash, comments seen, proposal hash |
| `m4_events` | Audit trail and timeline (`visibility` internal or client) |
| `m4_tasks` | Pending actions: kind, assignee role (company or client), priority, due date, status OPEN/DONE/CANCELLED, escalated flag |
| `m4_followups` | Drafted or scheduled messages: SCHEDULED, READY, SENT, SKIPPED |
| `m4_notifications` | One row per recipient (bell and Updates page) |
| `m4_outbox` | Email and webhook messages: QUEUED, SENT, SIMULATED, FAILED |
| `m4_baselines` | Frozen scope and estimate per version (v1 at approval, +1 per applied change) |
| `m4_changes` | Change requests with source, status, analysis (`diff`), impact, analyst, approver, client response |
| `m4_proposals` | Proposal versions: DRAFT, SENT, ACCEPTED, DECLINED, SUPERSEDED |
| `m4_rules`, `m4_settings` | Rule overrides (enabled, parameters) and the demo clock offset |

### 5.4 Lead lifecycle

```mermaid
stateDiagram-v2
    [*] --> UNDER_REVIEW: lead received
    UNDER_REVIEW --> APPROVED
    UNDER_REVIEW --> CLOSED_LOST
    APPROVED --> PROPOSAL_SENT
    APPROVED --> UNDER_REVIEW: reopen
    APPROVED --> CLOSED_LOST
    PROPOSAL_SENT --> CLIENT_ACCEPTED
    PROPOSAL_SENT --> APPROVED: proposal withdrawn
    PROPOSAL_SENT --> CLOSED_LOST
    CLIENT_ACCEPTED --> IN_DELIVERY
    CLIENT_ACCEPTED --> CLOSED_LOST
    IN_DELIVERY --> COMPLETED
    IN_DELIVERY --> CLOSED_LOST
    CLOSED_LOST --> UNDER_REVIEW: reopen
```

Transitions are validated on the server (`config.TRANSITIONS`) and every move is written to the timeline. Stages are
mirrored to the host's `status` so the original screens stay correct: Under review is `PENDING_REVIEW`, Closed is
`REJECTED`, every other stage is `APPROVED`. If someone uses the host's Approve or Reject button, the reconciler moves the
stage accordingly. A `NEW` stage exists in the model but leads currently enter at Under review.

### 5.5 Automation engine

#### Rules (all can be switched off and tuned on the Workflow page)

| Rule id | Trigger | What it does | Parameters (default) |
|---|---|---|---|
| `lead_received` | New lead | Task "Review lead" due after the SLA (High priority if AI score is 70 or more); notifies company users | `sla_hours` 24 |
| `clarification` | New lead with open questions | Drafts a follow-up listing Module 1's follow-up questions | `delay_hours` 2, `auto_send` false |
| `lead_approved` | Lead approved | Creates baseline v1, a proposal draft and a task to send it; notifies the client | `sla_hours` 24 |
| `proposal_followup` | Proposal sent | Nudge follow-up at +3 days; task "Call the client" at +7 days | `nudge_days` 3, `escalate_days` 7, `auto_send` false |
| `client_reply` | Client comment | Task "Reply to client"; notifies company users | `sla_hours` 8 |
| `change_detection` | Client comment after approval | Creates a change request if the message looks like a scope change | `min_confidence` 0.5 |
| `change_approval` | Change analysed or approved | Routes approval, asks the client to accept, chases the client | `approver_sla_hours` 24, `client_sla_days` 2, `creep_threshold` 0.25 |
| `stale_lead` | Time (tick) | Task when an active lead has no activity | `days` 7 |
| `sla_escalation` | Time (tick) | Overdue tasks become Urgent and company users are notified | `grace_hours` 4 |

#### Tasks, follow-ups and notifications

- **Pending actions are tasks** (`m4_tasks`). The company sees company tasks, a client sees only their own client tasks
  (for example "Review change request", "Answer our questions"). Tasks created by rules are *auto* tasks and close
  themselves when the condition is met: review task when the lead is decided, proposal task when the draft is sent, reply
  task when a later reply exists, triage and approval tasks when the change moves on, call task when the client responds,
  and so on. Closing a lead cancels its open auto tasks and skips pending follow-ups.
- **Follow-ups** are drafted from templates. At their send time they become READY and a task "Approve follow-up" appears,
  or they are sent automatically if `auto_send` is on. Sending posts the text into the lead's Discussion (so the client
  sees it in the original UI), notifies the client and queues an email. A follow-up is skipped if it is no longer
  relevant (for example the client already accepted).
- **Notifications** are in-app first (bell and the client's Updates page) and optionally emailed. The **outbox** records
  every email; without `SMTP_HOST` or `M4_WEBHOOK_URL` messages are marked SIMULATED. Subjects and recipients are sanitised
  against header injection.

#### Scheduling and the tick

Time-based rules run in `automation.tick()`: sync leads, move due follow-ups, flag stale leads, due-soon and overdue task
alerts, chase clients, resolve finished tasks, deliver the outbox. It runs (a) in a background thread every
`M4_TICK_SECONDS` (60), (b) from `POST /api/m4/automation/tick` (company login or the `X-M4-Tick-Key` header, for an
external cron), (c) from the "Run automation now" button and the demo time-travel buttons. It is safe to run many times.

### 5.6 Change management

#### 5.6.1 Baseline

When a lead becomes Approved, `changes.ensure_baseline` freezes its scope (features with complexity, integrations,
technologies), estimate and the client's budget and deadline as **baseline v1**. Every applied change adds a new
version. Creep is always measured against v1, so repeated small changes cannot hide.
Changes can only be raised after approval (stages Approved to In delivery).

#### 5.6.2 Where changes come from

| Source | Status on creation |
|---|---|
| Client message in the Discussion that looks like a change (`client_message`) | DETECTED (awaiting triage) |
| Client submits a request in their Changes tab (`client`) | DETECTED |
| Team logs a request or uploads a revised document (`company`, `document`) | IN_REVIEW |
| Client uploads a revised document (`client_document`) | DETECTED |

#### 5.6.3 Detection and analysis engine (`nlp.py`, offline, no model download)

1. **Signal**: `signal(text)` returns a probability that a message is a change request: strong verbs (add, remove,
   replace, redesign ...) 0.55, weaker wording (need, want ...) 0.30, polite request words 0.15 each, scope nouns (page,
   report, login ...) 0.15, budget or deadline change 0.50, combined as 1 minus the product of (1 minus each weight).
   Thanks, status questions and very short texts are damped. Messages at or above `min_confidence` become change requests.
2. **Clauses and intent**: text is split into clauses, each classified as ADD, REMOVE, MODIFY or REPLACE (for example
   "change X from A to B", "use B instead of A").
3. **Phrase extraction**: polite openers and articles are stripped; "X with A, B and C" becomes a head feature plus
   sub-features one complexity level lower; "search and filter on the list" keeps the shared context.
4. **Matching against the approved scope**: similarity is a blend of TF-IDF cosine (IDF from the baseline feature names),
   Jaccard, character-level fuzzy matching and containment. A score of 0.80 or more means *already in scope* (ignored with a
   warning), 0.50 or more means *the same feature* (a removal or modification of that feature), lower means a *new feature*.
5. **Complexity** of new items comes from keyword lists (for example ML, real-time, e-KYC are high; button, label, export are
   low; everything else medium). Names that look like vendors or "integration/API" become **integrations**.
6. **Budget and deadline cues**: amounts (INR, Rs, lakh, crore, k) with budget words, absolute or relative ("by 2 lakh");
   durations with direction words ("two weeks earlier", "extend by 10 days") and dates (ISO, dd/mm/yyyy, "30 June 2027").
7. **Output**: added, changed and removed items each with a plain-text reason, integrations, new budget, new delivery
   window, warnings (for example "Could not find X in the approved scope") and a confidence value.

A reviewer can always **edit** the analysis (rename, change complexity, remove or add items, integrations, budget, window)
and recalculate. Removed and changed items must exist in the approved scope; the server snaps names to it.

#### 5.6.4 Impact calculation (`changes.compute_impact`)

The host's `estimate()` (hours = (60 + feature hours + 32 per integration) x 1.35; features low 16 h, medium 36 h,
high 72 h; cost = hours x hourly rate; team and duration derived from hours) is the single source of numbers.

```
base      = estimate(current scope)
grossAdd  = estimate(scope + added + changed features at new complexity + rework + new integrations)
grossRem  = estimate(scope - removed features - removed integrations)
delta     = (grossAdd - base) - 0.7 x (base - grossRem)          # hours and duration
delta cost = delta hours x hourly rate
after     = quoted estimate stored on the lead + delta
```

- Removed scope recovers only **70%** of its effort (sunk work). `config.REMOVAL_RECOVERY`.
- Each changed feature adds **rework** of roughly half its effort (a pseudo-feature one complexity level lower, never below low).
- Feasibility, AI score and margin "after" come from re-running the host's `feasibility()` and `recommend()` on the new
  scope, new numbers and any new client budget or window.
- Projected delivery = baseline date + ceil(duration x 1.15). If the client has a target date, the slip in days is shown.

Worked example (demo clinic): baseline 405 h, INR 7,29,000, 40 days. The loyalty request adds one medium and three low
features: (36 + 3 x 16) = 84 h of development x 1.35 = 113 h, so +113 h (28% of the original effort), +INR 2,03,400, +11 days;
new total 518 h, INR 9,32,400, 51 days; margin 76% to 69%.

#### 5.6.5 Severity and approval policy

```
severity ratio = max( |delta hours| / original baseline hours ,  cumulative creep after the change, if positive )
LOW < 10%   MEDIUM >= 10%   HIGH >= 25%   CRITICAL >= 50%
```

- A change that pushes cost over the client's budget or misses their target date is raised to at least MEDIUM.
- **Second approver required** if severity is HIGH or CRITICAL, or cumulative creep reaches `creep_threshold` (25%).
- **Client acceptance required** if severity is above LOW. LOW changes are informational and applied on approval.

#### 5.6.6 Change request flow

```mermaid
stateDiagram-v2
    [*] --> DETECTED: client message, client request, client document
    [*] --> IN_REVIEW: logged by the team
    DETECTED --> IN_REVIEW: confirm for review
    DETECTED --> DISMISSED: not a change
    IN_REVIEW --> REJECTED
    IN_REVIEW --> APPROVED: approved, low impact (applied)
    IN_REVIEW --> AWAITING_CLIENT: approved, client acceptance needed
    AWAITING_CLIENT --> APPROVED: client accepts (applied)
    AWAITING_CLIENT --> DECLINED: client declines
    DETECTED --> WITHDRAWN
    IN_REVIEW --> WITHDRAWN
    AWAITING_CLIENT --> WITHDRAWN
```

- The person who confirmed or last edited the analysis is the **analyst**. For a major change the approver must be
  someone else (**four-eyes**, `M4_FOUR_EYES`). The Approve button is disabled with an explanation otherwise, and the
  server enforces it.
- If the client has no account on the lead, the team records the client's decision manually ("Client accepted/declined").
- A client who does not answer is reminded after `client_sla_days` and a "Chase the client" task is created.

#### 5.6.7 What happens when a change is applied

- The lead is updated: `extraction.features/integrations` (and `budget_inr`, `timeline_days`, `client_inputs.delivery_date`
  if they changed), `estimate`, `feasibility`, `recommendation` (the rationale gets a "re-scored" note). The original screens
  therefore show the new numbers immediately.
- A new baseline version is stored; creep metrics update.
- The host's own `scope_changes` list gets a final-state entry (never a pending one) so its legacy view stays consistent.
- A proposal draft is regenerated (a revised version once a proposal was sent) and a task to send it is created.
- The client and the team are notified and the timeline records it.

A change order (Markdown) can be downloaded for any change.

### 5.7 Proposals

Drafts are built from the approved scope and estimate with a fixed template (overview, scope table, deliverables, timeline,
cost table, assumptions, exclusions, validity). Versions: `initial`, `revised` (after changes, with a "changes since the
previous version" section) and `imported` (generated by the host's own button). Statuses: DRAFT, SENT, ACCEPTED, DECLINED,
SUPERSEDED. Sending sets the lead's `proposal` field (so the original client view works), moves the stage to Proposal
sent, notifies the client and schedules the follow-ups. The client can accept or decline; accepting moves the stage to
Client accepted and creates a kickoff task. Drafts are editable Markdown before sending.

### 5.8 Where Gemini is used (optional)

| Use | When | Fallback |
|---|---|---|
| Scope-change analysis refinement | When the team logs a change, and when the team confirms a detected change (not at the moment a client submits it or a message is auto-detected) | Offline engine |
| Proposal overview paragraph | When a draft is generated from the UI | Stored summary |

Safety: the message is passed as untrusted data, removed and changed names are mapped back to the approved scope, and
Gemini never produces prices, hours or dates (those come from the formulas). Any error or missing key falls back silently
to the offline engine. `M4_LLM=off` disables it even if a key exists. **The real Gemini path has only been tested with
stubs** (no key was available).

### 5.9 Permissions and security

| Capability | Company user | Second company user ("manager") | Client |
|---|---|---|---|
| See leads, workflow, changes, proposals | All leads | All leads | Own leads only (404 otherwise) |
| Dashboard, rules, outbox, tasks, stage moves, follow-ups, demo | Yes | Yes | No (403) |
| Log, confirm, edit, dismiss changes | Yes | Yes | Log own request only |
| Approve minor change | Yes | Yes | No |
| Approve major change | Only if not the analyst | Only if not the analyst | No |
| Accept or decline a released change or proposal | Record offline | Record offline | Yes, own leads |

Authentication is the host's bearer-token login. Clients only receive a reduced view of changes (no severity, margin, AI
score, analyst or internal comments) and only after the team releases them. Other controls: parameterised SQL, escaped
HTML in the UI, DOMPurify for proposal Markdown, 5 MB upload limit, constant-time comparison of the tick key, demo
endpoints disabled unless `M4_DEMO_MODE=1`, email headers sanitised, SMTP and webhook settings only from the server
environment. Inherited from the host and not changed: sessions never expire, demo accounts are seeded on an empty
database, no rate limiting.

---

## 6. UI guide

| Where | Who | What |
|---|---|---|
| Bell in the header | Everyone | Notifications with deep links; polled every 30 s |
| **Workflow** page (left menu) | Company | KPIs, pending actions, pipeline by stage, follow-ups, scope creep watch, rules, recent activity, outbox, demo controls |
| **Updates** page | Client | Things that need the client's attention and recent updates |
| Dashboard and My projects | Both | A "Pending actions" card is added on top (for clients only when something needs their attention) |
| Lead tab **Workflow** (client: **Progress**) | Both | Stage stepper, next action, tasks, follow-ups, stage controls (company), timeline |
| Lead tab **Changes** | Both | Baseline and creep meter, request form, change cards with analysis, impact, approval chain and actions |
| Lead tab **Proposals** | Both | Proposal versions, generate, edit, send, accept or decline |

The original "Scope changes" and "Proposal" tabs are replaced by Changes and Proposals (their backend endpoints still
exist but nothing in the UI calls them). `module4.js` reuses the host's UI helpers, so the look is identical.

---

## 7. API reference

Base path `/api/m4`, bearer token from the host login. "C" is company, "Any" is any logged-in user (clients are limited
to their own leads).

| Method and path | Who | Purpose |
|---|---|---|
| GET `/meta` | Any | Demo mode, AI mode, clock, stages |
| GET `/dashboard` | C | KPIs, funnel, creep watch, recent activity |
| GET `/tasks`, POST `/tasks` | Any, C | List pending actions (`status=open` or `done`, `lead_id`); create a manual task |
| POST `/tasks/{id}/complete`, `/reopen`, `/snooze` | Any, C, C | Close, reopen or push a task |
| GET `/notifications`, POST `/notifications/read-all`, `/notifications/{id}/read` | Any | Bell |
| GET `/leads/{id}/workflow` | Any | Stage, stepper, tasks, follow-ups, timeline |
| POST `/leads/{id}/stage` | C | Move the lead (validated), optional note and message to client |
| GET, PATCH `/followups`, `/followups/{id}`; POST `/followups/{id}/send`, `/skip` | C | Follow-up queue |
| GET `/leads/{id}/proposals`, POST `/leads/{id}/proposals` | Any, C | List versions; generate a draft |
| PATCH `/proposals/{id}`, POST `/proposals/{id}/send`, `/respond` | C, C, Any | Edit, send, accept or decline |
| GET `/leads/{id}/changes` | Any | Baseline, creep, change requests (reduced view for clients) |
| POST `/leads/{id}/changes`, `/leads/{id}/changes/from-document` | Any | Raise a change from text or a PDF/DOCX/TXT/MD |
| POST `/changes/{id}/confirm`, `/dismiss`, `/revise`, `/decision` | C | Triage, edit analysis, approve or reject |
| POST `/changes/{id}/client-response`, `/withdraw` | Any | Client accepts or declines; withdraw |
| GET `/changes/{id}/document` | Any | Change order as Markdown |
| GET `/rules`, PATCH `/rules/{id}` | C | Automation rules |
| GET `/outbox` | C | Message log |
| POST `/automation/tick` | C or tick key | Run time-based rules |
| POST `/demo/seed`, `/demo/time-travel`, `/demo/reset-clock` | C, demo mode only | Demo data and clock |

Interactive docs: http://localhost:8000/docs.

---

## 8. Configuration

Set in `.env` or the environment.

| Variable | Default | Meaning |
|---|---|---|
| `GEMINI_API_KEY` | empty | Optional. Enables Module 1 extraction and Module 4's AI refinement |
| `M4_DEMO_MODE` | off | Enables seed, time travel and the demo card. **Never on a public deployment** |
| `M4_TICK_SECONDS` | 60 | Background scheduler interval; 0 disables it |
| `M4_TICK_KEY` | empty | Secret for an external cron (`X-M4-Tick-Key` header) |
| `M4_FOUR_EYES` | on | Set to 0 to let one person approve major changes |
| `M4_LLM` | auto | `off` ignores the Gemini key |
| `SMTP_HOST`, `SMTP_PORT` (587), `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_STARTTLS` (1) | empty | Real email delivery |
| `M4_WEBHOOK_URL` | empty | Also post every message as `{"text": ...}` (Slack and Teams style) |
| `HOURLY_RATE` | 1800 | Host setting used by the estimate |

Business constants (severity bands, 70% recovery, rework mapping, 1.15 schedule buffer, stage transitions, default rules)
are in `module4/config.py`.

---

## 9. Testing

```bash
python -m pytest tests -q                                   # all 42
python -m pytest tests/test_flows.py -q                     # end-to-end API flows
python -m pytest tests -q -k four_eyes                      # by keyword
```

| File | Covers |
|---|---|
| `tests/test_nlp.py` (13) | Phrase splitting, matching, removal and modification, integration swaps, amounts, dates, detection signal |
| `tests/test_flows.py` (16) | Seed, baseline, detection, four-eyes approval, client acceptance, removal recovery, SLA escalation, follow-ups, host review integration, proposals, stage machine, rules, tasks, revised documents |
| `tests/test_security_and_llm.py` (13) | Access control, client isolation, reduced client view, demo gating, tick key, validation, injection strings, stubbed Gemini and fallback |

Each test uses its own temporary database and runs offline. Not covered: a real Gemini key, a real SMTP server, load or
multi-process behaviour, browser UI tests (the UI was checked manually end to end for company, manager and client).

---

## 10. Merging and hosting guide

### Merging with the other modules

1. Copy `module4/`, `static/module4.js` and `tests/` into the combined project.
2. Re-apply the three hooks (section 4): `module4.install(...)` in the backend, the `renderLead()` and `tabBody()` lines and the
   script tag in the UI, and `COPY module4 ./module4` in the Dockerfile. Search the code for `MODULE4 HOOK`.
3. Pass the final functions into `module4.Host(...)`. If a signature changed, wrap it there:
   - `estimate(features, integrations)` returns `{hours, cost, team_size, duration_days, breakdown}` and must be a pure
     function of the scope (impact is a difference of two estimates).
   - `feasibility(extraction, estimate)` and `recommend(feasibility, extraction, estimate)`.
   - `extract_text(filename, bytes)`, `gemini`, `gemini_json`, `current_user`, `db`, `Extraction`, `Feature`.
4. Storage contract: `leads(id, created_at, data JSON)` and `users(id, email, name, company, role)`. Lead fields read and
   written are listed in `module4/README.md`. If the storage changes, edit the helper functions in `module4/host.py`.
5. UI contract: `module4.js` uses these host globals: `api, busy, toast, card, cardTitle, badge, chips, empty, kpi,
   miniStat, esc, inr, inrShort, pretty, ago, fmtDate, icon, hydrateIcons, ICONS, TONE, TONE_CLS, STATUS_LABEL, go,
   renderNav, navItems, logout, setHeader, reloadCurrent, refreshLeads, isCompany, route, current, leadTab, me, token,
   marked, DOMPurify`.
6. Run `python -m pytest tests -q`, then the guided demo.

If Module 2 or 3 become trained models, nothing else changes as long as the three functions keep the shapes above.

### Publishing as a branch

```bash
git status                          # review
git add -A && git commit -m "Add Module 4: workflow automation and change management"
git push origin module4-workflow-change-management   # needs write access; otherwise push to a fork and open a PR
```

### Hosting checklist

- [ ] `module4` is copied into the image; `/api/m4/meta` returns 200 after login.
- [ ] `M4_DEMO_MODE` is **not** set; seeded demo accounts are removed or their passwords changed.
- [ ] Two company users exist if the four-eyes rule is wanted. The host has no UI for company users: add them where
      `seed_users()` creates accounts, or insert into `users` with role `company`.
- [ ] Persistent storage: the database is `leadassist.db` next to `app.py`. On Render's free tier the disk is ephemeral and
      data resets on every redeploy; attach a disk or move the database.
- [ ] Time-based rules: a sleeping instance cannot run the scheduler thread. Set `M4_TICK_KEY` and call
      `POST /api/m4/automation/tick` with header `X-M4-Tick-Key` from an external cron (for example every 15 minutes).
- [ ] Optional: `SMTP_*` or `M4_WEBHOOK_URL` for real notifications; `GEMINI_API_KEY` for AI features.
- [ ] Run a single server process. Several workers do not create duplicates (unique keys), but the in-process lock and the
      demo clock are per process.

---

## 11. Assumptions, limitations and next steps

**Assumptions to agree with the team (defaults in `config.py`)**
- Removed scope recovers 70% of effort; each changed feature adds about half its effort as rework.
- Severity bands 10/25/50% and the 25% creep threshold for a second approver; client acceptance for anything above LOW.
- A 15% schedule buffer for projected delivery (same as the host's feasibility function).

**Limitations**
- The offline NLP is heuristic: paraphrases and unusual phrasing can be missed or mis-matched, which is why every analysis
  is editable. A small labelled set of client messages would let you measure precision and recall for `nlp.signal` and
  `nlp.analyze` (good material for the project report) and tune the thresholds.
- The Gemini path, SMTP and webhook delivery are implemented but not tested against real services.
- SQLite with a per-process lock. The host's own save of a lead is a plain read-modify-write, so a simultaneous host and
  Module 4 write to the same lead can lose an update (rare; Module 4 keeps its writes to the lead minimal).
- Notifications are polled (30 s), not pushed. Lists are not paginated (tasks 200, outbox 100).
- Demo time travel moves only Module 4's clock; the host's timestamps stay real.
- Follow-up emails and notifications to a client require a client account linked to the lead.
- Sessions do not expire and demo accounts are seeded (host behaviour).

**Ideas**
- Embedding-based matching (for example sentence-transformers) behind the same return shape as `nlp.analyze`.
- A proper approver permission instead of "any other company user"; Postgres; push notifications; calendar of follow-ups;
  calibrating the effort model with real project data.

### Where to change things

| Goal | Edit |
|---|---|
| Thresholds, bands, recovery, stage transitions, default rules | `module4/config.py` |
| New rule | Add it to `config.RULES`, handle it in `automation.py` (event handlers or `tick`), add a resolver in `_resolved` for its task |
| New notification or email text | `automation.py`, `changes.py`, `proposals.py` |
| Better detection | `module4/nlp.py` (keep the returned dict shape) or `llm.py` |
| Proposal template | `proposals.build_markdown` |
| New screen or card | `static/module4.js` |

Conventions: Python 3.10+, type hints, `from __future__ import annotations`. Never open a transaction inside another
(`db.tx()`), and never call the network (Gemini, SMTP) while holding one.

---

## 12. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| No Workflow menu, no bell, no new tabs | `/static/module4.js` failed to load or `/api/m4/meta` fails (router not installed). Check the browser console and the hook in `app.py` |
| "Load demo data" and time-travel buttons missing | `M4_DEMO_MODE=1` is not set (put it in `.env` and restart) |
| 401 and back to the login screen after a restart | The database was recreated; the stored token is invalid. Log in again |
| Approve is disabled | Four-eyes rule: log in as another company user (the manager) or set `M4_FOUR_EYES=0` for single-user demos |
| "Scope changes can be raised once the lead is approved" | Changes are tracked against a baseline created at approval. Approve the lead first |
| A message was not detected as a change | Lower `change_detection.min_confidence` on the Workflow page, or log it manually; the text may need a clearer verb |
| Follow-ups never become ready | Time-based rules run on the tick: wait up to `M4_TICK_SECONDS`, press "Run automation now", or call the tick endpoint |
| Emails stay SIMULATED | No `SMTP_HOST` or `M4_WEBHOOK_URL` configured (expected) |
| `database is locked` | Another process holds the SQLite file; run one server process |
| Upload of a requirement document fails | The original upload needs `GEMINI_API_KEY`; use the demo data instead |
| `pip install` fails on a corporate network (certificate errors) | Use the company certificate bundle, or `uv pip install --system-certs ...` |
