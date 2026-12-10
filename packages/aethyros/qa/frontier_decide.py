"""Run eval/frontier-decision-v1.json: 3 open-problem questions x 4 arms, all at once, against the running Aethyros.app.

usage: python qa/frontier_decide.py [--out DIR]
Writes rows.jsonl (one row per task, answer and token use) and blind.md (answers shuffled, labels hidden) for grading.
"""
import argparse
import asyncio
import hashlib
import json
import random
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from chat_bench import Client, discover, wait          # noqa: E402
from aethyros import retrieval                            # noqa: E402

PLAN = HERE.parent / "eval" / "frontier-decision-v1.json"
SUFFIX = (" Separate what is proven or established from what is "
          "conjectured. Name the specific results, authors and years you rely on.")


def model(ref):
    provider, name = ref.split("/", 1)
    return {"providerID": provider, "modelID": name}


async def search_records(question):
    async with httpx.AsyncClient() as client:
        found = await retrieval.search(client, question)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    records = []
    for outcome in found:
        if outcome["status"] == "fetched":
            text = retrieval.label(retrieval.REFERENCE, outcome, stamp) + outcome["text"][:retrieval.MAX_CHARS]
            records.append({"id": f"ref-{len(records) + 1}", "text": text})
    return records, [{k: o.get(k) for k in ("status", "reason", "uri", "title")} for o in found]


def run(client, plan, item, arm, records, outcomes):
    spec = plan["setup"]["arms"][arm]
    body = {"objective": item["question"] + SUFFIX, "model": model(spec["model"]), "strategy": spec["strategy"],
            "sources": records if arm == "cheap-tools" else [], "max_dispatches": spec["max_dispatches"],
            "duration_seconds": plan["setup"]["duration_seconds"]}
    if "retrieval" in spec:
        body["retrieval"] = spec["retrieval"]
    started = time.monotonic()
    try:
        for attempt in (1, 2):
            task_id = client.call("v1/tasks", body, key=f"frontier-{uuid.uuid4().hex}")["id"]
            status, seconds = wait(client, task_id, started, body["duration_seconds"])
            if status != "FAILED" or attempt == 2:
                break
            time.sleep(20)
            started = time.monotonic()
        result = client.call(f"v1/tasks/{task_id}/result").get("result") or {}
        events = client.call(f"v1/tasks/{task_id}/trace")
    except Exception as error:
        return {"item": item["id"], "arm": arm, "status": "HARNESS_ERROR", "error": str(error)[:300]}
    usage = [e["detail"].get("usage") or {} for e in events if e["kind"] == "dispatch.settled"]
    tokens = {k: sum((u or {}).get(k) or 0 for u in usage) for k in ("input", "output", "reasoning")}
    fetched = [{k: e["detail"].get(k) for k in ("uri", "title", "source_id")} for e in events if e["kind"] == "evidence.fetched"]
    stop = next((e["detail"] for e in events if e["kind"] in ("COMPLETED", "FAILED", "BUDGET_EXCEEDED")), {})
    return {"item": item["id"], "arm": arm, "task_id": task_id, "status": status, "seconds": round(seconds, 1),
            "calls": len(usage), "tokens": tokens, "answer": result.get("answer"), "findings": result.get("findings"),
            "uncertainties": result.get("uncertainties"), "stop": stop,
            "evidence": fetched if arm != "cheap-tools" else outcomes}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(Path.home() / ".aethyros-dev" / "qa" / "frontier-decision-v1"))
    args = parser.parse_args()
    plan = json.loads(PLAN.read_text())
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    print("plan sha256", hashlib.sha256(PLAN.read_bytes()).hexdigest(), flush=True)
    client = Client(*discover())
    searched = {item["id"]: asyncio.run(search_records(item["question"])) for item in plan["items"]}
    for key, (records, outcomes) in searched.items():
        print("tools", key, [(o["status"], o.get("title")) for o in outcomes], flush=True)
    jobs = [(item, arm) for item in plan["items"] for arm in plan["setup"]["arms"]]
    rows = []
    with ThreadPoolExecutor(4) as pool, (out / "rows.jsonl").open("a") as handle:
        futures = [pool.submit(run, client, plan, item, arm, *searched[item["id"]]) for item, arm in jobs]
        for future in futures:
            row = future.result()
            rows.append(row)
            handle.write(json.dumps(row) + "\n")
            handle.flush()
            print(json.dumps({k: row.get(k) for k in ("item", "arm", "status", "seconds", "calls", "tokens")}), flush=True)
    order = list(range(len(rows)))
    random.Random(20261209).shuffle(order)
    key = {}
    lines = ["# Blind answers (labels hidden)", ""]
    for n, index in enumerate(order, 1):
        row = rows[index]
        key[f"A{n}"] = {"item": row["item"], "arm": row["arm"]}
        lines += [f"## A{n} · {row['item']}", "", row.get("answer") or f"(no answer: {row.get('status')})", ""]
    (out / "blind.md").write_text("\n".join(lines))
    (out / "blind-key.json").write_text(json.dumps(key, indent=1))
    print("done", flush=True)


if __name__ == "__main__":
    main()
