"""duo-v3 against a scripted engine (MOCK sessions): the worker's transcript advances one frame per
read, and Aethyros's brain sessions answer each lens with a scripted verdict, optionally only after some frames (to race)."""
import asyncio
import json
import time

import pytest

from aethyros import duo2, sessions as S
from aethyros.contracts import Task
from aethyros.control import REGISTRY, Control

Y = {"providerID": "p", "modelID": "worker"}
X = {"providerID": "p", "modelID": "brain"}


def tool(pid, name, target, output="", status="completed", exit=None, extra=None):
    key = "command" if name == "bash" else "filePath"
    state = {"status": status, "input": {key: target, **(extra or {})}, "output": output}
    if exit is not None:
        state["metadata"] = {"exit": exit}
    return {"id": pid, "type": "tool", "tool": name, "state": state}


def text(pid, value):
    return {"id": pid, "type": "text", "text": value}


def thinking(pid, value, done=True):
    return {"id": pid, "type": "reasoning", "text": value, "time": {"start": 1, **({"end": 2} if done else {})}}


def assistant(*parts, done=True):
    return {"info": {"role": "assistant", **({"time": {"completed": 1}} if done else {})}, "parts": list(parts)}


class Engine:
    def __init__(self, frames, verdicts, delays=None, permissions=None, worker=None):
        self.frames, self.verdicts, self.delays = frames, verdicts, delays or {}
        self.i, self.prompts, self.brains, self.created = 0, [], {}, []
        self.pending_permissions, self.replies = list(permissions or []), []
        self.worker = worker

    async def available(self):
        return True

    async def create(self, title, parent=None):
        sid = f"s{len(self.created)}"
        self.created.append((sid, title))
        if self.worker is None:
            self.worker = sid
        return sid

    async def prompt(self, session, value, *, agent, model, system=None, variant=None, files=()):
        self.prompts.append({"session": session, "text": value, "agent": agent, "model": model.modelID, "system": system})
        if agent == S.BRAIN_AGENT:
            lens = next(name for name, (prompt, _) in duo2.LENSES.items() if prompt == system)
            self.brains[session] = {"lens": lens, "ready": self.i + self.delays.get(lens, 0), "digest": value}

    def frame(self):
        return self.frames[min(self.i, len(self.frames) - 1)]

    def waiting(self):
        return any(p["id"] not in {r[0] for r in self.replies} for p in self.pending_permissions)

    async def messages(self, session):
        if session == self.worker:
            messages = self.frame()[0]
            if not self.waiting():
                self.i += 1
            return messages
        brain = self.brains.get(session)
        if brain is None or self.i < brain["ready"]:
            return []
        if "value" not in brain:
            verdict = self.verdicts.get(brain["lens"], {"action": "none"})
            verdicts = verdict if isinstance(verdict, list) else [verdict]
            brain["value"] = verdicts.pop(0) if len(verdicts) > 1 else verdicts[0]
        return [assistant(thinking("x-think", "Reading the session."), text("v", "Verdict: " + json.dumps(brain["value"])))]

    async def busy(self, session):
        if session == self.worker:
            return self.frame()[1] or self.waiting()
        brain = self.brains.get(session)
        return brain is not None and self.i < brain["ready"]

    async def abort(self, session):
        self.prompts.append({"session": session, "text": "<abort>"})

    async def delete(self, session):
        pass

    async def permissions(self):
        return [p for p in self.pending_permissions if p["id"] not in {r[0] for r in self.replies}]

    async def reply(self, request, decision):
        self.replies.append((request, decision))


class Memory:
    def __init__(self, known=()):
        self.known, self.added = list(known), []

    def search(self, value, limit=3):
        return [k for k in self.known if k["signature"] in value][:limit]

    def add(self, signature, cause, fix, objective=""):
        self.added.append({"signature": signature, "cause": cause, "fix": fix})
        return len(self.added)


def run(engine, memory=None, during=None, objective="Fix the failing test.", session=None, address="worker", duration=300,
        permission_mode="ask"):
    task = Task(objective=objective, model=Y, brain=X, strategy="duo", max_dispatches=12, duration_seconds=duration,
                session=session, address=address, permission_mode=permission_mode)
    notes = []

    async def main():
        job = asyncio.create_task(duo2.run(task, "t2", sessions=engine, note=lambda k, d: notes.append((k, d)),
                                           patterns=memory or Memory(), deadline=time.monotonic() + 60))
        if during:
            await asyncio.wait_for(during(notes), 5)
        result = await asyncio.wait_for(job, 10)
        await asyncio.sleep(0.05)       # let investigations that outlive the task (learning) finish
        return result
    answer, details = asyncio.run(main())
    return answer, details, notes


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(duo2, "POLL", 0)
    # The stall watchdog counts real seconds; shrink it so a silent worker is nudged and given up on inside the test.
    monkeypatch.setattr(duo2, "IDLE_AFTER", 0.01)
    monkeypatch.setattr(duo2, "IDLE_GIVE_UP", 0.01)


def sent(engine, needle):
    return [p["text"] for p in engine.prompts if p["session"] == engine.worker and needle in p["text"]]


def kinds(notes):
    return [k for k, _ in notes]


DONE = assistant(text("t-final", "All tests pass now."))
FAILURE = tool("p1", "bash", "pytest -q", "FAILED tests/test_a.py::test_x - AssertionError: 2 != 3", exit=1)
PASSING = tool("p3", "bash", "pytest -q", "3 passed", exit=0)


def test_an_answer_goes_straight_to_the_user_when_nothing_needs_review():
    engine = Engine([([], True), ([DONE], False)], {"abstraction": {"action": "note", "message": "A regression hunt."}})
    answer, details, notes = run(engine)
    first = engine.prompts[0]
    assert first["agent"] == S.WORKER_AGENT and "team" in first["system"] and "@aethyros" in first["system"]
    assert answer.answer == "All tests pass now." and details["gated"] is False
    assert ("duo.released", {"by": "worker", "reviewed": False}) in notes
    assert not [p for p in engine.prompts if p["agent"] == S.BRAIN_AGENT and "gate" in (p["system"] or "")[:0]]
    assert "aethyros_gate" not in str(engine.brains)


def test_aethyros_reads_the_whole_session_including_thinking():
    first = assistant(thinking("r1", "I should check the fixture."), FAILURE)
    frames = [([first], True)] * 3 + [([first, DONE], False)]
    engine = Engine(frames, {"gate": {"action": "release"}})
    run(engine)
    digests = [b["digest"] for b in engine.brains.values() if b["lens"] in ("causal", "gate")]
    assert digests and all("[worker thinking] I should check the fixture." in d for d in digests)


def test_aethyros_finds_the_root_cause_first_and_tells_the_worker():
    acked = assistant(text("t-ack", "ok: disabled the fixture cache; all tests pass now."))
    frames = [([assistant(FAILURE)], True)] * 4 + [([assistant(FAILURE), acked], False)]
    finding = {"action": "instruct", "message": "The fixture returns 2 because conftest.py:12 caches it.",
               "evidence": ["conftest.py:12 cache=True"], "confidence": 0.9, "cause": "cached fixture", "fix": "disable the cache"}
    memory = Memory()
    engine = Engine(frames, {"causal": finding, "gate": {"action": "release"}})
    answer, details, notes = run(engine, memory)
    assert sent(engine, "DIRECTIVE: The fixture returns 2") and "duo.acknowledged" in kinds(notes)
    assert memory.added and memory.added[0]["cause"] == "cached fixture"
    assert details["gated"] is True                 # the failure was never seen passing: Aethyros reviewed the answer


def test_worker_fixes_it_first_so_aethyros_stays_silent_learns_and_does_not_gate():
    frames = [([assistant(FAILURE)], True), ([assistant(FAILURE, PASSING)], True), ([assistant(FAILURE, PASSING)], True),
              ([assistant(FAILURE, PASSING)], True), ([assistant(FAILURE, PASSING), DONE], False)]
    finding = {"action": "instruct", "message": "Cause: cached fixture.", "evidence": ["conftest.py:12"], "confidence": 0.9,
               "cause": "cached fixture", "fix": ""}
    memory = Memory()
    engine = Engine(frames, {"causal": finding}, delays={"causal": 3})
    answer, details, notes = run(engine, memory)
    assert not sent(engine, "Cause: cached fixture") and details["gated"] is False
    assert ("duo.held", {"lens": "causal", "reason": "the worker already resolved it"}) in notes
    assert memory.added[0]["cause"] == "cached fixture" and "pytest -q" in memory.added[0]["fix"]


def test_a_learning_investigation_finishes_after_release():
    frames = [([assistant(FAILURE)], True), ([assistant(FAILURE, PASSING), DONE], False)]
    finding = {"action": "note", "message": "x", "evidence": ["e"], "confidence": 0.9, "cause": "late cause", "fix": "late fix"}
    memory = Memory()
    engine = Engine(frames, {"causal": finding}, delays={"causal": 4})

    async def tick(notes):           # the engine's clock only moves when something reads it: keep reading after release
        for _ in range(200):
            await engine.messages("tick")
            engine.i += 1
            await asyncio.sleep(0.001)
            if memory.added:
                return
    answer, details, notes = run(engine, memory, during=tick)
    assert answer.answer == "All tests pass now." and memory.added and memory.added[0]["cause"] == "late cause"


def test_a_finding_without_evidence_or_confidence_is_held_back():
    frames = [([assistant(FAILURE)], True)] * 3 + [([assistant(FAILURE), DONE], False)]
    engine = Engine(frames, {"causal": {"action": "instruct", "message": "Maybe the network?", "confidence": 0.3},
                             "gate": {"action": "release"}})
    answer, details, notes = run(engine)
    assert not sent(engine, "Maybe the network") and ("duo.held", {"lens": "causal", "reason": "not solid enough to interrupt the worker"}) in notes


def test_a_known_pattern_switches_to_the_pattern_lens():
    memory = Memory([{"id": 7, "signature": "AssertionError: 2 != 3", "cause": "cached fixture", "fix": "disable cache"}])
    frames = [([assistant(FAILURE)], True)] * 3 + [([assistant(FAILURE), DONE], False)]
    engine = Engine(frames, {"pattern": {"action": "note", "message": "Same as pattern #7: disable the fixture cache.",
                                         "evidence": ["pattern #7"], "confidence": 0.85}, "gate": {"action": "release"}})
    answer, details, notes = run(engine, memory)
    assert dict(notes)["duo.pattern.hit"]["matches"] == [7] and sent(engine, "Same as pattern #7")


def test_systems_lens_wakes_after_three_changed_files_and_speaks_only_with_a_concrete_break():
    edits = [tool(f"e{i}", "edit", f"src/m{i}.py", extra={"oldString": "a = 1", "newString": "a = 2"}) for i in range(3)]
    acked = assistant(text("t-ack", "ok: updated api.py too."))
    frames = [([assistant(*edits)], True)] * 3 + [([assistant(*edits), acked], False)]
    engine = Engine(frames, {"systems": {"action": "instruct", "message": "api.py:40 still imports m1.old_name.",
                                         "evidence": ["api.py:40"], "confidence": 0.95}})
    answer, details, notes = run(engine)
    assert any(d["lens"] == "systems" for k, d in notes if k == "duo.signal") and sent(engine, "api.py:40 still imports")
    card = next(d for k, d in notes if k == "duo.y.tool" and d.get("kind") == "edit")
    assert card["path"] == "src/m0.py" and "-a = 1" in card["diff"] and "+a = 2" in card["diff"] and card["added"] == 1


def test_live_stream_of_thinking_and_tools():
    frames = [([assistant(thinking("r1", "First I", done=False))], True),
              ([assistant(thinking("r1", "First I read the file."), tool("rd", "read", "a.py", status="running"))], True),
              ([assistant(thinking("r1", "First I read the file."), tool("rd", "read", "a.py", "x = 1"))], True),
              ([assistant(thinking("r1", "First I read the file."), tool("rd", "read", "a.py", "x = 1")), DONE], False)]
    engine = Engine(frames, {})
    answer, details, notes = run(engine)
    deltas = [d for k, d in notes if k == "duo.y.reasoning"]
    assert "".join(d["delta"] for d in deltas) == "First I read the file." and deltas[-1]["done"]
    statuses = [d["status"] for k, d in notes if k == "duo.y.tool"]
    assert statuses == ["running", "completed"]


def test_the_worker_can_ask_aethyros_and_continue():
    asking = assistant(text("t-q", "I keep getting the same error.\n@aethyros should I mock the clock or freeze time?"))
    done = assistant(text("t-d", "Used freezegun; all tests pass."))
    frames = [([asking], False), ([asking], True), ([asking, done], False)]
    engine = Engine(frames, {"ask": {"action": "note", "message": "Freeze time with freezegun; mocking the clock leaks."}})
    answer, details, notes = run(engine)
    assert sent(engine, "Freeze time with freezegun") and answer.answer == "Used freezegun; all tests pass."
    assert any(d["lens"] == "ask" for k, d in notes if k == "duo.signal")


def test_direct_chat_with_aethyros_answers_the_user():
    history = [{"info": {"role": "user"}, "parts": [text("u1", "Fix the bug")]}, DONE]
    engine = Engine([(history, False)], {"chat": {"action": "none", "reply": "The worker fixed it by disabling the cache."}},
                    worker="w1")
    answer, details, notes = run(engine, objective="What did the worker change?", session="w1", address="aethyros")
    assert answer.answer == "The worker fixed it by disabling the cache." and details["from"] == "aethyros"
    assert ("duo.x.reply", {"consult": 1, "text": "The worker fixed it by disabling the cache."}) in notes
    assert not sent(engine, "What did the worker change")     # the user's question went to Aethyros, not the worker


def test_aethyros_can_put_the_worker_to_work_from_a_direct_chat():
    history = [{"info": {"role": "user"}, "parts": [text("u1", "Fix the bug")]}, DONE]
    added = assistant(text("t-ack", "ok: added the regression test."))
    engine = Engine([(history, False), (history, True), (history + [added], False)],
                    {"chat": {"action": "instruct", "message": "Add a regression test for the cache bug.", "reply": "I've asked the worker to add a test."}},
                    worker="w1")
    answer, details, notes = run(engine, objective="Make sure it has a test.", session="w1", address="aethyros")
    assert sent(engine, "DIRECTIVE: Add a regression test") and answer.answer == "ok: added the regression test."
    assert details["reply"] == "I've asked the worker to add a test."


def test_a_continued_session_sends_only_the_new_message_and_treats_history_as_history():
    history = [{"info": {"role": "user"}, "parts": [text("u1", "first")]}, assistant(FAILURE), DONE]
    second = assistant(text("t-2", "Here is the second answer."))
    engine = Engine([(history, False), (history, True), (history + [second], False)], {}, worker="w1")
    answer, details, notes = run(engine, objective="And now?", session="w1")
    assert engine.prompts[0]["text"] == "And now?" and not engine.created
    assert answer.answer == "Here is the second answer." and not [d for k, d in notes if k == "duo.y.tool"]
    assert not any(d["lens"] == "abstraction" for k, d in notes if k == "duo.signal")


def test_permission_requests_reach_the_user_and_their_answer_reaches_the_engine():
    async def user(notes):
        while "duo.permission" not in kinds(notes):
            await asyncio.sleep(0.01)
        assert REGISTRY["t2"].answer_permission("perm1", "once")
    engine = Engine([([], True)] * 3 + [([DONE], False)], {},
                    permissions=[{"id": "perm1", "sessionID": "s0", "permission": "bash", "patterns": ["rm -rf build"]}])
    answer, details, notes = run(engine, during=user)
    assert dict(notes)["duo.permission"]["who"] == "worker" and engine.replies == [("perm1", "once")]


def test_gate_block_posts_a_directive_and_the_next_answer_is_judged():
    final = assistant(FAILURE, text("t1", "Done, ignore that failure."))
    fixed = assistant(text("t2", "ok: fixed it properly"))
    frames = [([final], False), ([final], True), ([final, fixed], False)]
    engine = Engine(frames, {"gate": [{"action": "block", "message": "Run the whole suite first."}, {"action": "release"}]})
    answer, details, notes = run(engine)
    assert sent(engine, "DIRECTIVE: Run the whole suite first.") and answer.answer == "ok: fixed it properly"
    assert details["blocks"] == 1 and "duo.acknowledged" in kinds(notes)


def test_an_empty_brain_reply_is_unavailability_not_a_violation():
    class Silent(Engine):
        async def messages(self, session):
            if session in self.brains:
                return [{"info": {"role": "user"}, "parts": [text("u", "digest")]},
                        {"info": {"role": "assistant", "time": {"completed": 1}}, "parts": []}]
            return await super().messages(session)
    engine = Silent([([assistant(FAILURE), DONE], False)], {})
    answer, details, notes = run(engine)
    assert details["violations"] == 0 and "duo.brain_unavailable" in kinds(notes)


def test_an_invalid_brain_verdict_counts_against_aethyros():
    engine = Engine([([assistant(FAILURE), DONE], False)], {"gate": {"action": "explode"}})
    answer, details, notes = run(engine)
    assert details["violations"] >= 1 and "could not review" in answer.uncertainties[-1]


def test_brain_thinking_and_tools_stream_per_consult():
    engine = Engine([([assistant(FAILURE), DONE], False)], {"gate": {"action": "release"}})
    answer, details, notes = run(engine)
    thoughts = [d for k, d in notes if k == "duo.x.reasoning"]
    assert thoughts and {"consult", "lens", "delta"} <= set(thoughts[0]) and "duo.x.done" in kinds(notes)


def test_transcript_helpers():
    view = S.tool_view(FAILURE)
    assert S.failed(view) and "AssertionError" in S.signature(view) and not S.failed(S.tool_view(PASSING))
    assert S.last_text([{"info": {"role": "user"}, "parts": [text("u", "hi")]}, DONE]) == ("All tests pass now.", None)
    card = S.tool_card(tool("b", "bash", "ls", "a\nb", exit=0))
    assert card["kind"] == "shell" and card["command"] == "ls" and card["exit"] == 0
    assert S.kind_of("aethyros_pattern_search") == "mcp" and S.kind_of("webfetch") == "web"


def test_a_silent_idle_worker_is_nudged_then_failed_not_left_working():
    """A worker session that goes idle without ever producing a message used to sit on 'Working' until the time limit.
    It is now nudged once, and if it stays silent the turn is failed with a reason the user can act on."""
    engine = Engine([([], False)], {})
    answer, details, notes = run(engine)
    assert "duo.idle_nudged" in kinds(notes)
    assert "duo.idle_gave_up" in kinds(notes)
    joined = " ".join(answer.uncertainties)
    assert "went idle without answering" in joined
    assert "provider answers for this model" in joined
    # The nudge reached the worker session itself.
    assert any("been idle without an answer" in p["text"] for p in engine.prompts if p["session"] == engine.worker)


def test_an_idle_worker_that_answers_after_the_nudge_still_releases_normally():
    """The nudge is a prompt, not a failure: a worker that answers afterwards releases its answer as usual."""
    engine = Engine([([], False), ([assistant(text("w", "Done: the test passes."))], False)], {})
    answer, details, notes = run(engine)
    assert "Done: the test passes." in answer.answer
    assert "duo.idle_gave_up" not in kinds(notes)


def test_full_access_approves_a_live_brain_session_without_prompting():
    """Full access must approve every request for this turn, including its own brain's live session. permissions() used
    to count only recorded brain sessions, so a live one was skipped and the request still reached the user."""
    replied = []

    class Asking(Engine):
        async def permissions(self):
            return [{"id": "perm-brain", "sessionID": "brain-live", "permission": "edit", "patterns": ["/tmp/a/file.txt"]}]

        async def reply(self, request, decision):
            replied.append((request, decision))

    async def main():
        engine = Asking([([], False)] * 2 + [([DONE], False)], {})
        task = Task(objective="x", model=Y, brain=X, strategy="duo", max_dispatches=12, duration_seconds=300,
                    permission_mode="full")
        notes = []
        control = Control(lambda k, d: notes.append((k, d)))
        runtime = duo2.Runtime(task, control, engine, lambda k, d: notes.append((k, d)), Memory(),
                               time.monotonic() + 60, task_id="t9")
        runtime.worker = "w1"
        control.worker_session = "w1"
        # A brain session that is live but not yet recorded in brain_sessions: the case that was skipped.
        runtime.brain_live["brain-live"] = (1, "stuck", {})
        await runtime.permissions()
        return notes

    notes = asyncio.run(main())
    assert replied == [("perm-brain", "once")]
    auto = [d for k, d in notes if k == "duo.permission" and d.get("auto")]
    assert auto and auto[0]["who"] == "aethyros"
