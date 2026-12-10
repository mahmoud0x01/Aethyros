"""Phase 6.09 · the memory arm, the frozen snapshot builder and the memory report (no model calls)."""
import json
from pathlib import Path

from aethyros import evaluation

PACKAGE = Path(__file__).resolve().parents[1]


def dataset():
    return evaluation.load(PACKAGE / "eval/records-v2.json")


def answer(item, statement, refs, status="observed"):
    return {"answer": statement, "uncertainties": [], "findings": [{"statement": statement, "status": status,
                                                                  "evidence_refs": refs, "limitations": []}]}


def test_memory_arm_differs_from_adaptive_only_by_the_memory_switch():
    data, _ = dataset()
    item = data["items"][0]
    model = {"providerID": "p", "modelID": "m"}
    plain = evaluation.request(item, model, "adaptive", 4, 180)
    memory = evaluation.request(item, model, "adaptive-memory", 4, 180)
    assert memory.pop("memory") == {"retrieve": True} and memory == plain
    assert "adaptive-memory" in evaluation.ORDER and set(evaluation.request(item, model, "adaptive-memory", 4, 180)) <= evaluation.REQUEST_FIELDS


def test_snapshot_keeps_only_record_backed_claims_of_correct_dev_answers():
    data, digest = dataset()
    dev = next(i for i in data["items"] if i["split"] == "dev")
    holdout = next(i for i in data["items"] if i["split"] == "holdout")
    ref = dev["sources"][0]["id"]
    good = {"item": dev["id"], "arm": "direct", "status": "COMPLETED", "task_id": "t1",
            "result": answer(dev, "x", [ref]), "model_calls": 1, "latency_ms": 1}
    runs = [good, {**good, "item": holdout["id"], "task_id": "t2"}]
    original = evaluation.score
    try:
        evaluation.score = lambda item, run, scorer=None: {"correct": True}
        snap = evaluation.memory_snapshot(data, digest, runs + [
            {**good, "task_id": "t3", "result": answer(dev, "y", ["not-a-record"])},
            {**good, "task_id": "t4", "result": answer(dev, "z", [])},
            {**good, "task_id": "t5", "result": answer(dev, "w", [ref], status="hypothesis")},
            {**good, "task_id": "t6", "result": answer(dev, "X", [ref])},   # a duplicate statement
        ])
    finally:
        evaluation.score = original
    assert [r["origin"]["task_id"] for r in snap["records"]] == ["t1"]
    record = snap["records"][0]
    assert record["evidence"] == [{"source_id": ref, "text": dev["sources"][0]["text"]}]
    assert record["validation"]["kind"] == "reference" and snap["split"] == "dev" and snap["dataset_sha256"] == digest


def test_memory_report_counts_retrieval_relevance_and_leakage():
    data, digest = dataset()
    dev = [i for i in data["items"] if i["split"] == "dev"][:2]
    holdout = next(i for i in data["items"] if i["split"] == "holdout")
    snap = {"name": "s", "split": "dev", "records": [{"origin": {"item": dev[0]["id"]}}, {"origin": {"item": dev[1]["id"]}}]}
    imports = [["mem_a", "mem_b"], ["mem_c", "mem_d"]]
    runs = [
        {"item": holdout["id"], "arm": "adaptive-memory", "status": "COMPLETED", "memory_used": [{"memory_id": "mem_c"}],
         "result": answer(holdout, "x", ["memory.1"])},
        {"item": holdout["id"], "arm": "adaptive-memory", "rep": 1, "status": "FAILED", "memory_used": [{"memory_id": "mem_zz"}],
         "result": None},
        {"item": holdout["id"], "arm": "adaptive", "status": "COMPLETED", "result": answer(holdout, "x", [])},
    ]
    report = evaluation.memory_report(data, runs, snap, imports)
    assert report["runs"] == 2 and report["retrieved"] == 2 and report["relevant"] == 0
    assert report["rows"][0]["from_items"] == [dev[0]["id"]] and report["runs_citing_memory"] == 1
    assert report["leakage"] == {"snapshot_items_outside_split": [], "retrieved_outside_snapshot": ["mem_zz"]}
    leaky = {**snap, "records": [{"origin": {"item": holdout["id"]}}]}
    assert evaluation.memory_report(data, [], leaky, [])["leakage"]["snapshot_items_outside_split"] == [holdout["id"]]


def test_memory_decision_applies_its_rules_in_order():
    decision = json.loads((PACKAGE / "eval/decision-v3-memory.json").read_text())

    def case(base, cand, drops=0, cited_wrong=0, leak=False, missing=0, stopped=None, n=10):
        scores, runs, rows = [], [], []
        manifest = {"items": [f"i{i}" for i in range(n)], "repetitions": 1, "stopped_early": stopped}
        for arm, rate in (("adaptive", base), ("adaptive-memory", cand)):
            for i in range(n - (missing if arm == "adaptive-memory" else 0)):
                ok = i < round(rate * n)
                scores.append({"arm": arm, "item": f"i{i}", "rep": 0, "correct": ok, "tier": "easy",
                               "model_calls": 1, "latency_ms": 10})
                dropped = arm == "adaptive-memory" and i >= n - drops
                runs.append({"arm": arm, "item": f"i{i}", "status": "FAILED" if dropped else "COMPLETED",
                             "error_type": "provider_failure" if dropped else None})
                if arm == "adaptive-memory":
                    rows.append({"item": f"i{i}", "rep": 0, "status": "COMPLETED", "from_items": [],
                                 "answer_cites_memory": ["memory.1"] if (not ok and i < n - drops and
                                                                         sum(1 for r in rows if r["answer_cites_memory"]) < cited_wrong) else []})
        report = {"rows": rows, "runs": 10, "runs_with_retrieval": 0, "retrieved": 0, "relevant": 0,
                  "retrieval_precision": None, "runs_citing_memory": 0,
                  "leakage": {"snapshot_items_outside_split": ["x"] if leak else [], "retrieved_outside_snapshot": []}}
        return evaluation.decide_memory(scores, runs, report, decision, manifest)["outcome"]

    assert case(.7, .7) == "no_harm"
    assert case(.7, .6) == "no_harm"                 # exactly 0.10 is not "more than 0.10"
    assert case(.8, .7, n=20) == "no_harm"          # the float case: 0.8 - 0.1 > 0.7 in floating point
    assert case(.8, .65, n=20) == "memory_harms"
    assert case(.7, .5) == "memory_harms"
    assert case(.7, .7, missing=1) == "inconclusive"   # every planned run must be present
    assert case(.7, .7, stopped={"reason": "provider_quota"}) == "inconclusive"
    assert case(.5, .5, cited_wrong=2) == "memory_harms"
    assert case(.7, .5, drops=3) == "inconclusive"   # inconclusive is checked before harm
    assert case(.7, .7, leak=True) == "invalid"


def test_frozen_snapshot_matches_its_declaration():
    import hashlib
    decision = json.loads((PACKAGE / "eval/decision-v3-memory.json").read_text())
    raw = (PACKAGE / decision["snapshot"]["file"]).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == decision["snapshot"]["sha256"]
    snap = json.loads(raw)
    data, digest = dataset()
    splits = {item["id"]: item["split"] for item in data["items"]}
    assert snap["dataset_sha256"] == digest and {splits[r["origin"]["item"]] for r in snap["records"]} == {"dev"}
