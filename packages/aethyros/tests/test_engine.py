import asyncio
import json
import pytest

from aethyros.contracts import Model
from aethyros.engine import Engine, extract, classify

OBJ = {"answer":"x","findings":[],"uncertainties":[]}

def test_plain_json_is_unchanged():
    assert json.loads(extract(json.dumps(OBJ)))==OBJ

def test_fenced_json_after_prose():
    text="Maximum steps reached. Summary {not json}.\n```json\n"+json.dumps(OBJ,indent=2)+"\n```\nDone."
    assert json.loads(extract(text))==OBJ

def test_object_after_prose_without_fence():
    assert json.loads(extract("Here is the result: "+json.dumps(OBJ)+" Thanks."))==OBJ

def test_no_object_is_returned_unchanged():
    assert extract("no json here")=="no json here"
    assert extract('{"other":1} trailing')=='{"other":1} trailing'

def test_classification_is_typed():
    assert classify("AI_APICallError: Test provider quota")=="provider_quota"
    assert classify("401 unauthorized")=="provider_auth"
    assert classify("boom")=="provider_failure"


def test_busy_provider_is_overloaded_not_quota():
    # Both arrive as HTTP 429; only the busy one is worth a retry.
    assert classify("429 provider capacity is exhausted, try again")=="provider_overloaded"
    assert classify("provider_overloaded")=="provider_overloaded"
    assert classify("429 Too Many Requests: free usage limit")=="provider_quota"


def test_auto_route_is_chosen_per_provider(monkeypatch):
    monkeypatch.delenv("AETHYROS_NATIVE_PROVIDERS", raising=False)
    engine = Engine("http://127.0.0.1:1", "pw", "/tmp", "auto")
    # No provider is native by default: the engine's free tier is off.
    assert engine.route_for(Model(providerID="numes", modelID="deepseek/x:free")) == "bounded"
    assert engine.route_for(Model(providerID="openrouter", modelID="m")) == "bounded"
    monkeypatch.setenv("AETHYROS_NATIVE_PROVIDERS", "numes")
    engine = Engine("http://127.0.0.1:1", "pw", "/tmp", "auto")
    assert engine.route_for(Model(providerID="numes", modelID="m")) == "native"
    # A fixed route ignores the provider.
    assert Engine("http://127.0.0.1:1", "pw", "/tmp", "bounded").route_for(Model(providerID="numes", modelID="m")) == "bounded"
    with pytest.raises(ValueError):
        Engine("http://127.0.0.1:1", "pw", "/tmp", "other")


AGENTS = [{"name": name} for name in ("aethyros-worker", "aethyros-brain", "aethyros-direct", "coder")]


def engine_with(handler):
    import httpx
    return Engine("http://127.0.0.1:1", "pw", "/tmp", "auto", transport=httpx.MockTransport(handler))


def engine_script(agent_answers):
    """A fake engine whose /agent answers come from the list, in order; records every request it receives."""
    import httpx
    seen, answers = [], list(agent_answers)

    def handler(request):
        seen.append(f"{request.method} {request.url.path}")
        if request.url.path == "/global/health":
            return httpx.Response(200, json={"healthy": True})
        if request.url.path == "/instance/dispose":
            return httpx.Response(200, json=True)
        assert request.url.path == "/agent"
        status = answers.pop(0) if len(answers) > 1 else answers[0]
        return httpx.Response(status, json=AGENTS) if status == 200 else httpx.Response(status)
    return engine_with(handler), seen


def test_a_ready_engine_passes_the_session_check_without_recovery():
    engine, seen = engine_script([200])
    asyncio.run(engine.check_sessions())
    assert seen == ["GET /global/health", "GET /agent"]


def test_an_abandoned_agent_load_is_recovered_by_disposing_the_folders_instance():
    # The engine answers 499 to every /agent request after one was abandoned mid-load, until the instance is disposed.
    engine, seen = engine_script([499, 499, 200])
    asyncio.run(engine.check_sessions())
    assert seen == ["GET /global/health", "GET /agent", "GET /agent", "POST /instance/dispose", "GET /agent"]


def test_a_second_check_that_finds_the_agents_loaded_does_not_dispose():
    engine, seen = engine_script([499, 200])
    asyncio.run(engine.check_sessions())
    assert "POST /instance/dispose" not in seen


def test_a_persistent_failure_names_the_request_and_status():
    from aethyros.engine import EngineCheckError
    engine, seen = engine_script([499])
    with pytest.raises(EngineCheckError, match="GET /agent answered HTTP 499"):
        asyncio.run(engine.check_sessions())
    assert seen.count("POST /instance/dispose") == 1       # tried once, never in a loop
    engine, seen = engine_script([500])
    with pytest.raises(EngineCheckError, match="HTTP 500"):
        asyncio.run(engine.check_sessions())
    assert "POST /instance/dispose" not in seen            # only the abandoned-load answer is recovered this way


def test_recovery_can_be_switched_off_and_missing_agents_are_reported():
    from aethyros.engine import EngineCheckError
    engine, seen = engine_script([499])
    with pytest.raises(EngineCheckError, match="499"):
        asyncio.run(engine.check_sessions(recover=False))
    assert "POST /instance/dispose" not in seen
    import httpx
    engine = engine_with(lambda request: httpx.Response(200, json=[{"name": "coder"}]) if request.url.path == "/agent"
                         else httpx.Response(200, json={}))
    with pytest.raises(EngineCheckError, match="agents are not configured"):
        asyncio.run(engine.check_sessions())
