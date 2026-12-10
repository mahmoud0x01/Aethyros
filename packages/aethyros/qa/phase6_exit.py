"""Phase 6 exit demonstration, step by step, against an isolated deployment (fixture provider, private database).

From the execution plan: complete a task with an objectively verifiable observation, inspect the minimized episode and
validate one semantic record. A second authorized task can cite it. A different principal cannot discover it. Delete
the source, repeat both reads, and verify the comparison report records the memory version used in the earlier run.
Every step is recorded with what was checked and whether it held; the script exits non-zero if any step fails."""
import json
import os
import sys
import time
from pathlib import Path
from uuid import uuid4

import httpx

MODEL = {"providerID": "halo-fixture", "modelID": "halo-stream-fixture"}
RECORD = "Crate KX-41 was scanned out of dock 3 at 14:05 UTC on 2026-12-01."


def main():
    connection = json.loads(Path(sys.argv[1]).read_text())
    output = Path(sys.argv[2])
    output.mkdir(parents=True, exist_ok=True)
    second_token = os.environ["AETHYROS_TOKENS"].split(":", 1)[1]
    steps = []

    def step(name, ok, **detail):
        steps.append({"step": name, "passed": bool(ok), **detail})

    def finish(api, task):
        for _ in range(300):
            r = api.get(task["status_url"] + "/result")
            if r.status_code == 200:
                return r.json()
            time.sleep(.1)
        raise RuntimeError("task did not finish")

    def submit(api, objective, sources=(), memory=None):
        body = {"objective": objective, "model": MODEL, "strategy": "direct", "sources": list(sources)}
        if memory:
            body["memory"] = memory
        return api.post("/v1/tasks", json=body, headers={"Idempotency-Key": str(uuid4())}).raise_for_status().json()

    owner = httpx.Client(base_url=connection["AETHYROS_URL"], trust_env=False, timeout=30,
                         headers={"Authorization": "Bearer " + connection["AETHYROS_TOKEN"]})
    other = httpx.Client(base_url=connection["AETHYROS_URL"], trust_env=False, timeout=30,
                         headers={"Authorization": "Bearer " + second_token})
    with owner, other:
        owner.put("/v1/memory/settings", json={"semantic": {"record": True, "retrieve": True},
                                               "episodic": {"record": True, "retrieve": False}}).raise_for_status()
        # 1. A task with an objectively verifiable observation.
        first = submit(owner, "When did crate KX-41 leave dock 3?", [{"id": "scan-1", "text": RECORD}], {"record": True})
        result = finish(owner, first)
        claims = owner.get(first["status_url"] + "/claims").json()["claims"]
        step("1 task completes with a record-backed claim", result["status"] == "COMPLETED" and claims
             and claims[0]["current_support"] == "intact", status=result["status"],
             claim=claims[0]["statement"] if claims else None, cites=[l["source_id"] for l in claims[0]["evidence"]] if claims else [])
        # 2. The minimized episode.
        [episode] = [m for m in owner.get("/v1/memory", params={"kind": "episodic"}).json() if m["source_task"] == first["id"]]
        step("2 the episode is minimized (digest, no objective or record text)",
             "objective" not in episode["content"] and RECORD not in json.dumps(episode) and len(episode["content"]["objective_sha256"]) == 64,
             episode_keys=sorted(episode["content"]), source_refs=episode["source_refs"])
        # 3. One validated semantic record.
        promoted = owner.post("/v1/memory/semantic", json={"task_id": first["id"], "ordinal": 0,
                                                           "validation": {"kind": "human", "reviewer": "exit-demo reviewer"}})
        memory_id = promoted.json().get("memory_id")
        record = owner.get(f"/v1/memory/{memory_id}").json() if memory_id else {}
        step("3 one semantic record is validated, with provenance", promoted.status_code == 201 and record.get("status") == "active",
             memory_id=memory_id, validation=record.get("content", {}).get("validation"),
             evidence=record.get("content", {}).get("evidence"), version=record.get("version"))
        # 4. A second authorized task cites it.
        second = submit(owner, "Where did crate KX-41 leave from?", memory={"retrieve": True})
        finish(owner, second)
        sources = owner.get(second["status_url"] + "/sources").json()
        retrieved = [m for e in owner.get(second["status_url"] + "/trace").json() if e["kind"] == "memory.retrieved"
                     for m in e["detail"]["memories"]]
        cited = owner.get(second["status_url"] + "/claims").json()["claims"]
        step("4 a second authorized task retrieves and cites it, labelled as memory",
             retrieved and retrieved[0]["memory_id"] == memory_id and sources and sources[0].get("type") == "memory"
             and cited and cited[0]["current_support"] == "memory_only",
             retrieved=retrieved, cited_support=cited[0]["current_support"] if cited else None)
        # 5. A different principal cannot discover it.
        theirs = submit(other, "Where did crate KX-41 leave from?", memory={"retrieve": True})
        finish(other, theirs)
        step("5 a different principal cannot discover it",
             other.get(f"/v1/memory/{memory_id}").status_code == 404
             and not other.get("/v1/memory", params={"q": "KX-41"}).json()
             and other.get(theirs["status_url"] + "/sources").json() == []
             and other.get(second["status_url"] + "/sources").status_code == 404
             and all(t["id"] != second["id"] for t in other.get("/v1/tasks").json()))
        # 6. Delete the source, then repeat both reads.
        deleted = owner.delete(f"/v1/memory/{memory_id}", params={"scope": "source", "reason": "exit demonstration"})
        third = submit(owner, "Where did crate KX-41 leave from?", memory={"retrieve": True})
        finish(owner, third)
        again = submit(other, "Where did crate KX-41 leave from?", memory={"retrieve": True})
        finish(other, again)
        step("6 after deleting the source, neither principal can read or retrieve it",
             deleted.status_code == 200 and owner.get(f"/v1/memory/{memory_id}").status_code == 404
             and owner.get(third["status_url"] + "/sources").json() == []
             and other.get(f"/v1/memory/{memory_id}").status_code == 404
             and other.get(again["status_url"] + "/sources").json() == [],
             tombstone=deleted.json().get("tombstone"), cascaded=deleted.json().get("cascaded"))
        # 7. The earlier run's report still records which memory version it used; the copy's text is gone.
        replay = owner.get(second["status_url"] + "/replay").json()
        used = [m for e in replay["events"] if e["kind"] == "memory.retrieved" for m in e["detail"]["memories"]]
        profile = owner.get(second["status_url"] + "/strategy").json()
        copy = owner.get(second["status_url"] + "/sources").json()
        step("7 the earlier run's report keeps the memory ID and version it used, without the deleted text",
             used and used[0]["memory_id"] == memory_id and used[0]["version"] == record.get("version")
             and copy and copy[0]["text"] == "[deleted memory]" and RECORD not in json.dumps(replay),
             recorded=used, strategy_profile_keys=sorted(profile)[:12])
    report = {"phase": 6, "demonstration": "exit", "passed": all(s["passed"] for s in steps), "steps": steps}
    (output / "phase6-exit.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str) + "\n")
    print(json.dumps({"passed": report["passed"], "steps": [(s["step"], s["passed"]) for s in steps]}), flush=True)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
