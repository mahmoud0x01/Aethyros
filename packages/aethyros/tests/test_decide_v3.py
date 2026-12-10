"""decide_v3 (cheapest_near_best): a deeper arm wins only where it is clearly better."""
import json
from pathlib import Path

from aethyros.evaluation import decide_v2, decide_v3

RULE = json.loads((Path(__file__).resolve().parents[1] / "eval/decision-v2.json").read_text())


def point(quality, calls, release=1.0, unsupported=0.0, n=4, latency=1000):
    return {"quality": quality, "quality_n": n, "release": release, "unsupported": unsupported,
            "calls": calls, "latency_ms": latency}


def front(**tiers):
    return {"primary": "records-rubric-v3", "tiers": tiers}


def test_deeper_arm_wins_where_clearly_better():
    tiers = {"hard": {"direct": point(0.5, 1), "adaptive": point(0.5, 1.2), "adaptive-deep": point(0.9, 3.5)}}
    assert decide_v3(front(**tiers), RULE)["tiers"]["hard"]["decision"] == "use adaptive-deep"


def test_cheapest_wins_within_the_margin():
    tiers = {"easy": {"direct": point(0.95, 1), "adaptive-deep": point(1.0, 3.8)}}
    assert decide_v3(front(**tiers), RULE)["tiers"]["easy"]["decision"] == "use direct"


def test_v2_could_only_choose_direct_in_the_same_case():
    tiers = {"hard": {"direct": point(0.5, 1), "adaptive-deep": point(0.9, 3.5)}}
    assert decide_v2(front(**tiers), {**RULE, "rules": {**RULE["rules"]}})["tiers"]["hard"]["decision"] == "use direct"


def test_withheld_releases_disqualify():
    tiers = {"hard": {"direct": point(0.5, 1), "adaptive-deep": point(0.9, 3.5, release=0.6)}}
    decided = decide_v3(front(**tiers), RULE)["tiers"]["hard"]
    assert decided["decision"] == "use direct" and "adaptive-deep" not in decided["acceptable"]


def test_unsupported_claims_disqualify():
    tiers = {"hard": {"direct": point(0.5, 1), "adaptive-deep": point(0.9, 3.5, unsupported=0.05)}}
    assert decide_v3(front(**tiers), RULE)["tiers"]["hard"]["decision"] == "use direct"


def test_judge_disagreement_makes_a_switch_inconclusive():
    tiers = {"hard": {"direct": point(0.5, 1), "adaptive-deep": point(0.9, 3.5)}}
    decided = decide_v3(front(**tiers), RULE, disagreement=0.4)["tiers"]["hard"]
    assert decided["decision"] == "inconclusive: keep direct"


def test_too_few_graded_runs_are_not_considered():
    tiers = {"hard": {"direct": point(0.5, 1), "adaptive-deep": point(1.0, 3.5, n=2)}}
    assert decide_v3(front(**tiers), RULE)["tiers"]["hard"]["decision"] == "use direct"
    assert decide_v3(front(hard={"adaptive-deep": point(1.0, 3)}), RULE)["tiers"]["hard"]["decision"] == "no baseline"


def test_declared_rule_is_complete():
    assert RULE["method"] == "cheapest_near_best" and RULE["baseline_arm"] == "direct"
    assert set(RULE["rules"]) >= {"quality_margin", "release_margin", "max_unsupported_increase", "min_graded_runs",
                                  "max_judge_disagreement"}
