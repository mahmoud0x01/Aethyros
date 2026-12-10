"""full access approves every permission request; the worker's context is reported and compacted at the start
of a turn when it passed the user's threshold; files sent with a message mid-turn reach the worker."""
import asyncio
import time

import pytest

from aethyros import duo2, sessions as S
from aethyros.contracts import Task
from aethyros.control import REGISTRY

from test_duo2_unit import DONE, Engine, Memory, X, Y, assistant, text, tool


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(duo2, "POLL", 0)
    monkeypatch.setattr(duo2, "FLUSH", 0.001)
    duo2.LIVE.clear()
    duo2.LEARNING_FOR.clear()


def run(engine, during=None, **task):
    task = Task(objective="Do it.", model=Y, brain=X, strategy="duo", max_dispatches=12, duration_seconds=300, **task)
    notes = []

    async def main():
        job = asyncio.create_task(duo2.run(task, "t7", sessions=engine, note=lambda k, d: notes.append((k, d)),
                                           patterns=Memory(), deadline=time.monotonic() + 60))
        if during:
            await asyncio.wait_for(during(notes), 5)
        return await asyncio.wait_for(job, 10)
    answer, details = asyncio.run(main())
    return notes


def used(n):
    return {"info": {"role": "assistant", "time": {"completed": 1}, "tokens": {"input": n - 100, "output": 100, "cache": {"read": 0, "write": 0}}},
            "parts": [text(f"t{n}", "ok")]}


class Windowed(Engine):
    def __init__(self, *a, window=1000, history=None, **kw):
        super().__init__(*a, **kw)
        self.window, self.history, self.compacted = window, history, []
        self.started = False

    async def prompt(self, session, value, **kw):
        if session == self.worker:
            self.started = True             # from here on the scripted frames play
        return await super().prompt(session, value, **kw)

    async def limit(self, model):
        return self.window

    async def compact(self, session, model):
        self.compacted.append(session)
        self.history = [{"info": {"role": "assistant", "time": {"completed": 1}, "tokens": {"total": 120}},
                         "parts": [{"id": "c1", "type": "compaction"}]}]

    async def messages(self, session):
        if session == self.worker and self.history is not None and not self.started:
            return self.history
        return await super().messages(session)


def test_full_access_approves_every_request_and_shows_it():
    frames = [([assistant(tool("b1", "bash", "rm -rf build", status="running"))], True)] * 3 + [([assistant(text("x", "Done."))], False)]
    engine = Engine(frames, {}, permissions=[{"id": "per_1", "sessionID": "s0", "permission": "bash", "patterns": ["rm -rf build"]}])
    notes = run(engine, permission_mode="full")
    assert ("per_1", "once") in engine.replies
    assert ("duo.permission_answered", {"id": "per_1", "reply": "once", "auto": True}) in notes
    assert next(d for k, d in notes if k == "duo.permission")["auto"] is True


def test_ask_mode_waits_for_the_user():
    frames = [([assistant(tool("b1", "bash", "ls", status="running"))], True)] * 2 + [([DONE], False)]
    engine = Engine(frames, {}, permissions=[{"id": "per_2", "sessionID": "s0", "permission": "bash"}])

    async def answer(notes):
        while not any(k == "duo.permission" for k, _ in notes):
            await asyncio.sleep(0.002)
        assert not engine.replies
        REGISTRY["t7"].answer_permission("per_2", "reject")
    run(engine, during=answer)
    assert ("per_2", "reject") in engine.replies


def test_the_mode_can_change_while_the_turn_runs():
    frames = [([assistant(tool("b1", "bash", "ls", status="running"))], True)] * 3 + [([DONE], False)]
    engine = Engine(frames, {}, permissions=[{"id": "per_3", "sessionID": "s0", "permission": "bash"}])

    async def switch(notes):
        while not any(k == "duo.permission" for k, _ in notes):
            await asyncio.sleep(0.002)
        REGISTRY["t7"].permission_mode = "full"
        REGISTRY["t7"].answer_permission("per_3", "once")
    run(engine, during=switch)
    assert ("per_3", "once") in engine.replies


def test_context_is_reported_as_a_share_of_the_window():
    frames = [([used(300)], True), ([used(300), used(900)], True), ([used(300), used(900), DONE], False)]
    notes = run(Windowed(frames, {}, window=1000))
    reports = [d for k, d in notes if k == "duo.context"]
    assert reports[0]["used"] == 300 and reports[0]["share"] == 0.3 and reports[-1]["used"] == 900 and reports[0]["compact_at"] == 0.8


def test_a_full_context_is_compacted_before_the_next_message():
    engine = Windowed([([DONE], False)], {}, window=1000, history=[used(900)], worker="s9")
    notes = run(engine, session="s9")
    assert engine.compacted == ["s9"]
    assert ("duo.compacting", {"used": 900, "limit": 1000, "by": "aethyros", "compact_at": 0.8}) in notes
    done = next(d for k, d in notes if k == "duo.compacted")
    assert done == {"by": "aethyros", "before": 900, "after": 120, "limit": 1000}


def test_below_the_threshold_or_off_nothing_is_compacted():
    for kwargs in ({}, {"compact_at": 0}):
        engine = Windowed([([DONE], False)], {}, window=1000, history=[used(500 if not kwargs else 990)], worker="s9")
        run(engine, session="s9", **kwargs)
        assert engine.compacted == []


def test_files_sent_mid_turn_reach_the_worker():
    frames = [([], True)] * 100000 + [([DONE], False)]
    engine = Engine(frames, {})
    sent_files = []
    original = engine.prompt

    async def prompt(session, value, **kw):
        if kw.get("files"):
            sent_files.append(list(kw["files"]))
            engine.i = len(engine.frames) - 1      # the worker answers once it has the file
        return await original(session, value, **{k: v for k, v in kw.items() if k != "files"})
    engine.prompt = prompt

    async def say(notes):
        while "t7" not in REGISTRY:
            await asyncio.sleep(0.002)
        REGISTRY["t7"].message("Also look at this.", "worker", ["/tmp/shot.png"])
    notes = run(engine, during=say)
    assert ["/tmp/shot.png"] in sent_files
    assert ("duo.user_message", {"to": "worker", "text": "Also look at this.", "attachments": ["shot.png"]}) in notes


def test_context_helpers():
    assert S.context_used([used(400), {"info": {"role": "user"}}]) == 400
    assert S.context_used([{"info": {"role": "assistant", "tokens": {"total": 777}}}]) == 777
    assert S.context_used([]) == 0
    assert S.compactions([{"parts": [{"id": "a", "type": "compaction"}, {"id": "b", "type": "text"}]}]) == ["a"]
