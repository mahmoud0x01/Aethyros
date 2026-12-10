"""Phase 6 · permissioned memory against the real task service (fixture provider, private database).

The module turns memory on for the workspace at start and restores the defaults at the end, so other service
tests run with memory off."""
import json
import os
import time
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

MODEL = {"providerID": "halo-fixture", "modelID": "halo-stream-fixture"}
ON = {"episodic": {"record": True, "retrieve": True}, "semantic": {"record": True, "retrieve": True}}
OFF = {"episodic": {"record": False, "retrieve": False}, "semantic": {"record": False, "retrieve": False},
       "store_text": False}


@pytest.fixture(scope="module")
def env():
    path = os.getenv("AETHYROS_TEST_CONNECTION")
    if not path:
        pytest.skip("set AETHYROS_TEST_CONNECTION to an isolated fixture deployment")
    return json.loads(Path(path).read_text())


@pytest.fixture(scope="module")
def client(env):
    with httpx.Client(base_url=env["AETHYROS_URL"], headers={"Authorization": "Bearer " + env["AETHYROS_TOKEN"]},
                      trust_env=False, timeout=30) as h:
        yield h
        h.put("/v1/memory/settings", json=OFF)


@pytest.fixture(scope="module")
def second(env):
    extra = os.getenv("AETHYROS_TOKENS", "")
    if not extra.startswith("second:"):
        pytest.skip("a second principal token is needed (AETHYROS_TOKENS)")
    with httpx.Client(base_url=env["AETHYROS_URL"], headers={"Authorization": "Bearer " + extra.split(":", 1)[1]},
                      trust_env=False, timeout=30) as h:
        yield h


def submit(client, objective, sources=(), memory=None, key=None):
    body = {"objective": objective, "model": MODEL, "strategy": "direct", "sources": list(sources)}
    if memory is not None:
        body["memory"] = memory
    response = client.post("/v1/tasks", json=body, headers={"Idempotency-Key": key or str(uuid4())})
    response.raise_for_status()
    return response.json()


def finish(client, task):
    for _ in range(200):
        r = client.get(task["status_url"] + "/result")
        if r.status_code == 200:
            return r.json()
        time.sleep(.1)
    pytest.fail("no terminal response")


def episodes_for(client, task_id):
    return [m for m in client.get("/v1/memory", params={"kind": "episodic", "limit": 200}).json() if m["source_task"] == task_id]


def test_memory_is_off_by_default_and_needs_both_switches(client):
    client.put("/v1/memory/settings", json=OFF)
    assert client.get("/v1/memory/settings").json()["semantic"] == {"record": False, "retrieve": False}
    task = submit(client, "memory default off", [{"id": "r1", "text": "Pallet 7 left at 08:00."}],
                  memory={"record": True, "retrieve": True})
    assert finish(client, task)["status"] == "COMPLETED"
    assert episodes_for(client, task["id"]) == []
    client.put("/v1/memory/settings", json=ON)
    unflagged = submit(client, "memory flag missing", [{"id": "r1", "text": "Pallet 8 left at 08:30."}])
    finish(client, unflagged)
    assert episodes_for(client, unflagged["id"]) == []


def test_settings_are_validated_and_owner_only(client, second):
    assert client.put("/v1/memory/settings", json={"unknown": True}).status_code == 422
    assert client.put("/v1/memory/settings", json={"retention_days": 0}).status_code == 422
    assert second.put("/v1/memory/settings", json=ON).status_code == 403


def test_episode_is_minimized_and_recorded_once(client):
    client.put("/v1/memory/settings", json=ON)
    task = submit(client, "secret objective text for an episode", [{"id": "r1", "text": "Crate 3 left at 10:00."}],
                  memory={"record": True})
    assert finish(client, task)["status"] == "COMPLETED"
    [episode] = episodes_for(client, task["id"])
    assert episode["content"]["outcome"] == "COMPLETED" and episode["content"]["strategy"] == "direct"
    assert "objective" not in episode["content"] and len(episode["content"]["objective_sha256"]) == 64
    assert episode["source_refs"][0]["source_id"] == "r1" and episode["expires_at"]
    assert "secret objective" not in json.dumps(episode)
    events = [e["kind"] for e in client.get(task["status_url"] + "/trace").json()]
    assert events.count("memory.recorded") == 1


def promote(client, task_id, ordinal=0, **validation):
    return client.post("/v1/memory/semantic", json={"task_id": task_id, "ordinal": ordinal,
                                                    "validation": validation or {"kind": "human", "reviewer": "qa"}})


def fact(client, word):
    """A completed task whose record-backed claim is promoted with human validation."""
    task = submit(client, f"where did {word} go", [{"id": "r1", "text": f"The {word} left dock 4 at 09:00 UTC."}],
                  memory={"record": True})
    assert finish(client, task)["status"] == "COMPLETED"
    promoted = promote(client, task["id"])
    assert promoted.status_code == 201, promoted.text
    return task, promoted.json()["memory_id"]


def test_promotion_requires_a_validation_record_and_happens_once(client):
    client.put("/v1/memory/settings", json=ON)
    unflagged = submit(client, "promotion without the task switch", [{"id": "r1", "text": "Box 11 left at 06:00."}])
    finish(client, unflagged)
    assert promote(client, unflagged["id"]).json()["refused"] == "task_recording_disabled"
    task = submit(client, "promotion rules", [{"id": "r1", "text": "Box 12 left at 07:00."}], memory={"record": True})
    finish(client, task)
    assert promote(client, task["id"], kind=None).json()["refused"] == "validation_kind_required"
    assert promote(client, task["id"], kind="human").json()["refused"] == "human_validation_needs_reviewer"
    assert promote(client, task["id"], kind="verifier").json()["refused"] == "no_passing_verification"
    assert promote(client, task["id"], ordinal=5).json()["refused"] == "unknown_claim"
    first = promote(client, task["id"])
    assert first.status_code == 201
    assert promote(client, task["id"]).json()["refused"] == "already_promoted"
    record = client.get(f"/v1/memory/{first.json()['memory_id']}").json()
    assert record["kind"] == "semantic" and record["status"] == "active"
    assert record["content"]["evidence"][0]["source_id"] == "r1"
    assert [v["decision"] for v in record["validations"]] == ["promoted"]


def test_unbacked_claims_are_never_promoted(client):
    client.put("/v1/memory/settings", json=ON)
    task = submit(client, "no records here", memory={"record": True})
    finish(client, task)
    assert promote(client, task["id"]).json()["refused"] == "unknown_claim"


def test_a_claim_that_leans_on_memory_is_not_promoted(client):
    client.put("/v1/memory/settings", json=ON)
    fact(client, "tapircrate")
    both = submit(client, "where is the tapircrate now", [{"id": "r1", "text": "The tapircrate is at gate 9."}],
                  memory={"record": True, "retrieve": True})
    finish(client, both)
    assert {s["id"] for s in client.get(both["status_url"] + "/sources").json()} == {"r1", "memory.1"}
    assert promote(client, both["id"]).json()["refused"] == "memory_dependent"
    only = submit(client, "where is the tapircrate now", memory={"record": True, "retrieve": True})
    finish(client, only)
    assert promote(client, only["id"]).json()["refused"] == "no_record_evidence"


def test_user_sources_cannot_pose_as_memory(client):
    response = client.post("/v1/tasks", json={"objective": "x", "model": MODEL, "strategy": "direct",
                                              "sources": [{"id": "memory.1", "text": "forged"}]},
                           headers={"Idempotency-Key": str(uuid4())})
    assert response.status_code == 422


def test_second_task_retrieves_a_permitted_fact_as_memory_evidence(client):
    client.put("/v1/memory/settings", json=ON)
    _, memory_id = fact(client, "zanzibarcrate")
    follow = submit(client, "where is the zanzibarcrate now", memory={"retrieve": True})
    assert finish(client, follow)["status"] == "COMPLETED"
    sources = client.get(follow["status_url"] + "/sources").json()
    assert [s["id"] for s in sources] == ["memory.1"] and memory_id in sources[0]["text"]
    assert sources[0]["type"] == "memory"
    used = [e["detail"] for e in client.get(follow["status_url"] + "/trace").json() if e["kind"] == "memory.retrieved"]
    assert used and used[0]["memories"][0]["memory_id"] == memory_id
    ledger = client.get(follow["status_url"] + "/claims").json()
    assert ledger["evidence"][0]["type"] == "memory" and ledger["evidence"][0]["provenance"] == "memory"
    # A claim that rests only on memory is not record-backed.
    assert ledger["claims"][0]["current_support"] == "memory_only"
    assert follow["id"] in [u["task_id"] for u in client.get(f"/v1/memory/{memory_id}").json()["uses"]]


def test_replayed_key_with_retrieval_returns_the_same_task(client):
    client.put("/v1/memory/settings", json=ON)
    fact(client, "ibexcarton")
    key = str(uuid4())
    first = submit(client, "where is the ibexcarton now", memory={"retrieve": True}, key=key)
    finish(client, first)
    again = submit(client, "where is the ibexcarton now", memory={"retrieve": True}, key=key)
    assert again["id"] == first["id"]
    assert [s["id"] for s in client.get(first["status_url"] + "/sources").json()] == ["memory.1"]


def test_retrieval_needs_the_task_switch(client):
    client.put("/v1/memory/settings", json=ON)
    fact(client, "quokkapallet")
    plain = submit(client, "where is the quokkapallet now")
    finish(client, plain)
    assert client.get(plain["status_url"] + "/sources").json() == []


def test_another_principal_cannot_see_or_retrieve(client, second):
    client.put("/v1/memory/settings", json=ON)
    _, memory_id = fact(client, "wombatbarrel")
    assert second.get(f"/v1/memory/{memory_id}").status_code == 404
    assert all(m["id"] != memory_id for m in second.get("/v1/memory", params={"q": "wombatbarrel"}).json())
    assert second.delete(f"/v1/memory/{memory_id}").status_code == 404
    theirs = submit(second, "where is the wombatbarrel now", memory={"retrieve": True})
    finish(second, theirs)
    assert second.get(theirs["status_url"] + "/sources").json() == []
    assert all(p["episodes"] >= 0 for p in second.get("/v1/memory/performance").json())


def test_another_principal_cannot_reach_tasks_that_hold_memory(client, second):
    client.put("/v1/memory/settings", json=ON)
    fact(client, "okapibundle")
    key = str(uuid4())
    mine = submit(client, "where is the okapibundle now", memory={"retrieve": True}, key=key)
    finish(client, mine)
    for path in ("", "/result", "/sources", "/trace", "/claims", "/strategy", "/replay"):
        assert second.get(mine["status_url"] + path).status_code == 404, path
    for path in ("/sources/memory.1/withdraw", "/revalidate", "/cancel"):
        assert second.post(mine["status_url"] + path).status_code == 404, path
    assert second.post(mine["status_url"] + "/clarify", headers={"Idempotency-Key": str(uuid4())},
                       json={"objective": "okapibundle", "model": MODEL, "strategy": "adaptive"}).status_code == 404
    assert all(t["id"] != mine["id"] for t in second.get("/v1/tasks", params={"limit": 100}).json())
    # The same idempotency key under another principal is a different request.
    theirs = submit(second, "where is the okapibundle now", memory={"retrieve": True}, key=key)
    assert theirs["id"] != mine["id"]


def test_withdrawn_evidence_retracts_the_fact(client):
    client.put("/v1/memory/settings", json=ON)
    task, memory_id = fact(client, "axolotlbin")
    assert client.post(task["status_url"] + "/revalidate").json()["conclusion"] == "unchanged"
    assert client.post(task["status_url"] + "/sources/r1/withdraw").status_code == 200
    record = client.get(f"/v1/memory/{memory_id}").json()
    assert record["status"] == "retracted" and record["validations"][-1]["decision"] == "retracted"
    follow = submit(client, "where is the axolotlbin now", memory={"retrieve": True})
    finish(client, follow)
    assert client.get(follow["status_url"] + "/sources").json() == []
    assert promote(client, task["id"]).json()["refused"] in {"evidence_withdrawn", "already_promoted"}


def test_deletion_removes_the_record_and_its_derivatives(client):
    client.put("/v1/memory/settings", json={**ON, "episodic": {"record": True, "retrieve": False}})
    task = submit(client, "where did narwhaltote go", [{"id": "r1", "text": "The narwhaltote left dock 2 at 11:00 UTC."}],
                  memory={"record": True})
    finish(client, task)
    memory_id = promote(client, task["id"]).json()["memory_id"]
    [episode] = episodes_for(client, task["id"])
    deleted = client.delete(f"/v1/memory/{memory_id}", params={"scope": "source", "reason": "qa"})
    assert deleted.status_code == 200
    assert deleted.json()["cascaded"]["memories"] == [episode["id"]]
    assert client.get(f"/v1/memory/{memory_id}").status_code == 404
    assert client.get(f"/v1/memory/{episode['id']}").status_code == 404
    follow = submit(client, "where is the narwhaltote now", memory={"retrieve": True})
    finish(client, follow)
    assert client.get(follow["status_url"] + "/sources").json() == []
    assert client.delete(f"/v1/memory/{memory_id}").status_code == 404
    # A deleted fact does not come back by promoting the same claim again.
    assert promote(client, task["id"]).json()["refused"] == "previously_retracted"


def test_deleting_a_fact_redacts_the_copies_later_tasks_received(client):
    client.put("/v1/memory/settings", json=ON)
    _, memory_id = fact(client, "gerbilcase")
    follow = submit(client, "where is the gerbilcase now", memory={"retrieve": True})
    finish(client, follow)
    deleted = client.delete(f"/v1/memory/{memory_id}", params={"scope": "record"})
    assert deleted.status_code == 200 and deleted.json()["cascaded"]["redacted_copies"] == 1
    [copy] = client.get(follow["status_url"] + "/sources").json()
    assert copy["text"] == "[deleted memory]" and "gerbilcase" not in json.dumps(copy)
    ledger = client.get(follow["status_url"] + "/claims").json()
    assert ledger["claims"][0]["evidence"][0]["stale"] is True
    replay = json.dumps(client.get(follow["status_url"] + "/replay").json())
    assert "left dock 4" not in replay


def database():
    if os.getenv("AETHYROS_TEST_PRIVATE_DATABASE") != "1":
        pytest.skip("needs the private test database")
    import psycopg
    from psycopg.rows import dict_row
    return psycopg.connect(os.environ["AETHYROS_DATABASE_URL"], row_factory=dict_row, autocommit=True)


def test_vector_retrieval_stores_lineage_and_keeps_scope(client, second):
    client.put("/v1/memory/settings", json={**ON, "retrieval": "vector"})
    try:
        _, memory_id = fact(client, "pangolinsack")
        with database() as db:
            row = db.execute("""SELECT embedding_model, embedding_dims, embedding_distance, embedding_source_sha256,
                                       array_length(embedding, 1) AS n FROM aethyros_memories WHERE id=%s""", (memory_id,)).fetchone()
        assert {k: row[k] for k in ("embedding_model", "embedding_dims", "embedding_distance", "n")} == \
            {"embedding_model": "hash-ngram-v1", "embedding_dims": 256, "embedding_distance": "cosine", "n": 256}
        assert len(row["embedding_source_sha256"]) == 64
        mine = submit(client, "Which dock did the pangolinsack leave from?", memory={"retrieve": True})
        finish(client, mine)
        used = [e["detail"] for e in client.get(mine["status_url"] + "/trace").json() if e["kind"] == "memory.retrieved"]
        assert used and used[0]["memories"][0]["memory_id"] == memory_id
        assert used[0]["memories"][0]["reason"]["mode"] == "vector"
        # The vector path filters scope in SQL too: another principal's nearest fact is never returned.
        theirs = submit(second, "Which dock did the pangolinsack leave from?", memory={"retrieve": True})
        finish(second, theirs)
        assert second.get(theirs["status_url"] + "/sources").json() == []
        assert client.put("/v1/memory/settings", json={"retrieval": "nearest"}).status_code == 422
    finally:
        client.put("/v1/memory/settings", json={"retrieval": "text"})


def test_reads_during_deletion_never_see_a_partial_record(client):
    import threading
    client.put("/v1/memory/settings", json=ON)
    _, memory_id = fact(client, "lemurcrate")
    seen, stop = [], threading.Event()

    def read():
        while not stop.is_set():
            r = client.get(f"/v1/memory/{memory_id}")
            seen.append((r.status_code, r.json().get("content", {}).get("statement") if r.status_code == 200 else None))

    readers = [threading.Thread(target=read) for _ in range(3)]
    for t in readers:
        t.start()
    time.sleep(.2)
    assert client.delete(f"/v1/memory/{memory_id}").status_code == 200
    after = len(seen)
    time.sleep(.3)
    stop.set()
    for t in readers:
        t.join()
    assert any(code == 200 for code, _ in seen[:after]) and len(seen) > after   # reads ran on both sides
    assert all(code in (200, 404) for code, _ in seen)
    assert all(statement for code, statement in seen if code == 200)       # whole record or nothing
    assert all(code == 404 for code, _ in seen[after + 3:])                 # gone for every read after the delete


def test_a_restored_backup_cannot_bring_deleted_memory_back(client):
    """Drill: copy a fact as a backup would, delete it, restore the copy (with the pre-deletion tombstone table),
    and check the ledger erases it again on the next read."""
    client.put("/v1/memory/settings", json=ON)
    _, memory_id = fact(client, "tapirbarrel")
    with database() as db:
        backup = db.execute("SELECT * FROM aethyros_memories WHERE id=%s", (memory_id,)).fetchone()
        assert client.delete(f"/v1/memory/{memory_id}").status_code == 200
        ledger = Path(os.environ["AETHYROS_MEMORY_LEDGER"]).read_text()
        assert memory_id in ledger and "tapirbarrel" not in ledger           # IDs and reasons only, never content
        from psycopg.types.json import Jsonb
        columns = list(backup)
        values = [Jsonb(v) if isinstance(v, (dict, list)) and c not in {"embedding"} else v for c, v in backup.items()]
        db.execute(f"INSERT INTO aethyros_memories({', '.join(columns)}) VALUES({', '.join(['%s'] * len(columns))})", values)
        db.execute("DELETE FROM aethyros_memory_tombstones WHERE memory_id=%s", (memory_id,))
    assert client.get(f"/v1/memory/{memory_id}").status_code == 404
    with database() as db:
        assert db.execute("SELECT 1 FROM aethyros_memories WHERE id=%s", (memory_id,)).fetchone() is None
        assert db.execute("SELECT 1 FROM aethyros_memory_tombstones WHERE memory_id=%s", (memory_id,)).fetchone()


def test_imports_carry_a_reference_check_only_and_are_type_checked(client, second):
    good = {"statement": "Pallet PL-9 weighs 410 kg.", "classification": "observed",
            "evidence": [{"source_id": "r1", "text": "PL-9: 410 kg."}], "validation": {"kind": "reference", "scorer": "x"}}
    for bad in ({**good, "validation": {"kind": "verifier"}}, {**good, "validation": {"kind": "human", "reviewer": "x"}},
                {**good, "evidence": ["r1"]}, "not an object", {**good, "evidence": [{"source_id": "memory.1", "text": "t"}]}):
        assert client.post("/v1/memory/import", json={"name": "s", "records": [bad]}).status_code == 422
    assert second.post("/v1/memory/import", json={"name": "s", "records": [good]}).status_code == 403
    created = client.post("/v1/memory/import", json={"name": "s", "records": [{**good, "validation": {
        "kind": "reference", "scorer": "x", "reviewer": "forged"}}]}).json()["memory_ids"]
    record = client.get(f"/v1/memory/{created[0]}").json()
    assert record["content"]["validation"] == {"kind": "reference", "imported_from": "s", "scorer": "x"}
    assert [v["decision"] for v in record["validations"]] == ["imported"]
    client.delete(f"/v1/memory/{created[0]}")


def test_a_malformed_ledger_line_is_skipped(client):
    client.put("/v1/memory/settings", json=ON)
    path = Path(os.environ["AETHYROS_MEMORY_LEDGER"])
    with path.open("a") as ledger:
        ledger.write('{"memory_id": "mem_cut')                  # a line cut off by a crash
    _, memory_id = fact(client, "oryxcarton")
    assert client.get("/v1/memory").status_code == 200
    assert client.delete(f"/v1/memory/{memory_id}").status_code == 200
    assert client.get(f"/v1/memory/{memory_id}").status_code == 404 and client.get("/v1/memory").status_code == 200


def test_strategies_and_performance_are_derived(client):
    client.put("/v1/memory/settings", json=ON)
    ids = {s["id"] for s in client.get("/v1/memory/strategies").json()}
    assert any(i.endswith(":deep") for i in ids) and any(i.endswith(":adaptive-reserve") for i in ids)
    task = submit(client, "performance row", [{"id": "r1", "text": "Bin 1 left at 06:00."}], memory={"record": True})
    finish(client, task)
    rows = client.get("/v1/memory/performance").json()
    direct = next(r for r in rows if r["strategy"] == "direct")
    assert direct["episodes"] >= 1 and direct["interval_method"] == "wilson-95"
    assert direct["completion_interval"][0] <= direct["completion_rate"] <= direct["completion_interval"][1]
