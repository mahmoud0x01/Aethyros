"""Run eval/reasoning-decision-v1.json against the running Aethyros.app: the same model with and without Aethyros on
multi-step calculation problems, scored by the number on the 'Final answer' line, and decide smarter / faster.

usage: python qa/reasoning_decide.py [--out DIR] [--after-pid PID] [--hand hand.json] [--report-only]
"""
import argparse
import hashlib
import json
import os
import re
import statistics
import time
from pathlib import Path

from chat_bench import Client, discover
from chat_decide import RETRY, run_one

HERE = Path(__file__).resolve().parent
PLAN = HERE.parent / "eval" / "reasoning-decision-v1.json"
SUFFIX = ' End with a line of the form "Final answer: <number>".'
FINAL = re.compile(r"final answer\W{0,6}[^\d\-]{0,12}(-?[\d,]*\.?\d+)", re.I)


def final_number(text):
    found = FINAL.findall(text or "")
    if not found:
        return None
    try:
        return float(found[-1].replace(",", ""))
    except ValueError:
        return None


def correct(row, item):
    value = final_number(row.get("answer"))
    return row["status"] == "COMPLETED" and value is not None and abs(value - item["gold"]) <= item["tol"]


def decide(plan, rows, hand=None):
    items = {i["id"]: i for i in plan["items"]}
    out = {"plan_sha256": hashlib.sha256(PLAN.read_bytes()).hexdigest(), "tasks": len(rows)}
    verdicts, disagree = {}, []
    for row in rows:
        auto = correct(row, items[row["item"]])
        h = (hand or {}).get(row["item"], {}).get(row["arm"])
        verdicts[(row["item"], row["arm"])] = (auto, None if h is None else h["correct"])
        if h is not None and h["correct"] != auto:
            disagree.append(f"{row['item']}/{row['arm']}")
    def result(use_hand):
        score = {arm: sum((v[1] if use_hand and v[1] is not None else v[0]) for (i, a), v in verdicts.items() if a == arm)
                 for arm in plan["setup"]["arms"]}
        times = {arm: statistics.median([r["seconds"] for r in rows if r["arm"] == arm] or [0]) for arm in plan["setup"]["arms"]}
        gap = score["aethyros"] - score["direct"]
        quality = "smarter" if gap >= 2 else "worse" if gap <= -2 else "same_quality"
        speed = "faster" if times["aethyros"] < times["direct"] else "slower"
        verdict = "worse" if quality == "worse" else f"{quality}, {speed}"
        return {"correct": score, "median_seconds": times, "quality": quality, "speed": speed, "verdict": verdict}
    out["auto"] = result(False)
    if hand:
        out["hand"] = result(True)
        out["hand_disagreements"] = disagree
        out["inconclusive"] = len(disagree) > 0.10 * len(rows)
    out["cost"] = {arm: {"calls": sum(r["calls"] for r in rows if r["arm"] == arm),
                         "total_seconds": round(sum(r["seconds"] for r in rows if r["arm"] == arm), 1),
                         "not_released": sum(r["status"] != "COMPLETED" for r in rows if r["arm"] == arm),
                         "provider_failures": sum(r.get("stop_reason") in RETRY for r in rows if r["arm"] == arm),
                         "evidence_tasks": sum(any(o.get("status") == "fetched" for o in r.get("evidence") or []) for r in rows if r["arm"] == arm)}
                   for arm in plan["setup"]["arms"]}
    out["per_item"] = [{"item": r["item"], "arm": r["arm"], "status": r["status"], "seconds": r["seconds"], "calls": r["calls"],
                        "final": final_number(r.get("answer")), "gold": items[r["item"]]["gold"],
                        "auto": verdicts[(r["item"], r["arm"])][0], "hand": verdicts[(r["item"], r["arm"])][1],
                        "planned": r.get("planned")} for r in rows]
    return out


def main():
    global PLAN
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--plan", default=str(PLAN))
    parser.add_argument("--out", default=str(Path.home() / ".aethyros-dev" / "qa" / "reasoning-decision-v1"))
    parser.add_argument("--after-pid", type=int)
    parser.add_argument("--hand")
    parser.add_argument("--report-only", action="store_true")
    args = parser.parse_args()
    PLAN = Path(args.plan)
    plan = json.loads(PLAN.read_text())
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rows_file = out / "rows.jsonl"
    if not args.report_only:
        if args.after_pid:
            while True:
                try:
                    os.kill(args.after_pid, 0)
                except OSError:
                    break
                time.sleep(20)
        client = Client(*discover())
        done = {(r["item"], r["arm"]) for r in map(json.loads, rows_file.read_text().splitlines())} if rows_file.exists() else set()
        with rows_file.open("a") as handle:
            for item in plan["items"]:
                for arm in plan["setup"]["arms"]:
                    if (item["id"], arm) in done:
                        continue
                    time.sleep(plan["setup"]["pace_seconds"])
                    asked = {"id": item["id"], "tier": item["domain"], "question": item["question"] + SUFFIX, "expect_any": []}
                    try:
                        row = run_one(client, plan, asked, arm)
                    except Exception as error:
                        row = {"item": item["id"], "tier": item["domain"], "arm": arm, "status": "HARNESS_ERROR",
                               "stop_reason": str(error)[:300], "seconds": 0, "calls": 0, "answer": None, "evidence": []}
                    handle.write(json.dumps(row) + "\n")
                    handle.flush()
                    print(json.dumps({k: row.get(k) for k in ("item", "arm", "status", "stop_reason", "seconds", "calls", "planned")}
                                     | {"final": final_number(row.get("answer")), "gold": item["gold"], "ok": correct(row, item)}), flush=True)
    rows = [json.loads(line) for line in rows_file.read_text().splitlines()]
    hand = json.loads(Path(args.hand).read_text()) if args.hand else None
    result = decide(plan, rows, hand)
    (out / "decision.json").write_text(json.dumps(result, indent=1))
    print(json.dumps({k: result[k] for k in ("auto", "cost")} | ({"hand": result["hand"]} if "hand" in result else {}), indent=1))


if __name__ == "__main__":
    main()
