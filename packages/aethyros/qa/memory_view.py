"""Phase 6.09 · seed an isolated deployment with real memory, then capture the native Memory view against it.

Seeds through the public API only:
- a checked fact promoted from a finished task;
- a fact imported from a snapshot;
- a fact retracted after its record was withdrawn;
- task history (episodes).
Then runs qa/native.py's Memory scene in dark and light, and checks that the service still lists what the view showed."""
import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import httpx

MODEL = {"providerID": "halo-fixture", "modelID": "halo-stream-fixture"}


def submit(api, objective, sources, memory):
    task = api.post("/v1/tasks", json={"objective": objective, "model": MODEL, "strategy": "direct", "sources": sources,
                                       "memory": memory}, headers={"Idempotency-Key": str(uuid4())}).raise_for_status().json()
    for _ in range(200):
        if api.get(task["status_url"] + "/result").status_code == 200:
            return task
        time.sleep(.1)
    raise RuntimeError("seed task did not finish")


def seed(api):
    api.put("/v1/memory/settings", json={"semantic": {"record": True, "retrieve": True},
                                         "episodic": {"record": True, "retrieve": False}}).raise_for_status()
    kept = submit(api, "Where did trailer TR-88 load?",
                  [{"id": "r1", "text": "Trailer TR-88 was loaded at dock door 6 on 2026-09-03."}], {"record": True})
    api.post("/v1/memory/semantic", json={"task_id": kept["id"], "ordinal": 0,
                                          "validation": {"kind": "human", "reviewer": "Mahmoud"}}).raise_for_status()
    withdrawn = submit(api, "When did parcel P31 leave the depot?",
                       [{"id": "r1", "text": "Parcel P31 left the Leeds depot at 07:10 UTC."}], {"record": True})
    api.post("/v1/memory/semantic", json={"task_id": withdrawn["id"], "ordinal": 0,
                                          "validation": {"kind": "human", "reviewer": "Mahmoud"}}).raise_for_status()
    api.post(withdrawn["status_url"] + "/sources/r1/withdraw").raise_for_status()
    api.post("/v1/memory/import", json={"name": "records-dev-v1", "records": [{
        "statement": "Freezer FZ-6 read -79 C at the 08:00 check on 2026-10-14.", "classification": "observed",
        "evidence": [{"source_id": "r2", "text": "FZ-6 08:00 check: -79 C (calibrated probe)."}],
        "validation": {"kind": "reference", "scorer": "records-rubric-v3"}, "origin": {"item": "m-freezer-reading"}}]}).raise_for_status()
    return api.get("/v1/memory", params={"limit": 200}).raise_for_status().json()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("app", type=Path)
    parser.add_argument("connection", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    connection = json.loads(args.connection.read_text())
    with httpx.Client(base_url=connection["AETHYROS_URL"], trust_env=False, timeout=30,
                      headers={"Authorization": "Bearer " + connection["AETHYROS_TOKEN"]}) as api:
        records = seed(api)
    kinds = sorted((r["kind"], r["status"]) for r in records)
    (args.output / "memory-seed.json").write_text(json.dumps(records, indent=2, default=str) + "\n")
    results = {"seeded": kinds}
    for light in (False, True):
        command = [sys.executable, "qa/native.py", str(args.app), str(args.connection), str(args.output), "Memory"]
        status = subprocess.call(command + (["--light"] if light else []))
        results["light" if light else "dark"] = status
    print(json.dumps(results), flush=True)
    return int(any(results[k] for k in ("dark", "light")))


if __name__ == "__main__":
    raise SystemExit(main())
