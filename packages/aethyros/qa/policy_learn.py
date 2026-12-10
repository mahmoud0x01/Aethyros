"""Phase 7 learning pipeline, applying eval/policy-learning-v1.json.

  fit:      build the learning dataset from the declared training runs (hashes checked) and fit the candidate.
  evaluate: build the holdout dataset from the records-v3 holdout runs and apply the guardrails to the fitted
            candidate and to the seeded regression, against the active policy, on the same cases.
Every output is written to --output with the hashes of its inputs."""
import argparse
import hashlib
import json
from pathlib import Path

from aethyros import evaluation, policy

PACKAGE = Path(__file__).resolve().parents[1]
DECLARATION = PACKAGE / "eval/policy-learning-v1.json"
ADDENDUM = PACKAGE / "eval/policy-learning-v1-addendum.json"
ADDENDUM_SHA = "031c541c92e19c8538766361ed93a374a4be81074f7f7804befd2a95fad4e086"
DECLARATION_SHA = "75b732ab83cf692fce89325bf03c1a717da2535f481710c98c77c4fd41995cdf"
RUBRIC_PATCH = PACKAGE / "eval/records-v3-rubric-r1.json"
TRAINING = [("phase51-dev", PACKAGE / "docs/parity/phase51-live-1207/dev/evaluation-runs.json"),
            ("phase51-holdout-rotated", PACKAGE / "docs/parity/phase51-live-1207/holdout/evaluation-runs.json")]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_training(data, decl):
    declared = [entry["sha256"] for entry in decl["datasets"]["training"]["runs"]]
    sources = []
    for (label, path), expected in zip(TRAINING, declared, strict=True):
        if sha(path) != expected:
            raise SystemExit(f"{label}: the runs file differs from the declared one")
        sources.append((label, expected, json.loads(path.read_text())))
    holdout_items = {i["id"] for i in data["items"] if i["split"] == "holdout"}
    return policy.dataset(data, sources, split="dev", exclude_items=holdout_items)


def paired(rows, candidate, active, resamples=2000, seed=13):
    """Paired candidate-minus-active differences on the same items (reporting only; no decision rests on it):
    correct, reward, model calls, tokens and latency, each with a 95% bootstrap interval, overall and per group, tier
    and cell."""
    import random
    by_item = {}
    for row in rows:
        by_item.setdefault(row["item"], {})[row["strategy"]] = row
    pairs = []
    for item, runs in sorted(by_item.items()):
        c, a = runs[policy.choose(candidate, next(iter(runs.values()))["cell"])], runs[policy.choose(active, next(iter(runs.values()))["cell"])]
        tokens = lambda r: (r["input_tokens"] or 0) + (r["output_tokens"] or 0) if r["input_tokens"] is not None else None
        pairs.append({"item": item, "group": c["group"], "tier": c["tier"], "cell": c["cell"],
                      "candidate_strategy": c["strategy"], "active_strategy": a["strategy"],
                      "correct": int(c["correct"]) - int(a["correct"]), "reward": round(c["reward"] - a["reward"], 4),
                      "calls": c["model_calls"] - a["model_calls"],
                      "tokens": (tokens(c) - tokens(a)) if tokens(c) is not None and tokens(a) is not None else None,
                      "latency_ms": c["latency_ms"] - a["latency_ms"]})

    def summary(subset):
        out = {"items": len(subset)}
        for metric in ("correct", "reward", "calls", "tokens", "latency_ms"):
            values = [p[metric] for p in subset if p[metric] is not None]
            if not values:
                out[metric] = None
                continue
            rng = random.Random(seed)
            means = sorted(sum(rng.choice(values) for _ in values) / len(values) for _ in range(resamples))
            out[metric] = {"mean_difference": round(sum(values) / len(values), 4), "n": len(values),
                           "interval_95": [round(means[int(.025 * resamples)], 4), round(means[int(.975 * resamples) - 1], 4)]}
        return out

    result = {"overall": summary(pairs), "per_item": pairs}
    for key in ("group", "tier", "cell"):
        result[f"by_{key}"] = {value: summary([p for p in pairs if p[key] == value]) for value in sorted({p[key] for p in pairs})}
    return result


def run_records(rows):
    """One line per holdout run: what ran, on which item and group, how it ended and what it cost."""
    keys = ("item", "group", "tier", "cell", "strategy", "task_id", "status", "error_type", "provider_drop", "correct",
            "unsupported_claims", "reward", "model_calls", "input_tokens", "output_tokens", "latency_ms", "policy_version")
    return [{k: row.get(k) for k in keys} for row in sorted(rows, key=lambda r: (r["item"], r["strategy"]))]


def write(output, name, value):
    (output / name).write_text(json.dumps(value, indent=2, ensure_ascii=False, default=str) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("fit", "evaluate"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--holdout-runs", type=Path, help="records-v3 holdout runs (evaluate)")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if sha(DECLARATION) != DECLARATION_SHA:
        raise SystemExit("the declaration differs from the one recorded before fitting")
    decl = json.loads(DECLARATION.read_text())
    data, digest = evaluation.load(PACKAGE / "eval/records-v3.json")
    if digest != decl["datasets"]["holdout"]["dataset_sha256"]:
        raise SystemExit("records-v3 differs from the declared dataset")
    # Rubric revision r1 (declared before any holdout result was read): rubrics only, for holdout items only.
    patches = json.loads(RUBRIC_PATCH.read_text())["rubric_patches"]
    for item in data["items"]:
        if item["id"] in patches:
            assert item["split"] == "holdout"
            item["rubric"].update({k: v for k, v in patches[item["id"]].items() if k != "why"})
    training = load_training(data, decl)
    write(args.output, "learning-dataset.json", training)
    fitted = policy.fit(training, decl)
    fitted.update(declaration=decl["decision"], declaration_sha256=sha(DECLARATION), dataset_sha256=digest)
    write(args.output, "candidate.json", fitted)
    summary = {"training_rows": len(training["rows"]), "excluded": training["excluded"], "mapping": fitted["mapping"],
               "changes_from_active": fitted["changes_from_active"],
               "cells": {c: {k: e[k] for k in ("items", "eligible", "choice", "mean_reward")} for c, e in fitted["evidence"].items()}}
    if args.step == "evaluate":
        stored = json.loads(args.holdout_runs.read_text())
        manifest = stored["manifest"]
        setup = decl["setup"]
        if manifest["dataset_sha256"] != digest or manifest.get("stopped_early") or manifest["arms"] != setup["strategy_space"] \
                or manifest["max_dispatches"] != setup["cap"] or manifest.get("decision_file_sha256") != sha(DECLARATION):
            raise SystemExit("the holdout runs do not match the declaration (dataset, completeness, arms, cap or declaration)")
        holdout = policy.dataset(data, [("records-v3-holdout", sha(args.holdout_runs), stored)], split="holdout")
        planned = {(i["id"], s) for i in data["items"] if i["split"] == "holdout" for s in setup["strategy_space"]}
        if {(r["item"], r["strategy"]) for r in holdout["rows"]} != planned:
            raise SystemExit("the holdout runs do not cover every item and strategy")
        write(args.output, "holdout-dataset.json", holdout)
        active = decl["active_policy"]["mapping"]
        if sha(ADDENDUM) != ADDENDUM_SHA:
            raise SystemExit("the addendum differs from the one recorded before the holdout results")
        exploratory = json.loads(ADDENDUM.read_text())["exploratory_candidate"]
        reports = {"candidate": policy.evaluate(fitted["mapping"], active, holdout, training, training, decl),
                   "seeded_regression": policy.evaluate(decl["seeded_regression"]["candidate"]["mapping"], active,
                                                        holdout, training, training, decl),
                   "exploratory": {**policy.evaluate(exploratory["mapping"], active, holdout, training, training, decl),
                                   "label": exploratory["label"], "addendum_sha256": ADDENDUM_SHA}}
        write(args.output, "holdout-run-records.json", run_records(holdout["rows"]))
        for name, report in reports.items():
            report["paired_against_active"] = paired(holdout["rows"], report["candidate"], active)
            report["inputs"] = {"declaration_sha256": sha(DECLARATION), "rubric_patch_sha256": sha(RUBRIC_PATCH),
                                "training_dataset_sha256": training["sha256"],
                                "holdout_dataset_sha256": holdout["sha256"], "holdout_runs_sha256": sha(args.holdout_runs)}
            write(args.output, f"evaluation-{name}.json", report)
        # The strategies' own holdout results, for context (no decision rests on them).
        summary["holdout_by_strategy"] = {s: policy.policy_value(holdout["rows"], {"*": s})["correct"] for s in policy.STRATEGIES}
        summary["evaluations"] = {name: {"outcome": r["outcome"], "passed": r["passed"],
                                         "failed": [g["rule"] + "@" + g["set"] for g in r["guardrails"] if not g["passed"]],
                                         "holdout": {k: r["sets"]["holdout"][k] for k in ("candidate", "active", "value_difference_interval_95")},
                                         "paired_overall": r["paired_against_active"]["overall"]}
                                  for name, r in reports.items()}
        summary["holdout_runs"] = {"runs": len(holdout["rows"]), "provider_drops": sum(r["provider_drop"] for r in holdout["rows"]),
                                   "by_status": {s: sum(r["status"] == s for r in holdout["rows"]) for s in sorted({r["status"] for r in holdout["rows"]})}}
    write(args.output, f"summary-{args.step}.json", summary)
    print(json.dumps(summary, default=str)[:3000], flush=True)


if __name__ == "__main__":
    main()
