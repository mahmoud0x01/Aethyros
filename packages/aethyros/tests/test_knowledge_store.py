"""Aethyros knowledge against PostgreSQL (duo-v4): saving, recognizing by subject, by words, superseding,
scoping to the principal, deletion, and learning events appended after a task ended.

Needs AETHYROS_TEST_KNOWLEDGE_DSN: an empty database it may migrate (the full suite's private PostgreSQL works)."""
import asyncio
import os
from uuid import uuid4

import pytest

from aethyros import knowledge as K
from aethyros.storage import Store

DSN = os.getenv("AETHYROS_TEST_KNOWLEDGE_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="needs AETHYROS_TEST_KNOWLEDGE_DSN")


@pytest.fixture
def store():
    s = Store(DSN)
    s.migrate()
    with s.connect() as db:
        db.execute("DELETE FROM aethyros_knowledge")
    return s


def test_a_project_is_found_by_its_path_its_parent_a_file_inside_it_or_its_name(store):
    k = K.Knowledge(store, "local")
    pid = k.add("knowledge", "The fork", "An OpenCode fork with a Python service and a SwiftUI app.",
                subject="/Users/dev/projects/acme-app", anchors=["/Users/dev/projects/acme-app"], session="s1")
    for wanted, rel in [(["/Users/dev/projects/acme-app"], "same"), (["/Users/dev/projects"], "contains"),
                        (["/Users/dev/projects/acme-app/packages/aethyros/api.py"], "inside"), (["acme-app"], "name")]:
        found = k.by_anchor(wanted)
        assert [(r["id"], m) for r, m, _ in found] == [(pid, rel)]
    assert k.by_anchor(["/Users/dev/projects/acme-app"], exclude_session="s1") == []
    assert K.Knowledge(store, "someone-else").by_anchor(["/Users/dev/projects/acme-app"]) == []


def test_similar_work_is_found_by_shared_words_and_unrelated_work_is_not(store):
    k = K.Knowledge(store, "local")
    tid = k.add("technique", "CBC padding oracle", "Flip bytes of the previous ciphertext block and watch the padding error.",
                subject="padding oracle attack", applies="CTF crypto challenge with CBC encryption and an error oracle")
    k.add("technique", "Rebuild the Swift package", "Delete .build and run swift build again.", applies="Swift build cache errors")
    found = k.by_text("solve this crypto ctf challenge: the server decrypts CBC tokens and reports padding errors")
    assert [r["id"] for r, _, _ in found] == [tid]
    assert k.by_text("bake sourdough bread") == []


def test_contextual_recall_checks_transferable_principles_without_inheriting_sibling_knowledge(store):
    from pathlib import Path

    home = Path.home()
    current, sibling = (str(home / "projects" / part) for part in ("orders", "warehouse"))
    k = K.Knowledge(store, "local", project=current, contextual=True)
    previous = k.add("knowledge", "Warehouse reservations", "The warehouse reservation retry worker lives in stock.py.",
                     subject=sibling, anchors=[sibling])
    k.add("knowledge", "Old home summary", "All kinds of completely unrelated information.", subject=str(home), anchors=[str(home)])
    abstraction = k.add("abstraction", "Key reservation retries", "Make reservation retries idempotent by recording the first result.",
                        applies="idempotent reservation retries", anchors=[sibling])
    assert k.by_anchor([str(home), str(home / "projects")]) == []
    assert [r["id"] for r, _, _ in k.by_anchor([sibling])] == [previous]
    assert [r["id"] for r, _, _ in k.by_text("Implement idempotent reservation retries")] == [abstraction]
    assert k.by_text("Fix the color of warehouse icons") == []


def test_an_update_supersedes_the_old_memory_and_deletion_removes_it(store):
    k = K.Knowledge(store, "local")
    old = k.add("knowledge", "App v1", "The app before the refactor, with its old layout.", subject="/srv/app", anchors=["/srv/app"])
    new = k.add("knowledge", "App v2", "The app after the refactor, with the service split out.", subject="/srv/app",
                anchors=["/srv/app"], replaces=old)
    assert [r["id"] for r, _, _ in k.by_anchor(["/srv/app"])] == [new]
    assert [m["id"] for m in k.listing()] == [new]
    assert k.listing(q="/srv/app")[0]["id"] == new
    k.used([new])
    assert k.get([new])[0]["uses"] == 1
    assert K.Knowledge(store, "someone-else").delete(new) is False
    assert k.delete(new) is True and k.listing() == []


def test_learning_events_are_appended_after_the_task_ended_and_nothing_else_is(store):
    tid = f"kt-{uuid4()}"
    with store.connect() as db:
        db.execute("""INSERT INTO aethyros_tasks(id, request_key, input, principal, status, result)
                      VALUES (%s, %s, '{}', 'local', 'COMPLETED', '{}')""", (tid, tid))
    store.note(tid, "duo.memory.saved", {"id": 1})              # the regular route refuses after the end
    store.note_late(tid, "duo.memory.saved", {"id": 2})
    store.note_late(tid, "duo.released", {"by": "worker"})       # not a learning event: refused
    with store.connect() as db:
        rows = db.execute("SELECT kind, detail FROM aethyros_events WHERE task_id=%s ORDER BY seq", (tid,)).fetchall()
    assert [(r["kind"], r["detail"]) for r in rows] == [("duo.memory.saved", {"id": 2})]


@pytest.fixture
def api(store, tmp_path, monkeypatch):
    import httpx
    from fastapi.testclient import TestClient
    from aethyros.api import app
    monkeypatch.setenv("AETHYROS_DATABASE_URL", DSN)
    monkeypatch.setenv("AETHYROS_TOKEN", "t" * 32)
    monkeypatch.setenv("AETHYROS_TOKENS", "second:" + "s" * 32)
    monkeypatch.setenv("AETHYROS_SERVER_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("AETHYROS_SERVER_PASSWORD", "x")
    with store.connect() as db:
        row = db.execute("SELECT directory FROM aethyros_workspace").fetchone()
    workspace = row["directory"] if row else str(tmp_path)        # the database is bound to its first workspace
    os.makedirs(workspace, exist_ok=True)
    monkeypatch.setenv("AETHYROS_WORKSPACE", workspace)
    engine = httpx.MockTransport(lambda request: httpx.Response(200, json=[]))
    with TestClient(app(engine_transport=engine)) as client:
        yield client


def headers(who="t"):
    return {"Authorization": "Bearer " + who * 32}


def test_the_memory_routes_list_search_and_forget_per_principal(store, api):
    k = K.Knowledge(store, "local")
    pid = k.add("knowledge", "The fork", "An OpenCode fork with a Python service and a SwiftUI app.",
                subject="/Users/me/fork", anchors=["/Users/me/fork"])
    k.add("episode", "Asked about the fork", "The user asked what the fork is.")
    listed = api.get("/v1/aethyros/memory", headers=headers()).json()["memories"]
    assert {m["kind"] for m in listed} == {"knowledge", "episode"}
    found = api.get("/v1/aethyros/memory", params={"q": "/Users/me/fork/src"}, headers=headers()).json()["memories"]
    assert found[0]["id"] == pid and found[0]["match"] == "inside" and "SwiftUI" in found[0]["body"]
    assert api.get("/v1/aethyros/memory", headers=headers("s")).json()["memories"] == []
    assert api.delete(f"/v1/aethyros/memory/{pid}", headers=headers("s")).status_code == 404
    assert api.delete(f"/v1/aethyros/memory/{pid}", headers=headers()).status_code == 204
    assert api.get("/v1/aethyros/memory", params={"kind": "knowledge"}, headers=headers()).json()["memories"] == []


def test_help_reaches_the_only_running_aethyros_turn_of_the_principal(store, api):
    from aethyros.control import REGISTRY, Control
    assert api.post("/v1/duo/help", json={"question": "how?"}, headers=headers()).status_code == 409
    tid = f"kt-{uuid4()}"
    with store.connect() as db:
        db.execute("INSERT INTO aethyros_tasks(id, request_key, input, principal, status) VALUES (%s,%s,'{}','local','RUNNING')",
                   (tid, tid))
    asked = []
    control = REGISTRY[tid] = Control(lambda k, d: None)
    def help_hook(question, tried):
        asyncio.get_running_loop()
        asked.append((question, tried))
    control.help_hook = help_hook
    control.aethyros_hook = lambda text: help_hook(text, "")
    try:
        assert api.post("/v1/duo/help", json={"question": "how?"}, headers=headers("s")).status_code == 409
        reply = api.post("/v1/duo/help", json={"question": "how do I decrypt it?", "tried": "brute force"}, headers=headers())
        assert reply.status_code == 202 and reply.json() == {"task": tid} and asked == [("how do I decrypt it?", "brute force")]
        sidebar = api.post(f"/v1/tasks/{tid}/messages", json={"text": "How is the task going?", "to": "aethyros"}, headers=headers())
        assert sidebar.status_code == 202 and asked[-1] == ("How is the task going?", "")
    finally:
        REGISTRY.pop(tid, None)
        with store.connect() as db:
            db.execute("UPDATE aethyros_tasks SET status='FAILED' WHERE id=%s", (tid,))


def test_the_status_route_reports_each_part(store, api):
    reply = api.get("/v1/status", headers=headers())
    assert reply.status_code == 200
    parts = reply.json()["parts"]
    assert parts["database"]["state"] == "up" and parts["service"]["state"] == "up"
    assert parts["engine"]["state"] == "down"           # the test engine answers nothing useful
    assert reply.json()["ok"] is False
