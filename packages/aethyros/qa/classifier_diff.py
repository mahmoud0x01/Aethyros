"""Deterministic regression for a classifier/planner change: every evaluation item planned by two policy versions.

No model calls. The old version is loaded from a git revision (default HEAD) as a separate package, so both run side
by side. Reports each item whose profile or plan changes, and a summary per dataset.

usage: python qa/classifier_diff.py [--rev HEAD] [--cap 4] [--out DIR]
"""
import argparse
import importlib
import json
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DATASETS = ["records-v1.json", "records-v2.json", "records-v3.json", "chat-bench-v1.json"]


def load_old(rev):
    folder = Path(tempfile.mkdtemp(prefix="aethyros-classifier-"))
    package = folder / "aethyros_old"
    archive = subprocess.run(["git", "archive", rev, "."], cwd=ROOT / "aethyros", capture_output=True, check=True).stdout
    package.mkdir()
    subprocess.run(["tar", "-x", "-C", str(package)], input=archive, check=True)
    sys.path.insert(0, str(folder))
    return importlib.import_module("aethyros_old.adaptive"), importlib.import_module("aethyros_old.contracts"), folder


def describe(adaptive, contracts, item, cap):
    body = {"objective": item["objective"], "model": {"providerID": "p", "modelID": "m"}, "strategy": "adaptive",
            "sources": [{"id": s["id"], "text": s["text"], **({"value": s["value"]} if s.get("value") is not None else {})}
                        for s in item.get("sources", [])], "max_dispatches": cap}
    task = contracts.Task.model_validate_json(json.dumps(body))
    profile = adaptive.classify(task)
    policy = adaptive.resolve(task, profile)
    nodes = [n.name for n in adaptive.plan(profile, task, policy)] if not profile.clarification else []
    return {"type": profile.task_type, "consequence": profile.consequence, "complexity": profile.complexity,
            "asks": bool(profile.clarification), "plan": nodes, "calls": len(adaptive.model_nodes(
                adaptive.plan(profile, task, policy), task)) if not profile.clarification else 0,
            "violations": [i["rule"] for i in adaptive.violations(adaptive.plan(profile, task, policy), task, profile, policy)]
            if not profile.clarification else []}


def items(name):
    data = json.loads((ROOT / "eval" / name).read_text())
    if "cases" in data:   # chat bench: one item per final turn
        return [{"id": c["id"], "split": "chat", "objective": c["turns"][-1],
                 "sources": [{"id": f"source-{i}", "text": t} for i, t in enumerate(c.get("records", []), 1)]} for c in data["cases"]]
    return data["items"]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--rev", default="HEAD")
    parser.add_argument("--cap", type=int, default=4)
    parser.add_argument("--out", default=str(ROOT / "docs" / "parity" / "classifier-v8"))
    args = parser.parse_args()
    old_adaptive, old_contracts, folder = load_old(args.rev)
    sys.path.insert(0, str(ROOT))
    from aethyros import adaptive, contracts
    rows, summary = [], {}
    try:
        for name in DATASETS:
            counts = Counter()
            for item in items(name):
                before = describe(old_adaptive, old_contracts, item, args.cap)
                after = describe(adaptive, contracts, item, args.cap)
                counts["items"] += 1
                if before == after:
                    continue
                changed = sorted(k for k in after if before[k] != after[k])
                counts.update(changed)
                rows.append({"dataset": name, "item": item["id"], "split": item.get("split"), "changed": changed,
                             "before": before, "after": after})
            summary[name] = dict(counts)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    report = {"old": old_adaptive.POLICY, "new": adaptive.POLICY, "rev": args.rev, "cap": args.cap,
              "summary": summary, "changes": rows}
    (out / f"diff-cap{args.cap}.json").write_text(json.dumps(report, indent=1))
    print(json.dumps({"old": report["old"], "new": report["new"], "summary": summary}, indent=1))
    for row in rows:
        b, a = row["before"], row["after"]
        print(f"{row['dataset']:<20} {row['item']:<28} {row['split'] or '':<8} "
              f"{b['consequence'][:4]}/{b['complexity'][:4]}{'/ask' if b['asks'] else ''} {b['plan']} -> "
              f"{a['consequence'][:4]}/{a['complexity'][:4]}{'/ask' if a['asks'] else ''} {a['plan']}"
              f"{' VIOLATIONS ' + str(a['violations']) if a['violations'] else ''}")


if __name__ == "__main__":
    main()
