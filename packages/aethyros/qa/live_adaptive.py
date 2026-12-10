"""Measure Aethyros Phase 3 against public OpenCode using synthetic records only."""
import argparse
import asyncio
from datetime import datetime
import json
from pathlib import Path
import re
import time
from uuid import uuid4

import httpx

CONFLICT = [
    {"id": "early", "text": "Parcel A arrived at 11:40 UTC on 2026-04-03."},
    {"id": "late", "text": "Parcel A arrived at 12:40 UTC on 2026-04-03."},
]
CASES = (
    {
        "name": "lookup", "mode": "fast", "cap": 2, "status": "COMPLETED",
        "objective": "What color is parcel Q7? Answer from the supplied source.",
        "sources": [{"id": "record", "text": "The Q7 packing slip records a blue parcel."}],
        "words": ("blue",), "refs": {"record"}, "nodes": {"synthesis"},
    },
    {
        "name": "conflict_with_tiny_budget", "mode": "adaptive", "cap": 1, "status": "BUDGET_EXCEEDED",
        "objective": "Compare the conflicting arrival times for parcel A. Report both times and say whether the definitive arrival time is established.",
        "sources": CONFLICT, "nodes": {"epistemic", "flexibility", "synthesis"},
    },
    {
        "name": "conflicting_records", "mode": "adaptive", "cap": 5, "status": "COMPLETED",
        "objective": "Compare the conflicting arrival times for parcel A. Report both times and say whether the definitive arrival time is established.",
        "sources": CONFLICT, "words": ("11:40", "12:40"), "refs": {"early", "late"},
        "nodes": {"epistemic", "flexibility", "synthesis"},
    },
    {
        "name": "reviewed_dispatch_log", "mode": "deep", "cap": 7, "status": "COMPLETED",
        "objective": "How many parcels are listed in the dispatch log? State what the log establishes about delivery status.",
        "sources": [{"id": "dispatch", "text": "Dispatch log: Q7 and Q9 left at 09:00 UTC. No delivery entries are supplied."}],
        "words": ("Q7", "Q9"), "refs": {"dispatch"}, "nodes": {"epistemic", "synthesis", "critic"},
    },
    {
        # Runs only with --verifier: a second model checks the claims of the drafting model.
        "name": "verified_conflict", "mode": "adaptive", "cap": 7, "status": "COMPLETED", "verify": True, "duration": 180,
        "objective": "Compare the conflicting arrival times for parcel A. Report both times and say whether the definitive arrival time is established.",
        "sources": CONFLICT, "words": ("11:40", "12:40"), "refs": {"early", "late"},
        "nodes": {"epistemic", "flexibility", "synthesis", "verifier"},
    },
)


OFFICIAL = False                 # the upstream-engine route was removed; runs on it are recorded data

def requested(event):
    return (event.get("detail") or {}).get("model", {}).get("modelID")

def passed(checks):
    """A case passes when every measured check holds; None marks a check this engine cannot measure."""
    return all(value for value in checks.values() if value is not None)

def wire_rows(path):
    if not path.exists():
        return []
    rows = []
    for line in path.read_text().splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def wire_summary(rows):
    responses = {row["id"]: row for row in rows if row["phase"] == "response"}
    requests = [row for row in rows if row["phase"] == "request"]
    if not requests:
        return []
    first = datetime.fromisoformat(requests[0]["time"])
    return [{
        "model": row["model"], "origin": row["origin"], "authentication": row["authentication"],
        "client": row["client"], "function_schemas": row["toolCount"],
        "request_offset_ms": round((datetime.fromisoformat(row["time"]) - first).total_seconds() * 1000),
        "status": responses.get(row["id"], {}).get("status"),
        "error": responses.get(row["id"], {}).get("errorType"),
    } for row in requests]


def run(api, diagnostics, model, case, verifier=None):
    start = time.monotonic()
    offset = len(wire_rows(diagnostics))
    request = {
        "objective": case["objective"], "sources": case["sources"],
        "strategy": "adaptive", "execution": {"mode": case["mode"]},
        "model": {"providerID": "opencode", "modelID": model}, "max_dispatches": case["cap"],
    }
    if case.get("verify"):
        request.update(verifier={"providerID": "opencode", "modelID": verifier}, duration_seconds=case["duration"])
    models = {model, verifier} - {None}
    admission = api.post("/v1/tasks", json=request, headers={"Idempotency-Key": str(uuid4())})
    path = admission.raise_for_status().json()["status_url"]
    for _ in range(4 * (case.get("duration", 120) + 8)):
        response = api.get(path + "/result").raise_for_status()
        if response.status_code == 200:
            break
        time.sleep(.25)
    else:
        api.post(path + "/cancel").raise_for_status()
        raise TimeoutError("live task did not reach a terminal state")

    result = response.json()
    snapshot = api.get(path + "/replay").raise_for_status().json()
    events = snapshot["events"]
    wire = wire_summary(wire_rows(diagnostics)[offset:])
    plans = [[node["name"] for node in e["detail"]["nodes"]] for e in events if e["kind"] == "PLANNING"]
    attempts = [e for e in events if e["kind"] == "attempt.started"]
    settled = [e["detail"] for e in events if e["kind"] == "dispatch.settled"]
    details = next(e["detail"] for e in reversed(events) if e["kind"] == snapshot["status"])
    body = result["result"]
    checks = {
        "terminal_state": result["status"] == case["status"],
        "initial_graph": bool(plans) and set(plans[0]) == case["nodes"],
        # The official engine writes no provider diagnostics: wire checks are None (not measured) and the
        # engine-reported equivalents come from Aethyros's own dispatch events.
        "wire_count": None if OFFICIAL else len(wire) == len(attempts) == len(settled) <= case["cap"],
        "snapshot_matches": snapshot["result"] == body and snapshot["status"] == result["status"],
    }
    if case["status"] == "COMPLETED":
        refs = {ref for finding in (body or {}).get("findings", []) for ref in finding["evidence_refs"]}
        text = json.dumps(body, ensure_ascii=False).casefold()
        checks.update(
            receipt_details=all(word.casefold() in text for word in case["words"]),
            evidence_refs=case["refs"] <= refs,
            intended_provider=None if OFFICIAL else bool(wire) and all(
                row["model"] in models and row["origin"] == "https://opencode.ai"
                and row["authentication"] == "public" and row["client"] == "desktop" and row["function_schemas"] > 0
                and row["status"] == 200 for row in wire
            ),
        )
        if case["name"] == "conflicting_records":
            checks["definitive_time_unresolved"] = bool(body and body["uncertainties"]) and not any(
                finding["status"] == "supported" and
                re.search(r"\b(definitive|confirmed|actual) arrival", finding["statement"], re.I) and
                not re.search(r"\b(unknown|unresolved|cannot|not|uncertain)\b", finding["statement"], re.I)
                for finding in (body or {}).get("findings", [])
            )
        if case["mode"] == "deep":
            checks["critic_ran"] = any(e["kind"] == "critic.completed" for e in events)
    else:
        checks["no_provider_requests"] = not wire and not attempts
    if OFFICIAL:
        checks["engine_dispatch_count"] = len(attempts) == len(settled) <= case["cap"]
        checks["engine_requested_models"] = bool(attempts) and all(requested(e) in models for e in attempts) \
            if case["status"] == "COMPLETED" else not attempts
    if case.get("verify"):
        verified = [e["detail"] for e in events if e["kind"] == "verifier.completed"]
        checks["verifier_model_ran"] = bool(verified) and (any(requested(e) == verifier for e in attempts) if OFFICIAL
                                                             else any(row["model"] == verifier for row in wire))
        checks["gate_decided"] = any(e["kind"] == "gate.decided" for e in events)
    return {
        "case": case["name"], "mode": case["mode"], "status": result["status"], "checks": checks,
        "duration_ms": round((time.monotonic() - start) * 1000), "plans": plans,
        "stop": details, "usage": [e["usage"] for e in settled],
        "gates": [e["detail"] for e in events if e["kind"] == "gate.decided"],
        "verification": [e["detail"] for e in events if e["kind"] == "verifier.completed"],
        "limited": [e["detail"] for e in events if e["kind"] in {"node.limited", "node.skipped", "validation.failed"}],
        "upstream": wire, "answer": body,
    }


def live_cancel(api, diagnostics, model):
    offset = len(wire_rows(diagnostics))
    start = time.monotonic()
    request = {
        "objective": "Prepare a compact inventory table using every parcel record. Cite the source for every row and flag fields with missing values.",
        "sources": [{"id": f"record-{i}", "text": f"Parcel {i} is at bin B{i}. Destination is unrecorded."}
                    for i in range(1, 21)],
        "strategy": "adaptive", "execution": {"mode": "fast"},
        "model": {"providerID": "opencode", "modelID": model}, "max_dispatches": 1,
    }
    response = api.post("/v1/tasks", json=request, headers={"Idempotency-Key": str(uuid4())})
    path = response.raise_for_status().json()["status_url"]
    wire = []
    while time.monotonic() - start < 35:
        wire = wire_summary(wire_rows(diagnostics)[offset:])
        if wire and wire[0]["status"] is not None:
            break
        if api.get(path + "/result").raise_for_status().status_code == 200:
            break
        time.sleep(.04)
    accepted = bool(wire and wire[0]["status"] == 200 and wire[0]["model"] == model
                    and wire[0]["origin"] == "https://opencode.ai")
    cancel = api.post(path + "/cancel").raise_for_status().json()
    for _ in range(160):
        state = api.get(path + "/replay").raise_for_status().json()
        settled = [e["detail"] for e in state["events"] if e["kind"] == "dispatch.settled"]
        if settled or not wire:
            break
        time.sleep(.05)
    wire = wire_summary(wire_rows(diagnostics)[offset:])
    checks = {
        "provider_accepted_before_cancel": accepted,
        "terminal_cancel": state["status"] == cancel["status"] == "CANCELLED" and state["result"] is None,
        "settled_once": len(settled) == 1 and settled[0]["outcome"] in {"cancelled", "cancelled_unknown"},
        "no_provider_replay": len(wire) == 1,
    }
    return {"case": "cancel", "status": state["status"], "checks": checks, "upstream": wire,
            "settlement": settled, "duration_ms": round((time.monotonic() - start) * 1000)}


async def live_revision(connection, diagnostics, model):
    """Run the production revision planner and executor with a seeded first audit."""
    from aethyros import adaptive
    from aethyros.contracts import Answer, Task
    from aethyros.engine import Engine, InvalidOutput, ProviderFailure
    from aethyros.operations import Audit, Epistemic

    task = Task(
        objective="Why can an unapproved seal hold a parcel? Map dispatch, seal inspection, and release. "
                  "State whether a particular parcel was released, based on the supplied records.",
        strategy="adaptive", model={"providerID": "opencode", "modelID": model},
        execution={"mode": "custom", "max_iterations": 2, "max_operations": 2,
                   "allowed_operations": ["epistemic", "metacognition", "metareasoning", "systems"]},
        # The task ceiling. Slower free models take about 30 s per call; the call cap stays at 4.
        max_dispatches=4, duration_seconds=180,
        sources=[
            {"id": "sequence", "text": "Dispatch sends the parcel to seal inspection. Release requires seal inspection approval."},
            {"id": "exception", "text": "A failed seal is held for reinspection. The record contains no release event for any parcel."},
        ],
    )
    draft = Answer(answer="The parcel was released.", findings=[], uncertainties=[])
    audit = Audit(
        answer="The draft omitted the dependency map and asserted a release event that the records do not establish.",
        findings=[], uncertainties=[], critical_weaknesses=["Unsupported claim that the parcel was released."],
        missed_alternatives=[],
        required_revisions=["Run a systems analysis to map dispatch, seal inspection, release, and the hold path. "
                            "Distinguish the documented dependency from a parcel-level release event."],
        audit_status="revise",
    )
    prior = Epistemic(answer="The records establish a release prerequisite and a hold path.", findings=[],
                      uncertainties=["No parcel-level release event is supplied."], missing_sources=["Parcel release record"],
                      contested_claims=["A particular parcel was released."])
    snapshot = {"previous_draft": draft.model_dump(), "previous_audit": audit.model_dump(), "epistemic": prior.model_dump()}
    profile = adaptive.classify(task)
    policy = adaptive.resolve(task, profile)
    start = time.monotonic()
    offset = len(wire_rows(diagnostics))
    engine = Engine(connection["AETHYROS_SERVER_URL"], connection["AETHYROS_SERVER_PASSWORD"], connection["AETHYROS_WORKSPACE"])
    attempted = []
    events = []

    def note(kind, detail):
        if kind.startswith(("plan.proposal_", "node.")):
            events.append({"kind": kind, "detail": detail})

    async def generate(schema, instruction, findings=None, *, node, repair=True):
        if len(attempted) >= task.max_dispatches:
            raise RuntimeError("live revision probe exhausted its call budget")
        attempted.append(node)
        return await engine.generate(task, schema, instruction, lambda *_: None, findings)

    response = {}
    nodes = ()
    error = None
    try:
        async with asyncio.timeout(task.duration_seconds):
            await engine.check()
            nodes = await adaptive.propose_revision(task, profile, policy, {"epistemic"}, task.max_dispatches,
                                                    snapshot, generate, note)
            if not adaptive.violations(nodes, task, profile, policy, previous={"epistemic"}, remaining=task.max_dispatches - 1):
                response, _ = await adaptive.run_graph(nodes, task, policy, generate, note, lambda *_: None, snapshot)
    except ProviderFailure as failure:
        error = str(failure)
    except httpx.HTTPStatusError as failure:
        error = f"engine_http_{failure.response.status_code}"
    except httpx.TransportError:
        error = "engine_transport"
    except (TimeoutError, InvalidOutput) as failure:
        error = type(failure).__name__
    finally:
        await engine.close()
    wire = wire_summary(wire_rows(diagnostics)[offset:])
    revised = response.get("synthesis")
    review = response.get("critic")
    accepted = next((e["detail"] for e in events if e["kind"] == "plan.proposal_accepted"), None)
    return {
        "case": "revision",
        "input_boundary": "seeded first draft and audit; live planner and revision graph",
        "duration_ms": round((time.monotonic() - start) * 1000),
        "checks": {
            "planner_selected_eligible_operation": bool(accepted and accepted["selected"] == ["systems"]),
            "completed_revision_and_fresh_review": attempted == ["metareasoning", "systems", "synthesis", "critic"]
            and bool(review and not review.required_revisions and not review.critical_weaknesses and review.audit_status != "revise"),
            "record_references_present": bool(revised and not adaptive.release_issues(profile, revised, has_records=True)),
            "bounded_live_dispatches": len(wire) == 4 and all(
                row["model"] == model and row["origin"] == "https://opencode.ai" and row["status"] == 200 for row in wire
            ),
        },
        "events": events, "error": error, "upstream": wire,
        "answer": revised.model_dump() if revised else None,
        "review": review.model_dump() if review else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("connection", type=Path)
    parser.add_argument("diagnostics", type=Path)
    parser.add_argument("model")
    parser.add_argument("report", type=Path)
    parser.add_argument("--case", choices=(*(case["name"] for case in CASES), "cancel", "revision"))
    parser.add_argument("--verifier", help="second free model for the verified case")
    args = parser.parse_args()
    if args.case == "verified_conflict" and not args.verifier:
        parser.error("verified_conflict requires --verifier")
    connection = json.loads(args.connection.read_text())
    output = {"provider": "opencode", "model": args.model, "cases": []}
    args.report.mkdir(parents=True, exist_ok=True)
    file = args.report / (f"phase3-live-{args.case.replace('_', '-')}.json" if args.case else "phase3-live.json")
    if args.case == "revision":
        row = asyncio.run(live_revision(connection, args.diagnostics, args.model))
        output["cases"].append(row)
        (args.report / "phase3-live-revision.json").write_text(json.dumps(output, indent=2, ensure_ascii=False) + "\n")
        print(json.dumps({key: row[key] for key in ("case", "checks", "duration_ms", "error")}), flush=True)
        return int(not passed(row["checks"]))
    with httpx.Client(base_url=connection["AETHYROS_URL"], trust_env=False,
                      headers={"Authorization": "Bearer " + connection["AETHYROS_TOKEN"]}) as api:
        if args.case == "cancel":
            row = live_cancel(api, args.diagnostics, args.model)
            output["cases"].append(row)
            (args.report / "phase3-live-cancel.json").write_text(json.dumps(output, indent=2) + "\n")
            print(json.dumps(row), flush=True)
            return int(not passed(row["checks"]))
        cases = tuple(case for case in CASES if case["name"] == args.case or (args.case is None and not case.get("verify")))
        for case in cases:
            row = run(api, args.diagnostics, args.model, case, args.verifier)
            output["cases"].append(row)
            file.write_text(json.dumps(output, indent=2, ensure_ascii=False) + "\n")
            print(json.dumps({key: row[key] for key in ("case", "status", "checks", "duration_ms")}), flush=True)
            if row["stop"].get("error_type") in {"provider_quota", "provider_auth", "ProviderModelNotFoundError"}:
                break
    return int(len(output["cases"]) != len(cases) or not all(passed(row["checks"]) for row in output["cases"]))


if __name__ == "__main__":
    raise SystemExit(main())
