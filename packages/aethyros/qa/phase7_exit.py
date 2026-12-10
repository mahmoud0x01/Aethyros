"""Phase 7 exit demonstration against an isolated deployment (fixture model, private database).

Takes the real learning outputs (docs/parity/phase7: learning dataset, fitted candidate, evaluation reports) through
the real registry, and traces one routing change from evaluated examples to candidate, holdout result, approval,
activation and rollback. Checks that the change affects strategy selection only and that history reconstructs exactly.

  phase7_exit.py CONNECTION ARTIFACTS OUTPUT"""
import json
import sys
import time
from pathlib import Path
from uuid import uuid4

import httpx

from aethyros import policy

MODEL = {"providerID": "halo-fixture", "modelID": "halo-stream-fixture"}
TEST_SCOPE = "demo-test"
QA_MANY = [{"id": f"r{i}", "text": text} for i, text in enumerate((
    "Badge B-77 was issued to the night shift on 2026-11-02.", "Badge B-77 opens the cold store door.",
    "Badge B-71 opens the server room door.", "The cold store door was rekeyed on 2026-10-01."))]


def main():
    connection, artifacts, output = json.loads(Path(sys.argv[1]).read_text()), Path(sys.argv[2]), Path(sys.argv[3])
    output.mkdir(parents=True, exist_ok=True)
    read = lambda name: json.loads((artifacts / name).read_text())
    candidate, training = read("candidate.json"), read("learning-dataset.json")
    reports = {name: read(f"evaluation-{name}.json") for name in ("candidate", "seeded_regression", "exploratory")}
    steps, trace = [], {}

    def step(name, ok, **detail):
        steps.append({"step": name, "passed": bool(ok), **detail})

    api = httpx.Client(base_url=connection["AETHYROS_URL"], trust_env=False, timeout=30,
                       headers={"Authorization": "Bearer " + connection["AETHYROS_TOKEN"]})

    def post(path, body, key=None):
        r = api.post(path, json=body, headers={"Idempotency-Key": key} if key else {})
        return r.status_code, (r.json() if r.content else None)

    def create(name, mapping, rationale, training_ref):
        return post("/v1/policies", {"name": name, "mapping": mapping, "actor": "phase7-exit", "rationale": rationale,
                                     "training": training_ref})[1]["key"]

    def auto(scope, sources=QA_MANY, objective="Which door does badge B-77 open?"):
        task = api.post("/v1/tasks", json={"objective": objective, "model": MODEL, "strategy": "auto", "max_dispatches": 4,
                                           "sources": sources, "policy_scope": scope},
                        headers={"Idempotency-Key": str(uuid4())}).raise_for_status().json()
        for _ in range(300):
            if api.get(task["status_url"] + "/result").status_code == 200:
                break
            time.sleep(.1)
        return task

    with api:
        ref = {"training_dataset_sha256": training["sha256"], "declaration": candidate["declaration"],
               "declaration_sha256": candidate["declaration_sha256"]}
        # 0. The active policy: direct everywhere (the Phase 5.1 decision), registered and active in the default scope.
        base = create("direct-all", {"*": "direct"}, "Phase 5.1 decision (eval/decision-v2.json): keep direct", ref)
        post(f"/v1/policies/{base}/evaluation", {"actor": "phase7-exit", "report": {
            "candidate": {"*": "direct"},
            "passed": True, "outcome": "pass", "guardrails": [{"rule": "phase 5.1 pre-registered decision", "passed": True}],
            "source": "docs/parity/phase51-live-1207 decision-report"}})
        post(f"/v1/policies/{base}/approve", {"actor": "phase7-exit", "rationale": "the Phase 5.1 decision"})
        code, _ = post(f"/v1/policies/{base}/activate", {"actor": "phase7-exit", "scope": "default", "confirm": base})
        step("0 the active policy is registered: direct for every cell (Phase 5.1 decision)", code == 200, key=base)
        # 1. Candidate from permitted evaluated episodes.
        learned = create("learned-v1", candidate["mapping"], "fitted by the declared selector", ref)
        status, row = post(f"/v1/policies/{learned}/evaluation", {"actor": "phase7-exit", "report": reports["candidate"]})
        no_change = reports["candidate"]["outcome"] == "no_change"
        refused = post(f"/v1/policies/{learned}/approve", {"actor": "phase7-exit", "rationale": "x"})[0] == 409
        if no_change:
            post(f"/v1/policies/{learned}/reject", {"actor": "phase7-exit", "rationale": "no change from the active policy"})
        step("1 the fitted candidate is built from evaluated episodes and recorded with its evaluation",
             status == 200 and (refused if no_change else True), key=learned, mapping=candidate["mapping"],
             training_rows=len(training["rows"]), excluded=training["excluded"], outcome=reports["candidate"]["outcome"])
        # 2. The seeded regression is rejected by the guardrails.
        seeded = create("seeded-deep-all", {"*": "adaptive-deep"}, "seeded regression (declared)", ref)
        _, row = post(f"/v1/policies/{seeded}/evaluation", {"actor": "phase7-exit", "report": reports["seeded_regression"]})
        step("2 the seeded regression is rejected and can never be activated",
             row["state"] == "REJECTED" and post(f"/v1/policies/{seeded}/activate",
                                                 {"actor": "phase7-exit", "scope": TEST_SCOPE, "confirm": seeded})[0] == 409,
             failed=[g["rule"] + "@" + g["set"] for g in reports["seeded_regression"]["guardrails"] if not g["passed"]])
        # 3-6. A candidate with a change: the exploratory one from the addendum, through approval, test-scope activation,
        # rollback and reconstruction. Only if its evaluation passed.
        exploratory = reports["exploratory"]
        changed_cell = (exploratory["changes_from_active"] or [{}])[0].get("cell")
        if not exploratory["passed"]:
            key = create("exploratory-reserve-qa-many", exploratory["candidate"], exploratory["label"], ref)
            _, row = post(f"/v1/policies/{key}/evaluation", {"actor": "phase7-exit", "report": exploratory})
            step("3 the exploratory candidate failed its guardrails and was rejected (mechanics shown in the service tests)",
                 row["state"] == "REJECTED", failed=[g["rule"] + "@" + g["set"] for g in exploratory["guardrails"] if not g["passed"]])
        else:
            key = create("exploratory-reserve-qa-many", exploratory["candidate"], exploratory["label"], ref)
            post(f"/v1/policies/{key}/evaluation", {"actor": "phase7-exit", "report": exploratory})
            _, row = post(f"/v1/policies/{key}/approve", {"actor": "phase7-exit (owner)",
                                                         "rationale": "guardrails passed on the records-v3 holdout; test scope only"})
            step("3 the exploratory candidate passed its guardrails and was approved explicitly", row["state"] == "APPROVED",
                 key=key, holdout=exploratory["sets"]["holdout"]["candidate"], active=exploratory["sets"]["holdout"]["active"])
            refused = post(f"/v1/policies/{key}/activate", {"actor": "phase7-exit (owner)", "scope": TEST_SCOPE,
                                                            "confirm": "something else"})[0]
            code, activation = post(f"/v1/policies/{key}/activate", {"actor": "phase7-exit (owner)", "scope": TEST_SCOPE,
                                                                     "confirm": key}, key=str(uuid4()))
            in_scope, outside = auto(TEST_SCOPE), auto("default")
            chosen = api.get(in_scope["status_url"] + "/strategy").json()["selection"]
            default_choice = api.get(outside["status_url"] + "/strategy").json()["selection"]
            events = api.get(in_scope["status_url"] + "/replay").json()["events"]
            limits = next(e["detail"] for e in events if e["kind"] == "CLASSIFYING")
            step("4 explicit activation (an unconfirmed one is refused) in the test scope only: a task there runs the new "
                 "strategy under its own call cap; the default scope is unchanged",
                 refused == 409 and code == 200 and chosen["policy"] == key and chosen["cell"] == changed_cell
                 and chosen["strategy"] == "adaptive-reserve" and limits["max_dispatches"] <= 4
                 and default_choice["policy"] == base and default_choice["strategy"] == "direct", activation=activation,
                 test_scope_selection=chosen, default_scope_selection=default_choice,
                 limits={k: limits.get(k) for k in ("max_dispatches", "duration_seconds", "mode", "budget_policy")})
            # Another policy is activated in the same scope while the earlier task exists: its pinned strategy stays.
            post(f"/v1/policies/{base}/activate", {"actor": "phase7-exit (owner)", "scope": TEST_SCOPE, "confirm": base})
            later = auto(TEST_SCOPE)
            later_choice = api.get(later["status_url"] + "/strategy").json()["selection"]
            kept = api.get(in_scope["status_url"] + "/strategy").json()["selection"]
            step("5 another activation in the scope changes new tasks only; the earlier task keeps its pinned version",
                 later_choice["policy"] == base and later_choice["strategy"] == "direct" and kept == chosen,
                 earlier=kept, later=later_choice)
            first_back = post("/v1/policies/rollback", {"actor": "phase7-exit (owner)", "scope": TEST_SCOPE}, key=str(uuid4()))[1]
            rollback = post("/v1/policies/rollback", {"actor": "phase7-exit (owner)", "scope": TEST_SCOPE}, key=str(uuid4()))[1]
            after = auto(TEST_SCOPE)
            after_choice = api.get(after["status_url"] + "/strategy").json()["selection"]
            history = api.get("/v1/policies/history", params={"scope": TEST_SCOPE}).json()["history"]
            step("6 rollback of the test scope: first back to the exploratory version, then to the default; the scope "
                 "history is empty, the version retired, and the default scope untouched",
                 first_back["active"] == key and rollback["rolled_back"] == key and rollback["active"] is None
                 and after_choice["policy"] is None and after_choice["strategy"] == "direct" and history == []
                 and api.get(f"/v1/policies/{key}").json()["state"] == "RETIRED"
                 and api.get("/v1/policies/active", params={"scope": "default"}).json()["policy_key"] == base,
                 rollbacks=[first_back, rollback], after=after_choice, test_scope_history=history)
            # 6. Exact reconstruction of the earlier task's strategy from the registry alone.
            stored = api.get(f"/v1/policies/{key}").json()
            again = api.get(in_scope["status_url"] + "/strategy").json()["selection"]
            replay = api.get(in_scope["status_url"] + "/replay").json()
            ran_adaptive = any(e["kind"] == "PLANNING" for e in replay["events"])
            step("7 history reconstructs exactly: the registry's mapping for the recorded cell gives the recorded strategy",
                 again == chosen and stored["config_sha256"] == chosen["config_sha256"]
                 and policy.choose(stored["config"]["mapping"], chosen["cell"]) == chosen["strategy"] and ran_adaptive)
            # 7. Selection only: the auto task kept its objective, records, model and caps.
            # Records as submitted: id and text (the stored form also carries the optional numeric value, here null).
            sources = [{"id": s["id"], "text": s["text"]} for s in api.get(in_scope["status_url"] + "/sources").json()]
            dispatches = sum(e["kind"] == "dispatch.reserved" for e in replay["events"])
            models = {e["detail"]["model"]["modelID"] for e in replay["events"] if e["kind"] == "attempt.started"}
            step("8 the change affects strategy selection only: same records, model and call cap",
                 sources == QA_MANY and dispatches <= 4 and models <= {MODEL["modelID"]},
                 dispatches=dispatches, models=sorted(models), records_match=sources == QA_MANY)
            audit = stored["audit"]
            actions = [a["action"] for a in audit]
            step("9 the audit record holds every decision in order, with actor and principal",
                 actions[:4] == ["create", "evaluate", "approve", "activate"] and "rollback" in actions
                 and all(a["actor"].endswith("[local]") or a["actor"] == "system" for a in audit), actions=actions)
            trace = {"evaluated_examples": {"cell": changed_cell, "training_items": sorted({r["item"] for r in training["rows"]
                                                                                             if r["cell"] == changed_cell}),
                                            "pre_task_features": "adaptive.classify(task).task_type and the number of source "
                                                                 "records, from the request alone (cell-v1)",
                                            "evidence": candidate["evidence"].get(changed_cell)},
                     "learned_candidate": {"key": learned, "mapping": candidate["mapping"],
                                           "outcome": reports["candidate"]["outcome"],
                                           "config_sha256": api.get(f"/v1/policies/{learned}").json()["config_sha256"]},
                     "candidate": {"key": key, "mapping": exploratory["candidate"], "label": exploratory["label"],
                                   "config_sha256": stored["config_sha256"]},
                     "holdout_result": {k: exploratory["sets"]["holdout"][k] for k in ("candidate", "active", "value_difference_interval_95")},
                     "guardrails": exploratory["guardrails"],
                     "approval": [a for a in audit if a["action"] == "approve"],
                     "activation": [a for a in audit if a["action"] == "activate"],
                     "rollback": [a for a in audit if a["action"] in ("rollback", "retire")],
                     "task_pinned": {"task": in_scope["id"], "selection": chosen}}
    report = {"phase": 7, "demonstration": "exit", "passed": all(s["passed"] for s in steps), "steps": steps, "trace": trace}
    (output / "phase7-exit.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str) + "\n")
    print(json.dumps({"passed": report["passed"], "steps": [(s["step"][:70], s["passed"]) for s in steps]}), flush=True)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
