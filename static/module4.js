/* LeadAssist Module 4 - Automated workflow and change management UI.
   Loaded after the host page script; it extends the host through the hooks listed in module4/README.md.
   It uses the host's helpers (api, card, badge, esc, busy, toast, ...) so the look and feel stays identical. */
(() => {
"use strict";

const M4 = window.M4 = { enabled: true, ready: false, meta: null, unread: 0, seen: 0, open: 0, overdue: 0, notes: [], edits: {}, views: {}, timer: null, proposals: [] };

/* ============================== small helpers ============================== */
const m4 = (path, opts) => api("/api/m4" + path, opts);
const send = (path, body) => m4(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
const val = (id) => ($(id)?.value ?? "").trim();
const stageLabel = (s) => (M4.meta?.stages || []).find(x => x.key === s)?.label || pretty(s);
const rel = (h) => { const a = Math.abs(h); return a < 1 ? `${Math.max(1, Math.round(a * 60))} min` : a < 48 ? `${Math.round(a)} h` : `${Math.round(a / 24)} days`; };
const dueText = (t) => t.due_in_hours == null ? "No due date" : t.overdue ? `Overdue by ${rel(t.due_in_hours)}` : `Due in ${rel(t.due_in_hours)}`;
const signed = (n, f = (x) => x) => (n > 0 ? "+" : n < 0 ? "-" : "") + f(Math.abs(n));
const pct = (n) => (n > 0 ? "+" : "") + n + "%";
const sectionTone = { emerald: "text-emerald-600", amber: "text-amber-600", rose: "text-rose-600", slate: "text-zinc-500" };
const group = (title, html, tone = "slate") => `<div><p class="mb-2 text-xs font-semibold uppercase tracking-wider ${sectionTone[tone]}">${title}</p>${html}</div>`;
const pill = (text, tone = "slate") => `<span class="inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset ${TONE_CLS[tone]}">${esc(text)}</span>`;
const failure = (e) => card(`<p class="flex items-center gap-2 text-sm text-rose-600">${icon("alert")}${esc(e.message)}</p>`);
const owns = (tab) => String(tab).startsWith("m4_");
const sid = (s) => String(s ?? "").replace(/[^\w-]/g, ""); // ids are interpolated into inline handlers
const paramLabel = (k) => pretty(k).replace(/\bSla\b/, "SLA");

Object.assign(ICONS, {
  bell: '<path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9M13.7 21a2 2 0 0 1-3.4 0"/>',
  bolt: '<path d="M13 2L4 14h7l-1 8 9-12h-7z"/>',
  list: '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
});
Object.assign(TONE, {
  NEW: "slate", UNDER_REVIEW: "amber", PROPOSAL_SENT: "brand", CLIENT_ACCEPTED: "emerald", IN_DELIVERY: "brand",
  COMPLETED: "emerald", CLOSED_LOST: "rose", DETECTED: "amber", IN_REVIEW: "amber", AWAITING_CLIENT: "brand",
  DECLINED: "rose", WITHDRAWN: "slate", DISMISSED: "slate", DRAFT: "slate", SENT: "brand", ACCEPTED: "emerald",
  SUPERSEDED: "slate", URGENT: "rose", NORMAL: "slate", SCHEDULED: "slate", READY: "amber", SKIPPED: "slate",
  SIMULATED: "slate", QUEUED: "amber", FAILED: "rose", GREEN: "emerald", AMBER: "amber", RED: "rose",
});
STATUS_LABEL.DETECTED = "Awaiting triage";
const SOURCE_LABEL = { client_message: "Detected in a client message", client: "Raised by the client", company: "Logged by the team",
  document: "Revised document", client_document: "Revised document from the client" };
const TASK_TAB = { review_lead: "overview", send_proposal: "m4_proposals", reply_client: "discussion", clarify_answer: "discussion",
  triage_change: "m4_changes", approve_change: "m4_changes", client_change_response: "m4_changes", chase_client: "m4_changes",
  offline_client_acceptance: "m4_changes" };
const EVENT_ICON = { "stage.changed": "arrow", "lead.created": "inbox", "task.created": "clock", "task.completed": "check", "task.escalated": "alert",
  "followup.scheduled": "send", "followup.sent": "send", "proposal.drafted": "file", "proposal.sent": "file", "proposal.responded": "file",
  "change.created": "layers", "change.triaged": "layers", "change.revised": "layers", "change.decided": "layers", "change.applied": "layers" };

/* ============================== shared row renderers ============================== */
const taskRow = (t, withLead = true) => `<div class="flex items-start gap-3 py-3">
  <span class="mt-0.5 ${t.overdue ? "text-rose-500" : "text-zinc-400"}">${icon(t.overdue ? "alert" : "clock")}</span>
  <div class="min-w-0 flex-1"><p class="text-sm font-medium">${esc(t.title)}</p>
    <p class="mt-0.5 text-xs text-zinc-500">${withLead && t.lead_title ? esc(t.lead_title) + " · " : ""}<span class="${t.overdue ? "font-medium text-rose-600" : ""}">${dueText(t)}</span>${t.detail ? " · " + esc(t.detail.length > 110 ? t.detail.slice(0, 110) + "…" : t.detail) : ""}</p></div>
  ${t.priority !== "NORMAL" && t.priority !== "LOW" ? badge(t.priority) : ""}
  <button onclick="M4.openLead('${sid(t.lead_id)}','${TASK_TAB[t.kind] || "m4_workflow"}')" class="btn-ghost py-1 text-xs">Open</button>
  <button onclick="M4.done(this,${Number(t.id)})" class="btn-ghost py-1 text-xs" title="Mark as done" aria-label="Mark as done">${icon("check")}</button></div>`;
const noTasks = (text) => `<p class="py-8 text-center text-sm text-zinc-500">${icon("check", "mx-auto mb-2 h-7 w-7 text-emerald-500")}${text}</p>`;

const eventRow = (e) => `<li class="flex gap-3"><span class="mt-0.5 grid h-7 w-7 shrink-0 place-items-center rounded-full bg-zinc-100 text-zinc-500 dark:bg-zinc-800">${icon(EVENT_ICON[e.type] || (e.type.startsWith("comment") ? "message" : "clock"), "h-3.5 w-3.5")}</span>
  <div class="min-w-0"><p class="text-sm">${esc(e.text)}</p><p class="text-xs text-zinc-400">${e.actor ? esc(e.actor) + " · " : ""}${ago(e.at)}</p></div></li>`;

const noteRow = (n) => `<button onclick="M4.openNote(${Number(n.id)},${n.lead_id ? `'${sid(n.lead_id)}'` : "null"},'${sid(n.tab || "overview")}')" class="flex w-full gap-3 px-4 py-3 text-left transition hover:bg-zinc-50 dark:hover:bg-zinc-800/60 ${n.read_at ? "opacity-60" : ""}">
  <span class="mt-1.5 h-2 w-2 shrink-0 rounded-full ${n.read_at ? "bg-transparent" : "bg-brand-600"}"></span>
  <span class="min-w-0 flex-1"><span class="block truncate text-sm font-medium">${esc(n.title)}</span>${n.body ? `<span class="mt-0.5 block truncate text-xs text-zinc-500">${esc(n.body)}</span>` : ""}<span class="mt-1 block text-[11px] text-zinc-400">${ago(n.created_at)}</span></span></button>`;

const stepper = (steps, closed) => `<ol class="flex items-start">${steps.map((s, i) => `
  <li class="flex ${i < steps.length - 1 ? "flex-1" : ""} items-start">
    <div class="flex w-16 flex-col items-center gap-1.5 text-center">
      <span class="grid h-8 w-8 place-items-center rounded-full text-xs font-bold ring-4 ring-white dark:ring-zinc-900 ${s.state === "done" ? "bg-emerald-500 text-white" : s.state === "current" ? (closed ? "bg-rose-500 text-white" : "bg-brand-600 text-white") : "bg-zinc-200 text-zinc-500 dark:bg-zinc-700"}">${s.state === "done" ? icon("check", "h-4 w-4") : i + 1}</span>
      <span class="text-[11px] font-medium leading-tight ${s.state === "todo" ? "text-zinc-400" : ""}">${esc(s.label)}</span></div>
    ${i < steps.length - 1 ? `<div class="mt-4 h-0.5 flex-1 ${s.state === "done" ? "bg-emerald-500" : "bg-zinc-200 dark:bg-zinc-700"}"></div>` : ""}</li>`).join("")}</ol>`;

/* ============================== host hooks ============================== */
M4.adjustTabs = (tabs, lead, company) => {
  if (!M4.enabled) return tabs;
  const keep = tabs.filter(t => t[0] !== "scope" && t[0] !== "proposal");
  return [...keep.slice(0, -1), ["m4_workflow", company ? "Workflow" : "Progress"], ["m4_changes", "Changes"], ["m4_proposals", "Proposals"], keep[keep.length - 1]];
};
M4.owns = (tab) => M4.enabled && owns(tab);
M4.tabBody = (tab, lead) => {
  queueMicrotask(() => M4.fill(tab, lead.id));
  return `<div id="m4Tab" data-tab="${tab}" class="space-y-6">${card('<div class="py-10 text-center text-sm text-zinc-400">Loading…</div>')}</div>`;
};
M4.fill = async (tab, leadId) => {
  const el = $("m4Tab");
  if (!el || el.dataset.tab !== tab) return;
  let html;
  try { html = await M4.views[tab](leadId); } catch (e) { html = failure(e); }
  const now = $("m4Tab");
  if (now && now.dataset.tab === tab && current?.id === leadId) { now.innerHTML = html; hydrateIcons(now); }
};
M4.rerender = () => (route.page === "lead" && owns(leadTab) ? M4.fill(leadTab, current.id) : Promise.resolve());
M4.refresh = async () => {
  if (route.page === "m4_board" || route.page === "m4_updates") await M4.page(route.page);
  else await M4.rerender();
  M4.poll();
};
M4.afterLeadChange = async (leadChanged) => {
  if (leadChanged) await reloadCurrent(await api(`/api/leads/${current.id}`));
  else await M4.refresh();
  M4.poll();
};
M4.openLead = (id, tab) => { leadTab = tab || "overview"; $("m4Panel")?.classList.add("hidden"); go("lead", id); };

/* ============================== notifications bell ============================== */
M4.bell = () => {
  const header = document.querySelector("header");
  if ($("m4Bell") || !header) return;
  const wrap = document.createElement("div");
  wrap.id = "m4Bell"; wrap.className = "relative";
  wrap.innerHTML = `<button onclick="M4.toggleBell(event)" class="btn-ghost relative px-2.5" title="Notifications" aria-label="Notifications">${icon("bell")}<span id="m4Badge" class="absolute -right-1.5 -top-1.5 hidden min-w-[18px] rounded-full bg-rose-600 px-1 text-center text-[10px] font-bold leading-[18px] text-white"></span></button>
    <div id="m4Panel" class="absolute right-0 top-12 z-50 hidden w-[380px] max-w-[92vw] overflow-hidden rounded-lg border border-zinc-200 bg-white shadow-xl dark:border-zinc-700 dark:bg-zinc-900"></div>`;
  header.insertBefore(wrap, header.querySelector("button.btn-primary"));
  document.addEventListener("click", (e) => { if (!e.target.closest("#m4Bell")) $("m4Panel")?.classList.add("hidden"); });
};
M4.toggleBell = (e) => { e.stopPropagation(); $("m4Panel").classList.toggle("hidden"); M4.paintPanel(); };
M4.paintPanel = () => {
  const panel = $("m4Panel"); if (!panel) return;
  panel.innerHTML = `<div class="flex items-center justify-between border-b border-zinc-100 px-4 py-3 dark:border-zinc-800"><p class="text-sm font-semibold">Notifications</p><button onclick="M4.readAll()" class="text-xs font-medium text-brand-600 hover:underline">Mark all read</button></div>
    <div class="max-h-96 divide-y divide-zinc-100 overflow-y-auto dark:divide-zinc-800">${M4.notes.length ? M4.notes.map(noteRow).join("") : `<p class="px-4 py-8 text-center text-sm text-zinc-500">You are all caught up.</p>`}</div>`;
};
M4.paint = () => {
  const badgeEl = $("m4Badge");
  if (badgeEl) { badgeEl.textContent = M4.unread > 99 ? "99+" : M4.unread; badgeEl.classList.toggle("hidden", !M4.unread); }
  if (!$("m4Panel")?.classList.contains("hidden")) M4.paintPanel();
  renderNav();
};
M4.poll = async (first) => {
  if (!token || !M4.enabled || !M4.ready) return;
  try {
    const [n, t] = await Promise.all([m4("/notifications?limit=15"), m4("/tasks")]);
    const fresh = n.items.filter(x => !x.read_at && x.id > M4.seen);
    if (!first && fresh.length) toast(fresh[0].title + (fresh.length > 1 ? ` (+${fresh.length - 1} more)` : ""));
    M4.seen = Math.max(M4.seen, 0, ...n.items.map(x => x.id));
    Object.assign(M4, { unread: n.unread, notes: n.items, open: t.length, overdue: t.filter(x => x.overdue).length });
    M4.paint();
  } catch { /* the next poll will retry */ }
};
M4.openNote = async (id, leadId, tab) => {
  try { await send(`/notifications/${id}/read`); } catch { }
  $("m4Panel")?.classList.add("hidden");
  if (leadId) M4.openLead(leadId, tab); else M4.poll();
};
M4.readAll = async () => { await send("/notifications/read-all"); await M4.poll(true); M4.paintPanel(); };

/* ============================== task actions ============================== */
M4.done = (btn, id) => busy(btn, async () => { await send(`/tasks/${id}/complete`); await M4.refresh(); });
M4.addTask = (btn) => busy(btn, async () => {
  const title = val("m4TaskTitle"); if (title.length < 3) throw new Error("Give the task a short title.");
  await send("/tasks", { lead_id: current.id, title, due_in_hours: Number(val("m4TaskDue")) || 24 });
  toast("Task added."); await M4.refresh();
});
M4.moveStage = (btn, to) => busy(btn, async () => {
  const note = val("m4StageNote");
  await send(`/leads/${current.id}/stage`, { to, note, message_to_client: $("m4StageMsg")?.checked ? note : "" });
  toast(`Moved to ${stageLabel(to)}.`);
  await M4.afterLeadChange(true);
});

/* ============================== follow-ups ============================== */
const followupItem = (f) => `<div class="py-3"><div class="flex items-start gap-3"><div class="min-w-0 flex-1"><p class="text-sm font-medium">${esc(f.subject)}</p>
  <p class="text-xs text-zinc-500">${f.lead_title ? esc(f.lead_title) + " · " : ""}${f.status === "READY" ? "ready to send" : f.status === "SCHEDULED" ? `scheduled in ${rel(f.send_in_hours ?? 0)}` : pretty(f.status)}${f.auto_send ? " · sends automatically" : ""}</p></div>${badge(f.status)}</div>
  ${f.status === "READY" || f.status === "SCHEDULED" ? `<details class="mt-2"><summary class="cursor-pointer text-xs font-medium text-brand-600">Preview and edit</summary>
    <textarea id="fuBody${f.id}" rows="6" class="input mt-2">${esc(f.body)}</textarea>
    <div class="mt-2 flex gap-2"><button onclick="M4.saveFu(this,${f.id})" class="btn-ghost py-1 text-xs">Save</button><button onclick="M4.sendFu(this,${f.id})" class="btn-primary py-1 text-xs">${icon("send")}Send now</button><button onclick="M4.skipFu(this,${f.id})" class="btn-ghost py-1 text-xs">Skip</button></div></details>` : ""}</div>`;
M4.saveFu = (btn, id) => busy(btn, async () => { await m4(`/followups/${id}`, { method: "PATCH", body: JSON.stringify({ body: val("fuBody" + id) }) }); toast("Follow-up saved."); });
M4.sendFu = (btn, id) => busy(btn, async () => {
  await m4(`/followups/${id}`, { method: "PATCH", body: JSON.stringify({ body: val("fuBody" + id) }) });
  await send(`/followups/${id}/send`); toast("Follow-up sent to the client."); await M4.afterLeadChange(route.page === "lead");
});
M4.skipFu = (btn, id) => busy(btn, async () => { await send(`/followups/${id}/skip`); toast("Follow-up skipped."); await M4.refresh(); });

/* ============================== workflow tab (lead) ============================== */
M4.views.m4_workflow = async (id) => {
  const w = await m4(`/leads/${id}/workflow`), company = isCompany();
  const controls = company ? `<div class="mt-5 border-t border-zinc-100 pt-4 dark:border-zinc-800"><p class="mb-2 text-sm font-medium">Move this lead</p>
      <textarea id="m4StageNote" rows="2" class="input" placeholder="Note for the timeline (optional)"></textarea>
      <label class="mt-2 flex items-center gap-2 text-xs text-zinc-500"><input id="m4StageMsg" type="checkbox" class="h-4 w-4"> Also send this note to the client</label>
      <div class="mt-3 flex flex-wrap gap-2">${w.allowed.length ? w.allowed.map(s => `<button onclick="M4.moveStage(this,'${s}')" class="btn-ghost">${icon("arrow")}${esc(stageLabel(s))}</button>`).join("") : '<span class="text-xs text-zinc-400">No further stages.</span>'}</div></div>` : "";
  const lifecycle = card(`${cardTitle("Lifecycle", "layers", badge(w.stage, w.stage_label))}
    ${w.closed ? '<p class="mb-4 rounded-md bg-rose-50 px-3 py-2 text-sm text-rose-700 dark:bg-rose-500/10 dark:text-rose-300">This lead is closed.</p>' : ""}
    <div class="overflow-x-auto pb-1">${stepper(w.stepper, w.closed)}</div>
    <p class="mt-3 text-xs text-zinc-500">In this stage since ${ago(w.since)}</p>
    <div class="mt-4 flex items-start gap-3 rounded-md bg-brand-50 p-4 text-sm text-brand-800 dark:bg-brand-500/10 dark:text-brand-200">${icon("bolt", "mt-0.5 h-4 w-4")}<div><p class="text-xs font-semibold uppercase tracking-wider opacity-70">${company ? "Next action" : "What happens next"}</p><p class="font-medium">${esc(w.next_action)}</p></div></div>${controls}`);
  const done = company && w.done_tasks.length ? `<details class="mt-3"><summary class="cursor-pointer text-xs text-zinc-500">Recently completed (${w.done_tasks.length})</summary><ul class="mt-2 space-y-1 text-xs text-zinc-500">${w.done_tasks.map(t => `<li>${icon("check", "mr-1 inline h-3 w-3 text-emerald-500")}${esc(t.title)} <span class="text-zinc-400">· ${t.status === "CANCELLED" ? "cancelled" : "done"} ${ago(t.completed_at)}</span></li>`).join("")}</ul></details>` : "";
  const addForm = company ? `<div class="mt-4 flex flex-wrap items-center gap-2 border-t border-zinc-100 pt-4 dark:border-zinc-800"><input id="m4TaskTitle" class="input h-9 flex-1 py-1" placeholder="Add a task for the team…"><input id="m4TaskDue" type="number" min="0" value="24" class="input h-9 w-24 py-1" title="Due in hours"><button onclick="M4.addTask(this)" class="btn-ghost h-9">${icon("plus")}Add</button></div>` : "";
  const tasks = card(`${cardTitle(company ? "Pending actions" : "Waiting on you", "clock")}${w.tasks.length ? `<div class="-my-3 divide-y divide-zinc-100 dark:divide-zinc-800">${w.tasks.map(t => taskRow(t, false)).join("")}</div>` : noTasks(company ? "Nothing is waiting on anyone." : "Nothing needs your attention right now.")}${done}${addForm}`);
  const pending = company ? w.followups.filter(f => f.status === "SCHEDULED" || f.status === "READY") : [];
  const sent = company ? w.followups.filter(f => f.status === "SENT" || f.status === "SKIPPED") : [];
  const followups = company ? card(`${cardTitle("Follow-ups", "send")}${pending.length ? `<div class="-my-3 divide-y divide-zinc-100 dark:divide-zinc-800">${pending.map(followupItem).join("")}</div>` : '<p class="py-4 text-sm text-zinc-500">No follow-ups are scheduled. They are created automatically for clarification questions and after a proposal is sent.</p>'}${sent.length ? `<details class="mt-3"><summary class="cursor-pointer text-xs text-zinc-500">History (${sent.length})</summary><ul class="mt-2 space-y-1 text-xs text-zinc-500">${sent.map(f => `<li>${esc(f.subject)} · ${pretty(f.status)}</li>`).join("")}</ul></details>` : ""}`) : "";
  const timeline = card(`${cardTitle("Timeline", "clock")}<ul class="space-y-4">${w.events.length ? w.events.map(eventRow).join("") : '<li class="text-sm text-zinc-500">No activity yet.</li>'}</ul>`);
  return lifecycle + tasks + followups + timeline;
};

/* ============================== changes tab (lead) ============================== */
const creepCard = (d) => {
  const cr = d.creep, tone = { GREEN: "#2f7d4f", AMBER: "#b7791f", RED: "#b83232" }[cr.level];
  const fill = Math.min(100, Math.max(0, cr.hours_pct) / Math.max(cr.threshold_pct, 1) * 100);
  return card(`${cardTitle("Scope baseline and creep", "shield", badge(cr.level, cr.level === "GREEN" ? "On baseline" : cr.level === "AMBER" ? "Drifting" : "Over threshold"))}
    <div class="grid grid-cols-2 gap-3 sm:grid-cols-4">${miniStat("Baseline", `v${cr.baseline_version}`)}${miniStat("Effort", `${cr.current.hours} h`)}${miniStat("Cost", inrShort(cr.current.cost))}${miniStat("Duration", `${cr.current.duration_days} d`)}</div>
    <div class="mt-5"><div class="mb-1.5 flex flex-wrap justify-between gap-2 text-sm"><span class="font-medium">Creep vs the original baseline</span><span class="font-semibold">${pct(cr.hours_pct)} effort · ${pct(cr.cost_pct)} cost · ${pct(cr.duration_pct)} time</span></div>
      <div class="h-2.5 overflow-hidden rounded-full bg-zinc-200/70 dark:bg-zinc-800"><div class="h-full rounded-full transition-all duration-700" style="width:${fill}%;background:${tone}"></div></div>
      <p class="mt-1.5 text-xs text-zinc-500">Original: ${cr.original.hours} h · ${inrShort(cr.original.cost)} · ${cr.original.duration_days} d. Creep above ${cr.threshold_pct}% needs a second approver.${cr.open_changes ? ` ${cr.open_changes} open request(s) would add ${cr.pending_hours} h.` : ""}</p></div>
    <div class="mt-4 flex flex-wrap gap-2">${d.baselines.map(x => `<span class="rounded-lg px-2.5 py-1 text-xs font-medium ring-1 ring-inset ${TONE_CLS.slate}" title="${esc(x.source)} · ${esc(x.created_at)}">v${x.version} · ${x.estimate.hours} h · ${inrShort(x.estimate.cost)}</span>`).join("")}</div>`);
};
const raiseCard = (d, company) => !d.can_raise
  ? card(`<p class="flex items-center gap-2 text-sm text-zinc-500">${icon("alert")}Scope changes are tracked against a baseline, which is created when the lead is approved.</p>`)
  : card(`${cardTitle(company ? "Log a change request" : "Request a change", "plus")}
    <textarea id="m4ChangeText" rows="3" class="input" placeholder="${company ? "Paste the client's message or describe the change, e.g. “Add a loyalty program with points and referral tracking, and deliver two weeks earlier.”" : "Describe what you would like to change, for example: “Please add WhatsApp reminders.”"}"></textarea>
    <div class="mt-3 flex flex-wrap items-center justify-between gap-3">
      <label class="btn-ghost cursor-pointer">${icon("upload")}Upload revised document<input type="file" accept=".pdf,.docx,.txt,.md" class="sr-only" onchange="M4.changeFromFile(this)"></label>
      <button onclick="M4.raise(this)" class="btn-primary">${icon("sparkles")}Analyse impact</button></div>
    <p class="mt-3 text-xs text-zinc-500">${company ? "Impact uses the same estimation formulas as the original estimate. Removed scope recovers only part of the effort." : "We will review your request and show the exact impact on cost and delivery date before anything changes."}</p>`);

const chain = (c, pol) => {
  const st = c.status;
  const steps = [["Raised", true, c.created_by], ["Analysed", st !== "DETECTED", st === "DETECTED" ? "awaiting triage" : c.analyst_name || ""],
    [pol.second_approver ? "Second approver" : "Approved", ["AWAITING_CLIENT", "APPROVED", "REJECTED"].includes(st), c.decided_by || "pending"],
    ["Client accepted", st === "APPROVED" && (!pol.client_acceptance || !!c.client_response), pol.client_acceptance ? (c.client_response ? pretty(c.client_response) : "pending") : "not required"],
    ["Applied", st === "APPROVED", c.applied_version ? `baseline v${c.applied_version}` : ""]];
  return `<ol class="flex flex-wrap gap-x-5 gap-y-2">${steps.map(([n, ok, who]) => `<li class="flex items-center gap-2 text-xs"><span class="grid h-5 w-5 place-items-center rounded-full ${ok ? "bg-emerald-500 text-white" : "bg-zinc-200 text-zinc-500 dark:bg-zinc-700"}">${ok ? icon("check", "h-3 w-3") : ""}</span><span><b>${n}</b>${who ? ` · ${esc(who)}` : ""}</span></li>`).join("")}</ol>`;
};
const beforeAfter = (imp) => {
  const row = (label, a, b) => `<tr><td class="py-1.5 text-zinc-500">${label}</td><td class="py-1.5 text-right">${a}</td><td class="py-1.5 text-right font-semibold">${b}</td></tr>`;
  const fb = imp.feasibility.before, fa = imp.feasibility.after, rb = imp.recommendation.before, ra = imp.recommendation.after;
  const margin = (r) => r.profit_margin == null ? "-" : `${Math.round(r.profit_margin * 100)}%`;
  return `<table class="w-full text-sm"><thead><tr class="text-left text-xs uppercase tracking-wider text-zinc-500"><th class="pb-1.5 font-semibold"></th><th class="pb-1.5 text-right font-semibold">Current</th><th class="pb-1.5 text-right font-semibold">After change</th></tr></thead><tbody class="divide-y divide-zinc-100 dark:divide-zinc-800">
    ${row("Cost", inr(imp.before.cost), inr(imp.after.cost))}${row("Effort", `${imp.before.hours} h`, `${imp.after.hours} h`)}${row("Duration", `${imp.before.duration_days} d`, `${imp.after.duration_days} d`)}
    ${row("Projected delivery", fmtDate(imp.timeline.projected_before), fmtDate(imp.timeline.projected_delivery))}
    ${fb && fa ? row("Feasibility", `${Math.round(fb.overall)}/100`, `${Math.round(fa.overall)}/100`) : ""}${rb.score != null ? row("AI score", `${rb.score}`, `${ra.score}`) : ""}${rb.profit_margin != null ? row("Profit margin", margin(rb), margin(ra)) : ""}</tbody></table>`;
};
const policyBlock = (imp) => {
  const p = imp.policy;
  return `<div class="flex flex-wrap gap-2">${pill(`${pretty(p.severity)} impact`, { LOW: "emerald", MEDIUM: "amber", HIGH: "orange", CRITICAL: "rose" }[p.severity])}${pill(p.second_approver ? "Second approver required" : "Single approver", p.second_approver ? "orange" : "slate")}${pill(p.client_acceptance ? "Client acceptance required" : "Informational for the client", "brand")}${p.flags.map(f => pill(f === "BUDGET" ? "Exceeds client budget" : "Misses client deadline", "rose")).join("")}</div>
    <ul class="mt-2 space-y-1">${p.reasons.map(r => `<li class="flex gap-2 text-xs text-zinc-500">${icon("arrow", "mt-0.5 h-3.5 w-3.5 text-brand-500")}${esc(r)}</li>`).join("")}</ul>`;
};
const diffBlock = (df) => {
  const names = (list) => list.map(i => typeof i === "string" ? i : `${i.name} · ${i.complexity}`);
  const items = (list, tone) => list.length ? chips(names(list), tone) : '<p class="text-xs text-zinc-400">None</p>';
  const extras = [...df.integrations_added.map(i => pill(`+ integration: ${i}`, "emerald")), ...df.integrations_removed.map(i => pill(`- integration: ${i}`, "rose")),
    df.budget_inr != null ? pill(`Client budget → ${inrShort(df.budget_inr)}`, "amber") : "", df.timeline_days != null ? pill(`Client window → ${df.timeline_days} days`, "amber") : ""].filter(Boolean);
  return `<div class="grid gap-4 sm:grid-cols-3">${group("Added", items(df.added, "emerald"), "emerald")}${group("Changed", items(df.modified, "amber"), "amber")}${group("Removed", items(df.removed.map(r => r.name), "rose"), "rose")}</div>
    ${extras.length ? `<div class="mt-3 flex flex-wrap gap-2">${extras.join("")}</div>` : ""}
    ${df.warnings.length ? `<ul class="mt-3 space-y-1">${df.warnings.map(w => `<li class="flex gap-2 text-xs text-amber-700 dark:text-amber-300">${icon("alert", "mt-0.5 h-3.5 w-3.5")}${esc(w)}</li>`).join("")}</ul>` : ""}`;
};
const changeActions = (c) => {
  const id = sid(c.id), doc = `<button onclick="M4.changeDoc('${id}')" class="btn-ghost">${icon("download")}Change order</button>`;
  if (c.status === "DETECTED") return `<div class="flex flex-wrap justify-end gap-2">${doc}<button onclick="M4.startEdit('${id}')" class="btn-ghost">Edit</button><button onclick="M4.dismiss(this,'${id}')" class="btn-ghost">Not a change</button><button onclick="M4.confirm(this,'${id}')" class="btn-primary">${icon("check")}Confirm for review</button></div>`;
  if (c.status === "IN_REVIEW") return `<label for="m4Cmt${id}" class="mb-1.5 block text-sm font-medium">Comment <span class="font-normal text-zinc-400">(optional)</span></label><textarea id="m4Cmt${id}" rows="2" class="input" placeholder="Shared with the client when it is released"></textarea>
    ${c.decide_block ? `<p class="mt-2 flex gap-2 rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:bg-amber-500/10 dark:text-amber-300">${icon("alert", "mt-0.5 h-3.5 w-3.5")}${esc(c.decide_block)}</p>` : ""}
    <div class="mt-3 flex flex-wrap justify-end gap-2">${doc}<button onclick="M4.startEdit('${id}')" class="btn-ghost">Edit</button><button onclick="M4.decide(this,'${id}','reject')" class="btn-danger">${icon("x")}Reject</button><button onclick="M4.decide(this,'${id}','approve')" class="btn-success" ${c.can_decide ? "" : "disabled"}>${icon("check")}Approve</button></div>`;
  if (c.status === "AWAITING_CLIENT") return `<p class="mb-3 text-sm text-zinc-500">Waiting for the client to accept the cost and timeline impact. If they agreed by phone or email, record it here.</p><div class="flex flex-wrap justify-end gap-2">${doc}<button onclick="M4.clientOffline(this,'${id}',false)" class="btn-ghost">Client declined</button><button onclick="M4.clientOffline(this,'${id}',true)" class="btn-success">${icon("check")}Client accepted</button></div>`;
  return `<div class="flex justify-end">${doc}</div>`;
};
const editor = (c) => {
  const e = M4.edits[c.id]; if (!e) return "";
  const level = (kind, i, cur) => `<select onchange="M4.edSet('${c.id}','${kind}',${i},'complexity',this.value)" class="input h-9 w-28 py-1">${["low", "medium", "high"].map(x => `<option ${x === cur ? "selected" : ""}>${x}</option>`).join("")}</select>`;
  const rows = (kind, label, withLevel) => `<div><p class="mb-1.5 text-xs font-semibold uppercase tracking-wider text-zinc-500">${label}</p>${e[kind].map((it, i) => `<div class="mb-1.5 flex items-center gap-2"><input value="${esc(it.name)}" ${kind === "added" ? `oninput="M4.edSet('${c.id}','${kind}',${i},'name',this.value)"` : "disabled"} class="input h-9 min-w-0 flex-1 py-1">${withLevel ? level(kind, i, it.complexity) : ""}<button onclick="M4.edDel('${c.id}','${kind}',${i})" class="btn-ghost h-9 px-2" title="Remove" aria-label="Remove">${icon("x")}</button></div>`).join("") || '<p class="text-xs text-zinc-400">None</p>'}</div>`;
  const field = (label, idp, v, type = "text") => `<div><label class="mb-1 block text-xs font-medium" for="${idp}${c.id}">${label}</label><input id="${idp}${c.id}" type="${type}" value="${esc(v)}" class="input h-9 py-1"></div>`;
  return `<div class="mt-5 rounded-md border border-brand-200 bg-brand-50/40 p-4 dark:border-brand-700 dark:bg-brand-500/5"><p class="mb-3 text-sm font-semibold">Edit the analysis</p>
    <div class="grid gap-4 md:grid-cols-3">${rows("added", "Added", true)}${rows("modified", "Changed", true)}${rows("removed", "Removed", false)}</div>
    <div class="mt-3 flex gap-2"><input id="m4New${c.id}" class="input h-9 flex-1 py-1" placeholder="Add a feature…"><button onclick="M4.edAdd('${c.id}')" class="btn-ghost h-9">${icon("plus")}Add</button></div>
    <div class="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">${field("Integrations added (comma separated)", "m4IA", e.integrations_added.join(", "))}${field("Integrations removed", "m4IR", e.integrations_removed.join(", "))}${field("Client budget (₹ lakh)", "m4Bud", e.budget_inr != null ? e.budget_inr / 1e5 : "", "number")}${field("Client delivery window (days)", "m4Win", e.timeline_days ?? "", "number")}</div>
    <div class="mt-4 flex justify-end gap-2"><button onclick="M4.cancelEdit('${c.id}')" class="btn-ghost">Cancel</button><button onclick="M4.saveEdit(this,'${c.id}')" class="btn-primary">${icon("sparkles")}Recalculate impact</button></div></div>`;
};
const changeCard = (c) => {
  const imp = c.impact, df = c.diff, dl = imp.delta, engine = df.engine === "gemini" ? "AI-assisted" : "Offline NLP";
  const text = c.text.length > 420 ? c.text.slice(0, 420) + "…" : c.text;
  return card(`<div class="flex flex-wrap items-start justify-between gap-3"><div class="flex flex-wrap gap-2">${badge(c.severity, `${pretty(c.severity)} impact`)}${badge(c.status)}${pill(SOURCE_LABEL[c.source] || c.source)}${pill(`${engine} · ${Math.round(df.confidence * 100)}% confidence`)}</div><span class="text-xs text-zinc-500">${esc(c.created_by)} · ${ago(c.created_at)}</span></div>
    <blockquote class="mt-3 whitespace-pre-wrap border-l-2 border-zinc-300 pl-3 text-sm text-zinc-600 dark:border-zinc-600 dark:text-zinc-300">${esc(text)}</blockquote>
    <p class="mt-3 text-sm">${esc(df.summary)}</p><div class="mt-4">${diffBlock(df)}</div>
    <div class="mt-5 grid grid-cols-2 gap-3 sm:grid-cols-4">${miniStat("Extra cost", signed(dl.cost, inrShort))}${miniStat("Extra effort", `${signed(dl.hours)} h`)}${miniStat("Extra time", `${signed(dl.duration_days)} d`)}${miniStat("Delivery", fmtDate(imp.timeline.projected_delivery))}</div>
    <div class="mt-5 grid gap-6 lg:grid-cols-2"><div>${beforeAfter(imp)}</div><div>${policyBlock(imp)}<div class="mt-4">${chain(c, imp.policy)}</div></div></div>
    <details class="mt-3"><summary class="cursor-pointer text-xs text-zinc-500">How this was calculated</summary><ul class="mt-2 list-disc space-y-1 pl-5 text-xs text-zinc-500">${imp.assumptions.map(a => `<li>${esc(a)}</li>`).join("")}</ul></details>
    ${c.decision_comment ? `<p class="mt-3 text-xs text-zinc-500">${esc(c.decided_by || "")}: ${esc(c.decision_comment)}</p>` : ""}
    <div class="mt-5 border-t border-zinc-100 pt-4 dark:border-zinc-800">${changeActions(c)}</div>${editor(c)}`);
};
const clientChange = (c) => {
  const imp = c.impact;
  const respond = c.needs_response ? `<label for="m4Cmt${sid(c.id)}" class="mb-1.5 mt-5 block text-sm font-medium">Your comment <span class="font-normal text-zinc-400">(optional)</span></label><textarea id="m4Cmt${sid(c.id)}" rows="2" class="input"></textarea>
    <div class="mt-3 flex flex-wrap justify-end gap-2"><button onclick="M4.changeDoc('${sid(c.id)}')" class="btn-ghost">${icon("download")}Change order</button><button onclick="M4.respondChange(this,'${sid(c.id)}',false)" class="btn-danger">Decline</button><button onclick="M4.respondChange(this,'${sid(c.id)}',true)" class="btn-success">${icon("check")}Accept change</button></div>` : "";
  const open = c.status === "DETECTED" || c.status === "IN_REVIEW";
  return card(`<div class="flex items-start justify-between gap-3">${badge(c.status, c.status_label)}<span class="text-xs text-zinc-500">${ago(c.created_at)}</span></div>
    <blockquote class="mt-3 whitespace-pre-wrap border-l-2 border-zinc-300 pl-3 text-sm text-zinc-600 dark:border-zinc-600 dark:text-zinc-300">${esc(c.text.slice(0, 420))}</blockquote>
    ${imp ? `<p class="mt-3 text-sm">${esc(c.summary || "")}</p><div class="mt-4 grid gap-4 sm:grid-cols-3">${group("Added", c.added.length ? chips(c.added, "emerald") : '<p class="text-xs text-zinc-400">None</p>', "emerald")}${group("Changed", c.modified.length ? chips(c.modified, "amber") : '<p class="text-xs text-zinc-400">None</p>', "amber")}${group("Removed", c.removed.length ? chips(c.removed, "rose") : '<p class="text-xs text-zinc-400">None</p>', "rose")}</div>
      <div class="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4">${miniStat("Extra cost", signed(imp.delta.cost, inrShort))}${miniStat("New total", inrShort(imp.after.cost))}${miniStat("Extra time", `${signed(imp.delta.duration_days)} d`)}${miniStat("New delivery", fmtDate(imp.timeline.projected_delivery))}</div>`
      : `<p class="mt-3 text-sm text-zinc-500">Our team is reviewing this request. We will show the impact on cost and delivery before anything changes.</p>`}
    ${c.decision_comment && c.status !== "DETECTED" && c.status !== "IN_REVIEW" ? `<p class="mt-3 text-xs text-zinc-500">Team note: ${esc(c.decision_comment)}</p>` : ""}${respond}
    ${open ? `<div class="mt-4 flex justify-end"><button onclick="M4.withdraw(this,'${sid(c.id)}')" class="btn-ghost">Withdraw request</button></div>` : ""}`);
};
M4.lastChanges = {};
M4.views.m4_changes = async (id) => {
  const d = await m4(`/leads/${id}/changes`), company = isCompany();
  (d.changes || []).forEach(c => { c.id = sid(c.id); });
  M4.lastChanges = Object.fromEntries((d.changes || []).map(c => [c.id, c]));
  const list = d.changes.length ? d.changes.map(c => company ? changeCard(c) : clientChange(c)).join("")
    : empty("layers", "No change requests yet", company ? "Scope changes appear here when a client message looks like a change, or when you log one above." : "Use the form above to ask for a change.");
  return (company && d.creep ? creepCard(d) : "") + raiseCard(d, company) + list;
};

M4.raise = (btn) => busy(btn, async () => {
  const text = val("m4ChangeText"); if (text.length < 5) throw new Error("Describe the change first.");
  const out = await send(`/leads/${current.id}/changes`, { text });
  toast(isCompany() ? `Impact analysed: ${out.impact.policy.severity.toLowerCase()} change.` : "Thanks, we received your request.");
  await M4.refresh();
});
M4.changeFromFile = async (input) => {
  const file = input.files[0]; if (!file) return;
  const form = new FormData(); form.append("files", file); form.append("notes", val("m4ChangeText"));
  try { await m4(`/leads/${current.id}/changes/from-document`, { method: "POST", body: form }); toast("Revised document analysed."); await M4.refresh(); }
  catch (e) { toast(e.message, "error"); } finally { input.value = ""; }
};
M4.confirm = (btn, id) => busy(btn, async () => { await send(`/changes/${id}/confirm`); toast("Confirmed for review."); await M4.refresh(); });
M4.dismiss = (btn, id) => {
  const reason = prompt("Why is this not a scope change? (optional)"); if (reason === null) return;
  busy(btn, async () => { await send(`/changes/${id}/dismiss`, { reason }); toast("Dismissed."); await M4.refresh(); });
};
M4.decide = (btn, id, decision) => busy(btn, async () => {
  const out = await send(`/changes/${id}/decision`, { decision, comment: val("m4Cmt" + id) });
  toast(out.status === "APPROVED" ? "Approved and applied: baseline updated." : out.status === "AWAITING_CLIENT" ? "Approved. Waiting for the client to accept." : "Change rejected.");
  await M4.afterLeadChange(out.status === "APPROVED");
});
M4.clientOffline = (btn, id, accept) => busy(btn, async () => {
  const out = await send(`/changes/${id}/client-response`, { accept, comment: "Recorded by the team" });
  toast(accept ? "Client acceptance recorded: baseline updated." : "Client decline recorded.");
  await M4.afterLeadChange(out.status === "APPROVED");
});
M4.respondChange = (btn, id, accept) => busy(btn, async () => {
  await send(`/changes/${id}/client-response`, { accept, comment: val("m4Cmt" + id) });
  toast(accept ? "Thanks, the change is now part of your project." : "You declined this change.");
  await M4.afterLeadChange(accept);
});
M4.withdraw = (btn, id) => busy(btn, async () => { await send(`/changes/${id}/withdraw`); toast("Request withdrawn."); await M4.refresh(); });
M4.changeDoc = async (id) => {
  try {
    const { markdown } = await m4(`/changes/${id}/document`);
    const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([markdown], { type: "text/markdown" })); a.download = `change-order-${id}.md`; a.click();
  } catch (e) { toast(e.message, "error"); }
};
M4.startEdit = (id) => { M4.edits[id] = JSON.parse(JSON.stringify(M4.lastChanges[id].diff)); M4.rerender(); };
M4.cancelEdit = (id) => { delete M4.edits[id]; M4.rerender(); };
M4.edCapture = (id) => {
  const e = M4.edits[id], list = (s) => val(s + id).split(",").map(x => x.trim()).filter(Boolean), bud = val("m4Bud" + id), win = val("m4Win" + id);
  e.integrations_added = list("m4IA"); e.integrations_removed = list("m4IR");
  e.budget_inr = bud === "" ? null : Math.round(parseFloat(bud) * 1e5); e.timeline_days = win === "" ? null : parseInt(win, 10);
};
M4.edSet = (id, kind, i, field, v) => { M4.edits[id][kind][i][field] = v; };
M4.edDel = (id, kind, i) => { M4.edCapture(id); M4.edits[id][kind].splice(i, 1); M4.rerender(); };
M4.edAdd = (id) => {
  const name = val("m4New" + id); if (!name) return;
  M4.edCapture(id); M4.edits[id].added.push({ name, complexity: "medium", was: null, why: "Added manually" }); M4.rerender();
};
M4.saveEdit = (btn, id) => busy(btn, async () => {
  M4.edCapture(id); await send(`/changes/${id}/revise`, { diff: M4.edits[id] });
  delete M4.edits[id]; toast("Impact recalculated."); await M4.refresh();
});

/* ============================== proposals tab (lead) ============================== */
const proposalCard = (p, company, latest) => {
  const actions = company
    ? (p.status === "DRAFT" ? `<button onclick="M4.toggleEditP(${p.id})" class="btn-ghost">Edit</button><button onclick="M4.sendProposal(this,${p.id})" class="btn-primary">${icon("send")}Send to client</button>` : "")
    : (p.status === "SENT" ? `<button onclick="M4.respondProposal(this,${p.id},false)" class="btn-danger">Decline</button><button onclick="M4.respondProposal(this,${p.id},true)" class="btn-success">${icon("check")}Accept proposal</button>` : "");
  return card(`<div class="flex flex-wrap items-center justify-between gap-3"><div class="flex flex-wrap items-center gap-2"><h3 class="font-semibold">Version ${p.version}</h3>${badge(p.status)}<span class="text-xs text-zinc-500">${pretty(p.kind)} · ${p.sent_at ? "sent " + ago(p.sent_at) : "drafted " + ago(p.created_at)}${p.source === "gemini" ? " · AI overview" : ""}</span></div>
    <div class="flex flex-wrap gap-2"><button onclick="M4.downloadProposal(${p.id})" class="btn-ghost">${icon("download")}Download</button>${actions}</div></div>
    ${!company && p.status === "SENT" ? `<textarea id="m4PC${p.id}" rows="2" class="input mt-4" placeholder="Comment (optional)"></textarea>` : ""}
    <details class="mt-4" ${latest ? "open" : ""}><summary class="cursor-pointer text-sm font-medium text-brand-600">Document</summary><article class="prose-proposal mt-3 text-sm text-zinc-700 dark:text-zinc-300">${DOMPurify.sanitize(marked.parse(p.body))}</article></details>
    ${company && p.status === "DRAFT" ? `<div id="m4PE${p.id}" class="mt-3 hidden"><textarea id="m4PT${p.id}" rows="14" class="input font-mono text-xs">${esc(p.body)}</textarea><div class="mt-2 flex justify-end"><button onclick="M4.saveProposal(this,${p.id})" class="btn-ghost">Save draft</button></div></div>` : ""}
    ${p.response_comment ? `<p class="mt-3 text-xs text-zinc-500">Client note: ${esc(p.response_comment)}</p>` : ""}`);
};
M4.views.m4_proposals = async (id) => {
  const d = await m4(`/leads/${id}/proposals`), company = isCompany();
  M4.proposals = d.proposals;
  const head = company ? card(`${cardTitle("Proposals", "file")}<div class="flex flex-col gap-3 rounded-md bg-zinc-50 p-4 dark:bg-zinc-800/50 sm:flex-row sm:items-center sm:justify-between"><p class="text-sm text-zinc-600 dark:text-zinc-400">Drafts are generated from the approved scope and estimate, and refreshed after every approved change. Nothing reaches the client until you send it.</p>${d.can_create ? `<button onclick="M4.newProposal(this)" class="btn-primary shrink-0">${icon("sparkles")}Generate new draft</button>` : ""}</div>`) : "";
  const list = d.proposals.length ? d.proposals.map((p, i) => proposalCard(p, company, i === 0)).join("")
    : empty("file", "No proposal yet", company ? (d.can_create ? "A draft is created automatically when a lead is approved." : "Approve the lead to create a proposal.") : "Your proposal will appear here once our team shares it.");
  return head + list;
};
M4.newProposal = (btn) => busy(btn, async () => { await send(`/leads/${current.id}/proposals`, { use_ai: true }); toast("New draft created."); await M4.refresh(); });
M4.toggleEditP = (id) => $("m4PE" + id)?.classList.toggle("hidden");
M4.saveProposal = (btn, id) => busy(btn, async () => { await m4(`/proposals/${id}`, { method: "PATCH", body: JSON.stringify({ body: val("m4PT" + id) }) }); toast("Draft saved."); await M4.refresh(); });
M4.sendProposal = (btn, id) => {
  if (!confirm("Send this proposal to the client? They will be notified.")) return;
  busy(btn, async () => { await send(`/proposals/${id}/send`); toast("Proposal sent. Follow-ups are scheduled."); await M4.afterLeadChange(true); });
};
M4.respondProposal = (btn, id, accept) => busy(btn, async () => {
  await send(`/proposals/${id}/respond`, { accept, comment: val("m4PC" + id) });
  toast(accept ? "Thank you, the proposal is accepted." : "Proposal declined."); await M4.afterLeadChange(true);
});
M4.downloadProposal = (id) => {
  const p = M4.proposals.find(x => x.id === id); if (!p) return;
  const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([p.body], { type: "text/markdown" }));
  a.download = `${current.project_title.replace(/[^a-z0-9]+/gi, "-").toLowerCase()}-proposal-v${p.version}.md`; a.click();
};

/* ============================== global pages ============================== */
const demoCard = () => !(M4.meta.demo_mode && isCompany()) ? "" : card(`${cardTitle("Demo controls", "bolt", `<span class="text-xs text-zinc-500">${M4.meta.llm === "gemini" ? "AI: Gemini" : "AI: offline engine"} · clock ${M4.meta.clock_offset_days >= 0 ? "+" : ""}${M4.meta.clock_offset_days} days</span>`)}
  <p class="mb-3 text-sm text-zinc-500">Load sample leads, then move the clock to watch follow-ups, SLA escalations and reminders fire. Log in as <b>manager@leadassist.local</b> / manager123 in another browser to approve major changes (four-eyes rule).</p>
  <div class="flex flex-wrap gap-2"><button onclick="M4.seed(this)" class="btn-primary">${icon("upload")}Load demo data</button>${[1, 3, 7].map(d => `<button onclick="M4.travel(this,${d})" class="btn-ghost">${icon("clock")}+${d} day${d > 1 ? "s" : ""}</button>`).join("")}<button onclick="M4.resetClock(this)" class="btn-ghost">Reset clock</button></div>`);
const ruleRow = (r) => `<div class="py-3"><div class="flex items-start gap-3"><input type="checkbox" class="mt-1 h-4 w-4" ${r.enabled ? "checked" : ""} data-rule="${r.id}" data-k="__enabled" onchange="M4.saveRule('${r.id}')" aria-label="Enable ${esc(r.name)}">
  <div class="min-w-0 flex-1"><p class="text-sm font-medium">${esc(r.name)} <span class="ml-1 text-[11px] font-normal text-zinc-400">${esc(r.kind)}</span></p><p class="text-xs text-zinc-500">${esc(r.description)}</p>
  <div class="mt-2 flex flex-wrap gap-3">${Object.entries(r.params).map(([k, v]) => typeof v === "boolean"
    ? `<label class="flex items-center gap-1.5 text-xs text-zinc-500"><input type="checkbox" class="h-3.5 w-3.5" ${v ? "checked" : ""} data-rule="${r.id}" data-k="${k}" onchange="M4.saveRule('${r.id}')">${paramLabel(k)}</label>`
    : `<label class="flex items-center gap-1.5 text-xs text-zinc-500">${paramLabel(k)}<input type="number" step="any" min="0" value="${v}" data-rule="${r.id}" data-k="${k}" onchange="M4.saveRule('${r.id}')" class="input h-7 w-20 px-2 py-0 text-xs"></label>`).join("")}</div></div></div></div>`;

M4.views.boardPage = async () => {
  const [d, tasks, fus, rules, mail] = await Promise.all([m4("/dashboard"), m4("/tasks"), m4("/followups"), m4("/rules"), m4("/outbox?limit=12")]);
  const k = d.kpis, max = Math.max(1, ...d.funnel.map(f => f.count));
  const funnel = d.funnel.map(f => `<div><div class="mb-1 flex justify-between text-sm"><span class="${f.count ? "" : "text-zinc-400"}">${esc(f.label)}</span><span class="font-semibold">${f.count}</span></div><div class="h-2 overflow-hidden rounded-full bg-zinc-100 dark:bg-zinc-800"><div class="h-full rounded-full bg-brand-600 dark:bg-brand-400" style="width:${f.count / max * 100}%"></div></div></div>`).join("");
  const creepRows = d.creep.length ? d.creep.map(c => `<button onclick="M4.openLead('${sid(c.lead_id)}','m4_changes')" class="flex w-full items-center gap-3 py-3 text-left"><div class="min-w-0 flex-1"><p class="truncate text-sm font-medium">${esc(c.title)}</p><p class="text-xs text-zinc-500">${esc(c.client_name)} · ${c.open_changes} open change(s)</p></div>${badge(c.level, pct(c.hours_pct))}</button>`).join("") : '<p class="py-6 text-center text-sm text-zinc-500">No leads have drifted from their baseline.</p>';
  return `<div class="animate-fadeUp space-y-6">${demoCard()}
    <div class="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">${kpi("Open tasks", k.open_tasks, "list", `${k.due_today} due within 24 h`, "brand")}${kpi("Overdue", k.overdue_tasks, "alert", k.overdue_tasks ? "Escalated automatically" : "Everything is on track", k.overdue_tasks ? "rose" : "emerald")}${kpi("Changes in flight", k.changes_open, "layers", `${k.awaiting_approver} in review · ${k.awaiting_client} with clients`, "amber")}${kpi("Follow-ups", k.followups_ready, "send", `ready to send · ${k.followups_scheduled} scheduled`, "brand")}</div>
    <div class="grid gap-6 xl:grid-cols-3"><div class="xl:col-span-2">${card(`${cardTitle("Pending actions", "clock", `<button onclick="M4.tick(this)" class="btn-ghost py-1 text-xs">${icon("bolt")}Run automation now</button>`)}${tasks.length ? `<div class="-my-3 divide-y divide-zinc-100 dark:divide-zinc-800">${tasks.slice(0, 12).map(t => taskRow(t)).join("")}</div>` : noTasks("No pending actions.")}`)}</div>
      ${card(`${cardTitle("Pipeline by stage", "trend")}<div class="space-y-3">${funnel}</div>`)}</div>
    <div class="grid gap-6 xl:grid-cols-2">${card(`${cardTitle("Follow-ups", "send")}${fus.length ? `<div class="-my-3 divide-y divide-zinc-100 dark:divide-zinc-800">${fus.map(followupItem).join("")}</div>` : '<p class="py-6 text-center text-sm text-zinc-500">No follow-ups waiting. They are drafted automatically for clarification questions and after proposals.</p>'}`)}
      ${card(`${cardTitle("Scope creep watch", "shield")}<div class="-my-3 divide-y divide-zinc-100 dark:divide-zinc-800">${creepRows}</div>`)}</div>
    <div class="grid gap-6 xl:grid-cols-2">${card(`${cardTitle("Automation rules", "bolt", `<span class="text-xs text-zinc-500">Changes apply immediately</span>`)}<div class="-my-3 divide-y divide-zinc-100 dark:divide-zinc-800">${rules.map(ruleRow).join("")}</div>`)}
      ${card(`${cardTitle("Recent activity", "clock")}<ul class="space-y-4">${d.recent.map(e => eventRow({ ...e, actor: e.actor })).join("") || '<li class="text-sm text-zinc-500">Nothing yet.</li>'}</ul>`)}</div>
    ${card(`${cardTitle("Message outbox", "send", `<span class="text-xs text-zinc-500">Simulated until SMTP or a webhook is configured</span>`)}${mail.length ? `<div class="overflow-x-auto"><table class="w-full text-sm"><thead><tr class="text-left text-xs uppercase tracking-wider text-zinc-500"><th class="pb-2 font-semibold">To</th><th class="pb-2 font-semibold">Subject</th><th class="pb-2 font-semibold">Status</th><th class="pb-2 text-right font-semibold">When</th></tr></thead><tbody class="divide-y divide-zinc-100 dark:divide-zinc-800">${mail.map(m => `<tr><td class="py-2 pr-3">${esc(m.recipient)}</td><td class="max-w-xs truncate py-2 pr-3">${esc(m.subject)}</td><td class="py-2 pr-3">${badge(m.status)}</td><td class="py-2 text-right text-xs text-zinc-500">${ago(m.created_at)}</td></tr>`).join("")}</tbody></table></div>` : '<p class="py-4 text-sm text-zinc-500">No messages yet.</p>'}`)}</div>`;
};
M4.views.updatesPage = async () => {
  const [tasks, n] = await Promise.all([m4("/tasks"), m4("/notifications?limit=40")]);
  return `<div class="animate-fadeUp space-y-6">${card(`${cardTitle("Needs your attention", "alert")}${tasks.length ? `<div class="-my-3 divide-y divide-zinc-100 dark:divide-zinc-800">${tasks.map(t => taskRow(t)).join("")}</div>` : noTasks("Nothing needs your attention right now.")}`)}
    ${card(`${cardTitle("Recent updates", "bell", `<button onclick="M4.readAll().then(M4.refresh)" class="text-sm font-medium text-brand-600 hover:underline">Mark all read</button>`)}${n.items.length ? `<div class="-mx-2 divide-y divide-zinc-100 dark:divide-zinc-800">${n.items.map(noteRow).join("")}</div>` : '<p class="py-6 text-center text-sm text-zinc-500">No updates yet.</p>'}`)}</div>`;
};
M4.page = async (name) => {
  route = { page: name }; renderNav(); window.scrollTo({ top: 0 });
  const main = $("main"), company = name === "m4_board";
  setHeader(company ? "Automation" : "Client portal", company ? "Workflow" : "Updates");
  main.innerHTML = '<div class="grid h-64 place-items-center text-zinc-400">Loading…</div>';
  let html;
  try { html = await (company ? M4.views.boardPage() : M4.views.updatesPage()); } catch (e) { html = failure(e); }
  if (route.page === name) { main.innerHTML = html; hydrateIcons(main); }
};
M4.widget = async (who) => {
  try {
    const main = $("main"), tasks = await m4("/tasks");
    if (!main || route.page !== (who === "company" ? "dashboard" : "home") || $("m4Widget")) return;
    let right = "";
    if (who === "company") {
      const d = await m4("/dashboard");
      right = card(`${cardTitle("Scope creep watch", "shield")}${d.creep.length ? d.creep.map(c => `<button onclick="M4.openLead('${sid(c.lead_id)}','m4_changes')" class="flex w-full items-center gap-3 py-2 text-left"><span class="min-w-0 flex-1 truncate text-sm">${esc(c.title)}</span>${badge(c.level, pct(c.hours_pct))}</button>`).join("") : '<p class="py-4 text-sm text-zinc-500">No drift from baseline.</p>'}`);
    }
    const left = card(`${cardTitle(who === "company" ? "Pending actions" : "Needs your attention", "clock", who === "company" ? `<button onclick="go('m4_board')" class="text-sm font-medium text-brand-600 hover:underline dark:text-brand-400">Open workflow</button>` : `<button onclick="go('m4_updates')" class="text-sm font-medium text-brand-600 hover:underline dark:text-brand-400">All updates</button>`)}${tasks.length ? `<div class="-my-3 divide-y divide-zinc-100 dark:divide-zinc-800">${tasks.slice(0, 4).map(t => taskRow(t)).join("")}</div>` : noTasks("Nothing is waiting right now.")}`);
    if (!tasks.length && who === "client") return;
    main.insertAdjacentHTML("afterbegin", `<div id="m4Widget" class="mb-6 grid gap-6 ${who === "company" ? "xl:grid-cols-3" : ""}"><div class="${who === "company" ? "xl:col-span-2" : ""}">${left}</div>${right}</div>`);
    hydrateIcons(main);
  } catch { /* the widget is optional */ }
};

/* ============================== board actions ============================== */
const summarize = (t) => Object.entries(t).filter(([, v]) => v).map(([k, v]) => `${pretty(k)}: ${v}`).join(", ") || "nothing was due";
M4.afterDemo = async () => { M4.meta = await m4("/meta"); await refreshLeads(); await M4.refresh(); };
M4.seed = (btn) => busy(btn, async () => {
  const r = await send("/demo/seed");
  toast(r.created.length ? `Demo data loaded. Manager login: ${r.manager_login?.email} / ${r.manager_login?.password}` : "Demo data is already loaded.");
  await M4.afterDemo();
});
M4.travel = (btn, days) => busy(btn, async () => { const r = await send("/demo/time-travel", { days }); toast(`Clock +${days} day(s): ${summarize(r.tick)}.`); await M4.afterDemo(); });
M4.resetClock = (btn) => busy(btn, async () => { await send("/demo/reset-clock"); toast("Clock reset."); await M4.afterDemo(); });
M4.tick = (btn) => busy(btn, async () => { toast(`Automation ran: ${summarize(await send("/automation/tick"))}.`); await M4.afterDemo(); });
M4.saveRule = async (id) => {
  const body = { params: {} };
  document.querySelectorAll(`[data-rule="${id}"]`).forEach(el => {
    const v = el.type === "checkbox" ? el.checked : Number(el.value);
    if (el.dataset.k === "__enabled") body.enabled = v; else body.params[el.dataset.k] = v;
  });
  try { await m4(`/rules/${id}`, { method: "PATCH", body: JSON.stringify(body) }); toast("Rule saved."); } catch (e) { toast(e.message, "error"); }
};

/* ============================== wiring into the host ============================== */
const hostGo = go, hostNavItems = navItems, hostRenderNav = renderNav, hostLogout = logout;
go = async function (page, arg) {
  if (me && !M4.ready && M4.enabled) M4.init();
  if (M4.enabled && (page === "m4_board" || page === "m4_updates")) return M4.page(page);
  await hostGo(page, arg);
  if (M4.enabled && page === "dashboard" && isCompany()) M4.widget("company");
  if (M4.enabled && page === "home" && !isCompany()) M4.widget("client");
};
navItems = function () {
  const base = hostNavItems();
  if (!M4.enabled || !M4.meta) return base;
  return isCompany() ? [...base.slice(0, 2), ["m4_board", "bolt", "Workflow"], ...base.slice(2)] : [...base, ["m4_updates", "bell", "Updates"]];
};
renderNav = function () {
  hostRenderNav();
  const count = M4.overdue || M4.open, target = document.querySelector('#nav button[onclick*="m4_board"], #nav button[onclick*="m4_updates"]');
  if (target && count) target.insertAdjacentHTML("beforeend", `<span class="rounded-full px-2 py-0.5 text-xs font-semibold ${M4.overdue ? "bg-rose-100 text-rose-700 dark:bg-rose-500/20 dark:text-rose-300" : "bg-amber-100 text-amber-700 dark:bg-amber-500/20 dark:text-amber-300"}">${count}</span>`);
};
logout = async function () {
  clearInterval(M4.timer); M4.ready = false; M4.meta = null; M4.unread = M4.open = M4.overdue = M4.seen = 0; $("m4Bell")?.remove();
  return hostLogout.apply(this, arguments);
};
M4.init = async () => {
  if (M4.ready) return;
  M4.ready = true;
  try { M4.meta = await m4("/meta"); } catch { M4.enabled = false; M4.ready = false; return; }
  M4.bell(); await M4.poll(true);
  M4.timer = setInterval(M4.poll, 30000);
  renderNav();
};
})();
