"""Phase 8 against the real service (fixture model): scope permissions, server-side evaluation from hashed inputs,
evaluation immutability, rate limits, observe-only real-use records, migrations, correlation IDs and redaction."""
import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4

import httpx
import psycopg
import pytest
from psycopg.rows import dict_row

from aethyros import policy
from aethyros.storage import Store

PACKAGE = Path(__file__).resolve().parents[1]
MODEL = {"providerID": "halo-fixture", "modelID": "halo-stream-fixture"}
INPUTS = {"items": "eval/records-v3.json", "declaration": "eval/policy-learning-v1.json",
          "rubric_patch": "eval/records-v3-rubric-r1.json",
          "training_1": "eval/runs/training-1.json",
          "training_2": "eval/runs/training-2.json",
          "holdout_runs": "eval/runs/holdout.json"}


@pytest.fixture(scope="module")
def env():
    path = os.getenv("AETHYROS_TEST_CONNECTION")
    if not path:
        pytest.skip("set AETHYROS_TEST_CONNECTION to an isolated fixture deployment")
    return json.loads(Path(path).read_text())


@pytest.fixture(scope="module")
def client(env):
    with httpx.Client(base_url=env["AETHYROS_URL"], headers={"Authorization": "Bearer " + env["AETHYROS_TOKEN"]},
                      trust_env=False, timeout=120) as h:
        yield h


@pytest.fixture(scope="module")
def second(env):
    extra = os.getenv("AETHYROS_TOKENS", "")
    if not extra.startswith("second:"):
        pytest.skip("a second principal token is needed (AETHYROS_TOKENS)")
    with httpx.Client(base_url=env["AETHYROS_URL"], headers={"Authorization": "Bearer " + extra.split(":", 1)[1]},
                      trust_env=False, timeout=30) as h:
        yield h


@pytest.fixture(scope="module")
def db():
    if os.getenv("AETHYROS_TEST_PRIVATE_DATABASE") != "1":
        pytest.skip("direct database checks need the private test database")
    with psycopg.connect(os.environ["AETHYROS_DATABASE_URL"], row_factory=dict_row, autocommit=True) as conn:
        yield conn


def auto(client, scope, objective="Which door does badge B-7 open?"):
    return client.post("/v1/tasks", json={"objective": objective, "model": MODEL, "strategy": "auto", "policy_scope": scope,
                                          "sources": [{"id": "a", "text": "Badge B-7 opens door 3."}]},
                       headers={"Idempotency-Key": str(uuid4())})


def finish(client, task):
    import time
    for _ in range(300):
        r = client.get(task["status_url"] + "/result")
        if r.status_code == 200:
            return r.json()
        time.sleep(.1)
    pytest.fail("no terminal response")


# ---- 8.04 scope permissions -----------------------------------------------------------------------------------------

def test_naming_a_scope_is_not_permission_to_use_it(client, second, db):
    scope = f"restricted-{uuid4().hex[:6]}"
    assert auto(second, scope).status_code == 404                                  # no grant: refused, as unknown
    assert second.get("/v1/policies/active", params={"scope": scope}).status_code == 404
    assert second.get("/v1/policies/history", params={"scope": scope}).status_code == 404
    assert auto(second, "default").status_code == 202                              # the default scope needs no grant
    assert auto(client, scope).status_code == 202                                  # the owner uses every scope
    refusals = db.execute("SELECT action, principal, detail FROM aethyros_access_audit WHERE scope=%s ORDER BY id", (scope,)).fetchall()
    assert [r["action"] for r in refusals] == ["refused"] * 3 and refusals[0]["detail"] == {"use": "task"}
    # Only the owner grants, only to a configured principal, never for the owner itself.
    assert second.put(f"/v1/scopes/{scope}/grants/second", json={"actor": "x"}).status_code == 403
    assert client.put(f"/v1/scopes/{scope}/grants/nobody", json={"actor": "qa"}).status_code == 422
    assert client.put(f"/v1/scopes/{scope}/grants/local", json={"actor": "qa"}).status_code == 422
    assert client.put(f"/v1/scopes/{scope}/grants/second", json={"actor": "qa"}).json()["changed"] is True
    assert auto(second, scope).status_code == 202
    assert second.get("/v1/policies/active", params={"scope": scope}).status_code == 200
    assert scope in second.get("/v1/scopes").json()["scopes"]
    assert client.delete(f"/v1/scopes/{scope}/grants/second", params={"actor": "qa"}).json()["changed"] is True
    assert auto(second, scope).status_code == 404
    trail = [a for a in client.get("/v1/scopes").json()["audit"] if a["scope"] == scope]
    assert {a["action"] for a in trail} >= {"grant", "revoke", "refused"}
    with pytest.raises(psycopg.errors.RaiseException):
        db.execute("DELETE FROM aethyros_access_audit WHERE scope=%s", (scope,))  # the audit is append-only


def test_active_policies_are_listed_only_in_permitted_scopes(client, second):
    scope = f"hidden-{uuid4().hex[:6]}"
    key = client.post("/v1/policies", json={"name": f"h-{uuid4().hex[:6]}", "mapping": {"*": "direct", "question_answering/few": "adaptive"},
                                            "actor": "qa"}).json()["key"]
    client.post(f"/v1/policies/{key}/evaluation", json={"actor": "qa", "report": {"passed": True, "outcome": "pass",
                "guardrails": [], "candidate": {"*": "direct", "question_answering/few": "adaptive"}}})
    client.post(f"/v1/policies/{key}/approve", json={"actor": "qa", "rationale": "fixture"})
    client.post(f"/v1/policies/{key}/activate", json={"actor": "qa", "scope": scope, "confirm": key})
    assert scope in {a["scope"] for a in client.get("/v1/policies").json()["active"]}
    assert scope not in {a["scope"] for a in second.get("/v1/policies").json()["active"]}


# ---- Priority 3 server-side evaluation ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def stored(client):
    hashes = {}
    for name, path in INPUTS.items():
        kind = "runs" if name.startswith("training") or name == "holdout_runs" else name
        raw = (PACKAGE / path).read_bytes()
        r = client.put(f"/v1/evaluation-inputs/{kind}", params={"actor": "qa"}, content=raw)
        assert r.status_code == 201, r.text
        assert r.json()["sha256"] == hashlib.sha256(raw).hexdigest()
        hashes[name] = r.json()["sha256"]
    return {"declaration": hashes["declaration"], "items": hashes["items"], "rubric_patch": hashes["rubric_patch"],
            "training_runs": [hashes["training_1"], hashes["training_2"]], "holdout_runs": hashes["holdout_runs"]}


def create(client, mapping):
    return client.post("/v1/policies", json={"name": f"srv-{uuid4().hex[:6]}", "mapping": mapping, "actor": "qa"}).json()["key"]


DECISION_FIELDS = ("candidate", "active", "outcome", "passed", "guardrails", "changes_from_active", "sets",
                   "coverage_and_drift", "paired_against_active", "declaration")


@pytest.mark.parametrize("name,mapping", [
    ("candidate", {"*": "direct"}),
    ("seeded_regression", {"*": "adaptive-deep"}),
    ("exploratory", {"*": "direct", "question_answering/many": "adaptive-reserve"}),
])
def test_the_service_reproduces_the_phase7_evaluations_from_hashed_inputs(client, stored, name, mapping):
    key = create(client, mapping)
    row = client.post(f"/v1/policies/{key}/evaluate", json={"actor": "qa", **stored})
    assert row.status_code == 200, row.text
    report = client.get(f"/v1/policies/{key}").json()["evaluation"]
    phase7 = json.loads((PACKAGE / f"docs/parity/phase7/evaluation-{name}.json").read_text())
    for field in DECISION_FIELDS:
        assert json.loads(json.dumps(report[field])) == json.loads(json.dumps(phase7[field])), field
    assert report["computed_by"] == "server" and report["completeness"]["present"] == 64
    assert report["inputs"]["holdout_runs_sha256"] == phase7["inputs"]["holdout_runs_sha256"]
    assert report["inputs"]["declaration_sha256"] == phase7["inputs"]["declaration_sha256"]
    assert report["inputs"]["rubric_patch_sha256"] == phase7["inputs"]["rubric_patch_sha256"]
    assert row.json()["state"] == {"candidate": "EVALUATING", "seeded_regression": "REJECTED", "exploratory": "EVALUATING"}[name]


def test_a_server_evaluation_is_what_an_approval_cites_and_it_never_changes(client, stored, db):
    key = create(client, {"*": "direct", "question_answering/many": "adaptive-reserve"})
    client.post(f"/v1/policies/{key}/evaluate", json={"actor": "qa", **stored}).raise_for_status()
    approved = client.post(f"/v1/policies/{key}/approve", json={"actor": "qa", "rationale": "server evaluation passed"})
    assert approved.json()["state"] == "APPROVED"
    audit = client.get(f"/v1/policies/{key}").json()["audit"]
    approval = next(a for a in audit if a["action"] == "approve")
    assert approval["detail"]["evaluation_source"] == "server" and approval["detail"]["evaluation_id"]
    # Same inputs, same report: the stored report hash is reproducible.
    again = create(client, {"*": "direct", "question_answering/many": "adaptive-reserve"})
    client.post(f"/v1/policies/{again}/evaluate", json={"actor": "qa", **stored}).raise_for_status()
    hashes = db.execute("SELECT policy_key, report_sha256 FROM aethyros_evaluations WHERE policy_key = ANY(%s)", ([key, again],)).fetchall()
    assert len({h["report_sha256"] for h in hashes}) == 1 and len(hashes) == 2
    # Neither the policy's evaluation nor the stored computation can be replaced or removed.
    with pytest.raises(psycopg.errors.RaiseException):
        db.execute("UPDATE aethyros_policies SET evaluation = jsonb_set(evaluation, '{outcome}', '\"tampered\"') WHERE key=%s", (key,))
    with pytest.raises(psycopg.errors.RaiseException):
        db.execute("UPDATE aethyros_evaluations SET report='{}' WHERE policy_key=%s", (key,))
    with pytest.raises(psycopg.errors.RaiseException):
        db.execute("DELETE FROM aethyros_eval_inputs WHERE sha256=%s", (stored["items"],))
    # A second evaluation of the same policy is refused by state: the first one stands.
    assert client.post(f"/v1/policies/{key}/evaluate", json={"actor": "qa", **stored}).status_code == 409


def test_missing_runs_or_undeclared_inputs_cannot_approve(client, stored):
    runs = json.loads((PACKAGE / INPUTS["holdout_runs"]).read_text())
    runs["runs"] = runs["runs"][:-1]
    short = client.put("/v1/evaluation-inputs/runs", params={"actor": "qa"}, content=json.dumps(runs).encode()).json()["sha256"]
    key = create(client, {"*": "direct", "question_answering/many": "adaptive-reserve"})
    refused = client.post(f"/v1/policies/{key}/evaluate", json={"actor": "qa", **stored, "holdout_runs": short})
    assert refused.status_code == 422 and "missing" in refused.json()["detail"]
    detail = client.get(f"/v1/policies/{key}").json()
    assert detail["state"] == "DRAFT" and detail["audit"][-1]["action"] == "evaluation_refused"
    swapped = client.post(f"/v1/policies/{key}/evaluate",
                          json={"actor": "qa", **stored, "training_runs": stored["training_runs"][::-1]})
    assert swapped.status_code == 422 and "declared" in swapped.json()["detail"]
    unknown = client.post(f"/v1/policies/{key}/evaluate", json={"actor": "qa", **stored, "items": "0" * 64})
    assert unknown.status_code == 422
    assert client.get(f"/v1/policies/{key}").json()["state"] == "DRAFT"
    # A stored input is typed: a declaration cannot stand in for items.
    assert client.put("/v1/evaluation-inputs/items", params={"actor": "qa"},
                      content=(PACKAGE / INPUTS["declaration"]).read_bytes()).status_code == 422


def test_approval_without_a_server_evaluation_is_refused_in_production(db, monkeypatch):
    monkeypatch.delenv("AETHYROS_ALLOW_SUBMITTED_EVALUATIONS", raising=False)
    with db.transaction():
        key = policy.create(db, "qa [local]", f"sub-{uuid4().hex[:6]}", {"*": "adaptive"})["key"]
        policy.record_evaluation(db, key, "qa [local]", {"passed": True, "outcome": "pass", "guardrails": [],
                                                         "candidate": {"*": "adaptive"}})
        with pytest.raises(PermissionError):
            policy.approve(db, key, "qa [local]", "a submitted report")
    # An incomplete report is recorded as a rejection, whatever it says about itself.
    with db.transaction():
        key = policy.create(db, "qa [local]", f"inc-{uuid4().hex[:6]}", {"*": "adaptive"})["key"]
        row = policy.record_evaluation(db, key, "qa [local]", {"passed": True, "outcome": "pass", "guardrails": [],
                                       "candidate": {"*": "adaptive"}, "completeness": {"planned_holdout_runs": 64, "present": 63}})
        assert row["state"] == "REJECTED"


def test_evaluation_routes_are_rate_limited(second):
    codes = [second.put("/v1/evaluation-inputs/items", params={"actor": "x"}, content=b"{}").status_code for _ in range(31)]
    assert codes[:30] == [403] * 30 and codes[30] == 429


# ---- Priority 2 observe-only real-use records ------------------------------------------------------------------------

def test_terminal_tasks_leave_a_minimized_observation(client, second):
    sentinel = f"SENTINEL-{uuid4().hex}"
    task = client.post("/v1/tasks", json={"objective": f"Which door does badge {sentinel} open?", "model": MODEL,
                                          "strategy": "direct", "sources": [{"id": "a", "text": f"{sentinel} opens door 3."}]},
                       headers={"Idempotency-Key": str(uuid4())}).json()
    assert finish(client, task)["status"] == "COMPLETED"
    rows = client.get("/v1/observations", params={"limit": 1000}).json()
    mine = next(o for o in rows["observations"] if o["task_id"] == task["id"])
    assert rows["observe_only"] is True and sentinel not in json.dumps(mine)
    assert mine["selection"]["requested"] == "direct" and mine["completion"]["status"] == "COMPLETED"
    assert mine["features"]["records"] == 1 and mine["features"]["objective_chars_bucket"] >= 64
    assert mine["cost"]["calls"] >= 1 and "latency_ms" in mine["cost"] and mine["assessment"] is None
    # Another principal neither sees nor assesses it, and cannot export everyone's records.
    assert task["id"] not in {o["task_id"] for o in second.get("/v1/observations").json()["observations"]}
    assert second.post(f"/v1/observations/{task['id']}/assessment",
                       json={"assessor": "x", "method": "m", "outcome": "correct"}).status_code == 404
    assert second.get("/v1/observations", params={"all": True}).status_code == 403
    assert second.get("/v1/observations/sufficiency").status_code == 403
    made = client.post(f"/v1/observations/{task['id']}/assessment",
                       json={"assessor": "qa", "method": "manual check against the record", "outcome": "correct",
                             "unsupported_claims": 0})
    assert made.status_code == 201
    listed = next(o for o in client.get("/v1/observations", params={"limit": 1000}).json()["observations"] if o["task_id"] == task["id"])
    assert listed["assessment"]["outcome"] == "correct" and listed["assessment"]["assessor"] == "qa [local]"
    assert client.get("/v1/observations/sufficiency").json()["assessed"] >= 1


def test_observations_are_observe_only():
    # No selection or policy code reads the observation tables.
    for name in ("policy.py", "adaptive.py", "engine.py", "operations.py"):
        assert "aethyros_observations" not in (PACKAGE / "aethyros" / name).read_text()


def test_an_auto_task_observation_records_its_pinned_selection(client):
    task = auto(client, "default").json()
    finish(client, task)
    row = next(o for o in client.get("/v1/observations", params={"limit": 1000}).json()["observations"] if o["task_id"] == task["id"])
    assert row["selection"]["requested"] == "auto" and row["selection"]["chosen"] == "direct"
    assert row["selection"]["scope"] == "default" and row["features"]["cell"] == "question_answering/few"


# ---- 8.09 migrations, 8.07 correlation and metrics, 8.06 redaction ------------------------------------------------

def test_the_schema_ledger_refuses_changed_or_newer_schemas(client, db):
    assert client.get("/ready").json()["schema"] == ["001.sql", "002.sql", "003.sql", "004.sql", "005.sql"]
    store = Store(os.environ["AETHYROS_DATABASE_URL"])
    store.migrate()                                                                # idempotent on an unchanged schema
    db.execute("INSERT INTO aethyros_schema_migrations(name, sha256) VALUES('999.sql', 'x')")
    try:
        with pytest.raises(RuntimeError, match="newer release"):
            store.migrate()
    finally:
        db.execute("DELETE FROM aethyros_schema_migrations WHERE name='999.sql'")
    original = db.execute("SELECT sha256 FROM aethyros_schema_migrations WHERE name='001.sql'").fetchone()["sha256"]
    db.execute("UPDATE aethyros_schema_migrations SET sha256='changed' WHERE name='001.sql'")
    try:
        with pytest.raises(RuntimeError, match="changed after it was applied"):
            store.migrate()
    finally:
        db.execute("UPDATE aethyros_schema_migrations SET sha256=%s WHERE name='001.sql'", (original,))


def test_backup_restores_every_table_exactly_into_a_new_database(client, db, tmp_path):
    from aethyros import ops
    url = os.environ["AETHYROS_DATABASE_URL"]
    name = f"restore_{uuid4().hex[:8]}"
    db.execute(f"CREATE DATABASE {name}")
    target = url.replace("/postgres?", f"/{name}?")
    try:
        manifest = ops.backup(url, tmp_path / "backup")
        assert manifest["tables"]["aethyros_tasks"]["rows"] > 0 and manifest["tables"]["aethyros_policy_audit"]["rows"] > 0
        assert oct((tmp_path / "backup").stat().st_mode & 0o777) == "0o700"
        result = ops.restore(target, tmp_path / "backup")
        assert result["restored"] == len(manifest["tables"])
        status = ops.status(target)
        assert status["schema"] == manifest["schema"]
        assert all(status["tables"][t] == m["rows"] for t, m in manifest["tables"].items())
        # The append-only rules hold in the restored database too.
        with psycopg.connect(target, autocommit=True) as restored:
            with pytest.raises(psycopg.errors.RaiseException):
                restored.execute("DELETE FROM aethyros_policy_audit")
            # Sequences continue after the restored rows.
            restored.execute("INSERT INTO aethyros_access_audit(action, actor) VALUES('restore-check', 'qa')")
        # A second restore into a database that already has Aethyros tables is refused.
        with pytest.raises(SystemExit, match="without Aethyros tables"):
            ops.restore(target, tmp_path / "backup")
        # A tampered backup file is refused before anything is written.
        copy = tmp_path / "backup" / "aethyros_tasks.copy"
        copy.write_bytes(copy.read_bytes() + b"")
        (tmp_path / "backup" / "aethyros_policies.copy").write_bytes(b"tampered\n")
        with pytest.raises(SystemExit, match="does not match its manifest"):
            ops.restore(target, tmp_path / "backup")
    finally:
        db.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


def test_requests_carry_a_correlation_id_and_metrics_are_owner_only(client, second):
    r = client.get("/v1/operations", headers={"X-Request-ID": "qa-correlation-1"})
    assert r.headers["X-Request-ID"] == "qa-correlation-1"
    assert len(client.get("/v1/operations", headers={"X-Request-ID": "bad id with spaces"}).headers["X-Request-ID"]) == 32
    metrics = client.get("/v1/metrics").json()
    assert metrics["calls_with_usage"] >= 0 and set(metrics["tokens"]) == {"input", "output", "reasoning"}
    assert metrics["billed_cost"] is None
    assert second.get("/v1/metrics").status_code == 403


def test_secrets_never_reach_the_database_or_the_log(env, client, db):
    sentinel = f"SENTINEL-{uuid4().hex}"
    task = client.post("/v1/tasks", json={"objective": f"Is {sentinel} listed?", "model": MODEL, "strategy": "direct",
                                          "sources": [{"id": "a", "text": "No list."}]}, headers={"Idempotency-Key": str(uuid4())}).json()
    finish(client, task)
    secrets_ = [env["AETHYROS_TOKEN"], env["AETHYROS_SERVER_PASSWORD"], os.environ["AETHYROS_TOKENS"].split(":", 1)[1]]
    tables = [r["table_name"] for r in db.execute("SELECT table_name FROM information_schema.tables "
                                                  "WHERE table_schema='public' AND table_name LIKE 'aethyros_%'")]
    for table in tables:
        if table == "aethyros_eval_inputs":
            continue                                                               # stored repository documents
        dump = db.execute(f"SELECT coalesce(string_agg(t::text, '\n'), '') AS s FROM {table} AS t").fetchone()["s"]
        for secret in secrets_:
            assert secret not in dump, table
    log = (Path(os.environ["HOME"]) / "stack.log").read_text(errors="replace")
    for secret in [*secrets_, sentinel]:
        assert secret not in log
    access = [json.loads(line) for line in log.splitlines() if line.startswith('{"at"') and '"event": "http"' in line]
    assert access and all(set(a) == {"at", "event", "request_id", "principal", "method", "route", "status", "ms"} for a in access)
    assert any(a["route"] == "/v1/tasks/{id}/result" for a in access)
