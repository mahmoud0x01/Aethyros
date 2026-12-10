"""Phase 7 · learning side of the selection policy (no database, no model)."""
import json
from pathlib import Path

import pytest

from aethyros import evaluation, policy
from aethyros.contracts import Task

PACKAGE = Path(__file__).resolve().parents[1]
DECL = json.loads((PACKAGE / "eval/policy-learning-v1.json").read_text())


def task(**body):
    return Task.model_validate_json(json.dumps({"objective": "Which door does badge B-1 open?", "strategy": "auto",
                                                "model": {"providerID": "p", "modelID": "m"},
                                                "sources": [{"id": "a", "text": "B-1 opens door 3."}], **body}))


def rows(spec):
    """spec: {cell: {strategy: [correct per item]}} -> dataset with one run per item and strategy."""
    out = []
    for name, per in spec.items():
        for strategy, values in per.items():
            for i, ok in enumerate(values):
                out.append({"item": f"{name}-{i}", "rep": 0, "strategy": strategy, "cell": name, "correct": bool(ok),
                            "model_calls": 1 if strategy == "direct" else 2, "unsupported_claims": 0, "status": "COMPLETED",
                            "provider_drop": False, "latency_ms": 1,
                            "reward": (1.0 if ok else 0.0) - (0 if strategy == "direct" else 0.05)})
    return {"rows": out, "sha256": "x", "excluded": {}}


def test_features_come_from_the_request_alone():
    assert policy.task_cell(task()) == "question_answering/few"
    why = task(objective="Why did the build fail?", sources=[{"id": str(i), "text": f"r {i}"} for i in range(4)])
    assert policy.task_cell(why) == "causal_investigation/many"


def test_reward_matches_the_declaration():
    assert policy.reward({"correct": True, "model_calls": 1}) == 1.0
    assert policy.reward({"correct": True, "model_calls": 3}) == pytest.approx(0.9)
    assert policy.reward({"correct": False, "model_calls": 2}) == pytest.approx(-0.05)


def test_selector_switches_only_with_a_lower_bound_above_zero():
    strong = rows({"qa/few": {"direct": [0] * 6 + [1] * 4, "adaptive": [1] * 10, "adaptive-deep": [0] * 10,
                              "adaptive-reserve": [1] * 5 + [0] * 5}})
    fitted = policy.fit(strong, DECL)
    assert fitted["mapping"] == {"*": "direct", "qa/few": "adaptive"}
    assert fitted["changes_from_active"] == [{"cell": "qa/few", "active": "direct", "candidate": "adaptive"}]
    noisy = rows({"qa/few": {"direct": [1, 0] * 5, "adaptive": [0, 1] * 4 + [1, 1], "adaptive-deep": [0] * 10,
                             "adaptive-reserve": [1, 0] * 5}})
    assert policy.fit(noisy, DECL)["mapping"] == {"*": "direct"}


def test_the_argmax_alternative_must_pass_on_its_own():
    # adaptive has the higher mean but a noisy lower bound; reserve passes but is not the argmax: keep direct (declared).
    spec = {"qa/few": {"direct": [0] * 10,
                       "adaptive": [1, 1, 1, 1, 1, 1, 0, 0, 0, 0],
                       "adaptive-reserve": [1, 1, 1, 1, 1, 0, 0, 0, 0, 0],
                       "adaptive-deep": [0] * 10}}
    data = rows(spec)
    for row in data["rows"]:
        if row["strategy"] == "adaptive" and row["item"] in {"qa/few-0", "qa/few-1"}:
            row["reward"] = 4.0           # a large, unstable mean
    fitted = policy.fit(data, DECL)
    assert fitted["evidence"]["qa/few"]["argmax"] == "adaptive"
    choice = fitted["mapping"].get("qa/few", "direct")
    assert choice in ("direct", "adaptive") and choice != "adaptive-reserve"


def test_a_wildcard_change_counts_every_cell():
    changes = policy.diff({"*": "direct"}, {"*": "adaptive"})
    assert len(changes) == len(policy.ALL_CELLS) and {"code_analysis/many", "unknown/few"} <= {c["cell"] for c in changes}


def test_apply_keeps_the_caps_of_the_auto_task():
    applied = policy.apply(task(), "adaptive-deep")
    assert applied.max_dispatches == 3 and {"max_dispatches", "duration_seconds"} <= applied.model_fields_set


def test_under_sampled_or_unpaired_cells_keep_the_default():
    small = rows({"qa/few": {s: [0 if s == "direct" else 1] * 7 for s in policy.STRATEGIES}})
    fitted = policy.fit(small, DECL)
    assert fitted["mapping"] == {"*": "direct"} and fitted["evidence"]["qa/few"]["eligible"] is False
    unpaired = rows({"qa/few": {"direct": [0] * 10, "adaptive": [1] * 9, "adaptive-deep": [0] * 10, "adaptive-reserve": [0] * 10}})
    assert policy.fit(unpaired, DECL)["evidence"]["qa/few"]["paired"] is False


def test_guardrails_reject_a_seeded_regression_and_pass_an_improvement():
    data = rows({"qa/few": {"direct": [1] * 6 + [0] * 4, "adaptive": [1] * 10, "adaptive-deep": [0] * 10,
                            "adaptive-reserve": [1] * 6 + [0] * 4}})
    seeded = policy.evaluate({"*": "adaptive-deep"}, {"*": "direct"}, data, data, data, DECL)
    assert seeded["passed"] is False and seeded["outcome"] == "rejected"
    better = policy.evaluate({"*": "direct", "qa/few": "adaptive"}, {"*": "direct"}, data, data, data, DECL)
    assert better["passed"] is True and better["outcome"] == "pass"
    assert better["sets"]["holdout"]["candidate"]["correct"] == 1.0 and better["sets"]["holdout"]["active"]["correct"] == 0.6
    same = policy.evaluate({"*": "direct"}, {"*": "direct"}, data, data, data, DECL)
    assert same["outcome"] == "no_change"


def test_a_change_needs_holdout_evidence():
    train = rows({"qa/few": {"direct": [0] * 10, "adaptive": [1] * 10, "adaptive-deep": [0] * 10, "adaptive-reserve": [0] * 10}})
    holdout = rows({"qa/many": {s: [1] * 3 for s in policy.STRATEGIES}})
    report = policy.evaluate({"*": "direct", "qa/few": "adaptive"}, {"*": "direct"}, holdout, train, train, DECL)
    assert report["passed"] is False
    assert [g for g in report["guardrails"] if g["rule"].startswith("every_changed")][0]["passed"] is False


def test_apply_builds_a_valid_task_for_every_strategy():
    for strategy in policy.STRATEGIES:
        applied = policy.apply(task(policy_scope="canary", max_dispatches=4), strategy)
        assert applied.strategy == ("direct" if strategy == "direct" else "adaptive")
        assert applied.policy_scope is None and "max_output_tokens" not in applied.model_fields_set
    assert policy.apply(task(), "adaptive-deep").execution.mode == "deep"
    assert policy.apply(task(), "adaptive-reserve").execution.budget_policy == "reserve_revision"
    with pytest.raises(ValueError):
        Task.model_validate_json(json.dumps({"objective": "x", "model": {"providerID": "p", "modelID": "m"},
                                             "strategy": "direct", "policy_scope": "canary"}))


def test_mappings_are_validated():
    for bad in ({}, {"qa/few": "direct"}, {"*": "fixed"}, {"*": "adaptive-memory"}):
        with pytest.raises(ValueError):
            policy.validate_mapping(bad)


def test_dataset_excludes_what_the_declaration_excludes():
    data, digest = evaluation.load(PACKAGE / "eval/records-v3.json")
    dev = next(i for i in data["items"] if i["split"] == "dev")
    hold = next(i for i in data["items"] if i["split"] == "holdout")
    run = {"item": dev["id"], "arm": "direct", "status": "COMPLETED", "model_calls": 1, "latency_ms": 1,
           "result": {"answer": "x", "uncertainties": [], "findings": []}}
    stored = {"manifest": {"model": {"providerID": "nvidia", "modelID": "m"}, "policy": "p"},
              "runs": [run, {**run, "excluded": "provider_quota"}, {**run, "arm": "adaptive-memory"}, {**run, "item": hold["id"]}]}
    fixture = {"manifest": {"model": {"providerID": "halo-fixture", "modelID": "m"}}, "runs": [run]}
    built = policy.dataset(data, [("a", "sha-a", stored), ("b", "sha-b", fixture)])
    assert len(built["rows"]) == 1 and built["rows"][0]["cell"] == policy.item_cell(dev)
    assert built["excluded"] == {"fixture": 1, "provider_allowance": 1, "not_in_space": 1, "other_split": 1, "excluded_item": 0}
