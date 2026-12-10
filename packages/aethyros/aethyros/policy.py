"""Phase 7 · learn which strategy to choose, and govern the choice.

Learning (offline, deterministic):
- dataset(): evaluated episodes joined to the strategy that ran, with decision-time features only (7.01);
- fit(): the declared conservative selector, per cell, against the deterministic default (7.02, 7.03);
- evaluate(): candidate against the active policy on the same cases, with the declared guardrails (7.05).

Governance (PostgreSQL, 003.sql):
- a versioned registry DRAFT -> EVALUATING -> APPROVED -> ACTIVE, with REJECTED and RETIRED (7.04);
- an owner-only, explicit activation, with a permanent audit record (7.06);
- a transactional, idempotent rollback; in-flight and past tasks keep the version pinned at admission (7.07).

What a policy may change: which strategy a task with strategy "auto" runs. Nothing else."""
import hashlib
import json
import math
import random
from datetime import datetime, timezone

from psycopg.types.json import Jsonb

from . import adaptive, evaluation

STRATEGIES = ("direct", "adaptive", "adaptive-deep", "adaptive-reserve")
DEFAULT = "direct"
STATES = ("DRAFT", "EVALUATING", "APPROVED", "ACTIVE", "REJECTED", "RETIRED")
FEATURES_VERSION = "cell-v1"
# Every cell a task can fall into: every task type classify() can return, times few/many records. Changes through
# the '*' default are counted against this finite set, so no cell changes unseen.
TASK_TYPES = tuple(name for name, _ in adaptive.INTENTS) + ("other", "unknown")
ALL_CELLS = tuple(f"{t}/{size}" for t in TASK_TYPES for size in ("few", "many"))
# One lock for every change of an active pointer, so activations, rollbacks and retirements never interleave.
REGISTRY_LOCK = 42518030


# ---- decision-time features ------------------------------------------------------------------------------------

def cell(task_type, records):
    return f"{task_type}/{'few' if records <= 3 else 'many'}"


def task_cell(task):
    """The cell of a task request, from the request alone, before any model call."""
    return cell(adaptive.classify(task).task_type, len(task.sources))


def item_cell(item):
    from .contracts import Task
    body = evaluation.request(item, {"providerID": "p", "modelID": "m"}, "direct", 4, 180)
    return task_cell(Task.model_validate_json(json.dumps(body)))


# ---- 7.01 learning dataset -----------------------------------------------------------------------------------

def reward(score):
    """Declared in eval/policy-learning-v1.json: correct (1/0) minus 0.05 for each call after the first."""
    return (1.0 if score["correct"] else 0.0) - 0.05 * max(0, score["model_calls"] - 1)


def dataset(data, sources, *, split="dev", exclude_items=frozenset()):
    """Rows of evaluated episodes: one per stored run of a strategy in the space, on an item of the given split.
    sources: [(label, sha256, stored runs document)]. Excludes fixture-model runs, runs excluded for provider allowance,
    memory arms and any item in exclude_items. Every feature is computed from the request alone."""
    by_id = {item["id"]: item for item in data["items"]}
    rows, excluded = [], {"fixture": 0, "provider_allowance": 0, "not_in_space": 0, "other_split": 0, "excluded_item": 0}
    for label, digest, stored in sources:
        manifest = stored["manifest"]
        for run in stored["runs"]:
            item = by_id.get(run["item"])
            if manifest["model"]["providerID"] == "halo-fixture":
                excluded["fixture"] += 1
            elif run.get("excluded"):
                excluded["provider_allowance"] += 1
            elif run["arm"] not in STRATEGIES:
                excluded["not_in_space"] += 1
            elif item is None or item["split"] != split:
                excluded["other_split"] += 1
            elif run["item"] in exclude_items:
                excluded["excluded_item"] += 1
            else:
                score = evaluation.score(item, run, evaluation.SCORER_V3)
                rows.append({"item": run["item"], "rep": run.get("rep", 0), "strategy": run["arm"], "cell": item_cell(item),
                             "correct": score["correct"], "model_calls": score["model_calls"],
                             "unsupported_claims": score["unsupported_claims"], "status": run["status"],
                             "provider_drop": run["status"] != "COMPLETED" and run.get("error_type") in evaluation.PROVIDER_ERRORS,
                             "error_type": run.get("error_type"), "group": item["group"], "tier": item.get("tier"),
                             "input_tokens": run.get("input_tokens"), "output_tokens": run.get("output_tokens"),
                             "latency_ms": run["latency_ms"], "reward": round(reward(score), 4),
                             "policy_version": (run.get("strategy_profile") or {}).get("policy") or manifest.get("policy"),
                             "task_id": run.get("task_id"), "source": label, "source_sha256": digest})
    body = json.dumps(rows, sort_keys=True)
    return {"version": FEATURES_VERSION, "rows": rows, "excluded": excluded, "sha256": hashlib.sha256(body.encode()).hexdigest(),
            "sources": [{"label": label, "sha256": digest} for label, digest, _ in sources]}


def _by_item(rows, strategy, cell_name=None, *, drop_provider=False):
    """Mean reward per item for one strategy (repetitions averaged)."""
    values = {}
    for row in rows:
        if row["strategy"] == strategy and (cell_name is None or row["cell"] == cell_name) \
                and not (drop_provider and row["provider_drop"]):
            values.setdefault(row["item"], []).append(row["reward"])
    return {item: sum(v) / len(v) for item, v in values.items()}


def _lower_bound(diffs, level=0.90, resamples=2000, seed=7):
    rng = random.Random(seed)
    # Rounded so float noise (0.05 steps that do not cancel exactly) cannot decide the sign.
    means = sorted(round(sum(rng.choice(diffs) for _ in diffs) / len(diffs), 9) for _ in range(resamples))
    return means[int(round((1 - level) * resamples))]


# ---- 7.02/7.03 the declared selector ------------------------------------------------------------------------------

def fit(training, decl):
    """Candidate mapping per cell, with the evidence behind each choice and its difference from the default."""
    rules = decl["eligibility"]
    cells = sorted({row["cell"] for row in training["rows"]})
    mapping, evidence = {}, {}
    for name in cells:
        base = _by_item(training["rows"], DEFAULT, name)
        per = {s: _by_item(training["rows"], s, name) for s in STRATEGIES}
        items = set(base)
        paired = all(set(per[s]) == items for s in STRATEGIES)
        eligible = len(items) >= rules["min_items_per_cell"] and paired
        row = {"items": len(items), "paired": paired, "eligible": eligible,
               "mean_reward": {s: round(sum(per[s].values()) / len(per[s]), 4) if per[s] else None for s in STRATEGIES},
               "alternatives": {}}
        choice = DEFAULT
        if eligible:
            for s in STRATEGIES:
                if s == DEFAULT:
                    continue
                diffs = [round(per[s][i] - base[i], 9) for i in sorted(items)]
                mean = round(sum(diffs) / len(diffs), 9)
                row["alternatives"][s] = {"mean_difference": round(mean, 4), "lower_bound_90": round(_lower_bound(diffs), 4)}
            # As declared: the alternative with the highest mean, switched to only if its own mean and its own
            # lower bound are above zero.
            best = max(row["alternatives"], key=lambda s: (row["alternatives"][s]["mean_difference"], -STRATEGIES.index(s)))
            if row["alternatives"][best]["mean_difference"] > 0 and row["alternatives"][best]["lower_bound_90"] > 1e-9:
                choice = best
            row["argmax"] = best
        row["choice"] = choice
        row["reason"] = ("too few items or unpaired: deterministic default" if not eligible else
                         "an alternative is better with a 90% lower bound above zero" if choice != DEFAULT else
                         "no alternative beats the default with a lower bound above zero")
        mapping[name] = choice
        evidence[name] = row
    # Cells never seen in training keep the default through the wildcard.
    candidate = {"*": DEFAULT, **{k: v for k, v in mapping.items() if v != DEFAULT}}
    return {"mapping": candidate, "evidence": evidence, "training_dataset_sha256": training["sha256"],
            "changes_from_active": diff(decl["active_policy"]["mapping"], candidate, cells)}


def choose(mapping, cell_name):
    return mapping.get(cell_name, mapping.get("*", DEFAULT))


def diff(active, candidate, cells=()):
    """Every cell whose strategy differs: the full cell set, plus any cell either mapping names."""
    every = set(ALL_CELLS) | set(cells) | {k for k in (*candidate, *active) if k != "*"}
    return [{"cell": c, "active": choose(active, c), "candidate": choose(candidate, c)}
            for c in sorted(every) if choose(active, c) != choose(candidate, c)]


# ---- 7.05 evaluation with guardrails ------------------------------------------------------------------------------

def wilson(k, n, z=1.96):
    if n == 0:
        return None
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return [round(centre - half, 4), round(centre + half, 4)]


def policy_value(rows, mapping, *, drop_provider=False):
    """Exact value of a mapping on full-information rows: each item scored with the runs of the strategy the mapping
    picks for its cell. Returns per-item outcomes and totals."""
    picked = {}
    for row in rows:
        if row["strategy"] == choose(mapping, row["cell"]) and not (drop_provider and row["provider_drop"]):
            picked.setdefault(row["item"], []).append(row)
    items = {}
    for item, runs in picked.items():
        items[item] = {"cell": runs[0]["cell"], "strategy": runs[0]["strategy"],
                       "correct": sum(r["correct"] for r in runs) / len(runs),
                       "reward": sum(r["reward"] for r in runs) / len(runs),
                       "calls": sum(r["model_calls"] for r in runs) / len(runs),
                       "unsupported": sum(r["unsupported_claims"] for r in runs) / len(runs)}
    n = len(items)
    correct = sum(v["correct"] for v in items.values())
    return {"items": items, "n": n, "correct": round(correct / n, 4) if n else None,
            "correct_interval": wilson(round(correct), n), "reward": round(sum(v["reward"] for v in items.values()) / n, 4) if n else None,
            "mean_calls": round(sum(v["calls"] for v in items.values()) / n, 3) if n else None,
            "unsupported_claims": round(sum(v["unsupported"] for v in items.values()), 3)}


def _difference_interval(cand, act, resamples=2000, seed=11):
    common = sorted(set(cand["items"]) & set(act["items"]))
    if not common:
        return None
    diffs = [cand["items"][i]["reward"] - act["items"][i]["reward"] for i in common]
    rng = random.Random(seed)
    means = sorted(sum(rng.choice(diffs) for _ in diffs) / len(diffs) for _ in range(resamples))
    return [round(means[int(.025 * resamples)], 4), round(means[int(.975 * resamples) - 1], 4)]


def evaluate(candidate, active, holdout, regression, training, decl):
    """Apply the declared guardrails to a candidate on the holdout and the regression set (same cases, both policies)."""
    report = {"candidate": candidate, "active": active, "sets": {}, "guardrails": [], "passed": None}
    seen = {r["cell"] for r in training["rows"] + holdout["rows"] + regression["rows"]}
    report["changes_from_active"] = diff(active, candidate, seen)
    if not report["changes_from_active"]:
        report["outcome"] = "no_change"
    for name, rows in (("holdout", holdout["rows"]), ("regression", regression["rows"])):
        cand, act = policy_value(rows, candidate), policy_value(rows, active)
        same = sorted(set(cand["items"]) & set(act["items"]))
        unequal = sorted(set(cand["items"]) ^ set(act["items"]))
        checks = [
            ("correct_not_lower_than_active_by_more_than_0.05",
             sum(cand["items"][i]["correct"] for i in same) * 100 >= sum(act["items"][i]["correct"] for i in same) * 100 - 5 * len(same)),
            ("no_more_unsupported_claims", sum(cand["items"][i]["unsupported"] for i in same) <= sum(act["items"][i]["unsupported"] for i in same)),
            ("mean_calls_at_most_1_above_active", (sum(cand["items"][i]["calls"] for i in same) - sum(act["items"][i]["calls"] for i in same)) <= len(same)),
        ]
        report["sets"][name] = {"candidate": {k: v for k, v in cand.items() if k != "items"},
                                "active": {k: v for k, v in act.items() if k != "items"},
                                "value_difference_interval_95": _difference_interval(cand, act),
                                "same_items": len(same), "unequal_coverage": unequal,
                                "sensitivity_without_provider_drops": {
                                    "candidate": policy_value(rows, candidate, drop_provider=True)["correct"],
                                    "active": policy_value(rows, active, drop_provider=True)["correct"]},
                                "per_item": {i: {"candidate": cand["items"][i], "active": act["items"][i]} for i in same}}
        report["guardrails"] += [{"set": name, "rule": rule, "passed": bool(ok)} for rule, ok in checks]
    changed = {d["cell"] for d in report["changes_from_active"]}
    holdout_cells = {}
    for row in holdout["rows"]:
        holdout_cells.setdefault(row["cell"], set()).add(row["item"])
    adequate = all(len(holdout_cells.get(c, ())) >= 2 for c in changed)
    report["guardrails"].append({"set": "holdout", "rule": "every_changed_cell_has_at_least_2_holdout_items", "passed": adequate,
                                 "changed_cells": sorted(changed)})
    train_cells = {}
    for row in training["rows"]:
        train_cells.setdefault(row["cell"], set()).add(row["item"])
    report["coverage_and_drift"] = {c: {"training_items": len(train_cells.get(c, ())), "holdout_items": len(holdout_cells.get(c, ()))}
                                    for c in sorted(set(train_cells) | set(holdout_cells))}
    report["passed"] = all(g["passed"] for g in report["guardrails"])
    report.setdefault("outcome", "pass" if report["passed"] else "rejected")
    report["declaration"] = decl["decision"]
    return report


# ---- 7.04 registry ------------------------------------------------------------------------------------------------

def _now():
    return datetime.now(timezone.utc)


def _audit(db, key, action, actor, before, after, scope=None, detail=None, request_key=None):
    db.execute("""INSERT INTO aethyros_policy_audit(policy_key, scope, action, actor, from_state, to_state, detail, request_key)
                  VALUES(%s,%s,%s,%s,%s,%s,%s,%s)""", (key, scope, action, actor, before, after, Jsonb(detail or {}), request_key))


def validate_mapping(mapping):
    if not isinstance(mapping, dict) or "*" not in mapping or not mapping:
        raise ValueError("a mapping names a strategy for '*' and optionally for cells")
    for k, v in mapping.items():
        if not isinstance(k, str) or len(k) > 100 or v not in STRATEGIES:
            raise ValueError(f"strategies are {', '.join(STRATEGIES)}")
    return mapping


def create(db, actor, name, mapping, *, rationale="", training=None):
    validate_mapping(mapping)
    if not isinstance(name, str) or not name.strip() or len(name) > 100 or "@" in name:
        raise ValueError("a policy name is 1-100 characters without '@'")
    # Versions of one name are numbered under a lock, so two creations cannot take the same number.
    db.execute("SELECT pg_advisory_xact_lock(hashtext('aethyros-policy-name:' || %s))", (name,))
    version = db.execute("SELECT COALESCE(max(version), 0) + 1 AS v FROM aethyros_policies WHERE name=%s", (name,)).fetchone()["v"]
    key = f"{name}@{version}"
    config = {"mapping": mapping, "features": FEATURES_VERSION, "strategies": list(STRATEGIES), "default": DEFAULT}
    db.execute("""INSERT INTO aethyros_policies(key, name, version, config, config_sha256, training, state, rationale, created_by)
                  VALUES(%s,%s,%s,%s,%s,%s,'DRAFT',%s,%s)""",
               (key, name, version, Jsonb(config), hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest(),
                Jsonb(training or {}), str(rationale)[:2000], actor))
    _audit(db, key, "create", actor, None, "DRAFT")
    return get(db, key)


def get(db, key):
    return db.execute("SELECT * FROM aethyros_policies WHERE key=%s", (key,)).fetchone()


def _transition(db, key, allowed, to, actor, action, detail=None, **fields):
    row = db.execute("SELECT state FROM aethyros_policies WHERE key=%s FOR UPDATE", (key,)).fetchone()
    if row is None:
        return None
    if row["state"] not in allowed:
        raise PermissionError(f"{action} needs state {' or '.join(allowed)}; the policy is {row['state']}")
    sets = ", ".join(["state=%s", "updated_at=now()"] + [f"{k}=%s" for k in fields])
    db.execute(f"UPDATE aethyros_policies SET {sets} WHERE key=%s",
               [to, *[Jsonb(v) if isinstance(v, (dict, list)) else v for v in fields.values()], key])
    _audit(db, key, action, actor, row["state"], to, detail=detail)
    return get(db, key)


def record_evaluation(db, key, actor, report):
    """The evaluation job's result. A failing guardrail rejects the candidate; a pass leaves it EVALUATING, awaiting an
    explicit approval. A candidate identical to the active policy cannot be approved. The report must be about this
    policy: its candidate mapping must equal the stored one."""
    stored = get(db, key)
    if stored is not None and report.get("candidate") != stored["config"]["mapping"]:
        raise ValueError("the evaluation report is for a different mapping than this policy")
    # Missing or incomplete runs can never approve: a report that says it is incomplete is recorded as a rejection.
    if (report.get("completeness") or {}).get("present") != (report.get("completeness") or {}).get("planned_holdout_runs"):
        report = {**report, "passed": False, "outcome": "incomplete"}
    row = _transition(db, key, ("DRAFT",), "EVALUATING", actor, "evaluate", {"outcome": report.get("outcome")},
                      evaluation=report, evaluated_at=_now())
    if row and not report.get("passed"):
        row = _transition(db, key, ("EVALUATING",), "REJECTED", actor, "reject", {"reason": "guardrail failed or evidence inadequate"})
    return row


def approve(db, key, actor, rationale):
    row = get(db, key)
    if row and row["state"] == "EVALUATING" and not ((row["evaluation"] or {}).get("passed")
                                                    and (row["evaluation"] or {}).get("outcome") == "pass"):
        raise PermissionError("only a candidate whose evaluation passed, with a change, can be approved")
    if not actor or not str(rationale).strip():
        raise PermissionError("approval needs a named actor and a rationale")
    source = None
    if row and row["state"] == "EVALUATING":
        # Phase 8 (Priority 3): only an evaluation the service computed and stored itself, unchanged, can be approved.
        # Submitted reports are accepted only where a fixture deployment allows them, and the audit says so.
        from . import recompute
        source = "server" if recompute.verified(db, key, row["evaluation"]) else "submitted"
        if source == "submitted" and not submitted_allowed():
            raise PermissionError("approval needs an evaluation computed by the service from stored inputs")
    return _transition(db, key, ("EVALUATING",), "APPROVED", actor, "approve",
                       {"rationale": str(rationale)[:2000], "evaluation_source": source,
                        "evaluation_id": (row["evaluation"] or {}).get("evaluation_id") if row else None},
                       approved_by=actor, approved_at=_now())


def submitted_allowed():
    """Test seam for fixture deployments only: lets a submitted report reach approval. Never set in production; the
    service reports it on /ready and the release check refuses a deployment that sets it."""
    import os
    return os.getenv("AETHYROS_ALLOW_SUBMITTED_EVALUATIONS") == "1"


def reject(db, key, actor, reason):
    return _transition(db, key, ("DRAFT", "EVALUATING", "APPROVED"), "REJECTED", actor, "reject", {"reason": str(reason)[:2000]})


def active(db, scope="default"):
    return db.execute("""SELECT a.scope, a.policy_key, a.previous_key, a.activated_at, a.activated_by, p.config, p.state
                         FROM aethyros_policy_active AS a JOIN aethyros_policies AS p ON p.key = a.policy_key
                         WHERE a.scope=%s""", (scope,)).fetchone()


def _replayed(db, request_key, request):
    """The earlier result of the same request under the same key; a key reused for a different request is refused."""
    if request_key:
        done = db.execute("SELECT detail FROM aethyros_policy_audit WHERE request_key=%s", (request_key,)).fetchone()
        if done:
            if done["detail"].get("request") != request:
                raise PermissionError("this idempotency key was used for a different request")
            return done["detail"]["result"]
    return None


def _lock(db):
    db.execute("SELECT pg_advisory_xact_lock(%s)", (REGISTRY_LOCK,))


def activate(db, key, scope, actor, confirm, request_key=None):
    """Explicit, owner-only activation (the API checks the owner). The scope row is locked, so one activation per scope
    wins at a time; the previous version becomes the rollback target."""
    if confirm != key:
        raise PermissionError("activation must confirm the exact policy key")
    _lock(db)
    request = {"action": "activate", "key": key, "scope": scope}
    # Checked under the lock, so a repeated request waits for the first and returns its result.
    if (earlier := _replayed(db, request_key, request)) is not None:
        return earlier
    row = db.execute("SELECT state FROM aethyros_policies WHERE key=%s FOR UPDATE", (key,)).fetchone()
    if row is None:
        return None
    if row["state"] not in ("APPROVED", "ACTIVE", "RETIRED") or (row["state"] == "RETIRED" and not _was_approved(db, key)):
        raise PermissionError(f"only an approved policy can be activated; this one is {row['state']}")
    current = db.execute("SELECT policy_key FROM aethyros_policy_active WHERE scope=%s FOR UPDATE", (scope,)).fetchone()
    previous = current["policy_key"] if current else None
    if previous == key:
        result = {"scope": scope, "active": key, "previous": previous, "changed": False}
    else:
        db.execute("""INSERT INTO aethyros_policy_active(scope, policy_key, previous_key, activated_at, activated_by)
                      VALUES(%s,%s,%s,now(),%s)
                      ON CONFLICT(scope) DO UPDATE SET policy_key=EXCLUDED.policy_key, previous_key=EXCLUDED.previous_key,
                        activated_at=EXCLUDED.activated_at, activated_by=EXCLUDED.activated_by""", (scope, key, previous, actor))
        db.execute("UPDATE aethyros_policies SET state='ACTIVE', rollback_target=%s, updated_at=now() WHERE key=%s", (previous, key))
        # The scope's own activation history: rollback pops it, so a rollback never reaches another scope's past.
        db.execute("INSERT INTO aethyros_policy_history(scope, policy_key) VALUES(%s,%s)", (scope, key))
        if previous:
            _retire_if_unused(db, previous)
        result = {"scope": scope, "active": key, "previous": previous, "changed": True}
    _audit(db, key, "activate", actor, row["state"], "ACTIVE", scope=scope, detail={"result": result, "request": request},
           request_key=request_key)
    return result


def _was_approved(db, key):
    return db.execute("SELECT 1 FROM aethyros_policy_audit WHERE policy_key=%s AND action='approve'", (key,)).fetchone() is not None


def _retire_if_unused(db, key):
    if not db.execute("SELECT 1 FROM aethyros_policy_active WHERE policy_key=%s", (key,)).fetchone():
        before = db.execute("SELECT state FROM aethyros_policies WHERE key=%s", (key,)).fetchone()["state"]
        db.execute("UPDATE aethyros_policies SET state='RETIRED', updated_at=now() WHERE key=%s", (key,))
        _audit(db, key, "retire", "system", before, "RETIRED", detail={"reason": "no longer active in any scope"})


def rollback(db, scope, actor, request_key=None):
    """Restore the scope's previous version, or clear the scope when there was none (the default applies). Idempotent
    under a repeated request key; transactional with the pointer."""
    _lock(db)
    request = {"action": "rollback", "scope": scope}
    if (earlier := _replayed(db, request_key, request)) is not None:
        return earlier
    current = db.execute("SELECT policy_key, previous_key FROM aethyros_policy_active WHERE scope=%s FOR UPDATE", (scope,)).fetchone()
    if current is None:
        return {"scope": scope, "active": None, "changed": False}
    # Pop this scope's history: the entry for the current version goes, the one below it is restored.
    top = db.execute("SELECT seq FROM aethyros_policy_history WHERE scope=%s ORDER BY seq DESC LIMIT 1", (scope,)).fetchone()
    if top:
        db.execute("DELETE FROM aethyros_policy_history WHERE seq=%s", (top["seq"],))
    below = db.execute("SELECT policy_key FROM aethyros_policy_history WHERE scope=%s ORDER BY seq DESC LIMIT 2",
                       (scope,)).fetchall()
    target = below[0]["policy_key"] if below else None
    if target:
        target_previous = below[1]["policy_key"] if len(below) > 1 else None
        db.execute("""UPDATE aethyros_policy_active SET policy_key=%s, previous_key=%s, activated_at=now(), activated_by=%s
                      WHERE scope=%s""", (target, target_previous, actor, scope))
        before = db.execute("SELECT state FROM aethyros_policies WHERE key=%s", (target,)).fetchone()["state"]
        db.execute("UPDATE aethyros_policies SET state='ACTIVE', updated_at=now() WHERE key=%s", (target,))
        _audit(db, target, "restore", actor, before, "ACTIVE", scope=scope, detail={"rolled_back": current["policy_key"]})
    else:
        db.execute("DELETE FROM aethyros_policy_active WHERE scope=%s", (scope,))
    _retire_if_unused(db, current["policy_key"])
    result = {"scope": scope, "active": target, "rolled_back": current["policy_key"], "changed": True}
    _audit(db, current["policy_key"], "rollback", actor, None, None, scope=scope, detail={"result": result, "request": request},
           request_key=request_key)
    return result


# ---- selection at admission ----------------------------------------------------------------------------------------

def select(db, task):
    """For a task with strategy "auto": the active version for its scope, its cell and the chosen strategy. Without an
    active policy the deterministic default applies. The result is pinned into the stored task at admission."""
    scope = task.policy_scope or "default"
    # 8.09 feature flag: AETHYROS_POLICY_SELECTION=off makes every auto task use the deterministic default at once,
    # without touching the registry. The pinned selection says so.
    import os
    if os.getenv("AETHYROS_POLICY_SELECTION", "on").lower() in {"off", "0", "false", "no"}:
        return {"scope": scope, "policy": None, "config_sha256": None, "features": FEATURES_VERSION,
                "cell": task_cell(task), "strategy": DEFAULT, "disabled": True}
    row = active(db, scope)
    name = task_cell(task)
    mapping = row["config"]["mapping"] if row else {"*": DEFAULT}
    return {"scope": scope, "policy": row["policy_key"] if row else None,
            "config_sha256": db.execute("SELECT config_sha256 FROM aethyros_policies WHERE key=%s", (row["policy_key"],)).fetchone()["config_sha256"] if row else None,
            "features": FEATURES_VERSION, "cell": name, "strategy": choose(mapping, name)}


def apply(task, strategy):
    """The task as the chosen strategy runs it: the same request with the strategy's settings, as in evaluation.
    Built through validation, so a mapping can never produce a request the contract would refuse."""
    from .contracts import Task
    # Only what the client set, so defaults stay defaults (the native route checks which caps were requested).
    body = task.model_dump(exclude_unset=True, exclude={"policy_scope"})
    # The caps are always explicit, so an adaptive preset can never raise them above what the auto task allows.
    body["max_dispatches"], body["duration_seconds"] = task.max_dispatches, task.duration_seconds
    body["strategy"] = "direct" if strategy == "direct" else "adaptive"
    if strategy == "direct":
        # The direct baseline runs without external evidence (plan 1.09), so the auto task's retrieval option lapses.
        body.pop("retrieval", None)
    else:
        body["execution"] = {"mode": "adaptive", **evaluation.VARIANT_SETTINGS.get(strategy, {})}
    return Task.model_validate_json(json.dumps(body))
