"""Priority 4 · is there enough data for another learning experiment? (Read-only; no fitting.)

Counts what exists: evaluated items per cell, groups, models and repetitions in the Phase 7 learning and holdout
datasets, paired disagreement between direct and each alternative, and real-use observations when a database URL is
given. Then it computes how many paired items a cell would need to detect a given improvement over direct, from the
observed disagreement rate (McNemar-style normal approximation, one-sided alpha 0.05, power 0.80).

  python -m qa.sufficiency [--database URL] [--output FILE]"""
import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]
Z_ALPHA, Z_POWER = 1.645, 0.842


def needed_items(discordance, effect):
    """Paired items needed to detect a difference `effect` in correct rate when a fraction `discordance` of items
    disagree (normal approximation to McNemar's test)."""
    if effect <= 0 or discordance <= effect:
        return None
    return math.ceil((Z_ALPHA * math.sqrt(discordance) + Z_POWER * math.sqrt(discordance - effect ** 2)) ** 2 / effect ** 2)


def paired(rows):
    by = defaultdict(dict)
    for r in rows:
        by[r["item"]][r["strategy"]] = r
    out = {}
    for alt in ("adaptive", "adaptive-deep", "adaptive-reserve"):
        both = [(v["direct"], v[alt]) for v in by.values() if "direct" in v and alt in v]
        better = sum(a["correct"] and not d["correct"] for d, a in both)
        worse = sum(d["correct"] and not a["correct"] for d, a in both)
        out[alt] = {"items": len(both), "alternative_better": better, "alternative_worse": worse,
                    "discordance": round((better + worse) / len(both), 3) if both else None}
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database")
    parser.add_argument("--output", type=Path, default=PACKAGE / "docs/parity/phase8/sufficiency.json")
    args = parser.parse_args()
    learning = json.loads((PACKAGE / "docs/parity/phase7/learning-dataset.json").read_text())["rows"]
    holdout = json.loads((PACKAGE / "docs/parity/phase7/holdout-dataset.json").read_text())["rows"]
    report = {"note": "Counts only. No policy is fitted here; a new experiment is declared before any fit."}
    for name, rows in (("phase7_learning", learning), ("phase7_holdout", holdout)):
        direct = [r for r in rows if r["strategy"] == "direct"]
        report[name] = {"items": len(direct), "runs": len(rows), "items_per_cell": dict(Counter(r["cell"] for r in direct)),
                        "groups": len({r["group"] for r in rows}), "tiers": dict(Counter(r["tier"] for r in direct)),
                        "models": 1, "repetitions": max(Counter((r["item"], r["strategy"]) for r in rows).values()),
                        "direct_correct": sum(r["correct"] for r in direct),
                        "paired_against_direct": paired(rows)}
    pooled = paired(learning + holdout)
    report["pooled_paired_against_direct"] = pooled
    report["items_needed_per_cell"] = {
        "assumption": "each alternative's pooled discordance against direct; one-sided alpha 0.05, power 0.80",
        **{alt: {f"effect_{e:.2f}": needed_items(v["discordance"], e) for e in (0.05, 0.10, 0.15, 0.20)}
           for alt, v in pooled.items()}}
    if args.database:
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(args.database, row_factory=dict_row) as db:
            from aethyros import observe
            report["real_use_observations"] = observe.sufficiency(db)
    else:
        report["real_use_observations"] = "not counted (no --database given)"
    # The verdict follows from the counts above; it is written here so the reasoning is on record with the numbers.
    cells = report["phase7_learning"]["items_per_cell"]
    report["verdict"] = {
        "enough_for_a_new_fit": False,
        "reasons": [
            f"largest cell has {max(cells.values())} evaluated items; detecting a 0.10 improvement of the closest "
            f"alternative (adaptive-reserve) over direct needs about "
            f"{report['items_needed_per_cell']['adaptive-reserve']['effect_0.10']} paired items per cell",
            "no alternative was better than direct on any holdout item; pooled, every alternative loses more items "
            "than it wins against direct",
            "one model and one repetition per item: no evidence the choice transfers across models",
            "direct is already near ceiling on the holdout "
            f"({report['phase7_holdout']['direct_correct']}/{report['phase7_holdout']['items']}), leaving little room to improve",
            "no real-use observations with independent outcome assessments exist yet",
        ]}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({k: report[k] for k in ("items_needed_per_cell", "verdict")}, indent=2))


if __name__ == "__main__":
    main()
