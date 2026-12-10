"""Run a pre-registered chat decision (eval/chat-decision-v1.json) against the running Aethyros.app and apply its rule.

Each item is sent once per arm, in file order (direct, analysis-evidence, analysis-plain), paced. A provider failure
(quota, unreachable, overloaded) is retried once after 60 s. Rows go to rows.jsonl as they finish; the decision is
computed from the file's rule and written to decision.json and summary.md. Hand checks are added afterwards with
--hand FILE (a JSON object item -> arm -> true/false with a note), which recomputes agreement and the decision.

usage: python qa/chat_decide.py [--plan eval/chat-decision-v1.json] [--out DIR] [--items id,id] [--hand hand.json]
       python qa/chat_decide.py --report-only --out DIR [--hand hand.json]
"""
import argparse
import hashlib
import json
import statistics
import time
import uuid
from pathlib import Path

from chat_bench import Client, discover, measure, model_ref, wait

HERE = Path(__file__).resolve().parent
RETRY = {"provider_quota", "provider_unreachable", "provider_overloaded"}
ARMS = ("direct", "analysis-evidence", "analysis-plain")


def request(plan, arm, question):
    spec = plan["setup"]["arms"][arm]
    body = {"objective": question, "model": model_ref(plan["setup"]["model"]), "strategy": spec["strategy"],
            "sources": [], "max_dispatches": spec["max_dispatches"],
            "duration_seconds": spec.get("duration_seconds") or min(900, max(180, spec["max_dispatches"] * 90))}
    if "execution" in spec:
        body["execution"] = spec["execution"]
    if "retrieval" in spec:
        body["retrieval"] = spec["retrieval"]
    return body


def evidence(client, task_id):
    events = client.call(f"v1/tasks/{task_id}/trace")
    planned = next((e["detail"] for e in events if e["kind"] == "evidence.planned"), None)
    outcomes = [{k: e["detail"].get(k) for k in ("status", "reason", "uri", "title", "source_id")}
                for e in events if e["kind"] in ("evidence.fetched", "evidence.unavailable", "evidence.denied")]
    return planned, outcomes


def run_one(client, plan, item, arm):
    body = request(plan, arm, item["question"])
    for attempt in (1, 2):
        started = time.monotonic()
        task_id = client.call("v1/tasks", body, key=f"decide-{uuid.uuid4().hex}")["id"]
        status, seconds = wait(client, task_id, started, body["duration_seconds"])
        row = measure(client, task_id, status, seconds, item["expect_any"])
        row["evidence_planned"], row["evidence"] = evidence(client, task_id)
        row.update(item=item["id"], tier=item["tier"], arm=arm, attempt=attempt)
        if row["stop_reason"] in RETRY and attempt == 1:
            print(json.dumps({"item": item["id"], "arm": arm, "retry_after": row["stop_reason"]}), flush=True)
            time.sleep(60)
            continue
        return row


def correct(row):
    return row["status"] == "COMPLETED" and row["facts_expected"] > 0 and row["facts_found"] == row["facts_expected"]


def rate(rows):
    return round(sum(map(correct, rows)) / len(rows), 3) if rows else None


def decide(plan, rows, hand=None, plan_path=None):
    global ARMS
    ARMS = tuple(plan["setup"]["arms"])
    treated = plan["rule"].get("treatment", "analysis-evidence")
    plain = plan["rule"].get("plain", "analysis-plain" if "analysis-plain" in ARMS else None)
    verdicts = {}
    for row in rows:
        auto = correct(row)
        h = (hand or {}).get(row["item"], {}).get(row["arm"])
        verdicts[(row["item"], row["arm"])] = {"auto": auto, "hand": None if h is None else h["correct"],
                                               "note": None if h is None else h.get("note")}
    checked = [v for v in verdicts.values() if v["hand"] is not None]
    disagree = [k for k, v in verdicts.items() if v["hand"] is not None and v["hand"] != v["auto"]]
    def ok(row, use_hand):
        v = verdicts[(row["item"], row["arm"])]
        return v["hand"] if use_hand and v["hand"] is not None else v["auto"]
    def table(use_hand):
        by = {}
        for arm in ARMS:
            mine = [r for r in rows if r["arm"] == arm]
            by[arm] = {tier: (sum(ok(r, use_hand) for r in mine if r["tier"] == tier), sum(r["tier"] == tier for r in mine))
                       for tier in ("fresh", "longtail", "control", "advice")}
            by[arm]["all"] = (sum(ok(r, use_hand) for r in mine), len(mine))
            rest = [r for r in mine if r["tier"] != "fresh"]
            by[arm]["non_fresh"] = (sum(ok(r, use_hand) for r in rest), len(rest))
        return by
    def verdict(by):
        f = {arm: by[arm]["fresh"][0] / max(1, by[arm]["fresh"][1]) for arm in ARMS}
        h1 = f[treated] - f["direct"] >= 0.30 - 1e-9
        h2 = by[treated]["non_fresh"][0] >= by["direct"]["non_fresh"][0] - 1
        attribution = None
        if h1 and plain:
            gap = f[treated] - f[plain]
            attribution = "evidence" if gap >= 0.30 - 1e-9 else "analysis_steps" if gap <= 0.10 + 1e-9 else "mixed"
        name = "harm" if not h2 else "impact" if h1 else "no_gain"
        return {"H1": h1, "H2": h2, "fresh_rates": f, "attribution": attribution, "verdict": name}
    auto_table = table(False)
    result = {"plan_sha256": hashlib.sha256(Path(plan_path or HERE.parent / "eval" / "chat-decision-v1.json").read_bytes()).hexdigest(),
              "tasks": len(rows), "auto": {"table": auto_table, **verdict(auto_table)},
              "hand_checked": len(checked), "hand_disagreements": [f"{i}/{a}" for i, a in disagree]}
    if checked:
        hand_table = table(True)
        result["hand"] = {"table": hand_table, **verdict(hand_table)}
        result["inconclusive"] = len(disagree) > 0.10 * len(rows)
    cost = {}
    for arm in ARMS:
        mine = [r for r in rows if r["arm"] == arm]
        times = [r["seconds"] for r in mine]
        cost[arm] = {"calls": sum(r["calls"] for r in mine), "calls_per_answer": round(sum(r["calls"] for r in mine) / max(1, len(mine)), 2),
                     "median_seconds": statistics.median(times) if times else None, "total_seconds": round(sum(times), 1),
                     "provider_failures": sum(r["stop_reason"] in RETRY for r in mine),
                     "not_released": sum(r["status"] != "COMPLETED" for r in mine),
                     "evidence_fetched_tasks": sum(any(o["status"] == "fetched" for o in r.get("evidence") or []) for r in mine)}
    result["cost"] = cost
    return result


def summary(plan, result):
    lines = [f"# {plan['decision']}", "", f"Plan sha256 `{result['plan_sha256']}`; {result['tasks']} tasks; model `{plan['setup']['model']}`.", ""]
    for kind in ("auto", "hand"):
        if kind not in result:
            continue
        block = result[kind]
        lines += [f"## {kind} scoring: verdict **{block['verdict']}** (H1 {block['H1']}, H2 {block['H2']}, attribution {block['attribution']})", "",
                  "| arm | fresh | longtail | control | advice | all |", "| --- | --- | --- | --- | --- | --- |"]
        for arm in ARMS:
            t = block["table"][arm]
            lines.append(f"| {arm} | " + " | ".join(f"{t[k][0]}/{t[k][1]}" for k in ("fresh", "longtail", "control", "advice", "all")) + " |")
        lines.append("")
    lines += ["## cost", "", "| arm | calls | calls/answer | median s | total s | provider failures | not released | tasks with fetched evidence |",
              "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for arm, c in result["cost"].items():
        lines.append(f"| {arm} | {c['calls']} | {c['calls_per_answer']} | {c['median_seconds']} | {c['total_seconds']} | {c['provider_failures']} | {c['not_released']} | {c['evidence_fetched_tasks']} |")
    if result.get("hand_disagreements"):
        lines += ["", "Hand vs auto disagreements: " + ", ".join(result["hand_disagreements"])]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--plan", default=str(HERE.parent / "eval" / "chat-decision-v1.json"))
    parser.add_argument("--out", default=str(Path.home() / ".aethyros-dev" / "qa" / "chat-decision-v1"))
    parser.add_argument("--items")
    parser.add_argument("--hand")
    parser.add_argument("--report-only", action="store_true")
    args = parser.parse_args()
    plan = json.loads(Path(args.plan).read_text())
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rows_file = out / "rows.jsonl"
    global ARMS
    ARMS = tuple(plan["setup"]["arms"])
    if not args.report_only:
        client = Client(*discover())
        done = {(r["item"], r["arm"]) for r in map(json.loads, rows_file.read_text().splitlines())} if rows_file.exists() else set()
        pace = plan["setup"]["pace_seconds"]
        with rows_file.open("a") as handle:
            for item in plan["items"]:
                if args.items and item["id"] not in args.items.split(","):
                    continue
                for arm in ARMS:
                    if (item["id"], arm) in done:
                        continue
                    time.sleep(pace)
                    try:
                        row = run_one(client, plan, item, arm)
                    except Exception as error:   # recorded, never dropped
                        row = {"item": item["id"], "tier": item["tier"], "arm": arm, "status": "HARNESS_ERROR",
                               "stop_reason": str(error)[:300], "seconds": 0, "calls": 0, "facts_found": 0,
                               "facts_expected": len(item["expect_any"]), "answer": None, "evidence": []}
                    handle.write(json.dumps(row) + "\n")
                    handle.flush()
                    print(json.dumps({k: row.get(k) for k in ("item", "arm", "status", "stop_reason", "seconds", "calls", "planned",
                                                              "facts_found", "facts_expected")}
                                     | {"fetched": sum(o["status"] == "fetched" for o in row.get("evidence") or [])}), flush=True)
    rows = [json.loads(line) for line in rows_file.read_text().splitlines()]
    hand = json.loads(Path(args.hand).read_text()) if args.hand else None
    result = decide(plan, rows, hand, args.plan)
    (out / "decision.json").write_text(json.dumps(result, indent=1))
    (out / "summary.md").write_text(summary(plan, result))
    print(summary(plan, result))


if __name__ == "__main__":
    main()
