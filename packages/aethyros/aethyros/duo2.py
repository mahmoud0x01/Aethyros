"""Dual-brain runtime on real engine sessions (duo-v4).

Y, the worker, is a session of the Aethyros Engine with its full toolset, the user's MCP servers and skills: the user's
chat partner. One worker session per chat: every message of the chat continues it, so the worker's context holds the
whole conversation, including what Aethyros told it. X, Aethyros's brain, is a second model that runs its own sessions
(same tools). It reads the whole worker session (messages, thinking summaries, tool calls and results) and works in
the background; it reaches the worker or the user only with something solid.

  failure (test, command, tool error)  -> causal lens, or pattern lens when the failure resembles an earlier one or
                                          pattern memory knows it. X investigates while Y keeps going. If X finds the
                                          cause first (confident, with evidence, issue still open) it tells Y; if Y
                                          fixes it first, X stays silent and the cause and fix go to pattern memory.
  many files changed                   -> systems lens: Y is told only of a concrete break, with evidence.
  first message of a chat              -> abstraction lens: a note on the underlying principle, never blocking.
  repeated failure / loop              -> stuck lens: may instruct or pause.
  spend rising without an answer       -> budget lens: may instruct or stop.
  the worker asks "@aethyros ..."        -> ask lens: Aethyros answers the worker.
  the user writes to Aethyros            -> chat lens: Aethyros answers the user, and may direct the worker.
  Y finishes                           -> released to the user at once, unless something needs Aethyros's review: an
                                          unresolved failure, an ignored directive, or the user asked for a check.
                                          Then the release gate runs.

Memory across sessions (duo-v4, knowledge.py):
  the user's message names a known       -> recognized by code at once: the worker's first message carries what Aethyros
  project or path                           knows, its date, and what changed on disk since.
  the worker's tools reach a known one   -> the same, as a note mid-run.
  the message resembles earlier work     -> recall lens: X hands it over now ('note') or keeps it as a hint ('hold').
  minutes without an answer              -> progress lens (metacognition, pattern recognition): X judges whether the
                                          worker converges; a held hint or a remembered technique is offered then.
  the worker calls aethyros_ask            -> ask lens with memory; the answer comes back as [Aethyros]; no release meanwhile.
  released                               -> learn lens, after the answer: X writes what to keep (project knowledge,
                                          techniques, the episode, and principles shared with earlier sessions);
                                          code validates each before it is saved.

Live stream (for the app's group chat): duo.y.reasoning (thinking summary deltas, with the part's real start and end),
duo.y.draft (the reply as it is written), duo.y.tool (running with its output so far, then done, with what the card
needs), duo.y.text; duo.x.reasoning / duo.x.tool per brain consult; duo.x.reply to the user. The engine stores a
thought or a reply only when it ends and streams it as events meanwhile, so the runtime follows the engine's event
stream for the deltas and the stored session for everything else.

Asking the user, the plan, failures:
  the worker calls the question tool   -> duo.ask card; the answer goes back through the engine.
  Aethyros needs the user's decision   -> ask_user (stuck, progress, ask, gate lenses): the same card; the answer goes to
                                          the worker, or to the gate waiting on it.
  the worker writes its to-do list     -> duo.y.todo; plan lens when a plan appears or changes a lot: Aethyros checks it
                                          against the request and the session and may tell the worker to revise it.
  a model call fails                   -> duo.error (kind, title, provider message, status, retryable); duo.retrying
                                          while the engine retries.
"""
import asyncio
import json
import re
import time
from typing import Annotated, ClassVar, Literal

from pydantic import Field, StringConstraints, model_validator

from . import brain as brain1
from . import knowledge as K
from .contracts import Answer
from .control import REGISTRY, Control
from .engine import extract
from .sessions import (BRAIN_AGENT, SOLO_AGENT, WORKER_AGENT, classify_error, compactions, context_used, digest_of, failed,
                       last_text, parts, signature,
                       kind_of, todos_of, tool_card, tool_view, transcript)

VERSION = "duo-v4"
POLL = 1.5
CONFIDENT = 0.7                  # a background finding reaches Y only at or above this confidence, with evidence
SYSTEMS_CONFIDENT = 0.8          # ... and a systems warning only with a concrete break at this confidence
SYSTEMS_EVERY = 3                # files changed between systems checks
MAX_BLOCKS = 2
LEARN_GRACE = 300                # seconds a background investigation may keep running after release, to learn
CHECK_WORDS = re.compile(r"\b(check|verify|review|double.?check|make sure|confirm)\b", re.I)
ASK = re.compile(r"^\s*@aethyros\b[:,]?\s*(.+)$", re.I | re.M)
Line = Annotated[str, StringConstraints(strip_whitespace=True, max_length=400)]
Long = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]
LEARNING = set()                 # investigations still finishing after their task was released
LIVE = {}                        # worker session -> the Runtime of its running turn
LEARNING_FOR = {}                # worker session -> task id still learning after its release
RETRY_WAIT = 10                  # seconds before the worker is told to continue after a provider failure
FLUSH = 0.25                     # seconds between writes of streamed thinking and reply text
PLAN_REVIEWS = 3                 # plan lens consults per turn
NO_RETRY = {"auth", "quota", "model", "context", "aborted"}   # failures a retry cannot fix
PROGRESS_FIRST = 150             # seconds without an answer before the first progress check
PROGRESS_HINTED = 75             # ... sooner when Aethyros holds a hint from memory
PROGRESS_EVERY = 240             # seconds between progress checks
PROGRESS_MAX = 4
TOOL_RECALLS = 3                 # projects recognized from the worker's tool calls per turn
DELEGATE_CHECK_AFTER = 600       # seconds before Aethyros may read a delegated session
IDLE_AFTER = 45                  # seconds of an idle worker with no message before it is nudged
IDLE_GIVE_UP = 120               # seconds after the nudge, still silent: the turn is failed, never left "working"
IDLE_NUDGES = 1                  # how many times the worker is told to continue before giving up
# The attention budget: X spends its time where it changes the outcome.
URGENT = {"gate", "chat", "ask", "learn"}          # the user or the worker is waiting: these never wait for a slot
RANK = {"high": 3, "normal": 2, "low": 1}
LENS_PRIORITY = {"stuck": "high", "progress": "high", "budget": "high", "recall": "high",
                 "causal": "normal", "pattern": "normal", "plan": "normal", "systems": "normal", "abstraction": "low"}
DEPTHS = {"quick": (60, 6), "balanced": (150, 15), "thorough": (360, 40)}   # seconds and tool calls per investigation
SCALE = {"high": 1.5, "normal": 1.0, "low": 0.5}  # ... scaled by the investigation's priority
WRAP_UP = 45                     # seconds X gets to answer once its budget is spent
QUEUE_MAX = 6                    # investigations waiting for a slot; beyond this the least important is dropped
LOW_REPEATS = 3                  # a minor failure is looked at only when it keeps happening
WEB_TOOLS = ("webfetch", "websearch")
MISSING = ("not found", "no such file", "enoent", "does not exist", "404", "403", "no matches", "no files found",
           "status code", "timed out", "timeout", "econnrefused", "enotfound", "network")
DECLINED = ("rejected permission", "user rejected", "user dismissed", "user denied", "aborted")
CHECKS = re.compile(r"\b(pytest|test|tests|jest|vitest|build|make|cargo|tsc|typecheck|lint|compile|swift|go (?:test|build)|"
                    r"npm (?:run|test)|bun (?:run|test)|pnpm|yarn|gradle|mvn|ctest|tox)\b", re.I)


class Verdict(brain1.Intervention):
    """X's output: an intervention plus what it found, and (chat lens) its reply to the user."""
    FRAME: ClassVar[str] = "agent"
    evidence: list[Line] = Field(default_factory=list, max_length=8,
                                 description="Concrete evidence: file:line, command and its output, test name")
    confidence: float = Field(0.0, ge=0, le=1, description="Probability from 0 to 1 that the finding is right")
    cause: Annotated[str, StringConstraints(strip_whitespace=True, max_length=800)] = Field("", description="The root cause, if found")
    fix: Annotated[str, StringConstraints(strip_whitespace=True, max_length=800)] = Field("", description="The fix, if known")
    reply: Long = Field("", description="chat lens only: your answer to the user, in plain prose")
    action: Literal["none", "note", "instruct", "pause", "ask_user", "stop", "release", "block", "hold"] = Field(
        description="What Aethyros does now; only the actions allowed for this lens are accepted")
    memories: list[int] = Field(default_factory=list, max_length=8,
                                description="ids of the memories (from 'memory' in the digest) your message uses")

    @model_validator(mode="before")
    @classmethod
    def nulls2(cls, data):
        if isinstance(data, dict):
            data = {**data, **{k: [] for k in ("evidence", "memories") if data.get(k, ...) is None},
                    **{k: "" for k in ("cause", "fix", "reply") if data.get(k, ...) is None},
                    **({"confidence": 0.0} if data.get("confidence", ...) is None else {})}
        return data


ASK_USER = ("Only when the user must decide something that blocks the work (an ambiguous requirement that changes the result, "
            "a risky or irreversible choice, a credential or preference only they know), use 'ask_user': the question in "
            "message and 2-4 short options; the worker keeps going while the user answers. Never ask what you or the "
            "worker can find out.")
ROLE = ("You are Aethyros, the lead of a two-agent team. A worker agent does the user's task in its own session; you see "
        "that whole session (the user's messages, the worker's thinking summaries, tool calls and results, its replies, "
        "and what you told it before). You have the full toolset (read files, search, run commands, MCP tools, the "
        "browser): use it to investigate, but do not change the user's files: the worker does the work. Be brief and "
        "specific and cite evidence (file:line, command output, test names). Prefer action 'none' unless you have "
        "something the worker needs; needless interruptions slow the team down. You may search Aethyros's memory with "
        "aethyros_memory_search and aethyros_pattern_search; aethyros_ask is the worker's tool, not yours. ")
LENSES = {
    "delegate_prompt": (ROLE + "Check the main worker's delegation prompt against the user task and evidence in the main "
                        "session. Review scope, role, assumptions, and the expected result. Do not inspect the child session. "
                        "Suggest a correction to the main worker only if concrete evidence shows the prompt will cause a problem.", {"none", "note"}),
    "delegate_progress": (ROLE + "A child has been running for at least ten minutes. Compare the supplied recent child trace "
                          "with its launch prompt. Check whether it is on track or blocked. Cite concrete evidence and advise "
                          "the main worker only if it can help. Do not contact or steer the child.", {"none", "note"}),
    "abstraction": (ROLE + "Lens: abstraction (02) and metareasoning (08). The conversation has just started. Name the "
                    "underlying principle or the general pattern this task is an instance of, and the approach it "
                    "suggests, in two or three sentences, as a note; 'none' if the task is trivial.", {"none", "note"}),
    "causal": (ROLE + "Lens: causal reasoning (03). The worker hit a failure. Investigate its root cause (read the code, "
               "rerun the failing command if useful). Report the cause and the fix with evidence and your confidence. "
               "Use 'instruct' only when you are confident and the worker is likely to patch a symptom.",
               {"none", "note", "instruct"}),
    "pattern": (ROLE + "Lens: pattern recognition (01). This failure resembles an earlier one in this session or in "
                "Aethyros's pattern memory (both in the digest; you can also search it with aethyros_pattern_search). Check "
                "whether it is the same problem; if so, give the known cause and fix with evidence and your confidence.",
                {"none", "note", "instruct"}),
    "systems": (ROLE + "Lens: systems thinking (04). The worker has changed several files. Check what else depends on "
                "them (callers, imports, configs, tests). Report only a concrete break with evidence; otherwise 'none'.",
                {"none", "note", "instruct"}),
    "stuck": (ROLE + "Lens: metacognition (05) and cognitive flexibility (07). The worker appears stuck or looping. "
              "Judge whether its approach can still work. If not, give a concretely different approach as a directive; "
              "pause only if continuing would waste the budget or do harm. If Aethyros's memory (in the digest: hints you "
              "held, techniques, principles, earlier sessions) shows a way, use it and list its ids in memories. " + ASK_USER,
              {"none", "note", "instruct", "pause", "ask_user"}),
    "budget": (ROLE + "Lens: metareasoning (08). Most of the time is spent without an answer. Decide: continue, switch "
               "to the cheapest path to a good-enough answer (instruct), or stop.", {"none", "note", "instruct", "stop"}),
    "ask": (ROLE + "The worker asked you for help (its question is in the digest, or its last message after @aethyros). "
            "Answer it for the worker in message: 'note' for advice, 'instruct' when it must change course. Use Aethyros's "
            "memory in the digest when it applies (say when it was learned, and list its ids in memories). " + ASK_USER,
            {"note", "instruct", "ask_user"}),
    "chat": (ROLE + "The user is talking to you, Aethyros, directly. Answer them in reply: helpful, brief, plain prose; you "
             "can read the whole worker session, Aethyros's memory of earlier sessions (in the digest) and use your tools. "
             "If what they ask needs the worker to act, also "
             "direct it (instruct, with the directive in message); to stop or pause it, use stop or pause.",
             {"none", "note", "instruct", "pause", "stop"}),
    "gate": (ROLE + "Lens: release gate (06 epistemic + 05 metacognitive). The worker says it has finished while "
             "something was still open (see the digest). Check its final message with your tools if useful. Release it "
             "if it answers the user and is honest about what remains; block it with a precise directive if it is wrong "
             "or hides a problem; ask the user only if the request is ambiguous in a way that changes the answer.",
             {"release", "block", "ask_user"}),
    "recall": (ROLE + "Lens: pattern recognition (01) over Aethyros's memory. Aethyros found memories that may concern this "
               "task ('memory' in the digest: each with its kind, when it was learned, and when it applies). For a principle "
               "or technique learned on another project, compare its preconditions with this task and use read-only tools to "
               "check relevant details in the current project when needed. Cite concrete evidence from this task. A shared "
               "home, parent folder, filename or keyword does not establish a connection. Hand over only the transferable "
               "principle, not claims about the current project inferred from the old one. If it saves the worker real work "
               "now, hand it over as 'note': a compact "
               "briefing with its date, and what must be re-checked. If it would help only if the worker struggles (a "
               "technique or principle for a harder moment), keep it as 'hold' with the hint in message. Otherwise "
               "'none'. List the ids you use in memories.", {"none", "note", "hold"}),
    "progress": (ROLE + "Lens: metacognition (05), metareasoning (08) and pattern recognition (01). The worker has worked "
                 "for a while without an answer. Judge from its session whether it is converging. If it is on a "
                 "productive path, 'none'. If it circles, retries the same idea, or Aethyros's memory (hints you held, "
                 "techniques, principles, earlier sessions, in the digest) shows a better way, tell it: 'note' for a "
                 "suggestion, 'instruct' when it is clearly wasting time. Say where a remembered way comes from and when, "
                 "and list its ids in memories. " + ASK_USER, {"none", "note", "instruct", "ask_user"}),
    "plan": (ROLE + "Lens: metacognition (05), systems thinking (04) and metareasoning (08) on the worker's plan. The worker "
             "keeps a to-do list (worker_plan in the digest: each item with its status). Check it against what the user "
             "asked and what the session shows so far. If a needed step is missing, a step is wrong or in the wrong order, "
             "a step is already shown unnecessary by evidence, or the plan would not deliver what was asked, tell the "
             "worker to revise its to-do list: 'note' for an improvement, 'instruct' when the plan would clearly fail. "
             "Put the concrete revised items in message and cite the evidence. A sound plan gets 'none'.",
             {"none", "note", "instruct"}),
    "learn": ("You are Aethyros, the lead of a two-agent team. A session has just finished (its transcript, the final "
              "answer, what Aethyros already knows about the subjects it touched ('known'), and related memories from "
              "other sessions ('related') are in the digest). Decide what is worth remembering for later sessions, so "
              "the team does not investigate the same thing twice and recognizes problems it has solved before. Write: "
              "the episode (one paragraph); knowledge about each subject the session learned about (a project or path: "
              "what it is, structure, key files, how to build and test, conventions, its state; use the absolute path as "
              "subject; if 'known' has an entry for it, update it with replaces); a technique when a non-obvious approach "
              "solved a problem (with when it applies); and an abstraction only when this session and one or more "
              "'related' memories share a principle that would help future tasks (cite their ids in sources, say when "
              "it applies). Only what the transcript shows, with evidence; nothing trivial; an empty list is fine. "
              "Do not use tools unless a fact needs a quick check.", set()),
}
BACKGROUND = {"abstraction", "causal", "pattern", "systems", "plan", "delegate_prompt", "delegate_progress"}
DuoLens = {"stuck": "Loop check", "progress": "Progress check", "ask": "The worker's question", "gate": "Answer review"}

WORKER = ("You work in a team with Aethyros, the team's lead. Aethyros watches this session in the background and steps in "
          "only when needed. Messages that start with [Aethyros] come from it: notes are advice; a message marked "
          "DIRECTIVE is binding: start your next reply with 'ok:' and follow it, or with 'objection:' and your reason. "
          "Expect Aethyros to correct you mid-task. If you are stuck, going in circles or unsure which way to go, ask it: "
          "write a line starting with '@aethyros' and your question, then end your turn; its answer comes back as [Aethyros]. "
          "You can also call the aethyros_ask tool with your question and what you tried; Aethyros answers as [Aethyros] while "
          "you continue. Aethyros remembers earlier sessions: when it hands you what is known about a project or a problem, "
          "use it instead of investigating again, and re-check only what it says changed. Search that memory yourself "
          "with aethyros_memory_search; search problems solved before with aethyros_pattern_search when you hit an error; "
          "record a problem you solved with aethyros_pattern_record. Messages that start with [User] come from the user "
          "while you work. For work with three or more steps or many files, keep a to-do list with the todowrite tool: "
          "write the plan before you start, keep exactly one item in_progress, mark items completed as you finish them, "
          "and revise the list when the plan changes; Aethyros reads it and may tell you to revise it. When only the "
          "user can decide something that blocks you (an ambiguous requirement, a destructive or irreversible choice, "
          "a credential or a preference), ask with the question tool: one clear question, 2-4 short options with a "
          "description each. Do not ask what you can find out yourself.")


def triage(view, edited=()):
    """How much of Aethyros's attention a failure deserves: "skip" (the user declined or stopped it), "low" (a web
    lookup, or a file or search that found nothing: the worker routinely tries another way), "high" (a build or test
    failing after the worker changed files), else "normal"."""
    text = (view.get("output") or "").lower()
    if any(mark in text for mark in DECLINED):
        return "skip"
    kind = kind_of(view.get("tool"))
    if kind == "web":
        return "low"
    if kind in ("read", "search") and any(mark in text for mark in MISSING):
        return "low"
    if kind == "shell" and edited and CHECKS.search(view.get("target") or ""):
        return "high"
    return "normal"


WRAP_UP_TEXT = ("Your time for this investigation is up. Stop investigating: no more tool calls. Reply now with only the JSON "
                "object, from what you have already found. If nothing you found is solid, reply with action \"none\".")


class Timeboxed(Exception):
    """X spent its budget and did not answer in the time it was given to wrap up."""


def finished(messages):
    """The session has a completed assistant reply."""
    return any((m.get("info") or {}).get("role") == "assistant" and ((m.get("info") or {}).get("time") or {}).get("completed")
               for m in messages or [])


def schema_hint(model=None):
    return json.dumps((model or Verdict).model_json_schema())


def valid(lens, verdict):
    """Aethyros rules on X's output: an allowed action that carries what it needs."""
    if lens == "learn":
        return None                  # each lesson is checked on its own (knowledge.check_lesson)
    if verdict.action not in LENSES[lens][1]:
        return f"action {verdict.action} is not allowed for lens {lens}"
    if verdict.action in ("note", "instruct", "block", "ask_user") and not verdict.message:
        return f"action {verdict.action} needs a message"
    if verdict.action == "ask_user" and not 2 <= len(verdict.options) <= 4:
        return "ask_user needs 2-4 options"
    if lens == "chat" and not verdict.reply:
        return "the chat lens needs a reply to the user"
    if verdict.action == "hold" and not verdict.message:
        return "hold needs the hint in message"
    if lens == "recall" and verdict.action in ("note", "hold") and not verdict.memories:
        return "what recall hands over must name the memories it comes from"
    return None


async def run(task, task_id, *, sessions, note, patterns, deadline, recall=None, late=None):
    """recall: Aethyros's memory for this turn (knowledge.Recall), or None. late: how to record trace events after the task
    is released (learning finishes after the answer reached the user)."""
    control = REGISTRY[task_id] = Control(note)
    runtime = Runtime(task, control, sessions, note, patterns, deadline, recall=recall, late=late, task_id=task_id)
    try:
        return await runtime.main()
    finally:
        await runtime.close()
        REGISTRY.pop(task_id, None)


class Runtime:
    def __init__(self, task, control, sessions, note, patterns, deadline, recall=None, late=None, task_id=None):
        self.task, self.control, self.sessions, self.note, self.patterns, self.deadline = task, control, sessions, note, patterns, deadline
        self.memory, self.late, self.task_id = recall, late, task_id
        # Direct: the worker alone. Nothing of the brain runs: no lenses, no recall, no learning, no gate.
        self.solo = task.supervision == "direct"
        if self.solo:
            self.memory = None
        self.hints = []                  # duo-v4: memory X keeps for a harder moment
        self.recalled = []               # subjects already recognized this turn (anchors)
        self.to_recognize = []           # project folders the worker's tools reached, waiting to be checked
        self.tool_recalls = 0
        self.handed = []                 # memory ids handed to the worker
        self.learned = []                # memory ids saved after the turn
        self.history = 0                 # messages in the session before this turn
        self.progress_checks = 0
        self.last_progress = None
        self.help_asked = 0
        self.x_model = task.brain or task.model
        self.worker = None
        self.brain_sessions = set()
        self.pending = {}                # task handle -> lens
        self.jobs = {}                   # task handle -> the investigation it runs
        self.queue = []                  # investigations waiting for a slot
        self.queued = 0
        self.parallel = task.brain_parallel
        control.permission_mode = task.permission_mode
        self.context_limit = None        # the worker model's window, and the last share of it reported
        self.context_seen = None
        self.compacted = set()
        self.depth = task.brain_depth
        self.seen = {}                   # part id -> last reported status
        self.streamed = {}               # reasoning part id -> characters already sent
        self.views = []                  # completed tool views, in order
        self.issues = {}                 # failure signature -> {"status", "view", "n", "fix"}
        self.edited = []
        self.checked_files = 0
        self.fired = set()
        self.limitations = []
        self.blocks = 0
        self.consults = 0
        self.interventions = 0
        self.paused_seen = False
        self.gated = None
        self.gate_ran = False
        self.messages = []
        # A worker that goes idle without a message is a stall, not work: it is nudged once, then given up on.
        self.idle_since = None           # monotonic time the worker was first seen idle with no new output
        self.idle_nudges = 0
        self.supervisor_replies = []
        self.delegates = {}
        self.delegate_checks = set()
        self.started = time.monotonic()
        # the live stream, questions, the plan, failures.
        self.kinds = {}                  # part id -> "reasoning" | "text" (from the event stream)
        self.starts = {}                 # part id -> start time (ms) of a thought
        self.buffers = {}                # part id -> text streamed but not written yet
        self.drafted = set()             # reply parts whose text streamed live
        self.brain_live = {}             # brain session -> (consult id, lens, streamed counts)
        self.tool_out = {}               # running tool part id -> output length already reported
        self.todos = []
        self.plan_seen = None
        self.plan_reviews = 0
        self.asked = set()               # engine question ids already shown
        self.retry_seen = None
        self.follow = None

    # ---- life cycle ----------------------------------------------------------------------------------------------------

    async def main(self):
        control = self.control
        if not self.solo:
            control.aethyros_hook = lambda text: self.spawn("chat", "the user wrote to Aethyros", user_text=text)
            control.help_hook = self.help
        continuing = self.task.session is not None
        self.worker = self.task.session or await self.sessions.create(f"[Aethyros] {self.task.objective[:70]}")
        control.worker_session = self.worker
        self.note("duo.session", {"role": "worker", "session": self.worker, "model": self.task.model.model_dump(),
                                  "continued": continuing, "direct": self.solo, "variant": self.task.variant,
                                  "permission_mode": self.task.permission_mode,
                                  "brain_variant": None if self.solo else self.task.brain_variant,
                                  "attachments": [a.rsplit("/", 1)[-1] for a in self.task.attachments]})
        LIVE[self.worker] = self
        if (learning := LEARNING_FOR.get(self.worker)) and not self.solo:
            # The previous turn's learning runs on in its own brain session; this turn gets its own supervisor now.
            self.note("duo.learning_parallel", {"task": learning})
        if hasattr(self.sessions, "events"):
            self.follow = asyncio.create_task(self.sessions.events(self.on_event, lambda: self.closed))
        self.flusher = asyncio.create_task(self.flush_loop())
        if hasattr(self.sessions, "limit"):
            self.context_limit = await self.sessions.limit(self.task.model)
        if continuing:
            self.messages = await self.sessions.messages(self.worker)
            self.compacted.update(compactions(self.messages))
            if await self.compact_first():
                self.messages = await self.sessions.messages(self.worker)
                self.compacted.update(compactions(self.messages))
            self.track_context(self.messages)
            self.history = len(self.messages)
            self.mark_seen(self.messages)
            carried = await self.sessions.todos(self.worker) if hasattr(self.sessions, "todos") else []
            if carried := [t for t in carried if isinstance(t, dict) and t.get("content")]:
                self.todos = [{"content": str(t["content"])[:300], "status": str(t.get("status") or "pending"),
                               "priority": str(t.get("priority") or "medium"), "id": str(t.get("id") or i)}
                              for i, t in enumerate(carried)][:40]
                if any(t["status"] != "completed" for t in self.todos):
                    self.note("duo.y.todo", {"todos": self.todos, "carried": True})
        self.turn_started = self.last_progress = time.monotonic()
        if self.task.address == "aethyros":
            # The user talks to Aethyros directly; Aethyros may answer only, or also put the worker to work.
            verdict = await self.consult("chat", "the user wrote to Aethyros", user_text=self.task.objective)
            if verdict is None:
                return self.release_reply("Aethyros could not answer right now.", ["Aethyros's brain did not respond."])
            if verdict.action not in ("instruct", "note") or not continuing:
                return self.release_reply(verdict.reply)
            await self.relay()                      # the directive goes to the worker; supervise its run as usual
            reply = verdict.reply
        else:
            reply = None
            context = "\n\n".join(f"[{s.id}] {s.text}" for s in self.task.sources) if not continuing else ""
            briefing = await self.recognize(self.task.objective, trigger="message")
            await self.send(self.task.objective + (f"\n\nContext:\n{context}" if context else "")
                            + (f"\n\n[Aethyros] {briefing}" if briefing else ""), files=self.task.attachments)
            if not continuing:
                self.spawn("abstraction", "the conversation started")
        answered = None
        while True:
            if control.stopped:
                await self.abort_sessions()
                return self.release(answered, [f"Stopped by {control.stopped['by']}: {control.stopped['reason']}"])
            await self.follow_pause()
            await self.relay()
            self.messages = await self.sessions.messages(self.worker)
            self.stream(self.messages)
            self.check_slow_delegates()
            self.track_context(self.messages)
            await self.questions()
            while self.to_recognize:
                if briefing := await self.recognize(self.to_recognize.pop(0), trigger="tool"):
                    control.add_note(briefing)
            await self.permissions()
            if time.monotonic() > self.deadline - 20:
                await self.abort_sessions()
                text, _ = last_text(self.messages)
                return self.release(text or answered, ["The time limit ended the work before it finished."])
            self.budget()
            state = (await self.sessions.status(self.worker) if hasattr(self.sessions, "status")
                     else {"type": "busy" if await self.sessions.busy(self.worker) else "idle"})
            self.retrying(state)
            if control.paused or state.get("type") in ("busy", "retry"):
                self.progress()
                await asyncio.sleep(POLL)
                continue
            if {"ask", "chat"}.intersection(self.pending.values()) or control.worker_notes or (control.directive and not control.directive.get("sent")):
                # Aethyros is answering the worker (aethyros_ask), or has something for it: the turn is not over yet.
                await asyncio.sleep(POLL)
                continue
            if any(row["status"] == "running" for row in self.delegates.values()):
                await asyncio.sleep(POLL)
                continue
            text, error = last_text(self.messages)
            if error and not text:
                failure = classify_error(error, self.task.model) or {"kind": "unknown", "title": "The model call failed"}
                if failure["kind"] == "aborted" and control.stopped:
                    continue
                final = bool(answered) or "retried" in self.fired or failure["kind"] in NO_RETRY
                self.note("duo.error", {"who": "worker", **failure, "retrying": not final})
                if final:
                    return self.release(answered, [f"{failure['title']}: {failure.get('message', '')[:300]}"],
                                        failure=failure)
                self.fired.add("retried")
                await asyncio.sleep(RETRY_WAIT)
                await self.send("[Aethyros] Your last run failed at the provider. Continue.")
                continue
            if not text or text == self.gated:
                # The worker is idle but has produced nothing new. That is usually a moment between steps, but a
                # session that stays idle and silent (its model never answered, the run was dropped) used to sit here
                # until the time limit while the chat showed "Working" and nothing else. After a while it is told to
                # continue; if it still answers nothing, the turn is failed with what was seen.
                now = time.monotonic()
                self.idle_since = self.idle_since or now
                idle = now - self.idle_since
                nudged = await self.nudge_idle(idle)
                if nudged is not None:
                    return nudged
                await asyncio.sleep(POLL)
                continue
            self.idle_since = None
            answered = self.gated = text
            if not self.solo and (question := ASK.search(text)):
                # The worker asked Aethyros: answer it and let it continue.
                verdict = await self.consult("ask", f"the worker asked: {question.group(1)[:300]}")
                if verdict is not None:
                    self.apply(verdict, "ask", self.consults)
                else:
                    control.add_note("Aethyros could not answer just now; use your best judgment and continue.")
                continue
            decision = await self.finish(text)
            if decision is not None:
                if reply:
                    decision[1]["reply"] = reply
                return decision

    # ---- context ---------------------------------------------------------------------------------------------

    def track_context(self, messages):
        """How full the worker's context is, reported when it moves; and a compaction the engine made on its own."""
        for pid in compactions(messages):
            if pid not in self.compacted:
                self.compacted.add(pid)
                self.note("duo.compacted", {"by": "engine", "limit": self.context_limit})
        used = context_used(messages)
        if not used:
            return
        share = used / self.context_limit if self.context_limit else None
        if self.context_seen is None or abs(used - self.context_seen) >= max(500, (self.context_limit or 0) * 0.01):
            self.context_seen = used
            self.note("duo.context", {"used": used, "limit": self.context_limit,
                                      **({"share": round(share, 3)} if share is not None else {}),
                                      "compact_at": self.task.compact_at})

    async def compact_first(self):
        """A continued chat whose context passed the user's threshold is compacted before the new message, so the turn
        starts with room to work. Returns whether it compacted."""
        if not self.task.compact_at or not self.context_limit or not hasattr(self.sessions, "compact"):
            return False
        used = context_used(self.messages)
        if used < self.task.compact_at * self.context_limit:
            return False
        self.note("duo.compacting", {"used": used, "limit": self.context_limit, "by": "aethyros", "compact_at": self.task.compact_at})
        try:
            await self.sessions.compact(self.worker, self.task.model)
        except Exception as error:
            self.note("duo.compact_failed", {"error_type": type(error).__name__, "detail": str(error)[:200]})
            return False
        after = context_used(await self.sessions.messages(self.worker))
        self.note("duo.compacted", {"by": "aethyros", "before": used, "after": after, "limit": self.context_limit})
        self.context_seen = None
        return True

    def mark_seen(self, messages):
        """A continued session: what was already there is history, not new activity."""
        for info, part in parts(messages):
            if part.get("id"):
                self.seen[part["id"]] = "history"
                if part.get("type") == "reasoning":
                    self.streamed[part["id"]] = len(part.get("text") or "")
        text, _ = last_text(messages)
        self.gated = text or None

    closed = False

    async def close(self):
        """Interventions die with the task; investigations that can still teach pattern memory finish on their own, and
        Aethyros learns from the session (learn lens), after the answer has reached the user."""
        self.closed = True
        for waiting in self.queue:
            self.note("duo.dropped", {"lens": waiting["lens"], "priority": waiting["priority"], "reason": "the turn ended"})
        self.queue.clear()
        for job in (self.follow, getattr(self, "flusher", None)):
            if job is not None:
                job.cancel()
        self.flush()
        if LIVE.get(self.worker) is self:
            LIVE.pop(self.worker, None)
        learning = [h for h, lens in self.pending.items() if lens in ("causal", "pattern") and not h.done()]
        for handle in [h for h in self.pending if h not in learning]:
            handle.cancel()
        learn = self.worth_learning()
        if learning or learn:
            self.note("duo.learning", {"pending": True, "investigations": len(learning), "learn": learn})
            if learn and self.worker:
                LEARNING_FOR[self.worker] = self.task_id
            job = asyncio.create_task(self.drain(learning, learn))
            LEARNING.add(job)
            job.add_done_callback(LEARNING.discard)
        else:
            await self.discard_brains()

    async def drain(self, handles, learn=False):
        if self.late is not None:
            self.note = self.late        # the task is released: later trace events are learning only
        saved = []
        try:
            if handles:
                await asyncio.wait(handles, timeout=LEARN_GRACE)
            if learn:
                saved = await asyncio.wait_for(self.consolidate(), LEARN_GRACE)
        except Exception as error:       # learning is best effort; the answer is already with the user
            self.note("duo.learn_failed", {"error_type": type(error).__name__})
        finally:
            for handle in handles:
                handle.cancel()
            self.note("duo.learned", {"saved": saved})
            if LEARNING_FOR.get(self.worker) == self.task_id:
                LEARNING_FOR.pop(self.worker, None)
            await self.discard_brains()

    def worth_learning(self):
        """Learn from a turn that did real work, when the chat records memory."""
        if self.memory is None or not self.memory.record or self.control.demoted or self.control.stopped:
            return False
        text, _ = last_text(self.messages[self.history:])
        return len(self.views) >= 2 or len(text or "") >= 300

    async def consolidate(self):
        """The learn lens: X reads the finished turn and says what to keep; code checks each lesson, then saves it.
        Returns the saved memories (cards)."""
        turn = self.messages[self.history:]
        final, _ = last_text(turn)
        touched = [self.task.project] if self.task.project else []
        for text in [self.task.objective] + [v["target"] for v in self.views]:
            for anchor in K.anchors(text, limit=4):
                root = K.project_root(anchor) if anchor.startswith("/") else anchor
                if root and root not in touched and (not self.task.project or
                        K.relation(self.task.project, root) in ("same", "inside")):
                    touched.append(root)
        touched = touched[:6]
        store = self.memory.knowledge
        known_rows = await asyncio.to_thread(store.by_anchor, touched, ("knowledge",), None, 6)
        known = {row["id"]: row for row, _, _ in known_rows}
        about = " ".join([self.task.objective, (final or "")[:2000]])
        related_rows = await asyncio.to_thread(store.by_text, about, K.KINDS, tuple(known), self.worker, 6)
        related = {row["id"]: row["task_id"] for row, _, _ in related_rows if row["task_id"] != self.task_id}
        view = lambda row: {"id": row["id"], "kind": row["kind"], "subject": row["subject"], "title": row["title"],
                            "body": row["body"][:1500], "applies": row["applies"], "learned": K.card(row)["learned"]}
        digest = {"objective": self.task.objective, "session": transcript(turn), "final_answer": (final or "")[:4000],
                  "subjects_touched": touched, "known": [view(r) for r in known.values()],
                  "related": [view(r) for r, _, _ in related_rows if r["id"] in related]}
        lessons = await self.consult("learn", "the answer was released; what should Aethyros remember?", learn=digest)
        if lessons is None:
            return []
        saved = []
        episode = lessons.episode or f"Asked: {self.task.objective[:300]}. Answered: {(final or '')[:300]}"
        eid = await asyncio.to_thread(store.add, "episode", self.task.objective[:160], episode, anchors=touched,
                                      task_id=self.task_id, session=self.worker)
        saved.append({"id": eid, "kind": "episode", "title": self.task.objective[:160], "subject": ""})
        for lesson in lessons.lessons:
            if problem := K.check_lesson(lesson, set(known), related):
                self.note("duo.memory.refused", {"kind": lesson.kind, "title": lesson.title[:200], "rule": problem})
                continue
            anchors = K.subject_anchors(lesson.subject) if lesson.kind == "knowledge" or K.anchors(lesson.subject) else []
            if self.task.project:
                anchors = [a for a in anchors if K.relation(self.task.project, a) in ("same", "inside")]
                if self.task.project not in anchors:
                    anchors.append(self.task.project)
            local = next((a for a in anchors if a.startswith("/")), None)
            fp = await asyncio.to_thread(K.fingerprint, local) if lesson.kind == "knowledge" and local else None
            sources = [s for s in lesson.sources if s in related] + ([eid] if lesson.kind == "abstraction" else [])
            mid = await asyncio.to_thread(store.add, lesson.kind, lesson.title, lesson.body, subject=lesson.subject,
                                          anchors=anchors, applies=lesson.applies, evidence=lesson.evidence,
                                          sources=sources, fingerprint=fp, task_id=self.task_id, session=self.worker,
                                          confidence=lesson.confidence, replaces=lesson.replaces)
            entry = {"id": mid, "kind": lesson.kind, "title": lesson.title, "subject": lesson.subject,
                     "replaces": lesson.replaces, "sources": sources}
            saved.append(entry)
            self.note("duo.memory.saved", entry)
        self.learned = [e["id"] for e in saved]
        self.hand_to_next(saved)
        return saved

    def hand_to_next(self, saved):
        """The chat moved on while Aethyros was learning: the lessons go straight to the supervisor of the turn now
        running in the same session, as hints it can offer when they apply."""
        other = LIVE.get(self.worker)
        lessons = [e for e in saved if e["kind"] != "episode"]
        if other is None or other is self or other.solo or not lessons:
            return
        for entry in lessons:
            other.hints.append({"hint": f"Just learned from the previous message: {entry['title']}",
                                "memories": [entry["id"]], "why": "learned while this turn was running"})
        other.note("duo.memory.arrived", {"from_task": self.task_id, "memories": [e["id"] for e in lessons],
                                          "titles": [e["title"][:160] for e in lessons]})

    async def discard_brains(self):
        for session in list(self.brain_sessions):
            await self.sessions.abort(session)
            await self.sessions.delete(session)

    def details(self):
        return {"version": VERSION, "worker_session": self.worker, "tools": len(self.views), "consults": self.consults,
                "interventions": self.interventions, "blocks": self.blocks, "gated": self.gate_ran,
                "brain": self.x_model.model_dump(), "brain_demoted": self.control.demoted,
                "violations": self.control.violations,
                "patterns_saved": sum(i["status"] == "learned" for i in self.issues.values()),
                "memory_handed": self.handed, "hints": len(self.hints), "progress_checks": self.progress_checks,
                "help_requests": self.help_asked}

    def release(self, text, extra=(), failure=None):
        answer = Answer(answer=text or "The worker stopped before it produced an answer.", findings=[],
                        uncertainties=[*self.limitations, *extra][:24])
        return answer, {**self.details(), **({"failure": failure} if failure else {})}

    def release_reply(self, reply, extra=()):
        answer = Answer(answer=reply or "Aethyros had nothing to add.", findings=[], uncertainties=list(extra))
        return answer, {**self.details(), "from": "aethyros"}

    # ---- talking to the worker ---------------------------------------------------------------------------------------

    async def send(self, text, files=()):
        scope = self.project_scope()
        if self.solo:
            await self.sessions.prompt(self.worker, text, agent=SOLO_AGENT, model=self.task.model, system=scope,
                                       variant=self.task.variant, files=files)
        else:
            await self.sessions.prompt(self.worker, text, agent=WORKER_AGENT, model=self.task.model,
                                       system=WORKER + ("\n\n" + scope if scope else ""),
                                       variant=self.task.variant, files=files)

    def project_scope(self):
        if self.task.project:
            return (f"Selected project folder: {json.dumps(self.task.project)}. Use it as the root of this task. "
                    "Nearby folders share no implied context. Inspect outside the selected folder only when concrete evidence makes it relevant.")
        return None

    async def nudge_idle(self, idle):
        """The worker is idle and has said nothing new for `idle` seconds. Nudge it once with what has happened so far;
        after IDLE_GIVE_UP more silence, release the turn as failed so the chat never sits on "Working" forever.

        Returns the (answer, details) to finish with, or None to keep waiting."""
        if idle < IDLE_AFTER:
            return None
        if self.idle_nudges >= IDLE_NUDGES:
            if idle < IDLE_AFTER + IDLE_GIVE_UP:
                return None
            text, _ = last_text(self.messages)
            self.note("duo.idle_gave_up", {"seconds": int(idle), "worker_messages": len(self.messages) - self.history})
            why = "The worker went idle without answering"
            done = [f"{why}; stopped it after {int(idle)} s of silence."]
            if not text:
                # Name the common causes so the user has something to act on.
                done.append("No message reached the session: check that the worker's provider answers for this model "
                            "(the same model in a chat without a project is a quick comparison).")
            return self.release(text or None, done)
        self.idle_nudges += 1
        self.note("duo.idle_nudged", {"seconds": int(idle)})
        try:
            await self.send("[Aethyros] You have been idle without an answer. Continue the task, or say plainly why "
                            "you cannot.")
        except Exception as error:
            # The nudge itself failed: the engine is gone, so the turn cannot proceed.
            return self.release(None, [f"The worker's session could not be reached ({type(error).__name__})."])
        self.idle_since = time.monotonic()
        return None

    async def relay(self):
        """Deliver what is waiting for the worker: Aethyros notes, a new directive, the user's messages."""
        control = self.control
        lines = [f"[Aethyros] {n}" for n in control.worker_notes] + [f"[User] {m}" for m in control.user_to_worker]
        files, control.files_to_worker = control.files_to_worker, []
        control.worker_notes, control.user_to_worker = [], []
        if control.directive is not None and not control.directive.get("sent"):
            control.directive["sent"] = True
            lines.append(f"[Aethyros] DIRECTIVE: {control.directive['text']}")
        if lines and not control.paused:
            await self.send("\n\n".join(lines), files=files)
        elif lines:
            control.files_to_worker = files + control.files_to_worker
            control.worker_notes += [l.removeprefix("[Aethyros] ") for l in lines if l.startswith("[Aethyros]") and "DIRECTIVE" not in l]
            control.user_to_worker += [l.removeprefix("[User] ") for l in lines if l.startswith("[User]")]
            if control.directive:
                control.directive["sent"] = False

    async def follow_pause(self):
        control = self.control
        if control.paused and not self.paused_seen:
            self.paused_seen = True
            await self.sessions.abort(self.worker)
        await control.wait_if_paused(self.deadline)
        if self.paused_seen and not control.paused:
            self.paused_seen = False
            text = (f"[Aethyros] Resume. DIRECTIVE: {control.directive['text']}" if control.directive
                    else "[Aethyros] Resume your work where you left off.")
            if control.directive:
                control.directive["sent"] = True
            await self.send(text)

    # ---- the worker's live session ---------------------------------------------------------------------------------------

    def stream(self, messages):
        self.flush()
        for info, part in parts(messages):
            pid, kind = part.get("id"), part.get("type")
            if not pid or self.seen.get(pid) == "history":
                continue
            if kind == "reasoning" and info.get("role") == "assistant":
                text = part.get("text") or ""
                sent = self.streamed.get(pid, 0)
                times = part.get("time") or {}
                done = bool(times.get("end"))
                if len(text) > sent or (done and self.seen.get(pid) != "done"):
                    self.note("duo.y.reasoning", {"pid": pid, "delta": text[sent:], "done": done,
                                                  **({"start": times["start"]} if times.get("start") else {}),
                                                  **({"end": times["end"]} if done else {})})
                    self.streamed[pid] = len(text)
                    if done:
                        self.seen[pid] = "done"
            elif kind == "tool":
                if part.get("tool") == "task":
                    self.record_delegate(part)
                status = (part.get("state") or {}).get("status")
                if status in ("pending",):
                    continue
                if status == "running":
                    card = tool_card(part)
                    grown = len(card.get("output") or "") != self.tool_out.get(pid, -1)
                    if self.seen.get(pid) != "running" or grown:
                        # The command's output so far: the card shows it live (once a permission is granted too).
                        self.seen[pid] = "running"
                        self.tool_out[pid] = len(card.get("output") or "")
                        self.note("duo.y.tool", card)
                        if (todos := todos_of(part)) is not None:
                            self.plan(todos, pid)
                    continue
                if self.seen.get(pid) == status:
                    continue
                self.seen[pid] = status
                view = tool_view(part)
                self.views.append(view)
                self.note("duo.y.tool", {**tool_card(part), "n": len(self.views)})
                if (todos := todos_of(part)) is not None and status == "completed":
                    self.plan(todos, pid)
                self.signals(view, len(self.views))
            elif kind == "text" and info.get("role") == "assistant" and (info.get("time") or {}).get("completed"):
                if self.seen.get(pid):
                    continue
                self.seen[pid] = "done"
                text = (part.get("text") or "").strip()
                if text:
                    self.note("duo.y.text", {"pid": pid, "text": text[:6000]})
                    self.acknowledge(text)
                elif pid in self.drafted:
                    self.note("duo.y.text", {"pid": pid, "text": ""})

    # ---- the live stream ----------------------------------------------------------------------------------

    def on_event(self, event):
        """One engine event. Thoughts and replies stream here as deltas; the stored session has them only at the end."""
        kind, props = event.get("type"), event.get("properties") or {}
        if kind == "message.part.updated":
            part = props.get("part") or {}
            session, pid = part.get("sessionID"), part.get("id")
            if session == self.worker and part.get("type") == "tool" and part.get("tool") == "task" and self.seen.get(pid) != "history":
                self.record_delegate(part)
            if part.get("type") not in ("reasoning", "text") or not pid or self.seen.get(pid) == "history":
                return
            if session == self.worker or session in self.brain_live:
                self.kinds[pid] = part["type"]
                start = (part.get("time") or {}).get("start")
                if part["type"] == "reasoning" and start and pid not in self.starts:
                    self.starts[pid] = start
                    if session == self.worker and pid not in self.streamed:
                        # The thought starts now: the card appears with its real start, before any text.
                        self.streamed[pid] = 0
                        self.note("duo.y.reasoning", {"pid": pid, "delta": "", "done": False, "start": start})
        elif kind == "message.part.delta" and props.get("field") == "text":
            session, pid, delta = props.get("sessionID"), props.get("partID"), props.get("delta") or ""
            if not delta or pid not in self.kinds or self.seen.get(pid) in ("done", "history"):
                return
            if session == self.worker:
                if self.kinds[pid] == "reasoning":
                    self.streamed[pid] = self.streamed.get(pid, 0) + len(delta)
                else:
                    self.drafted.add(pid)
                self.buffers[pid] = self.buffers.get(pid, "") + delta
            elif session in self.brain_live and self.kinds[pid] == "reasoning":
                _, _, streamed = self.brain_live[session]
                streamed[pid] = streamed.get(pid, 0) + len(delta)
                self.buffers[(session, pid)] = self.buffers.get((session, pid), "") + delta

    def flush(self):
        """Writes what streamed since the last flush: one trace event per part."""
        buffers, self.buffers = self.buffers, {}
        for key, delta in buffers.items():
            if isinstance(key, tuple):
                session, pid = key
                if session in self.brain_live:
                    cid, lens, _ = self.brain_live[session]
                    self.note("duo.x.reasoning", {"consult": cid, "lens": lens, "pid": pid, "delta": delta, "done": False,
                                                  **({"start": self.starts[pid]} if pid in self.starts else {})})
            elif self.kinds.get(key) == "reasoning":
                self.note("duo.y.reasoning", {"pid": key, "delta": delta, "done": False,
                                              **({"start": self.starts[key]} if key in self.starts else {})})
            else:
                self.note("duo.y.draft", {"pid": key, "delta": delta})

    async def flush_loop(self):
        while True:
            await asyncio.sleep(FLUSH)
            if self.buffers:
                self.flush()

    def retrying(self, state):
        """The engine retries a failed provider call on its own: say so, once per attempt."""
        if state.get("type") != "retry":
            self.retry_seen = None
            return
        attempt = state.get("attempt")
        if attempt == self.retry_seen:
            return
        self.retry_seen = attempt
        failure = classify_error(str(state.get("message") or ""), self.task.model) or {}
        self.note("duo.retrying", {"who": "worker", "attempt": attempt, "next": state.get("next"),
                                   "message": str(state.get("message") or "")[:400], "kind": failure.get("kind", "unknown"),
                                   "title": failure.get("title", "The provider failed")})

    # ---- questions to the user ------------------------------------------------------------------------------

    def record_delegate(self, part):
        state = part.get("state") or {}
        data, meta = state.get("input") or {}, state.get("metadata") or {}
        previous = self.delegates.get(part.get("id"))
        child = meta.get("sessionId") or (previous or {}).get("session")
        if not child:
            return
        role = str(data.get("subagent_type") or "subagent")
        status = "running" if meta.get("background") or state.get("status") == "running" else state.get("status", "running")
        if state.get("status") == "error":
            status = "error"
        row = {"id": part["id"], "session": child, "role": role.removeprefix("aethyros-"),
               "title": str(data.get("description") or state.get("title") or "Delegated task")[:200],
               "prompt": str(data.get("prompt") or "")[:4000], "status": status,
               "started": (state.get("time") or {}).get("start") or (previous or {}).get("started") or int(time.time() * 1000)}
        if row == previous or (previous and previous["status"] in ("completed", "error") and status == "running"):
            return
        self.delegates[part["id"]] = row
        self.note("duo.delegate", row)
        if previous is None and row["prompt"]:
            self.spawn("delegate_prompt", f"the worker delegated {row['title']}", delegate=row)

    def check_slow_delegates(self):
        if self.solo or self.control.demoted:
            return
        for key, row in self.delegates.items():
            if row["status"] == "running" and key not in self.delegate_checks and time.time() - row["started"] / 1000 >= DELEGATE_CHECK_AFTER:
                self.delegate_checks.add(key)
                self.spawn("delegate_progress", f"{row['title']} is still running after ten minutes", delegate=row)

    async def abort_sessions(self):
        active = {row["session"] for row in self.delegates.values() if row["status"] == "running"}
        await asyncio.gather(*(self.sessions.abort(session) for session in {self.worker, *active}))

    async def questions(self):
        """Relays answers to the engine's question tool, and shows new questions from the worker or the brain."""
        control = self.control
        while control.ask_answers:
            rid, answers = control.ask_answers.pop(0)
            try:
                if answers is None:
                    await self.sessions.dismiss(rid)
                else:
                    await self.sessions.answer(rid, answers)
            except Exception as error:
                self.note("duo.ask_failed", {"id": rid, "error_type": type(error).__name__})
        if not hasattr(self.sessions, "questions"):
            return
        try:
            pending = await self.sessions.questions()
        except Exception:
            return
        ours = {self.worker} | set(self.brain_live) | self.brain_sessions | {row["session"] for row in self.delegates.values()}
        for request in pending or []:
            rid, session = request.get("id"), request.get("sessionID")
            if not rid or session not in ours or rid in self.asked:
                continue
            self.asked.add(rid)
            questions = [{"question": str(q.get("question") or "")[:1500], "header": str(q.get("header") or "")[:60],
                          "options": [{"label": str(o.get("label") or "")[:80], "description": str(o.get("description") or "")[:300]}
                                      for o in (q.get("options") or []) if isinstance(o, dict)][:8],
                          "multiple": bool(q.get("multiple")), "custom": q.get("custom", True) is not False}
                         for q in (request.get("questions") or []) if isinstance(q, dict)][:6]
            if questions:
                call = (request.get("tool") or {}).get("callID")
                control.open_ask(rid, "worker" if session == self.worker else "aethyros", questions, engine=True, call=call)

    def ask_user(self, verdict, lens, cid):
        """Aethyros asks the user (ask_user): the card waits while the worker keeps going; the answer reaches the
        worker, or the gate waiting on it. Returns the question's id."""
        rid = f"aethyros-{cid or self.consults}"
        self.control.open_ask(rid, "aethyros", [{
            "question": verdict.message[:1500], "header": DuoLens.get(lens, "Aethyros"),
            "options": [{"label": str(o)[:80], "description": ""} for o in verdict.options][:4],
            "multiple": False, "custom": True}], engine=False)
        return rid

    # ---- the worker's plan -----------------------------------------------------------------------------------

    def plan(self, todos, pid):
        """The worker wrote its to-do list. Aethyros reviews a new plan, or one that changed a lot."""
        if todos == self.todos and self.plan_seen is not None:
            return
        self.todos = todos
        self.note("duo.y.todo", {"pid": pid, "todos": todos})
        if self.solo or self.control.demoted or self.plan_reviews >= PLAN_REVIEWS or self.wanted("plan"):
            return
        items = {t["content"] for t in todos}
        new = len(items - (self.plan_seen or set()))
        if (self.plan_seen is None and len(items) >= 3) or (self.plan_seen is not None and new >= 2):
            self.plan_seen = items
            self.plan_reviews += 1
            self.spawn("plan", f"the worker {'wrote' if self.plan_reviews == 1 else 'changed'} its plan ({len(todos)} items)")
        elif self.plan_seen is None:
            self.plan_seen = items

    def acknowledge(self, text):
        control, head = self.control, text.lower()[:40]
        if control.directive is None or not control.directive.get("sent"):
            return
        if head.startswith("ok"):
            self.note("duo.acknowledged", {"text": text[:300]})
            control.directive = None
        elif head.startswith("objection"):
            self.note("duo.objection", {"text": text[:300]})
            control.directive = None
            self.spawn("stuck", f"the worker objected to a directive: {text[:200]}")

    def signals(self, view, n):
        self.notice_subjects(view)
        if failed(view):
            sig = signature(view)
            key = digest_of(sig)
            seen_before = key in self.issues
            issue = self.issues.setdefault(key, {"status": "open", "view": view, "n": n, "signature": sig, "count": 0,
                                                 "priority": triage(view, self.edited)})
            issue["count"] += 1
            if issue["status"] == "resolved":
                issue["status"] = "open"
            level = issue["priority"]
            if level == "skip":
                if not seen_before:
                    self.note("duo.triaged", {"signature": sig[:300], "priority": "skip", "reason": "the user declined or stopped it"})
                return
            if issue["count"] >= (LOW_REPEATS if level == "low" else 2) and f"stuck-{key}" not in self.fired:
                self.fired.add(f"stuck-{key}")
                self.spawn("stuck", f"the same failure happened {issue['count']} times: {sig[:200]}",
                           priority="normal" if level == "low" else "high")
                return
            if seen_before:
                return
            if level == "low":
                self.note("duo.triaged", {"signature": sig[:300], "priority": "low", "tool": view["tool"],
                                          "reason": "a minor failure the worker can route around; looked at only if it keeps happening"})
                return
            known = self.patterns.search(sig) if self.patterns else []
            resembles = any(failed(v) and v["tool"] == view["tool"] and v["target"] == view["target"] for v in self.views[:-1])
            issue["memory"] = known
            if known:
                self.note("duo.pattern.hit", {"signature": sig[:300], "matches": [k.get("id") for k in known][:3]})
            self.spawn("pattern" if known or resembles else "causal", f"failure at tool call {n}: {sig[:240]}", issue=key,
                       priority=level)
            return
        for issue in self.issues.values():
            if issue["status"] in ("open", "told") and issue["view"]["tool"] == view["tool"] and issue["view"]["target"] == view["target"]:
                issue.update(status="resolved", fix_n=n)
                self.note("duo.resolved", {"signature": issue["signature"][:300], "by": "worker", "at": n})
        if view["tool"] in ("edit", "write", "patch", "apply_patch", "multiedit") and view["target"] and view["target"] not in self.edited:
            self.edited.append(view["target"])
            if len(self.edited) - self.checked_files >= SYSTEMS_EVERY:
                self.checked_files = len(self.edited)
                self.spawn("systems", f"{len(self.edited)} files changed: {', '.join(self.edited[-6:])}")

    def notice_subjects(self, view):
        """A project folder the worker's tools reached, not recognized yet this turn, is checked against memory."""
        if self.memory is None or not self.memory.retrieve or self.tool_recalls >= TOOL_RECALLS:
            return
        if view["tool"] not in ("read", "list", "ls", "glob", "grep", "bash", "shell", "edit", "write"):
            return
        for anchor in K.anchors(view["target"], limit=3):
            if not anchor.startswith("/"):
                continue
            root = K.project_root(anchor)
            if not root:
                continue
            if root != self.task.project and not K.has_project_marker(root):
                continue
            if any(K.relation(seen, root) in ("same", "inside") for seen in self.recalled + self.to_recognize):
                continue
            self.to_recognize.append(root)
            self.tool_recalls += 1
            return

    def progress(self):
        """Metacognition on a clock: while the worker works without an answer, Aethyros checks now and then whether it is
        converging, and offers what its memory holds when it is not."""
        if self.control.demoted or self.solo or self.progress_checks >= PROGRESS_MAX:
            return
        now = time.monotonic()
        first = PROGRESS_HINTED if self.hints else PROGRESS_FIRST
        wait = first if self.progress_checks == 0 else PROGRESS_EVERY
        if now - self.turn_started < first or now - self.last_progress < wait:
            return
        if any(self.wanted(lens) for lens in ("progress", "stuck", "ask")):
            return
        self.progress_checks += 1
        self.last_progress = now
        self.spawn("progress", f"{int((now - self.turn_started) // 60)} min without an answer, {len(self.views)} tool calls"
                   + (f", Aethyros holds {len(self.hints)} hint(s) from memory" if self.hints else ""))

    def help(self, question, tried=""):
        """The worker called aethyros_ask (duo-v4)."""
        self.help_asked += 1
        self.note("duo.help", {"question": question[:600], "tried": tried[:600]})
        self.spawn("ask", f"the worker asked for help: {question[:300]}", question=question, tried=tried)

    def budget(self):
        spent = time.monotonic() - self.started
        limit = self.deadline - self.started
        if spent > 0.6 * limit and "budget" not in self.fired:
            self.fired.add("budget")
            self.spawn("budget", f"{int(spent)} of {int(limit)} seconds used, {len(self.views)} tool calls, no answer yet")

    async def permissions(self):
        while self.control.permission_answers:
            rid, decision = self.control.permission_answers.pop(0)
            try:
                await self.sessions.reply(rid, decision)
            except Exception as error:
                self.note("duo.permission_failed", {"id": rid, "error_type": type(error).__name__})
        try:
            pending = await self.sessions.permissions()
        except Exception:
            return
        # The same sessions questions() counts, plus a live brain session that has not yet been recorded in
        # brain_sessions. Leaving those out meant a brain request in full-access mode was never seen here, so it was
        # never auto-approved and still surfaced as a prompt to the user.
        delegates = {row["session"] for row in self.delegates.values()}
        ours = {self.worker} | set(self.brain_live) | self.brain_sessions | delegates
        for request in pending or []:
            rid, session = request.get("id"), request.get("sessionID")
            if session not in ours or rid in self.control.permissions:
                continue
            who = "worker" if session == self.worker else "subagent" if session in delegates else "aethyros"
            detail = {"id": rid, "who": who, "tool": request.get("permission") or request.get("type") or "",
                      "patterns": (request.get("patterns") or [])[:4], "title": str(request.get("title") or request.get("metadata") or "")[:300]}
            if call := (request.get("tool") or {}).get("callID"):
                detail["call"] = call            # the tool card that asks for it
            self.control.permissions[rid] = detail
            if self.control.permission_mode == "full":
                # Full access: approved at once, and shown as approved on its card.
                detail["auto"] = True
                self.note("duo.permission", detail)
                try:
                    await self.sessions.reply(rid, "once")
                    self.note("duo.permission_answered", {"id": rid, "reply": "once", "auto": True})
                except Exception as error:
                    self.note("duo.permission_failed", {"id": rid, "error_type": type(error).__name__})
                continue
            self.note("duo.permission", detail)

    # ---- Aethyros's memory of earlier sessions (duo-v4) ------------------------------------------------------

    async def recognize(self, text, trigger):
        """Code first: subjects named in the text (paths, repositories, project names) that Aethyros knows are handed to
        the worker at once, with their date and what changed on disk since; similar earlier work goes to the recall lens.
        Returns the briefing for the worker ('' when there is none)."""
        if self.memory is None or not self.memory.retrieve:
            return ""
        wanted = [a for a in K.anchors(text) if not a.startswith("/") or not K.broad_folder(a)]
        if self.task.project and self.task.project not in wanted:
            wanted.insert(0, self.task.project)
        self.recalled += [a for a in wanted if a not in self.recalled] or ([text] if trigger == "tool" else [])
        try:
            subjects = await asyncio.to_thread(self.memory.subjects, text, self.worker)
            seen = [row["id"] for row, *_ in subjects] + self.handed
            similar = [] if trigger == "tool" else await asyncio.to_thread(
                self.memory.similar, text, seen, self.worker)
        except Exception as error:       # memory is help, never a reason to fail the turn
            self.note("duo.recall", {"trigger": trigger, "anchors": wanted, "found": [], "error": type(error).__name__})
            return ""
        found = [K.card(row, change, rel, score) for row, rel, score, change in subjects]
        found += [K.card(row, None, rel, score) for row, rel, score in similar]
        if not found and trigger == "tool":
            return ""
        self.note("duo.recall", {"trigger": trigger, "anchors": wanted or ([text] if trigger == "tool" else []), "found": found})
        briefing = ""
        if subjects:
            ids = [row["id"] for row, *_ in subjects]
            parts = []
            for row, rel, score, change in subjects:
                where = {"same": "", "inside": " (what you were asked about is inside it)",
                         "contains": " (it is inside the folder you were asked about)", "name": " (named in the message)"}[rel]
                learned = row["created_at"].strftime("%d %b %Y, %H:%M") if row.get("created_at") else "earlier"
                parts.append(f"About {row['subject']}{where}, learned in an earlier session on {learned}:\n{row['body']}\n"
                             f"{K.since_line(change)}")
            briefing = ("Aethyros remembers this from earlier sessions; use it instead of investigating again, and re-check "
                        "only what it says changed or what your answer depends on.\n\n" + "\n\n".join(parts))
            self.handed += ids
            await asyncio.to_thread(self.memory.knowledge.used, ids)
            self.note("duo.stepped_in", {"consult": None, "lens": "recall", "action": "note", "memories": ids,
                                         "message": "; ".join(f"{row['title']} ({K.since_line(change).split('.')[0].lower()})"
                                                             for row, _, _, change in subjects)[:600],
                                         "reason": "Aethyros recognized a subject it learned about in an earlier session.",
                                         "evidence": [row["subject"] for row, *_ in subjects][:4], "cause": "",
                                         "handed": True})
        if similar:
            offer = [{**K.card(row, None, rel, score), "body": row["body"][:1500], "applies": row["applies"]}
                     for row, rel, score in similar]
            self.spawn("recall", f"{len(offer)} earlier memor{'y' if len(offer) == 1 else 'ies'} may concern this task",
                       memory=offer)
        return briefing

    async def memory_for(self, text):
        """What Aethyros's memory holds that bears on a moment (for the progress, stuck, ask and chat lenses)."""
        if self.memory is None or not self.memory.retrieve:
            return []
        try:
            rows = await asyncio.to_thread(self.memory.similar, text, (), self.worker, K.KINDS, 5)
        except Exception:
            return []
        return [{**K.card(row, None, rel, score), "body": row["body"][:1200], "applies": row["applies"]} for row, rel, score in rows]

    # ---- X, Aethyros's brain ---------------------------------------------------------------------------------------------

    def spawn(self, lens, reason, issue=None, user_text=None, priority=None, **extra):
        """an investigation runs now when a slot is free (urgent ones always do), else it waits in a queue by
        priority; a high-priority one takes the slot of a running low-priority one."""
        if self.control.demoted or self.solo or self.closed:
            return
        self.queued += 1
        job = {"lens": lens, "reason": reason, "issue": issue, "user_text": user_text, "extra": extra,
               "priority": priority or LENS_PRIORITY.get(lens, "normal"), "seq": self.queued}
        if lens in URGENT or self.running() < self.parallel:
            return self.start(job)
        if job["priority"] == "high":
            low = [h for h, j in self.jobs.items() if not h.done() and j["lens"] not in URGENT and RANK[j["priority"]] < RANK["high"]]
            if low:
                victim = min(low, key=lambda h: (RANK[self.jobs[h]["priority"]], -self.jobs[h]["seq"]))
                self.note("duo.dropped", {"lens": self.jobs[victim]["lens"], "priority": self.jobs[victim]["priority"],
                                          "reason": f"made room for a more important {lens} investigation"})
                self.jobs[victim]["preempted"] = True
                victim.cancel()
                return self.start(job)
        self.queue.append(job)
        if len(self.queue) > QUEUE_MAX:
            least = min(self.queue, key=lambda j: (RANK[j["priority"]], -j["seq"]))
            self.queue.remove(least)
            self.note("duo.dropped", {"lens": least["lens"], "priority": least["priority"], "reason": "too many investigations waiting"})
            if least is job:
                return
        self.note("duo.queued", {"lens": lens, "reason": reason, "priority": job["priority"], "waiting": len(self.queue),
                                 "running": self.running(), "limit": self.parallel})

    def running(self):
        """Investigations holding a slot (urgent consults do not count)."""
        return sum(1 for h, j in self.jobs.items() if not h.done() and j["lens"] not in URGENT)

    def wanted(self, lens):
        return lens in self.pending.values() or any(j["lens"] == lens for j in self.queue)

    def start(self, job):
        handle = asyncio.create_task(self.consult(job["lens"], job["reason"], job["issue"], user_text=job["user_text"],
                                                  priority=job["priority"], **job["extra"]))
        self.pending[handle] = job["lens"]
        self.jobs[handle] = job
        handle.add_done_callback(self.ended)

    def ended(self, handle):
        self.pending.pop(handle, None)
        self.jobs.pop(handle, None)
        if not self.closed:
            self.pump()

    def pump(self):
        """A slot freed: the most important waiting investigation that still matters starts."""
        while self.queue and self.running() < self.parallel:
            job = max(self.queue, key=lambda j: (RANK[j["priority"]], -j["seq"]))
            self.queue.remove(job)
            issue = self.issues.get(job["issue"]) if job["issue"] else None
            if issue is not None and issue["status"] != "open":
                self.note("duo.dropped", {"lens": job["lens"], "priority": job["priority"], "reason": "the worker already resolved it"})
                continue
            self.start(job)

    def allowance(self, lens, priority):
        """(seconds, tool calls) X may spend on this investigation, or None when it is not budgeted."""
        if lens in URGENT:
            return None
        seconds, tools = DEPTHS.get(self.depth, DEPTHS["balanced"])
        scale = SCALE.get(priority or LENS_PRIORITY.get(lens, "normal"), 1.0)
        return seconds * scale, max(2, round(tools * scale))

    def digest(self, proposed=None, issue=None, user_text=None, memory=None, question=None, tried=None):
        data = {"objective": self.task.objective, "session": transcript(self.messages),
                "files_changed": self.edited[-20:], "user_instructions_to_aethyros": self.control.user_to_aethyros[-5:],
                "open_failures": [i["signature"] for i in self.issues.values() if i["status"] in ("open", "told")]}
        if issue:
            data["failure"] = {"signature": issue["signature"], "output": issue["view"]["output"][-1500:],
                               "pattern_memory": issue.get("memory") or []}
        if proposed is not None:
            data["final_message"] = proposed[:6000]
        if user_text is not None:
            data["user_says_to_aethyros"] = user_text[:4000]
            data["earlier_supervisor_chat"] = [*self.task.supervisor_history, *self.supervisor_replies][-8:]
        if question:
            data["worker_asks"] = {"question": question[:2000], "tried": (tried or "")[:2000]}
        if memory:
            data["memory"] = memory
        if self.hints:
            data["hints_you_hold"] = self.hints[-4:]
        if self.todos:
            data["worker_plan"] = self.todos
        return data

    async def consult(self, lens, reason, issue=None, proposed=None, user_text=None, memory=None, question=None, tried=None,
                      learn=None, priority=None, delegate=None):
        """One X investigation in its own session, streamed live. Returns a validated Verdict (Lessons for the learn
        lens) or None."""
        self.consults += 1
        cid = self.consults
        background = lens in BACKGROUND or lens in ("recall", "learn")
        allowance = self.allowance(lens, priority)
        level = priority or LENS_PRIORITY.get(lens, "normal")
        self.note("duo.signal", {"consult": cid, "lens": lens, "reason": reason, "background": background,
                                 **({"priority": level, "seconds": int(allowance[0]), "tools": allowance[1]} if allowance else {})})
        record = self.issues.get(issue) if issue else None
        session = None
        streamed, seen = {}, {}
        shape = K.Lessons if lens == "learn" else Verdict
        if memory is None and lens in ("progress", "stuck", "ask", "chat"):
            tail = transcript(self.messages, 1500)[-1500:]
            memory = await self.memory_for(" ".join(filter(None, [self.task.objective, question, user_text, tail])))
        try:
            session = await self.sessions.create(f"[Aethyros] brain: {lens}", parent=self.worker)
            self.brain_sessions.add(session)
            body = learn if learn is not None else self.digest(proposed, record, user_text, memory, question, tried)
            if delegate is not None:
                body["delegation"] = {key: delegate[key] for key in ("role", "title", "prompt")}
                if lens == "delegate_progress":
                    current = self.delegates.get(delegate["id"])
                    if not current or current["status"] != "running":
                        self.note("duo.x.done", {"consult": cid, "lens": lens, "outcome": "finished"})
                        return None
                    body["delegation"]["recent_activity"] = transcript(await self.sessions.messages(delegate["session"]), 10000)
                    live = []
                    try:
                        await asyncio.wait_for(self.sessions.child_output(delegate["session"], lambda part: live.append(part["delta"]), lambda: False), 4)
                    except asyncio.TimeoutError:
                        pass
                    body["delegation"]["recent_live_output"] = "".join(live)[-4000:]
            if allowance:
                body = {**body, "attention": {
                    "priority": level, "seconds": int(allowance[0]), "tool_calls": allowance[1],
                    "rule": ("Spend effort in proportion to what this changes for the user's task. Stay inside this budget; "
                             "when a lead does not block the task, or the worker is already past it, stop early and reply "
                             "with action \"none\" or \"hold\". A short, sure answer beats a long hunt.")}}
            prompt = (json.dumps(body, ensure_ascii=False, default=str)
                      + "\n\nWhen you are done, reply with only a JSON object matching this schema:\n" + schema_hint(shape))
            self.brain_live[session] = (cid, lens, streamed)
            scope = self.project_scope()
            system = LENSES[lens][0] + ("\n\n" + scope if scope else "")
            await self.sessions.prompt(session, prompt, agent=BRAIN_AGENT, model=self.x_model, system=system,
                                       variant=self.task.brain_variant)
            began, wrapping, base = time.monotonic(), None, 0
            while True:
                messages = await self.sessions.messages(session)
                self.flush()
                self.stream_brain(cid, lens, messages, streamed, seen)
                if finished(messages[base:]) and not await self.sessions.busy(session):
                    break
                spent = time.monotonic() - began
                tools = sum(1 for status in seen.values() if status in ("completed", "error"))
                if allowance and wrapping is None and (spent > allowance[0] or tools >= allowance[1]):
                    # the budget is spent. X stops investigating and answers from what it has.
                    wrapping, base = time.monotonic(), len(messages)
                    self.note("duo.x.timeboxed", {"consult": cid, "lens": lens, "priority": level, "seconds": int(spent), "tools": tools})
                    await self.sessions.abort(session)
                    await self.sessions.prompt(session, WRAP_UP_TEXT, agent=BRAIN_AGENT, model=self.x_model,
                                               system=system, variant=self.task.brain_variant)
                elif wrapping is not None and time.monotonic() - wrapping > WRAP_UP:
                    raise Timeboxed()
                if time.monotonic() > self.deadline - 10 and lens not in ("causal", "pattern", "learn"):
                    raise TimeoutError()
                await asyncio.sleep(POLL)
            text, error = last_text(messages)
            if not text:
                if error:
                    failure = classify_error(error, self.x_model) or {}
                    self.note("duo.error", {"who": "aethyros", "consult": cid, "lens": lens, **failure, "retrying": False})
                raise RuntimeError(json.dumps(error)[:120] if error else "empty reply")
            verdict = shape.model_validate_json(extract(text, "lessons" if lens == "learn" else "action"))
        except asyncio.CancelledError:
            self.note("duo.x.done", {"consult": cid, "lens": lens, "outcome": "cancelled"})
            raise
        except Timeboxed:
            self.note("duo.x.done", {"consult": cid, "lens": lens, "outcome": "timeboxed"})
            return None
        except ValueError as error:      # not a valid verdict: counts against X
            self.control.violation(lens, f"invalid verdict: {str(error)[:120]}")
            self.note("duo.x.done", {"consult": cid, "lens": lens, "outcome": "invalid"})
            return None
        except Exception as error:       # X unavailable: the worker carries on under the rules
            self.note("duo.brain_unavailable", {"consult": cid, "lens": lens, "error_type": type(error).__name__,
                                                "detail": str(error)[:120]})
            self.note("duo.x.done", {"consult": cid, "lens": lens, "outcome": "unavailable"})
            return None
        finally:
            if session:
                self.flush()
                self.brain_live.pop(session, None)
                self.brain_sessions.discard(session)
                await self.sessions.delete(session)
        if lens == "learn":
            self.note("duo.x.done", {"consult": cid, "lens": lens, "outcome": "learned"})
            return verdict
        if problem := valid(lens, verdict):
            self.control.violation(lens, problem)
            self.note("duo.x.done", {"consult": cid, "lens": lens, "outcome": "invalid"})
            return None
        self.note("duo.intervention", {"consult": cid, "lens": lens, "background": background, **verdict.model_dump()})
        if lens == "chat":
            self.supervisor_replies.extend([f"You: {user_text}", f"Aethyros: {verdict.reply}"])
            self.supervisor_replies = self.supervisor_replies[-8:]
            self.note("duo.x.reply", {"consult": cid, "text": verdict.reply})
        self.note("duo.x.done", {"consult": cid, "lens": lens, "outcome": verdict.action})
        if verdict.action == "ask_user" and lens != "gate":
            self.ask_user(verdict, lens, cid)
        elif lens == "recall":
            self.settle_recall(verdict, cid, {row["id"] for row in (memory or [])})
        elif background:
            self.settle_background(lens, verdict, record, cid)
        elif lens in ("stuck", "budget", "chat", "progress") and proposed is None:
            self.apply(verdict, lens, cid)
        elif lens == "ask" and question is not None:
            self.apply(verdict, lens, cid)          # aethyros_ask: the answer goes to the worker (the @aethyros route applies it itself)
        return verdict

    def stream_brain(self, cid, lens, messages, streamed, seen):
        """X's thinking summary and tool calls, live, for the Aethyros panel."""
        for info, part in parts(messages):
            pid, kind = part.get("id"), part.get("type")
            if not pid or info.get("role") != "assistant":
                continue
            if kind == "reasoning":
                text = part.get("text") or ""
                done = bool((part.get("time") or {}).get("end"))
                if len(text) > streamed.get(pid, 0) or (done and seen.get(pid) != "done"):
                    times = part.get("time") or {}
                    self.note("duo.x.reasoning", {"consult": cid, "lens": lens, "pid": pid, "delta": text[streamed.get(pid, 0):], "done": done,
                                                  **({"start": times["start"]} if times.get("start") else {}),
                                                  **({"end": times["end"]} if done else {})})
                    streamed[pid] = len(text)
                    if done:
                        seen[pid] = "done"
            elif kind == "tool":
                status = (part.get("state") or {}).get("status")
                if status in ("completed", "error") and seen.get(pid) != status:
                    seen[pid] = status
                    card = tool_card(part)
                    self.note("duo.x.tool", {"consult": cid, "lens": lens, **{k: card.get(k) for k in ("tool", "kind", "title", "path", "command", "status")}})

    def settle_recall(self, verdict, cid, candidates):
        if verdict.action in ("hold", "note") and (not verdict.memories or not set(verdict.memories) <= candidates):
            self.note("duo.held", {"lens": "recall", "reason": "the check did not identify a matching memory"})
            return
        if verdict.action == "note" and (not verdict.evidence or verdict.confidence < CONFIDENT):
            self.note("duo.held", {"lens": "recall", "reason": "the check did not substantiate the connection to this task"})
            return
        if verdict.action == "hold":
            self.hints.append({"hint": verdict.message, "memories": list(verdict.memories), "why": verdict.reason})
            self.note("duo.memory.held", {"consult": cid, "message": verdict.message, "memories": list(verdict.memories),
                                          "reason": verdict.reason})
        elif verdict.action == "note":
            self.interventions += 1
            self.handed += [m for m in verdict.memories if m not in self.handed]
            self.apply(verdict, "recall", cid)
        else:
            self.note("duo.held", {"lens": "recall", "reason": verdict.reason or "the memories found do not apply"})

    def settle_background(self, lens, verdict, issue, cid=None):
        solid = verdict.action in ("note", "instruct") and verdict.message and (
            lens == "abstraction" or (verdict.evidence and verdict.confidence >= (SYSTEMS_CONFIDENT if lens == "systems" else CONFIDENT)))
        if issue is not None and issue["status"] not in ("open",):
            self.learn(issue, verdict, by="worker")
            self.note("duo.held", {"lens": lens, "reason": "the worker already resolved it"})
            return
        if not solid:
            self.note("duo.held", {"lens": lens, "reason": "not solid enough to interrupt the worker"})
            return
        if issue is not None:
            issue["status"] = "told"
            self.learn(issue, verdict, by="aethyros")
        self.interventions += 1
        self.apply(verdict, lens, cid)

    def learn(self, issue, verdict, by):
        if not self.patterns or not (verdict.cause or verdict.fix):
            return
        fix = verdict.fix
        if by == "worker" and issue.get("fix_n"):
            done = self.views[issue["fix_n"] - 1]
            fix = fix or f"The worker resolved it; the next successful {done['tool']} on {done['target'][:120]}."
        saved = self.patterns.add(issue["signature"], verdict.cause, fix, self.task.objective[:300])
        if issue["status"] == "resolved":
            issue["status"] = "learned"
        self.note("duo.pattern.saved", {"signature": issue["signature"][:300], "cause": verdict.cause[:300], "fix": fix[:300],
                                        "found_by": by, "id": saved})

    def apply(self, verdict, lens=None, cid=None):
        control = self.control
        if verdict.action in ("note", "instruct", "pause", "stop"):
            # What the user sees in the chat: Aethyros reaching the worker.
            self.note("duo.stepped_in", {"consult": cid, "lens": lens, "action": verdict.action, "message": verdict.message,
                                         "reason": verdict.reason, "evidence": list(verdict.evidence), "cause": verdict.cause,
                                         "memories": list(getattr(verdict, "memories", []) or [])})
            used = set(getattr(verdict, "memories", []) or [])
            if used and self.hints:
                self.hints = [h for h in self.hints if not used & set(h["memories"])]
        if verdict.restrict:
            control.restricted |= set(verdict.restrict)
        if verdict.action == "note":
            control.add_note(verdict.message)
        elif verdict.action == "instruct":
            control.instruct(verdict.message, "aethyros", len(self.views))
        elif verdict.action == "pause":
            control.pause(verdict.reason or "Aethyros paused the worker", "aethyros", instruction=verdict.message or None)
        elif verdict.action == "stop":
            control.stop(verdict.message or verdict.reason, "aethyros")

    # ---- finishing -------------------------------------------------------------------------------------------------------

    def review_needed(self):
        """Why the answer should not go straight to the user, or None."""
        control = self.control
        if control.directive is not None and control.directive.get("sent"):
            return "directive"
        open_issues = [i for i in self.issues.values() if i["status"] in ("open", "told")
                       and (i.get("priority") not in ("low", "skip") or f"stuck-{digest_of(i['signature'])}" in self.fired)]
        if open_issues:
            return f"{len(open_issues)} failure(s) still open"
        if any(CHECK_WORDS.search(t) for t in control.user_to_aethyros):
            return "you asked Aethyros to check"
        return None

    async def finish(self, text):
        """The worker finished a turn: release it straight to the user unless something needs Aethyros's review."""
        control = self.control
        if self.solo:
            self.note("duo.released", {"by": "worker", "reviewed": False, "direct": True})
            return self.release(text)
        why = self.review_needed()
        if why is None:
            self.note("duo.released", {"by": "worker", "reviewed": False})
            return self.release(text)
        if why == "directive":
            if "unacknowledged" in self.fired:
                control.pause("The worker finished without following a binding directive", "aethyros rules",
                              instruction=control.directive["text"])
                return None
            self.fired.add("unacknowledged")
            control.directive["sent"] = False
            return None
        if control.demoted:
            return self.release(text, [f"Released without Aethyros's review ({why}): its brain was demoted."])
        self.gate_ran = True
        verdict = await self.consult("gate", f"the worker finished; {why}", proposed=text)
        if verdict is None:
            return self.release(text, [f"Aethyros could not review this answer ({why})."])
        if verdict.action == "release":
            self.note("duo.released", {"by": "aethyros", "reviewed": True})
            return self.release(text)
        if verdict.action == "ask_user":
            rid = self.ask_user(verdict, "gate", self.consults)
            answers = await control.wait_ask(rid, self.deadline)
            reply = ", ".join(answers[0]) if answers and answers[0] else ""
            if not reply:
                return self.release(text, ["Aethyros asked you a question that went unanswered: " + verdict.message[:200]])
            await self.send(f"[User] Answer to Aethyros's question ('{verdict.message[:200]}'): {reply}")
            return None
        self.blocks += 1
        if self.blocks > MAX_BLOCKS:
            return self.release(text, ["Aethyros did not approve this answer: " + verdict.message[:300]])
        self.note("duo.stepped_in", {"consult": self.consults, "lens": "gate", "action": "block", "message": verdict.message,
                                     "reason": verdict.reason, "evidence": list(verdict.evidence), "cause": verdict.cause})
        control.instruct(verdict.message, "aethyros", len(self.views))
        return None
