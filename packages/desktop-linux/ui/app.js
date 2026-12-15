// Aethyros for Linux: the interface. It talks to the host only: /api/* reaches the Aethyros service, /engine/* the
// Aethyros Engine, /host/* what only the host can do (chats, preferences, attachments, added providers).
import { Live, lensName, tokens } from "./live.js";
import { esc, markdown } from "./md.js";

const $ = (selector, root = document) => root.querySelector(selector);
const TERMINAL = new Set(["COMPLETED", "FAILED", "CANCELLED", "BUDGET_EXCEEDED", "NEEDS_USER_INPUT"]);
const KIND_ICON = { edit: "✎", shell: "$", read: "▤", search: "⌕", web: "◍", agent: "◆", mcp: "⧉", other: "•" };
const LEVELS = ["minimal", "low", "medium", "high", "max", "xhigh"];

// ---- calls ---------------------------------------------------------------------------------------------------------------

async function call(path, { method = "GET", body, headers = {} } = {}) {
  const init = { method, headers: { ...headers }, credentials: "same-origin" };
  if (body !== undefined) {
    if (body instanceof Blob || body instanceof ArrayBuffer) init.body = body;
    else { init.body = JSON.stringify(body); init.headers["Content-Type"] = "application/json"; }
  }
  const reply = await fetch(path, init);
  const text = await reply.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!reply.ok) {
    const detail = data && typeof data === "object" ? (data.detail ?? data.refused ?? data.data?.message ?? data.message) : data;
    const message = typeof detail === "string" ? detail : Array.isArray(detail) ? detail.map((d) => d.msg).join("; ") : `The request failed (${reply.status}).`;
    const error = new Error(message);
    error.status = reply.status;
    throw error;
  }
  return data;
}
const api = (path, options) => call(`/api/${path}`, options);
const engine = (path, options) => call(`/engine/${path}`, options);
const host = (path, options) => call(`/host/${path}`, options);

// ---- state ---------------------------------------------------------------------------------------------------------------

const S = {
  prefs: {}, chats: [], active: null, turns: {}, providers: [], connected: [], models: [], health: null, info: null,
  attachments: [], panelTab: "chat", activityFilter: null, activityOpen: new Set(), open: new Set(), closed: new Set(), askState: {}, memory: null, sending: false,
  draftProject: null, projectFolder: null, sendingSupervisor: false,
  following: true, delegateFocus: null, composerTurn: null,
};

const pref = (key, fallback) => (S.prefs[key] === undefined ? fallback : S.prefs[key]);
let prefsTimer;
function setPref(key, value) {
  S.prefs[key] = value;
  clearTimeout(prefsTimer);
  prefsTimer = setTimeout(() => host("prefs", { method: "PUT", body: S.prefs }).catch(() => {}), 250);
}

let chatsTimer;
function saveChats() {
  clearTimeout(chatsTimer);
  chatsTimer = setTimeout(() => host("chats", { method: "PUT", body: { chats: S.chats } }).catch((e) => toast(e.message, true)), 300);
}

const activeChat = () => S.chats.find((c) => c.id === S.active) || null;
const currentProject = () => activeChat() ? activeChat().project || null : S.draftProject;
const knownProjects = () => [...new Set([...pref("projects", []), ...S.chats.map((chat) => chat.project).filter(Boolean)])].sort();
const projectName = (path) => path ? path.split("/").at(-1) : "No project";
const lastTurn = (chat = activeChat()) => (chat && chat.turns.length ? chat.turns[chat.turns.length - 1] : null);
const turnState = (id) => (S.turns[id] ||= { id, cursor: 0, live: new Live(), status: "", loaded: false });
const liveTurn = () => { const t = lastTurn(); return t && !TERMINAL.has(turnState(t.id).status) && turnState(t.id).status ? t : null; };
const modelKey = (m) => (m ? `${m.providerID}|${m.modelID}` : "");

function toast(text, error = false) {
  const el = $("#toast");
  el.textContent = text;
  el.className = `toast show${error ? " error" : ""}`;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (el.className = "toast"), error ? 6000 : 2800);
}

function clock(seconds) {
  const s = Math.max(0, Math.round(seconds));
  return s >= 60 ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}` : `${s} s`;
}
function duration(seconds) {
  const s = Math.max(1, Math.round(seconds));
  return s >= 60 ? `${Math.floor(s / 60)} min ${s % 60} s` : `${s} s`;
}
function ago(iso) {
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} hour${s >= 7200 ? "s" : ""} ago`;
  return `${Math.floor(s / 86400)} day${s >= 172800 ? "s" : ""} ago`;
}
const uid = () => (crypto.randomUUID ? crypto.randomUUID() : Math.random().toString(36).slice(2) + Date.now().toString(36));

// ---- catalog -------------------------------------------------------------------------------------------------------------

async function loadCatalog() {
  try {
    const catalog = await engine("provider");
    S.providers = (catalog.all || []).sort((a, b) => a.name.localeCompare(b.name));
    S.connected = catalog.connected || [];
    S.models = [];
    for (const provider of S.providers) {
      if (!S.connected.includes(provider.id)) continue;
      for (const [id, model] of Object.entries(provider.models || {})) {
        S.models.push({ providerID: provider.id, modelID: id, title: model.name || id, provider: provider.name,
                        variants: orderVariants(Object.keys(model.variants || {})) });
      }
    }
    S.models.sort((a, b) => a.provider.localeCompare(b.provider) || a.title.localeCompare(b.title));
    const chosen = pref("model", null);
    if (chosen && !S.models.some((m) => modelKey(m) === modelKey(chosen))) setPref("model", null);
    if (!pref("model", null) && S.models.length) setPref("model", { providerID: S.models[0].providerID, modelID: S.models[0].modelID });
  } catch (error) {
    toast(`Could not read the providers: ${error.message}`, true);
  }
  renderTop();
  renderComposer();
}

function orderVariants(list) {
  return [...list].sort((a, b) => (LEVELS.indexOf(a) + 1 || 99) - (LEVELS.indexOf(b) + 1 || 99));
}
const modelInfo = (ref) => S.models.find((m) => modelKey(m) === modelKey(ref));
function modelTitle(ref) {
  if (!ref) return "Choose a model";
  const m = modelInfo(ref);
  return m ? `${m.provider} / ${m.title}` : `${ref.providerID} / ${ref.modelID}`;
}
function chosenVariant(ref) {
  const m = modelInfo(ref);
  const level = pref("variants", {})[modelKey(ref)];
  return m && level && m.variants.includes(level) ? level : null;
}

// ---- turns ---------------------------------------------------------------------------------------------------------------

async function refreshTurn(id) {
  const turn = turnState(id);
  if (turn.refreshing) return;
  turn.refreshing = true;
  try {
    for (;;) {
      const page = await api(`v1/tasks/${id}/trace?after=${turn.cursor}`);
      if (!Array.isArray(page) || !page.length) break;
      for (const event of page) turn.live.apply(event);
      turn.cursor = page[page.length - 1].seq;
      if (page.length < 100) break;
    }
    const head = await api(`v1/tasks/${id}`);
    turn.status = head.status;
    if (TERMINAL.has(turn.status) && !turn.result) {
      try { turn.result = (await api(`v1/tasks/${id}/result`)).result || {}; } catch { turn.result = {}; }
      if (turn.status !== "COMPLETED") {
        try {
          const trace = await api(`v1/tasks/${id}/trace?after=0`);
          const end = [...trace].reverse().find((e) => e.kind === turn.status);
          turn.stop = end && end.detail ? (end.detail.reason || end.detail.error_type || "") : "";
        } catch { /* the reason is optional */ }
      }
    }
    turn.loaded = true;
    turn.error = null;
  } catch (error) {
    turn.error = error.status === 404 ? "This turn is no longer in the service." : error.message;
    if (error.status === 404) { turn.status = "FAILED"; turn.loaded = true; }
  } finally {
    turn.refreshing = false;
  }
}

const wanted = (id) => { const t = turnState(id); return !t.loaded || !TERMINAL.has(t.status) || t.live.learningActive; };

async function poll() {
  const chat = activeChat();
  const jobs = [];
  if (chat) for (const ref of chat.turns.slice(-12)) if (wanted(ref.id)) jobs.push(refreshTurn(ref.id));
  const wasLive = !!liveTurn();
  await Promise.all(jobs);
  if (jobs.length) render();
  if (S.delegateFocus) await refreshDelegate();
  if (wasLive && !liveTurn()) refreshContext();
  setTimeout(poll, liveTurn() ? 450 : 1500);
}

async function pollOthers() {
  // Turns still running in other chats: their sidebar dot, and their answer when they are opened.
  for (const chat of S.chats) {
    if (chat.id === S.active) continue;
    const ref = lastTurn(chat);
    if (ref && turnState(ref.id).status && !TERMINAL.has(turnState(ref.id).status)) await refreshTurn(ref.id);
  }
  renderChats();
  setTimeout(pollOthers, 4000);
}

async function ensureMemory() {
  try {
    const current = await api("v1/memory/settings");
    const on = current?.episodic?.record && current?.episodic?.retrieve && current?.semantic?.record && current?.semantic?.retrieve;
    if (on) return;
    await api("v1/memory/settings", { method: "PUT", body: {
      episodic: { record: true, retrieve: true }, semantic: { record: true, retrieve: true },
      retention_days: current?.retention_days ?? 90, store_text: current?.store_text ?? false } });
  } catch { /* memory is optional */ }
}

function chatSession(chat) {
  for (const ref of [...chat.turns].reverse()) { const s = turnState(ref.id).live.session; if (s) return s; }
  return null;
}

async function send(supervisor = false) {
  const input = $(supervisor ? "#supervisor-input" : "#input");
  let message = input.value.trim();
  const files = supervisor ? [] : S.attachments.map((a) => a.path);
  if (!message && files.length) message = files.length === 1 ? "Take a look at the attached file." : "Take a look at the attached files.";
  if (!message || S.sending || S.sendingSupervisor) return;
  const direct = !supervisor && pref("strategy", "aethyros") === "direct";
  const startingChat = S.active, project = currentProject();
  const running = liveTurn();
  if (running) {
    const mention = message.toLowerCase().startsWith("@aethyros");
    const to = !direct && (mention || supervisor) ? "aethyros" : "worker";
    if (to === "aethyros" && running.direct) return;
    if (supervisor) { S.sendingSupervisor = true; renderPanel(); }
    try {
      const body = { text: mention ? message.slice(9).trim() : message, to };
      if (files.length && to === "worker") body.attachments = files;
      await api(`v1/tasks/${running.id}/messages`, { method: "POST", body });
      input.value = ""; autosize();
      if (body.attachments) S.attachments = [];
      await refreshTurn(running.id); render();
      return;
    } catch (error) {
      if (error.status === 409) {
        try { turnState(running.id).status = (await api(`v1/tasks/${running.id}`)).status; } catch { /* Leave the message in the composer. */ }
      }
      if (error.status !== 409 || !TERMINAL.has(turnState(running.id).status) || S.active !== startingChat || liveTurn()) {
        toast(`The message did not reach the task: ${error.message}`, true);
        return;
      }
    }
    finally { S.sendingSupervisor = false; renderPanel(); }
  }
  const model = pref("model", null);
  if (!model) { toast("Choose a model first, at the top of the window.", true); return; }
  const mention = !direct && message.toLowerCase().startsWith("@aethyros");
  const address = !direct && (mention || supervisor) ? "aethyros" : "worker";
  const objective = mention ? message.slice(9).trim() : message;
  let chat = activeChat();
  const body = { objective, strategy: "duo", sources: [], model: { providerID: model.providerID, modelID: model.modelID },
                 max_dispatches: 16, duration_seconds: 1800,
                 permission_mode: pref("permissionMode", "ask"), compact_at: pref("compactAt", 0.8) };
  const session = chat ? chatSession(chat) : null;
  if (session) body.session = session;
  if (project) body.project = project;
  if (files.length) body.attachments = files;
  const variant = chosenVariant(model);
  if (variant) body.variant = variant;
  if (direct) body.supervision = "direct";
  else {
    const brain = pref("brain", null) || model;
    body.brain = { providerID: brain.providerID, modelID: brain.modelID };
    const brainVariant = chosenVariant(brain);
    if (brainVariant) body.brain_variant = brainVariant;
    body.brain_parallel = pref("parallel", 2);
    body.brain_depth = pref("depth", "balanced");
    body.address = address;
    if (address === "aethyros") {
      body.supervisor_history = supervisorMessages().slice(-8).map((m) => `${m.fromUser ? "You" : "Aethyros"}: ${m.text}`.slice(0, 4000));
    }
    body.retrieval = { search: true, urls: true };
    body.memory = { record: true, retrieve: true };
  }
  S.sending = true; renderComposer();
  try {
    if (!direct) await ensureMemory();
    const task = await api("v1/tasks", { method: "POST", body, headers: { "Idempotency-Key": uid() } });
    const now = new Date().toISOString();
    if (!chat) {
      chat = { id: uid(), title: objective.slice(0, 70), project, turns: [], created: now, updated: now };
      S.chats.unshift(chat);
      if (S.active === startingChat) S.active = chat.id;
    }
    chat.turns.push({ id: task.id, message: objective, strategy: "duo", model: modelTitle(model),
                      address: address === "aethyros" ? "aethyros" : undefined, direct: direct || undefined,
                      attachments: files.length ? S.attachments.map((a) => a.name) : undefined });
    chat.updated = now;
    S.chats.sort((a, b) => b.updated.localeCompare(a.updated));
    turnState(task.id).status = "PENDING";
    saveChats();
    input.value = ""; autosize();
    if (files.length) S.attachments = [];
    render();
    refreshTurn(task.id).then(render);
  } catch (error) {
    toast(error.message, true);
  } finally {
    S.sending = false; renderComposer();
  }
}

async function control(id, body) {
  try { await api(`v1/tasks/${id}/control`, { method: "POST", body }); await refreshTurn(id); render(); }
  catch (error) { toast(error.message, true); }
}

async function stop() {
  const running = liveTurn();
  if (!running) return;
  try { await api(`v1/tasks/${running.id}/control`, { method: "POST", body: { action: "stop", text: "Stopped by the user" } }); }
  catch { try { await api(`v1/tasks/${running.id}/cancel`, { method: "POST" }); } catch (error) { toast(error.message, true); } }
  await refreshTurn(running.id); render();
}

// ---- context and permissions ----------------------------------------------------------------------------------

S.context = {};          // chat id -> {used, limit}
S.compacting = null;

function contextNow() {
  const ref = lastTurn();
  if (ref && turnState(ref.id).live.context) return turnState(ref.id).live.context;
  return S.active ? S.context[S.active] || null : null;
}
function compactingNow() {
  const ref = lastTurn();
  return !!((ref && turnState(ref.id).live.compacting) || (S.compacting && S.compacting === S.active));
}

async function refreshContext() {
  const chat = activeChat(), ref = lastTurn();
  if (!chat || !ref || liveTurn()) return;
  try {
    const reply = await api(`v1/tasks/${ref.id}/context`);
    if (reply.session) { S.context[chat.id] = { used: reply.used || 0, limit: reply.limit || null }; renderComposer(); }
  } catch { /* the gauge stays as it was */ }
}

async function compactNow() {
  const chat = activeChat(), ref = lastTurn();
  if (!chat || !ref || liveTurn() || S.compacting) return;
  S.compacting = chat.id; renderComposer(); contextPopover(true);
  try {
    const reply = await api(`v1/tasks/${ref.id}/compact`, { method: "POST" });
    S.context[chat.id] = { used: reply.after || 0, limit: reply.limit || null };
    turnState(ref.id).loaded = false;
    await refreshTurn(ref.id);
    toast(`Compacted: ${tokens(reply.before || 0)} → ${tokens(reply.after || 0)} tokens.`);
  } catch (error) { toast(`Could not compact this chat: ${error.message}`, true); }
  S.compacting = null;
  render(); contextPopover(true);
}

async function togglePermissionMode() {
  const next = pref("permissionMode", "ask") === "full" ? "ask" : "full";
  setPref("permissionMode", next);
  renderComposer();
  const running = liveTurn();
  if (running) await control(running.id, { action: "permission_mode", mode: next });
}

function contextPopover(refreshOnly = false) {
  const existing = $(".context-pop");
  if (refreshOnly && !existing) return;
  closePopover();
  const use = contextNow();
  const share = use && use.limit ? Math.min(1, use.used / use.limit) : 0;
  const at = pref("compactAt", 0.8);
  const tint = share >= (at || 0.8) ? "var(--alert)" : share >= (at || 0.8) - 0.15 ? "var(--amber)" : "var(--gold)";
  const anchor = $("#context-gauge").getBoundingClientRect();
  const box = document.createElement("div");
  box.className = "popover context-pop";
  box.style.left = `${Math.max(12, Math.min(window.innerWidth - 372, anchor.left + anchor.width / 2 - 180))}px`;
  box.style.bottom = `${window.innerHeight - anchor.top + 10}px`;
  box.style.setProperty("--tint", tint);
  const busy = compactingNow(), running = !!liveTurn();
  box.innerHTML = `<div class="head"><b>Context</b><span class="pct" style="color:${tint}">${use && use.limit ? Math.round(share * 100) + "%" : "—"}</span></div>
    <div class="bar"><i style="width:${Math.max(3, share * 100)}%"></i>${at ? `<b style="left:${at * 100}%"></b>` : ""}</div>
    <p>${use ? (use.limit ? `${tokens(use.used)} of ${tokens(use.limit)} tokens in the conversation` : `${tokens(use.used)} tokens in the conversation`) : "Nothing in this chat's context yet."}</p>
    <p class="foot">${at ? `Aethyros compacts the conversation once it passes ${Math.round(at * 100)}%, before your next message: earlier turns become a summary and the work goes on with room to think.`
                          : "Automatic compaction is off. The engine still compacts on its own if the window fills up."}</p>
    <div class="row2"><div class="seg small">${[[0, "Off"], [0.7, "70%"], [0.8, "80%"], [0.9, "90%"]].map(([v, l]) => `<button data-compact-at="${v}" class="${at === v ? "on" : ""}">${l}</button>`).join("")}</div>
      <button class="btn primary" data-compact-now ${running || busy || !use || !use.used ? "disabled" : ""}>${busy ? "Compacting…" : "Compact now"}</button></div>`;
  $("#popover-root").appendChild(box);
  box.addEventListener("click", (e) => {
    const t = e.target.closest("button");
    if (!t) return;
    if (t.dataset.compactAt !== undefined) { setPref("compactAt", Number(t.dataset.compactAt)); contextPopover(true); renderComposer(); }
    else if (t.matches("[data-compact-now]")) compactNow();
  });
}

// ---- rendering: thread ---------------------------------------------------------------------------------------------------

function thoughtHTML(t, key) {
  const live = !t.done;
  const seconds = ((t.ended || new Date()) - (t.started || new Date())) / 1000;
  const open = live ? !S.closed.has(key) : S.open.has(key);
  const label = live ? `Thinking · ${clock(seconds)}` : `Thought for ${duration(seconds)}`;
  return `<div class="card thinking${live ? " live" : ""}" data-toggle="${esc(key)}" data-live="${live ? 1 : 0}">
    <div class="summary" style="display:flex;gap:8px;align-items:center;cursor:pointer;color:var(${live ? "--signal" : "--muted"});font-size:12.5px">
      ${live ? '<span class="spin"></span>' : '<span>✦</span>'}<span>${label}</span><span class="chev" style="margin-left:auto">${open ? "⌃" : "⌄"}</span></div>
    ${open && t.text.trim() ? `<div class="body">${esc(t.text.trim())}</div>` : ""}</div>`;
}

function diffHTML(diff) {
  return diff.split("\n").map((line) => {
    const cls = line.startsWith("+") && !line.startsWith("+++") ? "add" : line.startsWith("-") && !line.startsWith("---") ? "del" : line.startsWith("@@") ? "hunk" : "";
    return `<span class="${cls}">${esc(line)}</span>`;
  }).join("\n");
}

function toolHTML(tool, turnId) {
  const key = `tool:${tool.id}`;
  const running = tool.status === "running" || tool.status === "pending";
  const error = tool.status === "error" || (tool.exit != null && tool.exit !== 0);
  const open = S.open.has(key) || (tool.permission && !tool.allowed);
  const title = tool.kind === "shell" ? (tool.command || tool.title) : (tool.path || tool.url || tool.title || tool.tool);
  let meta = running ? "running" : error ? (tool.exit != null ? `exit ${tool.exit}` : "failed") : "";
  if (tool.kind === "edit" && (tool.added || tool.removed)) meta = `+${tool.added} −${tool.removed}`;
  const body = tool.diff ? `<pre class="diff">${diffHTML(tool.diff)}</pre>` : tool.output ? `<pre>${esc(tool.output.slice(-6000))}</pre>` : "";
  const permission = tool.permission && !tool.allowed ? `<div class="permission"><span>The worker asks to run this.</span>
      <button class="btn" data-permission="once" data-request="${esc(tool.permission)}" data-turn="${turnId}">Allow once</button>
      <button class="btn" data-permission="always" data-request="${esc(tool.permission)}" data-turn="${turnId}">Always allow</button>
      <button class="btn danger" data-permission="reject" data-request="${esc(tool.permission)}" data-turn="${turnId}">Reject</button></div>` : "";
  const allowed = tool.allowed ? `<div class="allowed">${{ once: "Allowed once", always: "Always allowed", reject: "Rejected", auto: "Approved · full access" }[tool.allowed] || tool.allowed}</div>` : "";
  return `<div class="card tool${running ? " running" : ""}${error ? " error" : ""}">
    <button class="head" data-toggle="${esc(key)}"><span class="kind">${running ? '<span class="spin"></span>' : KIND_ICON[tool.kind] || "•"}</span>
      <span class="title">${esc(title)}</span><span class="meta">${esc(meta)}</span></button>
    ${open && body ? body : ""}${permission}${allowed}</div>`;
}

function askHTML(ask, turnId) {
  const done = ask.answers || ask.dismissed;
  const state = (S.askState[ask.id] ||= ask.questions.map(() => ({ picked: [], text: "" })));
  const blocks = ask.questions.map((q, qi) => {
    const answered = ask.answers && ask.answers[qi];
    const options = q.options.map((o) => {
      const on = done ? (answered || []).includes(o.label) : state[qi].picked.includes(o.label);
      return `<button class="opt${on ? " on" : ""}" ${done ? "disabled" : ""} data-ask="${esc(ask.id)}" data-q="${qi}" data-label="${esc(o.label)}">
        ${esc(o.label)}${o.description ? `<small>${esc(o.description)}</small>` : ""}</button>`;
    }).join("");
    const custom = !done && q.custom ? `<input type="text" placeholder="Or type your answer" data-ask-text="${esc(ask.id)}" data-q="${qi}" value="${esc(state[qi].text)}">` : "";
    const typed = done && answered ? answered.filter((a) => !q.options.some((o) => o.label === a)) : [];
    return `${q.header ? `<h4>${esc(q.header)}</h4>` : ""}<div class="q">${esc(q.question)}</div>
      <div class="opts">${options}</div>${custom}${typed.length ? `<div class="hint">You answered: ${esc(typed.join(", "))}</div>` : ""}`;
  }).join("");
  const who = ask.who === "aethyros" ? "Aethyros asks" : "The worker asks";
  const footer = done ? `<div class="hint">${ask.dismissed ? "Skipped" : "Answered"}</div>`
    : `<div class="row"><button class="btn" data-ask-skip="${esc(ask.id)}" data-turn="${turnId}">Skip</button>
       <button class="btn primary" data-ask-send="${esc(ask.id)}" data-turn="${turnId}">Answer</button></div>`;
  return `<div class="card ask${done ? " done" : ""}"><div class="who" style="margin-bottom:6px"><span class="av ${ask.who === "aethyros" ? "ae" : ""}">${ask.who === "aethyros" ? "A" : "W"}</span>${who}</div>${blocks}${footer}</div>`;
}

function planHTML(plan) {
  const total = plan.items.length || 1;
  const done = plan.items.filter((i) => i.status === "completed").length;
  const r = 11, c = 2 * Math.PI * r;
  const ring = `<svg class="ring" viewBox="0 0 28 28"><circle cx="14" cy="14" r="${r}" fill="none" stroke="var(--chip)" stroke-width="3"/>
    <circle cx="14" cy="14" r="${r}" fill="none" stroke="var(--gold)" stroke-width="3" stroke-linecap="round" stroke-dasharray="${c}" stroke-dashoffset="${c * (1 - done / total)}" transform="rotate(-90 14 14)"/></svg>`;
  return `<div class="card plan"><div class="head">${ring}<b>Plan</b><span class="rev">${done} of ${plan.items.length} done${plan.revisions ? ` · revised ${plan.revisions}×` : ""}</span></div>
    <ul>${plan.items.map((i) => `<li class="${esc(i.status)}"><span class="box">${i.status === "completed" ? "✓" : ""}</span><span>${esc(i.content)}</span></li>`).join("")}</ul></div>`;
}

function itemHTML(item, turn, ref) {
  const live = turn.live;
  switch (item.type) {
    case "you":
      return `<div class="you${item.aethyros ? " to-aethyros" : ""}">${item.aethyros ? '<span class="to">TO AETHYROS</span>' : ""}${esc(item.text)}</div>${
        item.files && item.files.length ? `<div class="sent-files">${item.files.map((a) => `<span class="file-chip">📄 <span>${esc(a)}</span></span>`).join("")}</div>` : ""}`;
    case "thought": { const t = live.thoughts[item.pid]; return t ? thoughtHTML(t, `${ref.id}:${item.pid}`) : ""; }
    case "draft": return `<div class="reply draft">${markdown(live.drafts[item.pid] || "")}</div>`;
    case "tools": return `<div class="tools">${item.pids.filter((p) => live.tools[p] && (!live.delegates[p] || live.tools[p].permission)).map((p) => toolHTML(live.tools[p], ref.id)).join("")}</div>`;
    case "worker": return `<div class="reply">${markdown(item.text)}</div>`;
    case "step": {
      const st = item.step, directive = st.action === "instruct" || st.action === "pause";
      return `<div class="card step${directive ? " directive" : ""}"><div><div class="lens">AETHYROS · ${esc(lensName(st.lens))}</div>
        <div>${esc(st.message || st.reason)}</div>${st.cause ? `<div class="hint">Cause: ${esc(st.cause)}</div>` : ""}</div></div>`;
    }
    case "xreply": return `<div class="who"><span class="av ae">A</span>Aethyros</div><div class="reply">${markdown(item.text)}</div>`;
    case "note": return `<div class="note${item.warn ? " warn" : ""}">${esc(item.text)}</div>`;
    case "failure": {
      const f = live.failures[item.n];
      return `<div class="card failure"><b>${esc(f.title)}</b>${f.message ? `<p>${esc(f.message.slice(0, 600))}</p>` : ""}
        <div class="meta">${esc([f.provider && `${f.provider}${f.model ? " / " + f.model : ""}`, f.status && `HTTP ${f.status}`, f.retrying ? "retrying" : ""].filter(Boolean).join(" · "))}</div></div>`;
    }
    case "retry": {
      const r = live.retries[item.n];
      return `<div class="retry"><span class="spin"></span>${esc(r.title || "The provider is busy")} · attempt ${r.attempt}${r.message ? ` — ${esc(r.message.slice(0, 160))}` : ""}</div>`;
    }
    case "ask": return live.asks[item.ask] ? askHTML(live.asks[item.ask], ref.id) : "";
    case "plan": return live.plan ? planHTML(live.plan) : "";
    case "recall": {
      const rec = live.recalls[item.n];
      return `<div class="memory-line"><b>Memory</b><span>Recalled ${rec.found.length}: ${esc(rec.found.map((m) => m.title || m.subject || "").filter(Boolean).slice(0, 3).join(" · "))}</span></div>`;
    }
    case "memline": return `<div class="memory-line"><b>${esc(item.label)}</b><span>${esc(item.text)}</span></div>`;
    case "permission": {
      if (item.answered) return `<div class="note">${{ once: "Allowed once", always: "Always allowed", reject: "Rejected" }[item.answered] || item.answered}: ${esc(item.tool)}</div>`;
      return `<div class="card tool"><div class="permission"><span>Permission asked: ${esc(item.tool)} ${esc(item.title || item.patterns.join(", "))}</span>
        <button class="btn" data-permission="once" data-request="${esc(item.request)}" data-turn="${ref.id}">Allow once</button>
        <button class="btn" data-permission="always" data-request="${esc(item.request)}" data-turn="${ref.id}">Always allow</button>
        <button class="btn danger" data-permission="reject" data-request="${esc(item.request)}" data-turn="${ref.id}">Reject</button></div></div>`;
    }
    default: return "";
  }
}

function turnTail(turn, ref) {
  if (turn.error && !turn.loaded) return `<div class="note warn">${esc(turn.error)}</div>`;
  if (!TERMINAL.has(turn.status)) {
    const active = turn.live.items.some((i) => i.type === "draft" || (i.type === "thought" && !turn.live.thoughts[i.pid]?.done));
    return active ? "" : `<div class="retry" style="color:var(--faint)"><span class="spin"></span>${turn.live.items.length ? "Working" : "Starting"}…</div>`;
  }
  const answered = turn.live.items.some((i) => i.type === "worker" || i.type === "xreply");
  if (turn.status === "COMPLETED" && !answered && turn.result?.answer) return `<div class="reply">${markdown(turn.result.answer)}</div>`;
  const label = { CANCELLED: "Stopped", FAILED: "The turn failed", BUDGET_EXCEEDED: "The time limit ended the turn", NEEDS_USER_INPUT: "Waiting for your input" }[turn.status];
  return label ? `<div class="note warn">${label}${turn.stop ? `: ${esc(turn.stop)}` : ""}</div>` : "";
}

function renderThread() {
  const thread = $("#thread");
  if (S.delegateFocus) return;
  const chat = activeChat();
  if (!chat || !chat.turns.length) {
    if (thread.dataset.mode !== "empty") {
      thread.dataset.mode = "empty";
      thread.innerHTML = `<div class="empty"><img class="mark" src="/ui/icon.png" alt=""><div class="big">AETHYROS</div>
        <div class="sub">Cognitive intelligence architecture</div><h2>Beyond conventional inference.</h2>
        <p>Give the worker a task. Aethyros watches in the background, steps in when it should, and remembers what each session teaches.</p>
        <div class="starters">
          <button class="starter" data-start="Investigate the project in "><b>Investigate a project</b><span>Investigate the project in …</span></button>
          <button class="starter" data-start="Find out why this test fails and fix it: "><b>Fix a failing test</b><span>Find out why this test fails and fix it: …</span></button>
          <button class="starter" data-start="Plan how to add "><b>Plan a change</b><span>Plan how to add …</span></button></div></div>`;
    }
    return;
  }
  if (thread.dataset.mode !== chat.id) { thread.dataset.mode = chat.id; thread.innerHTML = '<div class="thread-inner"></div>'; S.following = true; }
  const inner = thread.firstElementChild;
  const seen = new Set();
  for (const ref of chat.turns) {
    const turn = turnState(ref.id);
    const workerItems = turn.live.items.filter((item) => item.type !== "xreply" && !(item.type === "you" && item.aethyros));
    if (ref.address === "aethyros" && !workerItems.some((item) => ["worker", "draft", "thought", "tools", "ask", "permission"].includes(item.type))) continue;
    let el = inner.querySelector(`[data-turn-id="${ref.id}"]`);
    if (!el) { el = document.createElement("div"); el.className = "turn"; el.dataset.turnId = ref.id; inner.appendChild(el); el._parts = new Map(); }
    seen.add(ref.id);
    const parts = [];
    if (ref.address !== "aethyros") parts.push(["head", `<div class="you">${esc(ref.message)}</div>${
      ref.attachments ? `<div class="sent-files">${ref.attachments.map((a) => `<span class="file-chip">📄 <span>${esc(a)}</span></span>`).join("")}</div>` : ""}`]);
    for (const child of Object.values(turn.live.delegates)) parts.push([`delegate-${child.id}`, delegateCard(ref.id, child)]);
    for (const item of workerItems) parts.push([item.id, itemHTML(item, turn, ref)]);
    parts.push(["tail", turnTail(turn, ref)]);
    patch(el, parts);
  }
  for (const el of [...inner.children]) if (!seen.has(el.dataset.turnId)) el.remove();
  if (thread.dataset.stick === "1") { S.following = true; thread.dataset.stick = ""; }
  followThread();
}

function followThread() {
  const thread = $("#thread");
  if (S.following && !thread.hidden) thread.scrollTo({ top: thread.scrollHeight, behavior: "instant" });
  $("#follow-output").hidden = S.following || !liveTurn() || !!S.delegateFocus;
}

function delegateCard(turn, child) {
  const running = child.status === "running";
  const state = running ? "Working" : child.status === "error" ? "Failed" : "Finished";
  return `<button class="delegate-card${running ? " running" : ""}" data-open-delegate="${esc(child.id)}" data-turn="${esc(turn)}">
    <span class="delegate-mark"><svg viewBox="0 0 24 24" aria-hidden="true">${child.role === "researcher"
      ? '<circle cx="10" cy="10" r="5"/><path d="m14 14 5 5"/>' : '<path d="m9 6 3-3 5 5-3 3m-2-2L4 17l3 3 8-8"/>'}</svg></span>
    <span><b>${esc(child.title)}</b><small><span class="delegate-dot"></span>${esc(child.role)} · ${state}</small></span><span class="delegate-link" aria-hidden="true">↗</span></button>`;
}

function setDelegateFocus(focus) {
  S.delegateFocus?.stream?.close();
  S.delegateFocus = focus;
  $("#app").classList.toggle("delegate-focused", !!focus);
  $("#thread").hidden = !!focus;
  $(".dock").hidden = !!focus;
  $("#delegate-focus").hidden = !focus;
  if (focus) {
    $("#delegate-history").innerHTML = '<p class="hint">Opening subagent session…</p>';
    $("#delegate-history")._html = null;
    $("#delegate-live").innerHTML = "";
    focus.deltas = new Map();
    focus.persisted = new Set();
    $("#delegate-back").focus();
    refreshDelegate();
  } else {
    renderThread();
  }
}

async function refreshDelegate() {
  const focus = S.delegateFocus;
  if (!focus || focus.loading) return;
  const child = turnState(focus.turn).live.delegates[focus.id];
  if (!child) return;
  if (!focus.stream && child.status === "running") {
    focus.stream = new EventSource(`/api/v1/tasks/${focus.turn}/delegates/${encodeURIComponent(child.session)}/stream`);
    focus.stream.onmessage = (event) => {
      const { id, delta } = JSON.parse(event.data);
      if (S.delegateFocus !== focus || focus.persisted.has(id)) return;
      focus.deltas.set(id, ((focus.deltas.get(id) || "") + delta).slice(-24000));
      renderDelegateDeltas(focus);
    };
  }
  $("#delegate-role").textContent = `${child.role} · ${child.status === "running" ? "Working" : child.status === "error" ? "Failed" : "Finished"}`;
  if (focus.final) return;
  focus.loading = true;
  const container = $("#delegate-history"), scroll = $("#delegate-records");
  try {
    const data = await api(`v1/tasks/${focus.turn}/delegates/${encodeURIComponent(child.session)}`);
    if (S.delegateFocus !== focus) return;
    const records = data.entries.map((entry) => {
      focus.persisted.add(entry.id);
      focus.deltas.delete(entry.id);
      const tool = entry.tool;
      const heading = tool?.tool || (entry.role === "user" ? "Delegation prompt" : entry.kind === "reasoning" ? "Thinking" : child.role);
      return `<article class="delegate-entry"><b>${esc(heading)}</b>${tool ? `<pre>${esc([tool.title, tool.command, tool.path, tool.output].filter(Boolean).join("\n"))}</pre>` : markdown(entry.text)}</article>`;
    });
    const nearBottom = scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 80;
    const html = `<div class="delegate-records-inner"><h2>${esc(child.title)}</h2>${records.join("") || `<article class="delegate-entry"><b>Delegation prompt</b>${markdown(child.prompt)}</article>`}</div>`;
    if (container._html !== html) { container.innerHTML = html; container._html = html; }
    focus.final = child.status !== "running";
    if (focus.final) { focus.stream?.close(); focus.deltas.clear(); }
    renderDelegateDeltas(focus);
    if (nearBottom) scroll.scrollTop = scroll.scrollHeight;
  } catch (error) {
    if (S.delegateFocus === focus) { container.textContent = error.message; container._html = null; }
  } finally { focus.loading = false; }
}

function renderDelegateDeltas(focus) {
  const scroll = $("#delegate-records"), body = $("#delegate-live");
  const nearBottom = scroll.scrollHeight - scroll.scrollTop - scroll.clientHeight < 80;
  const output = [...focus.deltas.values()].join("\n");
  const html = output ? `<div class="delegate-records-inner"><article class="delegate-entry"><b>Live output</b>${markdown(output)}</article></div>` : "";
  if (body._html !== html) { body.innerHTML = html; body._html = html; }
  if (nearBottom) scroll.scrollTop = scroll.scrollHeight;
}

let idleComposerTimer;
function setComposerCollapsed(collapsed) {
  const dock = $(".dock"), handle = $("#open-composer");
  dock.classList.toggle("collapsed", collapsed);
  $(".dock-content").inert = collapsed;
  handle.inert = !collapsed;
  followThread();
}

function touchComposer() {
  clearTimeout(idleComposerTimer);
  setComposerCollapsed(false);
  if (S.composerTurn) idleComposerTimer = setTimeout(() => setComposerCollapsed(true), 60000);
}

// Keyed patching: a part is rebuilt only when its HTML changed (typing in a question card survives a poll).
function patch(container, parts) {
  const map = container._parts;
  const keys = new Set(parts.map(([k]) => k));
  for (const [key, node] of map) if (!keys.has(key)) { node.remove(); map.delete(key); }
  let previous = null;
  for (const [key, html] of parts) {
    let node = map.get(key);
    if (!node) { node = document.createElement("div"); node.className = "part"; node._html = null; map.set(key, node); }
    if (node._html !== html) {
      const focused = document.activeElement && node.contains(document.activeElement) && document.activeElement.matches("input, textarea");
      if (!focused) { node.innerHTML = html; node._html = html; node.style.display = html ? "" : "none"; }
    }
    const expected = previous ? previous.nextSibling : container.firstChild;
    if (expected !== node) container.insertBefore(node, expected);
    previous = node;
  }
}

// ---- rendering: panel ----------------------------------------------------------------------------------------------------

const OUTCOME = { none: "nothing needed", note: "noted", instruct: "directive", pause: "paused", stop: "stopped", release: "released",
                  block: "held back", ask_user: "asked you", invalid: "invalid", unavailable: "no reply", cancelled: "ended with the turn",
                  timeboxed: "time's up", hold: "kept a hint", done: "done" };

function consultHTML(c, running) {
  const seconds = ((c.ended || new Date()) - c.started) / 1000;
  const tag = c.priority === "high" ? '<span class="tag high">high priority</span>' : c.priority === "low" ? '<span class="tag">low priority</span>' : "";
  const clockText = running ? `${clock(seconds)}${c.timeboxed ? " · wrapping up" : c.allowed ? ` / ${clock(c.allowed)}` : ""}` : OUTCOME[c.outcome] || c.outcome;
  return `<div class="card consult${running ? " running" : " closed"}">
    <div class="top"><b>${esc(lensName(c.lens))}</b>${c.background ? '<span class="tag">background</span>' : ""}${tag}<span class="clock${c.timeboxed && running ? " wrap" : ""}">${esc(clockText)}</span></div>
    <div class="reason">${esc(c.reason)}</div>
    ${running && c.thought ? `<div class="think">${esc(c.thought.slice(-600))}</div>` : ""}
    ${running && c.tools.length ? `<div class="ctools">${c.tools.slice(-3).map((t) => `→ ${esc(t)}`).join("<br>")}</div>` : ""}
    ${!running && c.finding ? `<div class="finding">${esc(c.finding)}</div>` : ""}</div>`;
}

function renderPanel() {
  const body = $("#panel-body");
  document.querySelectorAll(".tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === S.panelTab));
  const tab = S.panelTab;
  $("#panel-memory").hidden = tab !== "memory";
  $("#panel-activity").hidden = tab !== "activity";
  $("#supervisor-messages").hidden = tab !== "chat";
  $("#supervisor-form").hidden = tab !== "chat";
  if (tab === "memory") return renderMemory($("#panel-memory"));
  if (tab === "activity") return renderActivity($("#panel-body"));
  renderSupervisor();
  const ref = lastTurn();
  if (!ref) { body.innerHTML = ""; body._html = null; return; }
  const turn = turnState(ref.id), live = turn.live;
  const running = !TERMINAL.has(turn.status);
  const active = running || live.learningActive ? live.active : [];
  let chip = "Done", text = live.stepped.length ? `Stepped in ${live.stepped.length} time${live.stepped.length === 1 ? "" : "s"} this turn.` : "Stayed in the background this turn.";
  if (live.direct) { chip = "Direct"; text = "Not running in this chat: the worker answers alone, with no review, memory or learning."; }
  else if (live.learningActive) { chip = "Learning"; text = "Reading the finished session to keep what is worth remembering."; }
  else if (active.length) {
    chip = "Investigating";
    text = (active.length === 1 ? `${lensName(active[0].lens)}: ${active[0].reason}` : `${active.length} things at once, in the background`)
      + (live.waiting ? ` · ${live.waiting} waiting for a slot` : "");
  } else if (running) { chip = "Watching"; text = "Following the worker's session. It steps in only with something solid."; }
  const brain = pref("brain", null);
  const html = [`<div class="state"><span class="chip${active.length || live.learningActive ? " active" : ""}">${chip}</span><p>${esc(text)}</p>
    <small>Brain: ${esc(modelTitle(brain || pref("model", null)))} · ${pref("parallel", 2)} at once · ${esc(pref("depth", "balanced"))}</small></div>`];
  if (active.length) html.push(`<div class="section"><h5>Now</h5>${active.map((c) => consultHTML(c, true)).join("")}</div>`);
  if (live.files.length) html.push(`<div class="section"><h5>Files changed</h5>${live.files.slice(-8).map((p) => { const st = live.fileStats[p]; return `<div class="list-item mono">${esc(p.split("/").pop())} <span class="l">+${st.added} −${st.removed}</span></div>`; }).join("")}</div>`);
  if (live.stepped.length) html.push(`<div class="section"><h5>Stepped in <span>${live.stepped.length}</span></h5>${live.stepped.slice(-5).map((s) => `<div class="list-item"><div class="l">${esc(lensName(s.lens))}</div>${esc(s.message || s.reason)}</div>`).join("")}</div>`);
  if (live.triaged.length) html.push(`<div class="section"><h5>Minor, not investigated <span>${live.triaged.length}</span></h5>${live.triaged.slice(-4).map((t) => `<div class="list-item"><div class="mono">${esc(t.signature)}</div><div class="l">${esc(t.reason)}</div></div>`).join("")}</div>`);
  if (live.held.length) html.push(`<div class="section"><h5>Kept to itself <span>${live.held.length}</span></h5>${live.held.slice(-4).map((h) => `<div class="list-item"><div class="l">${esc(lensName(h.lens))}</div>${h.finding ? esc(h.finding) + "<br>" : ""}<span class="l">${esc(h.reason)}</span></div>`).join("")}</div>`);
  if (live.learned.length) html.push(`<div class="section"><h5>Patterns learned</h5>${live.learned.map((l) => `<div class="list-item">${esc(l.cause)}<div class="l">Fix: ${esc(l.fix)}</div></div>`).join("")}</div>`);
  if (live.learning && live.learning.saved.length) html.push(`<div class="section"><h5>Remembered</h5>${live.learning.saved.map((m) => `<div class="list-item">${esc(m.title || m.subject)}<div class="l">${esc(m.kind)}</div></div>`).join("")}</div>`);
  const finished = live.finished;
  if (finished.length) html.push(`<div class="section"><h5>Checks <span>${finished.length}</span></h5>${finished.slice(-8).reverse().map((c) => consultHTML(c, false)).join("")}</div>`);
  const out = html.join("");
  if (body._html !== out) { body.innerHTML = out; body._html = out; }
}

// The Activity tab: a live event feed of the open turn, read from the same trace the chat and panel read (no mock).
// Four kinds, each a compact expandable card: progress checks, ripple effects (files changed / background work),
// agent events (subagents), and execution events (tool calls, Aethyros's decisions, errors).
function activityEvents(live) {
  const out = [];
  const running = live.active;
  for (const c of [...live.active, ...live.finished]) {
    if (c.lens !== "progress" && c.lens !== "stuck") continue;
    out.push({ id: `consult-${c.id}`, kind: "progress", glyph: "◷", label: c.lens === "stuck" ? "Loop check" : "Progress check",
      detail: c.reason || lensName(c.lens), chips: [c.priority ? `${c.priority} priority` : null, c.background ? "background" : null].filter(Boolean),
      state: !c.outcome ? "live" : c.outcome === "none" ? "skipped" : "done" });
  }
  for (const path of live.files) {
    const st = live.fileStats[path];
    out.push({ id: `file-${path}`, kind: "ripple", glyph: "✣", label: "Ripple effects",
      detail: `${path.split("/").pop()} · +${st.added} −${st.removed}, ${st.edits} edit${st.edits === 1 ? "" : "s"}`,
      chips: [st.edits > 1 ? `${st.edits} edits` : "1 edit", live.stepped.some((s) => s.handed) ? "background" : null].filter(Boolean), state: "done" });
  }
  for (const child of Object.values(live.delegates)) {
    const state = child.status === "running" ? "live" : child.status === "error" ? "failed" : "done";
    out.push({ id: `agent-${child.id}`, kind: "agent", delegate: child.id, glyph: state === "live" ? "◇" : state === "failed" ? "!" : "✓",
      label: `${child.role} ${state === "live" ? "running" : state === "failed" ? "failed" : "finished"}`, detail: child.title, chips: ["subagent"], state });
  }
  for (const pid of Object.keys(live.tools).sort()) {
    const t = live.tools[pid];
    if (!t || t.kind === "read" || t.kind === "search") continue;
    const failed = t.status === "error" || (t.exit && t.exit !== 0);
    out.push({ id: `tool-${pid}`, kind: "execution", glyph: failed ? "!" : "▸", label: failed ? `${t.tool} failed` : (t.tool || "Tool call"),
      detail: t.command || t.path || t.query || t.url || t.title || "", chips: [t.kind], state: failed ? "failed" : t.status === "running" ? "live" : "done" });
  }
  for (const [i, st] of live.stepped.entries()) {
    out.push({ id: `step-${i}`, kind: "execution", glyph: "▸", label: st.action === "instruct" ? "Aethyros stepped in" : st.action === "block" ? "Aethyros held the answer" : "Aethyros noted",
      detail: st.message || st.reason, chips: [lensName(st.lens)], state: "done" });
  }
  return out.reverse();
}

function renderActivity(body) {
  const ref = lastTurn();
  if (!ref) { if (body._html !== '<p class="hint">Nothing has run yet.</p>') { body.innerHTML = '<p class="hint">Nothing has run yet.</p>'; body._html = body.innerHTML; } return; }
  const live = turnState(ref.id).live;
  let events = activityEvents(live);
  const kinds = [["progress", "Progress"], ["ripple", "Ripples"], ["agent", "Agents"], ["execution", "Execution"]];
  const all = events.length;
  if (S.activityFilter) events = events.filter((e) => e.kind === S.activityFilter);
  const chipHtml = [["", "All", all], ...kinds.map(([k, l]) => [k, l, activityEvents(live).filter((e) => e.kind === k).length])].map(([k, label, n]) =>
    `<button class="act-chip${(S.activityFilter || "") === k ? " on" : ""}" data-act-filter="${k}">${label}<span>${n}</span></button>`).join("");
  const cards = events.map((e) => {
    const open = S.activityOpen.has(e.id);
    const chips = e.chips.map((c) => `<span class="act-tag">${esc(c)}</span>`).join("");
    return `<article class="act-card ${e.state}" data-act-card="${esc(e.id)}">
      <div class="act-top"><span class="act-glyph">${e.glyph}</span><b>${esc(e.label)}</b><span class="act-state">${e.state === "live" ? "● live" : e.state === "failed" ? "failed" : ""}</span></div>
      <p class="act-desc">${esc(e.detail)}</p>
      ${chips ? `<div class="act-tags">${chips}</div>` : ""}
      ${open ? `<div class="act-actions">${e.delegate ? `<button data-open-delegate="${esc(e.delegate)}" data-turn="${esc(ref.id)}">Open session</button>` : ""}<button data-act-ask="${esc(e.label)} — ${esc(e.detail.slice(0, 200))}">Ask Aethyros</button></div>` : ""}
    </article>`;
  }).join("") || '<p class="hint">Nothing in this category yet.</p>';
  const html = `<div class="act-filters">${chipHtml}</div><div class="act-list">${cards}</div>`;
  if (body._html !== html) {
    body.innerHTML = html; body._html = html;
    body.querySelectorAll("[data-act-filter]").forEach((b) => (b.onclick = () => { S.activityFilter = b.dataset.actFilter || null; body._html = null; renderPanel(); }));
    body.querySelectorAll("[data-act-card]").forEach((c) => (c.onclick = (ev) => {
      if (ev.target.closest("[data-act-ask]") || ev.target.closest("[data-open-delegate]")) return;
      const id = c.dataset.actCard; if (S.activityOpen.has(id)) S.activityOpen.delete(id); else S.activityOpen.add(id);
      body._html = null; renderPanel();
    }));
    body.querySelectorAll("[data-act-ask]").forEach((b) => (b.onclick = (ev) => {
      ev.stopPropagation(); S.panelTab = "chat"; $("#supervisor-input").value = "About this activity: " + b.dataset.actAsk; renderPanel(); $("#supervisor-input").focus();
    }));
    body.querySelectorAll("[data-open-delegate]").forEach((b) => (b.onclick = (ev) => {
      ev.stopPropagation(); setDelegateFocus({ turn: b.dataset.turn, id: b.dataset.openDelegate });
    }));
  }
}

function supervisorMessages() {
  const out = [];
  for (const ref of activeChat()?.turns || []) {
    const turn = turnState(ref.id);
    if (ref.address === "aethyros") out.push({ fromUser: true, text: ref.message });
    for (const item of turn.live.items) {
      if (item.type === "xreply" || (item.type === "you" && item.aethyros)) out.push({ fromUser: item.type === "you", text: item.text });
    }
    if (ref.address === "aethyros" && TERMINAL.has(turn.status) && !turn.live.items.some((i) => i.type === "xreply")) {
      out.push({ fromUser: false, text: turn.result?.answer || "Aethyros couldn't answer this message." });
    }
  }
  return out;
}

function renderSupervisor() {
  const body = $("#supervisor-messages"), status = $("#supervisor-status");
  const running = liveTurn();
  const replying = running && (running.address === "aethyros" || turnState(running.id).live.active.some((c) => c.lens === "chat"));
  const direct = running && running.direct;
  const messages = supervisorMessages();
  const html = messages.map((m) => `<div class="supervisor-message${m.fromUser ? " mine" : ""}"><b>${m.fromUser ? "You" : "Aethyros"}</b><div class="reply">${markdown(m.text)}</div></div>`).join("")
    || '<p class="hint">Ask about the worker’s progress, decisions, or next step.</p>';
  if (body._html !== html) { body.innerHTML = html; body._html = html; body.scrollTop = body.scrollHeight; }
  status.textContent = direct ? "Aethyros can answer when the Direct turn finishes." : replying ? "Aethyros is replying…" : "";
  status.hidden = !status.textContent;
  $("#supervisor-form button").disabled = !!(direct || replying || S.sending || S.sendingSupervisor || !$("#supervisor-input").value.trim());
}

async function renderMemory(body) {
  if (!S.memory || Date.now() - S.memory.at > 15000) {
    S.memory = { at: Date.now(), items: S.memory?.items || [] };
    try { const reply = await api("v1/aethyros/memory?limit=60"); S.memory.items = reply.memories || []; } catch { S.memory.items = []; }
  }
  const items = S.memory.items;
  const out = items.length ? items.map((m) => `<div class="card memory-card"><div class="k">${esc(m.kind || "memory")}${m.subject ? ` · ${esc(m.subject)}` : ""}</div>
      <div>${esc(m.title || "")}</div>${m.body ? `<div class="hint" style="white-space:normal">${esc(String(m.body).slice(0, 220))}</div>` : ""}
      <div style="text-align:right"><button class="btn danger" data-forget="${m.id}">Forget</button></div></div>`).join("")
    : `<div class="state"><span class="chip">Memory</span><p>Nothing learned yet. After an Aethyros turn that did real work, what it taught shows here.</p></div>`;
  if (S.panelTab === "memory" && body._html !== out) { body.innerHTML = out; body._html = out; }
}

// ---- rendering: chrome ---------------------------------------------------------------------------------------------------

function renderChats() {
  const list = $("#chat-list");
  const projects = knownProjects();
  const picker = $("#chat-project");
  const options = `<option value="">No project</option>${projects.map((p) => `<option value="${esc(p)}" title="${esc(p)}">${esc(projectName(p))}</option>`).join("")}<option value="open">Open Folder…</option>`;
  if (picker._html !== options) { picker.innerHTML = options; picker._html = options; }
  picker.value = currentProject() || "";
  picker.title = currentProject() || "Project for a new chat";
  const collapsed = pref("collapsedProjects", []);
  const group = (path) => {
    const open = !collapsed.includes(path);
    const chats = open ? S.chats.filter((chat) => (chat.project || "") === path).map((chat) => {
    const ref = lastTurn(chat);
    const running = ref && turnState(ref.id).status && !TERMINAL.has(turnState(ref.id).status);
    return `<button class="chat-item${chat.id === S.active ? " on" : ""}" data-chat="${chat.id}">
      <span class="t">${running ? '<span class="live"></span>' : ""}${esc(chat.title || "New chat")}</span>
      <span class="m">${chat.turns.length} message${chat.turns.length === 1 ? "" : "s"} · ${ago(chat.updated)}</span>
      <span class="x" data-delete-chat="${chat.id}" title="Delete chat">✕</span></button>`;
    }).join("") : "";
    return `<section class="project-group"><div class="project-heading"><button type="button" class="project-toggle" data-project-toggle="${esc(path)}" aria-expanded="${open}" title="${esc(path || "Chats without a project")}"><span class="project-arrow" aria-hidden="true"></span><span>${esc(projectName(path))}</span></button><button type="button" class="icon-btn" data-project-new="${esc(path)}" aria-label="New chat in ${esc(projectName(path))}">+</button></div>${chats}</section>`;
  };
  const html = [...projects, ...(S.chats.some((c) => !c.project) ? [""] : [])].map(group).join("");
  if (list._html !== html) { list.innerHTML = html; list._html = html; }
}

function renderTop() {
  $("#model-label").textContent = modelTitle(pref("model", null));
}

function renderComposer() {
  const direct = pref("strategy", "aethyros") === "direct";
  document.querySelectorAll("#strategy button").forEach((b) => b.classList.toggle("on", b.dataset.value === (direct ? "direct" : "aethyros")));
  $("#strategy-hint").textContent = direct ? "The worker alone: no review, memory or learning" : "Aethyros supervises, remembers and learns";
  const running = liveTurn();
  const worker = running?.address !== "aethyros" ? running?.id || null : null;
  if (worker !== S.composerTurn) { S.composerTurn = worker; touchComposer(); }
  $("#input").placeholder = running ? "Message the running turn…" : "Give the worker a task…";
  const sendButton = $("#send");
  const empty = !$("#input").value.trim() && !S.attachments.length;
  if (running && empty) { sendButton.textContent = "■"; sendButton.classList.add("stop"); sendButton.title = "Stop the turn"; sendButton.disabled = false; }
  else { sendButton.textContent = "↑"; sendButton.classList.remove("stop"); sendButton.title = "Send (Enter)"; sendButton.disabled = S.sending || empty; }
  const model = pref("model", null), info = model && modelInfo(model), select = $("#variant");
  const variants = info ? info.variants : [];
  const html = `<option value="">Default</option>${variants.map((v) => `<option value="${esc(v)}">${esc(v[0].toUpperCase() + v.slice(1))}</option>`).join("")}`;
  if (select._html !== html) { select.innerHTML = html; select._html = html; }
  select.disabled = !variants.length;
  select.value = chosenVariant(model) || "";
  const full = pref("permissionMode", "ask") === "full";
  const mode = $("#permission-mode");
  mode.classList.toggle("full", full);
  mode.innerHTML = full ? "⚡ Full access" : "🛡 Ask";
  mode.title = full ? "Full access: the worker's commands, file edits and browser actions run without asking. Click to ask first again."
                    : "Ask: commands, file edits and browser actions wait for your OK on their card. Click for full access.";
  const use = contextNow();
  const share = use && use.limit ? Math.min(1, use.used / use.limit) : 0;
  const at = pref("compactAt", 0.8) || 0.8;
  const ring = $("#context-gauge");
  ring.style.setProperty("--share", share);
  ring.style.setProperty("--tint", share >= at ? "var(--alert)" : share >= at - 0.15 ? "var(--amber)" : "var(--gold)");
  ring.classList.toggle("busy", compactingNow());
  ring.title = use ? (use.limit ? `Context: ${Math.round(share * 100)}% of ${tokens(use.limit)} tokens` : `Context: ${tokens(use.used)} tokens`) : "Context: nothing yet";
  $("#attachments").innerHTML = S.attachments.map((a, i) => `<span class="file-chip">📄 <span>${esc(a.name)}</span><button data-unattach="${i}" title="Remove">✕</button></span>`).join("");
}

function renderStatus() {
  const el = $("#status");
  const h = S.health;
  let cls = "", text = "Starting…";
  if (h) {
    const parts = Object.values(h.parts || {});
    const down = parts.filter((p) => p.state === "down");
    cls = h.ok ? "up" : down.length === parts.length ? "down" : "degraded";
    const names = { database: "Database", engine: "Engine", memory_tools: "Memory tools (MCP)", service: "Service" };
    text = h.ok ? "Ready" : `Degraded — ${Object.entries(h.parts).filter(([, p]) => p.state === "down").map(([k]) => names[k] || k).join(", ")}`;
  } else if (S.healthError) { cls = "down"; text = S.healthError; }
  el.className = `status ${cls}`;
  el.querySelector("small").textContent = text;
}

let frame = 0;
function render() {
  cancelAnimationFrame(frame);
  frame = requestAnimationFrame(() => { renderChats(); renderThread(); renderPanel(); renderComposer(); renderStatus(); });
}

// ---- popovers: models, status --------------------------------------------------------------------------------------------

function closePopover() { $("#popover-root").innerHTML = ""; }

function modelPicker(anchor, current, onPick, { allowDefault = false } = {}) {
  closePopover();
  const root = $("#popover-root");
  const rect = anchor.getBoundingClientRect();
  const box = document.createElement("div");
  box.className = "popover";
  box.style.top = `${rect.bottom + 6}px`;
  box.style.left = `${Math.max(12, Math.min(window.innerWidth - 432, rect.left + rect.width / 2 - 210))}px`;
  box.innerHTML = `<input type="search" placeholder="Search models" aria-label="Search models"><div class="rows"></div>`;
  root.appendChild(box);
  const rows = box.querySelector(".rows"), search = box.querySelector("input");
  const draw = () => {
    const q = search.value.trim().toLowerCase();
    const list = S.models.filter((m) => !q || `${m.provider} ${m.title} ${m.modelID}`.toLowerCase().includes(q));
    let html = allowDefault ? `<button class="row${!current ? " on" : ""}" data-pick=""><span>Same as the worker</span><small>default</small></button>` : "";
    let group = "";
    for (const m of list.slice(0, 400)) {
      if (m.provider !== group) { group = m.provider; html += `<div class="group">${esc(group)}</div>`; }
      html += `<button class="row${modelKey(m) === modelKey(current) ? " on" : ""}" data-pick="${esc(modelKey(m))}"><span>${esc(m.title)}</span><small>${esc(m.variants.length ? m.variants.join(" · ") : "")}</small></button>`;
    }
    if (!S.models.length) html = `<div class="empty-row">No connected provider yet. Open Settings → Providers and connect one with its API key.</div>`;
    else if (!list.length) html += `<div class="empty-row">No model matches.</div>`;
    rows.innerHTML = html;
  };
  draw();
  search.addEventListener("input", draw);
  rows.addEventListener("click", (event) => {
    const row = event.target.closest("[data-pick]");
    if (!row) return;
    const [providerID, ...rest] = row.dataset.pick.split("|");
    onPick(row.dataset.pick ? { providerID, modelID: rest.join("|") } : null);
    closePopover();
  });
  setTimeout(() => search.focus(), 0);
}

function statusPopover() {
  closePopover();
  const anchor = $("#status").getBoundingClientRect();
  const box = document.createElement("div");
  box.className = "popover status-pop";
  box.style.left = `${anchor.left}px`;
  box.style.bottom = `${window.innerHeight - anchor.top + 8}px`;
  const names = { database: "Database", engine: "Aethyros Engine", memory_tools: "Memory tools (MCP)", service: "Aethyros service" };
  const parts = S.health?.parts || {};
  box.innerHTML = `<div class="group">System</div>${Object.entries(parts).map(([k, p]) => `<div class="row"><span>${names[k] || k}</span><span>${esc(p.state)}${p.ms != null ? ` · ${p.ms} ms` : ""}${p.error ? ` · ${esc(p.error)}` : ""}</span></div>`).join("")}
    ${S.info ? `<div class="group">Folders</div><div class="row"><span>Workspace</span><span class="mono">${esc(S.info.workspace)}</span></div><div class="row"><span>Logs</span><span class="mono">${esc(S.info.logs)}</span></div>` : ""}`;
  $("#popover-root").appendChild(box);
}

// ---- settings ------------------------------------------------------------------------------------------------------------

const ACCENTS = [["Gold", ""], ["Sky", "#70b8f4"], ["Jade", "#65cfab"], ["Lavender", "#b7a2ef"], ["Rose", "#f08ea9"], ["Copper", "#e49763"]];
let providerSearch = "", connecting = null, settingsTab = "General", skillsCatalog = null, skillsType = "coding";

function appearanceSettings() {
  return `<div class="group-box"><div class="field"><label>Theme</label><button class="btn" data-theme-toggle>${pref("theme", "dark") === "dark" ? "Dark" : "Light"}</button></div>
    <div class="field"><span>Accent color</span><div class="accent-presets">${ACCENTS.map(([name, value]) => `<button class="accent-swatch" type="button" title="${name}" aria-label="${name}" aria-pressed="${pref("accent", "") === value}" style="--swatch:${value || "#d4b26a"}" data-accent="${value}"></button>`).join("")}</div></div>
    <div class="field"><label for="accent-color">Custom accent</label><input id="accent-color" type="color" value="${esc(pref("accent", "") || "#d4b26a")}"></div></div>`;
}

function skillsSettings() {
  return `<div class="group-box"><div class="field"><label for="skills-type">Task type</label><select class="variant" id="skills-type">${(skillsCatalog?.task_types || []).map((t) => `<option value="${esc(t.id)}" ${skillsType === t.id ? "selected" : ""}>${esc(t.label)}</option>`).join("")}</select><button class="btn" data-skill-import>Import Local Skills</button></div>
    <div class="field"><input type="search" id="skills-filter" aria-label="Find a skill" placeholder="Find a skill"></div></div>
    <div class="skills-list">${skillsCatalog?.skills.length ? skillsCatalog.skills.map((skill) => `<label class="skill-row"><span><b>${esc(skill.name)}</b><small>${esc(skill.description)}</small></span><input type="checkbox" aria-label="Enable ${esc(skill.name)}" data-skill-name="${esc(skill.name)}" ${skill.disabled_for.includes(skillsType) ? "" : "checked"}></label>`).join("") : '<p class="foot">Import the skills already installed on this machine.</p>'}</div>`;
}
async function openSettings() {
  const dialog = $("#settings");
  let custom = [];
  try { custom = (await host("providers")).providers || []; } catch { /* optional */ }
  const draw = () => {
    const brain = pref("brain", null), parallel = pref("parallel", 2), depth = pref("depth", "balanced");
    const q = providerSearch.trim().toLowerCase();
    const shown = S.providers.filter((p) => (q ? `${p.name} ${p.id}`.toLowerCase().includes(q) : S.connected.includes(p.id))).slice(0, 25);
    const brainInfo = brain && modelInfo(brain);
    const header = `<header><h3>Aethyros settings</h3><button class="btn primary" data-close>Done</button></header>
      <nav class="settings-tabs" aria-label="Settings section">${["General", "Appearance", "Skills"].map((tab) => `<button class="btn${tab === settingsTab ? " primary" : ""}" data-settings-tab="${tab}" aria-pressed="${tab === settingsTab}">${tab}</button>`).join("")}</nav>`;
    if (settingsTab !== "General") {
      dialog.innerHTML = `${header}<div class="content">${settingsTab === "Appearance" ? appearanceSettings() : skillsSettings()}</div>`;
      return;
    }
    dialog.innerHTML = `${header}<div class="content">
      <div class="group-title">Aethyros brain</div><div class="group-box">
        <div class="field"><label>Brain model</label><button class="btn" data-brain-pick>${esc(brain ? modelTitle(brain) : "Same as the worker")} ⌄</button></div>
        ${brainInfo && brainInfo.variants.length ? `<div class="field"><label>Brain reasoning level</label><select class="variant" data-brain-variant><option value="">Default</option>${brainInfo.variants.map((v) => `<option ${chosenVariant(brain) === v ? "selected" : ""} value="${esc(v)}">${esc(v)}</option>`).join("")}</select></div>` : ""}
      </div><p class="foot">In Aethyros mode your chat model is the worker; this model is Aethyros's brain. It watches the worker's steps, steps in only when it should, and can pause and instruct it. A different, reliable model from the worker works best.</p>
      <div class="group-title">Aethyros's attention</div><div class="group-box">
        <div class="field"><label>Parallel investigations</label><span class="stepper"><button class="btn" data-parallel="-1">−</button><b>${parallel}</b><button class="btn" data-parallel="1">＋</button></span></div>
        <div class="field"><label>Investigation depth</label><div class="seg">${[["quick", "Quick"], ["balanced", "Balanced"], ["thorough", "Thorough"]].map(([v, l]) => `<button data-depth="${v}" class="${depth === v ? "on" : ""}">${l}</button>`).join("")}</div></div>
        <div class="field"><label>Compact the context at</label><div class="seg">${[[0, "Off"], [0.7, "70%"], [0.8, "80%"], [0.9, "90%"]].map(([v, l]) => `<button data-compact-pref="${v}" class="${pref("compactAt", 0.8) === v ? "on" : ""}">${l}</button>`).join("")}</div></div>
        <div class="field"><label>Permissions</label><div class="seg">${[["ask", "Ask"], ["full", "Full access"]].map(([v, l]) => `<button data-permission-pref="${v}" class="${pref("permissionMode", "ask") === v ? "on" : ""}">${l}</button>`).join("")}</div></div>
      </div><p class="foot">How many background investigations Aethyros's brain runs at once, and how long each may take (${{ quick: "about 1 min and 6 tool calls", balanced: "about 2½ min and 15 tool calls", thorough: "about 6 min and 40 tool calls" }[depth]} per investigation; more for failures after the worker's edits, less for minor ones). Minor failures, like a web page that returned 404, are noted but not investigated unless they keep happening.</p>
      <div class="group-title">Engine providers</div><div class="group-box">
        <div class="field"><input type="search" placeholder="Search providers to connect" value="${esc(providerSearch)}" data-provider-search></div>
        ${shown.map((p) => { const on = S.connected.includes(p.id); return `<div class="prov"><div class="n">${esc(p.name)}<small class="${on ? "ok" : ""}">${esc(p.id)} · ${Object.keys(p.models || {}).length} models · ${on ? "connected" : "not connected"}</small></div>
          ${connecting === p.id ? `<input type="password" placeholder="API key" data-key-for="${esc(p.id)}" style="max-width:200px;padding:5px 8px;border-radius:8px;border:1px solid var(--hairline);background:var(--canvas)"><button class="btn primary" data-connect-save="${esc(p.id)}">Connect</button><button class="btn" data-connect-cancel>Cancel</button>`
          : on ? `<button class="btn" data-disconnect="${esc(p.id)}">Disconnect</button>` : `<button class="btn" data-connect="${esc(p.id)}">Connect…</button>`}</div>`; }).join("") || '<div class="prov"><div class="n"><small>No provider connected yet. Search for one by name (OpenRouter, Anthropic, OpenAI, Groq…) to add its key.</small></div></div>'}
      </div>
      <div class="group-title">Add an OpenAI-compatible provider</div><div class="group-box">
        <div class="field"><label>Name</label><input type="text" data-new="name" placeholder="Numes"></div>
        <div class="field"><label>Base URL</label><input type="text" data-new="baseURL" placeholder="https://api.example.com/v1"></div>
        <div class="field"><label>API key</label><input type="password" data-new="key"></div>
        <div class="field"><span class="hint" data-new-status></span><button class="btn primary" data-add-provider>Add provider</button></div>
      </div><p class="foot">Aethyros reads the provider's own model list (GET /models) and registers it with the engine. The key goes to the engine's credential store, not to Aethyros's files.</p>
      ${custom.length ? `<div class="group-title">Providers added by Aethyros</div><div class="group-box">${custom.map((p) => `<div class="prov"><div class="n">${esc(p.name)}<small>${esc(p.id)} · ${p.models.length} models · ${esc(p.baseURL)}</small></div><button class="btn danger" data-remove-provider="${esc(p.id)}">Remove</button></div>`).join("")}</div>` : ""}
      </div>`;
  };
  draw();
  dialog.onclick = async (event) => {
    const t = event.target.closest("button, [data-close]");
    if (!t) return;
    if (t.matches("[data-close]")) { dialog.close(); render(); return; }
    if (t.dataset.settingsTab) {
      settingsTab = t.dataset.settingsTab;
      if (settingsTab === "Skills") {
        try { skillsCatalog = await api("v1/skills"); } catch (error) { toast(error.message, true); }
      }
      draw(); return;
    }
    if (t.dataset.accent !== undefined) { setAccent(t.dataset.accent); draw(); return; }
    if (t.matches("[data-skill-import]")) {
      t.disabled = true;
      try {
        const result = await api("v1/skills/import", { method: "POST" });
        skillsCatalog = await api("v1/skills");
        toast(`Imported ${result.imported} skills.`);
      } catch (error) { toast(error.message, true); }
      draw(); return;
    }
    if (t.matches("[data-theme-toggle]")) { setTheme(pref("theme", "dark") === "dark" ? "light" : "dark"); draw(); }
    else if (t.matches("[data-brain-pick]")) modelPicker(t, pref("brain", null), (m) => { setPref("brain", m); draw(); render(); }, { allowDefault: true });
    else if (t.dataset.parallel) { setPref("parallel", Math.min(4, Math.max(1, pref("parallel", 2) + Number(t.dataset.parallel)))); draw(); }
    else if (t.dataset.depth) { setPref("depth", t.dataset.depth); draw(); }
    else if (t.dataset.compactPref !== undefined) { setPref("compactAt", Number(t.dataset.compactPref)); draw(); }
    else if (t.dataset.permissionPref) { setPref("permissionMode", t.dataset.permissionPref); draw(); renderComposer(); }
    else if (t.dataset.connect) { connecting = t.dataset.connect; draw(); setTimeout(() => dialog.querySelector("[data-key-for]")?.focus(), 0); }
    else if (t.matches("[data-connect-cancel]")) { connecting = null; draw(); }
    else if (t.dataset.connectSave) {
      const key = dialog.querySelector("[data-key-for]").value.trim();
      if (!key) return;
      try { await engine(`auth/${encodeURIComponent(t.dataset.connectSave)}`, { method: "PUT", body: { type: "api", key } }); connecting = null; await loadCatalog(); toast("Connected."); }
      catch (error) { toast(error.message, true); }
      draw();
    } else if (t.dataset.disconnect) {
      try { await engine(`auth/${encodeURIComponent(t.dataset.disconnect)}`, { method: "DELETE" }); await loadCatalog(); } catch (error) { toast(error.message, true); }
      draw();
    } else if (t.matches("[data-add-provider]")) {
      const value = (k) => dialog.querySelector(`[data-new="${k}"]`).value.trim();
      const status = dialog.querySelector("[data-new-status]");
      status.textContent = "Reading its models and restarting the engine…";
      t.disabled = true;
      try {
        const added = await host("providers", { method: "POST", body: { name: value("name"), baseURL: value("baseURL"), key: value("key") } });
        custom = (await host("providers")).providers || [];
        await loadCatalog();
        toast(`Added ${added.models} models.`);
      } catch (error) { status.textContent = error.message; t.disabled = false; return; }
      draw();
    } else if (t.dataset.removeProvider) {
      try { await host(`providers/${encodeURIComponent(t.dataset.removeProvider)}`, { method: "DELETE" }); custom = (await host("providers")).providers || []; await loadCatalog(); }
      catch (error) { toast(error.message, true); }
      draw();
    }
  };
  dialog.oninput = (event) => {
    if (event.target.id === "accent-color") {
      setAccent(event.target.value);
      dialog.querySelectorAll("[data-accent]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.accent === event.target.value)));
    }
    if (event.target.id === "skills-filter") {
      const term = event.target.value.trim().toLowerCase();
      dialog.querySelectorAll(".skill-row").forEach((row) => { row.hidden = !row.textContent.toLowerCase().includes(term); });
    }
    if (event.target.matches("[data-provider-search]")) {
      providerSearch = event.target.value;
      const caret = event.target.selectionStart;
      draw();
      const box = dialog.querySelector("[data-provider-search]");
      box.focus(); box.setSelectionRange(caret, caret);
    }
  };
  dialog.onchange = async (event) => {
    if (event.target.id === "skills-type") { skillsType = event.target.value; draw(); return; }
    if (event.target.dataset.skillName) {
      const toggle = event.target, taskType = skillsType;
      toggle.disabled = true;
      try {
        await api("v1/skills/settings", { method: "PUT", body: { name: toggle.dataset.skillName, task_type: taskType, enabled: toggle.checked } });
        skillsCatalog = await api("v1/skills");
      } catch (error) { toggle.checked = !toggle.checked; toast(error.message, true); }
      finally { toggle.disabled = false; }
      return;
    }
    if (event.target.matches("[data-brain-variant]")) {
      const variants = { ...pref("variants", {}) };
      variants[modelKey(pref("brain", null))] = event.target.value || undefined;
      setPref("variants", variants);
    }
  };
  if (!dialog.open) dialog.showModal();
}

function setTheme(theme) {
  setPref("theme", theme);
  document.documentElement.dataset.theme = theme;
  applyAccent(pref("accent", ""));
}

function setAccent(value) { setPref("accent", value); applyAccent(value); }

function applyAccent(value) {
  const root = document.documentElement;
  if (!/^#[a-f0-9]{6}$/i.test(value)) {
    ["--gold", "--gold-ink", "--signal"].forEach((name) => root.style.removeProperty(name));
    return;
  }
  const channels = value.slice(1).match(/../g).map((part) => parseInt(part, 16));
  const luminance = (rgb) => rgb.map((n) => n / 255).map((n) => n <= 0.04045 ? n / 12.92 : ((n + 0.055) / 1.055) ** 2.4)
    .reduce((sum, n, i) => sum + n * [0.2126, 0.7152, 0.0722][i], 0);
  const dark = root.dataset.theme === "dark";
  const bg = luminance(dark ? [26, 28, 32] : [245, 241, 232]);
  let signal = channels;
  for (let step = 0; step <= 20; step++) {
    signal = channels.map((n) => Math.round(n * (1 - step / 20) + (dark ? 255 : 0) * step / 20));
    const level = luminance(signal);
    if ((Math.max(bg, level) + 0.05) / (Math.min(bg, level) + 0.05) >= 4.5) break;
  }
  root.style.setProperty("--gold", value);
  root.style.setProperty("--gold-ink", luminance(channels) > 0.179 ? "#000" : "#fff");
  root.style.setProperty("--signal", `rgb(${signal.join(", ")})`);
}

// ---- attachments ---------------------------------------------------------------------------------------------------------

async function attach(files) {
  for (const file of files) {
    try {
      const saved = await call(`/host/upload?name=${encodeURIComponent(file.name)}`, { method: "POST", body: file });
      S.attachments.push({ path: saved.path, name: saved.name });
    } catch (error) { toast(`${file.name}: ${error.message}`, true); }
  }
  renderComposer();
}

// ---- events --------------------------------------------------------------------------------------------------------------

function autosize() {
  const input = $("#input");
  input.style.height = "auto";
  input.style.height = `${Math.min(260, input.scrollHeight)}px`;
}

function newChat(project = currentProject()) {
  S.draftProject = project;
  if (project && !pref("projects", []).includes(project)) setPref("projects", [...pref("projects", []), project]);
  const key = project || "";
  if (pref("collapsedProjects", []).includes(key)) setPref("collapsedProjects", pref("collapsedProjects", []).filter((p) => p !== key));
  S.active = null;
  S.following = true;
  if (S.delegateFocus) setDelegateFocus(null);
  $("#supervisor-input").value = "";
  $("#thread").dataset.mode = "";
  render();
  $("#input").focus();
}

let folderRequest = 0;
async function browseProject(path) {
  const request = ++folderRequest;
  const input = $("#project-path");
  input.value = path;
  $("#project-confirm").disabled = true;
  const problem = $("#project-problem");
  try {
    const result = await api(`v1/projects/folders?${new URLSearchParams({ path })}`);
    if (request !== folderRequest || input.value !== path) return;
    S.projectFolder = result;
    input.value = result.path;
    $("#project-confirm").disabled = !result.selectable;
    $("#project-folders").innerHTML = [
      result.parent !== result.path ? `<button class="btn" data-browse-path="${esc(result.parent)}">Parent folder</button>` : "",
      ...result.folders.map((name) => `<button class="btn" data-browse-path="${esc(result.path.replace(/\/$/, "") + "/" + name)}">${esc(name)}</button>`),
    ].join("");
    problem.textContent = result.selectable ? "" : "Choose a specific project folder.";
  } catch (error) {
    if (request !== folderRequest || input.value !== path) return;
    S.projectFolder = null;
    $("#project-confirm").disabled = true;
    problem.textContent = error.message;
  }
}

function wire() {
  $("#new-chat").onclick = () => newChat();
  $("#chat-project").onchange = (event) => {
    if (event.target.value !== "open") { newChat(event.target.value || null); return; }
    event.target.value = currentProject() || "";
    $("#project-browser").showModal();
    browseProject(currentProject() || "~");
  };
  $("#project-path-form").onsubmit = (event) => { event.preventDefault(); browseProject($("#project-path").value); };
  $("#project-path").oninput = () => { $("#project-confirm").disabled = true; };
  $("#project-browser").onclick = (event) => {
    const button = event.target.closest("button");
    if (button?.dataset.browsePath) browseProject(button.dataset.browsePath);
    if (button?.matches("[data-folder-cancel]")) $("#project-browser").close();
    if (button?.id === "project-confirm" && S.projectFolder?.selectable) { newChat(S.projectFolder.path); $("#project-browser").close(); }
  };
  $("#supervisor-form").onsubmit = (event) => { event.preventDefault(); if (!$("#supervisor-form button").disabled) send(true); };
  $("#supervisor-input").oninput = renderSupervisor;
  $("#supervisor-input").onkeydown = (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); $("#supervisor-form").requestSubmit(); }
  };
  $("#open-settings").onclick = openSettings;
  $("#delegate-back").onclick = () => {
    const id = S.delegateFocus?.id;
    setDelegateFocus(null);
    [...$("#thread").querySelectorAll("[data-open-delegate]")].find((item) => item.dataset.openDelegate === id)?.focus();
  };
  $("#follow-output").onclick = () => { S.following = true; followThread(); };
  $("#thread").addEventListener("scroll", () => {
    const thread = $("#thread");
    if (!thread.hidden) S.following = thread.scrollHeight - thread.scrollTop - thread.clientHeight <= 48;
    $("#follow-output").hidden = S.following || !liveTurn();
  }, { passive: true });
  new ResizeObserver(followThread).observe($("#thread"));
  new ResizeObserver(([entry]) => $(".main").style.setProperty("--dock-height", `${entry.target.offsetHeight}px`)).observe($(".dock"));
  $("#open-composer").onclick = () => { touchComposer(); $("#input").focus(); };
  $("#theme-toggle").onclick = () => setTheme(pref("theme", "dark") === "dark" ? "light" : "dark");
  $("#toggle-panel").onclick = () => {
    const app = $("#app");
    if (window.innerWidth <= 1100) app.classList.toggle("show-panel"); else app.classList.toggle("no-panel");
    setPref("panel", !app.classList.contains("no-panel"));
  };
  $("#model-button").onclick = (e) => modelPicker(e.currentTarget, pref("model", null), (m) => { if (m) setPref("model", m); render(); renderTop(); });
  $("#status").onclick = statusPopover;
  $("#permission-mode").onclick = togglePermissionMode;
  $("#context-gauge").onclick = () => ($(".context-pop") ? closePopover() : contextPopover());
  $("#send").onclick = () => ($("#send").classList.contains("stop") ? stop() : send());
  $("#variant").onchange = (e) => {
    const variants = { ...pref("variants", {}) };
    variants[modelKey(pref("model", null))] = e.target.value || undefined;
    setPref("variants", variants);
  };
  const input = $("#input");
  input.addEventListener("input", () => { touchComposer(); autosize(); renderComposer(); });
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
  });
  $("#file-input").onchange = (e) => { attach([...e.target.files]); e.target.value = ""; };
  const composer = $(".composer");
  composer.addEventListener("dragover", (e) => { e.preventDefault(); composer.classList.add("drop"); });
  composer.addEventListener("dragleave", () => composer.classList.remove("drop"));
  composer.addEventListener("drop", (e) => { e.preventDefault(); composer.classList.remove("drop"); if (e.dataTransfer.files.length) attach([...e.dataTransfer.files]); });
  input.addEventListener("paste", (e) => { const files = [...(e.clipboardData?.files || [])]; if (files.length) { e.preventDefault(); attach(files); } });
  document.querySelectorAll("#strategy button").forEach((b) => (b.onclick = () => { setPref("strategy", b.dataset.value); renderComposer(); }));
  document.querySelectorAll(".tabs button").forEach((b) => (b.onclick = () => { S.panelTab = b.dataset.tab; $("#panel-body")._html = null; renderPanel(); }));

  $("#chat-list").addEventListener("click", (e) => {
    const group = e.target.closest("[data-project-toggle], [data-project-new]");
    if (group?.dataset.projectNew !== undefined) { newChat(group.dataset.projectNew || null); return; }
    if (group) {
      const key = group.dataset.projectToggle, collapsed = pref("collapsedProjects", []);
      setPref("collapsedProjects", collapsed.includes(key) ? collapsed.filter((p) => p !== key) : [...collapsed, key]);
      renderChats();
      [...$("#chat-list").querySelectorAll("[data-project-toggle]")].find((item) => item.dataset.projectToggle === key)?.focus();
      return;
    }
    const del = e.target.closest("[data-delete-chat]");
    if (del) {
      e.stopPropagation();
      const chat = S.chats.find((c) => c.id === del.dataset.deleteChat);
      if (chat && confirm(`Delete the chat "${chat.title}"? Its turns stay in the service's history.`)) {
        S.chats = S.chats.filter((c) => c !== chat);
        if (S.active === chat.id) S.active = null;
        saveChats(); render();
      }
      return;
    }
    const item = e.target.closest("[data-chat]");
    if (item) { S.active = item.dataset.chat; if (S.delegateFocus) setDelegateFocus(null); $("#supervisor-input").value = ""; $("#thread").dataset.stick = "1"; render(); refreshContext(); }
  });

  $("#thread").addEventListener("click", async (e) => {
    const delegate = e.target.closest("[data-open-delegate]");
    if (delegate) { setDelegateFocus({ turn: delegate.dataset.turn, id: delegate.dataset.openDelegate }); return; }
    const start = e.target.closest("[data-start]");
    if (start) { input.value = start.dataset.start; autosize(); input.focus(); renderComposer(); return; }
    const toggle = e.target.closest("[data-toggle]");
    if (toggle) {
      const key = toggle.dataset.toggle;
      if (toggle.dataset.live === "1") { S.closed.has(key) ? S.closed.delete(key) : S.closed.add(key); }
      else { S.open.has(key) ? S.open.delete(key) : S.open.add(key); }
      renderThread();
      return;
    }
    const permission = e.target.closest("[data-permission]");
    if (permission) { permission.disabled = true; await control(permission.dataset.turn, { action: "permission", reply: permission.dataset.permission, id: permission.dataset.request }); return; }
    const opt = e.target.closest("[data-ask][data-label]");
    if (opt) {
      const live = Object.values(S.turns).map((t) => t.live.asks[opt.dataset.ask]).find(Boolean);
      const q = live.questions[+opt.dataset.q], state = S.askState[opt.dataset.ask][+opt.dataset.q];
      const label = opt.dataset.label;
      if (q.multiple) state.picked = state.picked.includes(label) ? state.picked.filter((l) => l !== label) : [...state.picked, label];
      else state.picked = state.picked[0] === label ? [] : [label];
      renderThread();
      return;
    }
    const answer = e.target.closest("[data-ask-send]"), skip = e.target.closest("[data-ask-skip]");
    if (answer || skip) {
      const id = (answer || skip).dataset[answer ? "askSend" : "askSkip"], turnId = (answer || skip).dataset.turn;
      const state = S.askState[id] || [];
      const rows = state.map((s) => [...s.picked, ...(s.text.trim() ? [s.text.trim()] : [])]);
      if (id.startsWith("legacy-")) {
        if (answer && rows[0]?.length) await control(turnId, { action: "answer", text: rows[0].join(", ") });
        return;
      }
      await control(turnId, answer ? { action: "question", id, answers: rows } : { action: "question", id });
    }
  });
  $("#thread").addEventListener("input", (e) => {
    const box = e.target.closest("[data-ask-text]");
    if (box) S.askState[box.dataset.askText][+box.dataset.q].text = box.value;
  });
  $("#panel-body").addEventListener("click", async (e) => {
    const forget = e.target.closest("[data-forget]");
    if (forget && confirm("Forget this memory? Aethyros will no longer recall it.")) {
      try { await api(`v1/aethyros/memory/${forget.dataset.forget}`, { method: "DELETE" }); S.memory = null; renderPanel(); }
      catch (error) { toast(error.message, true); }
    }
  });
  document.addEventListener("click", (e) => { if (!e.target.closest(".popover, #model-button, #status, #context-gauge, [data-brain-pick]")) closePopover(); });
  // In the Linux window a new tab does not exist: a link to another site is handed to the system browser by the shell.
  document.addEventListener("click", (e) => {
    const link = e.target.closest('a[target="_blank"]');
    if (link && document.cookie.includes("aethyros_shell=1")) { e.preventDefault(); location.assign(link.href); }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closePopover();
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "n") { e.preventDefault(); newChat(); }
    if ((e.ctrlKey || e.metaKey) && e.key === ",") { e.preventDefault(); openSettings(); }
  });
}

async function health() {
  try { S.health = await api("v1/status"); S.healthError = null; }
  catch (error) { S.health = null; S.healthError = error.status === 401 ? "Signed out: reopen the window" : "The service is not answering"; }
  renderStatus();
  setTimeout(health, 5000);
}

// Timers and running clocks redraw once a second while something is live.
setInterval(() => { if (liveTurn() || Object.values(S.turns).some((t) => t.live.learningActive)) render(); }, 1000);

async function boot() {
  // The launch key came in the address; it is in a cookie now and need not stay visible.
  if (location.search) history.replaceState(null, "", "/");
  try { S.prefs = (await host("prefs")) || {}; } catch { S.prefs = {}; }
  document.documentElement.dataset.theme = pref("theme", "dark");
  applyAccent(pref("accent", ""));
  if (pref("panel", true) === false) $("#app").classList.add("no-panel");
  try { S.chats = ((await host("chats")).chats || []).sort((a, b) => (b.updated || "").localeCompare(a.updated || "")); } catch { S.chats = []; }
  S.active = S.chats[0]?.id || null;
  try { S.info = await host("info"); } catch { /* optional */ }
  wire();
  render();
  health();
  await loadCatalog();
  refreshContext();
  poll();
  pollOthers();
}

boot();
