"""Against a scripted engine: live thinking from the event stream, questions to the user, the worker's plan
and Aethyros's review of it, classified failures and retries, lessons handed to the next turn, reasoning levels and
attachments on the wire."""
import asyncio
import json
import time

import httpx
import pytest

from aethyros import duo2, sessions as S
from aethyros.contracts import Task
from aethyros.control import REGISTRY, Control

from test_duo2_unit import Engine, Memory, X, Y, assistant, kinds, sent, text, thinking, tool


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(duo2, "POLL", 0)
    monkeypatch.setattr(duo2, "FLUSH", 0.001)
    duo2.LIVE.clear()
    duo2.LEARNING_FOR.clear()


def run(engine, during=None, objective="Fix the failing test.", **task):
    task = Task(objective=objective, model=Y, brain=X, strategy="duo", max_dispatches=12, duration_seconds=300, **task)
    notes = []

    async def main():
        job = asyncio.create_task(duo2.run(task, "t5", sessions=engine, note=lambda k, d: notes.append((k, d)),
                                           patterns=Memory(), deadline=time.monotonic() + 60))
        if during:
            await asyncio.wait_for(during(notes), 5)
        result = await asyncio.wait_for(job, 10)
        await asyncio.sleep(0.05)
        return result
    answer, details = asyncio.run(main())
    return answer, details, notes


async def until(notes, kind, **match):
    while not any(k == kind and all(d.get(key) == value for key, value in match.items()) for k, d in notes):
        await asyncio.sleep(0.002)


class Live(Engine):
    """The scripted engine, with the event stream, run status, questions and to-do lists."""

    def __init__(self, *args, events=(), statuses=(), questions=(), **kw):
        super().__init__(*args, **kw)
        self.events_script, self.statuses, self.pending_questions = list(events), list(statuses), list(questions)
        self.answers, self.dismissed = [], []

    async def events(self, handle, stop):
        for event in self.events_script:
            if callable(event):
                event = event(self)
            handle(event)
            await asyncio.sleep(0)
        while not stop():
            await asyncio.sleep(0.005)

    async def status(self, session):
        if session == self.worker and self.statuses:
            return self.statuses.pop(0)
        return {"type": "busy" if await self.busy(session) else "idle"}

    async def questions(self):
        done = {a[0] for a in self.answers} | set(self.dismissed)
        return [q for q in self.pending_questions if q["id"] not in done]

    async def answer(self, request, answers):
        self.answers.append((request, answers))

    async def dismiss(self, request):
        self.dismissed.append(request)

    async def todos(self, session):
        return []

    def waiting(self):
        done = {a[0] for a in self.answers} | set(self.dismissed)
        return super().waiting() or any(q["id"] not in done for q in self.pending_questions)


# ---- 1 · thinking streams live, with its real duration ---------------------------------------------------------------

def test_thinking_streams_from_the_event_stream_with_its_real_start_and_end():
    worker = "s0"
    part = lambda: {"id": "r1", "type": "reasoning", "sessionID": worker, "text": "", "time": {"start": 1000}}
    events = [{"type": "message.part.updated", "properties": {"part": part()}},
              {"type": "message.part.delta", "properties": {"sessionID": worker, "partID": "r1", "field": "text", "delta": "Look "}},
              {"type": "message.part.delta", "properties": {"sessionID": worker, "partID": "r1", "field": "text", "delta": "at it."}}]
    stored = {"id": "r1", "type": "reasoning", "text": "Look at it.", "time": {"start": 1000, "end": 9000}}
    frames = [([], True)] * 6 + [([assistant(stored, text("t", "Done."))], False)]
    engine = Live(frames, {}, events=events)
    _, _, notes = run(engine, objective="Explain this.")
    thoughts = [d for k, d in notes if k == "duo.y.reasoning" and d["pid"] == "r1"]
    assert thoughts[0] == {"pid": "r1", "delta": "", "done": False, "start": 1000}     # the card appears at the real start
    assert "".join(d["delta"] for d in thoughts) == "Look at it."                          # streamed once, not twice
    assert any(not d["done"] and d["delta"] for d in thoughts)                             # text arrived before the end
    assert thoughts[-1]["done"] and thoughts[-1]["end"] == 9000 and thoughts[-1]["start"] == 1000


def test_the_reply_streams_as_a_draft_and_the_stored_text_replaces_it():
    worker = "s0"
    events = [{"type": "message.part.updated", "properties": {"part": {"id": "x1", "type": "text", "sessionID": worker, "text": ""}}},
              {"type": "message.part.delta", "properties": {"sessionID": worker, "partID": "x1", "field": "text", "delta": "The answer "}}]
    frames = [([], True)] * 5 + [([assistant(text("x1", "The answer is 42."))], False)]
    _, _, notes = run(Live(frames, {}, events=events), objective="What is it?")
    drafts = [d for k, d in notes if k == "duo.y.draft"]
    assert drafts and drafts[0] == {"pid": "x1", "delta": "The answer "}
    assert ("duo.y.text", {"pid": "x1", "text": "The answer is 42."}) in notes


# ---- 2 · a command's output while it runs, and its permission tied to its card --------------------------------------

def test_a_running_command_reports_its_output_as_it_grows_and_the_card_carries_its_call():
    running = lambda out: {"id": "b1", "type": "tool", "tool": "bash", "callID": "call_1",
                           "state": {"status": "running", "input": {"command": "make"}, "metadata": {"output": out}}}
    frames = [([assistant(running(""), done=False)], True), ([assistant(running("step 1\n"), done=False)], True),
              ([assistant(running("step 1\nstep 2\n"), done=False)], True),
              ([assistant(tool("b1", "bash", "make", "step 1\nstep 2\nok", exit=0), text("t", "Built."))], False)]
    _, _, notes = run(Live(frames, {}), objective="Build it.")
    cards = [d for k, d in notes if k == "duo.y.tool" and d["pid"] == "b1"]
    assert [c.get("output", "") for c in cards[:3]] == ["", "step 1\n", "step 1\nstep 2\n"]
    assert cards[0]["call"] == "call_1" and cards[-1]["status"] == "completed"


# ---- 3 · failures are classified; the ones a retry cannot fix end the turn at once -----------------------------------

def test_an_auth_failure_is_shown_as_such_and_not_retried():
    failed = {"info": {"role": "assistant", "time": {"completed": 1},
                       "error": {"name": "ProviderAuthError", "data": {"providerID": "p", "message": "Invalid API key"}}}, "parts": []}
    engine = Live([([failed], False)], {})
    answer, details, notes = run(engine, objective="Hi")
    errors = [d for k, d in notes if k == "duo.error"]
    assert errors[0]["kind"] == "auth" and errors[0]["retrying"] is False and errors[0]["provider"] == "p"
    assert not sent(engine, "failed at the provider")
    assert details["failure"]["kind"] == "auth"
    assert any("refused the API key" in u for u in answer.uncertainties)


def test_a_rate_limit_is_retried_once_and_the_engine_retries_are_reported_once_per_attempt(monkeypatch):
    monkeypatch.setattr(duo2, "RETRY_WAIT", 0)
    failed = {"info": {"role": "assistant", "time": {"completed": 1},
                       "error": {"name": "APIError", "data": {"message": "Rate limit exceeded", "statusCode": 429, "isRetryable": True}}},
              "parts": []}
    statuses = [{"type": "retry", "attempt": 1, "message": "429 Too Many Requests", "next": 5}] * 3 + \
               [{"type": "retry", "attempt": 2, "message": "429 Too Many Requests", "next": 9}]
    frames = [([], True)] * 4 + [([failed], False), ([assistant(text("t", "Recovered."))], False)]
    engine = Live(frames, {}, statuses=statuses)
    answer, _, notes = run(engine, objective="Hi")
    retries = [d for k, d in notes if k == "duo.retrying"]
    assert [r["attempt"] for r in retries] == [1, 2] and retries[0]["kind"] == "rate_limit"
    errors = [d for k, d in notes if k == "duo.error"]
    assert errors[0]["kind"] == "rate_limit" and errors[0]["retrying"] is True
    assert sent(engine, "failed at the provider")


# ---- 9 · questions: the worker's (engine question tool) and Aethyros's ------------------------------------------------

def test_the_workers_question_is_shown_and_the_answer_goes_back_through_the_engine():
    question = {"id": "que_1", "sessionID": "s0", "tool": {"messageID": "m", "callID": "call_q"},
                "questions": [{"question": "Which database?", "header": "Database", "multiple": False,
                               "options": [{"label": "Postgres", "description": "The production one"},
                                           {"label": "SQLite", "description": "Local file"}]}]}
    frames = [([], True), ([assistant(text("t", "Using Postgres."))], False)]
    engine = Live(frames, {}, questions=[question])

    async def answer(notes):
        await until(notes, "duo.ask", id="que_1")
        assert REGISTRY["t5"].answer_ask("que_1", [["Postgres"]])
    _, _, notes = run(engine, during=answer, objective="Set up the database.")
    ask = next(d for k, d in notes if k == "duo.ask")
    assert ask["who"] == "worker" and ask["call"] == "call_q"
    assert ask["questions"][0]["options"][0] == {"label": "Postgres", "description": "The production one"}
    assert ask["questions"][0]["custom"] is True
    assert engine.answers == [("que_1", [["Postgres"]])]
    assert ("duo.ask_answered", {"id": "que_1", "who": "worker", "answers": [["Postgres"]], "dismissed": False}) in notes


def test_a_dismissed_question_is_rejected_in_the_engine():
    question = {"id": "que_2", "sessionID": "s0", "questions": [{"question": "Go on?", "header": "", "options": []}]}
    engine = Live([([], True), ([assistant(text("t", "Ok."))], False)], {}, questions=[question])

    async def dismiss(notes):
        await until(notes, "duo.ask", id="que_2")
        REGISTRY["t5"].answer_ask("que_2", None)
    run(engine, during=dismiss, objective="Do it.")
    assert engine.dismissed == ["que_2"]


def test_aethyros_asks_the_user_from_the_stuck_lens_and_the_answer_reaches_the_worker():
    fail = lambda pid: tool(pid, "bash", "pytest", "FAILED test_db.py::test_connect - error: no database", exit=1)
    frames = [([assistant(fail("a"), done=False)], True), ([assistant(fail("a"), fail("b"), done=False)], True)] + \
             [([assistant(fail("a"), fail("b"), done=False)], True)] * 30 + \
             [([assistant(fail("a"), fail("b"), text("t", "Done."))], False)]
    verdicts = {"stuck": {"action": "ask_user", "message": "Test against staging or a local database?",
                          "options": ["Staging", "Local"], "reason": "both are possible"}}
    engine = Live(frames, verdicts)

    async def answer(notes):
        await until(notes, "duo.ask", who="aethyros")
        rid = next(d["id"] for k, d in notes if k == "duo.ask")
        assert REGISTRY["t5"].answer_ask(rid, [["Local"]])
    _, _, notes = run(engine, during=answer)
    ask = next(d for k, d in notes if k == "duo.ask")
    assert ask["questions"][0]["header"] == "Loop check" and [o["label"] for o in ask["questions"][0]["options"]] == ["Staging", "Local"]
    assert sent(engine, "Answer to Aethyros's question") and "Local" in sent(engine, "Answer to Aethyros's question")[0]


# ---- 10/11 · the worker's plan, and Aethyros reviewing it --------------------------------------------------------------

def plan_call(pid, items):
    return {"id": pid, "type": "tool", "tool": "todowrite",
            "state": {"status": "completed", "input": {"todos": [{"content": c, "status": s, "id": str(i)} for i, (c, s) in enumerate(items)]},
                      "output": ""}}


def test_a_new_plan_is_shown_and_reviewed_and_a_solid_correction_reaches_the_worker():
    items = [("Read the failing test", "completed"), ("Fix the parser", "in_progress"), ("Update the docs", "pending")]
    frames = [([assistant(plan_call("p1", items), done=False)], True)] + [([assistant(plan_call("p1", items), done=False)], True)] * 12 + \
             [([assistant(plan_call("p1", items), text("t", "Fixed."))], False)]
    verdicts = {"plan": {"action": "note", "message": "Add 'run the full test suite' after fixing the parser.",
                         "evidence": ["tests/test_parser.py imports the tokenizer too"], "confidence": 0.9, "reason": "missing step"}}
    engine = Live(frames, verdicts)
    _, _, notes = run(engine)
    todo = next(d for k, d in notes if k == "duo.y.todo")
    assert [t["content"] for t in todo["todos"]] == [c for c, _ in items] and todo["todos"][1]["status"] == "in_progress"
    plan = next(p for p in engine.prompts if p.get("agent") == S.BRAIN_AGENT and p["system"] == duo2.LENSES["plan"][0])
    assert json.loads(plan["text"].split("\n\nWhen you are done")[0])["worker_plan"][0]["content"] == "Read the failing test"
    assert any(k == "duo.stepped_in" and d["lens"] == "plan" for k, d in notes)
    assert sent(engine, "run the full test suite")


def test_a_short_plan_is_not_reviewed_and_a_small_change_is_not_reviewed_again():
    rt = duo2.Runtime(Task(objective="x", model=Y, brain=X, strategy="duo"), Control(lambda *a: None), Engine([], {}),
                      lambda *a: None, None, time.monotonic() + 60)
    spawned = []
    rt.spawn = lambda lens, reason, **kw: spawned.append(lens)
    rt.plan([{"content": "a", "status": "pending"}, {"content": "b", "status": "pending"}], "p")
    assert spawned == []
    rt.plan([{"content": c, "status": "pending"} for c in "abc"], "p")
    assert spawned == []                                   # the first plan seen was short; one new item is a small change
    rt.plan([{"content": c, "status": "pending"} for c in "abcde"], "p")
    assert spawned == ["plan"]


# ---- 4 · learning on while the next turn runs -----------------------------------------------------------------------

def test_lessons_learned_after_a_turn_reach_the_supervisor_of_the_turn_running_now():
    notes_old, notes_new = [], []
    task = Task(objective="x", model=Y, brain=X, strategy="duo")
    old = duo2.Runtime(task, Control(lambda *a: None), Engine([], {}), lambda k, d: notes_old.append((k, d)), None, time.monotonic() + 60, task_id="t-old")
    new = duo2.Runtime(task, Control(lambda *a: None), Engine([], {}), lambda k, d: notes_new.append((k, d)), None, time.monotonic() + 60, task_id="t-new")
    old.worker = new.worker = "w"
    duo2.LIVE["w"] = new
    old.hand_to_next([{"id": 4, "kind": "episode", "title": "e"}, {"id": 5, "kind": "knowledge", "title": "The parser lives in src/p.py"}])
    assert new.hints == [{"hint": "Just learned from the previous message: The parser lives in src/p.py", "memories": [5],
                          "why": "learned while this turn was running"}]
    assert notes_new == [("duo.memory.arrived", {"from_task": "t-old", "memories": [5], "titles": ["The parser lives in src/p.py"]})]


def test_a_turn_started_while_the_previous_one_learns_says_so():
    duo2.LEARNING_FOR["s9"] = "t-before"
    frames = [([], False), ([assistant(text("t", "Hi."))], False)]
    _, _, notes = run(Live(frames, {}, worker="s9"), objective="Continue.", session="s9")
    assert ("duo.learning_parallel", {"task": "t-before"}) in notes


# ---- 5 · reasoning levels and attachments ------------------------------------------------------------------------------

def test_reasoning_levels_and_attachments_are_duo_only_and_never_for_direct_brains():
    Task(objective="x", model=Y, brain=X, strategy="duo", variant="high", brain_variant="low", attachments=["/tmp/a.png"])
    with pytest.raises(ValueError):
        Task(objective="x", model=Y, strategy="fixed", variant="high")
    with pytest.raises(ValueError):
        Task(objective="x", model=Y, strategy="duo", supervision="direct", brain_variant="low")
    with pytest.raises(ValueError):
        Task(objective="x", model=Y, strategy="duo", attachments=["relative.txt"])


def test_the_worker_and_the_brain_are_prompted_with_their_own_reasoning_level_and_the_first_message_carries_the_files():
    seen = []

    class Recording(Live):
        async def prompt(self, session, value, *, agent, model, system=None, variant=None, files=()):
            seen.append((agent, variant, tuple(files)))
            await super().prompt(session, value, agent=agent, model=model, system=system)
    frames = [([], True)] * 3 + [([assistant(text("t", "Done."))], False)]
    run(Recording(frames, {}), objective="Look at this.", variant="high", brain_variant="max", attachments=["/tmp/shot.png"])
    worker = [s for s in seen if s[0] == S.WORKER_AGENT]
    assert worker[0] == (S.WORKER_AGENT, "high", ("/tmp/shot.png",))
    assert all(v == "max" for a, v, _ in seen if a == S.BRAIN_AGENT)


def test_the_engine_gets_the_variant_and_file_parts_and_the_event_stream_is_parsed():
    bodies = []

    def handler(request):
        if request.url.path == "/event":
            lines = [b'data: {"type":"server.connected","properties":{}}\n\n',
                     b'data: {"type":"message.part.delta","properties":{"partID":"r","field":"text","delta":"hi"}}\n\n']
            return httpx.Response(200, content=b"".join(lines), headers={"content-type": "text/event-stream"})
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={})
    client = httpx.AsyncClient(base_url="http://engine", transport=httpx.MockTransport(handler))
    sessions = S.Sessions(client)
    got = []

    async def main():
        await sessions.prompt("s", "look", agent="a", model=Task(objective="x", model=Y).model, variant="high", files=["/tmp/a b.png"])
        stop = asyncio.Event()

        def handle(event):
            got.append(event["type"])
            if len(got) == 2:
                stop.set()
        await asyncio.wait_for(sessions.events(handle, stop.is_set), 2)
    asyncio.run(main())
    assert bodies[0]["variant"] == "high"
    assert bodies[0]["parts"][1] == {"type": "file", "mime": "image/png", "url": "file:///tmp/a%20b.png", "filename": "a b.png"}
    assert got == ["server.connected", "message.part.delta"]


def test_failures_are_classified_by_kind():
    c = S.classify_error
    assert c({"name": "APIError", "data": {"message": "You exceeded your current quota", "statusCode": 429}})["kind"] == "quota"
    assert c({"name": "APIError", "data": {"message": "Service overloaded", "statusCode": 503}})["kind"] == "overloaded"
    assert c({"name": "APIError", "data": {"message": "This model's maximum context length is 8192 tokens"}})["kind"] == "context"
    assert c({"name": "UnknownError", "data": {"message": "fetch failed: ECONNREFUSED"}})["kind"] == "network"
    assert c({"name": "MessageOutputLengthError", "data": {}})["kind"] == "output_length"
    assert c({"name": "APIError", "data": {"message": "model 'x' not found", "statusCode": 404}})["kind"] == "model"
    assert c(None) is None


def test_a_permission_request_names_the_call_it_belongs_to():
    request = {"id": "per_1", "sessionID": "s0", "permission": "bash", "patterns": ["ls"], "tool": {"messageID": "m", "callID": "call_7"}}
    frames = [([], True), ([assistant(text("t", "Ok."))], False)]
    engine = Live(frames, {}, permissions=[request])

    async def allow(notes):
        await until(notes, "duo.permission", id="per_1")
        REGISTRY["t5"].answer_permission("per_1", "once")
    _, _, notes = run(engine, during=allow, objective="List it.")
    assert next(d for k, d in notes if k == "duo.permission")["call"] == "call_7"


def test_a_project_folder_whose_state_was_abandoned_recovers_its_agents():
    """A project folder's engine state loads on first contact. On a cold machine the load outlasts the request timeout
    and the engine answers 499 until that folder's instance is dropped; that used to read as "no agents", and every
    project chat then failed with "could not open this project" while the same model worked in a no-project chat."""
    import httpx
    calls = []
    agents = [{"name": name} for name in (S.WORKER_AGENT, S.BRAIN_AGENT, S.SOLO_AGENT)]

    def handler(request):
        calls.append((request.method, request.url.path))
        if request.url.path == "/instance/dispose":
            return httpx.Response(200, json=True)
        status = 499 if calls.count(("GET", "/agent")) == 1 else 200
        return httpx.Response(status, json=agents if status == 200 else {"message": "client closed request"})

    async def main():
        sessions = S.Sessions(httpx.AsyncClient(base_url="http://engine", transport=httpx.MockTransport(handler)))
        assert await sessions.available() is True
        return sessions
    asyncio.run(main())
    assert ("POST", "/instance/dispose") in calls


def test_a_project_folder_without_the_agents_is_not_an_engine_failure():
    """An older app build answers /agent but without Aethyros's agents: that is a configuration gap the plain path
    handles, not a reason to fail the turn."""
    import httpx

    def handler(request):
        return httpx.Response(200, json=[{"name": "coder"}])

    async def main():
        sessions = S.Sessions(httpx.AsyncClient(base_url="http://engine", transport=httpx.MockTransport(handler)))
        with pytest.raises(S.AgentsNotConfigured):
            await sessions.available()
    asyncio.run(main())


def test_an_unreachable_project_engine_names_its_reason():
    """A dead engine raises a typed error with the status, so the chat says why rather than blaming the folder."""
    import httpx

    def handler(request):
        return httpx.Response(502, json={"message": "bad gateway"})

    async def main():
        sessions = S.Sessions(httpx.AsyncClient(base_url="http://engine", transport=httpx.MockTransport(handler)))
        with pytest.raises(S.EngineUnavailable, match="502"):
            await sessions.available()
    asyncio.run(main())
