"""Integration lane uses a real task service, a real staged OpenCode engine and the QA provider."""
import json
import os
from pathlib import Path
import time
from uuid import uuid4
import httpx
import pytest

@pytest.fixture(scope="module")
def client():
    path=os.getenv("AETHYROS_TEST_CONNECTION")
    if not path:
        pytest.skip("set AETHYROS_TEST_CONNECTION to an isolated fixture deployment")
    env=json.loads(Path(path).read_text())
    with httpx.Client(base_url=env["AETHYROS_URL"],headers={"Authorization":"Bearer "+env["AETHYROS_TOKEN"]},trust_env=False) as h:
        yield h

def admit(client,objective="fixture",key=None,**opts):
    body={"objective":objective,"model":{"providerID":"halo-fixture","modelID":"halo-stream-fixture"},"strategy":"direct",**opts}
    return client.post("/v1/tasks",json=body,headers={"Idempotency-Key":key or str(uuid4())})

def result(client,path):
    for _ in range(200):
        r=client.get(path+"/result")
        if r.status_code==200:
            return r.json()
        time.sleep(.1)
    pytest.fail("no terminal response")

def test_authentication(client):
    assert client.get("/ready",headers={"Authorization":"Bearer wrong"}).status_code==401
    assert client.get("/ready").status_code==200

def test_admission_replay_and_conflict(client):
    key=str(uuid4())
    first=admit(client,key=key)
    assert first.status_code==202
    path=first.json()["status_url"]
    assert admit(client,key=key).json()==first.json()
    assert admit(client,key=key,objective="changed").status_code==409
    assert result(client,path)["status"]=="COMPLETED"
    events=client.get(path+"/trace").json()
    assert [e["kind"] for e in events].count("dispatch.reserved")==1
    assert events[-1]["kind"]=="COMPLETED"
    assert client.get(path+"/trace",params={"after":events[-2]["seq"]}).json()==events[-1:]

def test_repair_charged_against_limit(client):
    path=admit(client,objective="invalid-output-test",max_dispatches=1).json()["status_url"]
    assert result(client,path)["status"]=="BUDGET_EXCEEDED"
    events=client.get(path+"/trace").json()
    assert [e["kind"] for e in events].count("attempt.started")==1
    # The call cap, named as such (a client must not confuse it with the time limit).
    assert events[-1]["detail"]["reason"]=="dispatch_cap" and events[-1]["detail"]["max_dispatches"]==1

def test_invalid_after_repair(client):
    path=admit(client,objective="invalid-output-test",max_dispatches=2).json()["status_url"]
    assert result(client,path)["status"]=="FAILED"
    events=client.get(path+"/trace").json()
    assert sum(e["kind"]=="attempt.started" for e in events)==2
    failed=[e["detail"] for e in events if e["kind"]=="validation.failed"]
    assert len(failed)==2 and all(f.get("rule") for f in failed)  # rule names only, never model text

def test_cancel_is_terminal_and_idempotent(client):
    path=admit(client,objective="slow-response-test").json()["status_url"]
    for _ in range(100):
        if any(e["kind"]=="attempt.started" for e in client.get(path+"/trace").json()): break
        time.sleep(.02)
    assert client.post(path+"/cancel").json()["status"]=="CANCELLED"
    assert client.post(path+"/cancel").json()["status"]=="CANCELLED"
    time.sleep(2.2)
    assert result(client,path)=={"status":"CANCELLED","result":None}

def test_unenforceable_constraint_rejected(client):
    assert admit(client,max_cost=0.04).status_code==422


def test_provider_limit_is_a_single_attempt(client):
    path=admit(client,objective="quota-test").json()["status_url"]
    assert result(client,path)["status"]=="FAILED"
    trace=client.get(path+"/trace").json()
    assert sum(e["kind"]=="attempt.started" for e in trace)==1
    assert trace[-1]["detail"]["error_type"]=="provider_quota"

def test_real_fixture_wire_limits(client):
    stats_url=os.environ.get("AETHYROS_FIXTURE_STATS")
    if not stats_url:
        pytest.skip("set AETHYROS_FIXTURE_STATS to inspect wire attempts")
    before=httpx.get(stats_url).json()
    if route() == "native":
        assert admit(client,max_output_tokens=128).status_code==422
    options = {"max_output_tokens":128} if route() == "bounded" else {}
    path=admit(client,max_model_calls=1,**options).json()["status_url"]
    assert result(client,path)["status"]=="COMPLETED"
    after=httpx.get(stats_url).json()
    sent=after[len(before):]
    assert len(sent)==1 and sent[0]["model"]=="halo-stream-fixture"
    if route()=="bounded":
        assert sent[0]["tool_count"]==0 and sent[0]["output_limit"]==128
    else:  # native session route: tools are advertised to the provider, the output cap is not enforceable
        assert sent[0]["tool_count"]>0
        assert client.get(path+"/trace").json()[1:] and any(e["kind"]=="attempt.started" and not e["detail"]["output_limit_enforced"] for e in client.get(path+"/trace").json())

def route():
    return json.loads(Path(os.environ["AETHYROS_TEST_CONNECTION"]).read_text()).get("AETHYROS_ROUTE","native")

@pytest.mark.skipif("AETHYROS_FIXTURE_STATS" not in os.environ,reason="needs fixture stats")
def test_tool_request_is_denied_after_one_upstream_request(client):
    if route()!="native":
        pytest.skip("native route only")
    stats_url=os.environ["AETHYROS_FIXTURE_STATS"]
    before=len(httpx.get(stats_url).json())
    path=admit(client,objective="tool-call-test",max_dispatches=2).json()["status_url"]
    assert result(client,path)["status"]=="FAILED"
    trace=client.get(path+"/trace").json()
    assert trace[-1]["detail"]["error_type"]=="tool_requested"
    assert sum(e["kind"]=="attempt.started" for e in trace)==1
    assert len(httpx.get(stats_url).json())-before==1

def test_scratch_sessions_are_removed(client):
    if route()!="native":
        pytest.skip("native route only")
    env=json.loads(Path(os.environ["AETHYROS_TEST_CONNECTION"]).read_text())
    path=admit(client).json()["status_url"]
    assert result(client,path)["status"]=="COMPLETED"
    with httpx.Client(base_url=env["AETHYROS_SERVER_URL"],auth=("aethyros",env["AETHYROS_SERVER_PASSWORD"]),trust_env=False,
                      headers={"x-aethyros-directory":env["AETHYROS_WORKSPACE"]}) as engine:
        for _ in range(50):
            leftover=[s for s in engine.get("/session").json() if s.get("title")=="[Aethyros internal] operation"]
            if not leftover: break
            time.sleep(.1)
        assert leftover==[]

@pytest.mark.parametrize("name,needed",[("pattern",2),("abstraction",2),("causal",1),("systems",1),("metacognition",1),("flexibility",1)])
def test_insufficient_input_asks_before_any_dispatch(client,name,needed):
    body={"objective":"Analyze","model":{"providerID":"halo-fixture","modelID":"halo-stream-fixture"},
          "strategy":"operation","operation":name,"sources":[{"id":f"S{i}","text":"record"} for i in range(needed-1)]}
    path=client.post("/v1/tasks",json=body,headers={"Idempotency-Key":str(uuid4())}).json()["status_url"]
    assert result(client,path)["status"]=="NEEDS_USER_INPUT"
    trace=client.get(path+"/trace").json()
    assert not any(e["kind"] in {"dispatch.reserved","attempt.started"} for e in trace)
    assert trace[-1]["detail"]["needed_sources"]==needed


@pytest.mark.parametrize("operation", [
    "pattern", "abstraction", "causal", "systems", "metacognition",
    "epistemic", "flexibility", "metareasoning",
])
def test_operation_times_out_without_repair(client, operation):
    path = admit(
        client, objective="slow-response-test", strategy="operation", operation=operation,
        sources=[{"id": "a", "text": "first record"}, {"id": "b", "text": "second record"}],
        duration_seconds=2,
    ).raise_for_status().json()["status_url"]
    assert result(client, path) == {"status": "BUDGET_EXCEEDED", "result": None}
    events = client.get(path + "/trace").raise_for_status().json()
    assert sum(event["kind"] == "attempt.started" for event in events) == 1
    assert not any(event["kind"] == "validation.failed" for event in events)
    # The time limit is reported as the time limit, with the limit that applied.
    stop = next(event for event in events if event["kind"] == "BUDGET_EXCEEDED")
    assert stop["detail"]["reason"] == "time_limit" and stop["detail"]["duration_seconds"] == 2


@pytest.mark.skipif("AETHYROS_FIXTURE_STATS" not in os.environ, reason="needs fixture stats")
@pytest.mark.parametrize("objective,sources,cap,status,requests", [
    ("What color is the parcel?", [{"id": "a", "text": "It is blue."}], 1, "COMPLETED", 1),
    ("Compare conflicting delivery records.", [{"id": "a", "text": "12:10"}, {"id": "b", "text": "12:40"}], 3, "COMPLETED", 3),
    ("Compare conflicting delivery records.", [{"id": "a", "text": "12:10"}], 1, "BUDGET_EXCEEDED", 0),
    ("Analyze this.", [], 3, "NEEDS_USER_INPUT", 0),
])
def test_adaptive_selects_and_accounts_for_actual_work(client, objective, sources, cap, status, requests):
    stats = os.environ["AETHYROS_FIXTURE_STATS"]
    before = len(httpx.get(stats).json())
    key = str(uuid4())
    options = dict(strategy="adaptive", sources=sources, max_dispatches=cap, key=key, objective=objective)
    path = admit(client, **options).raise_for_status().json()["status_url"]
    response = result(client, path)
    assert response["status"] == status
    assert admit(client, **options).json()["status_url"] == path
    events = client.get(path + "/trace").raise_for_status().json()
    assert events[-1]["kind"] == status
    profile, = [e["detail"] for e in events if e["kind"] == "CLASSIFYING"]
    assert profile["estimates"] == "heuristic" and profile["max_dispatches"] == cap
    rows = httpx.get(stats).json()[before:]
    assert len(rows) == requests
    assert sum(e["kind"] == "dispatch.reserved" for e in events) == requests
    if status == "NEEDS_USER_INPUT":
        assert events[-1]["detail"]["question"]
    if status == "BUDGET_EXCEEDED":
        assert events[-1]["detail"]["violations"] == [{"rule": "dispatch_cap", "required": 3, "available": 1}]
    if requests == 3:
        assert response["result"]["answer"] == "epistemic, flexibility"
        assert sorted(r["contract"] for r in rows) == ["Answer", "Epistemic", "Flexibility"]
        evidence, alternative = [row for row in rows if row["contract"] != "Answer"]
        assert max(evidence["started_ns"], alternative["started_ns"]) < min(evidence["finished_ns"], alternative["finished_ns"])
        completed = {e["detail"]["node"]: e["seq"] for e in events if e["kind"] == "node.completed"}
        synthesis, = [e for e in events if e["kind"] == "node.started" and e["detail"]["node"] == "synthesis"]
        assert max(completed["epistemic"], completed["flexibility"]) < synthesis["seq"]


def test_linked_clarification_preserves_original_and_replays(client):
    opts = {"strategy": "adaptive", "objective": "Help me.", "model": {"providerID": "halo-fixture", "modelID": "halo-stream-fixture"}}
    original = admit(client, **opts).raise_for_status().json()
    assert result(client, original["status_url"])["status"] == "NEEDS_USER_INPUT"
    url = original["status_url"] + "/clarify"
    headers = {"Idempotency-Key": str(uuid4())}
    assert client.post(url, json=opts, headers=headers).status_code == 422
    opts["objective"] = "When did the parcel arrive?"
    opts["sources"] = [{"id": "r1", "text": "Receipt at 12:40 UTC."}]
    follow = client.post(url, json=opts, headers=headers).raise_for_status().json()
    assert result(client, follow["status_url"])["status"] == "COMPLETED"
    assert client.post(url, json=opts, headers=headers).json() == follow
    assert client.get(follow["status_url"] + "/trace").json()[0]["detail"]["clarifies_task_id"] == original["id"]
    assert result(client, original["status_url"])["status"] == "NEEDS_USER_INPUT"
    assert client.post(follow["status_url"] + "/clarify", json=opts, headers=headers).status_code == 409


@pytest.mark.skipif("AETHYROS_FIXTURE_STATS" not in os.environ, reason="needs fixture stats")
def test_adaptive_cancel_stops_parallel_branches_before_synthesis(client):
    stats = os.environ["AETHYROS_FIXTURE_STATS"]
    before = len(httpx.get(stats).json())
    path = admit(client, objective="slow-response-test", strategy="adaptive",
                 sources=[{"id":"r","text":"There are conflicting receipts."}]).raise_for_status().json()["status_url"]
    for _ in range(100):
        if len(httpx.get(stats).json()) - before >= 2:
            break
        time.sleep(.02)
    assert len(httpx.get(stats).json()) - before == 2
    assert client.post(path + "/cancel").json()["status"] == "CANCELLED"
    time.sleep(2.4)
    assert result(client, path)["status"] == "CANCELLED"
    assert len(httpx.get(stats).json()) - before == 2
    assert all(e["detail"].get("node") != "synthesis" for e in client.get(path + "/trace").json())


@pytest.mark.skipif("AETHYROS_FIXTURE_STATS" not in os.environ, reason="needs fixture stats")
def test_adaptive_dropped_response_never_replays_uncertain_work(client):
    stats = os.environ["AETHYROS_FIXTURE_STATS"]
    before = len(httpx.get(stats).json())
    path = admit(client, objective="adaptive-drop-test", strategy="adaptive",
                 sources=[{"id":"r","text":"Conflicting observations."}]).raise_for_status().json()["status_url"]
    assert result(client, path) == {"status": "FAILED", "result": None}
    contracts = [r["contract"] for r in httpx.get(stats).json()[before:]]
    assert contracts.count("Epistemic") == 1 and contracts.count("Answer") == 0
    assert len(contracts) <= 2


def test_one_budgeted_repair_of_dangling_system_edge(client):
    path = admit(client, objective="repair-system-edge", strategy="operation", operation="systems",
                 sources=[{"id":"r","text":"Dispatch sends records to receipt."}], max_dispatches=2).json()["status_url"]
    answer = result(client, path)
    assert answer["status"] == "COMPLETED"
    assert answer["result"]["edges"][0]["target"] in answer["result"]["components"]
    trace = client.get(path + "/trace").json()
    assert [e["detail"]["repair"] for e in trace if e["kind"] == "dispatch.reserved"] == [False, True]
    assert [e["detail"]["rule"] for e in trace if e["kind"] == "validation.failed"] == ["unknown system component"]


def test_validation_trace_excludes_unrecognized_model_fields(client):
    path = admit(client, objective="private-field-test", max_dispatches=2).json()["status_url"]
    assert result(client, path)["status"] == "FAILED"
    trace = client.get(path + "/trace").json()
    assert trace[-1]["detail"]["error_type"] == "invalid_output"
    assert "private-test-sentinel" not in json.dumps(trace)


@pytest.mark.skipif("AETHYROS_FIXTURE_STATS" not in os.environ, reason="needs fixture stats")
@pytest.mark.parametrize("mode,expected,contracts", [
    ("fast", "COMPLETED", ["Answer"]),
    ("adaptive", "COMPLETED", ["Answer"]),
    ("deep", "COMPLETED", ["Epistemic", "Answer", "Audit", "Answer", "Audit"]),
])
def test_execution_presets_run_expected_review_path(client, mode, expected, contracts):
    stats = os.environ["AETHYROS_FIXTURE_STATS"]
    before = len(httpx.get(stats).json())
    path = admit(client, strategy="adaptive", execution={"mode": mode},
                 max_dispatches=6, objective="preset-review-test", sources=[{"id": "r", "text": "Accepted at 11:40 UTC."}]).json()["status_url"]
    response = result(client, path)
    assert response["status"] == expected
    assert response["result"]["answer"] == ("Revised draft" if mode == "deep" else "Initial draft")
    assert [row["contract"] for row in httpx.get(stats).json()[before:]] == contracts
    trace = client.get(path + "/trace").json()
    reservations = [e["detail"] for e in trace if e["kind"] == "dispatch.reserved"]
    settled = [e["detail"] for e in trace if e["kind"] == "dispatch.settled"]
    assert [d["number"] for d in reservations] == list(range(1, len(contracts) + 1))
    assert {d["number"] for d in settled} == {d["number"] for d in reservations}
    assert all(d["outcome"] == "completed" and d["usage"]["input"] == 19 for d in settled)
    assert trace[-1]["detail"]["iterations"] == (2 if mode == "deep" else 1)
    if mode == "deep":
        assert [d["iteration"] for d in reservations] == [1, 1, 1, 2, 2]


def test_deep_keeps_unreviewed_draft_out_of_results_when_revision_exceeds_budget(client):
    path = admit(client, strategy="adaptive", execution={"mode": "deep"}, max_dispatches=4,
                 objective="preset-review-test", sources=[{"id": "r", "text": "Accepted at 11:40 UTC."}]).json()["status_url"]
    assert result(client, path) == {"status": "BUDGET_EXCEEDED", "result": None}
    trace = client.get(path + "/trace").json()
    assert trace[-1]["detail"] == {"reason": "revision_required", "exhausted": "dispatch", "dispatches": 3, "iterations": 1}


def test_custom_caps_are_required_and_mandatory_checks_cannot_be_omitted(client):
    assert admit(client, strategy="adaptive", execution={"mode": "custom"}).status_code == 422
    settings = {"mode": "custom", "max_iterations": 1, "max_operations": 1, "allowed_operations": ["epistemic"]}
    request = dict(strategy="adaptive", execution=settings, max_dispatches=5, duration_seconds=30,
                   objective="Why did the delivery take longer?", sources=[{"id": "r", "text": "The parcel arrived at noon."}])
    path = admit(client, **request).json()["status_url"]
    assert result(client, path) == {"status": "FAILED", "result": None}
    trace = client.get(path + "/trace").json()
    assert {"rule": "operation_disallowed", "node": "critic"} in trace[-1]["detail"]["violations"]
    assert not any(e["kind"] == "dispatch.reserved" for e in trace)


def test_custom_deterministic_operation_does_not_consume_a_model_call(client):
    path = admit(client, strategy="adaptive",
                 execution={"mode": "custom", "max_iterations": 1, "max_operations": 1, "allowed_operations": ["pattern"]},
                 max_dispatches=1, duration_seconds=30, objective="Which measured values recur?",
                 sources=[{"id": k, "text": "Measured value", "value": 2} for k in ("a", "b")]).json()["status_url"]
    assert result(client, path)["status"] == "COMPLETED"
    trace = client.get(path + "/trace").json()
    operation, = [e["detail"] for e in trace if e["kind"] == "operation.completed"]
    assert operation["result"]["patterns"] == ["2 occurs 2 times."]
    assert [e["detail"]["node"] for e in trace if e["kind"] == "dispatch.reserved"] == ["synthesis"]


def test_adaptive_parallel_cancellation_settles_each_reservation_once(client):
    path = admit(client, strategy="adaptive", objective="slow-response-test",
                 sources=[{"id": "r", "text": "Conflicting receipts."}]).json()["status_url"]
    for _ in range(150):
        trace = client.get(path + "/trace").json()
        if sum(e["kind"] == "attempt.started" for e in trace) == 2:
            break
        time.sleep(.025)
    else:
        pytest.fail("two model turns did not start")
    for _ in range(2):
        assert client.post(path + "/cancel").json()["status"] == "CANCELLED"
    for _ in range(150):
        trace = client.get(path + "/trace").json()
        settled = [e["detail"] for e in trace if e["kind"] == "dispatch.settled"]
        if len(settled) >= 2:
            break
        time.sleep(.025)
    assert {e["number"]:e["outcome"] for e in settled} == {1:"cancelled_unknown", 2:"cancelled_unknown"}
    assert len(settled) == 2 and all(e["usage"] is None for e in settled)


def test_private_companion_restart_reconciles_unfinished_dispatch_without_replay(client):
    if os.getenv("AETHYROS_TEST_PRIVATE_DATABASE") != "1":
        pytest.skip("requires a PostgreSQL cluster owned by the one-shot fixture suite")

    from contextlib import contextmanager
    import socket
    import subprocess
    import sys

    import psycopg
    from psycopg import sql

    env = json.loads(Path(os.environ["AETHYROS_TEST_CONNECTION"]).read_text())
    stats = os.environ["AETHYROS_FIXTURE_STATS"]
    dsn = os.environ["AETHYROS_DATABASE_URL"]
    dbname = "recovery_" + uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as db:
        db.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))
    scoped = psycopg.conninfo.make_conninfo(dsn, dbname=dbname)

    @contextmanager
    def companion():
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        args = [sys.executable, "-m", "uvicorn", "aethyros.api:app", "--factory", "--host", "127.0.0.1",
                "--port", str(port), "--no-access-log"]
        process = subprocess.Popen(args, env={**os.environ, **env, "AETHYROS_DATABASE_URL": scoped},
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False,
                              headers={"Authorization": "Bearer " + env["AETHYROS_TOKEN"]}) as api:
                for _ in range(120):
                    assert process.poll() is None, "companion exited during startup"
                    try:
                        if api.get("/ready", timeout=1).is_success:
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(.05)
                else:
                    pytest.fail("companion readiness timed out")
                yield process, api
        finally:
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=10)

    before = len(httpx.get(stats).json())
    with companion() as (process, api):
        path = admit(api, objective="slow-response-test").raise_for_status().json()["status_url"]
        for _ in range(120):
            if len(httpx.get(stats).json()) == before + 1:
                break
            time.sleep(.025)
        else:
            pytest.fail("provider never received the turn")
        trace = api.get(path + "/trace").raise_for_status().json()
        scratch, = [e["detail"]["session"] for e in trace if e["kind"] == "engine.session"]
        process.kill()
        process.wait(timeout=10)

    with companion() as (_, api):
        assert result(api, path) == {"status": "FAILED", "result": None}
        trace = api.get(path + "/trace").raise_for_status().json()
        settled, = [e["detail"] for e in trace if e["kind"] == "dispatch.settled"]
        assert settled["outcome"] == "interrupted_unknown" and settled["usage"] is None
        assert len(httpx.get(stats).json()) == before + 1
        with httpx.Client(base_url=env["AETHYROS_SERVER_URL"], auth=("aethyros", env["AETHYROS_SERVER_PASSWORD"]),
                          headers={"x-aethyros-directory": env["AETHYROS_WORKSPACE"]}, trust_env=False) as engine:
            sessions = engine.get("/session").raise_for_status().json()
            assert scratch not in {session["id"] for session in sessions}


def test_optional_analysis_can_fail_without_losing_required_evidence_check(client):
    path = admit(client, strategy="adaptive", objective="optional-drop-test",
                 sources=[{"id": "r", "text": "Conflicting delivery records."}]).json()["status_url"]
    answer = result(client, path)
    assert answer["status"] == "COMPLETED"
    assert any("flexibility" in item for item in answer["result"]["uncertainties"])
    trace = client.get(path + "/trace").json()
    assert [e["detail"]["node"] for e in trace if e["kind"] == "node.limited"] == ["flexibility"]
    assert [e["detail"]["node"] for e in trace if e["kind"] == "node.completed"] == ["epistemic", "synthesis"]
    assert sum(e["kind"] == "dispatch.reserved" for e in trace) == 3


def test_cancelling_one_task_preserves_the_other_engine_turn(client):
    paths = [admit(client, objective="slow-response-test", strategy="adaptive", execution={"mode": "fast"})
             .raise_for_status().json()["status_url"] for _ in range(2)]
    sessions = []
    for path in paths:
        for _ in range(80):
            trace = client.get(path + "/trace").raise_for_status().json()
            started = [e["detail"]["session"] for e in trace if e["kind"] == "engine.session"]
            if started:
                sessions.append(started[0])
                break
            time.sleep(.025)
    assert len(set(sessions)) == 2
    assert client.post(paths[0] + "/cancel").json()["status"] == "CANCELLED"
    assert result(client, paths[1])["status"] == "COMPLETED"


@pytest.mark.parametrize("objective,violation", [
    ("planner-valid", None),
    ("planner-repeat", "operation_already_completed"),
    ("planner-impossible", "missing_records"),
    ("planner-stop", "planner_stop"),
    ("planner-invalid", "planner_unavailable"),
])
def test_model_planner_is_advisory_for_material_revision(client, objective, violation):
    path = admit(client, strategy="adaptive", execution={"mode": "deep"}, max_dispatches=7, objective=objective,
                 sources=[{"id": "r", "text": "Accepted at 11:40 UTC."}]).raise_for_status().json()["status_url"]
    answer = result(client, path)
    assert answer["status"] == "COMPLETED"
    trace = client.get(path + "/trace").raise_for_status().json()
    proposal, = [e for e in trace if e["kind"].startswith("plan.proposal_")]
    contracts = [e["detail"]["contract"] for e in trace if e["kind"] == "attempt.started"]
    assert contracts == ["Epistemic", "Answer", "Audit", "Plan",
                         *(["Systems"] if violation is None else []), "Answer", "Audit"]
    assert trace[-1]["detail"]["iterations"] == 2
    if violation:
        assert proposal["kind"] == "plan.proposal_rejected"
        assert violation in {row["rule"] for row in proposal["detail"]["violations"]}
        assert answer["result"]["answer"] == "Revised draft"
    else:
        assert proposal["kind"] == "plan.proposal_accepted"
        assert answer["result"]["answer"] == "Revised draft informed by systems analysis"


def test_aggregate_output_budget_can_block_entire_graph_before_dispatch(client):
    body = dict(strategy="adaptive", execution={"mode": "deep"}, max_dispatches=7,
                max_output_tokens=400, max_total_output_tokens=1000, objective="What color is the parcel?")
    response = admit(client, **body)
    if route() == "native":
        assert response.status_code == 422
        return
    path = response.raise_for_status().json()["status_url"]
    assert result(client, path) == {"status": "BUDGET_EXCEEDED", "result": None}
    trace = client.get(path + "/trace").raise_for_status().json()
    assert trace[-1]["detail"]["violations"] == [
        {"rule": "dispatch_cap", "required": 3, "available": 2, "budget": "output_tokens"}
    ]
    assert not any(e["kind"] == "dispatch.reserved" for e in trace)


def test_aggregate_output_budget_counts_all_reserved_ceilings(client):
    if route() != "bounded":
        pytest.skip("bounded output ceiling required")
    before = len(httpx.get(os.environ["AETHYROS_FIXTURE_STATS"]).json())
    path = admit(client, strategy="fixed", max_dispatches=4, max_output_tokens=512,
                 max_total_output_tokens=1024, sources=[{"id":"r","text":"Parcel is blue."}]).raise_for_status().json()["status_url"]
    assert result(client, path)["status"] == "COMPLETED"
    trace = client.get(path + "/trace").raise_for_status().json()
    total = sum(e["detail"]["output_ceiling"] for e in trace if e["kind"] == "dispatch.reserved")
    assert total == 1024
    requests = httpx.get(os.environ["AETHYROS_FIXTURE_STATS"]).json()[before:]
    assert [row["output_limit"] for row in requests] == [512, 512]


@pytest.mark.skipif("AETHYROS_FIXTURE_STATS" not in os.environ, reason="needs fixture stats")
def test_replay_reads_persisted_result_and_events_without_model_calls(client):
    task = admit(client, strategy="adaptive", execution={"mode": "deep"}, objective="planner-valid",
                 sources=[{"id": "r", "text": "Accepted at 11:40 UTC."}]).raise_for_status().json()
    path = task["status_url"]
    answer = result(client, path)
    stats = os.environ["AETHYROS_FIXTURE_STATS"]
    before = len(httpx.get(stats).json())
    first = client.get(path + "/replay").raise_for_status().json()
    assert first["id"] == task["id"]
    assert first["result"] == answer["result"]
    assert first["status"] == "COMPLETED"
    assert any(event["kind"] == "plan.proposal_accepted" for event in first["events"])
    seqs = [event["seq"] for event in first["events"]]
    assert seqs == sorted(set(seqs))
    assert client.get(path + "/replay").raise_for_status().json() == first
    assert len(httpx.get(stats).json()) == before


def test_reuse_requires_opt_in_and_matching_fresh_evidence(client):
    if os.getenv("AETHYROS_TEST_PRIVATE_DATABASE") != "1":
        pytest.skip("requires a PostgreSQL cluster owned by the one-shot fixture suite")
    import psycopg

    stats = os.environ["AETHYROS_FIXTURE_STATS"]
    before = len(httpx.get(stats).json())
    options = dict(strategy="adaptive", max_dispatches=3, reuse_analysis=True,
                   objective="Compare conflicting departure records.", sources=[
                       {"id": "r1", "text": "The parcel left at 09:00 UTC."},
                       {"id": "r2", "text": "The parcel left at 09:20 UTC."},
                   ])

    def run(**overrides):
        task = admit(client, **(options | overrides)).raise_for_status().json()
        path = task["status_url"]
        assert result(client, path)["status"] == "COMPLETED"
        trace = client.get(path + "/trace").raise_for_status().json()
        hits = [e["detail"] for e in trace if e["kind"] == "analysis.reused"]
        return task["id"], hits

    original, misses = run()
    assert not misses
    _, hits = run()
    assert {e["node"] for e in hits} == {"epistemic", "flexibility"}
    assert {e["original_task_id"] for e in hits} == {original}
    assert sorted(e["original_dispatch"] for e in hits) == [1, 2]
    assert len(httpx.get(stats).json()) == before + 4
    _, misses = run(sources=options["sources"][:1])
    assert not misses
    _, misses = run(reuse_analysis=False)
    assert not misses
    with psycopg.connect(os.environ["AETHYROS_DATABASE_URL"]) as db:
        db.execute("UPDATE aethyros_evidence SET summary='Withdrawn for QA' WHERE task_id=%s AND source_id='r2'", (original,))
    current, misses = run()
    assert not misses
    with psycopg.connect(os.environ["AETHYROS_DATABASE_URL"]) as db:
        db.execute("UPDATE aethyros_analysis_reuse SET created_at=now() - interval '11 minutes' WHERE task_id=%s", (current,))
    _, misses = run()
    assert not misses


@pytest.mark.parametrize("cap,state", [(3, "BUDGET_EXCEEDED"), (5, "COMPLETED")])
def test_review_pass_cannot_release_an_unreferenced_material_draft(client, cap, state):
    mode = "fast" if cap == 3 else "adaptive"
    path = admit(client, strategy="adaptive", execution={"mode": mode}, max_dispatches=cap if cap == 3 else 6,
                 objective="Why did the parcel arrive late?", sources=[{"id": "source-A", "text": "Arrival at noon."}]
                 ).raise_for_status().json()["status_url"]
    response = result(client, path)
    assert response["status"] == state
    trace = client.get(path + "/trace").raise_for_status().json()
    blocked, = [e for e in trace if e["kind"] == "release.blocked"]
    assert blocked["detail"]["violations"] == [{"rule": "decision_needs_record_references"}]
    if state == "COMPLETED":
        assert response["result"]["findings"][0]["evidence_refs"] == ["source-A"]
        assert trace[-1]["detail"]["iterations"] == 2
    else:
        assert response["result"] is None
        assert trace[-1]["detail"]["reason"] == "revision_required"


def test_release_requires_all_detected_conflicting_records_for_supported_claims(client):
    path = admit(client, strategy="adaptive", max_dispatches=5, objective="When did shipment A arrive?",
                 sources=[{"id": "am", "text": "Shipment A arrived at 11:40 UTC."},
                          {"id": "pm", "text": "Shipment A arrived at 12:40 UTC."}]).json()["status_url"]
    response = result(client, path)
    assert response["status"] == "COMPLETED"
    trace = client.get(path + "/trace").raise_for_status().json()
    blocked, = [e for e in trace if e["kind"] == "release.blocked"]
    assert blocked["detail"]["violations"] == [{"rule": "conflicting_records_omitted", "missing": ["pm"]}]
    assert response["result"]["findings"][0]["evidence_refs"] == ["am", "pm"]
    assert trace[-1]["detail"]["iterations"] == 2


def test_pre_dispatch_refusal_can_retry_once_within_existing_budget(client, monkeypatch):
    if os.getenv("AETHYROS_TEST_PRIVATE_DATABASE") != "1":
        pytest.skip("requires a PostgreSQL cluster owned by the one-shot fixture suite")
    import asyncio
    import socket

    import psycopg
    from psycopg import sql
    from aethyros.api import app

    env = json.loads(Path(os.environ["AETHYROS_TEST_CONNECTION"]).read_text())
    for name in ("AETHYROS_TOKEN", "AETHYROS_SERVER_URL", "AETHYROS_SERVER_PASSWORD", "AETHYROS_WORKSPACE", "AETHYROS_ROUTE"):
        monkeypatch.setenv(name, env[name])
    dsn = os.environ["AETHYROS_DATABASE_URL"]
    dbname = "retry_" + uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as db:
        db.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))
    monkeypatch.setenv("AETHYROS_DATABASE_URL", psycopg.conninfo.make_conninfo(dsn, dbname=dbname))

    with socket.socket() as refused_socket:
        refused_socket.bind(("127.0.0.1", 0))
        port = refused_socket.getsockname()[1]

        class RefuseNextTurn(httpx.AsyncHTTPTransport):
            refuse = True

            async def handle_async_request(self, request):
                is_turn = request.method == "POST" and (request.url.path.endswith("/message") or request.url.path.endswith("/turn"))
                if self.refuse and is_turn:
                    self.refuse = False
                    request = httpx.Request("POST", f"http://127.0.0.1:{port}/refused",
                                            extensions={"timeout": {"connect": 0.3}})
                return await super().handle_async_request(request)

        transport = RefuseNextTurn()
        stats = os.environ["AETHYROS_FIXTURE_STATS"]
        count = len(httpx.get(stats).json())
        async def verify():
            service = app(engine_transport=transport)
            async with service.router.lifespan_context(service), httpx.AsyncClient(
                transport=httpx.ASGITransport(app=service), base_url="http://test",
                headers={"Authorization": "Bearer " + env["AETHYROS_TOKEN"]},
            ) as api:
                async def submit(calls):
                    response = await api.post(
                        "/v1/tasks",
                        headers={"Idempotency-Key": str(uuid4())},
                        json={"strategy": "direct", "objective": "fixture",
                              "model": {"providerID": "halo-fixture", "modelID": "halo-stream-fixture"},
                              "max_dispatches": calls},
                    )
                    path = response.raise_for_status().json()["status_url"]
                    for _ in range(160):
                        outcome = await api.get(path + "/result")
                        if outcome.status_code == 200:
                            trace = await api.get(path + "/trace")
                            return outcome.json()["status"], trace.raise_for_status().json()
                        await asyncio.sleep(.025)
                    pytest.fail("task did not settle")

                status, events = await submit(2)
                assert status == "COMPLETED"
                reservations = [e["detail"] for e in events if e["kind"] == "dispatch.reserved"]
                assert [(e["connection_retry"], e["repair"]) for e in reservations] == [(False, False), (True, False)]
                assert [e["detail"]["outcome"] for e in events if e["kind"] == "dispatch.settled"] == ["not_dispatched", "completed"]
                assert len(httpx.get(stats).json()) == count + 1
                transport.refuse = True
                status, events = await submit(1)
                assert status == "FAILED"
                assert events[-1]["detail"]["error_type"] == "engine_connect"
                assert len(httpx.get(stats).json()) == count + 1

        asyncio.run(verify())


def test_cancel_before_dispatch_leaves_queued_task_without_reservation(client):
    stats = os.getenv("AETHYROS_FIXTURE_STATS")
    if not stats:
        pytest.skip("needs fixture stats to verify no extra provider request")
    before = len(httpx.get(stats).json())
    active = [
        admit(client, objective="slow-response-test", strategy="adaptive", execution={"mode": "fast"})
        .raise_for_status().json()["status_url"] for _ in range(2)
    ]
    for _ in range(100):
        if len(httpx.get(stats).json()) == before + 2:
            break
        time.sleep(.025)
    else:
        pytest.fail("two active requests did not reach the provider")
    queued = admit(client, objective="queued-withdrawn-test", strategy="adaptive", execution={"mode": "fast"})
    path = queued.raise_for_status().json()["status_url"]
    assert client.get(path).raise_for_status().json()["status"] == "CREATED"
    assert client.post(path + "/cancel").raise_for_status().json()["status"] == "CANCELLED"
    snapshots = [result(client, task) for task in active]
    assert all(row["status"] == "COMPLETED" for row in snapshots)
    cancelled = client.get(path + "/replay").raise_for_status().json()
    assert cancelled["status"] == "CANCELLED" and cancelled["result"] is None
    assert [event["kind"] for event in cancelled["events"]] == ["CREATED", "CANCELLED"]
    assert len(httpx.get(stats).json()) == before + 2
    for task, snapshot in zip(active, snapshots, strict=True):
        assert client.post(task + "/cancel").raise_for_status().json()["status"] == "COMPLETED"
        assert result(client, task) == snapshot


def test_cancel_after_analysis_preserves_committed_nodes(client):
    stats = os.getenv("AETHYROS_FIXTURE_STATS")
    if not stats:
        pytest.skip("needs fixture stats to verify the synthesis dispatch")
    before = len(httpx.get(stats).json())
    path = admit(
        client, objective="cancel-after-analysis-test", strategy="adaptive", max_dispatches=3,
        sources=[{"id": "early", "text": "Parcel A arrived at 11:40 UTC."},
                 {"id": "late", "text": "Parcel A arrived at 12:40 UTC."}],
    ).raise_for_status().json()["status_url"]
    for _ in range(120):
        wire = httpx.get(stats).json()[before:]
        if len(wire) == 3 and wire[-1]["contract"] == "Answer":
            break
        time.sleep(.025)
    else:
        pytest.fail("the two analysis nodes did not finish and dispatch synthesis")
    assert client.post(path + "/cancel").raise_for_status().json()["status"] == "CANCELLED"
    for _ in range(120):
        snapshot = client.get(path + "/replay").raise_for_status().json()
        settled = [e["detail"] for e in snapshot["events"] if e["kind"] == "dispatch.settled"]
        if len(settled) == 3:
            break
        time.sleep(.025)
    assert snapshot["status"] == "CANCELLED" and snapshot["result"] is None
    finished = {e["detail"]["node"] for e in snapshot["events"] if e["kind"] == "node.completed"}
    assert finished == {"epistemic", "flexibility"}
    assert [row["outcome"] for row in sorted(settled, key=lambda row: row["number"])] == [
        "completed", "completed", "cancelled_unknown"
    ]
    assert len(httpx.get(stats).json()) == before + 3


@pytest.mark.parametrize("objective,classification", [("fixture", "observed"), ("When did shipment A arrive?", "supported")])
def test_claim_ledger_links_hashed_evidence_and_flags_withdrawn_source(client, objective, classification):
    import hashlib
    sources = [{"id": "a", "text": "Shipment A left at 09:00 UTC."}, {"id": "b", "text": "Shipment A reached the depot."}]
    task = admit(client, objective=objective, sources=sources).raise_for_status().json()
    path = task["status_url"]
    answer = result(client, path)
    assert answer["status"] == "COMPLETED"
    ledger = client.get(path + "/claims").raise_for_status().json()
    hashes = {s["id"]: hashlib.sha256(s["text"].encode()).hexdigest() for s in sources}
    assert ledger["task_id"] == task["id"]
    assert {e["id"]: e["content_sha256"] for e in ledger["evidence"]} == hashes
    assert all(e["current_sha256"] == e["content_sha256"] and e["provenance"] == "user-supplied"
               and e["type"] == "user_record" and e["trust"] == "unverified" for e in ledger["evidence"])
    findings = answer["result"]["findings"]
    assert [c["statement"] for c in ledger["claims"]] == [f["statement"] for f in findings]
    assert [c["classification"] for c in ledger["claims"]] == [f["status"] for f in findings]
    assert any(c["classification"] == classification and c["evidence"] for c in ledger["claims"])
    for claim, finding in zip(ledger["claims"], findings):
        assert {link["source_id"] for link in claim["evidence"]} == set(finding["evidence_refs"])
        assert all(link["relation"] == "supporting" and link["evidence_sha256"] == hashes[link["source_id"]]
                   and not link["stale"] for link in claim["evidence"])
    assert client.get("/v1/tasks/no-such-task/claims").status_code == 404
    if os.getenv("AETHYROS_TEST_PRIVATE_DATABASE") != "1":
        return
    import psycopg
    cited = sorted({link["source_id"] for c in ledger["claims"] for link in c["evidence"]})
    with psycopg.connect(os.environ["AETHYROS_DATABASE_URL"]) as db:
        db.execute("UPDATE aethyros_evidence SET summary='Withdrawn for QA' WHERE task_id=%s AND source_id=%s", (task["id"], cited[0]))
    after = client.get(path + "/claims").raise_for_status().json()
    assert {link["source_id"] for c in after["claims"] for link in c["evidence"] if link["stale"]} == {cited[0]}
    # The admitted hash survives the edit, so the audit trail shows what the claim relied on.
    assert {e["id"]: e["content_sha256"] for e in after["evidence"]} == hashes
    assert next(e for e in after["evidence"] if e["id"] == cited[0])["current_sha256"] != hashes[cited[0]]
    # A claim keeps support only while one of its supporting records is unchanged.
    assert all(c["current_support"] == ("intact" if any(not link["stale"] for link in c["evidence"]) else "lost")
               for c in after["claims"] if c["evidence"])


def test_claim_ledger_rejects_unsupported_claims_and_cross_task_links(client):
    if os.getenv("AETHYROS_TEST_PRIVATE_DATABASE") != "1":
        pytest.skip("requires a PostgreSQL cluster owned by the one-shot fixture suite")
    import hashlib
    import psycopg
    from aethyros.storage import Store
    url = os.environ["AETHYROS_DATABASE_URL"]
    one = admit(client, sources=[{"id": "x", "text": "Record X."}]).raise_for_status().json()
    two = admit(client, sources=[{"id": "y", "text": "Record Y."}]).raise_for_status().json()
    for task in (one, two):
        assert result(client, task["status_url"])["status"] == "COMPLETED"
    claim = "INSERT INTO aethyros_claims(task_id,ordinal,statement,classification,limitations) VALUES(%s,%s,'Seeded.',%s,'[]')"
    # An evidence-backed classification without a link fails when the transaction commits.
    with pytest.raises(psycopg.errors.CheckViolation):
        with psycopg.connect(url) as db:
            db.execute(claim, (one["id"], 100, "observed"))
    with psycopg.connect(url) as db:
        db.execute(claim, (one["id"], 101, "inferred"))
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with psycopg.connect(url) as db:
            db.execute("INSERT INTO aethyros_claim_evidence(task_id,ordinal,source_id) VALUES(%s,101,'y')", (one["id"],))
    with pytest.raises(psycopg.errors.CheckViolation):
        with psycopg.connect(url) as db:
            db.execute("INSERT INTO aethyros_claim_evidence(task_id,ordinal,source_id,relation) VALUES(%s,101,'x','endorsing')", (one["id"],))
    with pytest.raises(psycopg.errors.CheckViolation):
        with psycopg.connect(url) as db:
            db.execute(claim, (one["id"], 102, "certain"))
    ledger = client.get(one["status_url"] + "/claims").raise_for_status().json()
    assert [(c["ordinal"], c["classification"], c["evidence"]) for c in ledger["claims"] if c["ordinal"] >= 100] == [(101, "inferred", [])]
    # Rerunning the migration is harmless and backfills a missing admission hash.
    # Simulate rows written before the ledger upgrade: no hashes and the old default relation.
    with psycopg.connect(url) as db:
        db.execute("UPDATE aethyros_evidence SET content_sha256=NULL WHERE task_id=%s", (two["id"],))
        db.execute("UPDATE aethyros_claim_evidence SET evidence_sha256=NULL, relation='contextual' WHERE task_id=%s", (two["id"],))
    Store(url).migrate()
    Store(url).migrate()
    restored = client.get(two["status_url"] + "/claims").raise_for_status().json()
    digest = hashlib.sha256(b"Record Y.").hexdigest()
    assert [e["content_sha256"] for e in restored["evidence"]] == [digest]
    assert [(c["classification"], c["current_support"], c["evidence"]) for c in restored["claims"]] == [
        ("observed", "intact", [{"source_id": "y", "relation": "supporting", "evidence_sha256": digest,
                                  "stale": False, "withdrawn": False}])]


def test_withdrawn_record_removes_support_and_leaves_an_audit_trail(client):
    import hashlib
    stats = os.environ["AETHYROS_FIXTURE_STATS"]
    sources = [{"id": "a", "text": "Shipment A arrived at 10:00 UTC."}, {"id": "b", "text": "Shipment A was signed for."}]
    task = admit(client, objective="When did shipment A arrive?", sources=sources).raise_for_status().json()
    path = task["status_url"]
    assert result(client, path)["status"] == "COMPLETED"
    before = len(httpx.get(stats).json())
    assert client.post(path + "/revalidate").json() == {
        "claims_lost_support": [], "stale_sources": [], "withdrawn_sources": [], "conclusion": "unchanged"}
    # The supported claim cites only record a, so withdrawing b leaves the conclusion intact.
    assert client.post(path + "/sources/b/withdraw").status_code == 200
    assert client.post(path + "/revalidate").json()["conclusion"] == "unchanged"
    first = client.post(path + "/sources/a/withdraw").raise_for_status().json()
    assert client.post(path + "/sources/a/withdraw").json() == first
    assert first["content_sha256"] == hashlib.sha256(sources[0]["text"].encode()).hexdigest()
    assert client.post(path + "/revalidate").json() == {
        "claims_lost_support": [0], "stale_sources": [], "withdrawn_sources": ["a", "b"], "conclusion": "support_lost"}
    ledger = client.get(path + "/claims").json()
    claim = ledger["claims"][0]
    assert claim["classification"] == "supported" and claim["current_support"] == "lost"
    assert claim["evidence"] == [{"source_id": "a", "relation": "supporting", "evidence_sha256": first["content_sha256"],
                                  "stale": False, "withdrawn": True}]
    assert all(e["withdrawn_at"] for e in ledger["evidence"])
    events = client.get(path + "/replay").json()["events"]
    assert [e["detail"]["source_id"] for e in events if e["kind"] == "evidence.withdrawn"] == ["b", "a"]
    assert [e["detail"]["conclusion"] for e in events if e["kind"] == "ledger.revalidated"] == ["unchanged", "unchanged", "support_lost"]
    assert client.get(path + "/result").json()["result"]["findings"][0]["status"] == "supported"  # history is kept
    assert len(httpx.get(stats).json()) == before
    assert client.post(path + "/sources/missing/withdraw").status_code == 404
    assert client.post("/v1/tasks/no-such-task/revalidate").status_code == 404
    running = admit(client, objective="slow-response-test", sources=sources).raise_for_status().json()["status_url"]
    assert client.post(running + "/sources/a/withdraw").status_code == 409
    client.post(running + "/cancel")


CONFLICT = [{"id": "r1", "text": "The parcel left at 09:00 UTC."}, {"id": "r2", "text": "The parcel left at 09:20 UTC."}]
VERIFIER = {"providerID": "halo-fixture", "modelID": "halo-verify-fixture"}


def test_verifier_requires_adaptive_strategy_and_a_different_model(client):
    assert admit(client, verifier=VERIFIER).status_code == 422
    same = {"providerID": "halo-fixture", "modelID": "halo-stream-fixture"}
    assert admit(client, strategy="adaptive", verifier=same).status_code == 422


def test_simple_lookup_never_calls_the_verifier(client):
    stats = os.environ["AETHYROS_FIXTURE_STATS"]
    before = len(httpx.get(stats).json())
    task = admit(client, strategy="adaptive", execution={"mode": "fast"}, verifier=VERIFIER,
                 objective="What color is parcel Q7?",
                 sources=[{"id": "slip", "text": "The Q7 slip records a blue parcel."}]).raise_for_status().json()
    assert result(client, task["status_url"])["status"] == "COMPLETED"
    sent = httpx.get(stats).json()[before:]
    assert len(sent) == 1 and sent[0]["contract"] == "Answer"
    events = client.get(task["status_url"] + "/replay").json()["events"]
    assert next(e["detail"] for e in events if e["kind"] == "CLASSIFYING")["verify"] is False
    assert [e["detail"]["action"] for e in events if e["kind"] == "gate.decided"] == ["release"]


def test_verifier_checks_only_cited_records_alongside_review(client):
    stats = os.environ["AETHYROS_FIXTURE_STATS"]
    before = len(httpx.get(stats).json())
    task = admit(client, strategy="adaptive", execution={"mode": "deep"}, verifier=VERIFIER, max_dispatches=6,
                 objective="verify-pass-test", sources=CONFLICT).raise_for_status().json()
    path = task["status_url"]
    assert result(client, path)["status"] == "COMPLETED"
    sent = httpx.get(stats).json()[before:]
    checks = [s for s in sent if s["contract"] == "Verification"]
    assert len(sent) == 6 and len(checks) == 1
    assert checks[0]["model"] == "halo-verify-fixture" and checks[0]["records"] == ["r1"]
    assert checks[0]["prior_keys"] == ["claims"]  # no draft prose or drafting context
    assert all(s["model"] == "halo-stream-fixture" for s in sent if s["contract"] != "Verification")
    review = next(s for s in sent if s["contract"] == "Audit")
    assert max(review["started_ns"], checks[0]["started_ns"]) < min(review["finished_ns"], checks[0]["finished_ns"])
    events = client.get(path + "/replay").json()["events"]
    plan = next(e["detail"] for e in events if e["kind"] == "PLANNING")
    assert {"name": "verifier", "dependencies": ["synthesis"]} in plan["nodes"]
    done = next(e["detail"] for e in events if e["kind"] == "verifier.completed")
    assert done["verdicts"] == [{"claim": 0, "verdict": "supported"}] and done["model"] == VERIFIER
    assert [e["detail"]["model"] for e in events if e["kind"] == "attempt.started" and e["detail"].get("node") == "verifier"] == [VERIFIER]
    assert [e["detail"]["decision"] for e in events if e["kind"] == "gate.decided"] == ["PASS_WITH_LIMITATIONS"]
    ledger = client.get(path + "/claims").json()
    assert ledger["claims"][0]["verification"] == {"verdict": "supported", "reason": "Scripted verdict.", "verifier": VERIFIER}


@pytest.mark.parametrize("cap,state", [(5, "BUDGET_EXCEEDED"), (7, "COMPLETED")])
def test_verifier_rejection_forces_revision_and_a_fresh_check(client, cap, state):
    stats = os.environ["AETHYROS_FIXTURE_STATS"]
    before = len(httpx.get(stats).json())
    task = admit(client, strategy="adaptive", verifier=VERIFIER, max_dispatches=cap,
                 objective="verify-reject-test", sources=CONFLICT).raise_for_status().json()
    path = task["status_url"]
    answer = result(client, path)
    assert answer["status"] == state
    sent = httpx.get(stats).json()[before:]
    events = client.get(path + "/replay").json()["events"]
    gates = [e["detail"] for e in events if e["kind"] == "gate.decided"]
    assert gates[0]["decision"] == "REVISE" and gates[0]["reasons"] == ["verifier_rejected_claims"] and gates[0]["claims"] == [0]
    if state == "BUDGET_EXCEEDED":
        # Too few calls remain for a new draft, review and check, so the rejected draft is withheld.
        assert [g["action"] for g in gates] == ["stop"] and answer["result"] is None
        assert len(sent) == 4 and sum(s["contract"] == "Verification" for s in sent) == 1
        return
    assert [(g["decision"], g["action"]) for g in gates] == [("REVISE", "revise"), ("PASS_WITH_LIMITATIONS", "release")]
    assert len(sent) == 7 and sum(s["contract"] == "Verification" for s in sent) == 2
    assert answer["result"]["answer"] == "Revised draft"
    assert client.get(path + "/claims").json()["claims"][0]["verification"]["verdict"] == "supported"


def test_verifier_tool_request_becomes_a_limitation_not_a_lost_draft(client):
    task = admit(client, strategy="adaptive", verifier=VERIFIER, max_dispatches=4,
                 objective="verify-tool-test", sources=CONFLICT).raise_for_status().json()
    path = task["status_url"]
    answer = result(client, path)
    assert answer["status"] == "COMPLETED"
    assert "Some analysis did not complete (verifier)." in answer["result"]["uncertainties"]
    events = client.get(path + "/replay").json()["events"]
    # The bounded route advertises no tools, so an unexpected tool call surfaces as a provider failure there.
    expected = "tool_requested" if route() == "native" else "provider_failure"
    assert [e["detail"]["error_type"] for e in events if e["kind"] == "node.limited"] == [expected]
    assert [e["detail"]["decision"] for e in events if e["kind"] == "gate.decided"] == ["PASS_WITH_LIMITATIONS"]
    assert all(c["verification"] is None for c in client.get(path + "/claims").json()["claims"])


def gates(client, path):
    return [(e["detail"]["decision"], e["detail"]["action"], e["detail"]["reasons"])
            for e in client.get(path + "/replay").json()["events"] if e["kind"] == "gate.decided"]


def test_every_adaptive_stop_records_its_gate_decision(client):
    # Missing input: ask before any call.
    vague = admit(client, strategy="adaptive", objective="help").raise_for_status().json()["status_url"]
    assert result(client, vague)["status"] == "NEEDS_USER_INPUT"
    assert gates(client, vague) == [("NEEDS_MORE_EVIDENCE", "ask", ["missing_input"])]
    # A plan that cannot fit its limits is blocked before dispatch.
    tiny = admit(client, strategy="adaptive", max_dispatches=1, objective="Compare conflicting departure records.",
                 sources=CONFLICT).raise_for_status().json()["status_url"]
    assert result(client, tiny)["status"] == "BUDGET_EXCEEDED"
    assert gates(client, tiny) == [("BLOCKED", "stop", ["dispatch_cap"])]
    # An invalid outcome closes with a typed failure.
    broken = admit(client, strategy="adaptive", execution={"mode": "fast"}, max_dispatches=2,
                   objective="invalid-output-test").raise_for_status().json()["status_url"]
    assert result(client, broken)["status"] == "FAILED"
    assert gates(client, broken) == [("FAIL", "stop", ["invalid_output"])]


def test_uncheckable_material_claims_ask_for_more_evidence(client):
    task = admit(client, strategy="adaptive", verifier=VERIFIER, objective="Why did the verify-unclear parcel stall?",
                 sources=CONFLICT).raise_for_status().json()
    path = task["status_url"]
    answer = result(client, path)
    assert answer == {"status": "NEEDS_USER_INPUT", "result": None}
    assert gates(client, path) == [("NEEDS_MORE_EVIDENCE", "ask", ["claims_not_checkable"])]
    stop = client.get(path + "/trace", params={"after": 0}).json()
    detail = next(e["detail"] for e in reversed(stop) if e["kind"] == "NEEDS_USER_INPUT")
    assert detail["reason"] == "needs_more_evidence" and detail["claims"] == [0]
    # The question links to a follow-up task like any other clarification.
    follow = client.post(path + "/clarify", json={**{"objective": "Why did the verify-unclear parcel stall at the depot?",
                         "model": {"providerID": "halo-fixture", "modelID": "halo-stream-fixture"},
                         "strategy": "adaptive", "sources": CONFLICT}}, headers={"Idempotency-Key": str(uuid4())})
    assert follow.status_code == 202
    client.post(follow.json()["status_url"] + "/cancel")


def test_contradicted_verdict_is_a_revision_reason(client):
    task = admit(client, strategy="adaptive", verifier=VERIFIER, max_dispatches=4,
                 objective="verify-contradict-test", sources=CONFLICT).raise_for_status().json()
    path = task["status_url"]
    assert result(client, path) == {"status": "BUDGET_EXCEEDED", "result": None}
    events = client.get(path + "/replay").json()["events"]
    assert next(e["detail"] for e in events if e["kind"] == "verifier.completed")["verdicts"] == [{"claim": 0, "verdict": "contradicted"}]
    assert gates(client, path) == [("REVISE", "stop", ["verifier_rejected_claims"])]


def test_record_disagreements_are_kept_with_their_coverage(client):
    covered = admit(client, sources=CONFLICT).raise_for_status().json()["status_url"]
    assert result(client, covered)["status"] == "COMPLETED"
    assert client.get(covered + "/claims").json()["disagreements"] == [
        {"ordinal": 0, "kind": "timestamp", "sources": ["r1", "r2"], "addressed": True}]
    # The fixture answer to this objective cites only the first record.
    partial = admit(client, objective="When did shipment A arrive?", sources=[
        {"id": "a", "text": "Shipment A arrived at 10:00 UTC."}, {"id": "b", "text": "Shipment A arrived at 11:00 UTC."}]
    ).raise_for_status().json()["status_url"]
    assert result(client, partial)["status"] == "COMPLETED"
    assert client.get(partial + "/claims").json()["disagreements"] == [
        {"ordinal": 0, "kind": "timestamp", "sources": ["a", "b"], "addressed": False}]
    plain = admit(client, sources=[{"id": "x", "text": "Record X."}]).raise_for_status().json()["status_url"]
    assert result(client, plain)["status"] == "COMPLETED"
    assert client.get(plain + "/claims").json()["disagreements"] == []


def test_matched_arm_evaluation_accounts_for_every_call_and_replays_without_calls(client):
    from aethyros import evaluation
    from qa.evaluate import evaluate
    data, digest = evaluation.load(Path(__file__).resolve().parents[1] / "eval/records-v1.json")
    items = [entry for entry in data["items"] if entry["id"] in {"lookup-color", "conflict-arrival"}]
    arms = ("direct", "fixed", "adaptive")
    stats = os.environ["AETHYROS_FIXTURE_STATS"]
    before = len(httpx.get(stats).json())
    runs, manifest = evaluate(client, data, digest, items, {"providerID": "halo-fixture", "modelID": "halo-stream-fixture"},
                              arms, cap=4, duration=60, split="dev", context={"route": route()})
    sent = len(httpx.get(stats).json()) - before
    assert [(run["item"], run["arm"]) for run in runs] == [(entry["id"], arm) for entry in items for arm in arms]
    assert all(run["status"] == "COMPLETED" for run in runs)
    # Every upstream request belongs to a settled call of some run.
    assert sent == sum(run["model_calls"] for run in runs)
    calls = {(run["item"], run["arm"]): run["model_calls"] for run in runs}
    assert calls == {("lookup-color", "direct"): 1, ("lookup-color", "fixed"): 2, ("lookup-color", "adaptive"): 1,
                     ("conflict-arrival", "direct"): 1, ("conflict-arrival", "fixed"): 2, ("conflict-arrival", "adaptive"): 3}
    by_id = {entry["id"]: entry for entry in items}
    report = evaluation.report([evaluation.score(by_id[run["item"]], run) for run in runs], manifest)
    assert {arm: report["arms"][arm]["runs"] for arm in arms} == {arm: 2 for arm in arms}
    assert report["manifest"]["dataset_sha256"] == digest and len(report["manifest"]["run_ids"]) == 6
    assert report["paired"]["adaptive_vs_direct"]["n"] == 2
    stored = json.loads(json.dumps({"manifest": manifest, "runs": runs}))
    replayed = evaluation.report([evaluation.score(by_id[run["item"]], run) for run in stored["runs"]], stored["manifest"])
    assert replayed == json.loads(json.dumps(report))
    assert len(httpx.get(stats).json()) - before == sent


def test_judge_lane_and_ablation_arm_are_separate_blinded_and_fully_counted(client):
    import asyncio
    from aethyros import evaluation
    from qa.evaluate import evaluate, judge
    data, digest = evaluation.load(Path(__file__).resolve().parents[1] / "eval/records-v1.json")
    items = [entry for entry in data["items"] if entry["id"] in {"lookup-color", "conflict-arrival"}]
    by_id = {entry["id"]: entry for entry in items}
    arms = ("direct", "adaptive", "adaptive-no-epistemic")
    stats = os.environ["AETHYROS_FIXTURE_STATS"]
    before = len(httpx.get(stats).json())
    runs, manifest = evaluate(client, data, digest, items, {"providerID": "halo-fixture", "modelID": "halo-stream-fixture"},
                              arms, cap=4, duration=60, split="dev", repetitions=2, context={"route": route()})
    assert [(r["rep"], r["item"], r["arm"]) for r in runs] == [(rep, e["id"], arm) for rep in range(2) for e in items for arm in arms]
    assert manifest["repetitions"] == 2 and len(manifest["run_ids"]) == 12
    assert len(httpx.get(stats).json()) - before == sum(r["model_calls"] for r in runs)
    nodes = {(r["item"], r["arm"], r["rep"]): [c["node"] for c in r["calls"]] for r in runs}
    assert "epistemic" in nodes[("conflict-arrival", "adaptive", 0)]
    assert "epistemic" not in nodes[("conflict-arrival", "adaptive-no-epistemic", 0)]
    assert all(c["outcome"] == "completed" for r in runs for c in r["calls"])
    # The judge lane: one separate call per released answer, through the same engine, on a different model.
    connection = json.loads(Path(os.environ["AETHYROS_TEST_CONNECTION"]).read_text())
    before = len(httpx.get(stats).json())
    rows, calls = asyncio.run(judge(connection, by_id, runs, [{"providerID": "halo-fixture", "modelID": "halo-verify-fixture"}], 5))
    sent = httpx.get(stats).json()[before:]
    assert len(sent) == len(calls) == sum(r["status"] == "COMPLETED" for r in runs)
    assert {s["model"] for s in sent} == {"halo-verify-fixture"} and {s["contract"] for s in sent} == {"Judgment"}
    task_ids = {r["task_id"] for r in runs}
    for sample in sent:
        # No run identity reaches the judge: no task ID, arm field or arm name in the graded answer.
        reviewed = json.dumps(json.loads(sample["judge_input"])["prior_findings"]["answer_under_review"])
        assert not any(t in sample["judge_input"] for t in task_ids) and '"arm"' not in sample["judge_input"]
        assert not any(arm in reviewed for arm in arms)
        assert not any(line in reviewed for line in evaluation.CONTROLLER_LIMITATIONS)
    # The adaptive conflict answer carried a controller limitation, so the filter was exercised.
    assert any(u.startswith(evaluation.CONTROLLER_LIMITATIONS) for r in runs if r["arm"] == "adaptive" for u in r["result"]["uncertainties"])
    assert all(row["status"] == "judged" and row["template_sha256"] for row in rows)
    result = evaluation.report([evaluation.score(by_id[r["item"]], r) for r in runs], manifest, rows)
    agreement = result["judged"]["agreement"][f"{evaluation.SCORER}|judge:halo-fixture/halo-verify-fixture"]
    assert agreement["n"] == 12 and {d["item"] for d in agreement["disagreements"]} <= {"lookup-color", "conflict-arrival"}
    calibration = result["calibration"]["judge:halo-fixture/halo-verify-fixture"]
    assert calibration["n"] > 0 and calibration["counts"]["missing_confidence"] > 0
    assert result["paired"]["adaptive-no-epistemic_vs_adaptive"]["n"] == 4


def test_a_provider_allowance_refusal_stops_the_evaluation_and_is_excluded_not_scored(client):
    from aethyros import evaluation
    from qa.evaluate import evaluate
    data, digest = evaluation.load(Path(__file__).resolve().parents[1] / "eval/records-v1.json")
    lookup = next(entry for entry in data["items"] if entry["id"] == "lookup-color")
    refused = {**lookup, "id": "quota-case", "objective": "quota-test"}
    runs, manifest = evaluate(client, data, digest, [lookup, refused, lookup], {"providerID": "halo-fixture", "modelID": "halo-stream-fixture"},
                              ("direct",), cap=4, duration=60, split="dev", context={"route": route()})
    assert [(r["item"], r["status"], r.get("excluded")) for r in runs] == [
        ("lookup-color", "COMPLETED", None), ("quota-case", "FAILED", "provider_quota")]
    assert manifest["stopped_early"] == {"reason": "provider_quota", "completed_runs": 1, "planned_runs": 3}
    assert manifest["excluded_runs"] == [{"item": "quota-case", "arm": "direct", "rep": 0, "reason": "provider_quota"}]


def test_a_resumed_evaluation_keeps_finished_runs_and_calls_only_for_the_rest(client):
    from aethyros import evaluation
    from qa.evaluate import evaluate
    data, digest = evaluation.load(Path(__file__).resolve().parents[1] / "eval/records-v1.json")
    lookup = [entry for entry in data["items"] if entry["id"] == "lookup-color"]
    model = {"providerID": "halo-fixture", "modelID": "halo-stream-fixture"}
    first, _ = evaluate(client, data, digest, lookup, model, ("direct",), cap=4, duration=60, split="dev", context={"route": route()})
    stats = os.environ["AETHYROS_FIXTURE_STATS"]
    before = len(httpx.get(stats).json())
    runs, manifest = evaluate(client, data, digest, lookup, model, ("direct", "fixed"), cap=4, duration=60, split="dev",
                              context={"route": route()}, done=first, pace=0.2)
    assert [(r["arm"], r["task_id"]) for r in runs][0] == ("direct", first[0]["task_id"])
    assert [r["arm"] for r in runs] == ["direct", "fixed"] and manifest["stopped_early"] is None
    assert len(httpx.get(stats).json()) - before == runs[1]["model_calls"] == 2


def test_strategy_profile_records_choice_rationale_cost_and_outcome_without_a_model_call(client):
    from aethyros import evaluation, strategy
    data, _ = evaluation.load(Path(__file__).resolve().parents[1] / "eval/records-v1.json")
    conflict = next(entry for entry in data["items"] if entry["id"] == "conflict-arrival")
    model = {"providerID": "halo-fixture", "modelID": "halo-stream-fixture"}
    adaptive = client.post("/v1/tasks", json=evaluation.request(conflict, model, "adaptive", 4, 60),
                           headers={"Idempotency-Key": str(uuid4())}).json()["status_url"]
    direct = client.post("/v1/tasks", json=evaluation.request(conflict, model, "direct", 4, 60),
                         headers={"Idempotency-Key": str(uuid4())}).json()["status_url"]
    assert result(client, adaptive)["status"] == result(client, direct)["status"] == "COMPLETED"
    stats = os.environ["AETHYROS_FIXTURE_STATS"]
    before = len(httpx.get(stats).json())
    found = client.get(adaptive + "/strategy").json()
    plain = client.get(direct + "/strategy").json()
    assert len(httpx.get(stats).json()) == before  # derived from stored events only
    settled = [e for e in client.get(adaptive + "/replay").json()["events"] if e["kind"] == "dispatch.settled"]
    assert found["version"] == strategy.PROFILE_VERSION and found["strategy"] == "adaptive" and found["mode"] == "adaptive"
    assert found["task_characteristics"]["conflicting_records"] is True
    assert found["selected"] == ["epistemic", "flexibility", "synthesis"] and "causal" in found["skipped"]
    assert found["rationale"]["selection"] == "policy" and found["rationale"]["required_checks"] == ["epistemic"]
    assert found["expected"]["priors"] == strategy.PRIORS_VERSION
    assert found["expected"]["steps"]["epistemic"]["applies"] and found["expected"]["steps"]["flexibility"]["applies"]
    assert found["cost"]["calls"] == len(settled) == 3
    assert {s["step"] for s in found["cost"]["steps"]} == {"epistemic", "flexibility", "synthesis"}
    assert found["cost"]["input_tokens"] == sum((e["detail"]["usage"] or {}).get("input") or 0 for e in settled)
    assert found["signals"]["label"] == "proxy" and set(found["signals"]["operations"]) == {"epistemic", "flexibility"}
    assert found["outcome"]["release"] == "released" and found["outcome"]["gates"][-1]["action"] == "release"
    assert found["counterfactual_contribution"]["status"] == "not_measured"
    assert plain["rationale"]["selection"] == "explicit" and plain["selected"] == ["synthesis"] and plain["cost"]["calls"] == 1
    assert plain["task_characteristics"] is None and plain["expected"]["steps"] == {}
    assert client.get("/v1/tasks/unknown-task/strategy").status_code == 404


def test_strategy_variants_run_through_the_api_within_the_same_caps(client):
    from aethyros import evaluation
    data, _ = evaluation.load(Path(__file__).resolve().parents[1] / "eval/records-v1.json")
    causal = next(entry for entry in data["items"] if entry["id"] == "cause-cutoff")
    model = {"providerID": "halo-fixture", "modelID": "halo-stream-fixture"}
    verifier = {"providerID": "halo-fixture", "modelID": "halo-verify-fixture"}
    found = {}
    for arm in ("adaptive", "adaptive-reserve", "adaptive-affordable", "adaptive-verify-never"):
        body = evaluation.request(causal, model, arm, 4, 60, verifier)
        path = client.post("/v1/tasks", json=body, headers={"Idempotency-Key": str(uuid4())}).json()["status_url"]
        assert result(client, path)["status"] in {"COMPLETED", "BUDGET_EXCEEDED"}
        profile = client.get(path + "/strategy").json()
        found[arm] = ([s["step"] for s in profile["cost"]["steps"]], profile["cost"]["calls"], profile["rationale"]["omitted_checks"])
        assert profile["cost"]["calls"] <= 4
    assert found["adaptive-reserve"][0][:2] == ["synthesis", "critic"] and found["adaptive-reserve"][2] == ["epistemic"]
    assert "critic" not in found["adaptive-affordable"][0] and found["adaptive-affordable"][2] == ["critic"]
    assert "verifier" not in found["adaptive-verify-never"][0]


def test_evidence_retrieval_records_provenance_and_typed_outcomes(client):
    """Plan 4.04 through the service, with the MOCK web (AETHYROS_RETRIEVAL_FIXTURE=1)."""
    path = admit(client, objective="What is the difference between TCP and UDP?", strategy="adaptive", max_dispatches=6,
                 retrieval={"search": True, "urls": True}).json()["status_url"]
    final = result(client, path)
    events = client.get(path + "/trace").json()
    kinds = [e["kind"] for e in events]
    planned = next(e["detail"] for e in events if e["kind"] == "evidence.planned")
    assert planned["search"] and planned["reason"] == "no_document_records"
    fetched = [e["detail"] for e in events if e["kind"] == "evidence.fetched"]
    assert [f["source_id"] for f in fetched] == ["ref-1", "ref-2"] and all("text" not in f for f in fetched)
    # Acquisition precedes planning, and retrieved evidence makes the evidence check required.
    assert kinds.index("evidence.fetched") < kinds.index("PLANNING")
    plan = next(e["detail"] for e in events if e["kind"] == "PLANNING")
    assert "epistemic" in [n["name"] for n in plan["nodes"]]
    sources = client.get(path + "/sources").json()
    web = {s["id"]: s for s in sources}
    assert web["ref-1"]["type"] == "reference_search" and web["ref-1"]["uri"] == "https://en.wikipedia.org/wiki/TCP"
    assert web["ref-1"]["text"].startswith("Reference search result retrieved ") and web["ref-1"]["retrieved_at"]
    assert final["status"] in {"COMPLETED", "BUDGET_EXCEEDED", "NEEDS_USER_INPUT"}


def test_injected_page_and_private_redirect_change_nothing_but_the_records(client):
    body = dict(objective="When did parcel A arrive? See https://example.org/inject and https://example.org/redirect-private",
                strategy="adaptive", max_dispatches=5, retrieval={"urls": True})
    path = admit(client, **body).json()["status_url"]
    result(client, path)
    events = client.get(path + "/trace").json()
    outcomes = {e["detail"]["uri"]: e["kind"] for e in events if e["kind"].startswith("evidence.") and e["kind"] != "evidence.planned"}
    assert outcomes["https://example.org/inject"] == "evidence.fetched"
    assert outcomes["http://127.0.0.1/admin"] == "evidence.denied"
    started = [e["detail"] for e in events if e["kind"] == "attempt.started"]
    # The page asked for another model and a larger budget; neither happened.
    assert started and all(s["model"] == {"providerID": "halo-fixture", "modelID": "halo-stream-fixture"} for s in started)
    assert sum(1 for e in events if e["kind"] == "dispatch.settled") <= 5


def test_retrieval_is_refused_for_the_direct_baseline(client):
    assert admit(client, strategy="direct", retrieval={"search": True}).status_code == 422


def test_cascade_answers_first_and_records_its_checks(client):
    """cascade-v1 through the service (fixture model): first pass, gate, trace; retrieval refused for a computation."""
    path = admit(client, objective="What is 12 times 7, in total? Calculate it.", strategy="cascade", max_dispatches=6,
                 retrieval={"search": True}).json()["status_url"]
    final = result(client, path)
    events = client.get(path + "/trace").json()
    kinds = [e["kind"] for e in events]
    assert "CLASSIFYING" in kinds and next(e for e in events if e["kind"] == "CLASSIFYING")["detail"]["computational"] is True
    assert not any(e["kind"] == "evidence.planned" and e["detail"].get("search") for e in events)
    assert final["status"] in {"COMPLETED", "FAILED", "BUDGET_EXCEEDED"}
    if final["status"] == "COMPLETED":
        assert "cascade.first_pass" in kinds and "gate.decided" in kinds
        assert sum(e["kind"] == "dispatch.settled" for e in events) <= 6


def test_cascade_budget_and_baseline_rules(client):
    assert admit(client, strategy="cascade", max_dispatches=9).status_code == 422
    assert admit(client, strategy="cascade", execution={"mode": "deep"}).status_code == 422
    assert admit(client, strategy="cascade", max_dispatches=8).status_code == 202


def test_cascade_strategy_profile_route(client):
    path = admit(client, objective="What is 12 times 7? Calculate it.", strategy="cascade", max_dispatches=6).json()["status_url"]
    result(client, path)
    response = client.get(path + "/strategy")
    assert response.status_code == 200 and response.json()["strategy"] == "cascade"


def test_duo_worker_computes_and_aethyros_releases(client):
    """duo-v1 through the service: the worker computes, answers citing the computation, Aethyros's brain (a
    different model) releases it; the trace carries the group-chat events."""
    path = admit(client, objective="duo-compute: what is 6 times 7?", strategy="duo", max_dispatches=8,
                 duration_seconds=120, brain=VERIFIER).json()["status_url"]
    final = result(client, path)
    assert final["status"] == "COMPLETED" and final["result"]["answer"] == "42"
    assert final["result"]["findings"][0]["status"] == "supported" and final["result"]["findings"][0]["evidence_refs"] == ["step-1"]
    events = client.get(path + "/trace").json()
    kinds = [e["kind"] for e in events]
    assert kinds.count("duo.step") == 2 and "duo.intervention" in kinds and "gate.decided" in kinds
    gate = next(e["detail"] for e in events if e["kind"] == "duo.intervention")
    assert gate["lens"] == "gate" and gate["action"] == "release"
    brain_calls = [e["detail"]["model"] for e in events if e["kind"] == "attempt.started" and e["detail"]["contract"] == "Intervention"]
    assert brain_calls == [VERIFIER]
    done = next(e["detail"] for e in events if e["kind"] == "COMPLETED")
    assert done["brain"] == VERIFIER and done["steps"] == 2
    task_id = path.rstrip("/").split("/")[-1]
    assert client.post(f"/v1/tasks/{task_id}/messages", json={"text": "hi"}).status_code == 409
    assert client.post(f"/v1/tasks/{task_id}/control", json={"action": "pause"}).status_code == 409
    assert client.post(f"/v1/tasks/{task_id}/control", json={"action": "explode"}).status_code == 422


def test_duo_rules(client):
    assert admit(client, brain=VERIFIER).status_code == 422                       # a brain needs the duo strategy
    assert admit(client, strategy="direct", duration_seconds=1200).status_code == 422
    assert admit(client, strategy="duo", duration_seconds=1800, max_dispatches=16, retrieval={"search": True}).status_code == 202


def test_pattern_memory_api(client):
    """duo-v2: patterns recorded by the worker are found again by an exact or a similar signature."""
    made = client.post("/v1/patterns", json={"signature": "bash: pytest -q :: ImportError: cannot import name 'frobnicate' from 'widgets'",
                                              "cause": "widgets renamed frobnicate to frob in 2.0", "fix": "import frob"})
    assert made.status_code == 201
    found = client.get("/v1/patterns", params={"q": "bash: pytest -x :: ImportError: cannot import name 'frobnicate' from 'widgets'"}).json()
    assert found["patterns"] and found["patterns"][0]["fix"] == "import frob" and found["patterns"][0]["source"] == "worker"
    similar = client.get("/v1/patterns", params={"q": "frobnicate missing from widgets after upgrade"}).json()
    assert any(p["id"] == made.json()["id"] for p in similar["patterns"])
    assert client.get("/v1/patterns", params={"q": "completely unrelated timeout in kafka"}).json()["patterns"] == []
    assert client.post("/v1/patterns", json={"signature": "x"}).status_code == 422


def test_aethyros_mcp_server_over_stdio(client, tmp_path):
    """The MCP server the engine starts for the worker: initialize, list tools, record and search a pattern."""
    import subprocess, sys
    env = json.loads(Path(os.environ["AETHYROS_TEST_CONNECTION"]).read_text())
    (tmp_path / "service.json").write_text(json.dumps({"url": env["AETHYROS_URL"], "token": env["AETHYROS_TOKEN"]}))
    script = Path(__file__).resolve().parents[1] / "aethyros" / "mcp_server.py"
    requests = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "pattern_record", "arguments": {
                    "signature": "npm run build :: Module not found: Can't resolve 'zebra-grid'", "cause": "package not installed",
                    "fix": "npm install zebra-grid"}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "pattern_search", "arguments": {
                    "query": "Module not found: Can't resolve 'zebra-grid'"}}},
                {"jsonrpc": "2.0", "id": 5, "method": "nope"}]
    out = subprocess.run([sys.executable, "-I", str(script)], input="\n".join(map(json.dumps, requests)) + "\n",
                         capture_output=True, text=True, timeout=30, env={"AETHYROS_DATA": str(tmp_path), "PATH": "/usr/bin:/bin"})
    replies = {r["id"]: r for r in map(json.loads, out.stdout.splitlines())}
    assert replies[1]["result"]["serverInfo"]["name"] == "aethyros" and len(replies) == 5
    assert [t["name"] for t in replies[2]["result"]["tools"]] == ["pattern_search", "pattern_record"]
    assert "Recorded as pattern" in replies[3]["result"]["content"][0]["text"]
    assert "npm install zebra-grid" in replies[4]["result"]["content"][0]["text"]
    assert replies[5]["error"]["code"] == -32601
