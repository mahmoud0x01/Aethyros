"""Priority 2 · real-use observations, observe-only.

One record per terminal task: decision-time features, the pinned selection and policy version, the operations planned
and executed, verification results, cost (calls, tokens, latency, provider failures, retries) and how the task ended.
An independent outcome assessment is added later by a person or an outside scorer; the run's own gates and verifier
are recorded as such and are never treated as that assessment.

Minimized: no objective, record text, finding text or model output is stored. Lengths are bucketed. Each record
belongs to the task's principal, expires with the retention window and is deleted with its task.

Observe-only: nothing in the service reads these records to select a strategy or change a policy. A future learning
experiment exports them through the owner's route, under its own declaration."""
import math
import os
from datetime import datetime, timedelta, timezone

from psycopg.types.json import Jsonb

from . import usage as usage_shape

SCHEMA_VERSION = "observation-v1"
PROVIDER_OUTCOMES = {"error_unknown", "cancelled_unknown", "interrupted_unknown", "invalid_output"}
OUTCOMES = ("correct", "partially_correct", "incorrect", "not_assessable")


def enabled():
    return os.getenv("AETHYROS_OBSERVATIONS", "on").lower() not in {"off", "0", "false", "no"}


def retention_days():
    value = int(os.getenv("AETHYROS_OBSERVATION_RETENTION_DAYS", "90"))
    if not 1 <= value <= 3650:
        raise ValueError("AETHYROS_OBSERVATION_RETENTION_DAYS is 1-3650")
    return value


def bucket(n):
    """Lengths as powers of two, so the record keeps the scale of an input without its exact size."""
    return 0 if not n else 2 ** math.ceil(math.log2(n))


def _features(task_input, events):
    from . import adaptive, policy
    from .contracts import Task
    classified = next((e["detail"] for e in events if e["kind"] == "CLASSIFYING" and "profile" in e["detail"]), None)
    profile = (classified or {}).get("profile")
    if profile is None:
        try:
            body = {k: v for k, v in task_input.items() if k != "selection"}
            found = adaptive.classify(Task.model_validate(body))
            profile = {k: getattr(found, k) for k in ("task_type", "consequence", "needs_external_evidence", "conflicting_records")
                       if hasattr(found, k)}
        except Exception:
            profile = {}
    sources = task_input.get("sources") or []
    records = [s for s in sources if not s["id"].startswith("memory.")]
    task_type = profile.get("task_type")
    return {
        "version": policy.FEATURES_VERSION,
        "task_type": task_type,
        "cell": policy.cell(task_type, len(records)) if task_type else None,
        "consequence": profile.get("consequence"),
        "needs_external_evidence": profile.get("needs_external_evidence"),
        "conflicting_records": profile.get("conflicting_records"),
        "records": len(records),
        "memory_records": len(sources) - len(records),
        "record_chars_bucket": bucket(sum(len(s.get("text") or "") for s in records)),
        "objective_chars_bucket": bucket(len(task_input.get("objective") or "")),
        "has_verifier": bool(task_input.get("verifier")),
        "model": task_input.get("model"),
        "max_dispatches": task_input.get("max_dispatches"),
    }


def build(task, events, verdicts):
    inp = task["input"]
    selection = inp.get("selection") or {}
    reserved = [e["detail"] for e in events if e["kind"] == "dispatch.reserved"]
    settled = [e["detail"] for e in events if e["kind"] == "dispatch.settled"]
    finished = [e["detail"] for e in events if e["kind"] == "attempt.finished"]
    planned = [e["detail"] for e in events if e["kind"] == "PLANNING" and "nodes" in e["detail"]]
    gates = [e["detail"] for e in events if e["kind"] == "gate.decided"]
    terminal = next((e["detail"] for e in reversed(events) if e["kind"] == task["status"]), {})
    executed = {}
    for r in reserved:
        name = r.get("node") or ("operation" if inp.get("operation") else "direct")
        executed[name] = executed.get(name, 0) + 1
    usages = [usage_shape.normalize(s.get("usage")) for s in settled]
    known = [u for u in usages if u]
    verifier = next((e["detail"] for e in reversed(events) if e["kind"] == "verifier.completed"), None)
    findings = (task["result"] or {}).get("findings", [])
    return {
        "features": _features(inp, events),
        "selection": {"requested": "auto" if selection else inp.get("strategy"), "strategy": inp.get("strategy"),
                      "mode": (inp.get("execution") or {}).get("mode"), "policy": selection.get("policy"),
                      "config_sha256": selection.get("config_sha256"), "cell": selection.get("cell"),
                      "chosen": selection.get("strategy"), "scope": selection.get("scope"),
                      "adaptive_policy": next((e["detail"].get("policy") for e in events if e["kind"] == "CLASSIFYING"), None)},
        "operations": {"planned": [[n.get("name") for n in p["nodes"]] for p in planned],
                       "executed_calls": executed,
                       "skipped": sorted({e["detail"].get("node") for e in events if e["kind"] == "node.skipped"} - {None}),
                       "reused": sum(e["kind"] == "analysis.reused" for e in events)},
        "verification": {"verdicts": {v: sum(1 for x in verdicts if x == v) for v in sorted(set(verdicts))},
                         "unchecked_claims": len((verifier or {}).get("unchecked_claims", [])),
                         "missed_disagreements": (verifier or {}).get("missed_disagreements"),
                         "findings_by_status": {s: sum(f["status"] == s for f in findings) for s in sorted({f["status"] for f in findings})},
                         "evidence_backed_findings": sum(bool(f.get("evidence_refs")) for f in findings),
                         "release_blocked": sum(e["kind"] == "release.blocked" for e in events)},
        "cost": {"calls": len(settled),
                 "outcomes": {o: sum(s["outcome"] == o for s in settled) for o in sorted({s["outcome"] for s in settled})},
                 "provider_failures": sum(s["outcome"] in PROVIDER_OUTCOMES for s in settled),
                 "retries": sum(e["kind"] == "dispatch.retry_scheduled" for e in events),
                 "repairs": sum(bool(r.get("repair")) for r in reserved),
                 "calls_without_usage": len(settled) - len(known),
                 "input_tokens": sum(u["input"] or 0 for u in known) if known else None,
                 "output_tokens": sum(u["output"] or 0 for u in known) if known else None,
                 "reasoning_tokens": sum(u["reasoning"] or 0 for u in known) if known else None,
                 "model_ms": sum(f.get("duration_ms") or 0 for f in finished),
                 "latency_ms": round((task["updated_at"] - task["created_at"]).total_seconds() * 1000),
                 "billed_cost": None},
        "completion": {"status": task["status"], "reason": terminal.get("reason"), "error_type": terminal.get("error_type"),
                       "iterations": terminal.get("iterations"), "uncertainties": len((task["result"] or {}).get("uncertainties", [])),
                       "release_decision": gates[-1]["decision"] if gates else None,
                       "gate_decisions": [g.get("decision") for g in gates]},
    }


def record(db, task_id):
    """In the terminal transaction (idempotent). Returns the record, or None when observations are off."""
    if not enabled():
        return None
    task = db.execute("SELECT id, principal, status, input, result, created_at, updated_at FROM aethyros_tasks WHERE id=%s",
                      (task_id,)).fetchone()
    if task is None:
        return None
    events = db.execute("SELECT kind, detail FROM aethyros_events WHERE task_id=%s ORDER BY seq", (task_id,)).fetchall()
    verdicts = [r["verdict"] for r in db.execute("SELECT verdict FROM aethyros_claim_verifications WHERE task_id=%s", (task_id,))]
    body = build(task, events, verdicts)
    selection = body["selection"]
    db.execute("""INSERT INTO aethyros_observations(task_id, principal, schema_version, scope, policy_key, features, selection,
                                                 operations, verification, cost, completion, expires_at)
                  VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(task_id) DO NOTHING""",
               (task_id, task["principal"], SCHEMA_VERSION, selection["scope"], selection["policy"],
                *(Jsonb(body[k]) for k in ("features", "selection", "operations", "verification", "cost", "completion")),
                datetime.now(timezone.utc) + timedelta(days=retention_days())))
    return body


def expire(db):
    return db.execute("DELETE FROM aethyros_observations WHERE expires_at < now()").rowcount


COLUMNS = "task_id, principal, schema_version, scope, policy_key, features, selection, operations, verification, cost, completion, recorded_at, expires_at"


def _assessed(db, rows):
    ids = [r["task_id"] for r in rows]
    latest = {}
    if ids:
        for a in db.execute("""SELECT DISTINCT ON (task_id) task_id, assessor, method, outcome, unsupported_claims, at
                               FROM aethyros_observation_assessments WHERE task_id = ANY(%s) ORDER BY task_id, id DESC""", (ids,)):
            latest[a["task_id"]] = a
    return [{**r, "assessment": latest.get(r["task_id"])} for r in rows]


def listing(db, principal, *, everyone=False, limit=100, after=None):
    """A principal sees its own records; the owner's export (everyone=True) sees all."""
    expire(db)
    clauses, args = [], []
    if not everyone:
        clauses.append("principal=%s")
        args.append(principal)
    if after:
        clauses.append("recorded_at > %s")
        args.append(after)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = db.execute(f"SELECT {COLUMNS} FROM aethyros_observations {where} ORDER BY recorded_at LIMIT %s", (*args, limit)).fetchall()
    return _assessed(db, rows)


def assess(db, principal, task_id, assessor, method, outcome, unsupported_claims=None, note=""):
    """An independent assessment of one task's outcome. Only the task's principal (or the owner) may assess it."""
    if outcome not in OUTCOMES:
        raise ValueError(f"outcome is one of {', '.join(OUTCOMES)}")
    row = db.execute("SELECT principal FROM aethyros_observations WHERE task_id=%s", (task_id,)).fetchone()
    if row is None or (principal != "local" and row["principal"] != principal):
        return None
    return db.execute("""INSERT INTO aethyros_observation_assessments(task_id, assessor, method, outcome, unsupported_claims, note)
                         VALUES(%s,%s,%s,%s,%s,%s) RETURNING id, task_id, assessor, method, outcome, unsupported_claims, at""",
                      (task_id, f"{assessor} [{principal}]", method, outcome, unsupported_claims, note[:500])).fetchone()


def sufficiency(db):
    """Counts a learning experiment needs before any fit: per cell and strategy, records and independently assessed
    records. Read by people deciding whether to declare an experiment; never by the selector."""
    expire(db)
    rows = db.execute("""SELECT o.features->>'cell' AS cell, o.selection->>'strategy' AS strategy,
                                count(*) AS observed, count(a.task_id) AS assessed
                         FROM aethyros_observations o
                         LEFT JOIN (SELECT DISTINCT task_id FROM aethyros_observation_assessments
                                    WHERE outcome <> 'not_assessable') a ON a.task_id = o.task_id
                         GROUP BY 1, 2 ORDER BY 1, 2""").fetchall()
    return {"by_cell_and_strategy": rows,
            "total": sum(r["observed"] for r in rows), "assessed": sum(r["assessed"] for r in rows)}
