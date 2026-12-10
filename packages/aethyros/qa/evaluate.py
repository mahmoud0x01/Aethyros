"""Run matched arms over the versioned dataset through the Aethyros task API, grade them, and apply the decision rule.

Each item runs once per arm and repetition with the same model, records, call cap and time limit, arms interleaved per
item. Runs are stored with their task IDs and call details. --replay rebuilds the report from stored runs and stored
judgments without a model call. --judge grades stored runs in a separate, blinded lane through the same OpenCode route."""
import argparse
import asyncio
import hashlib
from datetime import datetime, timezone
import json
from pathlib import Path
import time
from uuid import uuid4

import httpx

from aethyros import adaptive, evaluation
from aethyros import usage as usage_shape
from aethyros.contracts import Task
from aethyros.engine import InvalidOutput, PreDispatchConnectionError, ProviderFailure, make_engine

PACKAGE = Path(__file__).resolve().parents[1]
DATASET = PACKAGE / "eval/records-v1.json"


def run_item(api, item, arm, model, cap, duration, rep=0, verifier=None):
    start = time.monotonic()
    admission = api.post("/v1/tasks", json=evaluation.request(item, model, arm, cap, duration, verifier),
                         headers={"Idempotency-Key": str(uuid4())})
    path = admission.raise_for_status().json()["status_url"]
    while api.get(path + "/result").raise_for_status().status_code != 200:
        if time.monotonic() - start > duration + 30:
            api.post(path + "/cancel").raise_for_status()
            break
        time.sleep(.25)
    snapshot = api.get(path + "/replay").raise_for_status().json()
    usage = [e["detail"]["usage"] for e in snapshot["events"] if e["kind"] == "dispatch.settled"]
    known = [u for u in usage if u]
    settled = {e["detail"]["number"]: e["detail"] for e in snapshot["events"] if e["kind"] == "dispatch.settled"}
    # What each call was, so a report row can be traced to its actual calls without the live service.
    calls = [{"number": e["detail"]["number"], "node": e["detail"].get("node"), "model": e["detail"]["model"],
              "contract": e["detail"]["contract"], "template_sha256": e["detail"]["template_sha256"],
              "outcome": settled.get(e["detail"]["number"], {}).get("outcome"),
              "usage": settled.get(e["detail"]["number"], {}).get("usage")}
             for e in snapshot["events"] if e["kind"] == "attempt.started"]
    gates = [e["detail"] for e in snapshot["events"] if e["kind"] == "gate.decided"]
    # model_calls counts Aethyros dispatches, provider_requests the engine's steps (recorded runs of the former
    # upstream-engine route have them; the Aethyros Engine does not).
    engine = [e["detail"] for e in snapshot["events"] if e["kind"] == "engine.dispatch"]
    stop = next((e["detail"] for e in reversed(snapshot["events"]) if e["kind"] == snapshot["status"]), {})
    # Memory the task admitted (6.09): IDs, versions and reasons, from its trace.
    memory_used = [m for e in snapshot["events"] if e["kind"] == "memory.retrieved" for m in e["detail"]["memories"]]
    # The strategy profile travels with the run, so Phase 7 learning can read choices, costs and outcomes offline.
    profile = api.get(path + "/strategy").raise_for_status().json()
    return {
        "item": item["id"], "arm": arm, "rep": rep, "task_id": snapshot["id"], "status": snapshot["status"],
        "result": snapshot["result"], "model_calls": len(usage), "latency_ms": round((time.monotonic() - start) * 1000),
        # Usage comes in the bounded route's or the native route's shape; both are normalized (Phase 8.07).
        "input_tokens": sum(usage_shape.tokens(u, "input") for u in known) if known else None,
        "output_tokens": sum(usage_shape.tokens(u, "output") for u in known) if known else None,
        "calls_without_usage": len(usage) - len(known), "calls": calls, "gates": gates,
        "provider_requests": sum(d.get("engine_steps") or 0 for d in engine) if engine else None,
        "engine_tool_rejections": sum(d.get("tool_requests_rejected") or 0 for d in engine) if engine else None,
        "engine_retries": sum(d.get("engine_retries") or 0 for d in engine) if engine else None,
        "error_type": stop.get("error_type"), "strategy_profile": profile, "memory_used": memory_used,
    }


# Provider allowance refusals say nothing about the system under test. The run stops there, and the refused run
# is listed as excluded instead of being scored as a wrong answer.
# model_mismatch: the engine answered with a model or agent other than the one requested (misconfiguration).
INFRASTRUCTURE = {"provider_quota", "provider_auth", "model_mismatch"}


def evaluate(api, data, digest, items, model, arms, *, cap, duration, split, repetitions=1, context=None, progress=None,
             skip=frozenset(), done=(), pace=0, verifier=None):
    # done: valid runs of an earlier, stopped evaluation of the same configuration; they are kept, not repeated.
    runs, stopped = list(done), None
    finished = {(run["rep"], run["item"], run["arm"]) for run in done}
    plan = [(rep, item, arm) for rep in range(repetitions) for item in items for arm in arms
            if (item["id"], arm) not in skip and (rep, item["id"], arm) not in finished]
    for index, (rep, item, arm) in enumerate(plan):
        if pace and index:
            # Spread calls over time: the free allowance is a short rolling window shared by free models.
            time.sleep(pace)
        run = run_item(api, item, arm, model, cap, duration, rep, verifier)
        if run["error_type"] in INFRASTRUCTURE:
            run["excluded"] = run["error_type"]
        runs.append(run)
        if progress:
            progress(runs)
        if run.get("excluded"):
            stopped = {"reason": run["error_type"], "completed_runs": len(runs) - 1, "planned_runs": len(plan) + len(finished)}
            break
    manifest = {
        "dataset": data["dataset"], "dataset_version": data["version"], "dataset_sha256": digest, "split": split,
        "items": [item["id"] for item in items], "arms": list(arms), "model": model, "verifier": verifier,
        "max_dispatches": cap, "duration_seconds": duration, "policy": adaptive.POLICY, "scorer": evaluation.SCORER,
        "date": datetime.now(timezone.utc).isoformat(timespec="seconds"), "repetitions": repetitions,
        "run_ids": [run["task_id"] for run in runs],
        "stopped_early": stopped,
        "excluded_runs": [{"item": r["item"], "arm": r["arm"], "rep": r["rep"], "reason": r["excluded"]} for r in runs if r.get("excluded")],
        "note": (f"{repetitions} independent repetitions per item and arm, each a fresh task and engine session. "
                 "Provider sampling options and seeds are not exposed, so repetitions estimate run-to-run variance."
                 if repetitions > 1 else "One observation per item and arm. Provider output is stochastic and was not repeated."),
        **(context or {}),
    }
    return runs, manifest


async def judge(connection, by_id, runs, models, seed, graded=frozenset()):
    """Grade runs in a blinded order through the same OpenCode route, one fresh scratch session per judgment.
    graded: (source, item, arm, rep) keys already graded in an earlier pass; they are not graded again. After the first
    allowance refusal the remaining runs are recorded as judge_failed without a call."""
    engine = make_engine(connection["AETHYROS_SERVER_URL"], connection["AETHYROS_SERVER_PASSWORD"], connection["AETHYROS_WORKSPACE"],
                         connection.get("AETHYROS_ROUTE", "native"), kind=connection.get("AETHYROS_ENGINE"))
    rows, calls = [], []
    workers = asyncio.Semaphore(2)
    refused = []
    try:
        await engine.check()

        async def grade(run, model, source):
            if run["status"] != "COMPLETED":
                return evaluation.judgment_row(run, source, None)
            fields, prior = evaluation.judge_request(by_id[run["item"]], run)
            task = Task.model_validate_json(json.dumps({**fields, "model": model, "strategy": "direct",
                                                        "max_dispatches": 1, "duration_seconds": 180}))
            _, _, signature = engine.request_spec(task, evaluation.Judgment, evaluation.JUDGE_INSTRUCTION, prior)
            hint, error = False, None
            async with workers:
                if refused:
                    return evaluation.judgment_row(run, source, signature, error="skipped_after_refusal")
                for _ in range(2):
                    trace = []
                    try:
                        judgment = await engine.generate(task, evaluation.Judgment, evaluation.JUDGE_INSTRUCTION,
                                                         lambda kind, detail: trace.append((kind, detail)), prior, repair=hint)
                    except InvalidOutput as failure:
                        hint, error = str(failure) or True, "invalid_output"
                        continue
                    except (ProviderFailure, PreDispatchConnectionError, httpx.HTTPError) as failure:
                        # A failed judgment is counted per run; it never aborts the rest of the judge pass.
                        error = (str(failure) if isinstance(failure, ProviderFailure) else
                                 "engine_unreachable" if isinstance(failure, PreDispatchConnectionError) else "engine_http_error")
                        if error in INFRASTRUCTURE:
                            refused.append(error)
                        break
                    finally:
                        calls.extend({"source": source, "item": run["item"], "tokens": detail.get("tokens"),
                                      "finish": detail.get("finish")} for kind, detail in trace if kind == "attempt.finished")
                    return evaluation.judgment_row(run, source, signature, judgment)
            return evaluation.judgment_row(run, source, signature, error=error)

        for model in models:
            source = f"judge:{model['providerID']}/{model['modelID']}"
            order = [index for index in evaluation.blind_order(runs, seed)
                     if (source, runs[index]["item"], runs[index]["arm"], runs[index].get("rep", 0)) not in graded]
            rows.extend(await asyncio.gather(*(grade(runs[index], model, source) for index in order)))
    finally:
        await engine.close()
    return rows, calls


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("connection", type=Path, nargs="?")
    parser.add_argument("--dataset", type=Path, default=DATASET)
    parser.add_argument("--split", choices=("dev", "holdout"), default="dev")
    parser.add_argument("--unseal-holdout", action="store_true", help="required to run the sealed holdout split")
    parser.add_argument("--decision-file", type=Path, help="pre-declared decision rule; required with --unseal-holdout")
    parser.add_argument("--items", help="comma-separated item IDs within the split")
    parser.add_argument("--provider", default="opencode")
    parser.add_argument("--model")
    parser.add_argument("--arms", default=",".join(evaluation.ARMS))
    parser.add_argument("--repetitions", type=int, default=1)
    parser.add_argument("--cap", type=int, default=4, help="the same call cap for every arm (1-4)")
    parser.add_argument("--duration", type=int, default=180)
    parser.add_argument("--bundle", help="engine bundle identity recorded in the manifest")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--replay", type=Path, help="rescore a stored runs file without model calls")
    parser.add_argument("--judge", action="append", default=[], metavar="MODEL", help="grade runs with this judge model")
    parser.add_argument("--judge-seed", type=int, default=5)
    parser.add_argument("--packet", action="store_true", help="write a blinded human review packet and its key")
    parser.add_argument("--reviews", type=Path, help="human grades for a packet written earlier (needs review-key.json)")
    parser.add_argument("--resume", type=Path, help="continue a stopped runs file of the same configuration, keeping its valid runs")
    parser.add_argument("--pace", type=float, default=0, help="seconds to wait between runs")
    parser.add_argument("--verifier", help="second model for every adaptive arm (verification variants)")
    parser.add_argument("--scorer", choices=evaluation.SCORERS, default=evaluation.SCORER, help="rule-based scorer")
    parser.add_argument("--primary", help="grader for the quality-versus-cost frontier: a scorer name or judge:<provider>/<model>")
    parser.add_argument("--only-differing", action="store_true",
                        help="run an ablation arm only where its plan differs from full adaptive; record the rest")
    parser.add_argument("--trace", metavar="ITEM:ARM[:REP]", help="trace one report row to its answers, records, rubric and calls")
    parser.add_argument("--memory-snapshot", type=Path, help="import this frozen memory snapshot before the runs (memory arms)")
    parser.add_argument("--build-memory-snapshot", type=Path, metavar="RUNS",
                        help="write a frozen memory snapshot from the stored runs of --split, then stop")
    args = parser.parse_args()
    data, digest = evaluation.load(args.dataset)
    by_id = {item["id"]: item for item in data["items"]}
    args.output.mkdir(parents=True, exist_ok=True)
    arms = tuple(arm for arm in args.arms.split(",") if arm)
    if set(arms) - set(evaluation.ORDER):
        parser.error("unknown arm")
    if args.split == "holdout" and not args.unseal_holdout and not args.replay:
        parser.error("the holdout split is sealed; pass --unseal-holdout to run it deliberately")
    if args.unseal_holdout and not (args.decision_file and args.decision_file.is_file()):
        parser.error("write the decision rule first: --unseal-holdout needs --decision-file")
    judgments_path = args.output / "evaluation-judgments.json"
    if args.build_memory_snapshot:
        stored = json.loads(args.build_memory_snapshot.read_text())
        if stored["manifest"]["dataset_sha256"] != digest:
            parser.error("the stored runs were produced from a different dataset revision")
        if args.split != "dev":
            parser.error("a memory snapshot is built from the dev split only")
        built = evaluation.memory_snapshot(data, digest, stored["runs"], args.scorer, args.split)
        built["source_runs_sha256"] = hashlib.sha256(args.build_memory_snapshot.read_bytes()).hexdigest()
        (args.output / "memory-snapshot.json").write_text(json.dumps(built, indent=2, ensure_ascii=False) + "\n")
        print(json.dumps({"snapshot": built["name"], "records": len(built["records"])}), flush=True)
        return 0
    snapshot, imported = None, []
    declared = json.loads(args.decision_file.read_text()) if args.decision_file and args.decision_file.is_file() else {}
    if args.memory_snapshot:
        snapshot = json.loads(args.memory_snapshot.read_text())
        snapshot_sha = hashlib.sha256(args.memory_snapshot.read_bytes()).hexdigest()
        if snapshot["dataset_sha256"] != digest or snapshot["split"] == args.split:
            parser.error("the snapshot must come from the same dataset revision and a different split")
        if declared.get("snapshot") and declared["snapshot"]["sha256"] != snapshot_sha:
            parser.error("the snapshot file differs from the one the decision file declares")
        if args.resume and args.resume.exists():
            before = json.loads(args.resume.read_text())["manifest"].get("memory_snapshot")
            if before and before["sha256"] != snapshot_sha:
                parser.error("--resume needs the same memory snapshot")
    if declared.get("method") == "memory_non_inferiority":
        # The run must match its declaration, so the decision applies to what was declared.
        setup = declared["setup"]
        if not args.memory_snapshot:
            parser.error("this decision needs --memory-snapshot")
        if not setup["scorer"].startswith(args.scorer):
            parser.error(f"the declared scorer is {setup['scorer']}; pass --scorer accordingly")
        if not args.replay and (tuple(args.arms.split(",")) != tuple(setup["arms"]) or args.cap != setup["cap"]
                                or args.duration != setup["duration_seconds"] or args.repetitions != setup["repetitions"]):
            parser.error("arms, cap, duration and repetitions must match the decision file's setup")
    if args.replay:
        stored = json.loads(args.replay.read_text())
        if stored["manifest"]["dataset_sha256"] != digest:
            parser.error("the stored runs were produced from a different dataset revision")
        runs, manifest = stored["runs"], stored["manifest"]
        # A rule recorded with the runs binds them: replay cannot apply a different, later rule.
        recorded = manifest.get("decision_file_sha256")
        if args.decision_file and recorded and hashlib.sha256(args.decision_file.read_bytes()).hexdigest() != recorded:
            parser.error("the decision file differs from the one recorded when these runs were made")
    else:
        if not args.connection or not args.model:
            parser.error("a connection file and --model are required unless --replay is used")
        if not 1 <= args.cap <= 4:
            parser.error("explicit strategies accept 1-4 calls, so the matched cap must be 1-4")
        items = [item for item in data["items"] if item["split"] == args.split]
        if args.items:
            wanted = args.items.split(",")
            items = [item for item in items if item["id"] in wanted]
        connection = json.loads(args.connection.read_text())
        # Runs from different engines are never mixed: the kind and version go into the manifest and bind --resume.
        engine_kind = connection.get("AETHYROS_ENGINE", "fork")
        engine_version = connection.get("AETHYROS_ENGINE_VERSION")
        model = {"providerID": args.provider, "modelID": args.model}
        verifier = {"providerID": args.provider, "modelID": args.verifier} if args.verifier else None
        skip, identical = ablation_scope(items, arms, model, args.cap, args.duration, verifier) if args.only_differing else (frozenset(), [])
        partial = args.output / "evaluation-runs.partial.json"
        earlier = json.loads(args.resume.read_text()) if args.resume and args.resume.exists() else None
        if earlier:
            same = {key: earlier["manifest"].get(key) for key in ("dataset_sha256", "split", "arms", "model", "max_dispatches",
                                                                  "duration_seconds", "policy", "repetitions", "verifier")}
            # Manifests written before the engine field were all fork-engine runs.
            same["engine"] = earlier["manifest"].get("engine", "fork")
            same["engine_version"] = earlier["manifest"].get("engine_version")
            wanted = {"dataset_sha256": digest, "split": args.split, "arms": list(arms), "model": model, "max_dispatches": args.cap,
                      "duration_seconds": args.duration, "policy": adaptive.POLICY, "repetitions": args.repetitions,
                      "verifier": verifier, "engine": engine_kind, "engine_version": engine_version}
            if same != wanted:
                parser.error("--resume needs the same dataset, split, arms, model, verifier, cap, time limit, policy, "
                             "repetitions and engine")
        done = [run for run in earlier["runs"] if not run.get("excluded")] if earlier else []
        sessions = (earlier["manifest"].get("sessions") or [{"date": earlier["manifest"]["date"],
                                                              "stopped_early": earlier["manifest"].get("stopped_early")}]) if earlier else []
        excluded_before = earlier["manifest"].get("excluded_runs", []) if earlier else []
        with httpx.Client(base_url=connection["AETHYROS_URL"], trust_env=False, timeout=30,
                          headers={"Authorization": "Bearer " + connection["AETHYROS_TOKEN"]}) as api:
            if snapshot:
                # A fresh database: the snapshot is the only memory, retrieval is allowed and recording is off, so the
                # arms cannot add to memory while they run.
                api.put("/v1/memory/settings", json={"semantic": {"record": False, "retrieve": True},
                                                     "episodic": {"record": False, "retrieve": False},
                                                     "retrieval": "text"}).raise_for_status()
                existing = api.get("/v1/memory", params={"kind": "semantic", "limit": 1}).raise_for_status().json()
                if existing:
                    parser.error("the database already holds semantic memory; a snapshot run needs a fresh database")
                imported = api.post("/v1/memory/import", json=snapshot).raise_for_status().json()["memory_ids"]
            runs, manifest = evaluate(api, data, digest, items, model, arms,
                                      cap=args.cap, duration=args.duration, split=args.split, repetitions=args.repetitions,
                                      context={"route": connection.get("AETHYROS_ROUTE", "native"), "engine": engine_kind,
                                               "engine_version": engine_version,
                                               "engine_bundle": args.bundle,
                                               "holdout_unsealed": args.split == "holdout",
                                               **({"identical_by_construction": identical, "skipped": sorted(map(list, skip))}
                                                  if args.only_differing else {})},
                                      progress=lambda finished: partial.write_text(json.dumps({"runs": finished}, ensure_ascii=False)),
                                      skip=skip, done=done, pace=args.pace, verifier=verifier)
        if earlier:
            # One manifest across resumed sessions: every refusal and every session date stays on record.
            manifest["sessions"] = sessions + [{"date": manifest["date"], "stopped_early": manifest["stopped_early"]}]
            manifest["excluded_runs"] = excluded_before + manifest["excluded_runs"]
            manifest["pace_seconds"] = args.pace
        if args.decision_file:
            manifest["decision_file_sha256"] = hashlib.sha256(args.decision_file.read_bytes()).hexdigest()
        if snapshot:
            digest_snapshot = hashlib.sha256(args.memory_snapshot.read_bytes()).hexdigest()
            before = (earlier or {}).get("manifest", {}).get("memory_snapshot") if earlier else None
            if before and before["sha256"] != digest_snapshot:
                parser.error("--resume needs the same memory snapshot")
            # Each session imports into a fresh database, so every session's IDs are kept to trace earlier runs.
            manifest["memory_snapshot"] = {"name": snapshot["name"], "records": len(snapshot["records"]),
                                           "sha256": digest_snapshot, "retrieval": "text",
                                           "imports": (before or {}).get("imports", []) + [imported]}
        elif earlier and earlier["manifest"].get("memory_snapshot"):
            parser.error("--resume of a memory-snapshot evaluation needs --memory-snapshot")
        (args.output / "evaluation-runs.json").write_text(json.dumps({"manifest": manifest, "runs": runs}, indent=2, ensure_ascii=False) + "\n")
        partial.unlink(missing_ok=True)
    # Runs refused by the provider's allowance are listed in the manifest and left out of scoring and judging.
    all_runs = runs
    runs = [run for run in runs if not run.get("excluded")]
    report = None
    if manifest.get("memory_snapshot") and args.memory_snapshot:
        if hashlib.sha256(args.memory_snapshot.read_bytes()).hexdigest() != manifest["memory_snapshot"]["sha256"]:
            parser.error("the snapshot file differs from the one these runs imported")
        snap = json.loads(args.memory_snapshot.read_text())
        report = evaluation.memory_report(data, runs, snap, manifest["memory_snapshot"]["imports"])
        (args.output / "memory-report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    stored_judgments = json.loads(judgments_path.read_text()) if judgments_path.exists() else {"judges": [], "rows": [], "calls": []}
    if args.judge:
        if not args.connection:
            parser.error("--judge needs the connection file of a running engine")
        connection = json.loads(args.connection.read_text())
        models = [{"providerID": args.provider, "modelID": model} for model in args.judge]
        # A rerun keeps finished grades and regrades only runs whose judgment failed.
        stored_judgments["rows"] = [row for row in stored_judgments["rows"] if row["status"] != "judge_failed"]
        graded = {(row["source"], row["item"], row["arm"], row["rep"]) for row in stored_judgments["rows"]}
        judge_engine = {"engine": connection.get("AETHYROS_ENGINE", "fork"), "engine_version": connection.get("AETHYROS_ENGINE_VERSION")}
        earlier_engines = {(entry.get("engine", "fork"), entry.get("engine_version")) for entry in stored_judgments["judges"]}
        if earlier_engines - {(judge_engine["engine"], judge_engine["engine_version"])}:
            parser.error("these judgments were graded on a different engine; grade into a new --output")
        rows, calls = asyncio.run(judge(connection, by_id, runs, models, args.judge_seed, graded))
        known = [entry["model"] for entry in stored_judgments["judges"]]
        stored_judgments["judges"].extend({"model": model, "template": evaluation.JUDGE_TEMPLATE, "seed": args.judge_seed,
                                           **judge_engine,
                                           "arm_model": manifest["model"], "same_model_as_arms": model == manifest["model"],
                                           "date": datetime.now(timezone.utc).isoformat(timespec="seconds")}
                                          for model in models if model not in known)
        stored_judgments["rows"].extend(rows)
        stored_judgments["calls"].extend(calls)
        judgments_path.write_text(json.dumps(stored_judgments, indent=2, ensure_ascii=False) + "\n")
    if args.packet:
        packet, key = evaluation.blind_packet(data["items"], runs, args.judge_seed)
        (args.output / "review-packet.json").write_text(json.dumps(packet, indent=2, ensure_ascii=False) + "\n")
        (args.output / "review-key.json").write_text(json.dumps(key, indent=2) + "\n")
    if args.reviews:
        key = json.loads((args.output / "review-key.json").read_text())
        stored_judgments["rows"].extend(evaluation.import_reviews(json.loads(args.reviews.read_text()), key, runs))
        judgments_path.write_text(json.dumps(stored_judgments, indent=2, ensure_ascii=False) + "\n")
    scores = [evaluation.score(by_id[run["item"]], run, args.scorer) for run in runs]
    manifest = {**manifest, "scorer": args.scorer}
    result = evaluation.report(scores, manifest, stored_judgments["rows"])
    decision = json.loads(args.decision_file.read_text()) if args.decision_file else None
    primary = args.primary or (decision or {}).get("primary") or args.scorer
    if not primary.startswith("judge:") and primary != args.scorer:
        parser.error("a scorer used as the primary grader must also be --scorer")
    if args.primary or (decision or {}).get("method") in {"cheapest_acceptable", "cheapest_near_best"}:
        result["frontier"] = evaluation.frontier(scores, stored_judgments["rows"], primary)
    if stored_judgments["judges"]:
        result["judges"] = stored_judgments["judges"]
    name = "evaluation-replay.json" if args.replay else "evaluation-report.json"
    (args.output / name).write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    if decision and decision.get("method") == "policy_guardrails":
        # Phase 7: the runs feed the policy evaluation job (aethyros/policy.py), which applies this declaration.
        pass
    elif decision and decision.get("method") == "memory_non_inferiority":
        if report is None:
            parser.error("these runs carry no memory snapshot")
        decided = evaluation.decide_memory(scores, all_runs, report, decision, manifest)
        (args.output / "decision-report.json").write_text(json.dumps(decided, indent=2, ensure_ascii=False) + "\n")
        print(json.dumps({"outcome": decided["outcome"], "difference_correct": decided["difference_correct"]}), flush=True)
    elif decision and decision.get("method") in {"cheapest_acceptable", "cheapest_near_best"}:
        # Agreement between the primary grader and the independent judge, when one graded these runs.
        agreements = result.get("judged", {}).get("agreement", {})
        agreement = agreements.get(f"{args.scorer}|{primary}") or next(
            (value for key, value in agreements.items() if key.startswith(args.scorer + "|judge:")), {})
        decide = evaluation.decide_v3 if decision["method"] == "cheapest_near_best" else evaluation.decide_v2
        decided = decide(result["frontier"], decision, agreement.get("disagreement_rate"))
        (args.output / "decision-report.json").write_text(json.dumps(decided, indent=2, ensure_ascii=False) + "\n")
        print(json.dumps({tier: value["decision"] for tier, value in decided["tiers"].items()}), flush=True)
    elif args.decision_file:
        decided = evaluation.decide(result, decision)
        (args.output / "decision-report.json").write_text(json.dumps(decided, indent=2, ensure_ascii=False) + "\n")
        print(json.dumps({category: value["decision"] for category, value in decided["classes"].items()}), flush=True)
    if args.trace:
        (args.output / f"trace-{args.trace.replace(':', '-')}.json").write_text(
            json.dumps(trace(args.trace, by_id, runs, manifest, result, stored_judgments["rows"]), indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(summary(result)), flush=True)
    return 0


def ablation_scope(items, arms, model, cap, duration, verifier=None):
    """(item, arm) pairs not worth a live call: an ablation whose planned graph, dropped checks and revision-planner
    reachability equal full adaptive's (variants too), and full adaptive on items where none differs."""
    skip, identical = set(), []
    for item in items:
        full = evaluation.planned(item, model, "adaptive", cap, duration, verifier)
        for arm in arms:
            if arm in evaluation.ABLATIONS + evaluation.VARIANTS and evaluation.planned(item, model, arm, cap, duration, verifier) == full:
                skip.add((item["id"], arm))
                identical.append({"item": item["id"], "arm": arm, "plan": full})
        if all((item["id"], arm) in skip for arm in arms if arm in evaluation.ABLATIONS + evaluation.VARIANTS):
            skip.add((item["id"], "adaptive"))
    return frozenset(skip), identical


def trace(selector, by_id, runs, manifest, result, judgments):
    """One comparison row traced to both generated answers, the records, the rubric, model settings and actual calls."""
    item_id, arm, *rest = selector.split(":")
    rep = int(rest[0]) if rest else 0
    pick = {run["arm"]: run for run in runs if run["item"] == item_id and run.get("rep", 0) == rep}
    item = by_id[item_id]
    rows = [row for row in result["rows"] if row["item"] == item_id and row["rep"] == rep and row["arm"] in {arm, "direct"}]
    judged = [row for row in judgments if row["item"] == item_id and row["rep"] == rep and row["arm"] in {arm, "direct"}]
    return {"item": item_id, "rep": rep, "objective": item["objective"], "records": item["sources"], "rubric": item["rubric"],
            "expected": item["limitations"],
            "settings": {key: manifest.get(key) for key in ("model", "max_dispatches", "duration_seconds", "policy", "route",
                                                            "engine", "engine_version", "engine_bundle", "dataset_sha256",
                                                            "scorer")},
            "runs": {name: {key: pick[name].get(key) for key in ("task_id", "status", "result", "model_calls", "latency_ms",
                                                                 "input_tokens", "output_tokens", "calls", "gates")}
                     for name in (arm, "direct") if name in pick},
            "scores": rows, "judged": judged}


def summary(result):
    return {arm: {"correct": values["correct"]["value"], "n": values["runs"], "calls": values["model_calls"]["total"],
                  "status": values["status"]} for arm, values in result["arms"].items()}


if __name__ == "__main__":
    raise SystemExit(main())
