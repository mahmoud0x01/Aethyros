"""duo-v4 against the scripted engine of test_duo2_unit: Aethyros recognizes what it learned in earlier sessions,
hands it to the worker with what changed since, keeps hints for a harder moment and offers them when the worker does not
converge, answers the worker's aethyros_ask, and learns from the session after the answer is released."""
import asyncio
import os
import subprocess
import time
from datetime import datetime, timezone

import pytest

from aethyros import duo2, knowledge as K
from aethyros.contracts import Task
from aethyros.control import REGISTRY
from test_duo2_unit import X, Y, Engine, assistant, kinds, sent, text, thinking, tool

DONE = assistant(text("t-final", "It is a SwiftUI app with a Python service."))


def row(id, kind="knowledge", subject="", anchors=(), title="", body="", applies="", fingerprint=None, session="old", task="t-old"):
    return {"id": id, "kind": kind, "subject": subject, "anchors": list(anchors), "title": title or f"memory {id}",
            "body": body or "A Swift app (Sources/App) with a Python service (service/); build with swift build.",
            "applies": applies, "evidence": [], "sources": [], "fingerprint": fingerprint, "task_id": task, "session": session,
            "confidence": 0.8, "uses": 0, "created_at": datetime(2026, 12, 2, 9, 30, tzinfo=timezone.utc)}


class FakeKnowledge:
    project = None

    def __init__(self, rows=(), similar=()):
        self.rows, self.sim, self.added, self.uses = list(rows), list(similar), [], []

    def by_anchor(self, wanted, kinds=("knowledge",), exclude_session=None, limit=4):
        out = []
        for r in self.rows:
            if r["kind"] not in kinds or r["session"] == exclude_session:
                continue
            best = None
            for a in r["anchors"]:
                for w in wanted:
                    rel = K.relation(a, w)
                    if rel and (best is None or K.ANCHOR_SCORE[rel] > K.ANCHOR_SCORE[best]):
                        best = rel
            if best:
                out.append((r, best, K.ANCHOR_SCORE[best]))
        return out[:limit]

    def by_text(self, text, kinds=K.KINDS, exclude=(), exclude_session=None, limit=6):
        return [(r, "words", 0.5) for r in self.sim if r["id"] not in exclude and r["kind"] in kinds][:limit]

    def used(self, ids):
        self.uses += list(ids)

    def add(self, kind, title, body, **kw):
        self.added.append({"kind": kind, "title": title, "body": body, **kw})
        return 100 + len(self.added)


class Wakes(Engine):
    """The worker wakes (jumps to a later frame) when Aethyros writes to it, as a real session would."""
    def __init__(self, *args, wake=None, **kw):
        super().__init__(*args, **kw)
        self.wake = wake

    async def prompt(self, session, value, *, agent, model, system=None, variant=None, files=()):
        await super().prompt(session, value, agent=agent, model=model, system=system)
        if self.wake is not None and session == self.worker and value.startswith("[Aethyros]") and self.i < self.wake:
            self.i = self.wake


def run(engine, knowledge, objective, during=None, retrieve=True, record=True, task_id="t4"):
    task = Task(objective=objective, model=Y, brain=X, strategy="duo", max_dispatches=12, duration_seconds=300)
    notes, late = [], []
    recall = K.Recall(knowledge, retrieve=retrieve, record=record)

    async def main():
        job = asyncio.create_task(duo2.run(task, task_id, sessions=engine, note=lambda k, d: notes.append((k, d)),
                                           patterns=None, deadline=time.monotonic() + 60, recall=recall,
                                           late=lambda k, d: late.append((k, d))))
        if during:
            await asyncio.wait_for(during(notes), 5)
        result = await asyncio.wait_for(job, 10)
        for _ in range(100):             # learning finishes after the release
            if any(k == "duo.learned" for k, _ in late) or not duo2.LEARNING:
                break
            await asyncio.sleep(0.01)
        return result
    answer, details = asyncio.run(main())
    return answer, details, notes, late


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(duo2, "POLL", 0)


def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                        "GIT_COMMITTER_EMAIL": "t@t"})


@pytest.fixture
def project(tmp_path):
    repo = tmp_path / "work" / "app"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "a.py").write_text("a = 1\n")
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "one")
    return repo


def test_a_known_project_is_recognized_and_handed_over_with_what_changed_since(project):
    then = K.fingerprint(str(project))
    (project / "src" / "b.py").write_text("b = 2\n")
    git(project, "add", "-A")
    git(project, "commit", "-qm", "two")
    knowledge = FakeKnowledge([row(5, subject=str(project), anchors=[str(project)], title="The app project", fingerprint=then)])
    engine = Engine([([], True), ([DONE], False)], {})
    answer, details, notes, _ = run(engine, knowledge, f"investigate {project.parent} and the project inside it")
    first = engine.prompts[0]["text"]
    assert "Aethyros remembers this from earlier sessions" in first and "build with swift build" in first
    assert "1 new commit" in first and "src/b.py" in first and "(it is inside the folder you were asked about)" in first
    recall = dict(notes)["duo.recall"]
    assert recall["trigger"] == "message" and recall["found"][0]["id"] == 5 and recall["found"][0]["since"]["state"] == "changed"
    step = dict(notes)["duo.stepped_in"]
    assert step["lens"] == "recall" and step["handed"] is True and step["memories"] == [5]
    assert details["memory_handed"] == [5] and knowledge.uses == [5]
    assert not [b for b in engine.brains.values() if b["lens"] == "recall"]     # an exact subject needs no model call


def test_memory_of_the_same_worker_session_is_not_handed_again(project):
    knowledge = FakeKnowledge([row(5, subject=str(project), anchors=[str(project)], session="s0")])
    engine = Engine([([], True), ([DONE], False)], {})
    run(engine, knowledge, f"investigate {project}")
    assert "Aethyros remembers" not in engine.prompts[0]["text"]


def test_a_tool_call_that_reaches_a_known_project_triggers_recognition_mid_run(project):
    knowledge = FakeKnowledge([row(5, subject=str(project), anchors=[str(project)], fingerprint=K.fingerprint(str(project)))])
    reading = assistant(tool("r1", "read", str(project / "src" / "a.py"), "a = 1"), done=False)
    engine = Engine([([], True), ([reading], True), ([reading], True), ([reading], True), ([reading, DONE], False)], {})
    answer, details, notes, _ = run(engine, knowledge, "what does the code in my project do?")
    recalls = [d for k, d in notes if k == "duo.recall"]
    assert [r["trigger"] for r in recalls] == ["message", "tool"] and recalls[1]["found"][0]["id"] == 5
    assert sent(engine, "[Aethyros] Aethyros remembers this") and "Nothing has changed there since" in sent(engine, "remembers")[0]


def test_a_similar_technique_is_held_then_offered_when_the_worker_does_not_converge(monkeypatch):
    monkeypatch.setattr(duo2, "PROGRESS_HINTED", 0)
    monkeypatch.setattr(duo2, "PROGRESS_EVERY", 10_000)
    technique = row(8, kind="technique", subject="padding oracle", title="CBC padding oracle", applies="CBC with an error oracle",
                    body="Flip bytes of the previous block and watch the padding error to recover the plaintext.")
    knowledge = FakeKnowledge(similar=[technique])
    thinking_ = assistant(thinking("y1", "Maybe brute force the key again..."), done=False)
    frames = [([thinking_], True)] * 5000 + [([thinking_, DONE], False)]      # the worker circles until Aethyros speaks
    engine = Wakes(frames, wake=5000, verdicts={"recall": {"action": "hold", "message": "Try the CBC padding oracle from 2 Dec.", "memories": [8]},
                             "progress": {"action": "note", "message": "We solved a similar challenge on 2 Dec with a "
                                          "padding oracle: flip bytes of the previous block.", "memories": [8]}})
    answer, details, notes, _ = run(engine, knowledge, "solve this crypto ctf challenge: decrypt the token")
    order = kinds(notes)
    assert order.index("duo.memory.held") < max(i for i, k in enumerate(order) if k == "duo.stepped_in")
    progress = next(b for b in engine.brains.values() if b["lens"] == "progress")
    assert "hints_you_hold" in progress["digest"] and "CBC padding oracle" in progress["digest"]
    stepped = [d for k, d in notes if k == "duo.stepped_in" and d["lens"] == "progress"]
    assert stepped and stepped[0]["memories"] == [8] and sent(engine, "padding oracle: flip bytes")
    assert details["hints"] == 0                          # the hint was delivered


def test_recall_must_name_the_memories_it_hands_over():
    knowledge = FakeKnowledge(similar=[row(8, kind="technique", applies="x")])
    engine = Engine([([], True)] * 6 + [([DONE], False)], {"recall": {"action": "note", "message": "Use the old trick."}})
    answer, details, notes, _ = run(engine, knowledge, "solve the crypto challenge again please")
    assert not sent(engine, "Use the old trick") and "duo.violation" in kinds(notes)


def test_delegation_reviews_the_prompt_first_and_checks_progress_once_after_ten_minutes(monkeypatch):
    task = Task(objective="Verify the workspace", model=Y, brain=X, strategy="duo")
    notes, scheduled = [], []
    note = lambda kind, detail: notes.append((kind, detail))
    from aethyros.control import Control
    runtime = duo2.Runtime(task, Control(note), None, note, None, time.monotonic() + 1800)
    monkeypatch.setattr(runtime, "spawn", lambda lens, reason, **data: scheduled.append((lens, data["delegate"]["session"])))
    monkeypatch.setattr(duo2.time, "time", lambda: 1600)
    part = {"id": "call-one", "tool": "task", "state": {"status": "completed", "time": {"start": 1000001},
            "input": {"prompt": "Verify the workspace", "subagent_type": "aethyros-researcher"},
            "metadata": {"sessionId": "child-one", "background": True}}}
    runtime.record_delegate(part)
    runtime.check_slow_delegates()
    assert scheduled == [("delegate_prompt", "child-one")]
    assert notes[-1][1]["status"] == "running"
    monkeypatch.setattr(duo2.time, "time", lambda: 1601)
    runtime.check_slow_delegates()
    runtime.check_slow_delegates()
    assert scheduled == [("delegate_prompt", "child-one"), ("delegate_progress", "child-one")]
    part["state"]["metadata"]["background"] = False
    runtime.record_delegate(part)
    assert notes[-1][1]["status"] == "completed"


def test_the_worker_asks_aethyros_for_help_and_the_turn_waits_for_the_answer():
    waiting = assistant(text("w1", "I need Aethyros's help with the oracle."))
    frames = [([], True)] * 3 + [([waiting], False)] * 30 + [([waiting], True), ([waiting, DONE], False)]
    engine = Wakes(frames, {"ask": {"action": "note", "message": "Use the padding error as the oracle."}},
                   delays={"ask": 6}, wake=33)

    async def ask(notes):
        while not any(k == "duo.session" for k, _ in notes):
            await asyncio.sleep(0)
        assert REGISTRY["t4"].help("How do I get the plaintext?", "tried brute force")
    answer, details, notes, _ = run(engine, FakeKnowledge(), "solve the challenge", during=ask)
    assert dict(notes)["duo.help"]["question"] == "How do I get the plaintext?"
    asked = next(b for b in engine.brains.values() if b["lens"] == "ask")
    assert "tried brute force" in asked["digest"]
    assert sent(engine, "[Aethyros] Use the padding error as the oracle.")
    assert answer.answer == "It is a SwiftUI app with a Python service." and details["help_requests"] == 1


def test_aethyros_learns_after_the_release_and_code_checks_each_lesson(project):
    reads = assistant(tool("r1", "read", str(project / "src" / "a.py"), "a = 1"), tool("r2", "bash", f"ls {project}", "src"),
                      done=False)
    related = row(3, kind="episode", title="Investigated another app", session="other", task="t-other")
    knowledge = FakeKnowledge(similar=[related])
    lessons = {"episode": "The user asked what the app is; the worker read the source.", "lessons": [
        {"kind": "knowledge", "subject": str(project / "src"), "title": "The app project", "evidence": ["read src/a.py"],
         "body": "A small Python app: src/a.py sets a = 1. No tests yet. Built with nothing special.", "confidence": 0.9},
        {"kind": "abstraction", "subject": "read first", "title": "Read before guessing", "applies": "any investigation",
         "body": "Reading the entry file first answers most what-is-this questions quickly.", "sources": [77]},
        {"kind": "abstraction", "subject": "read first", "title": "Read before guessing", "applies": "any investigation",
         "body": "Reading the entry file first answers most what-is-this questions quickly.", "sources": [3]}]}
    engine = Engine([([reads], True), ([reads, DONE], False)], {"learn": lessons})
    answer, details, notes, late = run(engine, knowledge, f"investigate {project}")
    assert answer.answer.startswith("It is a SwiftUI app") and dict(notes)["duo.learning"]["learn"] is True
    learn = next(b for b in engine.brains.values() if b["lens"] == "learn")
    assert "Investigated another app" in learn["digest"] and str(project) in learn["digest"]
    added = {a["kind"]: a for a in knowledge.added}
    assert added["episode"]["body"].startswith("The user asked") and added["episode"]["anchors"] == [str(project)]
    assert added["knowledge"]["anchors"] == [str(project / "src"), str(project)]
    assert added["knowledge"]["fingerprint"]["git"] and added["knowledge"]["session"] == "s0"
    assert added["abstraction"]["sources"] == [3, 101]          # the earlier memory and this session's episode
    assert [d["rule"] for k, d in late if k == "duo.memory.refused"] == [
        "an abstraction must generalize at least one earlier memory from another session"]
    assert [k for k, _ in late][-1] == "duo.learned"


def test_nothing_is_recalled_or_learned_when_memory_is_off(project):
    knowledge = FakeKnowledge([row(5, subject=str(project), anchors=[str(project)])])
    reads = assistant(tool("r1", "read", str(project / "src" / "a.py"), "a = 1"), tool("r2", "read", str(project), "src"))
    engine = Engine([([reads], True), ([reads, DONE], False)], {})
    answer, details, notes, late = run(engine, knowledge, f"investigate {project}", retrieve=False, record=False)
    assert "duo.recall" not in kinds(notes) and "duo.learning" not in kinds(notes) and not knowledge.added


def test_direct_runs_the_worker_alone_with_nothing_of_the_brain(project):
    """Direct (supervision='direct'): OpenCode's own agent, no Aethyros prompt, no recall, no lenses, no gate, no learning."""
    knowledge = FakeKnowledge([row(5, subject=str(project), anchors=[str(project)])])
    broken = assistant(tool("b1", "bash", "pytest", "1 failed", status="error"), tool("b2", "bash", "pytest", "1 failed", status="error"),
                       tool("b3", "bash", "pytest", "1 failed", status="error"), done=False)
    engine = Engine([([broken], True), ([broken, DONE], False)], {})
    task = Task(objective=f"investigate {project}", model=Y, strategy="duo", supervision="direct", max_dispatches=12,
                duration_seconds=300)
    notes, late = [], []

    async def main():
        return await duo2.run(task, "t-direct", sessions=engine, note=lambda k, d: notes.append((k, d)), patterns=None,
                              deadline=time.monotonic() + 60, recall=K.Recall(knowledge, retrieve=True, record=True),
                              late=lambda k, d: late.append((k, d)))
    answer, details = asyncio.run(main())
    assert answer.answer.startswith("It is a SwiftUI app")
    assert engine.prompts[0]["agent"] == "aethyros-direct" and not engine.prompts[0].get("system")
    assert "Aethyros" not in engine.prompts[0]["text"] and not engine.brains
    assert dict(notes)["duo.session"]["direct"] is True and dict(notes)["duo.released"]["direct"] is True
    assert not {"duo.recall", "duo.signal", "duo.learning"} & set(kinds(notes)) and not late


def test_direct_is_only_for_the_worker_without_a_brain():
    with pytest.raises(ValueError):
        Task(objective="x", model=Y, brain=X, strategy="duo", supervision="direct")
    with pytest.raises(ValueError):
        Task(objective="x", model=Y, strategy="adaptive", supervision="direct")
