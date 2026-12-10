"""Priority 3 · the service computes policy evaluations itself, from immutable inputs named by hash.

The owner stores each input (dataset items, declaration, rubric patch, run records) once; it is kept under the SHA-256
of its exact bytes and can never change. An evaluation names its inputs by hash. The service then:
- re-hashes every input it reads;
- checks the inputs against the declaration (dataset hash, training runs in order, holdout manifest, scorer, cap,
  strategy space) and the declared baseline against the policy actually in force;
- refuses, without changing the policy, when any planned holdout run is missing or the training set is empty;
- applies the declared guardrails with the service's own code to the policy's own stored mapping;
- stores the report with the hashes of its inputs, of the code that computed it and of the report itself, in an
  append-only table. The policy's evaluation is written once (004.sql), so it cannot be replaced after approval.

The computation is deterministic: the same inputs give the same report and the same report hash."""
import hashlib
import json
import random
from pathlib import Path

from psycopg.types.json import Jsonb

from . import evaluation, policy

KINDS = ("items", "declaration", "rubric_patch", "runs")
MAX_INPUT = 32 * 1024 * 1024
CODE_FILES = ("policy.py", "evaluation.py", "recompute.py", "adaptive.py")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()


def code_sha256():
    """The code that computes a report: a different scorer or guardrail implementation gives a different hash."""
    here = Path(__file__).parent
    return sha(b"".join(name.encode() + b"\0" + (here / name).read_bytes() for name in CODE_FILES))


def _shape(kind, body):
    if kind == "items":
        try:
            problems = evaluation.validate(body) if isinstance(body, dict) else ["not an object"]
        except (KeyError, TypeError, AttributeError) as error:
            problems = [f"malformed ({type(error).__name__})"]
        if problems:
            raise ValueError("the items document does not validate: " + "; ".join(problems[:3]))
    if not isinstance(body, dict):
        raise ValueError("an evaluation input is a JSON object")
    if kind == "declaration" and not {"datasets", "setup", "active_policy", "guardrails", "decision"} <= set(body):
        raise ValueError("a declaration names datasets, setup, active_policy, guardrails and decision")
    if kind == "rubric_patch" and not isinstance(body.get("rubric_patches"), dict):
        raise ValueError("a rubric patch has rubric_patches")
    if kind == "runs" and not (isinstance(body.get("manifest"), dict) and isinstance(body.get("runs"), list)):
        raise ValueError("a runs document has a manifest and runs")


def store_input(db, actor, kind, raw):
    if kind not in KINDS:
        raise ValueError(f"kind is one of {', '.join(KINDS)}")
    if len(raw) > MAX_INPUT:
        raise ValueError("an evaluation input is at most 32 MiB")
    try:
        body = json.loads(raw)
    except ValueError:
        raise ValueError("an evaluation input is a JSON document") from None
    _shape(kind, body)
    digest = sha(raw)
    existing = db.execute("SELECT kind FROM aethyros_eval_inputs WHERE sha256=%s", (digest,)).fetchone()
    if existing and existing["kind"] != kind:
        raise ValueError(f"this document is already stored as {existing['kind']}")
    if not existing:
        db.execute("INSERT INTO aethyros_eval_inputs(sha256, kind, body, size, uploaded_by) VALUES(%s,%s,%s,%s,%s)",
                   (digest, kind, raw, len(raw), actor))
    return {"sha256": digest, "kind": kind, "size": len(raw), "stored": not existing}


def load(db, digest, kind):
    row = db.execute("SELECT kind, body FROM aethyros_eval_inputs WHERE sha256=%s", (digest,)).fetchone()
    if row is None or row["kind"] != kind:
        raise LookupError(f"no stored {kind} input {digest}")
    raw = bytes(row["body"])
    if sha(raw) != digest:
        raise RuntimeError(f"stored input {digest} no longer matches its hash")
    return json.loads(raw)


def paired(rows, candidate, active, resamples=2000, seed=13):
    """Candidate-minus-active differences on the same items, with 95% bootstrap intervals, overall and per group, tier
    and cell (reporting only; no decision rests on it). Same method as qa/policy_learn.py."""
    by_item = {}
    for row in rows:
        by_item.setdefault(row["item"], {})[row["strategy"]] = row
    pairs = []
    for item, runs in sorted(by_item.items()):
        cell_name = next(iter(runs.values()))["cell"]
        c, a = runs[policy.choose(candidate, cell_name)], runs[policy.choose(active, cell_name)]

        def tokens(r):
            return (r["input_tokens"] or 0) + (r["output_tokens"] or 0) if r["input_tokens"] is not None else None
        pairs.append({"item": item, "group": c["group"], "tier": c["tier"], "cell": c["cell"],
                      "candidate_strategy": c["strategy"], "active_strategy": a["strategy"],
                      "correct": int(c["correct"]) - int(a["correct"]), "reward": round(c["reward"] - a["reward"], 4),
                      "calls": c["model_calls"] - a["model_calls"],
                      "tokens": (tokens(c) - tokens(a)) if tokens(c) is not None and tokens(a) is not None else None,
                      "latency_ms": c["latency_ms"] - a["latency_ms"]})

    def summary(subset):
        out = {"items": len(subset)}
        for metric in ("correct", "reward", "calls", "tokens", "latency_ms"):
            values = [p[metric] for p in subset if p[metric] is not None]
            if not values:
                out[metric] = None
                continue
            rng = random.Random(seed)
            means = sorted(sum(rng.choice(values) for _ in values) / len(values) for _ in range(resamples))
            out[metric] = {"mean_difference": round(sum(values) / len(values), 4), "n": len(values),
                           "interval_95": [round(means[int(.025 * resamples)], 4), round(means[int(.975 * resamples) - 1], 4)]}
        return out

    result = {"overall": summary(pairs), "per_item": pairs}
    for key in ("group", "tier", "cell"):
        result[f"by_{key}"] = {value: summary([p for p in pairs if p[key] == value]) for value in sorted({p[key] for p in pairs})}
    return result


class Refused(Exception):
    """The inputs cannot support an evaluation; the policy is left unchanged."""


def compute(db, key, refs):
    """The report for policy `key` from the inputs named in refs. Raises Refused when the inputs do not support it."""
    row = policy.get(db, key)
    if row is None:
        return None
    if row["state"] != "DRAFT":
        raise PermissionError(f"evaluation needs state DRAFT; the policy is {row['state']}")
    if row["config_sha256"] != sha(json.dumps(row["config"], sort_keys=True).encode()):
        raise Refused("the stored policy configuration does not match its hash")
    try:
        decl = load(db, refs["declaration"], "declaration")
        data = load(db, refs["items"], "items")
        training_refs = list(refs["training_runs"])
        training_docs = [load(db, d, "runs") for d in training_refs]
        holdout_doc = load(db, refs["holdout_runs"], "runs")
        patch = load(db, refs["rubric_patch"], "rubric_patch") if refs.get("rubric_patch") else None
    except (LookupError, KeyError, TypeError) as error:
        raise Refused(str(error)) from None
    setup = decl["setup"]
    # The declaration fixes the dataset, the training runs, the scorer and the holdout's conditions.
    if refs["items"] != decl["datasets"]["holdout"]["dataset_sha256"]:
        raise Refused("the items document is not the declared dataset")
    declared_training = [entry["sha256"] for entry in decl["datasets"]["training"]["runs"]]
    if training_refs != declared_training:
        raise Refused("the training runs are not the declared ones, in the declared order")
    if setup.get("scorer") != evaluation.SCORER_V3:
        raise Refused(f"the declared scorer {setup.get('scorer')!r} is not the one this service computes with")
    manifest = holdout_doc["manifest"]
    if manifest.get("dataset_sha256") != refs["items"] or manifest.get("stopped_early") \
            or manifest.get("arms") != setup["strategy_space"] or manifest.get("max_dispatches") != setup["cap"] \
            or manifest.get("decision_file_sha256") != refs["declaration"]:
        raise Refused("the holdout runs do not match the declaration (dataset, completeness, arms, cap or declaration)")
    if setup["strategy_space"] != list(policy.STRATEGIES):
        raise Refused("the declared strategy space is not the service's")
    # The baseline the declaration compares against must be the policy actually in force.
    in_force = policy.active(db, "default")
    in_force_mapping = in_force["config"]["mapping"] if in_force else {"*": policy.DEFAULT}
    if decl["active_policy"]["mapping"] != in_force_mapping:
        raise Refused("the declared baseline is not the policy in force in the default scope")
    holdout_ids = {i["id"] for i in data["items"] if i["split"] == "holdout"}
    if patch is not None:
        patches = patch["rubric_patches"]
        if not set(patches) <= holdout_ids:
            raise Refused("a rubric patch may change holdout items only")
        for item in data["items"]:
            if item["id"] in patches:
                item["rubric"].update({k: v for k, v in patches[item["id"]].items() if k != "why"})
    training = policy.dataset(data, [(f"training-{n}", d, doc) for n, (d, doc) in enumerate(zip(training_refs, training_docs))],
                              split="dev", exclude_items=holdout_ids)
    holdout = policy.dataset(data, [("holdout", refs["holdout_runs"], holdout_doc)], split="holdout")
    # Completeness: every planned holdout run must be present, and the regression set must not be empty.
    planned = {(i, s) for i in holdout_ids for s in setup["strategy_space"]}
    present = {(r["item"], r["strategy"]) for r in holdout["rows"]}
    missing = sorted(planned - present)
    if missing:
        raise Refused(f"{len(missing)} planned holdout runs are missing (first: {missing[0][0]} / {missing[0][1]})")
    if not training["rows"]:
        raise Refused("the training and regression set is empty")
    candidate = row["config"]["mapping"]
    active = decl["active_policy"]["mapping"]
    report = policy.evaluate(candidate, active, holdout, training, training, decl)
    report["paired_against_active"] = paired(holdout["rows"], candidate, active)
    report["inputs"] = {"declaration_sha256": refs["declaration"], "items_sha256": refs["items"],
                        "rubric_patch_sha256": refs.get("rubric_patch"), "training_runs_sha256": training_refs,
                        "holdout_runs_sha256": refs["holdout_runs"], "training_dataset_sha256": training["sha256"],
                        "holdout_dataset_sha256": holdout["sha256"], "policy_config_sha256": row["config_sha256"],
                        "scorer": evaluation.SCORER_V3, "code_sha256": code_sha256()}
    report["completeness"] = {"planned_holdout_runs": len(planned), "present": len(planned & present),
                              "provider_drops": sum(r["provider_drop"] for r in holdout["rows"]),
                              "training_rows": len(training["rows"]), "excluded": {"training": training["excluded"],
                                                                                    "holdout": holdout["excluded"]}}
    report["computed_by"] = "server"
    return report


def evaluate(db, key, actor, refs):
    """Compute, store and record. A refusal is audited and leaves the policy as it was."""
    try:
        report = compute(db, key, refs)
    except Refused as error:
        if policy.get(db, key) is not None:
            policy._audit(db, key, "evaluation_refused", actor, None, None, detail={"reason": str(error), "inputs": refs})
        raise
    if report is None:
        return None
    digest = sha(canonical(report))
    stored = db.execute("""INSERT INTO aethyros_evaluations(policy_key, inputs, report, report_sha256, code_sha256, computed_by)
                           VALUES(%s,%s,%s,%s,%s,'server') RETURNING id""",
                        (key, Jsonb(report["inputs"]), Jsonb(report), digest, report["inputs"]["code_sha256"])).fetchone()
    return policy.record_evaluation(db, key, actor, {**report, "evaluation_id": stored["id"], "report_sha256": digest})


def verified(db, key, recorded):
    """True when a policy's recorded evaluation is a stored server computation for this policy, unchanged."""
    if not recorded or recorded.get("computed_by") != "server" or "evaluation_id" not in recorded:
        return False
    row = db.execute("SELECT policy_key, report, report_sha256 FROM aethyros_evaluations WHERE id=%s",
                     (recorded["evaluation_id"],)).fetchone()
    body = {k: v for k, v in recorded.items() if k not in ("evaluation_id", "report_sha256")}
    return bool(row) and row["policy_key"] == key and row["report_sha256"] == recorded["report_sha256"] \
        and sha(canonical(row["report"])) == row["report_sha256"] and sha(canonical(body)) == row["report_sha256"]
