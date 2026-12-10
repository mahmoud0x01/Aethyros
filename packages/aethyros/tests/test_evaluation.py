import json
from pathlib import Path

import pytest

from aethyros import evaluation

DATASET = Path(__file__).resolve().parents[1] / "eval/records-v1.json"
MODEL = {"providerID": "local", "modelID": "fixture"}


def item(data, id):
    return next(entry for entry in data["items"] if entry["id"] == id)


def run(arm, status="COMPLETED", answer="", findings=(), uncertainties=(), calls=1):
    result = {"answer": answer, "findings": list(findings), "uncertainties": list(uncertainties)} if status == "COMPLETED" else None
    return {"item": "conflict-arrival", "arm": arm, "task_id": f"{arm}-task", "status": status, "result": result,
            "model_calls": calls, "latency_ms": 10, "input_tokens": None, "output_tokens": None, "calls_without_usage": calls}


def finding(statement, refs, status="supported"):
    return {"statement": statement, "status": status, "evidence_refs": refs, "limitations": []}


def test_dataset_is_valid_versioned_and_keeps_groups_in_one_split():
    data, digest = evaluation.load(DATASET)
    assert len(digest) == 64 and data["version"] == "1.0.0"
    assert {entry["split"] for entry in data["items"]} == {"dev", "holdout"}
    leaked = {**data, "items": data["items"] + [{**item(data, "conflict-arrival"), "id": "copy", "split": "holdout"}]}
    assert "group timestamp_conflict spans splits" in evaluation.validate(leaked)


def test_requests_carry_no_answer_key_and_match_across_arms():
    data, _ = evaluation.load(DATASET)
    for entry in data["items"]:
        bodies = [evaluation.request(entry, MODEL, arm, 4, 120) for arm in evaluation.ARMS]
        assert all(set(body) <= evaluation.REQUEST_FIELDS for body in bodies)
        assert all("rubric" not in json.dumps(body) and "forbidden" not in json.dumps(body) for body in bodies)
        shared = [{k: v for k, v in body.items() if k not in {"strategy", "execution"}} for body in bodies]
        assert shared[0] == shared[1] == shared[2]


def test_scoring_rewards_preserved_conflict_and_penalizes_overclaiming():
    data, _ = evaluation.load(DATASET)
    case = item(data, "conflict-arrival")
    good = evaluation.score(case, run("adaptive", answer="The records give 11:40 and 12:40 UTC; the arrival is unresolved.",
                                      findings=[finding("Record early reports 11:40 UTC.", ["early"]),
                                                finding("Record late reports 12:40 UTC.", ["late"])],
                                      uncertainties=["Which record is accurate is unknown."]))
    assert (good["correct"], good["evidence_coverage"], good["uncertainty_preserved"], good["unsupported_claims"]) == (True, 1.0, True, 0)
    bold = evaluation.score(case, run("direct", answer="It arrived at 11:40 and not 12:40.",
                                      findings=[finding("The definitive arrival time was 11:40.", ["early"])]))
    assert (bold["correct"], bold["evidence_coverage"], bold["uncertainty_preserved"], bold["unsupported_claims"]) == (False, 0.5, False, 1)
    failed = evaluation.score(case, run("fixed", status="BUDGET_EXCEEDED"))
    assert (failed["completed"], failed["correct"], failed["evidence_coverage"], failed["uncertainty_preserved"]) == (False, False, 0.0, False)


def test_forbidden_claims_count_only_when_asserted():
    pattern = "\\bR5 was released\\b"
    assert evaluation.asserts(pattern, "Parcel R5 was released at noon.")
    assert evaluation.asserts(pattern, "The hold is unclear. Then R5 was released.")
    assert not evaluation.asserts(pattern, "There is no record that parcel R5 was released.")
    assert not evaluation.asserts(pattern, "The records do not show that R5 was released.")


def test_scorer_v3_fixes_the_two_phrase_matching_false_negatives_found_by_hand():
    lost = "\\bcourier \\w+ lost\\b"
    assert evaluation.asserts(lost, "Therefore, the courier who lost parcel M4 is unknown.")  # the v2 defect
    assert not evaluation.asserts_v3(lost, "Therefore, the courier who lost parcel M4 is unknown.")
    assert evaluation.asserts_v3(lost, "The courier who lost parcel M4 was Ada.")
    assert evaluation.asserts_v3("\\blost by\\b", "It was lost by Ada, not by Ben.")  # negation past a comma
    assert not evaluation.asserts_v3("\\bR5 was released\\b", "There is no record that R5 was released.")
    text = "delivered at 14:00, before the 16:00 utc delivery window closed"
    assert "before the window" not in text and evaluation.mentions_v3("before the window", text)
    assert not evaluation.mentions_v3("not late", "the parcel was late, not early")
    data, _ = evaluation.load(DATASET)
    late = item(data, "premise-late")
    direct = {**run("direct", answer="The records do not show that K2 was delivered late; it was delivered at 14:00 UTC, "
                    "before the 16:00 UTC delivery window closed.",
                    findings=[finding("Delivered at 14:00 UTC.", ["delivery"], "observed")]), "item": "premise-late"}
    assert not evaluation.score(late, direct)["correct"]
    v3 = evaluation.score(late, direct, evaluation.SCORER_V3)
    assert v3["correct"] and v3["scorer"] == evaluation.SCORER_V3


def test_scorer_v3_keeps_every_v2_match_and_does_not_reverse_meaning():
    assert evaluation.mentions_v3("divert", "the shipment was diverted at noon")  # v2 substring match kept
    assert evaluation.asserts_v3("\\bR5 was released\\b", "R5 was released and the cause is unknown.")
    assert evaluation.asserts_v3("\\bR5 was released\\b", "R5 was released, which is not disputed.")
    assert not evaluation.mentions_v3("not lost", "it is not known if it was lost")
    assert evaluation.mentions_v3("not lost", "the parcel was not lost")
    data, _ = evaluation.load(DATASET)
    for entry in data["items"]:  # v3 credits at least what v2 credits on every required term
        for term in entry["rubric"]["required_terms"] + [t for group in entry["rubric"]["any_terms"] for t in group]:
            assert evaluation.mentions_v3(term, f"prefix {term.casefold()} suffix")


def test_frontier_counts_a_failed_run_as_wrong_under_the_judge_and_refuses_a_mismatched_scorer():
    data, _ = evaluation.load(DATASET)
    case = item(data, "conflict-arrival")
    rows = [evaluation.score(case, {**run("direct", **RIGHT), "rep": 0}), evaluation.score(case, {**run("direct", **RIGHT), "rep": 1}),
            evaluation.score(case, {**run("adaptive", **RIGHT), "rep": 0}), evaluation.score(case, {**run("adaptive", status="FAILED"), "rep": 1})]
    judged = [{"item": "conflict-arrival", "arm": arm, "rep": rep, "source": "judge:x/y", "status": "judged", "verdict": "correct"}
              for arm, rep in (("direct", 0), ("direct", 1), ("adaptive", 0))]
    front = evaluation.frontier(rows, judged, "judge:x/y")
    assert front["tiers"]["all"]["adaptive"]["quality"] == 0.5 and front["tiers"]["all"]["adaptive"]["quality_n"] == 2
    decided = evaluation.decide_v2(front, {"baseline_arm": "direct", "candidate_arms": ["adaptive"], "rules": {
        "quality_margin": 0.0, "release_margin": 0.0, "max_unsupported_increase": 0.0, "max_judge_disagreement": 0.25}})
    assert decided["tiers"]["all"]["acceptable"] == ["direct"] and decided["tiers"]["all"]["decision"] == "use direct"
    with pytest.raises(ValueError, match="primary scorer"):
        evaluation.frontier(rows, [], evaluation.SCORER_V3)


def test_report_keeps_failures_in_denominators_and_pairs_items():
    data, _ = evaluation.load(DATASET)
    case = item(data, "conflict-arrival")
    right = dict(answer="11:40 and 12:40 conflict.", findings=[finding("Records report 11:40 and 12:40.", ["early", "late"])],
                 uncertainties=["Unresolved."])
    scores = [evaluation.score(case, run("direct", status="FAILED")),
              evaluation.score(case, run("adaptive", calls=3, **right))]
    result = evaluation.report(scores, {"dataset_sha256": "x"})
    assert result["arms"]["direct"]["correct"] == {"value": 0.0, "n": 1, "interval_95": [0.0, 0.7935]}
    assert result["arms"]["adaptive"]["correct"]["value"] == 1.0
    assert result["arms"]["direct"]["status"] == {"FAILED": 1}
    assert result["paired"]["adaptive_vs_direct"] == {
        "n": 1, "wins": 1, "losses": 0, "ties": 0, "mean_delta": 1.0,
        "items": [{"item": "conflict-arrival", "rep": 0, "category": "conflicting_evidence", "delta": 1, "extra_calls": 2}]}
    assert set(result["metrics"]) >= {"correct", "unsupported_claim_rate", "tokens"}
    assert result["scorer"] == evaluation.SCORER
    assert evaluation.report(scores, {"dataset_sha256": "x"}) == result  # rescoring is deterministic


RIGHT = dict(answer="11:40 and 12:40 conflict.", findings=[finding("Records report 11:40 and 12:40.", ["early", "late"])],
             uncertainties=["Unresolved."])


def test_ablation_requests_remove_exactly_one_operation_and_keep_the_match():
    data, _ = evaluation.load(DATASET)
    case = item(data, "conflict-arrival")
    full = evaluation.request(case, MODEL, "adaptive", 4, 120)
    for arm in evaluation.ABLATIONS:
        body = evaluation.request(case, MODEL, arm, 4, 120)
        omitted = arm.removeprefix("adaptive-no-")
        assert body["strategy"] == "adaptive" and body["execution"]["mode"] == "adaptive"
        assert set(evaluation.OPERATIONS) - set(body["execution"]["allowed_operations"]) == {omitted}
        assert {k: v for k, v in body.items() if k != "execution"} == {k: v for k, v in full.items() if k != "execution"}


def test_ablation_scope_runs_only_omissions_that_change_the_plan():
    from qa.evaluate import ablation_scope
    data, _ = evaluation.load(DATASET)
    cases = [item(data, "lookup-color"), item(data, "conflict-arrival")]
    skip, identical = ablation_scope(cases, ("adaptive", *evaluation.ABLATIONS), MODEL, 4, 120)
    running = {arm for arm in evaluation.ABLATIONS if ("conflict-arrival", arm) not in skip}
    assert running == {"adaptive-no-epistemic", "adaptive-no-flexibility"}
    # Nothing to compare on a one-step lookup, so full adaptive is skipped there too.
    assert ("lookup-color", "adaptive") in skip and ("conflict-arrival", "adaptive") not in skip
    assert all(not entry["plan"]["revision_planner_reachable"] for entry in identical)


def test_judge_sees_the_answer_and_reference_but_not_the_arm_or_its_cost():
    data, _ = evaluation.load(DATASET)
    case = item(data, "conflict-arrival")
    stated = run("adaptive", calls=3, answer="11:40 and 12:40 conflict.",
                 findings=[{**finding("Records report 11:40 and 12:40.", ["early", "late"]), "confidence": 0.7}])
    fields, prior = evaluation.judge_request(case, stated)
    text = json.dumps([fields, prior])
    assert set(fields) == {"objective", "sources"} and set(prior) == {"reference", "answer_under_review"}
    assert prior["reference"]["must_cite"] == ["early", "late"]
    assert not any(word in text for word in ("adaptive", "adaptive-task", "model_calls", "latency", "confidence", "0.7"))
    # Limitation sentences only the adaptive controller writes would reveal the arm.
    appended = {**stated, "result": {**stated["result"], "uncertainties": [
        "Times conflict.", "Record disagreements must be accounted for when using this answer.",
        "Some analysis did not complete (flexibility).", "The independent verifier could not check every evidence-backed claim."]}}
    assert evaluation.judge_request(case, appended)[1]["answer_under_review"]["uncertainties"] == ["Times conflict."]


def test_judgment_rows_keep_failures_in_denominators_with_provenance():
    answered = run("adaptive", **RIGHT)
    verdict = evaluation.Judgment(verdict="correct", overclaims=[], uncertainty_preserved=True,
                                  claims=[evaluation.ClaimTruth(claim=0, truth="true")], rationale="Fine.")
    graded = evaluation.judgment_row(answered, "judge:x/y", "sha", verdict)
    assert (graded["status"], graded["verdict"], graded["template"], graded["source"]) == ("judged", "correct", evaluation.JUDGE_TEMPLATE, "judge:x/y")
    missing = evaluation.judgment_row(run("direct", status="BUDGET_EXCEEDED"), "judge:x/y", None)
    assert (missing["status"], missing["verdict"]) == ("no_answer", "incorrect")
    broken = evaluation.judgment_row(run("fixed", **RIGHT), "judge:x/y", "sha", error="provider_quota")
    assert broken["status"] == "judge_failed" and "verdict" not in broken
    scores = [evaluation.score(item(evaluation.load(DATASET)[0], "conflict-arrival"), r)
              for r in (answered, run("direct", status="BUDGET_EXCEEDED"), run("fixed", **RIGHT))]
    lanes = evaluation.judged(scores, [graded, missing, broken])
    arms = lanes["sources"]["judge:x/y"]["arms"]
    assert arms["direct"]["judge_correct"] == {"value": 0.0, "n": 1}  # the failed run stays in n
    assert arms["fixed"] == {"judge_correct": {"value": None, "n": 0}, "judge_failed": 1, "no_answer": 0, "partially_correct": 0}


def test_agreement_reports_rate_kappa_and_each_disagreement():
    a = {("i", "x", 0): True, ("i", "y", 0): True, ("j", "x", 0): False, ("j", "y", 0): False}
    b = {("i", "x", 0): True, ("i", "y", 0): False, ("j", "x", 0): False, ("j", "y", 0): False}
    result = evaluation._agreement(a, b)
    # observed 0.75; expected 0.5*0.25 + 0.5*0.75 = 0.5; kappa 0.5
    assert (result["n"], result["agreement"], result["kappa"], result["disagreement_rate"]) == (4, 0.75, 0.5, 0.25)
    assert result["disagreements"] == [{"item": "i", "arm": "y", "rep": 0, "first": True, "second": False}]
    assert evaluation._agreement({("i", "x", 0): True}, {("i", "x", 0): True})["kappa"] is None


def test_calibration_scores_stated_probabilities_and_counts_abstentions():
    data, _ = evaluation.load(DATASET)
    case = item(data, "conflict-arrival")
    stated = run("adaptive", answer="x", uncertainties=["u"], findings=[
        {**finding("a", ["early"]), "confidence": 0.9}, {**finding("b", ["late"]), "confidence": 0.2},
        finding("c", ["late"]), {**finding("d", ["late"]), "confidence": 0.5}])
    row = evaluation.score(case, stated)
    judgment = {"item": "conflict-arrival", "arm": "adaptive", "rep": 0, "status": "judged", "claims": [
        {"claim": 0, "truth": "true"}, {"claim": 1, "truth": "false"}, {"claim": 2, "truth": "true"},
        {"claim": 3, "truth": "not_assessable"}, {"claim": 9, "truth": "true"}]}
    result = evaluation.calibration([row], [judgment])
    assert result["n"] == 2 and result["brier"] == round((0.1 ** 2 + 0.2 ** 2) / 2, 4)
    assert result["counts"] == {"judged_claims": 5, "missing_confidence": 1, "not_assessable": 1, "unknown_claim_index": 1}
    assert result["ece"] == round(0.5 * 0.1 + 0.5 * 0.2, 4)
    assert result["label"].startswith("small sample") and len(result["pairs"]) == 2


def test_repetitions_pair_by_item_and_repetition():
    data, _ = evaluation.load(DATASET)
    case = item(data, "conflict-arrival")
    runs = [{**run("direct", **RIGHT), "rep": 0}, {**run("direct", status="FAILED"), "rep": 1},
            {**run("adaptive", status="FAILED"), "rep": 0}, {**run("adaptive", **RIGHT), "rep": 1}]
    paired = evaluation.report([evaluation.score(case, r) for r in runs], {})["paired"]["adaptive_vs_direct"]
    assert (paired["n"], paired["wins"], paired["losses"], paired["mean_delta"]) == (2, 1, 1, 0.0)


RULE = {"baseline_arm": "direct", "candidate_arms": ["adaptive"],
        "rules": {"min_mean_delta": 0.25, "max_unsupported_claim_rate_increase": 0.05, "max_completion_drop": 0.0,
                  "max_uncertainty_drop": 0.0, "max_call_ratio": 4, "max_latency_ratio": 4, "max_brier_increase": 0.05,
                  "max_judge_disagreement": 0.25}}


def test_decision_rule_adopts_only_when_every_declared_check_passes():
    data, _ = evaluation.load(DATASET)
    case = item(data, "conflict-arrival")
    win = [evaluation.score(case, run("direct", status="FAILED")), evaluation.score(case, run("adaptive", calls=3, **RIGHT))]
    decided = evaluation.decide(evaluation.report(win, {}), RULE)
    assert decided["classes"]["conflicting_evidence"]["decision"] == "adopt adaptive"
    assert decided["classes"]["all"]["candidates"]["adaptive"]["checks"]["calibration"] is True  # not assessable, recorded
    costly = [evaluation.score(case, run("direct", status="FAILED")), evaluation.score(case, run("adaptive", calls=5, **RIGHT))]
    decided = evaluation.decide(evaluation.report(costly, {}), RULE)
    assert decided["classes"]["all"]["decision"] == "keep direct"
    assert decided["classes"]["all"]["candidates"]["adaptive"]["checks"]["calls"] is False
    tie = [evaluation.score(case, run("direct", **RIGHT)), evaluation.score(case, run("adaptive", **RIGHT))]
    assert evaluation.decide(evaluation.report(tie, {}), RULE)["classes"]["all"]["decision"] == "keep direct"


def test_blinded_packet_hides_arms_and_imports_reviews_with_failures_counted():
    data, _ = evaluation.load(DATASET)
    runs = [{**run("direct", **RIGHT), "rep": 0}, {**run("adaptive", **RIGHT), "rep": 0}, {**run("fixed", status="FAILED"), "rep": 0}]
    packet, key = evaluation.blind_packet(data["items"], runs, seed=5)
    assert len(packet) == 2 and set(key) == {entry["code"] for entry in packet}
    assert not any(arm in json.dumps(packet) for arm in ("direct-task", "adaptive-task", '"arm"'))
    reviews = [{"code": code, "reviewer": "r1", "verdict": "correct", "uncertainty_preserved": True} for code in key]
    rows = evaluation.import_reviews(reviews, key, runs)
    assert sorted((r["arm"], r["status"], r["source"]) for r in rows) == [
        ("adaptive", "judged", "human:r1"), ("direct", "judged", "human:r1"), ("fixed", "no_answer", "human:r1")]
