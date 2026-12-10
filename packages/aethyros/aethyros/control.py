"""Runtime control of a duo task: the user and X steer Y through this state, which Y's loop obeys before
every step. Authority: the user > Aethyros rules (code) > X > Y. Nothing here depends on Y's cooperation.

One `Control` per running duo task, kept in-process (the service runs a task in one event loop).
"""
import asyncio
import time

PAUSE_TIMEOUT = 120      # a pause waits this long for the user, then resumes as instructed
QUESTION_TIMEOUT = 180   # a question to the user waits this long, then the task continues without an answer
MAX_VIOLATIONS = 2       # invalid X actions before X is demoted to observer


class Control:
    def __init__(self, note):
        self.note = note
        self.paused = False
        self.pause_reason = None
        self.resumed = asyncio.Event()
        self.resumed.set()
        self.stopped = None               # reason, when the task must stop
        self.directive = None             # {"text", "by", "step"}: binding on Y until acknowledged
        self.worker_notes = []            # Aethyros notes for Y's next step
        self.user_to_worker = []          # user messages for Y's next step
        self.files_to_worker = []         # files sent with those messages
        self.permission_mode = "ask"      # "full": every permission request is approved
        self.user_to_aethyros = []          # standing user instructions for X
        self.restricted = set()           # actions Y may not use
        self.question = None              # {"text", "options"} while waiting for the user
        self.answer = None
        self.answered = asyncio.Event()
        self.violations = 0
        self.demoted = False
        self.aethyros_hook = None           # set by the worker loop: wakes X's 'user' lens
        self.help_hook = None             # duo-v4: set by the worker loop; the worker asked for help (aethyros_ask tool)
        self.worker_session = None        # duo-v4: the worker's engine session, to route the worker's own tool calls
        self.permissions = {}             # duo-v2: tool permission requests shown to the user, by id
        self.permission_answers = []      # (id, once | always | reject), relayed to the engine by the runtime
        # Questions to the user: the worker's (the engine's question tool) and Aethyros's, one card each.
        self.asks = {}                    # id -> {"who", "questions", "engine"}
        self.ask_answers = []             # (id, answers | None for dismissed): engine questions, relayed by the runtime
        self.ask_results = {}             # id -> answers | None: Aethyros's questions
        self.ask_events = {}              # id -> asyncio.Event, set when Aethyros's question is answered or dismissed

    # ---- set by X or the user ---------------------------------------------------------------------------------------

    def instruct(self, text, by, step):
        # The same directive issued again stays the same directive: the worker's pending acknowledgement still counts.
        if self.directive is not None and self.directive["text"] == text:
            return
        self.directive = {"text": text, "by": by, "step": step}

    def add_note(self, text):
        self.worker_notes.append(text)

    def pause(self, reason, by, instruction=None, step=None):
        if instruction:
            self.instruct(instruction, by, step)
        self.paused, self.pause_reason = True, reason
        self.resumed.clear()
        self.note("duo.paused", {"by": by, "reason": reason, "instruction": instruction, "timeout_seconds": PAUSE_TIMEOUT})

    def resume(self, by, how="as_instructed", text=None):
        if how == "overruled":
            self.directive = None
        elif how == "edited" and text:
            self.directive = {"text": text, "by": "user", "step": self.directive["step"] if self.directive else None}
        self.paused, self.pause_reason = False, None
        self.resumed.set()
        self.note("duo.resumed", {"by": by, "how": how, **({"instruction": text} if how == "edited" else {})})

    def stop(self, reason, by):
        self.stopped = {"reason": reason, "by": by}
        self.paused = False
        self.resumed.set()
        self.answered.set()
        for event in self.ask_events.values():
            event.set()

    def ask(self, text, options):
        self.question, self.answer = {"text": text, "options": options}, None
        self.answered.clear()
        self.note("duo.question", {"text": text, "options": options, "timeout_seconds": QUESTION_TIMEOUT})

    def reply(self, text):
        self.answer = text
        self.question = None
        self.answered.set()
        self.note("duo.answered", {"text": text})

    def open_ask(self, rid, who, questions, engine, call=None):
        """A question for the user. questions: [{"question", "header", "options": [{"label", "description"}], "multiple",
        "custom"}]. Engine questions are answered through the engine; Aethyros's wake whoever waits on them."""
        if rid in self.asks:
            return
        self.asks[rid] = {"who": who, "questions": questions, "engine": engine}
        if not engine:
            self.ask_events[rid] = asyncio.Event()
        self.note("duo.ask", {"id": rid, "who": who, "questions": questions, **({"call": call} if call else {})})

    def answer_ask(self, rid, answers):
        """answers: one list of chosen labels or typed text per question; None dismisses the question."""
        ask = self.asks.pop(rid, None)
        if ask is None:
            return False
        if answers is not None:
            answers = [[str(a)[:2000] for a in (row or [])][:12] for row in answers][:len(ask["questions"])]
        self.note("duo.ask_answered", {"id": rid, "who": ask["who"], "answers": answers, "dismissed": answers is None})
        if ask["engine"]:
            self.ask_answers.append((rid, answers))
            return True
        self.ask_results[rid] = answers
        event = self.ask_events.pop(rid, None)
        waited = event is not None and getattr(event, "waiting", False)
        if event is not None:
            event.set()
        if answers and not waited:
            # Nobody waits on it: the answer goes to the worker (and Aethyros reads it in the session).
            text = "; ".join(f"{q['question'][:160]} -> {', '.join(a) or '(no answer)'}"
                             for q, a in zip(ask["questions"], answers))
            self.user_to_worker.append(f"Answer to Aethyros's question: {text}")
            self.user_to_aethyros.append(f"I answered your question: {text}")
        return True

    async def wait_ask(self, rid, deadline):
        """Waits for the user's answer to one of Aethyros's questions; None when dismissed or out of time."""
        event = self.ask_events.get(rid)
        if event is None:
            return self.ask_results.pop(rid, None)
        event.waiting = True
        try:
            await asyncio.wait_for(event.wait(), max(0.1, min(QUESTION_TIMEOUT, deadline - time.monotonic())))
        except asyncio.TimeoutError:
            if self.asks.pop(rid, None) is not None:
                self.ask_events.pop(rid, None)
                self.note("duo.ask_answered", {"id": rid, "who": "aethyros", "answers": None, "dismissed": True, "timeout": True})
        return self.ask_results.pop(rid, None)

    def violation(self, lens, rule):
        self.violations += 1
        self.note("duo.violation", {"lens": lens, "rule": rule, "count": self.violations})
        if self.violations >= MAX_VIOLATIONS and not self.demoted:
            self.demoted = True
            self.note("duo.demoted", {"reason": "X issued invalid actions; it observes only for the rest of this task"})

    def answer_permission(self, request, decision):
        if request not in self.permissions:
            return False
        self.permissions.pop(request)
        self.permission_answers.append((request, decision))
        self.note("duo.permission_answered", {"id": request, "reply": decision})
        return True

    def message(self, text, to, files=()):
        """A user message during the task: to the worker (read at its next step) or to Aethyros (wakes X now). Files go to
        the worker with it."""
        self.note("duo.user_message", {"to": to, "text": text, **({"attachments": [f.rsplit("/", 1)[-1] for f in files]} if files else {})})
        if files:
            self.files_to_worker += list(files)
        if to == "aethyros":
            self.user_to_aethyros.append(text)
            if self.aethyros_hook and not self.demoted:
                self.aethyros_hook(text)
        else:
            self.user_to_worker.append(text)

    def help(self, question, tried=""):
        """The worker asked Aethyros for help through the aethyros_ask MCP tool (duo-v4). The answer reaches it as a
        [Aethyros] message; the task is not released while Aethyros is answering."""
        if self.help_hook is None or self.demoted:
            return False
        self.help_hook(question, tried)
        return True

    # ---- read by Y's loop ---------------------------------------------------------------------------------------------

    async def wait_if_paused(self, deadline):
        if self.resumed.is_set():
            return
        try:
            await asyncio.wait_for(self.resumed.wait(), max(0.1, min(PAUSE_TIMEOUT, deadline - time.monotonic())))
        except asyncio.TimeoutError:
            self.resume("aethyros", "timeout")

    async def wait_for_answer(self, deadline):
        try:
            await asyncio.wait_for(self.answered.wait(), max(0.1, min(QUESTION_TIMEOUT, deadline - time.monotonic())))
        except asyncio.TimeoutError:
            self.question = None
            self.note("duo.unanswered", {})
        return self.answer

    def inbox(self):
        """What Y reads before a step; notes and user messages are delivered once."""
        notes, messages = self.worker_notes, self.user_to_worker
        self.worker_notes, self.user_to_worker = [], []
        return {"aethyros_notes": notes, "aethyros_directive": self.directive["text"] if self.directive else None,
                "user_messages": messages, "unavailable_actions": sorted(self.restricted)}


REGISTRY: dict[str, Control] = {}
