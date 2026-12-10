"""the attention budget: failures are triaged by priority, background investigations share a user-set number
of slots, wait by priority and are dropped when stale, and each one is held to a time and tool budget."""
import asyncio
import time

import pytest

from aethyros import duo2, sessions as S
from aethyros.contracts import Task

from test_duo2_unit import DONE, Engine, Memory, X, Y, assistant, kinds, sent, text, tool


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(duo2, "POLL", 0)
    duo2.LIVE.clear()
    duo2.LEARNING_FOR.clear()


def run(engine, objective="Fix the failing test.", **task):
    task = Task(objective=objective, model=Y, brain=X, strategy="duo", max_dispatches=12, duration_seconds=300, **task)
    notes = []

    async def main():
        result = await asyncio.wait_for(duo2.run(task, "t6", sessions=engine, note=lambda k, d: notes.append((k, d)),
                                                 patterns=Memory(), deadline=time.monotonic() + 60), 10)
        await asyncio.sleep(0.05)
        return result
    answer, details = asyncio.run(main())
    return answer, details, notes


def signals(notes, lens=None):
    return [d for k, d in notes if k == "duo.signal" and (lens is None or d["lens"] == lens)]


WEB_404 = tool("w1", "webfetch", "https://example.com/docs", "Request failed with status code: 404", status="error")
BUILD = tool("b1", "bash", "pytest -q", "FAILED tests/test_a.py::test_x - AssertionError", exit=1)
EDIT = tool("e1", "edit", "src/a.py", extra={"oldString": "a", "newString": "b"})


# ---- triage -------------------------------------------------------------------------------------------------------------

def test_triage_levels():
    view = lambda name, target, output, error=False, exit=None: {"tool": name, "target": target, "output": output,
                                                                  "error": error, "exit": exit}
    assert duo2.triage(view("webfetch", "https://x", "status code 404", True)) == "low"
    assert duo2.triage(view("read", "/a/b.py", "File not found: /a/b.py", True)) == "low"
    assert duo2.triage(view("bash", "rm x", "The user rejected permission to use this specific tool call.", True)) == "skip"
    assert duo2.triage(view("bash", "pytest -q", "FAILED", exit=1), edited=["a.py"]) == "high"
    assert duo2.triage(view("bash", "pytest -q", "FAILED", exit=1)) == "normal"
    assert duo2.triage(view("edit", "a.py", "oldString not found", True)) == "normal"


def test_a_web_404_is_noted_as_minor_and_not_investigated():
    frames = [([assistant(WEB_404)], True)] * 4 + [([assistant(WEB_404), DONE], False)]
    engine = Engine(frames, {"gate": {"action": "release"}})
    _, _, notes = run(engine)
    triaged = [d for k, d in notes if k == "duo.triaged"]
    assert triaged and triaged[0]["priority"] == "low" and triaged[0]["tool"] == "webfetch"
    assert not signals(notes, "causal") and not signals(notes, "pattern")
    assert not signals(notes, "gate") and ("duo.released", {"by": "worker", "reviewed": False}) in notes   # no review for it


def test_a_minor_failure_that_keeps_happening_gets_a_look():
    fails = [tool(f"w{i}", "webfetch", "https://example.com/docs", "status code: 404", status="error") for i in range(3)]
    frames = [([assistant(*fails[:1])], True), ([assistant(*fails[:2])], True), ([assistant(*fails)], True),
              ([assistant(*fails)], True), ([assistant(*fails), DONE], False)]
    engine = Engine(frames, {"gate": {"action": "release"}})
    _, _, notes = run(engine)
    stuck = signals(notes, "stuck")
    assert len(stuck) == 1 and stuck[0]["priority"] == "normal" and "3 times" in stuck[0]["reason"]


def test_a_declined_tool_call_is_skipped():
    rejected = tool("r1", "bash", "rm -rf build", "The user rejected permission to use this specific tool call.", status="error")
    frames = [([assistant(rejected)], True)] * 3 + [([assistant(rejected), DONE], False)]
    _, _, notes = run(Engine(frames, {}))
    assert ("duo.triaged", {"signature": S.signature(S.tool_view(rejected))[:300], "priority": "skip",
                            "reason": "the user declined or stopped it"}) in notes
    assert not signals(notes, "causal")


def test_a_test_failing_after_an_edit_is_high_priority_with_a_bigger_budget():
    frames = [([assistant(EDIT)], True), ([assistant(EDIT, BUILD)], True)] + [([assistant(EDIT, BUILD)], True)] * 2 \
        + [([assistant(EDIT, BUILD), DONE], False)]
    engine = Engine(frames, {"gate": {"action": "release"}})
    _, _, notes = run(engine, brain_depth="balanced")
    causal = signals(notes, "causal")[0]
    assert causal["priority"] == "high" and causal["seconds"] == 225 and causal["tools"] == 22
    digest = next(b["digest"] for b in engine.brains.values() if b["lens"] == "causal")
    assert '"attention"' in digest and '"priority": "high"' in digest and '"tool_calls": 22' in digest


# ---- slots and the queue -------------------------------------------------------------------------------------------------

def test_one_slot_means_the_second_investigation_waits_then_runs():
    a = tool("p1", "bash", "pytest -q tests/a.py", "FAILED a - AssertionError", exit=1)
    b = tool("p2", "bash", "pytest -q tests/b.py", "FAILED b - AssertionError", exit=1)
    frames = [([assistant(a, b)], True)] * 8 + [([assistant(a, b), DONE], False)]
    engine = Engine(frames, {"gate": {"action": "release"}}, delays={"causal": 2})
    _, _, notes = run(engine, brain_parallel=1)
    queued = [d for k, d in notes if k == "duo.queued"]
    assert queued and queued[0]["lens"] == "causal" and queued[0]["limit"] == 1 and queued[0]["running"] == 1
    starts = [i for i, (k, d) in enumerate(notes) if k == "duo.signal" and d["lens"] == "causal"]
    first_done = next(i for i, (k, d) in enumerate(notes) if k == "duo.x.done" and d["lens"] == "causal")
    assert len(starts) == 2 and starts[0] < first_done < starts[1]


def test_a_waiting_investigation_is_dropped_when_the_worker_resolves_it():
    a = tool("p1", "bash", "pytest -q tests/a.py", "FAILED a - AssertionError", exit=1)
    b = tool("p2", "bash", "pytest -q tests/b.py", "FAILED b - AssertionError", exit=1)
    b_ok = tool("p3", "bash", "pytest -q tests/b.py", "1 passed", exit=0)
    frames = [([assistant(a, b)], True), ([assistant(a, b, b_ok)], True)] + [([assistant(a, b, b_ok)], True)] * 6 \
        + [([assistant(a, b, b_ok), DONE], False)]
    engine = Engine(frames, {"gate": {"action": "release"}}, delays={"causal": 4})
    _, _, notes = run(engine, brain_parallel=1)
    assert ("duo.dropped", {"lens": "causal", "priority": "normal", "reason": "the worker already resolved it"}) in notes
    assert len(signals(notes, "causal")) == 1


def test_urgent_consults_never_wait_for_a_slot():
    task = Task(objective="x", model=Y, brain=X, strategy="duo", brain_parallel=1)

    async def main():
        runtime = duo2.Runtime(task, duo2.Control(lambda *a: None), Engine([([], False)], {}), lambda *a: None, Memory(),
                               time.monotonic() + 60)
        started = []
        runtime.start = lambda job: started.append(job["lens"])
        runtime.jobs = {asyncio.get_running_loop().create_future(): {"lens": "causal", "priority": "normal", "seq": 0}}
        runtime.spawn("chat", "the user wrote")
        runtime.spawn("systems", "3 files changed")
        return started, [j["lens"] for j in runtime.queue]
    started, waiting = asyncio.run(main())
    assert started == ["chat"] and waiting == ["systems"]


def test_a_high_priority_investigation_takes_the_slot_of_a_low_one():
    task = Task(objective="x", model=Y, brain=X, strategy="duo", brain_parallel=1)
    notes = []

    async def main():
        runtime = duo2.Runtime(task, duo2.Control(lambda *a: None), Engine([([], False)], {}),
                               lambda k, d: notes.append((k, d)), Memory(), time.monotonic() + 60)
        started = []
        runtime.start = lambda job: started.append(job["lens"])
        low = asyncio.get_running_loop().create_future()
        runtime.jobs = {low: {"lens": "abstraction", "priority": "low", "seq": 0}}
        runtime.spawn("stuck", "the same failure happened 2 times")
        return started, low.cancelled()
    started, cancelled = asyncio.run(main())
    assert started == ["stuck"] and cancelled
    assert any(k == "duo.dropped" and d["lens"] == "abstraction" for k, d in notes)


# ---- the time and tool budget --------------------------------------------------------------------------------------------

class Slow(Engine):
    """A brain that keeps investigating until it is told its time is up, then answers."""

    async def prompt(self, session, value, **kw):
        await super().prompt(session, value, **kw)
        if value == duo2.WRAP_UP_TEXT:
            self.brains[session]["ready"] = self.i


def test_an_investigation_over_its_budget_is_told_to_wrap_up_and_its_answer_is_used(monkeypatch):
    monkeypatch.setattr(duo2, "DEPTHS", {**duo2.DEPTHS, "quick": (0, 50)})
    finding = {"action": "instruct", "message": "conftest.py:12 caches the fixture.", "evidence": ["conftest.py:12"],
               "confidence": 0.9, "cause": "cache", "fix": "disable it"}
    frames = [([assistant(BUILD_ALONE)], True)] * 6 + [([assistant(BUILD_ALONE), assistant(text("ack", "ok: fixed"))], False)]
    engine = Slow(frames, {"causal": finding, "gate": {"action": "release"}}, delays={"causal": 100})
    _, _, notes = run(engine, brain_depth="quick")
    assert any(k == "duo.x.timeboxed" and d["lens"] == "causal" for k, d in notes)
    assert "<abort>" in [p["text"] for p in engine.prompts]
    assert sent(engine, "conftest.py:12 caches the fixture")


def test_an_investigation_that_does_not_wrap_up_ends_as_timeboxed(monkeypatch):
    monkeypatch.setattr(duo2, "DEPTHS", {**duo2.DEPTHS, "quick": (0, 50)})
    monkeypatch.setattr(duo2, "WRAP_UP", 0)
    frames = [([assistant(BUILD_ALONE)], True)] * 6 + [([assistant(BUILD_ALONE), DONE], False)]
    engine = Engine(frames, {"gate": {"action": "release"}}, delays={"causal": 100})
    _, _, notes = run(engine, brain_depth="quick")
    assert ("duo.x.done", {"consult": signals(notes, "causal")[0]["consult"], "lens": "causal", "outcome": "timeboxed"}) in notes


BUILD_ALONE = tool("p1", "bash", "pytest -q", "FAILED tests/test_a.py::test_x - AssertionError: 2 != 3", exit=1)


def test_urgent_lenses_are_not_budgeted():
    task = Task(objective="x", model=Y, brain=X, strategy="duo", brain_depth="quick")
    runtime = duo2.Runtime(task, duo2.Control(lambda *a: None), Engine([([], False)], {}), lambda *a: None, Memory(), 0)
    assert runtime.allowance("gate", None) is None and runtime.allowance("chat", None) is None
    assert runtime.allowance("causal", "low") == (30, 3) and runtime.allowance("stuck", None) == (90, 9)


def test_settings_are_validated():
    assert Task(objective="x", model=Y, brain=X, strategy="duo").brain_parallel == 2
    with pytest.raises(ValueError):
        Task(objective="x", model=Y, brain=X, strategy="duo", brain_parallel=9)
    with pytest.raises(ValueError):
        Task(objective="x", model=Y, brain=X, strategy="duo", brain_depth="forever")
