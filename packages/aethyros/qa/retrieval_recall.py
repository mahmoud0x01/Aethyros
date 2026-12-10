"""Phase 6.06 · retrieval recall against ground truth, before any index.

Fixture: the frozen dev snapshot (eval/memory-snapshot-dev-v1.json) and the dev objectives of records-v2. For each
objective the relevant facts are the snapshot facts from the same item; every other fact is irrelevant. No holdout
item is read. Reports recall@5, precision and how often nothing was retrieved, for text, vector and hybrid retrieval,
and sweeps the vector threshold on this fixture."""
import argparse
import json
from pathlib import Path

from aethyros import evaluation, memory

PACKAGE = Path(__file__).resolve().parents[1]


def measure(items, rows, mode, k=5):
    recall, hits, retrieved, empty = [], 0, 0, 0
    for item in items:
        relevant = [r for r in rows if r["origin"] == item["id"]]
        if not relevant:
            continue
        top = [s[3] for s in memory.rank(item["objective"], rows, mode)[:k]]
        found = sum(r["origin"] == item["id"] for r in top)
        recall.append(found / min(k, len(relevant)))
        hits += found
        retrieved += len(top)
        empty += not top
    return {"queries": len(recall), "recall_at_5": round(sum(recall) / len(recall), 4),
            "precision": round(hits / retrieved, 4) if retrieved else None, "empty_rate": round(empty / len(recall), 4)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    data, digest = evaluation.load(PACKAGE / "eval/records-v2.json")
    snapshot = json.loads((PACKAGE / "eval/memory-snapshot-dev-v1.json").read_text())
    rows = [{"content": {"statement": r["statement"], "evidence": r["evidence"]}, "origin": r["origin"]["item"]}
            for r in snapshot["records"]]
    for row in rows:
        row["embedding"] = memory.embed(memory.fact_text(row["content"]))
    dev = [item for item in data["items"] if item["split"] == "dev"]
    chosen = memory.MIN_SIMILARITY
    sweep = {}
    for threshold in (0.2, 0.25, 0.3, 0.35, 0.4, 0.45, 0.5):
        memory.MIN_SIMILARITY = threshold
        sweep[str(threshold)] = {"vector": measure(dev, rows, "vector"), "hybrid": measure(dev, rows, "hybrid")}
    memory.MIN_SIMILARITY = chosen
    report = {"fixture": {"snapshot": snapshot["name"], "facts": len(rows), "dataset_sha256": digest, "split": "dev"},
              "embedding": memory.EMBEDDING, "min_coverage": memory.MIN_COVERAGE, "min_similarity": chosen,
              "text": measure(dev, rows, "text"), "vector": measure(dev, rows, "vector"), "hybrid": measure(dev, rows, "hybrid"),
              "vector_threshold_sweep": sweep}
    text = json.dumps(report, indent=2)
    if args.output:
        args.output.write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
