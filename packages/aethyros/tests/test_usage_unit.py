"""Phase 8.07: provider usage comes in two shapes; every reader must count both."""
from aethyros import usage


def test_bounded_route_shape():
    raw = {"inputTokens": 1362, "outputTokens": 421, "totalTokens": 1783, "reasoningTokens": 321, "cacheReadInputTokens": 0}
    assert usage.normalize(raw) == {"input": 1362, "output": 421, "reasoning": 321, "cache_read": 0, "cache_write": None, "total": 1783}
    assert usage.tokens(raw, "input") == 1362
    assert usage.tokens(raw, "output") == 421


def test_native_route_shape():
    raw = {"input": 10, "output": 5, "reasoning": 2, "cache": {"read": 3, "write": 1}}
    normalized = usage.normalize(raw)
    assert normalized["cache_read"] == 3 and normalized["cache_write"] == 1
    assert normalized["total"] == 15  # derived from input + output when the route reports no total


def test_the_policy_selection_flag_forces_the_default_without_the_registry(monkeypatch):
    from aethyros import policy
    from aethyros.contracts import Task
    task = Task.model_validate({"objective": "Which door does badge B-7 open?", "strategy": "auto", "policy_scope": "canary",
                                "model": {"providerID": "p", "modelID": "m"}, "sources": [{"id": "a", "text": "B-7 opens door 3."}]})
    monkeypatch.setenv("AETHYROS_POLICY_SELECTION", "off")
    chosen = policy.select(None, task)          # no database: the registry is not consulted
    assert chosen["strategy"] == "direct" and chosen["policy"] is None and chosen["disabled"] is True
    assert chosen["scope"] == "canary" and chosen["cell"] == "question_answering/few"


def test_observations_hold_no_text_and_bucket_lengths():
    from datetime import datetime, timedelta, timezone
    from aethyros import observe
    now = datetime.now(timezone.utc)
    task = {"status": "COMPLETED", "created_at": now - timedelta(seconds=2), "updated_at": now,
            "input": {"objective": "SECRET-OBJECTIVE-TEXT" * 3, "strategy": "direct", "model": {"providerID": "p", "modelID": "m"},
                      "sources": [{"id": "a", "text": "SECRET-RECORD" * 10}]},
            "result": {"findings": [{"statement": "SECRET-FINDING", "status": "observed", "evidence_refs": ["a"]}],
                       "uncertainties": []}}
    events = [{"kind": "dispatch.reserved", "detail": {"number": 1, "repair": False}},
              {"kind": "dispatch.settled", "detail": {"number": 1, "outcome": "completed",
                                                     "usage": {"inputTokens": 100, "outputTokens": 20}}},
              {"kind": "COMPLETED", "detail": {"dispatches": 1}}]
    body = observe.build(task, events, [])
    text = str(body)
    assert "SECRET" not in text
    assert body["features"]["objective_chars_bucket"] == 64 and body["features"]["record_chars_bucket"] == 256
    assert body["cost"]["input_tokens"] == 100 and body["cost"]["output_tokens"] == 20 and body["cost"]["latency_ms"] >= 2000
    assert body["verification"]["findings_by_status"] == {"observed": 1}


def test_missing_or_invalid_values_count_as_unknown_not_zero():
    assert usage.normalize(None) is None
    assert usage.normalize({}) is None
    assert usage.normalize({"input": -1, "output": "7", "total": True}) is None
    assert usage.tokens(None, "input") == 0
    partial = usage.normalize({"outputTokens": 9})
    assert partial["input"] is None and partial["output"] == 9 and partial["total"] == 9
