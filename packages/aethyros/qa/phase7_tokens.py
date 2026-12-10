"""Read-only token recount for the Phase 7 holdout (Phase 8.07 correction).

The Phase 7 reports showed 0 tokens because run totals summed "input"/"output" while the bounded route reports
"inputTokens"/"outputTokens". The per-call usage was stored correctly. This recounts it from the stored calls into a
separate file; no run record, evaluation report or decision is changed, and tokens were not part of any Phase 7 rule."""
import hashlib
import json
import sys
from pathlib import Path

from aethyros import usage

PACKAGE = Path(__file__).resolve().parents[1]


def main():
    runs_path = PACKAGE / "docs/parity/phase7/holdout-runs.json"
    stored = json.loads(runs_path.read_text())
    per = {}
    for run in stored["runs"]:
        row = per.setdefault(run["arm"], {"runs": 0, "calls": 0, "calls_with_usage": 0, "input": 0, "output": 0, "reasoning": 0})
        row["runs"] += 1
        for call in run["calls"]:
            row["calls"] += 1
            normalized = usage.normalize(call.get("usage"))
            if normalized:
                row["calls_with_usage"] += 1
                for key in ("input", "output", "reasoning"):
                    row[key] += normalized[key] or 0
    for row in per.values():
        row["mean_tokens_per_run"] = round((row["input"] + row["output"]) / row["runs"])
    report = {"source": "docs/parity/phase7/holdout-runs.json", "source_sha256": hashlib.sha256(runs_path.read_bytes()).hexdigest(),
              "note": __doc__.split("\n\n")[1].replace("\n", " "), "by_strategy": per}
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else PACKAGE / "docs/parity/phase7/tokens-addendum.json"
    out.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(per))


if __name__ == "__main__":
    main()
