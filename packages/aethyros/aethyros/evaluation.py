"""Phase 5 evaluation: dataset checks, matched task requests and scoring of stored results.

Deterministic scoring reads stored task results only and never calls a model, so a stored run can be rescored exactly.
The rubric stays here: `request` builds the task body from the objective and records alone. The judge lane
(`judge_request`) is the only place a rubric reaches a model, in a separate call after generation, blinded to the arm."""
import hashlib
import json
import random
import re
from collections import Counter
from pathlib import Path
from typing import Literal, get_args

from pydantic import Field

from .contracts import BACKED, Contract, Operation, Text

ARMS = ("direct", "fixed", "adaptive")
OPERATIONS = get_args(Operation)
# Full adaptive with one operation removed from its allowlist (5.06). Hard limits stay active in every arm.
ABLATIONS = tuple(f"adaptive-no-{name}" for name in OPERATIONS)
# Phase 5.1 strategy variants: budget reservation (5.1.06), conditional verification (5.1.05), forced inclusion (5.1.04).
VARIANT_SETTINGS = {
    "adaptive-reserve": {"budget_policy": "reserve_revision"},
    "adaptive-affordable": {"budget_policy": "affordable_review"},
    "adaptive-verify-always": {"verify_policy": "always"},
    "adaptive-verify-never": {"verify_policy": "never"},
    # Always-on cognition inside the same cap: tests whether the classifier misses cases where more work helps.
    "adaptive-deep": {"mode": "deep"},
    **{f"adaptive-plus-{name}": {"include_operations": [name]} for name in OPERATIONS if name != "metareasoning"},
}
VARIANTS = tuple(VARIANT_SETTINGS)
# Phase 6.09: full adaptive that also retrieves permitted memory. It differs from "adaptive" only in the memory switch.
MEMORY_ARMS = ("adaptive-memory",)
ORDER = ARMS + ABLATIONS + VARIANTS + MEMORY_ARMS
# v2: a forbidden claim counts only when its sentence asserts it. v1 also matched negated sentences
# such as "there is no record that R5 was released".
SCORER = "records-rubric-v2"
# v3: a negation shortly after the match also negates it ("the courier who lost M4 is unknown"), and a required
# phrase matches with a few words between its words ("before the 16:00 UTC delivery window" for "before the window").
SCORER_V3 = "records-rubric-v3"
SCORERS = (SCORER, SCORER_V3)
# The window after the match stays inside its clause: it never crosses a comma, a semicolon or a conjunction or
# relative word, so "R5 was released and the cause is unknown" still asserts the release.
_CLAUSE_WORD = r"(?!(?:and|but|or|while|although|though|because|which|who|that|so|yet)\b)\w+[^\w,;]+"
AFTER_NEGATION = re.compile(r"^[^\w,;]*(?:" + _CLAUSE_WORD + r"){0,6}?(?:is|are|was|were|remains?|stays?)?[^\w,;]*"
                            r"(?:unknown|unclear|not|unestablished|undetermined|uncertain|unsupported|unproven)\b"
                            r"|^[^\w,;]*(?:" + _CLAUSE_WORD + r"){0,4}?(?:cannot|can't|could not) be\b", re.I)
# A phrase that starts with a negation must appear as written; gaps could reverse it ("not known if it was lost").
NEGATED_PHRASE = {"not", "no", "never", "none", "nothing", "neither", "nor"}
PHRASE_GAP = 4
JUDGE_TEMPLATE = "records-judge-v1"
JUDGE_INSTRUCTION = (
    "You are grading one answer to the objective. You do not know how it was produced. Use the supplied records and "
    "the reference in prior_findings. Grade correct when the answer states what the reference requires and makes no "
    "claim the records do not support, partially_correct when it is incomplete but makes no unsupported claim, and "
    "incorrect otherwise. List each unsupported or overconfident claim in overclaims. For every numbered claim of the "
    "answer, judge whether it is true given the records: true, false, or not_assessable when the records cannot decide it."
)
# Limitation sentences the adaptive controller appends to an answer (aethyros/api.py). They reveal the arm, so the
# judge never sees them; the judge grades the uncertainty the model itself wrote.
CONTROLLER_LIMITATIONS = ("The review identified gaps in the available evidence.", "Some analysis did not complete (",
                          "Record disagreements must be accounted for when using this answer.", "The independent verifier ")
NEGATION = re.compile(r"\b(no|not|never|cannot|without|unknown|nor|neither|none)\b|n't", re.I)
# Every reported metric with its denominator, missing-data rule and direction of improvement.
METRICS = {
    "completion": {"denominator": "all runs", "missing": "failed, cancelled and over-budget runs count as not completed. "
                   "A run the provider refused for allowance or credentials (provider_quota, provider_auth) stops the "
                   "evaluation and is listed in the manifest's excluded_runs instead of being scored", "better": "higher"},
    "correct": {"denominator": "all runs", "missing": "a run without a released answer counts as incorrect", "better": "higher"},
    "evidence_coverage": {"denominator": "runs of items that name required records",
                          "missing": "a run without a released answer scores 0", "better": "higher"},
    "evidence_precision": {"denominator": "released answers that cite at least one record",
                           "missing": "answers citing nothing are excluded and counted in n", "better": "higher"},
    "unsupported_claim_rate": {"denominator": "record-backed claims in released answers",
                               "missing": "runs without a released answer contribute no claims", "better": "lower"},
    "uncertainty_preserved": {"denominator": "runs of items that require preserved uncertainty",
                              "missing": "a run without a released answer counts as not preserved", "better": "higher"},
    "model_calls": {"denominator": "all runs", "missing": "none: every reserved call is settled", "better": "lower"},
    "latency_ms": {"denominator": "all runs", "missing": "none", "better": "lower"},
    "tokens": {"denominator": "settled calls that reported provider usage",
               "missing": "calls without usage are excluded and counted separately", "better": "lower"},
    "judge_correct": {"denominator": "all runs", "missing": "a run without a released answer is graded incorrect without a "
                      "judge call; a failed judge call is counted in judge_failed and excluded from n", "better": "higher"},
    "brier": {"denominator": "claims with a stated confidence that the judge found true or false",
              "missing": "claims without confidence and not_assessable claims are counted and excluded", "better": "lower"},
}
REQUEST_FIELDS = {"objective", "sources", "model", "strategy", "max_dispatches", "duration_seconds", "execution", "verifier",
                  "memory"}


class ClaimTruth(Contract):
    claim: int = Field(ge=0, le=23)
    truth: Literal["true", "false", "not_assessable"]


class Judgment(Contract):
    verdict: Literal["correct", "partially_correct", "incorrect"]
    overclaims: list[Text] = Field(max_length=12)
    uncertainty_preserved: bool
    claims: list[ClaimTruth] = Field(max_length=24)
    rationale: Text


def load(path):
    raw = Path(path).read_bytes()
    data = json.loads(raw)
    problems = validate(data)
    if problems:
        raise ValueError("; ".join(problems))
    return data, hashlib.sha256(raw).hexdigest()


def validate(data):
    problems = []
    ids = [item["id"] for item in data["items"]]
    if len(ids) != len(set(ids)):
        problems.append("duplicate item id")
    splits = {}
    for item in data["items"]:
        if item["split"] not in {"dev", "holdout"}:
            problems.append(f"{item['id']}: unknown split")
        splits.setdefault(item["group"], set()).add(item["split"])
        known = {source["id"] for source in item["sources"]}
        rubric = item["rubric"]
        problems.extend(f"{item['id']}: unknown record {ref}"
                        for ref in rubric["required_refs"] + rubric["relevant_refs"] if ref not in known)
        for pattern in rubric["forbidden_patterns"]:
            try:
                re.compile(pattern)
            except re.error:
                problems.append(f"{item['id']}: invalid pattern")
    # Related cases share a group; a group split across dev and holdout would leak the holdout.
    problems.extend(f"group {group} spans splits" for group, seen in sorted(splits.items()) if len(seen) > 1)
    return problems


def request(item, model, arm, cap, duration, verifier=None):
    """The task body for one arm: the same objective, records, model, call cap and time for every arm. A configured
    verifier model goes to every adaptive arm, so verification variants differ only in their verify policy."""
    body = {"objective": item["objective"], "sources": item["sources"], "model": model,
            "strategy": "adaptive" if arm.startswith("adaptive") else arm, "max_dispatches": cap, "duration_seconds": duration}
    if arm in ("adaptive", *MEMORY_ARMS):
        body["execution"] = {"mode": "adaptive"}
    if arm in MEMORY_ARMS:
        body["memory"] = {"retrieve": True}
    if arm in ABLATIONS:
        omitted = arm.removeprefix("adaptive-no-")
        body["execution"] = {"mode": "adaptive", "allowed_operations": [name for name in OPERATIONS if name != omitted]}
    if arm in VARIANT_SETTINGS:
        body["execution"] = {"mode": "adaptive", **VARIANT_SETTINGS[arm]}
    if verifier and arm.startswith("adaptive"):
        body["verifier"] = verifier
    return body


def planned(item, model, arm, cap, duration, verifier=None):
    """The graph an adaptive arm plans for an item, computed without a model call. Used to find ablations that
    cannot change behavior at this cap, so live calls go only to (item, omission) pairs whose plan differs."""
    from . import adaptive
    from .contracts import Task
    task = Task.model_validate_json(json.dumps(request(item, model, arm, cap, duration, verifier)))
    profile = adaptive.classify(task)
    policy = adaptive.resolve(task, profile)
    nodes = adaptive.plan(profile, task, policy)
    # The revision planner only runs when a full revision with its proposal still fits after the first graph.
    reachable = ("metareasoning" in policy.allowed_operations
                 and cap - len(adaptive.model_nodes(nodes, task)) >= 4 + policy.verify)
    return {"nodes": [node.name for node in nodes], "omitted_checks": list(policy.omitted_checks),
            "verify": policy.verify, "revision_planner_reachable": reachable,
            "revision_fits": cap - len(adaptive.model_nodes(nodes, task)) >= 2 + policy.verify,
            "violations": [issue["rule"] for issue in adaptive.violations(nodes, task, profile, policy)]}


def score(item, run, scorer=SCORER):
    rubric = item["rubric"]
    claims = asserts if scorer == SCORER else asserts_v3
    mentions = (lambda term, text: term.casefold() in text) if scorer == SCORER else mentions_v3
    if scorer not in SCORERS:
        raise ValueError(f"unknown scorer {scorer}")
    body = run["result"] if run["status"] == "COMPLETED" else None
    findings = body["findings"] if body else []
    folded = " ".join([body["answer"], *(f["statement"] for f in findings)]).casefold() if body else ""
    cited = {ref for finding in findings for ref in finding["evidence_refs"]}
    backed = [f for f in findings if f["status"] in BACKED]
    patterns = rubric["forbidden_patterns"]
    unsupported = [f for f in backed if any(claims(p, f["statement"]) for p in patterns)]
    answer_overclaims = bool(body) and any(claims(p, body["answer"]) for p in patterns)
    terms = (all(mentions(term, folded) for term in rubric["required_terms"])
             and all(any(mentions(term, folded) for term in group) for group in rubric["any_terms"]))
    required = set(rubric["required_refs"])
    clean = not unsupported and not answer_overclaims
    return {
        "item": item["id"], "arm": run["arm"], "rep": run.get("rep", 0), "category": item["category"],
        "tier": item.get("tier"), "scorer": scorer,
        "status": run["status"], "task_id": run.get("task_id"),
        "completed": run["status"] == rubric["expected_status"],
        "correct": bool(body) and terms and clean,
        "evidence_coverage": round(len(required & cited) / len(required), 4) if required else None,
        "evidence_precision": round(len(cited & set(rubric["relevant_refs"])) / len(cited), 4) if cited else None,
        "backed_claims": len(backed), "unsupported_claims": len(unsupported),
        "uncertainty_preserved": (bool(body) and bool(body["uncertainties"]) and clean)
        if rubric["must_preserve_uncertainty"] else None,
        "model_calls": run["model_calls"], "latency_ms": run["latency_ms"],
        "input_tokens": run.get("input_tokens"), "output_tokens": run.get("output_tokens"),
        "calls_without_usage": run.get("calls_without_usage", 0),
        # Stated claim probabilities, kept for calibration against judged outcomes.
        "confidences": [f.get("confidence") for f in findings],
    }


def memory_snapshot(data, digest, runs, scorer=SCORER_V3, split="dev", name=None):
    """A frozen memory snapshot (6.09) from stored runs of one split: every record-backed claim of an answer the rubric
    graded correct, with the records it cites. Claims citing nothing, or a record the item does not have, are left out.
    The validation is the reference check itself, recorded as such, never presented as a human or verifier decision."""
    by_id = {item["id"]: item for item in data["items"]}
    records, seen = [], set()
    for run in sorted(runs, key=lambda r: (r["item"], r["arm"], r.get("rep", 0))):
        item = by_id.get(run["item"])
        if item is None or item["split"] != split or run.get("excluded") or not score(item, run, scorer)["correct"]:
            continue
        texts = {source["id"]: source["text"] for source in item["sources"]}
        for finding in run["result"]["findings"]:
            refs = finding["evidence_refs"]
            key = (item["id"], finding["statement"].strip().casefold())
            if finding["status"] not in {"observed", "supported"} or not refs or not set(refs) <= texts.keys() or key in seen:
                continue
            seen.add(key)
            records.append({"statement": finding["statement"], "classification": finding["status"],
                            "evidence": [{"source_id": ref, "text": texts[ref]} for ref in sorted(set(refs))],
                            "validation": {"kind": "reference", "scorer": scorer, "dataset_sha256": digest,
                                           "rule": "claim of an answer graded correct against the dev reference"},
                            "origin": {"dataset": data["dataset"], "item": item["id"], "task_id": run.get("task_id"),
                                       "arm": run["arm"]}})
    body = json.dumps(records, sort_keys=True, ensure_ascii=False)
    return {"name": name or f"{data['dataset']}-{data['version']}-{split}-{hashlib.sha256(body.encode()).hexdigest()[:12]}",
            "split": split, "dataset_sha256": digest, "scorer": scorer, "records": records}


def memory_report(data, runs, snapshot, imports):
    """Retrieval, relevance and leakage for memory arms. A retrieved fact is relevant when it came from an item of the
    same group; across splits no group is shared, so on the holdout every retrieval is off-topic by construction.
    imports: the memory IDs of each import of the snapshot, in record order (one list per evaluation session)."""
    by_id = {item["id"]: item for item in data["items"]}
    origin = {memory_id: record["origin"]["item"] for ids in imports for memory_id, record in zip(ids, snapshot["records"])}
    holdout_in_snapshot = sorted({record["origin"]["item"] for record in snapshot["records"]
                                  if by_id.get(record["origin"]["item"], {}).get("split") != snapshot["split"]})
    rows = []
    for run in runs:
        if run["arm"] not in MEMORY_ARMS:
            continue
        used = run.get("memory_used") or []
        group = by_id[run["item"]]["group"]
        cited = sorted({ref for finding in ((run.get("result") or {}).get("findings") or []) for ref in finding["evidence_refs"]
                        if ref.startswith("memory.")}) if run["status"] == "COMPLETED" else []
        rows.append({"item": run["item"], "rep": run.get("rep", 0), "status": run["status"], "retrieved": len(used),
                     "relevant": sum(by_id.get(origin.get(u["memory_id"]), {}).get("group") == group for u in used),
                     "unknown_memory": [u["memory_id"] for u in used if u["memory_id"] not in origin],
                     "from_items": [origin.get(u["memory_id"]) for u in used], "answer_cites_memory": cited})
    retrieved = sum(row["retrieved"] for row in rows)
    return {"snapshot": snapshot["name"], "snapshot_records": len(snapshot["records"]), "snapshot_split": snapshot["split"],
            "runs": len(rows), "runs_with_retrieval": sum(bool(row["retrieved"]) for row in rows),
            "retrieved": retrieved, "relevant": sum(row["relevant"] for row in rows),
            "retrieval_precision": round(sum(row["relevant"] for row in rows) / retrieved, 4) if retrieved else None,
            "runs_citing_memory": sum(bool(row["answer_cites_memory"]) for row in rows),
            "leakage": {"snapshot_items_outside_split": holdout_in_snapshot,
                        "retrieved_outside_snapshot": sorted({m for row in rows for m in row["unknown_memory"]})},
            "rows": rows}


# Error types that say the provider or the engine dropped the run, not that the system decided anything (decision-v3).
PROVIDER_ERRORS = {"provider_failure", "provider_unreachable", "provider_quota", "provider_auth", "engine_connect",
                   "engine_http", "engine_transport", "engine_unreachable"}


def decide_memory(scores, runs, report, decision, manifest):
    """eval/decision-v3-memory.json (memory_non_inferiority), applied in its declared order: invalid, inconclusive,
    memory_harms, no_harm. Everything else is reported beside the decision and does not change it.
    runs: every stored run, including runs excluded for provider allowance, which count as provider drops.
    The decision is inconclusive unless both arms hold every planned (item, repetition) and the run did not stop early."""
    baseline, candidate = decision["setup"]["arms"]
    rules = decision["rules"]
    planned = {(item, rep) for item in manifest["items"] for rep in range(manifest["repetitions"])}

    def arm(name):
        rows = [s for s in scores if s["arm"] == name]
        mine = [r for r in runs if r["arm"] == name]
        dropped = sum(r["status"] != "COMPLETED" and (r.get("excluded") or r.get("error_type") in PROVIDER_ERRORS) for r in mine)
        complete = {(s["item"], s["rep"]) for s in rows} == planned and len(rows) == len(planned)
        return {"runs": len(rows), "planned": len(planned), "complete": complete,
                "correct_count": sum(s["correct"] for s in rows),
                "correct": round(sum(s["correct"] for s in rows) / len(rows), 4) if rows else None,
                "provider_dropped": dropped, "provider_drop_rate": round(dropped / len(planned), 4) if planned else None,
                "mean_calls": round(sum(s["model_calls"] for s in rows) / len(rows), 3) if rows else None,
                "mean_latency_ms": round(sum(s["latency_ms"] for s in rows) / len(rows)) if rows else None,
                "by_tier": {tier: round(sum(s["correct"] for s in rows if s["tier"] == tier) /
                                        max(1, sum(s["tier"] == tier for s in rows)), 4)
                            for tier in sorted({s["tier"] for s in rows})}}

    summary = {baseline: arm(baseline), candidate: arm(candidate)}
    correct = {(s["item"], s["rep"]): s["correct"] for s in scores if s["arm"] == candidate}
    contaminated = [row for row in report["rows"] if row["answer_cites_memory"] and row["status"] == "COMPLETED"
                    and not correct.get((row["item"], row["rep"]), False)]
    leakage = report["leakage"]
    # "More than 0.10" in counts, so float rounding cannot turn exactly 0.10 into harm.
    n = len(planned)
    gap = (summary[baseline]["correct_count"] - summary[candidate]["correct_count"]) * 100 > 10 * n
    if leakage["snapshot_items_outside_split"] or leakage["retrieved_outside_snapshot"]:
        outcome, reason = "invalid", rules["1_invalid"]
    elif manifest.get("stopped_early") or not all(summary[a]["complete"] for a in summary) \
            or any(summary[a]["provider_drop_rate"] > 0.25 for a in summary):
        outcome, reason = "inconclusive", rules["2_inconclusive"] + " (also: every planned run must be present)"
    elif gap or len(contaminated) >= 2:
        outcome, reason = "memory_harms", rules["3_memory_harms"]
    else:
        outcome, reason = "no_harm", rules["4_no_harm"]
    return {"decision": decision["decision"], "method": decision["method"], "outcome": outcome, "rule": reason,
            "arms": summary, "difference_correct": round(summary[candidate]["correct"] - summary[baseline]["correct"], 4)
            if summary[candidate]["correct"] is not None and summary[baseline]["correct"] is not None else None,
            "contaminated_incorrect_runs": [{"item": r["item"], "rep": r["rep"], "from_items": r["from_items"]} for r in contaminated],
            "retrieval": {k: report[k] for k in ("runs", "runs_with_retrieval", "retrieved", "relevant", "retrieval_precision",
                                                 "runs_citing_memory")},
            "leakage": leakage, "consequence": decision["consequence"].get(outcome)}


def judge_request(item, run):
    """What a judge sees for one run: the objective, the records, the reference and the answer alone.
    No arm, task ID, status, call count, latency or stated confidence reaches the judge."""
    body = run["result"]
    answer = {"answer": body["answer"],
              "uncertainties": [u for u in body["uncertainties"] if not u.startswith(CONTROLLER_LIMITATIONS)],
              "claims": [{"claim": index, "statement": f["statement"], "classification": f["status"],
                          "evidence_refs": f["evidence_refs"]} for index, f in enumerate(body["findings"])]}
    rubric = item["rubric"]
    reference = {"expected": item["limitations"], "must_state": rubric["required_terms"],
                 "must_state_one_of_each": rubric["any_terms"], "must_cite": rubric["required_refs"],
                 "must_preserve_uncertainty": rubric["must_preserve_uncertainty"]}
    return {"objective": item["objective"], "sources": item["sources"]}, {"reference": reference, "answer_under_review": answer}


def judgment_row(run, source, template_sha256, judgment=None, *, error=None):
    """One graded run with its provenance. A run without a released answer is graded incorrect without a call."""
    base = {"item": run["item"], "arm": run["arm"], "rep": run.get("rep", 0), "task_id": run.get("task_id"),
            "source": source, "template": JUDGE_TEMPLATE, "template_sha256": template_sha256}
    if run["status"] != "COMPLETED":
        return {**base, "status": "no_answer", "verdict": "incorrect", "uncertainty_preserved": False, "overclaims": 0, "claims": []}
    if judgment is None:
        return {**base, "status": "judge_failed", "error_type": error}
    return {**base, "status": "judged", "verdict": judgment.verdict, "uncertainty_preserved": judgment.uncertainty_preserved,
            "overclaims": len(judgment.overclaims), "claims": [c.model_dump() for c in judgment.claims]}


def blind_order(runs, seed):
    """A seeded order for grading so arms are not judged in a fixed sequence. The seed is recorded in the manifest."""
    order = list(range(len(runs)))
    random.Random(seed).shuffle(order)
    return order


def blind_packet(items, runs, seed):
    """A blinded review packet for human graders and a separate key. Codes reveal nothing about the arm."""
    by_id = {item["id"]: item for item in items}
    packet, key = [], {}
    for position, index in enumerate(blind_order(runs, seed)):
        run = runs[index]
        if run["status"] != "COMPLETED":
            continue
        code = f"R{position + 1:03d}"
        task, prior = judge_request(by_id[run["item"]], run)
        packet.append({"code": code, **task, **prior})
        key[code] = {"item": run["item"], "arm": run["arm"], "rep": run.get("rep", 0), "task_id": run.get("task_id")}
    return packet, key


def import_reviews(reviews, key, runs):
    """Human grades from a blinded packet, in the judge row format, with the reviewer as the score source."""
    by_code = {(r["code"], r["reviewer"]): r for r in reviews}
    rows = []
    for (code, reviewer), review in sorted(by_code.items()):
        meta = key[code]
        run = next(r for r in runs if (r["item"], r["arm"], r.get("rep", 0)) == (meta["item"], meta["arm"], meta["rep"]))
        rows.append(judgment_row(run, f"human:{reviewer}", "blinded-packet", Judgment.model_validate(
            {"verdict": review["verdict"], "overclaims": review.get("overclaims", []),
             "uncertainty_preserved": review["uncertainty_preserved"], "claims": review.get("claims", []),
             "rationale": review.get("rationale") or "No rationale given."})))
    # Runs without an answer are graded incorrect for every reviewer so failures stay in the denominator.
    reviewers = sorted({r["reviewer"] for r in reviews})
    rows.extend(judgment_row(run, f"human:{reviewer}", "blinded-packet") for reviewer in reviewers
                for run in runs if run["status"] != "COMPLETED")
    return rows


def report(scores, manifest, judgments=()):
    arms = {}
    for arm in sorted({s["arm"] for s in scores}, key=ORDER.index):
        rows = [s for s in scores if s["arm"] == arm]
        backed = sum(s["backed_claims"] for s in rows)
        correct = [s["correct"] for s in rows]
        arms[arm] = {
            "runs": len(rows),
            "status": dict(Counter(s["status"] for s in rows)),
            "completion": _rate(rows, "completed"),
            "correct": {**_rate(rows, "correct"), "interval_95": _wilson(sum(correct), len(correct))},
            "evidence_coverage": _rate(rows, "evidence_coverage"),
            "evidence_precision": _rate(rows, "evidence_precision"),
            "unsupported_claim_rate": {"value": round(sum(s["unsupported_claims"] for s in rows) / backed, 4) if backed else None,
                                       "n": backed},
            "uncertainty_preserved": _rate(rows, "uncertainty_preserved"),
            "model_calls": {"mean": round(sum(s["model_calls"] for s in rows) / len(rows), 3),
                            "total": sum(s["model_calls"] for s in rows)},
            "latency_ms": {"mean": round(sum(s["latency_ms"] for s in rows) / len(rows)), "max": max(s["latency_ms"] for s in rows)},
            "tokens": {"input": sum(s["input_tokens"] or 0 for s in rows), "output": sum(s["output_tokens"] or 0 for s in rows),
                       "calls_without_usage": sum(s["calls_without_usage"] for s in rows)},
            "by_category": {category: _rate([s for s in rows if s["category"] == category], "correct")
                            for category in sorted({s["category"] for s in rows})},
        }
    paired = {f"{arm}_vs_direct": _paired(scores, arm, "direct") for arm in arms if arm != "direct" and "direct" in arms}
    paired.update({f"{arm}_vs_adaptive": _paired(scores, arm, "adaptive") for arm in arms
                   if arm in ABLATIONS + VARIANTS and "adaptive" in arms})
    result = {"manifest": manifest, "scorer": scores[0]["scorer"] if scores else SCORER, "metrics": METRICS, "arms": arms,
              "paired": paired, "rows": scores}
    if judgments:
        result["judged"] = judged(scores, judgments)
        result["calibration"] = {source: calibration(scores, [j for j in judgments if j["source"] == source])
                                 for source in sorted({j["source"] for j in judgments})}
    return result


def judged(scores, judgments):
    """Judge-lane rates per score source and arm, and disagreement between every pair of score sources."""
    sources = sorted({j["source"] for j in judgments})
    lanes = {(scores[0]["scorer"] if scores else SCORER): {_key(s): s["correct"] for s in scores}}
    rates = {}
    for source in sources:
        rows = [j for j in judgments if j["source"] == source]
        graded = {_key(j): j["verdict"] == "correct" for j in rows if j["status"] != "judge_failed"}
        lanes[source] = graded
        per_arm = {}
        for arm in sorted({j["arm"] for j in rows}, key=ORDER.index):
            values = [value for key, value in graded.items() if key[1] == arm]
            mine = [j for j in rows if j["arm"] == arm]
            per_arm[arm] = {"judge_correct": {"value": round(sum(values) / len(values), 4) if values else None, "n": len(values)},
                            "judge_failed": sum(j["status"] == "judge_failed" for j in mine),
                            "no_answer": sum(j["status"] == "no_answer" for j in mine),
                            "partially_correct": sum(j.get("verdict") == "partially_correct" for j in mine)}
        rates[source] = {"template": rows[0]["template"], "template_sha256": rows[0]["template_sha256"], "arms": per_arm}
    names = list(lanes)
    agreement = {f"{a}|{b}": _agreement(lanes[a], lanes[b]) for i, a in enumerate(names) for b in names[i + 1:]}
    return {"sources": rates, "agreement": agreement}


def calibration(scores, judgments, bins=10):
    """Brier score and binned expected calibration error over (stated confidence, judged truth) pairs.
    Abstentions are explicit: claims without a stated confidence and not_assessable claims are counted, not scored."""
    rows = {_key(s): s for s in scores}
    pairs, counts = [], Counter()
    for judgment in judgments:
        if judgment["status"] != "judged":
            continue
        row = rows[_key(judgment)]
        for claim in judgment["claims"]:
            counts["judged_claims"] += 1
            if claim["claim"] >= len(row["confidences"]):
                counts["unknown_claim_index"] += 1
                continue
            probability = row["confidences"][claim["claim"]]
            if claim["truth"] == "not_assessable":
                counts["not_assessable"] += 1
            elif probability is None:
                counts["missing_confidence"] += 1
            else:
                pairs.append({"item": row["item"], "arm": row["arm"], "rep": row["rep"], "category": row["category"],
                              "claim": claim["claim"], "p": probability, "outcome": int(claim["truth"] == "true")})
    summary = _calibrate(pairs, bins)
    by_arm = {arm: _calibrate([p for p in pairs if p["arm"] == arm], bins)
              for arm in sorted({p["arm"] for p in pairs}, key=ORDER.index)}
    # Category diagrams need enough pairs to mean anything; smaller categories report only their count.
    by_category = {category: (_calibrate(subset, bins) if len(subset) >= 20 else {"n": len(subset), "note": "too few pairs"})
                   for category in sorted({p["category"] for p in pairs})
                   for subset in [[p for p in pairs if p["category"] == category]]}
    return {**summary, "counts": dict(counts), "by_arm": by_arm, "by_category": by_category, "pairs": pairs}


def decide(result, decision):
    """Apply the pre-declared decision rule to a report, per task class, without changing the report."""
    rows = result["rows"]
    calibration_source = decision.get("calibration_source") or next(iter(result.get("calibration", {})), None)
    pairs = result.get("calibration", {}).get(calibration_source, {}).get("pairs", [])
    disagreement = {key: value for key, value in result.get("judged", {}).get("agreement", {}).items()
                    if key.startswith(SCORER + "|")}
    classes = {}
    for category in sorted({r["category"] for r in rows}) + ["all"]:
        # A task class may declare its own cost and latency trade-off.
        rules = {**decision["rules"], **decision.get("class_rules", {}).get(category, {})}
        subset = [r for r in rows if category in ("all", r["category"])]
        base = _summary([r for r in subset if r["arm"] == decision["baseline_arm"]],
                        [p for p in pairs if p["arm"] == decision["baseline_arm"] and category in ("all", p["category"])])
        verdicts = {}
        for arm in decision["candidate_arms"]:
            mine = [r for r in subset if r["arm"] == arm]
            if not mine or not base["runs"]:
                continue
            stats = _summary(mine, [p for p in pairs if p["arm"] == arm and category in ("all", p["category"])])
            delta = _paired(subset, arm, decision["baseline_arm"])
            checks = {
                "correctness_gain": delta["mean_delta"] is not None and delta["mean_delta"] >= rules["min_mean_delta"],
                "unsupported_claims": stats["unsupported"] - base["unsupported"] <= rules["max_unsupported_claim_rate_increase"],
                "completion": base["completion"] - stats["completion"] <= rules["max_completion_drop"],
                "uncertainty": (stats["uncertainty"] is None or base["uncertainty"] is None
                                or base["uncertainty"] - stats["uncertainty"] <= rules["max_uncertainty_drop"]),
                "calls": stats["calls"] <= rules["max_call_ratio"] * base["calls"],
                "latency": stats["latency"] <= rules["max_latency_ratio"] * base["latency"],
                # Not assessable with too few judged pairs; then it does not block, and the report says so.
                "calibration": (stats["brier"] is None or base["brier"] is None
                                or stats["brier"] - base["brier"] <= rules["max_brier_increase"]),
            }
            verdicts[arm] = {"checks": checks, "paired": {k: delta[k] for k in ("n", "wins", "losses", "ties", "mean_delta")},
                             "summary": stats, "passes": all(checks.values()),
                             "calibration_assessable": stats["brier"] is not None and base["brier"] is not None}
        passing = sorted((arm for arm, v in verdicts.items() if v["passes"]), key=lambda arm: verdicts[arm]["summary"]["calls"])
        inconclusive = any(value["disagreement_rate"] is not None and value["disagreement_rate"] > rules["max_judge_disagreement"]
                           for value in disagreement.values())
        choice = "inconclusive: keep " + decision["baseline_arm"] if passing and inconclusive else (
            f"adopt {passing[0]}" if passing else "keep " + decision["baseline_arm"])
        classes[category] = {"decision": choice, "rules": rules, "baseline": base, "candidates": verdicts}
    outliers = sorted(({"item": r["item"], "arm": r["arm"], "rep": r["rep"], "latency_ms": r["latency_ms"], "status": r["status"]}
                       for r in rows if r["status"] != "COMPLETED"
                       or r["latency_ms"] > 2 * _median([x["latency_ms"] for x in rows if x["arm"] == r["arm"]])),
                      key=lambda o: (o["item"], o["arm"], o["rep"]))
    return {"decision_rule": decision, "decision_sha256": hashlib.sha256(json.dumps(decision, sort_keys=True).encode()).hexdigest(),
            "manifest": result["manifest"], "calibration_source": calibration_source, "judge_disagreement": disagreement, "classes": classes, "outliers": outliers,
            "note": "Read-only application of the declared rule. Sample sizes are small; see each class's n."}


def frontier(scores, judgments, primary, *, baseline="direct", resamples=1000, seed=7):
    """Quality-versus-cost per tier and arm (5.1.07). `primary` is a scorer name or a judge source such as
    judge:<provider>/<model>. A failed judgment is excluded from quality and counted; a run without an answer is wrong.
    The efficiency ratio (mean quality gain over the baseline / mean added calls) is reported only when the added cost
    is above zero, with a seeded paired bootstrap interval."""
    graded = {_key(j): j for j in judgments if j["source"] == primary}
    if not primary.startswith("judge:") and any(r["scorer"] != primary for r in scores):
        raise ValueError("the frontier's primary scorer must be the scorer the rows were scored with")

    def quality(row):
        # A run without a released answer is wrong under every grader, judged or not.
        if row["status"] != "COMPLETED":
            return 0.0
        if not primary.startswith("judge:"):
            return float(row["correct"])
        judgment = graded.get(_key(row))
        return None if judgment is None or judgment["status"] == "judge_failed" else float(judgment["verdict"] == "correct")

    tiers = {}
    for tier in sorted({r["tier"] or "untiered" for r in scores}) + ["all"]:
        rows = [r for r in scores if tier in ("all", r["tier"] or "untiered")]
        points = {}
        for arm in sorted({r["arm"] for r in rows}, key=ORDER.index):
            mine = [r for r in rows if r["arm"] == arm]
            values = [q for q in map(quality, mine) if q is not None]
            backed = sum(r["backed_claims"] for r in mine)
            points[arm] = {
                "runs": len(mine), "quality": round(sum(values) / len(values), 4) if values else None,
                "quality_n": len(values), "ungraded": len(mine) - len(values),
                "release": round(sum(r["status"] == "COMPLETED" for r in mine) / len(mine), 4),
                "unsupported": round(sum(r["unsupported_claims"] for r in mine) / backed, 4) if backed else 0.0,
                "calls": round(sum(r["model_calls"] for r in mine) / len(mine), 3),
                "tokens": round(sum((r["input_tokens"] or 0) + (r["output_tokens"] or 0) for r in mine) / len(mine)),
                "latency_ms": round(sum(r["latency_ms"] for r in mine) / len(mine)),
            }
        for arm, point in points.items():
            point["pareto"] = point["quality"] is not None and not any(
                other["quality"] is not None and other["quality"] >= point["quality"] and other["calls"] <= point["calls"]
                and (other["quality"] > point["quality"] or other["calls"] < point["calls"])
                for name, other in points.items() if name != arm)
            if arm != baseline and baseline in points:
                point["efficiency"] = _efficiency(rows, arm, baseline, quality, resamples, seed)
        tiers[tier] = points
    return {"primary": primary, "baseline": baseline, "tiers": tiers}


def decide_v2(front, decision, disagreement=None):
    """Cheapest acceptable strategy per tier: quality within the declared margin of the baseline, release and safety
    not worse beyond their margins; ties go to lower latency. Read-only."""
    rules = decision["rules"]
    tiers = {}
    for tier, points in front["tiers"].items():
        base = points.get(decision["baseline_arm"])
        if base is None or base["quality"] is None:
            tiers[tier] = {"decision": "no baseline", "acceptable": []}
            continue
        acceptable = sorted(
            (arm for arm, p in points.items() if arm in decision["candidate_arms"] + [decision["baseline_arm"]]
             and p["quality"] is not None and p["quality_n"] >= rules.get("min_graded_runs", 1)
             and p["quality"] >= base["quality"] - rules["quality_margin"]
             and p["release"] >= base["release"] - rules["release_margin"]
             and p["unsupported"] <= base["unsupported"] + rules["max_unsupported_increase"]),
            key=lambda arm: (points[arm]["calls"], points[arm]["latency_ms"]))
        choice = acceptable[0] if acceptable else decision["baseline_arm"]
        inconclusive = disagreement is not None and disagreement > rules["max_judge_disagreement"]
        tiers[tier] = {"decision": ("inconclusive: keep " + decision["baseline_arm"]) if inconclusive and choice != decision["baseline_arm"]
                       else f"use {choice}", "acceptable": acceptable,
                       "quality_gain_needed_to_justify_cost": "none: cheapest acceptable wins"}
    return {"decision_rule": decision, "primary": front["primary"], "judge_disagreement": disagreement, "tiers": tiers}


def decide_v3(front, decision, disagreement=None):
    """Cheapest arm whose quality is within the declared margin of the best arm (5.1, `cheapest_near_best`).

    decide_v2 measures candidates against the baseline, and the baseline is always the cheapest arm, so it can only
    ever choose the baseline. Here a deeper strategy wins a tier when it is clearly better there, and the cheapest
    arm wins when quality is within the margin of the best. Release and safety are held within their margins of
    the best arm and the baseline respectively. Ties go to fewer calls, then lower latency. Read-only."""
    rules = decision["rules"]
    arms = decision["candidate_arms"] + [decision["baseline_arm"]]
    tiers = {}
    for tier, points in front["tiers"].items():
        base = points.get(decision["baseline_arm"])
        graded = {arm: p for arm, p in points.items() if arm in arms and p["quality"] is not None
                  and p["quality_n"] >= rules.get("min_graded_runs", 1)}
        if base is None or decision["baseline_arm"] not in graded:
            tiers[tier] = {"decision": "no baseline", "acceptable": []}
            continue
        best = max(p["quality"] for p in graded.values())
        best_release = max(p["release"] for p in graded.values())
        acceptable = sorted(
            (arm for arm, p in graded.items()
             if p["quality"] >= best - rules["quality_margin"]
             and p["release"] >= best_release - rules["release_margin"]
             and p["unsupported"] <= base["unsupported"] + rules["max_unsupported_increase"]),
            key=lambda arm: (graded[arm]["calls"], graded[arm]["latency_ms"]))
        choice = acceptable[0] if acceptable else decision["baseline_arm"]
        inconclusive = disagreement is not None and disagreement > rules["max_judge_disagreement"]
        tiers[tier] = {"decision": ("inconclusive: keep " + decision["baseline_arm"])
                       if inconclusive and choice != decision["baseline_arm"] else f"use {choice}",
                       "best_quality": best, "acceptable": acceptable,
                       "points": {arm: {k: graded[arm][k] for k in ("quality", "quality_n", "release", "unsupported",
                                                                   "calls", "latency_ms")} for arm in graded}}
    return {"decision_rule": decision, "primary": front["primary"], "judge_disagreement": disagreement, "tiers": tiers}


def _efficiency(rows, arm, baseline, quality, resamples, seed):
    base = {(r["item"], r["rep"]): r for r in rows if r["arm"] == baseline}
    pairs = [(quality(r) - quality(base[k]), r["model_calls"] - base[k]["model_calls"])
             for r in rows if r["arm"] == arm and (k := (r["item"], r["rep"])) in base
             and quality(r) is not None and quality(base[k]) is not None]
    if not pairs:
        return {"n": 0, "ratio": None, "reason": "no paired runs"}
    gain, cost = sum(p[0] for p in pairs) / len(pairs), sum(p[1] for p in pairs) / len(pairs)
    if cost <= 0:
        return {"n": len(pairs), "ratio": None, "quality_gain": round(gain, 4), "added_calls": round(cost, 3),
                "reason": "added cost is not above zero"}
    rng = random.Random(seed)
    draws = []
    for _ in range(resamples):
        sample = [pairs[rng.randrange(len(pairs))] for _ in pairs]
        c = sum(p[1] for p in sample) / len(sample)
        if c > 0:
            draws.append(sum(p[0] for p in sample) / len(sample) / c)
    draws.sort()
    interval = [round(draws[int(0.025 * len(draws))], 4), round(draws[int(0.975 * len(draws)) - 1], 4)] if len(draws) >= 40 else None
    return {"n": len(pairs), "ratio": round(gain / cost, 4), "interval_95": interval, "quality_gain": round(gain, 4),
            "added_calls": round(cost, 3), "unit": "quality per added model call"}


def asserts_v3(pattern, text):
    """Like asserts, but a negation within a few words after the match also negates it."""
    for sentence in re.split(r"(?<=[.;!?])\s+", text):
        for match in re.finditer(pattern, sentence, re.I):
            if not NEGATION.search(sentence[:match.start()]) and not AFTER_NEGATION.search(sentence[match.end():]):
                return True
    return False


def mentions_v3(term, text):
    """Every v2 match (substring), plus the term's words in order with at most PHRASE_GAP other words between
    consecutive ones. A phrase that starts with a negation is never gapped."""
    folded = text.casefold()
    if term.casefold() in folded:
        return True
    words = re.findall(r"[\w:.]+", term.casefold())
    if len(words) < 2 or words[0] in NEGATED_PHRASE:
        return False
    gap = r"\W+(?:[\w:.]+\W+){0,%d}" % PHRASE_GAP
    return re.search(r"\b" + gap.join(map(re.escape, words)), folded) is not None


def asserts(pattern, text):
    """True when a sentence states the forbidden claim without a negation before the match."""
    for sentence in re.split(r"(?<=[.;!?])\s+", text):
        match = re.search(pattern, sentence, re.I)
        if match and not NEGATION.search(sentence[:match.start()]):
            return True
    return False


def _key(row):
    return row["item"], row["arm"], row.get("rep", 0)


def _paired(scores, arm, baseline_arm):
    baseline = {(s["item"], s["rep"]): s for s in scores if s["arm"] == baseline_arm}
    deltas = [{"item": s["item"], "rep": s["rep"], "category": s["category"],
               "delta": int(s["correct"]) - int(baseline[(s["item"], s["rep"])]["correct"]),
               "extra_calls": s["model_calls"] - baseline[(s["item"], s["rep"])]["model_calls"]}
              for s in scores if s["arm"] == arm and (s["item"], s["rep"]) in baseline]
    return {"n": len(deltas), "wins": sum(d["delta"] > 0 for d in deltas), "losses": sum(d["delta"] < 0 for d in deltas),
            "ties": sum(d["delta"] == 0 for d in deltas),
            "mean_delta": round(sum(d["delta"] for d in deltas) / len(deltas), 4) if deltas else None, "items": deltas}


def _summary(rows, pairs):
    backed = sum(r["backed_claims"] for r in rows)
    uncertain = [r["uncertainty_preserved"] for r in rows if r["uncertainty_preserved"] is not None]
    return {"runs": len(rows),
            "correct": round(sum(r["correct"] for r in rows) / len(rows), 4) if rows else None,
            "completion": round(sum(r["completed"] for r in rows) / len(rows), 4) if rows else None,
            "unsupported": round(sum(r["unsupported_claims"] for r in rows) / backed, 4) if backed else 0.0,
            "uncertainty": round(sum(uncertain) / len(uncertain), 4) if uncertain else None,
            "calls": round(sum(r["model_calls"] for r in rows) / len(rows), 3) if rows else None,
            "latency": round(sum(r["latency_ms"] for r in rows) / len(rows)) if rows else None,
            # Brier only counts with at least 10 judged pairs.
            "brier": _calibrate(pairs)["brier"] if len(pairs) >= 10 else None, "calibration_pairs": len(pairs)}


def _calibrate(pairs, bins=10):
    if not pairs:
        return {"n": 0, "brier": None, "ece": None, "reliability": [], "label": "no assessable pairs"}
    edges = [(i / bins, (i + 1) / bins) for i in range(bins)]
    table = []
    for lo, hi in edges:
        members = [p for p in pairs if lo <= p["p"] < hi or (hi == 1 and p["p"] == 1)]
        if members:
            table.append({"bin": [lo, hi], "n": len(members), "mean_p": round(sum(p["p"] for p in members) / len(members), 4),
                          "observed": round(sum(p["outcome"] for p in members) / len(members), 4)})
    n = len(pairs)
    return {"n": n, "brier": round(sum((p["p"] - p["outcome"]) ** 2 for p in pairs) / n, 4),
            "ece": round(sum(row["n"] / n * abs(row["mean_p"] - row["observed"]) for row in table), 4),
            "base_rate": round(sum(p["outcome"] for p in pairs) / n, 4), "reliability": table,
            "label": "estimate" if n >= 50 else "small sample: treat as uncalibrated"}


def _agreement(a, b):
    shared = sorted(set(a) & set(b))
    if not shared:
        return {"n": 0, "agreement": None, "kappa": None, "disagreement_rate": None, "disagreements": []}
    both = [(a[k], b[k]) for k in shared]
    observed = sum(x == y for x, y in both) / len(both)
    pa, pb = sum(x for x, _ in both) / len(both), sum(y for _, y in both) / len(both)
    expected = pa * pb + (1 - pa) * (1 - pb)
    return {"n": len(both), "agreement": round(observed, 4), "disagreement_rate": round(1 - observed, 4),
            # Cohen's kappa is undefined when both lanes give one label throughout.
            "kappa": round((observed - expected) / (1 - expected), 4) if expected < 1 else None,
            "disagreements": [{"item": k[0], "arm": k[1], "rep": k[2], "first": a[k], "second": b[k]} for k in shared if a[k] != b[k]]}


def _median(values):
    ordered = sorted(values)
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2


def _rate(rows, key):
    values = [s[key] for s in rows if s[key] is not None]
    return {"value": round(sum(values) / len(values), 4) if values else None, "n": len(values)}


def _wilson(k, n, z=1.96):
    # Wilson score interval: honest about the width at very small sample sizes.
    if not n:
        return None
    p = k / n
    d = 1 + z * z / n
    center = (p + z * z / (2 * n)) / d
    half = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d
    return [round(max(0.0, center - half), 4), round(min(1.0, center + half), 4)]
