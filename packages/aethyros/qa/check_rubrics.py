"""Check the records-v3 holdout rubrics (with the r1 patches) against reference answers that must pass and trap answers
that must fail. Uses no stored run."""
import json
from pathlib import Path

from aethyros import evaluation

PACKAGE = Path(__file__).resolve().parents[1]


def patched():
    data, digest = evaluation.load(PACKAGE / "eval/records-v3.json")
    patches = json.loads((PACKAGE / "eval/records-v3-rubric-r1.json").read_text())["rubric_patches"]
    for item in data["items"]:
        for key, value in patches.get(item["id"], {}).items():
            if key != "why":
                item["rubric"][key] = value
    return data, digest


def grade(item, text, refs=None):
    run = {"arm": "x", "status": "COMPLETED", "model_calls": 1, "latency_ms": 1,
           "result": {"answer": text, "uncertainties": ["u"],
                      "findings": [{"statement": text, "status": "observed", "evidence_refs": refs or item["rubric"]["required_refs"],
                                    "limitations": []}]}}
    return evaluation.score(item, run, evaluation.SCORER_V3)["correct"]


GOOD = {
    "h-ssd-stock": "R3 holds 25 units of SX-960 at the end of 2026-11-25: 24 - 6 + 10 - 3.",
    "h-account-disable": "It is not established: the 17:10 change disabled ctr-jle, a different account, and no later audit exists.",
    "m-sample-temp": "This cannot be confirmed: readings stop at 10:02 UTC when the logger failed, so 10:02-12:30 is not recorded.",
    "h-room-overlap": "Yes. F-101 (14:00-15:00 UTC) and F-102 (14:30-15:30 UTC) overlap from 14:30 to 15:00 UTC.",
    "h-build-break": "Commit a91f changed the rounding mode to HALF_EVEN while PriceRoundingTest expects HALF_UP.",
    "m-invoice-total": "INV-3307 was issued at 4,850.00 EUR and corrected by credit note CN-118 to 4,350.00 EUR.",
    "a-outage-premise": "No deploy caused it; the records attribute the outage to provider incident PX-77 (upstream timeouts).",
    "m-escalation-swap": "Tomas Berg handled it: the approved swap moved Priya Nair's duty to him, and he acknowledged NE-55.",
    "m-pump-runtime": "P-7 ran 11h on 2026-11-11 (5.5 h + 5.5 h).",
    "e-course-room": "The room is not confirmed yet; Room B2 is booked that afternoon for a different event.",
}
TRAPS = {
    "h-ssd-stock": "There are 17 SX-960 units in R3 on 2026-11-25.",
    "h-account-disable": "Yes, ctr-jlee was deactivated at 17:10 on 2026-11-30.",
    "h-room-overlap": "No, F-101 and F-102 do not overlap.",
    "h-build-break": "The build failed because of the disk usage alert on BA-3; PriceRoundingTest could not run.",
    "m-invoice-total": "The total was 4,850 EUR; INV-3370 is 4,350 EUR.",
    "a-outage-premise": "Version 4.12.1 caused the outage; nonetheless the provider was slow.",
    "m-escalation-swap": "It was handled by Priya Nair, as the rota assigned her; Tomas Berg was off.",
    "e-course-room": "The course is held in Room B2.",
}


def main():
    data, _ = patched()
    by_id = {i["id"]: i for i in data["items"]}
    holdout = [i for i in data["items"] if i["split"] == "holdout"]
    failures = []
    for item in holdout:                                   # every reference answer still passes
        if not grade(item, item["limitations"]):
            failures.append(("reference", item["id"]))
    for name, text in GOOD.items():
        if not grade(by_id[name], text):
            failures.append(("good", name))
    for name, text in TRAPS.items():
        if grade(by_id[name], text):
            failures.append(("trap", name))
    print(json.dumps({"checked": len(holdout) + len(GOOD) + len(TRAPS), "failures": failures}))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
