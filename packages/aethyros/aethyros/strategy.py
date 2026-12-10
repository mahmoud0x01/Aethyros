"""Cognitive Strategy Profile (Phase 5.1.01): what an execution chose, why, what each step cost and how it ended.

The profile is derived from the task row and its persisted events, so it needs no model call and no extra storage.
Expected contribution comes from versioned priors declared here before any run. Observed signals are proxies and are
labeled as such. Whether an operation actually changed the result is only measured by paired evaluation runs with and
without it; the profile never infers that from a single execution."""
from . import usage as usage_shape

PROFILE_VERSION = "strategy-profile-v1"
PRIORS_VERSION = "operation-priors-v1"
# Declared expectations, not fitted to results. Targets name classifier task types or profile flags.
PRIORS = {
    "epistemic": {"targets": ["conflicting_records", "higher_complexity"],
                  "expected_effect": "surfaces missing and contested evidence so the answer keeps its uncertainty"},
    "flexibility": {"targets": ["conflicting_records", "comparison"],
                    "expected_effect": "weighs alternative readings of disagreeing records before one is chosen"},
    "causal": {"targets": ["causal_investigation"],
               "expected_effect": "separates causes the records support from plausible but unsupported ones"},
    "systems": {"targets": ["diagnostic", "technical_review"],
                "expected_effect": "maps components and dependencies that bear on the failure"},
    "metacognition": {"targets": ["higher_complexity"],
                      "expected_effect": "audits the objective and records for gaps before drafting"},
    "pattern": {"targets": ["deep"], "expected_effect": "finds regularities and anomalies across several records"},
    "abstraction": {"targets": [], "expected_effect": "states the general principle behind specific records"},
    "metareasoning": {"targets": ["revision"], "expected_effect": "picks one follow-up operation that could fix a review finding"},
    "critic": {"targets": ["material"], "expected_effect": "catches unsupported claims and omissions in the draft before release"},
    "verifier": {"targets": ["elevated", "higher_complexity"],
                 "expected_effect": "a second model checks each record-backed claim against only its cited records"},
}
# Explicit strategies run without node labels; their contract names identify the step.
CONTRACT_STEPS = {"Answer": "synthesis", "Audit": "critic", "Verification": "verifier", "Plan": "metareasoning"}
# The single step of an explicit strategy when a dispatch never reached the model and so has no contract.
EXPLICIT_STEP = {"direct": "synthesis"}


def profile(task, events):
    """The strategy profile of one task: `task` is the stored row (input, status, result), `events` its ordered trace."""
    first = {}
    for event in events:
        first.setdefault(event["kind"], event["detail"])
    request = task["input"]
    classified = first.get("CLASSIFYING") or {}
    adaptive = request.get("strategy") == "adaptive"
    characteristics = classified.get("profile") if adaptive else None
    plans = [e["detail"] for e in events if e["kind"] == "PLANNING" and "nodes" in e["detail"]]
    steps = _steps(events, request)
    # An operation can complete without a model call (numeric pattern), so completed operations count as selected.
    selected = sorted({step["step"] for step in steps.values()} | {n["name"] for p in plans for n in p["nodes"]}
                      | {e["detail"]["name"] for e in events if e["kind"] == "operation.completed"})
    flags = _flags(characteristics, classified, len(plans)) if adaptive else set()
    return {
        "version": PROFILE_VERSION,
        "task_id": task["id"],
        "strategy": request.get("strategy"),
        "mode": classified.get("mode") if adaptive else None,
        "task_characteristics": characteristics,
        "selected": selected,
        "skipped": plans[0].get("skipped_operations", []) if plans else [],
        "rationale": _rationale(request, characteristics, classified, events),
        "expected": {"priors": PRIORS_VERSION,
                     "steps": {name: {**PRIORS[name], "applies": bool(flags & set(PRIORS[name]["targets"]))}
                               for name in selected if name in PRIORS}},
        "cost": {"steps": sorted(steps.values(), key=lambda s: (s["iteration"] or 0, s["first_call"])),
                 "calls": sum(s["calls"] for s in steps.values()),
                 "input_tokens": sum(s["input_tokens"] for s in steps.values()),
                 "output_tokens": sum(s["output_tokens"] for s in steps.values()),
                 "model_ms": sum(s["model_ms"] for s in steps.values()),
                 "reused": [e["detail"]["node"] for e in events if e["kind"] == "analysis.reused"]},
        "signals": _signals(task, events, len(plans)),
        "outcome": _outcome(task, events),
        "counterfactual_contribution": {"status": "not_measured",
                                        "note": "measured only by paired evaluation runs with and without each operation"},
    }


def _steps(events, request):
    """Calls, tokens, model time and settlement per step and iteration, one entry per reserved dispatch. A dispatch
    stopped before it reached the model (deadline) has no attempt but still counts, with its settled outcome."""
    settled = {e["detail"]["number"]: e["detail"] for e in events if e["kind"] == "dispatch.settled"}
    finished = {e["detail"]["number"]: e["detail"] for e in events if e["kind"] == "attempt.finished"}
    started = {e["detail"]["number"]: e["detail"] for e in events if e["kind"] == "attempt.started"}
    steps = {}
    for event in events:
        if event["kind"] != "dispatch.reserved":
            continue
        detail = {**event["detail"], **started.get(event["detail"]["number"], {})}
        name = detail.get("node") or _explicit_step(request, detail.get("contract"))
        key = (name, detail.get("iteration"))
        step = steps.setdefault(key, {"step": name, "iteration": detail.get("iteration"), "first_call": detail["number"],
                                      "calls": 0, "input_tokens": 0, "output_tokens": 0, "model_ms": 0, "outcomes": []})
        usage = (settled.get(detail["number"]) or {}).get("usage") or {}
        step["calls"] += 1
        step["input_tokens"] += usage_shape.tokens(usage, "input")
        step["output_tokens"] += usage_shape.tokens(usage, "output")
        step["model_ms"] += (finished.get(detail["number"]) or {}).get("duration_ms") or 0
        step["outcomes"].append((settled.get(detail["number"]) or {}).get("outcome"))
    return steps


def _explicit_step(request, contract):
    if request.get("strategy") == "operation" and contract != "Answer":
        return request["operation"]
    if contract:
        return CONTRACT_STEPS.get(contract, contract.lower())
    return EXPLICIT_STEP.get(request.get("strategy"), "unattributed")


def _flags(characteristics, policy, iterations):
    flags = {characteristics["task_type"]} if characteristics else set()
    if characteristics:
        flags |= {flag for flag, on in (
            ("conflicting_records", characteristics["conflicting_records"]),
            ("higher_complexity", characteristics["complexity"] == "higher"),
            ("elevated", characteristics["consequence"] == "elevated"),
            ("material", characteristics["consequence"] == "elevated" or characteristics["task_type"] == "causal_investigation"),
        ) if on}
    if policy.get("mode") == "deep":
        flags.add("deep")
    # Revision is a property of the run, not the task: a prior that targets it applies only when a revision happened.
    if iterations > 1:
        flags.add("revision")
    return flags


def _rationale(request, characteristics, policy, events):
    if request.get("strategy") != "adaptive":
        return {"selection": "explicit", "reason": f"the request asked for the {request.get('strategy')} strategy"}
    return {"selection": "policy", "classifier": characteristics["rationale"] if characteristics else None,
            "required_checks": policy.get("required_checks", []), "omitted_checks": policy.get("omitted_checks", []),
            "verifier": "planned" if policy.get("verify") else policy.get("verify_skipped") or "not configured",
            "proposals": [{"accepted": e["kind"] == "plan.proposal_accepted", **e["detail"]}
                          for e in events if e["kind"] in {"plan.proposal_accepted", "plan.proposal_rejected"}]}


def _signals(task, events, iterations):
    """Observable proxies for contribution. None of these shows that a step changed the answer."""
    final = {ref for finding in (task["result"] or {}).get("findings", []) for ref in finding["evidence_refs"]}
    operations = {}
    for event in events:
        if event["kind"] == "operation.completed":
            refs = {ref for finding in event["detail"]["result"].get("findings", []) for ref in finding["evidence_refs"]}
            operations[event["detail"]["name"]] = {"refs": len(refs), "refs_also_cited_in_answer": len(refs & final)}
    verdicts = [v["verdict"] for e in events if e["kind"] == "verifier.completed" for v in e["detail"]["verdicts"]]
    return {"label": "proxy",
            "operations": operations,
            "reviews": [e["detail"]["audit"]["audit_status"] for e in events if e["kind"] == "critic.completed"],
            "release_blocks": [e["detail"]["violations"] for e in events if e["kind"] == "release.blocked"],
            "revised": iterations > 1,
            "verifier_verdicts": {v: verdicts.count(v) for v in sorted(set(verdicts))},
            "limited_steps": [e["detail"]["node"] for e in events if e["kind"] == "node.limited"]}


def _outcome(task, events):
    status = task["status"]
    stop = next((e["detail"] for e in reversed(events) if e["kind"] == status), {})
    release = ("released" if status == "COMPLETED" else
               "withheld" if status == "BUDGET_EXCEEDED" else
               "asked" if status == "NEEDS_USER_INPUT" else
               "failed" if status in {"FAILED", "CANCELLED"} else "running")
    return {"status": status, "release": release, "reason": stop.get("reason") or stop.get("error_type"),
            "gates": [{k: e["detail"][k] for k in ("decision", "action", "reasons")} for e in events if e["kind"] == "gate.decided"]}
