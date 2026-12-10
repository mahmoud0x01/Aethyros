"""Measure the Aethyros chat path on a real provider, through the running Aethyros.app.

Sends each case exactly as the app does (AethyrosChat.swift: strategy, caps, time limit, chat-N context, the message
record, Records field) and records what Aethyros did: status and stop reason, model calls, tokens, wall time, planned
operations, gate decision, claims and verifier verdicts, the answer, and a coarse fact check (eval/chat-bench-v1.json).

This is a diagnostic measurement, not a pre-registered comparison: it shows behaviour and cost; it cannot
show that one strategy answers better.

usage: python qa/chat_bench.py --model numes/deepseek/deepseek-v4.1-flash:free [--verifier numes/amazon/ergo-1.0:free]
                               [--arms auto,analysis,compare] [--cases id,id] [--cap 8] [--pace 20] [--out DIR]

Free tiers limit requests per minute. A task stopped by that limit (provider_quota) says nothing about Aethyros, so the
summary counts those rows apart, and --pace waits that many seconds before each message to stay under the limit.
Compare still sends its two tasks together, as the app does.

The service URL and token come from AETHYROS_URL/AETHYROS_TOKEN, or from the running Aethyros.app's service process.
"""
import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
TERMINAL = {"COMPLETED", "FAILED", "CANCELLED", "BUDGET_EXCEEDED", "NEEDS_USER_INPUT"}


def discover():
    import os
    if os.getenv("AETHYROS_URL") and os.getenv("AETHYROS_TOKEN"):
        return os.environ["AETHYROS_URL"].rstrip("/"), os.environ["AETHYROS_TOKEN"]
    pid = subprocess.run(["pgrep", "-f", "aethyros.desktop"], capture_output=True, text=True).stdout.split()
    if not pid:
        sys.exit("Aethyros is not running (no aethyros.desktop process); open Aethyros.app or set AETHYROS_URL and AETHYROS_TOKEN")
    env = subprocess.run(["ps", "eww", "-o", "command=", "-p", pid[0]], capture_output=True, text=True).stdout.split()
    values = dict(item.split("=", 1) for item in env if "=" in item and item.split("=", 1)[0].isupper())
    return f"http://127.0.0.1:{values['AETHYROS_PORT']}", values["AETHYROS_TOKEN"]


class Client:
    def __init__(self, url, token):
        self.url, self.token = url, token

    def call(self, path, body=None, key=None, method=None):
        request = urllib.request.Request(self.url + "/" + path.lstrip("/"), method=method or ("POST" if body is not None else "GET"))
        request.add_header("Authorization", "Bearer " + self.token)
        if key:
            request.add_header("Idempotency-Key", key)
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            request.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(request, data, timeout=60) as response:
                return json.loads(response.read() or b"null")
        except urllib.error.HTTPError as error:
            if error.code == 202:
                return json.loads(error.read() or b"null")
            raise RuntimeError(f"{method or 'POST' if body is not None else 'GET'} {path}: {error.code} {error.read()[:400]!r}") from None


def model_ref(text):
    provider, _, model = text.partition("/")
    return {"providerID": provider, "modelID": model}


# ---- the app's request body (AethyrosChat.swift) -------------------------------------------------------------------

def calls_for(strategy, cap):
    return min(cap, 16) if strategy == "adaptive" else min(cap, 4)


def seconds_for(strategy, cap):
    return min(900, max(180, calls_for(strategy, cap) * 90))


def chat_sources(history, message, records):
    sources = []
    for index, turn in enumerate(history[-3:], 1):
        if turn.get("answer"):
            reply = "Aethyros answered: " + turn["answer"][:900]
        elif turn.get("question"):
            reply = "Aethyros asked: " + turn["question"]
        else:
            reply = "Aethyros gave no answer (" + turn["status"].lower().replace("_", " ") + ")."
        sources.append({"id": f"chat-{index}", "text": "Earlier in this chat (conversation, not a source document). "
                        f"The user wrote: {turn['message'][:1500]} {reply}"})
    lines = [line for line in message.split("\n") if line.strip()]
    if len(lines) >= 3 or len(message) >= 280:
        sources.append({"id": "message", "text": "The user's own account in this message (not independently verified): " + message[:11000]})
    for index, record in enumerate(records[:24], 1):
        sources.append({"id": f"source-{index}", "text": record})
    return sources


def body(strategy, message, sources, model, cap, verifier=None, mode="adaptive", comparison=None, memory=False):
    out = {"objective": message, "strategy": strategy, "sources": sources, "model": model,
           "max_dispatches": calls_for(strategy, cap), "duration_seconds": seconds_for(strategy, cap)}
    if strategy == "auto":
        out["policy_scope"] = "default"
    if strategy == "adaptive":
        out["execution"] = {"mode": mode}
    if verifier:
        out["verifier"] = verifier
    if memory:
        out["memory"] = {"record": True, "retrieve": True}
    if comparison:
        out["comparison_id"] = comparison
    return out


# ---- measuring one task ------------------------------------------------------------------------------------------

def trace(client, task_id):
    events, after = [], 0
    while True:
        page = client.call(f"v1/tasks/{task_id}/trace?after={after}")
        events += page
        if len(page) < 100:
            return events
        after = page[-1]["seq"]


def wait(client, task_id, started, limit):
    while True:
        head = client.call(f"v1/tasks/{task_id}")
        if head["status"] in TERMINAL:
            return head["status"], time.monotonic() - started
        if time.monotonic() - started > limit + 120:
            return head["status"] + "(client gave up)", time.monotonic() - started
        time.sleep(2)


def measure(client, task_id, status, seconds, expect):
    events = trace(client, task_id)
    result = client.call(f"v1/tasks/{task_id}/result")
    answer = (result.get("result") or {}).get("answer")
    settled = [e["detail"] for e in events if e["kind"] == "dispatch.settled"]
    tokens = {"input": 0, "output": 0, "reasoning": 0}
    for s in settled:
        for k in tokens:
            tokens[k] += int((s.get("usage") or {}).get(k) or 0)
    planned = [e["detail"] for e in events if e["kind"] == "PLANNING"]
    gates = [e["detail"] for e in events if e["kind"] == "gate.decided"]
    stop = next((e["detail"] for e in reversed(events) if e["kind"] == status), {})
    question = next((e["detail"].get("question") for e in reversed(events) if e["kind"] == "NEEDS_USER_INPUT"), None)
    try:
        ledger = client.call(f"v1/tasks/{task_id}/claims")
    except RuntimeError:
        ledger = {}
    claims = ledger.get("claims") or []
    def verdict(c):
        for value in c.values():
            if isinstance(value, dict) and "verdict" in value:
                return value["verdict"]
        return None
    verdicts = [verdict(c) for c in claims if verdict(c)]
    text = (answer or "").casefold()
    facts = [any(alt.casefold() in text for alt in group) for group in expect]
    try:
        selection = client.call(f"v1/tasks/{task_id}/strategy").get("selection", {}).get("strategy")
    except RuntimeError:
        selection = None
    return {
        "task_id": task_id, "status": status, "stop_reason": stop.get("reason") or stop.get("error_type"),
        "seconds": round(seconds, 1), "calls": len(settled), "call_outcomes": [s.get("outcome") for s in settled],
        "tokens": tokens, "chosen_strategy": selection,
        "planned": [n["name"] for n in planned[-1]["nodes"]] if planned and planned[-1].get("nodes") else [],
        "skipped": planned[-1].get("skipped_operations") if planned else None,
        "iterations": len(planned), "gate": gates[-1]["decision"] if gates else None,
        "claims": len(claims), "backed": sum(c.get("classification") in ("observed", "supported") for c in claims),
        "verdicts": verdicts, "question": question,
        "facts_found": sum(facts), "facts_expected": len(facts), "answer": answer,
    }


def run_case(client, case, arm, args):
    model = model_ref(args.model)
    verifier = model_ref(args.verifier) if args.verifier and arm == "analysis" else None
    history, rows = [], []
    for number, message in enumerate(case["turns"], 1):
        last = number == len(case["turns"])
        records = case.get("records", []) if last else []
        sources = chat_sources(history, message, records)
        if args.pace:
            time.sleep(args.pace)
        key = f"bench-{uuid.uuid4().hex}"
        started = time.monotonic()
        if arm == "compare":
            ids = [client.call("v1/tasks", body("direct", message, sources, model, args.cap, comparison=key[:60]), key=key + "-direct")["id"],
                   client.call("v1/tasks", body("fixed", message, sources, model, args.cap, comparison=key[:60]), key=key)["id"]]
            labels = ["compare-direct", "compare-check"]
        else:
            strategy = "auto" if arm == "auto" else "adaptive"
            ids = [client.call("v1/tasks", body(strategy, message, sources, model, args.cap, verifier=verifier, mode=args.mode), key=key)["id"]]
            labels = [arm]
        limit = seconds_for("adaptive" if arm == "analysis" else "direct", args.cap)
        for task_id, label in zip(ids, labels):
            status, seconds = wait(client, task_id, started, limit)
            row = measure(client, task_id, status, seconds, case.get("expect_any", []) if last else [])
            row.update(case=case["id"], arm=label, turn=number, of=len(case["turns"]), sources=[s["id"] for s in sources])
            rows.append(row)
            print(json.dumps({k: row[k] for k in ("case", "arm", "turn", "status", "stop_reason", "seconds", "calls", "gate",
                                                  "claims", "backed", "facts_found", "facts_expected")}), flush=True)
        first = rows[-len(ids)]
        history.append({"message": message, "answer": first["answer"], "question": first["question"], "status": first["status"]})
    return rows


def summarize(rows):
    final = [r for r in rows if r["turn"] == r["of"]]
    arms = sorted({r["arm"] for r in final})
    lines = ["| arm | released | rate-limited | stopped (reason) | median s | calls | input tok/call | facts | claims backed | verifier checked |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for arm in arms:
        items = [r for r in final if r["arm"] == arm]
        released = sum(r["status"] == "COMPLETED" for r in items)
        # Rate-limited by the provider: no measurement of Aethyros, so shown apart and left out of "stopped".
        limited = sum(r["stop_reason"] == "provider_quota" for r in items)
        stopped = [f"{r['case']}: {r['status'].lower()}{' ' + r['stop_reason'] if r['stop_reason'] else ''}" for r in items
                   if r["status"] != "COMPLETED" and r["stop_reason"] != "provider_quota"]
        times = sorted(r["seconds"] for r in items)
        calls = sum(r["calls"] for r in items)
        tokens_in = sum(r["tokens"]["input"] for r in items)
        with_usage = sum(1 for r in items for o in r["call_outcomes"] if o == "completed")
        facts = f"{sum(r['facts_found'] for r in items)}/{sum(r['facts_expected'] for r in items)}"
        backed = f"{sum(r['backed'] for r in items)}/{sum(r['claims'] for r in items)}"
        lines.append(f"| {arm} | {released}/{len(items) - limited} | {limited} | {'; '.join(stopped) or '-'} | {times[len(times)//2] if times else '-'} | {calls} | "
                     f"{round(tokens_in / with_usage) if with_usage else '-'} | {facts} | {backed} | {sum(len(r['verdicts']) for r in items)} |")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", required=True, help="provider/model, e.g. numes/deepseek/deepseek-v4.1-flash:free")
    parser.add_argument("--verifier", help="provider/model for analysis claim checks (a different model)")
    parser.add_argument("--arms", default="auto,analysis,compare")
    parser.add_argument("--cases")
    parser.add_argument("--cap", type=int, default=8)
    parser.add_argument("--mode", default="adaptive", choices=["fast", "adaptive", "deep"])
    parser.add_argument("--pace", type=float, default=0, help="seconds to wait before each message (free-tier rate limits)")
    parser.add_argument("--bench", default=str(HERE.parent / "eval" / "chat-bench-v1.json"))
    parser.add_argument("--out", default=str(Path.home() / ".aethyros-dev" / "qa" / f"chat-bench-{time.strftime('%Y%m%d-%H%M')}"))
    args = parser.parse_args()
    bench = json.loads(Path(args.bench).read_text())
    cases = [c for c in bench["cases"] if not args.cases or c["id"] in args.cases.split(",")]
    client = Client(*discover())
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "setup.json").write_text(json.dumps({"bench": bench["name"], "model": args.model, "verifier": args.verifier,
                                                "arms": args.arms, "cap": args.cap, "mode": args.mode, "pace": args.pace, "memory": False,
                                                "started": time.strftime("%Y-%m-%dT%H:%M:%S%z")}, indent=1))
    rows = []
    with (out / "rows.jsonl").open("w") as handle:
        for case in cases:
            for arm in args.arms.split(","):
                try:
                    found = run_case(client, case, arm, args)
                except Exception as error:   # one broken case must not lose the rest; recorded as such
                    found = [{"case": case["id"], "arm": arm, "turn": 1, "of": 1, "status": "HARNESS_ERROR",
                              "stop_reason": str(error)[:300], "seconds": 0, "calls": 0, "call_outcomes": [],
                              "tokens": {"input": 0, "output": 0, "reasoning": 0}, "claims": 0, "backed": 0, "verdicts": [],
                              "facts_found": 0, "facts_expected": 0, "answer": None}]
                    print(json.dumps(found[0]), flush=True)
                for row in found:
                    handle.write(json.dumps(row) + "\n")
                    handle.flush()
                rows += found
    table = summarize(rows)
    (out / "summary.md").write_text(f"# {bench['name']} · {args.model}\n\n{bench['purpose']}\n\n{table}\n")
    print("\n" + table)
    print(f"\nrows: {out / 'rows.jsonl'}")


if __name__ == "__main__":
    main()
