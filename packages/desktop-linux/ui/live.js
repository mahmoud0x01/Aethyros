// One Aethyros turn, read from its trace (duo.* events): the same model as DuoLive in AethyrosLive.swift.

export const LENS = {
  abstraction: "Big picture", causal: "Root cause", pattern: "Pattern memory", systems: "Side effects", plan: "Plan review",
  stuck: "Unstuck", progress: "Progress check", budget: "Budget", ask: "Helping the worker", chat: "Reply to you",
  gate: "Final review", recall: "Memory", learn: "Learning", delegate_prompt: "Delegation review", delegate_progress: "Subagent progress",
};
export const tokens = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e4 ? `${Math.round(n / 1000)}k` : n >= 1000 ? `${(n / 1000).toFixed(1)}k` : `${n}`);
export const lensName = (lens) => LENS[lens] || (lens ? lens[0].toUpperCase() + lens.slice(1) : "Check");

const NO_CARD = new Set(["todowrite", "todoread", "question"]);

export function kindOf(tool) {
  const name = (tool || "").toLowerCase();
  if (["edit", "write", "patch", "apply_patch", "multiedit"].includes(name)) return "edit";
  if (["bash", "shell"].includes(name)) return "shell";
  if (["read", "list", "ls"].includes(name)) return "read";
  if (["grep", "glob", "search", "codesearch", "lsp"].includes(name)) return "search";
  if (["webfetch", "websearch"].includes(name) || name.startsWith("browse")) return "web";
  if (["todowrite", "todoread", "task", "skill", "question"].includes(name)) return "agent";
  return name.includes("_") ? "mcp" : "other";
}

const epoch = (value) => (typeof value === "number" ? new Date(value > 1e11 ? value : value * 1000) : null);
const at = (event) => (event.created_at ? new Date(event.created_at) : new Date());

export class Live {
  constructor() {
    this.seq = -1;
    this.items = [];            // {type, id, ...}
    this.thoughts = {};
    this.delegates = Object.create(null);
    this.tools = {};
    this.drafts = {};
    this.drafted = {};
    this.consults = {};
    this.order = [];
    this.stepped = [];
    this.held = [];
    this.triaged = [];
    this.learned = [];
    this.files = [];
    this.fileStats = {};
    this.resolved = 0;
    this.patternHits = 0;
    this.failures = {};
    this.retries = {};
    this.asks = {};
    this.plan = null;
    this.permissionTools = {};
    this.permissionCards = {};
    this.callTools = {};
    this.waitingPermissions = {};
    this.memories = {};
    this.recalls = {};
    this.learning = null;
    this.waiting = 0;
    this.session = null;
    this.direct = false;
    this.reviewed = null;
    this.context = null;          // {used, limit, compactAt}
    this.compacting = false;
    this.permissionMode = "ask";
    this.version = 0;
  }

  get learningActive() { return !!(this.learning && !this.learning.done); }
  get active() { return this.order.map((c) => this.consults[c]).filter((c) => c && !c.outcome); }
  get finished() { return this.order.map((c) => this.consults[c]).filter((c) => c && c.outcome); }
  get failedTools() { return Object.values(this.tools).filter((t) => t.status === "error").length; }

  apply(event) {
    const n = event.seq, kind = event.kind;
    if (typeof n !== "number" || n <= this.seq || !kind) return;
    this.seq = n;
    this.version++;
    const d = event.detail || {};
    const s = (k) => { const v = d[k]; return typeof v === "string" ? (v === "cortex" ? "aethyros" : v) : ""; };
    const when = at(event);
    switch (kind) {
      case "duo.session":
        if (s("role") === "worker") { this.session = s("session"); this.direct = !!d.direct; this.permissionMode = d.permission_mode || "ask"; }
        break;
      case "duo.context":
        this.context = { used: d.used || 0, limit: d.limit || null, compactAt: d.compact_at ?? 0.8 };
        break;
      case "duo.compacting":
        this.compacting = true;
        this.items.push({ type: "note", id: `n${n}`, text: `Compacting the conversation: its context passed ${Math.round((d.compact_at ?? 0.8) * 100)}% of the model's window.` });
        break;
      case "duo.compacted": {
        this.compacting = false;
        const how = s("by") === "engine" ? "The engine compacted the conversation to make room." : s("by") === "user" ? "You compacted the conversation." : "Compacted the conversation.";
        const sizes = d.before != null && d.after != null ? ` ${tokens(d.before)} → ${tokens(d.after)} tokens.` : "";
        this.items.push({ type: "note", id: `n${n}`, text: how + sizes });
        if (d.after != null) this.context = { used: d.after, limit: d.limit || this.context?.limit || null, compactAt: this.context?.compactAt ?? 0.8 };
        break;
      }
      case "duo.compact_failed":
        this.compacting = false;
        this.items.push({ type: "note", id: `n${n}`, text: `Compaction failed (${s("error_type")}); the turn goes on with the full context.`, warn: true });
        break;
      case "duo.permission_mode":
        this.permissionMode = s("mode");
        this.items.push({ type: "note", id: `n${n}`, text: s("mode") === "full" ? "Full access: the worker's commands and edits run without asking." : "Ask mode: commands and edits ask you first." });
        break;
      case "duo.user_message":
        this.items.push({ type: "you", id: `u${n}`, text: s("text"), aethyros: s("to") === "aethyros", files: d.attachments || [] });
        break;
      case "duo.delegate": {
        const previous = this.delegates[s("id")];
        this.delegates[s("id")] = { ...d, started: epoch(d.started) || previous?.started || when,
          ended: previous?.ended || (["completed", "error"].includes(d.status) ? when : null) };
        break;
      }
      case "duo.y.reasoning": {
        const pid = s("pid");
        let t = this.thoughts[pid];
        if (!t) { t = this.thoughts[pid] = { text: "", started: epoch(d.start) || when, done: false }; this.items.push({ type: "thought", id: `t${pid}`, pid }); }
        if (d.start) t.started = epoch(d.start);
        t.text += s("delta");
        if (d.done) { t.done = true; t.ended = epoch(d.end) || when; }
        break;
      }
      case "duo.y.draft": {
        const pid = s("pid");
        if (this.drafts[pid] === undefined) { this.drafted[pid] = true; this.drafts[pid] = ""; this.items.push({ type: "draft", id: `d${pid}`, pid }); }
        this.drafts[pid] += s("delta");
        break;
      }
      case "duo.y.tool": {
        if (NO_CARD.has(s("tool").toLowerCase())) return;
        const pid = d.pid || `seq${n}`;
        const fresh = !this.tools[pid];
        const tool = this.tools[pid] || { id: pid };
        tool.tool = s("tool");
        tool.kind = d.kind || kindOf(tool.tool);
        tool.status = s("status") || "completed";
        tool.title = s("title") || s("target");
        tool.path = d.path || ""; tool.command = d.command || ""; tool.url = d.url || "";
        tool.output = s("output"); tool.diff = s("diff"); tool.exit = d.exit;
        tool.added = d.added || 0; tool.removed = d.removed || 0;
        if (d.call) {
          tool.call = d.call;
          this.callTools[d.call] = pid;
          if (this.waitingPermissions[d.call]) { tool.permission = this.waitingPermissions[d.call]; delete this.waitingPermissions[d.call]; }
        }
        if (tool.kind === "shell" && !tool.command && !tool.title) tool.command = s("target");
        this.tools[pid] = tool;
        if (tool.status !== "running" && tool.kind === "edit" && tool.path) {
          if (!this.fileStats[tool.path]) { this.files.push(tool.path); this.fileStats[tool.path] = { added: 0, removed: 0, edits: 0 }; }
          this.fileStats[tool.path].added += tool.added; this.fileStats[tool.path].removed += tool.removed; this.fileStats[tool.path].edits++;
        }
        if (fresh) {
          const last = this.items[this.items.length - 1];
          if (last && last.type === "tools") last.pids.push(pid);
          else this.items.push({ type: "tools", id: `g${pid}`, pids: [pid] });
        }
        break;
      }
      case "duo.y.text": {
        const text = s("text").trim();
        const pid = d.pid;
        if (pid && this.drafted[pid]) {
          delete this.drafted[pid];
          const index = this.items.findIndex((i) => i.type === "draft" && i.pid === pid);
          delete this.drafts[pid];
          if (index >= 0) {
            if (!text) this.items.splice(index, 1);
            else this.items[index] = { type: "worker", id: `w${n}`, text };
            break;
          }
        }
        if (text) this.items.push({ type: "worker", id: `w${n}`, text });
        break;
      }
      case "duo.stepped_in": {
        const step = { consult: d.consult, lens: s("lens"), action: s("action"), message: s("message"), reason: s("reason"),
                       cause: s("cause"), memories: d.memories || [], handed: !!d.handed };
        this.stepped.push(step);
        if (!(step.handed && step.memories.length)) this.items.push({ type: "step", id: `s${n}`, step });
        break;
      }
      case "duo.recall": {
        const found = (d.found || []).map((m) => { if (m && m.id != null) this.memories[m.id] = m; return m; });
        this.recalls[n] = { found, trigger: s("trigger") || "message" };
        if (found.length) this.items.push({ type: "recall", id: `r${n}`, n });
        break;
      }
      case "duo.memory.held":
        this.items.push({ type: "memline", id: `mh${n}`, label: "Holding a hint", text: s("message") });
        break;
      case "duo.help":
        this.items.push({ type: "memline", id: `h${n}`, label: "The worker asked Aethyros", text: s("question") });
        break;
      case "duo.memory.arrived":
        this.items.push({ type: "memline", id: `ma${n}`, label: "Lessons arrived", text: (d.titles || []).join(" · ") });
        break;
      case "duo.learning":
        if (d.learn || (d.investigations || 0) > 0) this.learning = { started: when, saved: [], done: false };
        break;
      case "duo.memory.saved":
        this.learning = this.learning || { started: when, saved: [], done: false };
        this.learning.saved.push({ id: d.id, kind: s("kind"), title: s("title"), subject: s("subject") });
        break;
      case "duo.learned":
        this.learning = this.learning || { started: when, saved: [] };
        this.learning.done = true;
        break;
      case "duo.x.reply":
        this.items.push({ type: "xreply", id: `x${n}`, text: s("text") });
        break;
      case "duo.signal": {
        const c = d.consult;
        if (c == null) return;
        this.consults[c] = { id: c, lens: s("lens"), reason: s("reason"), background: !!d.background, started: when,
                             priority: s("priority"), allowed: d.seconds || null, tools: [], thought: "", outcome: null, finding: "" };
        this.order.push(c);
        if (d.seconds != null) this.waiting = Math.max(0, this.waiting - 1);
        break;
      }
      case "duo.triaged":
        this.triaged.push({ id: n, tool: s("tool"), reason: s("reason"), signature: s("signature"), priority: s("priority") });
        break;
      case "duo.queued":
        this.waiting = d.waiting ?? this.waiting + 1;
        break;
      case "duo.dropped":
        if (s("reason") === "the turn ended") this.waiting = 0;
        else if (!s("reason").startsWith("made room")) this.waiting = Math.max(0, this.waiting - 1);
        break;
      case "duo.x.timeboxed":
        if (this.consults[d.consult]) this.consults[d.consult].timeboxed = true;
        break;
      case "duo.x.reasoning":
        if (this.consults[d.consult]) this.consults[d.consult].thought += s("delta");
        break;
      case "duo.x.tool": {
        const c = this.consults[d.consult];
        if (c) c.tools.push(s("title") || s("path") || s("command") || s("tool") || "a tool");
        break;
      }
      case "duo.intervention": {
        const c = this.consults[d.consult];
        if (c) c.finding = s("cause") || s("message");
        break;
      }
      case "duo.x.done": {
        const c = this.consults[d.consult];
        if (c) { c.outcome = s("outcome") || "done"; c.ended = when; }
        break;
      }
      case "duo.held": {
        const consult = [...this.order].reverse().map((c) => this.consults[c]).find((c) => c && c.lens === s("lens"));
        this.held.push({ id: n, lens: s("lens"), reason: s("reason"), finding: consult ? consult.finding : "" });
        break;
      }
      case "duo.resolved": this.resolved++; break;
      case "duo.pattern.hit": this.patternHits++; break;
      case "duo.pattern.saved": this.learned.push({ id: n, cause: s("cause"), fix: s("fix"), by: s("found_by") }); break;
      case "duo.released":
        this.reviewed = d.reviewed;
        if (d.reviewed) this.items.push({ type: "note", id: `n${n}`, text: "Aethyros reviewed the answer and released it." });
        break;
      case "duo.permission": {
        this.permissionTools[s("id")] = s("tool");
        if (d.call) {
          const pid = this.callTools[d.call];
          if (pid && this.tools[pid]) this.tools[pid].permission = s("id"); else this.waitingPermissions[d.call] = s("id");
          this.permissionCards[s("id")] = d.call;
        } else {
          this.items.push({ type: "permission", id: `p${n}`, request: s("id"), tool: s("tool"), title: s("title"),
                            patterns: d.patterns || [] });
        }
        break;
      }
      case "duo.permission_answered": {
        const call = this.permissionCards[s("id")];
        const pid = call && this.callTools[call];
        if (pid && this.tools[pid]) { this.tools[pid].allowed = d.auto ? "auto" : s("reply"); this.tools[pid].permission = null; }
        else {
          const loose = this.items.find((i) => i.type === "permission" && i.request === s("id"));
          if (loose) loose.answered = s("reply");
        }
        break;
      }
      case "duo.error": {
        const f = { who: s("who"), kind: s("kind"), title: s("title") || "The model call failed", message: s("message"),
                    provider: s("provider"), model: s("model"), status: d.status, retrying: !!d.retrying };
        this.failures[n] = f;
        if (f.who === "worker") this.items.push({ type: "failure", id: `f${n}`, n });
        break;
      }
      case "duo.retrying": {
        const last = this.items[this.items.length - 1];
        if (last && last.type === "retry") this.items.pop();
        this.retries[n] = { attempt: d.attempt || 1, title: s("title"), message: s("message"), next: d.next };
        this.items.push({ type: "retry", id: `rt${n}`, n });
        break;
      }
      case "duo.ask": {
        const id = s("id");
        const questions = (d.questions || []).map((q) => ({
          question: q.question || "", header: q.header || "", multiple: !!q.multiple, custom: q.custom !== false,
          options: (q.options || []).map((o) => ({ label: o.label || "", description: o.description || "" })),
        }));
        if (!this.asks[id]) this.items.push({ type: "ask", id: `a${id}`, ask: id });
        this.asks[id] = { ...(this.asks[id] || {}), id, who: s("who") || "worker", questions };
        break;
      }
      case "duo.ask_answered":
        if (this.asks[s("id")]) { this.asks[s("id")].answers = d.answers || null; this.asks[s("id")].dismissed = !!d.dismissed; }
        break;
      case "duo.question": {
        const id = `legacy-${n}`;
        this.asks[id] = { id, who: "aethyros", legacy: true,
                          questions: [{ question: s("text"), header: "Aethyros", multiple: false, custom: true,
                                        options: (d.options || []).map((o) => ({ label: o, description: "" })) }] };
        this.items.push({ type: "ask", id: `a${id}`, ask: id });
        this.legacyAsk = id;
        break;
      }
      case "duo.answered":
        if (this.legacyAsk) { this.asks[this.legacyAsk].answers = [[s("text")]]; this.legacyAsk = null; }
        break;
      case "duo.unanswered":
        if (this.legacyAsk) { this.asks[this.legacyAsk].dismissed = true; this.legacyAsk = null; }
        break;
      case "duo.y.todo": {
        const list = (d.todos || []).map((t, i) => ({ id: t.id || String(i), content: t.content || "", status: t.status || "pending",
                                                     priority: t.priority || "medium" }));
        if (!this.plan) { this.plan = { items: [], revisions: 0 }; this.items.push({ type: "plan", id: "plan" }); }
        if (this.plan.items.length && this.plan.items.map((i) => i.content).join("\n") !== list.map((i) => i.content).join("\n")) this.plan.revisions++;
        this.plan.items = list;
        break;
      }
      case "duo.paused":
        if (s("by") === "user") this.items.push({ type: "note", id: `n${n}`, text: "You paused the worker." });
        else this.items.push({ type: "note", id: `n${n}`, text: `Aethyros paused the worker: ${s("reason")}`, warn: true });
        break;
      case "duo.resumed": {
        const how = { as_instructed: "as instructed", overruled: "overruling Aethyros", edited: "with your edited instruction",
                      timeout: "on its own after no reply" }[s("how")] || s("how");
        this.items.push({ type: "note", id: `n${n}`, text: `The worker resumed ${how}.` });
        break;
      }
      case "duo.worker_unavailable":
        this.failures[n] = { who: "worker", kind: "unknown", title: "The worker's model did not respond", message: s("error"), retrying: true };
        this.items.push({ type: "failure", id: `f${n}`, n });
        break;
      case "duo.demoted":
        this.items.push({ type: "note", id: `n${n}`, text: `Aethyros's brain was set to observe only (${s("reason")}). The rules still apply.`, warn: true });
        break;
      default:
        this.version--;
    }
  }
}
