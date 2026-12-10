"""Phase 7 holdout integrity: checks the frozen conditions against the files themselves and writes a report.

  phase7_integrity.py OUTPUT [HOLDOUT_RUNS]

Checks: pinned hashes of every frozen input; holdout isolation from training (items, groups, learning-dataset rows);
the rubric revision touches rubrics of holdout items only; the dev items are the records-v2 items unchanged except
their split; and, given the holdout runs, that they were made with the declared dataset, declaration, strategies,
model and cap, and that they are complete. File times are reported as recorded by the file system."""
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from aethyros import evaluation

PACKAGE = Path(__file__).resolve().parents[1]
PINNED = {
    "eval/policy-learning-v1.json": "75b732ab83cf692fce89325bf03c1a717da2535f481710c98c77c4fd41995cdf",
    "eval/policy-learning-v1-addendum.json": "031c541c92e19c8538766361ed93a374a4be81074f7f7804befd2a95fad4e086",
    "eval/records-v3-rubric-r1.json": "ebe081826b4641b4667445ab3c80d18fab9489cf19a3dbc7ad2fa608ad58a331",
    "eval/records-v3.json": "16112d978d5779d14ceab957516332efb0cafe8e6226f74049736d731d757159",
    "docs/parity/phase51-live-1207/dev/evaluation-runs.json": "8c0fa11a35a8d55bec5dd5043b495bbc91ae40cf9d3f1c4e77275c38124e843f",
    "docs/parity/phase51-live-1207/holdout/evaluation-runs.json": "9b6635845f3a2b1d341d0273fa64659531ada08dfa69fee70844ca0c31d1c36b",
}
RUBRIC_KEYS = {"any_terms", "forbidden_patterns", "required_terms", "why"}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    output = Path(sys.argv[1])
    output.mkdir(parents=True, exist_ok=True)
    checks = []

    def check(name, ok, **detail):
        checks.append({"check": name, "passed": bool(ok), **detail})

    for rel, expected in PINNED.items():
        check(f"hash {rel}", sha(PACKAGE / rel) == expected, sha256=sha(PACKAGE / rel))
    times = {rel: datetime.fromtimestamp(os.path.getmtime(PACKAGE / rel), timezone.utc).isoformat(timespec="seconds")
             for rel in ("eval/records-v3.json", "eval/policy-learning-v1.json", "eval/policy-learning-v1-addendum.json",
                         "eval/records-v3-rubric-r1.json")}
    v3, _ = evaluation.load(PACKAGE / "eval/records-v3.json")
    v2, _ = evaluation.load(PACKAGE / "eval/records-v2.json")
    hold = [i for i in v3["items"] if i["split"] == "holdout"]
    dev = [i for i in v3["items"] if i["split"] == "dev"]
    check("16 holdout items, 44 dev items", len(hold) == 16 and len(dev) == 44)
    check("holdout groups appear in no dev item", not {i["group"] for i in hold} & {i["group"] for i in dev})
    check("holdout items are new (not in records-v2)", not {i["id"] for i in hold} & {i["id"] for i in v2["items"]})
    v2_by = {i["id"]: i for i in v2["items"]}
    check("dev items equal records-v2 items except split",
          all({k: v for k, v in i.items() if k not in ("split", "rotated_from")} ==
              {k: v for k, v in v2_by[i["id"]].items() if k != "split"} for i in dev))
    learning = json.loads((PACKAGE / "docs/parity/phase7/learning-dataset.json").read_text())
    trained = {r["item"] for r in learning["rows"]}
    check("no holdout item in the learning dataset", not trained & {i["id"] for i in hold},
          training_items=len(trained), training_rows=len(learning["rows"]))
    patch = json.loads((PACKAGE / "eval/records-v3-rubric-r1.json").read_text())["rubric_patches"]
    check("the rubric revision touches rubric fields of holdout items only",
          set(patch) <= {i["id"] for i in hold} and all(set(p) <= RUBRIC_KEYS for p in patch.values()),
          items=sorted(patch))
    candidate = json.loads((PACKAGE / "docs/parity/phase7/candidate.json").read_text())
    check("the fitted candidate names the pinned declaration", candidate["declaration_sha256"] == PINNED["eval/policy-learning-v1.json"])
    # Informational only: file-system times in this checkout (a fresh checkout shows checkout time).
    report = {"checks": checks, "file_times_utc_informational": times}
    if len(sys.argv) > 2:
        stored = json.loads(Path(sys.argv[2]).read_text())
        manifest, runs = stored["manifest"], stored["runs"]
        decl = json.loads((PACKAGE / "eval/policy-learning-v1.json").read_text())
        check("holdout runs used records-v3", manifest["dataset_sha256"] == PINNED["eval/records-v3.json"])
        check("holdout runs bound the pinned declaration", manifest.get("decision_file_sha256") == PINNED["eval/policy-learning-v1.json"])
        check("holdout runs used the declared strategies, cap, time and model",
              manifest["arms"] == decl["setup"]["strategy_space"] and manifest["max_dispatches"] == decl["setup"]["cap"]
              and manifest["duration_seconds"] == decl["setup"]["duration_seconds"]
              and f"{manifest['model']['providerID']}/{manifest['model']['modelID']}" == decl["setup"]["model"],
              model=manifest["model"], arms=manifest["arms"])
        planned = {(i["id"], s) for i in hold for s in decl["setup"]["strategy_space"]}
        done = {(r["item"], r["arm"]) for r in runs}
        check("every holdout item ran every strategy exactly once, no early stop",
              done == planned and len(runs) == len(planned) and not manifest.get("stopped_early")
              and not manifest.get("excluded_runs"), runs=len(runs), planned=len(planned),
              stopped_early=manifest.get("stopped_early"), excluded=manifest.get("excluded_runs"))
        # File times are not evidence (a checkout resets them). The committed run script refuses to start unless the
        # declaration's hash equals the one recorded before the run, and the committed run log records the start.
        chain = (PACKAGE / "docs/parity/phase7/chain.sh").read_text()
        log = (PACKAGE / "docs/parity/phase7/chain.log").read_text().splitlines()
        guarded = 'shasum -a 256 eval/policy-learning-v1.json' in chain and 'declaration changed; stopping' in chain
        check("the run could only start with the declared rules in place",
              guarded and log and log[0].startswith("== holdout attempt 1") and any("CHAIN DONE" in line for line in log),
              run_started_utc=log[0].split()[-1] if log else None, run_log=log)
        report["holdout_runs_sha256"] = sha(sys.argv[2])
    report["passed"] = all(c["passed"] for c in checks)
    (output / "integrity.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"passed": report["passed"], "failed": [c["check"] for c in checks if not c["passed"]], "times": times}))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
