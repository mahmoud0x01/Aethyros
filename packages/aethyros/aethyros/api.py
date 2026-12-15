import asyncio
import hashlib
import json
import os
import random
import re
import secrets
import sys
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from functools import partial
from pathlib import Path
from typing import Annotated, Literal
from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
import httpx
from httpx import HTTPStatusError, TransportError
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from .contracts import BACKED, Answer, Model, Source, Task
from . import access, adaptive, cascade, duo2, evaluation, knowledge, memory, observe, policy, recompute, retrieval, strategy, worker
from .control import REGISTRY
from .patterns import PatternMemory
from .sessions import AgentsNotConfigured, EngineUnavailable, Sessions, context_used, parts, tool_card, turn_start
from .engine import EngineCheckError, InvalidOutput, Limit, PreDispatchConnectionError, ProviderFailure, make_engine
from .operations import METHODS, InsufficientInput, check_inputs, execute, validate_result
from .storage import Store, TERMINAL
from .skills import CATEGORIES, SkillLibrary


class DuoMessage(BaseModel):
    """A user message during a running duo task: to the worker, or to Aethyros's brain."""
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=4000)
    to: Literal["worker", "aethyros"] = "worker"
    attachments: list[Annotated[str, StringConstraints(min_length=2, max_length=1024, pattern=r"^/")]] = Field(default_factory=list, max_length=16)


class DuoControl(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["pause", "resume", "overrule", "edit", "answer", "stop", "permission", "question", "permission_mode"]
    text: str | None = Field(None, max_length=4000)
    # action "permission": the engine's request id and the user's decision
    id: str | None = Field(None, max_length=200)
    reply: Literal["once", "always", "reject"] | None = None
    # action "permission_mode"
    mode: Literal["ask", "full"] | None = None
    # action "question": one list of chosen labels or typed text per question; none = dismissed
    answers: list[list[Annotated[str, StringConstraints(max_length=2000)]]] | None = Field(None, max_length=8)


class RewindIn(BaseModel):
    """Edit and rewind: turn the chat's worker session back to just before a turn, or take that back."""
    model_config = ConfigDict(extra="forbid")
    action: Literal["revert", "undo"] = "revert"


class HelpIn(BaseModel):
    """The worker asks Aethyros for help through the aethyros_ask MCP tool (duo-v4)."""
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=3, max_length=2000)
    tried: str = Field("", max_length=2000)
    task: str | None = Field(None, max_length=100)


class PatternIn(BaseModel):
    """A pattern the worker records through the Aethyros MCP tool (duo-v2)."""
    model_config = ConfigDict(extra="forbid")
    signature: str = Field(min_length=3, max_length=600)
    cause: str = Field("", max_length=1000)
    fix: str = Field("", max_length=1000)


class SkillAdd(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    markdown: str = Field(min_length=1, max_length=64000)
    task_types: list[str] = Field(min_length=1, max_length=len(CATEGORIES))


class SkillSetting(BaseModel):
    name: str
    task_type: str
    enabled: bool


def app(*, engine_transport=None, retrieval_transport=None, retrieval_resolve=None):
    store = Store(os.environ["AETHYROS_DATABASE_URL"])
    token = os.environ["AETHYROS_TOKEN"]
    if len(token) < 24:
        raise ValueError("AETHYROS_TOKEN must have at least 24 characters")
    # Principals (Phase 6.01): the main token is 'local'; AETHYROS_TOKENS adds named principals as name:token;name:token.
    principals = {token: "local"}
    for entry in filter(None, (os.getenv("AETHYROS_TOKENS") or "").split(";")):
        name, _, extra = entry.partition(":")
        if not name or name == "local" or len(extra) < 24 or extra in principals:
            raise ValueError("AETHYROS_TOKENS entries are name:token with distinct names and tokens of 24+ characters")
        principals[extra] = name
    directory = str(Path(os.environ["AETHYROS_WORKSPACE"]).resolve(strict=True))
    skills = SkillLibrary(os.environ.get("AETHYROS_DATA") or Path.home() / ".aethyros")
    engine = make_engine(os.environ["AETHYROS_SERVER_URL"],os.environ["AETHYROS_SERVER_PASSWORD"],directory,
                         os.environ.get("AETHYROS_ROUTE","native"), kind=os.environ.get("AETHYROS_ENGINE"),
                         transport=engine_transport)
    project_engines = {}

    def engine_for(project):
        if not project:
            return engine
        if project not in project_engines:
            project_engines[project] = make_engine(engine.url, os.environ["AETHYROS_SERVER_PASSWORD"], project,
                                                   engine.route, kind=engine.kind, transport=engine_transport)
        return project_engines[project]

    def existing_folder(path):
        try:
            folder = Path(path).expanduser().resolve(strict=True)
            if folder.is_dir():
                return folder
        except (OSError, ValueError, RuntimeError):
            pass
        raise HTTPException(422, "Choose an existing folder on this machine.")

    def project_path(path):
        folder = existing_folder(path)
        if knowledge.broad_folder(folder) or str(folder) == directory:
            raise HTTPException(422, "Choose a specific project folder inside your home folder or on another drive.")
        return str(folder)
    # Evidence acquisition (plan 4.04). AETHYROS_RETRIEVAL_FIXTURE=1 is the isolated suite's MOCK transport and resolver.
    fixture_retrieval = os.getenv("AETHYROS_RETRIEVAL_FIXTURE") == "1"
    fetcher = httpx.AsyncClient(transport=retrieval.fixture_transport() if fixture_retrieval else retrieval_transport)
    resolve = retrieval.fixture_resolve if fixture_retrieval else (retrieval_resolve or retrieval.system_resolve)
    running = {}
    slots = asyncio.Semaphore(2)
    reuse_model = os.getenv("AETHYROS_REUSE_MODEL")
    reuse_revision = os.getenv("AETHYROS_REUSE_MODEL_REVISION")

    @asynccontextmanager
    async def lifespan(api):
        store.migrate()
        with store.connect() as owner:
            owner.autocommit = True
            if not owner.execute("SELECT pg_try_advisory_lock(42518022) AS ok").fetchone()["ok"]:
                raise RuntimeError("one Aethyros worker per database")
            owner.execute("INSERT INTO aethyros_workspace(directory) VALUES(%s) ON CONFLICT DO NOTHING",(directory,))
            recorded = owner.execute("SELECT directory FROM aethyros_workspace").fetchone()["directory"]
            if recorded != directory:
                raise RuntimeError("this local database belongs to another workspace")
            store.prune_reuse()
            with store.connect() as db:
                memory.expire(db, full=True)
                observe.expire(db)
            for attempt in store.unsettled():
                store.settle(attempt["task_id"], attempt["number"], "interrupted_unknown", None)
            for row in owner.execute("SELECT id FROM aethyros_tasks WHERE NOT(status=ANY(%s))",(list(TERMINAL),)).fetchall():
                store.update(row["id"],"FAILED",{"reason":"interrupted; no automatic model replay"})
            try:
                if engine.route in ("native", "auto"):
                    records = owner.execute("SELECT DISTINCT detail->>'session' AS id FROM aethyros_events WHERE kind IN ('engine.parent','engine.session')")
                    await engine.sweep({row["id"] for row in records})
                yield
            finally:
                jobs = list(running.values())
                for job in jobs:
                    job.cancel()
                await asyncio.gather(*jobs,return_exceptions=True)
                await asyncio.gather(*(scoped.close() for scoped in project_engines.values()))
                await engine.close()
                await fetcher.aclose()

    def authenticate(request: Request, authorization: str = Header(default="")):
        # Compare against every known token in constant time each; the match names the principal.
        found = None
        for known, name in principals.items():
            if secrets.compare_digest(authorization.encode(), ("Bearer " + known).encode()):
                found = name
        if found is None:
            raise HTTPException(401,"local bearer credential required")
        request.state.principal = found
        return found

    api = FastAPI(title="Aethyros",version="0.1",lifespan=lifespan,dependencies=[Depends(authenticate)])

    # ---- 8.07 correlation IDs and structured access logs ----------------------------------------------------------
    # One JSON line per request on stderr: request ID, principal, method, route template, status and duration. No
    # query string, header, body or path parameter value is logged, so no token, task ID or task text reaches the log.
    request_id_shape = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")

    @api.middleware("http")
    async def correlate(request: Request, call_next):
        given = request.headers.get("x-request-id", "")
        request_id = given if request_id_shape.match(given) else uuid.uuid4().hex
        request.state.request_id = request_id
        started = time.monotonic()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["X-Request-ID"] = request_id
            return response
        finally:
            route = request.scope.get("route")
            print(json.dumps({"at": round(time.time(), 3), "event": "http", "request_id": request_id,
                              "principal": getattr(request.state, "principal", None), "method": request.method,
                              "route": getattr(route, "path", "unmatched"), "status": status,
                              "ms": round((time.monotonic() - started) * 1000, 1)}), file=sys.stderr, flush=True)

    # ---- 8.04 rate limits for administrative and expensive routes -------------------------------------------------
    # Per principal and class, a sliding one-minute window. Limits are generous for one person's use and stop a
    # runaway client; AETHYROS_RATE_LIMITS overrides them as class=n,class=n.
    limits = {"tasks": 120, "admin": 60, "evaluation": 20}
    for entry in filter(None, (os.getenv("AETHYROS_RATE_LIMITS") or "").split(",")):
        name, _, value = entry.partition("=")
        if name not in limits or not value.isdigit() or int(value) < 1:
            raise ValueError("AETHYROS_RATE_LIMITS is class=n,class=n with classes tasks, admin, evaluation")
        limits[name] = int(value)
    windows = {}

    def throttle(kind):
        def check(principal: str = Depends(authenticate)):
            now = time.monotonic()
            window = windows.setdefault((principal, kind), deque())
            while window and now - window[0] > 60:
                window.popleft()
            if len(window) >= limits[kind]:
                raise HTTPException(429, f"too many {kind} requests; retry within a minute",
                                    headers={"Retry-After": str(max(1, round(60 - (now - window[0]))))})
            window.append(now)
            return principal
        return check

    async def run(id, task):
        note = partial(store.note,id)
        dispatches = 0
        token_slots = (task.max_total_output_tokens // task.max_output_tokens
                       if task.max_total_output_tokens is not None else None)
        allowance = min(task.max_dispatches, token_slots) if token_slots is not None else task.max_dispatches
        clock = asyncio.get_running_loop()
        deadline = clock.time() + task.duration_seconds
        iteration = None
        unstarted = set()
        reuse_policy = None

        def decide(decision, action, reasons, claims=()):
            # One gate.decided event per release decision on the adaptive and cascade paths (Phase 4.06).
            if task.strategy in ("adaptive", "cascade", "duo"):
                note("gate.decided", {"decision": decision, "action": action, "reasons": list(reasons),
                                      "claims": sorted(claims), "iteration": iteration})

        def fail(detail):
            decide("FAIL", "stop", [detail["error_type"]])
            store.update(id, "FAILED", detail)

        async def generate(schema, instruction, prior=None, *, node=None, repair=True, model=None, sources=None):
            nonlocal dispatches
            hint = None
            unstarted.discard(node)
            # The verifier reaches its own model with only the records it checks; the call is
            # still reserved, settled and traced against this task's budget.
            call = task if model is None and sources is None else task.model_copy(update={
                **({"model": model} if model is not None else {}), **({"sources": sources} if sources is not None else {})})
            fingerprint = None
            if reuse_policy is not None and node in {"pattern", "abstraction", "causal", "systems", "epistemic", "flexibility"}:
                _, payload, template = engine.request_spec(task, schema, instruction, prior)
                key = {
                    "workspace": directory, "model": task.model.model_dump(), "model_revision": reuse_revision,
                    "policy": adaptive.POLICY, "effective_policy": reuse_policy, "route": engine.route_for(task.model),
                    # Results from different engines are never reused across each other.
                    "engine": engine.kind, "engine_version": engine.version,
                    "tool_configuration": ("no-executable-tools-v1" if engine.kind == "fork" else "rejected-tools-v1"),
                    "output_limit": task.max_output_tokens,
                    "node": node, "operation_version": 1, "template": template, "input": json.loads(payload),
                }
                fingerprint = hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()
                if saved := store.reusable(fingerprint):
                    try:
                        result = schema.model_validate(saved["result"])
                        validate_result(result, task)
                    except ValueError:
                        pass
                    else:
                        note("analysis.reused", {"node": node, "iteration": iteration, "original_task_id": saved["task_id"],
                                                 "original_dispatch": saved["dispatch"], "operation_version": 1})
                        return result
            connection_retry = False
            for attempt in range(2 if repair else 1):
                if clock.time() >= deadline:
                    raise TimeoutError()
                context = {"iteration": iteration, "node": node} if node else {}
                number = store.reserve(id, allowance, len(unstarted), {**context, "repair": hint is not None, "connection_retry": connection_retry,
                    "template_version": 1, "output_ceiling": task.max_output_tokens if engine.route_for(call.model) == "bounded" else None})
                if number is None:
                    raise Limit()
                dispatches = number
                usage = None
                outcome = "error_unknown"
                retry_delay = 0.0

                def attempt_note(kind, detail):
                    nonlocal usage
                    if kind == "attempt.finished":
                        usage = detail["tokens"]
                    note(kind, {**detail, **context, "number": number})

                try:
                    if clock.time() >= deadline:
                        outcome = "not_dispatched"
                        raise TimeoutError()
                    output = await engine.generate(call,schema,instruction,attempt_note,prior,repair=hint or False)
                    if fingerprint and hint is None:
                        store.remember(id, number, fingerprint, output.model_dump())
                    outcome = "completed"
                    return output
                except asyncio.CancelledError:
                    outcome = "cancelled_unknown" if usage is None else "cancelled"
                    raise
                except InvalidOutput as error:
                    outcome = "invalid_output"
                    hint = str(error)
                    attempt_note("validation.failed",{"schema":schema.__name__,"rule":hint})
                    if attempt or not repair:
                        raise
                except ProviderFailure as error:
                    # A busy provider (capacity exhausted) is transient: one retry after a short wait, as a counted
                    # call within the same budget and time limit. Every other provider failure stops the task.
                    retry_delay = random.uniform(4, 8)
                    if (str(error) != "provider_overloaded" or attempt or not repair
                            or dispatches + len(unstarted) >= allowance or clock.time() + retry_delay >= deadline):
                        raise
                    hint = hint or False
                    attempt_note("dispatch.retry_scheduled", {"reason": "provider_overloaded", "delay_ms": round(retry_delay * 1000)})
                except PreDispatchConnectionError:
                    outcome = "not_dispatched"
                    retry_delay = random.uniform(.05, .15)
                    if attempt or not repair or dispatches + len(unstarted) >= allowance or clock.time() + retry_delay >= deadline:
                        raise
                    connection_retry = True
                    attempt_note("dispatch.retry_scheduled", {"reason": "engine_connect", "delay_ms": round(retry_delay * 1000)})
                finally:
                    store.settle(id, number, outcome, usage)
                if retry_delay:
                    await asyncio.sleep(retry_delay)
        try:
            async with asyncio.timeout_at(deadline), slots:
                if task.strategy == "adaptive":
                    update = partial(store.update, id)
                    update("VALIDATING")
                    profile = adaptive.classify(task)
                    # Evidence acquisition comes after classification, so fetched text cannot choose the strategy;
                    # it only adds labelled records, which make the evidence check required (adaptive.resolve).
                    want = retrieval.wanted(task, profile)
                    if want:
                        note("evidence.planned", want)
                    if want.get("links") or want.get("search"):
                        got = await retrieval.acquire(task, want, fetcher, resolve)
                        for outcome in got.outcomes:
                            note("evidence." + outcome["status"], outcome)
                        if got.records:
                            store.add_evidence(id, got.records)
                            task = task.model_copy(update={"sources": [*task.sources, *got.sources]})
                            profile = replace(profile, retrieved_records=len(got.records))
                        elif want.get("search") and profile.needs_external_evidence and not task.sources:
                            # Asked for outside information, and none could be found: ask, as without retrieval.
                            profile = replace(profile, clarification=adaptive.EXTERNAL_QUESTION)
                    policy = adaptive.resolve(task, profile)
                    allowance = min(policy.max_dispatches, token_slots) if token_slots is not None else policy.max_dispatches
                    caps = {} if token_slots is None else {"max_total_output_tokens": task.max_total_output_tokens,
                                                           "max_output_tokens_per_call": task.max_output_tokens,
                                                           "effective_dispatch_limit": allowance}
                    if task.reuse_analysis:
                        model_id = f"{task.model.providerID}/{task.model.modelID}"
                        if reuse_revision and reuse_model == model_id and task.sources and not profile.needs_external_evidence:
                            reuse_policy = {**asdict(policy), **caps}
                        caps["analysis_reuse"] = "eligible" if reuse_policy is not None else "ineligible"
                    update("CLASSIFYING", {"policy": adaptive.POLICY, "estimates": "heuristic",
                                           "profile": asdict(profile), **asdict(policy), **caps})
                    if profile.clarification:
                        decide("NEEDS_MORE_EVIDENCE", "ask", ["missing_input"])
                        update("NEEDS_USER_INPUT", {"question": profile.clarification, "reason": "missing_input"})
                        return
                    nodes = adaptive.plan(profile, task, policy)
                    snapshot = {}
                    incomplete = set()
                    contested = profile.conflicting_records
                    completed_analysis = set()
                    for iteration in range(1, policy.max_iterations + 1):
                        unstarted.clear()
                        unstarted.update(adaptive.model_nodes(nodes, task))
                        issues = adaptive.violations(nodes, task, profile, policy, previous=completed_analysis | incomplete,
                                                     remaining=allowance - dispatches)
                        if token_slots is not None and token_slots < policy.max_dispatches:
                            for issue in issues:
                                if issue["rule"] == "dispatch_cap":
                                    issue["budget"] = "output_tokens"
                        update("PLANNING", {"policy": adaptive.POLICY, "iteration": iteration,
                                            "nodes": [asdict(n) for n in nodes], "concurrency": 2,
                                            "remaining_dispatches": allowance - dispatches,
                                            "skipped_operations": sorted(METHODS.keys() - {n.name for n in nodes}),
                                            "violations": issues})
                        if issues:
                            state = "BUDGET_EXCEEDED" if all(i["rule"] == "dispatch_cap" for i in issues) else "FAILED"
                            decide("BLOCKED", "stop", sorted({issue["rule"] for issue in issues}))
                            update(state, {"reason": "plan_constraints", "violations": issues, "dispatches": dispatches})
                            return
                        if iteration == 1:
                            await engine.check()
                        update("RUNNING")

                        def note_iteration(kind, detail):
                            if kind == "node.skipped":
                                # A skipped node made no call, so its reserved capacity is released, and an
                                # earlier iteration's failure of that node no longer describes this draft.
                                unstarted.discard(detail["node"])
                                incomplete.discard(detail["node"])
                            note(kind, {**detail, "iteration": iteration})

                        outputs, failed_checks = await adaptive.run_graph(nodes, task, policy, generate, note_iteration, update, snapshot)
                        incomplete.update(failed_checks)
                        if "verifier" in outputs:
                            incomplete.discard("verifier")
                        analyses = {name: value.model_dump() for name, value in outputs.items()
                                    if name not in adaptive.CONTROL_NODES}
                        completed_analysis.update(analyses)
                        draft = outputs["synthesis"]
                        epistemic = outputs.get("epistemic")
                        contested |= bool(epistemic and epistemic.contested_claims)
                        audit = outputs.get("critic")
                        if audit is not None:
                            note_iteration("critic.completed", {"audit": audit.model_dump()})
                        gate_issues = adaptive.release_issues(profile, draft, has_records=bool(task.sources))
                        verification = outputs.get("verifier")
                        backed = {i for i, f in enumerate(draft.findings) if f.status in BACKED and f.evidence_refs}
                        verdicts = {v.claim: v for v in verification.verdicts if v.claim in backed} if verification else {}
                        rejected = sorted(c for c, v in verdicts.items() if v.verdict in {"unsupported", "contradicted"})
                        unchecked = sorted(c for c in backed if c not in verdicts or verdicts[c].verdict == "not_checkable")
                        if verification is not None:
                            note_iteration("verifier.completed", {
                                "model": task.verifier.model_dump(),
                                "verdicts": [{"claim": c, "verdict": v.verdict} for c, v in sorted(verdicts.items())],
                                "unchecked_claims": unchecked,
                                "missed_disagreements": len(verification.missed_disagreements)})
                        if rejected:
                            gate_issues.append({"rule": "verifier_rejected_claims", "claims": rejected})
                        if gate_issues:
                            note_iteration("release.blocked", {"violations": gate_issues})
                        audit_requires_revision = audit and (
                            audit.audit_status == "revise" or audit.required_revisions or audit.critical_weaknesses
                        )
                        if not gate_issues and not audit_requires_revision:
                            material = profile.consequence == "elevated" or profile.task_type == "causal_investigation"
                            if verification is not None and material and backed and set(unchecked) == backed:
                                # No material claim could be checked against its records: ask rather than release.
                                decide("NEEDS_MORE_EVIDENCE", "ask", ["claims_not_checkable"], backed)
                                update("NEEDS_USER_INPUT", {"reason": "needs_more_evidence", "claims": sorted(backed),
                                    "question": "The independent verifier could not check the material claims against the cited "
                                                "records. Which record establishes them?"})
                                return
                            limitations = []
                            if audit and audit.audit_status == "limited":
                                limitations.append("The review identified gaps in the available evidence.")
                            if incomplete:
                                limitations.append("Some analysis did not complete (" + ", ".join(sorted(incomplete)) + ").")
                            if contested:
                                limitations.append("Record disagreements must be accounted for when using this answer.")
                            if policy.verify_skipped:
                                limitations.append("The independent verifier was not run because the call budget could not cover it.")
                            if verification is not None and unchecked:
                                limitations.append("The independent verifier could not check every evidence-backed claim.")
                            if verification is not None and verification.missed_disagreements:
                                limitations.append("The independent verifier reported record disagreement the claims do not address.")
                            if limitations:
                                draft = draft.model_copy(update={"uncertainties": draft.uncertainties[:24-len(limitations)] + limitations})
                            reason = "completed_with_uncertainty" if draft.uncertainties else "planned_checks_completed"
                            decide("PASS_WITH_LIMITATIONS" if draft.uncertainties else "PASS", "release", [])
                            update("COMPLETED", {"reason": reason, "dispatches": dispatches, "iterations": iteration}, draft.model_dump(),
                                   verification={c: (v.verdict, v.reason) for c, v in verdicts.items()} if verification else None,
                                   verifier=task.verifier.model_dump() if verification else None)
                            return
                        # A revision needs a new draft and review, plus a new verification when one is planned.
                        stop = iteration >= policy.max_iterations or allowance - dispatches < 2 + policy.verify
                        decide("REVISE", "stop" if stop else "revise",
                               [issue["rule"] for issue in gate_issues] + (["review_requested_revision"] if audit_requires_revision else []),
                               rejected)
                        if stop:
                            exhausted = "iteration" if iteration == policy.max_iterations else "dispatch"
                            update("BUDGET_EXCEEDED", {"reason": "revision_required", "exhausted": exhausted,
                                                        "dispatches": dispatches, "iterations": iteration})
                            return
                        snapshot.update(analyses)
                        snapshot.update(previous_draft=draft.model_dump(), previous_audit=audit.model_dump() if audit else {})
                        if rejected:
                            snapshot["verification_issues"] = [
                                {"claim": c, "statement": draft.findings[c].statement, "verdict": verdicts[c].verdict,
                                 "reason": verdicts[c].reason} for c in rejected]
                        else:
                            snapshot.pop("verification_issues", None)
                        if gate_issues:
                            snapshot["release_violations"] = gate_issues
                        else:
                            snapshot.pop("release_violations", None)
                        if incomplete:
                            snapshot["incomplete_operations"] = sorted(incomplete)
                        nodes = await adaptive.propose_revision(
                            task, profile, policy, completed_analysis | incomplete, allowance - dispatches,
                            snapshot, generate, note_iteration
                        )
                    return
                sessions = Sessions(engine_for(task.project).client)
                # A project folder's engine state loads on first contact; a cold load can outlast the request timeout and
                # leave the folder answering 499 until its instance is dropped. `available()` disposes and retries, and
                # raises with the reason, so a slow project is never reported as unopenable (it used to fall through to
                # the non-duo branch below, which fails every project chat with "could not open this project").
                agents_ready = False
                if task.strategy == "duo" and engine.kind == "fork":
                    try:
                        agents_ready = await sessions.available()
                    except AgentsNotConfigured:
                        agents_ready = False     # an older app build: the plain duo path below handles it
                    except EngineUnavailable as error:
                        update = partial(store.update, id)
                        update("FAILED", {"reason": "The engine did not answer for this project: " + str(error)[:300]})
                        return
                if task.strategy == "duo" and engine.kind == "fork" and agents_ready:
                    update = partial(store.update, id)
                    # duo-v2: worker and brain as real engine sessions with the full toolset.
                    if task.session:
                        # A chat rewound to an earlier message continues from there: drop what was rewound.
                        if task.project and (await sessions.info(task.session)).get("directory") != task.project:
                            update("FAILED", {"reason": "This chat's engine session belongs to another project."})
                            return
                        await sessions.settle(task.session)
                    update("VALIDATING")
                    update("PLANNING", {"policy": duo2.VERSION, "plan": "the worker works in its own session; Aethyros watches and steps in",
                                        "nodes": [], "remaining_dispatches": allowance, "worker": task.model.model_dump(),
                                        "brain": (task.brain or task.model).model_dump()})
                    update("RUNNING")
                    with store.connect() as db:
                        owner = db.execute("SELECT principal FROM aethyros_tasks WHERE id=%s", (id,)).fetchone()["principal"]
                        wanted = {"memory": task.memory.model_dump()} if task.memory else {}
                        allow = {a: memory.wanted(db, wanted, "semantic", a) for a in ("retrieve", "record")}
                    recall = None if task.supervision == "direct" else knowledge.Recall(
                        knowledge.Knowledge(store, owner, project=task.project, contextual=True), **allow)
                    answer, details = await duo2.run(task, id, sessions=sessions, note=note,
                                                     patterns=PatternMemory(store), recall=recall,
                                                     late=partial(store.note_late, id),
                                                     deadline=time.monotonic() + (deadline - clock.time()))
                    update("SYNTHESIZING", {"method": duo2.VERSION})
                    decide("PASS_WITH_LIMITATIONS" if answer.uncertainties else "PASS", "release",
                           ["released_by_aethyros" if not details["brain_demoted"] else "released_by_rules"])
                    update("COMPLETED", {"reason": "released", "dispatches": details["consults"], **details}, answer.model_dump())
                    return
                if task.strategy == "duo":
                    update = partial(store.update, id)
                    if task.project:
                        update("FAILED", {"reason": "The engine could not open this project."})
                        return
                    update("VALIDATING")
                    update("PLANNING", {"policy": worker.VERSION, "plan": "the worker solves step by step; Aethyros supervises",
                                        "nodes": [{"name": "worker_1", "dependencies": []}], "remaining_dispatches": allowance,
                                        "worker": task.model.model_dump(),
                                        "brain": (task.brain or task.model).model_dump()})
                    await engine.check()
                    update("RUNNING")
                    answer, details = await worker.run(
                        task, id, generate=generate, note=note,
                        acquire=lambda t, want: retrieval.acquire(t, want, fetcher, resolve),
                        add_evidence=partial(store.add_evidence, id),
                        remaining=lambda: allowance - dispatches,
                        deadline=time.monotonic() + (deadline - clock.time()))
                    update("SYNTHESIZING", {"method": worker.VERSION})
                    decide("PASS_WITH_LIMITATIONS" if answer.uncertainties else "PASS", "release",
                           ["released_by_aethyros" if not details["brain_demoted"] else "released_by_rules"])
                    update("COMPLETED", {"reason": "released", "dispatches": dispatches, **details}, answer.model_dump())
                    return
                if task.strategy == "cascade":
                    update = partial(store.update, id)
                    update("VALIDATING")
                    profile = adaptive.classify(task)
                    update("CLASSIFYING", {"policy": cascade.VERSION, "estimates": "heuristic", "profile": asdict(profile),
                                           "computational": adaptive.looks_computational(task.objective)})
                    if profile.clarification:
                        decide("NEEDS_MORE_EVIDENCE", "ask", ["missing_input"])
                        update("NEEDS_USER_INPUT", {"question": profile.clarification, "reason": "missing_input"})
                        return
                    update("PLANNING", {"policy": cascade.VERSION, "nodes": [{"name": "first_pass", "dependencies": []}],
                                        "remaining_dispatches": allowance, "plan": "answer first; checks follow what it offers"})
                    await engine.check()
                    update("RUNNING")
                    answer, details, limitations = await cascade.run(
                        task, profile, generate=generate, note=note, decide=decide,
                        add_evidence=partial(store.add_evidence, id),
                        acquire=lambda t, want: retrieval.acquire(t, want, fetcher, resolve),
                        wanted=retrieval.wanted)
                    if limitations:
                        answer = answer.model_copy(update={"uncertainties": answer.uncertainties[:24 - len(limitations)] + limitations})
                    update("EVALUATING", {"check": ", ".join(details["checks"]) or "first pass accepted"})
                    update("SYNTHESIZING", {"method": cascade.VERSION, "verified_by": details["verified_by"]})
                    decide("PASS_WITH_LIMITATIONS" if answer.uncertainties else "PASS", "release",
                           [f"verified_by_{details['verified_by']}"] if details["verified_by"] else [])
                    update("COMPLETED", {"reason": "verified" if details["verified_by"] else "first_pass_released",
                                         "dispatches": dispatches, **details}, answer.model_dump())
                    return
                base_calls = 2 if task.strategy == "fixed" else 1
                numeric = task.operation=="pattern" and task.sources and all(s.value is not None for s in task.sources)
                if token_slots is not None and token_slots < base_calls and not numeric:
                    store.update(id, "BUDGET_EXCEEDED", {"reason": "output_token_envelope", "dispatches": 0})
                    return
                for state in ("VALIDATING","CLASSIFYING","PLANNING"):
                    store.update(id,state,{"strategy":task.strategy,"selection":"explicit"})
                store.update(id,"RUNNING")
                if task.strategy == "operation":
                    check_inputs(task.operation,task)
                prior = None
                if not numeric:
                    await engine.check()
                if task.strategy != "direct":
                    name = task.operation or "epistemic"
                    output = await execute(name,task,generate)
                    prior = output.model_dump()
                    note("operation.completed",{"name":name,"version":1,"result":prior})
                store.update(id,"EVALUATING",{"check":"schema and evidence references"})
                store.update(id,"SYNTHESIZING",{"method":"operation result" if task.operation else "model"})
                if not task.operation:
                    output = await generate(Answer,"Answer the objective directly using the supplied material.",prior)
                result = output.model_dump()
                store.update(id,"COMPLETED",{"dispatches":dispatches},result)
        except InsufficientInput as error:
            store.update(id,"NEEDS_USER_INPUT",{"operation":error.operation,"needed_sources":error.needed,"supplied_sources":error.supplied})
        except Limit:
            store.update(id,"BUDGET_EXCEEDED",{"reason":"dispatch_cap","dispatches":dispatches,"max_dispatches":allowance})
        except TimeoutError:
            # The time limit, not the call cap: say which, so a client never reports "out of calls" at 1 of 8.
            store.update(id,"BUDGET_EXCEEDED",{"reason":"time_limit","dispatches":dispatches,
                                                "duration_seconds":task.duration_seconds})
        except asyncio.CancelledError:
            store.update(id,"CANCELLED")
            raise
        except ProviderFailure as error:
            fail({"error_type":str(error)})
        except PreDispatchConnectionError:
            fail({"error_type":"engine_connect"})
        except InvalidOutput:
            fail({"error_type":"invalid_output"})
        except HTTPStatusError as error:
            fail({"error_type":"engine_http","status_code":error.response.status_code})
        except TransportError:
            fail({"error_type":"engine_transport"})
        except Exception as error:
            # Provider and validation errors can contain sensitive inputs.
            fail({"error_type":type(error).__name__})

    def require(id, principal):
        # Another principal's task is indistinguishable from a missing one.
        row = store.get(id)
        if row is None or row.pop("principal") != principal:
            raise HTTPException(404,"unknown task")
        return row

    def scoped(key, principal):
        # Idempotency keys are per principal; a header value cannot contain a newline, so keys cannot collide.
        return key if principal == "local" else f"{principal}\n{key}"

    @api.get("/health")
    def health():
        return {"alive":True}

    @api.get("/ready")
    async def ready():
        try:
            with store.connect() as db:
                db.execute("SELECT 1 FROM aethyros_tasks LIMIT 1")
            await engine.check_sessions()
        except Exception:
            raise HTTPException(503,"database or analysis engine unavailable") from None
        return {"ready":True,"engine":engine.url,"workspace":str(Path(os.environ["AETHYROS_WORKSPACE"]).resolve()),
                # 8.09/8.10: what a release check reads. Submitted evaluations must be off outside fixture deployments.
                "schema":[row["name"] for row in store.schema()],"observations":observe.enabled(),
                "submitted_evaluations_allowed":policy.submitted_allowed()}

    @api.get("/v1/status")
    async def component_status(principal: str = Depends(authenticate)):
        """What the app's status indicator shows: each part of the system, checked now. A part that cannot be reached is
        'down'; the aethyros MCP server reported failed by the engine is 'down' too; 'off' is a part that is not in use."""
        parts = {}
        started = time.monotonic()
        try:
            with store.connect() as db:
                db.execute("SELECT 1 FROM aethyros_tasks LIMIT 1")
            parts["database"] = {"state": "up", "ms": round((time.monotonic() - started) * 1000)}
        except Exception as error:
            parts["database"] = {"state": "down", "error": type(error).__name__}
        started = time.monotonic()
        try:
            await engine.check_sessions()
            parts["engine"] = {"state": "up", "ms": round((time.monotonic() - started) * 1000)}
        except Exception as error:
            # An engine check names its failed request ("GET /agent answered HTTP 499"); anything else, its type.
            parts["engine"] = {"state": "down", "error": str(error)[:200] if isinstance(error, EngineCheckError) else type(error).__name__}
        try:
            servers = (await engine.client.get("/mcp", timeout=10)).raise_for_status().json()
            entry = servers.get("aethyros") if isinstance(servers, dict) else None
            state = (entry or {}).get("status") if isinstance(entry, dict) else None
            parts["memory_tools"] = ({"state": "up"} if state == "connected" else {"state": "off"} if state in (None, "disabled")
                                     else {"state": "down", "error": str((entry or {}).get("error") or state)[:200]})
        except Exception as error:
            parts["memory_tools"] = {"state": "down" if parts["engine"]["state"] == "up" else "unknown", "error": type(error).__name__}
        parts["service"] = {"state": "up", "running": len(REGISTRY), "learning": len(duo2.LEARNING)}
        return {"parts": parts, "ok": all(p["state"] in ("up", "off") for p in parts.values())}

    @api.get("/v1/operations")
    def operations():
        return [{"name":name,"version":1,"method":method,"schema":schema.model_json_schema()} for name,(schema,method) in METHODS.items()]

    def recall(task, idempotency_key, principal):
        """Permitted memory for a new task (6.07), admitted as labelled memory evidence. A replayed key gets none,
        so the stored input stays the one first admitted."""
        if not (task.memory and task.memory.retrieve):
            return task, []
        with store.connect() as db:
            if db.execute("SELECT 1 FROM aethyros_tasks WHERE request_key=%s", (idempotency_key,)).fetchone():
                return task, []
            if not memory.wanted(db, {"memory": task.memory.model_dump()}, "semantic", "retrieve"):
                return task, []
            memory.expire(db)
            found = memory.retrieve(db, principal, task.objective)
        taken = {s.id for s in task.sources}
        room = 40000 - sum(len(s.text) for s in task.sources)
        uses, extra = [], []
        for number, hit in enumerate(found, 1):
            source_id = f"memory.{number}"
            if source_id in taken or len(task.sources) + len(extra) >= 32 or len(hit["text"]) > room:
                break
            room -= len(hit["text"])
            extra.append(Source(id=source_id, text=hit["text"]))
            uses.append({**hit, "source_id": source_id})
        if not extra:
            return task, []
        return task.model_copy(update={"sources": [*task.sources, *extra]}), uses

    def admit(task, idempotency_key, clarifies=None, principal="local"):
        if task.project:
            if principal != "local":
                raise HTTPException(403, "Project folders are available to the local workspace owner.")
            task = task.model_copy(update={"project": project_path(task.project)})
        if engine.route_for(task.model) == "native" and ("max_output_tokens" in task.model_fields_set or task.max_total_output_tokens is not None):
            raise HTTPException(422,"the native provider route cannot guarantee a requested output-token cap")
        if any(s.id.startswith("memory.") for s in task.sources):
            raise HTTPException(422, "source ids starting with memory. are reserved for retrieved memory")
        idempotency_key = scoped(idempotency_key, principal)
        selection = request = None
        if task.strategy == "auto":
            # Phase 7: the active policy for the task's scope picks the strategy now, and the choice is pinned.
            request = task.model_dump(exclude_unset=True, mode="json")
            with store.connect() as db:
                # 8.04: naming a scope is not permission to use it. A refusal is recorded, then answered as unknown.
                allowed = access.check(db, principal, task.policy_scope, "task")
                if allowed:
                    selection = policy.select(db, task)
            if not allowed:
                raise HTTPException(404, "unknown policy scope")
            task = policy.apply(task, selection["strategy"])
        task, uses = recall(task, idempotency_key, principal)
        try:
            id,new = store.admit(idempotency_key,task,clarifies,adaptive.classify(task).conflicting_source_groups,
                                 principal=principal, memory_uses=uses, selection=selection, request=request)
        except ValueError:
            raise HTTPException(409,"idempotency key conflicts with original input") from None
        if new:
            job = asyncio.create_task(run(id, task))
            running[id] = job
            job.add_done_callback(lambda _: running.pop(id, None))
        return {"id":id,"status_url":f"/v1/tasks/{id}"}

    @api.post("/v1/tasks",status_code=202)
    async def submit(task:Task,idempotency_key:Annotated[str,Header(min_length=1,max_length=128)],
                     principal:str=Depends(throttle("tasks"))):
        return admit(task, idempotency_key, principal=principal)

    @api.get("/v1/projects/folders")
    def project_folders(path: str = "~", principal: str = Depends(authenticate)):
        if principal != "local":
            raise HTTPException(403, "Project folders are available to the local workspace owner.")
        folder = existing_folder(path)
        try:
            children = sorted((p.name for p in folder.iterdir() if not p.name.startswith(".") and p.is_dir()), key=str.casefold)
        except OSError:
            raise HTTPException(422, "Aethyros could not read this folder.") from None
        return {"path": str(folder), "parent": str(folder.parent), "folders": children,
                "selectable": not knowledge.broad_folder(folder) and str(folder) != directory}

    def skill_owner(principal: str = Depends(authenticate)):
        if principal != "local":
            raise HTTPException(403, "Skills are managed by the local workspace owner.")

    @api.get("/v1/skills", dependencies=[Depends(skill_owner)])
    def skill_catalog(task_type: str | None = None):
        return {"skills": skills.catalog(task_type),
                "task_types": [{"id": key, "label": value[0]} for key, value in CATEGORIES.items()]}

    @api.post("/v1/skills/import", dependencies=[Depends(skill_owner)])
    def skill_import():
        return {"imported": skills.import_local()}

    @api.get("/v1/skills/route", dependencies=[Depends(skill_owner)])
    def skill_route(task: Annotated[str, Query(min_length=1, max_length=4000)], task_type: str | None = None):
        if task_type is not None and task_type not in CATEGORIES:
            raise HTTPException(422, "Unknown task type.")
        return skills.route(task, task_type)

    @api.get("/v1/skills/read", dependencies=[Depends(skill_owner)])
    def skill_read(name: str, resource: str = "SKILL.md", offset: Annotated[int, Query(ge=0)] = 0, task_type: str | None = None):
        try:
            return skills.read(name, resource, offset, task_type)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None

    @api.put("/v1/skills/settings", dependencies=[Depends(skill_owner)])
    def skill_setting(body: SkillSetting):
        try:
            skills.configure(body.name, body.task_type, body.enabled)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        return {"enabled": body.enabled}

    @api.post("/v1/skills", status_code=201, dependencies=[Depends(skill_owner)])
    def skill_add(body: SkillAdd):
        try:
            skills.add(body.name, body.markdown, body.task_types)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        return {"name": body.name}

    @api.post("/v1/tasks/{id}/clarify",status_code=202)
    async def clarify(id:str,task:Task,idempotency_key:Annotated[str,Header(min_length=1,max_length=128)],
                      principal:str=Depends(throttle("tasks"))):
        parent = require(id, principal)
        if parent["status"] != "NEEDS_USER_INPUT" or parent["input"]["strategy"] != "adaptive" or task.strategy != "adaptive":
            raise HTTPException(409, "an adaptive follow-up requires a task waiting for clarification")
        if task.objective == parent["input"]["objective"] and task.model_dump()["sources"] == parent["input"]["sources"]:
            raise HTTPException(422, "update the objective or supply source records to answer the question")
        return admit(task, idempotency_key, clarifies=id, principal=principal)

    def live(id, principal):
        require(id, principal)
        control = REGISTRY.get(id)
        if control is None:
            raise HTTPException(409, "no running duo task with this id")
        return control

    @api.post("/v1/tasks/{id}/messages", status_code=202)
    async def message(id:str, body:DuoMessage, principal:str=Depends(authenticate)):
        control = live(id, principal)
        if body.to == "aethyros" and (control.aethyros_hook is None or control.demoted):
            raise HTTPException(409, "Aethyros can answer in the sidebar after this turn ends.")
        control.message(body.text, body.to, body.attachments)
        return {"delivered": body.to}

    @api.post("/v1/tasks/{id}/control", status_code=202)
    async def steer(id:str, body:DuoControl, principal:str=Depends(authenticate)):
        control = live(id, principal)
        if body.action == "pause":
            control.pause(body.text or "Paused by the user", "user", instruction=None)
        elif body.action in ("resume", "overrule", "edit"):
            if body.action == "edit" and not body.text:
                raise HTTPException(422, "edit needs the new instruction")
            control.resume("user", {"resume": "as_instructed", "overrule": "overruled", "edit": "edited"}[body.action], body.text)
        elif body.action == "answer":
            if control.question is None or not body.text:
                raise HTTPException(409, "Aethyros is not waiting for an answer")
            control.reply(body.text)
        elif body.action == "stop":
            control.stop(body.text or "Stopped by the user", "user")
        elif body.action == "permission":
            if not body.id or not body.reply or not control.answer_permission(body.id, body.reply):
                raise HTTPException(409, "no such permission request is waiting")
        elif body.action == "permission_mode":
            if body.mode is None:
                raise HTTPException(422, "permission_mode needs a mode")
            control.permission_mode = body.mode
            control.note("duo.permission_mode", {"mode": body.mode, "by": "user"})
        elif body.action == "question":
            if not body.id or not control.answer_ask(body.id, body.answers):
                raise HTTPException(409, "no such question is waiting")
        return {"action": body.action}

    @api.post("/v1/duo/help", status_code=202)
    async def worker_help(body: HelpIn, principal: str = Depends(authenticate)):
        """aethyros_ask: the worker of a running Aethyros turn asks Aethyros for help. The tool does not know its task, so the
        task is the one named, else the only running Aethyros turn of this principal."""
        candidates = [body.task] if body.task else list(REGISTRY)
        live_ids = []
        for tid in candidates:
            if tid in REGISTRY:
                try:
                    require(tid, principal)
                except HTTPException:
                    continue
                live_ids.append(tid)
        if len(live_ids) != 1:
            raise HTTPException(409, "no single running Aethyros turn to ask" if not live_ids else "several Aethyros turns are running; name the task")
        if not REGISTRY[live_ids[0]].help(body.question, body.tried):
            raise HTTPException(409, "Aethyros cannot answer in this turn")
        return {"task": live_ids[0]}

    @api.post("/v1/tasks/{id}/rewind")
    async def rewind(id: str, body: RewindIn, principal: str = Depends(authenticate)):
        """Edit and rewind. `revert` turns the chat's worker session back to just before this turn: the engine
        hides this turn's messages and every later one, and restores the files they changed where its snapshots cover
        them (git-tracked files only). The hidden messages are dropped when the chat continues; `undo` brings them and
        the files back until then."""
        row = require(id, principal)
        if row["status"] not in TERMINAL:
            raise HTTPException(409, "this turn is still running; stop it first")
        session = (row["input"] or {}).get("session") or next(
            (e["detail"].get("session") for e in store.trace(id, 0)
             if e["kind"] == "duo.session" and e["detail"].get("role") == "worker"), None)
        if not session or engine.kind != "fork":
            return {"session": None, "message": None, "files": 0, "additions": 0, "deletions": 0, "tracked": False}
        sessions = Sessions(engine_for((row["input"] or {}).get("project")).client)
        try:
            if await sessions.busy(session):
                raise HTTPException(409, "the worker is still running in this chat; stop it first")
            if body.action == "undo":
                await sessions.unrevert(session)
                return {"session": session, "undone": True}
            mark = turn_start(await sessions.messages(session), int(row["created_at"].timestamp() * 1000))
            if mark is None:
                return {"session": session, "message": None, "files": 0, "additions": 0, "deletions": 0, "tracked": False}
            info = await sessions.revert(session, mark)
        except HTTPStatusError as error:
            raise HTTPException(409 if error.response.status_code == 409 else 502,
                                f"the engine refused the rewind ({error.response.status_code})")
        except TransportError:
            raise HTTPException(502, "the engine did not answer")
        summary = info.get("summary") or {}
        return {"session": session, "message": mark, "files": summary.get("files") or 0,
                "additions": summary.get("additions") or 0, "deletions": summary.get("deletions") or 0,
                "tracked": bool((info.get("revert") or {}).get("snapshot"))}

    def chat_session(id, row):
        return (row["input"] or {}).get("session") or next(
            (e["detail"].get("session") for e in store.trace(id, 0)
             if e["kind"] == "duo.session" and e["detail"].get("role") == "worker"), None)

    async def delegate_sessions(id, session, principal):
        row = require(id, principal)
        parent = chat_session(id, row)
        if not parent or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", session):
            raise HTTPException(404, "No subagent in this turn.")
        with store.connect() as db:
            recorded = db.execute("""SELECT 1 FROM aethyros_events
                                     WHERE task_id=%s AND kind='duo.delegate' AND detail->>'session'=%s LIMIT 1""",
                                  (id, session)).fetchone()
        if not recorded:
            raise HTTPException(404, "No subagent in this turn.")
        sessions = Sessions(engine_for((row["input"] or {}).get("project")).client)
        try:
            child = await sessions.info(session)
            if child.get("parentID") != parent:
                raise HTTPException(404, "No subagent in this turn.")
        except HTTPStatusError as error:
            raise HTTPException(404 if error.response.status_code == 404 else 502, "Could not open this subagent session.") from None
        except TransportError:
            raise HTTPException(502, "The engine did not answer.") from None
        return sessions

    @api.get("/v1/tasks/{id}/delegates/{session}")
    async def delegated_session(id: str, session: str, principal: str = Depends(authenticate)):
        sessions = await delegate_sessions(id, session, principal)
        records = await sessions.messages(session)
        entries = []
        for info, part in parts(records):
            kind = part.get("type")
            if kind in ("text", "reasoning") and part.get("text"):
                entries.append({"id": part["id"], "kind": kind, "role": info.get("role"), "text": part["text"][:24000]})
            if kind == "tool":
                entries.append({"id": part["id"], "kind": "tool", "role": info.get("role"), "tool": tool_card(part)})
        return {"entries": entries}

    @api.get("/v1/tasks/{id}/delegates/{session}/stream")
    async def delegated_stream(id: str, session: str, principal: str = Depends(authenticate)):
        sessions = await delegate_sessions(id, session, principal)

        async def watch():
            pending = asyncio.Queue(maxsize=256)

            def receive(delta):
                if pending.full():
                    pending.get_nowait()
                pending.put_nowait(delta)

            listener = asyncio.create_task(sessions.child_output(session, receive, lambda: False))
            try:
                yield ": listening\n\n"
                while not listener.done():
                    try:
                        delta = await asyncio.wait_for(pending.get(), 15)
                        yield "data: " + json.dumps(delta) + "\n\n"
                    except asyncio.TimeoutError:
                        yield ": heartbeat\n\n"
            finally:
                listener.cancel()
                await asyncio.gather(listener, return_exceptions=True)

        return StreamingResponse(watch(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    @api.get("/v1/tasks/{id}/context")
    async def context(id: str, principal: str = Depends(authenticate)):
        """How full the chat's context is now: the worker session this turn ran in, measured against its model's
        window."""
        row = require(id, principal)
        session = chat_session(id, row)
        if not session or engine.kind != "fork":
            return {"session": None, "used": 0, "limit": None}
        sessions = Sessions(engine_for((row["input"] or {}).get("project")).client)
        model = Model.model_validate((row["input"] or {}).get("model") or {})
        try:
            used = context_used(await sessions.messages(session))
            limit = await sessions.limit(model)
        except (HTTPStatusError, TransportError):
            raise HTTPException(502, "the engine did not answer")
        return {"session": session, "used": used, "limit": limit, "share": round(used / limit, 3) if limit else None}

    @api.post("/v1/tasks/{id}/compact")
    async def compact(id: str, principal: str = Depends(authenticate)):
        """Compact now: the chat's session is summarized, so the next message starts with a small context."""
        row = require(id, principal)
        if row["status"] not in TERMINAL:
            raise HTTPException(409, "this turn is still running; compaction waits until it ends")
        session = chat_session(id, row)
        if not session or engine.kind != "fork":
            raise HTTPException(409, "this chat has no worker session to compact")
        sessions = Sessions(engine_for((row["input"] or {}).get("project")).client)
        model = Model.model_validate((row["input"] or {}).get("model") or {})
        try:
            if await sessions.busy(session):
                raise HTTPException(409, "the worker is still running in this chat")
            before = context_used(await sessions.messages(session))
            await sessions.compact(session, model)
            after = context_used(await sessions.messages(session))
        except HTTPStatusError as error:
            raise HTTPException(502, f"the engine refused to compact ({error.response.status_code})")
        except TransportError:
            raise HTTPException(502, "the engine did not answer")
        store.note(id, "duo.compacted", {"by": "user", "before": before, "after": after})
        return {"session": session, "before": before, "after": after, "limit": await sessions.limit(model)}

    @api.get("/v1/aethyros/memory")
    def aethyros_memory(q: str | None = Query(None, min_length=2, max_length=600),
                      kind: str | None = Query(None, pattern="^(knowledge|technique|episode|abstraction)$"),
                      limit: int = Query(30, ge=1, le=200), principal: str = Depends(authenticate)):
        return {"memories": knowledge.Knowledge(store, principal).listing(kind, q, limit)}

    @api.delete("/v1/aethyros/memory/{memory_id}", status_code=204)
    def aethyros_memory_delete(memory_id: int, principal: str = Depends(authenticate)):
        if not knowledge.Knowledge(store, principal).delete(memory_id):
            raise HTTPException(404, "no such memory")

    @api.get("/v1/patterns")
    def patterns_search(q: str = Query(min_length=2, max_length=600), limit: int = Query(3, ge=1, le=10),
                        principal: str = Depends(authenticate)):
        return {"patterns": PatternMemory(store).search(q, limit)}

    @api.post("/v1/patterns", status_code=201)
    def patterns_add(body: PatternIn, principal: str = Depends(authenticate)):
        return {"id": PatternMemory(store).add(body.signature, body.cause, body.fix, source="worker")}

    @api.get("/v1/tasks")
    def recent(limit:int=Query(30,ge=1,le=100), principal:str=Depends(authenticate)):
        with store.connect() as db:
            return db.execute("""SELECT id, input->>'objective' AS objective, input->>'strategy' AS strategy,
                                 input->'execution' AS execution, (input->>'max_dispatches')::int AS max_dispatches,
                                 (input->>'duration_seconds')::int AS duration_seconds, status
                                 FROM aethyros_tasks WHERE principal=%s ORDER BY created_at DESC LIMIT %s""",
                              (principal, limit)).fetchall()

    @api.get("/v1/tasks/{id}/sources")
    def sources(id:str, principal:str=Depends(authenticate)):
        rows = require(id, principal)["input"]["sources"]
        recalled = store.memory_sources(id) if any(s["id"].startswith("memory.") for s in rows) else set()
        # Retrieved memory is marked, so a client cannot mistake it for a record of this task. Evidence fetched while
        # the task ran follows, with its address, type and retrieval time.
        return [{**s, "type": "memory"} if s["id"] in recalled else s for s in rows] + store.retrieved_sources(id)

    @api.get("/v1/tasks/{id}")
    def status(id:str, principal:str=Depends(authenticate)):
        row=require(id, principal)
        return {k:v for k,v in row.items() if k not in {"input","result"}}

    @api.get("/v1/tasks/{id}/result")
    def result(id:str, principal:str=Depends(authenticate)):
        row=require(id, principal)
        return JSONResponse({"status":row["status"],"result":row["result"]},status_code=200 if row["status"] in TERMINAL else 202)

    @api.get("/v1/tasks/{id}/trace")
    def trace(id:str,after:int=Query(0,ge=0), principal:str=Depends(authenticate)):
        require(id, principal)
        return store.trace(id,after)

    @api.post("/v1/tasks/{id}/sources/{source_id}/withdraw")
    def withdraw(id:str, source_id:str, principal:str=Depends(authenticate)):
        if require(id, principal)["status"] not in TERMINAL:
            raise HTTPException(409, "withdraw a record after the task reaches a terminal state")
        row = store.withdraw(id, source_id)
        if row is None:
            raise HTTPException(404, "unknown source record")
        return {"source_id": source_id, **row}

    @api.post("/v1/tasks/{id}/revalidate")
    def revalidate(id:str, principal:str=Depends(authenticate)):
        require(id, principal)
        return store.revalidate(id)

    @api.get("/v1/tasks/{id}/claims")
    def claims(id:str, principal:str=Depends(authenticate)):
        require(id, principal)
        ledger = store.ledger(id)
        if ledger is None:
            raise HTTPException(404, "unknown task")
        return {"task_id": id, **ledger}

    @api.get("/v1/tasks/{id}/strategy")
    def strategy_profile(id:str, principal:str=Depends(authenticate)):
        # Read-only: derived from the stored task and its events, never from a model call.
        task_row = require(id, principal)
        snapshot = store.replay(id)
        if snapshot is None:
            raise HTTPException(404, "unknown task")
        # Status and result come from the same snapshot as the events; the request body never changes.
        profile = strategy.profile({"id": id, "input": task_row["input"], "status": snapshot["status"],
                                    "result": snapshot["result"]}, snapshot["events"])
        if task_row["input"].get("selection"):
            # Phase 7: which policy version chose this strategy, for which cell; fixed at admission.
            profile["selection"] = {k: v for k, v in task_row["input"]["selection"].items() if k != "request"}
        return profile

    @api.get("/v1/tasks/{id}/replay")
    def replay(id:str, principal:str=Depends(authenticate)):
        require(id, principal)
        snapshot = store.replay(id)
        if snapshot is None:
            raise HTTPException(404, "unknown task")
        return snapshot

    # ---- Phase 6 · memory -------------------------------------------------------------------------------------

    class Promotion(BaseModel):
        model_config = ConfigDict(extra="forbid")
        task_id: str = Field(min_length=1, max_length=64)
        ordinal: int = Field(ge=0, le=64)
        validation: dict

    def owner(principal):
        if principal != "local":
            raise HTTPException(403, "only the workspace owner changes memory settings")

    @api.get("/v1/memory/settings")
    def memory_settings():
        with store.connect() as db:
            return memory.settings(db)

    @api.put("/v1/memory/settings")
    def put_memory_settings(changes: dict = Body(...), principal: str = Depends(authenticate)):
        owner(principal)
        try:
            with store.connect() as db:
                return memory.save_settings(db, changes)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None

    @api.post("/v1/memory/import", status_code=201)
    def memory_import(snapshot: dict = Body(...), principal: str = Depends(authenticate)):
        # A frozen snapshot of validated facts (the fourth evaluation arm); owner-only, like the settings.
        owner(principal)
        try:
            with store.connect() as db:
                created = memory.import_snapshot(db, principal, snapshot)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        return {"snapshot": snapshot["name"], "memory_ids": created}

    @api.get("/v1/memory/strategies")
    def memory_strategies():
        return memory.strategies(adaptive.POLICY, evaluation.VARIANT_SETTINGS)

    @api.get("/v1/memory/performance")
    def memory_performance(principal: str = Depends(authenticate)):
        with store.connect() as db:
            memory.expire(db)
            return memory.performance(db, principal)

    @api.get("/v1/memory")
    def memory_list(kind: str | None = Query(None, pattern="^(episodic|semantic|procedural)$"), q: str | None = None,
                    limit: int = Query(50, ge=1, le=200), principal: str = Depends(authenticate)):
        with store.connect() as db:
            memory.expire(db)
            return memory.listing(db, principal, kind, q, limit)

    @api.post("/v1/memory/semantic", status_code=201)
    def memory_promote(request: Promotion, principal: str = Depends(authenticate)):
        with store.connect() as db:
            outcome = memory.promote(db, principal, request.task_id, request.ordinal, request.validation)
        if outcome.get("not_found"):
            raise HTTPException(404, "unknown task")
        if "refused" in outcome:
            return JSONResponse(outcome, status_code=422)
        return outcome

    @api.get("/v1/memory/{memory_id}")
    def memory_detail(memory_id: str, principal: str = Depends(authenticate)):
        with store.connect() as db:
            memory.expire(db)
            row = memory.detail(db, principal, memory_id)
        if row is None:
            raise HTTPException(404, "unknown memory")
        return row

    @api.delete("/v1/memory/{memory_id}")
    def memory_delete(memory_id: str, scope: str = Query("record", pattern="^(record|source)$"),
                      reason: str = Query("user request", max_length=500), principal: str = Depends(authenticate)):
        with store.connect() as db:
            outcome = memory.delete(db, principal, memory_id, scope=scope, reason=reason)
        if outcome is None:
            raise HTTPException(404, "unknown memory")
        return outcome

    # ---- Priority 2 · real-use observations (observe-only) -----------------------------------------------------------

    class Assessment(BaseModel):
        model_config = ConfigDict(extra="forbid")
        assessor: str = Field(min_length=1, max_length=200)
        method: str = Field(min_length=1, max_length=200)
        outcome: str = Field(pattern="^(correct|partially_correct|incorrect|not_assessable)$")
        unsupported_claims: int | None = Field(None, ge=0, le=1000)
        note: str = Field("", max_length=500)

    def observation_row(row):
        return {k: (v.isoformat() if hasattr(v, "isoformat") else public(v) if isinstance(v, dict) and "at" in v else v)
                for k, v in row.items()}

    @api.get("/v1/observations")
    def observations(all: bool = False, limit: int = Query(100, ge=1, le=1000), principal: str = Depends(authenticate)):
        # Each principal reads its own records; the owner's export (all=true) reads everyone's.
        if all:
            owner(principal)
        with store.connect() as db:
            rows = observe.listing(db, principal, everyone=all, limit=limit)
        return {"schema": observe.SCHEMA_VERSION, "observe_only": True, "enabled": observe.enabled(),
                "observations": [observation_row(r) for r in rows]}

    @api.get("/v1/observations/sufficiency")
    def observation_sufficiency(principal: str = Depends(authenticate)):
        owner(principal)
        with store.connect() as db:
            return observe.sufficiency(db)

    @api.post("/v1/observations/{task_id}/assessment", status_code=201)
    def observation_assess(task_id: str, request: Assessment, principal: str = Depends(throttle("admin"))):
        with store.connect() as db:
            row = observe.assess(db, principal, task_id, request.assessor, request.method, request.outcome,
                                 request.unsupported_claims, request.note)
        if row is None:
            raise HTTPException(404, "unknown observation")
        return public(row)

    # ---- 8.07 · metrics (owner) ----------------------------------------------------------------------------------

    @api.get("/v1/metrics")
    def metrics(principal: str = Depends(authenticate)):
        owner(principal)
        with store.connect() as db:
            tasks = db.execute("SELECT status, count(*) AS n FROM aethyros_tasks GROUP BY status ORDER BY status").fetchall()
            calls = db.execute("SELECT coalesce(outcome, 'unsettled') AS outcome, count(*) AS n FROM aethyros_dispatches "
                               "GROUP BY 1 ORDER BY 1").fetchall()
            usage_rows = [r["usage"] for r in db.execute("SELECT usage FROM aethyros_dispatches WHERE usage IS NOT NULL")]
            observed = db.execute("SELECT count(*) AS n FROM aethyros_observations").fetchone()["n"]
        from . import usage as usage_shape
        return {"tasks": {r["status"]: r["n"] for r in tasks}, "calls": {r["outcome"]: r["n"] for r in calls},
                "tokens": {k: sum(usage_shape.tokens(u, k) for u in usage_rows) for k in ("input", "output", "reasoning")},
                "calls_with_usage": len(usage_rows), "billed_cost": None, "observations": observed,
                "running": len(running)}

    # ---- Phase 7 · strategy-selection policies ------------------------------------------------------------------
    # Reads are open to every principal (they say which strategy auto tasks run); every write is owner-only and
    # names its actor. No task, model output or document reaches these writes: only these routes change a policy.

    def public(row):
        return row and {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in row.items()}

    def owned(principal):
        if principal != "local":
            raise HTTPException(403, "only the workspace owner changes selection policies")

    def who(actor, principal):
        # The audit names the person the owner gives and the principal whose token made the call.
        return f"{actor} [{principal}]"

    def guarded(action):
        try:
            with store.connect() as db:
                result = action(db)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        except PermissionError as error:
            raise HTTPException(409, str(error)) from None
        if result is None:
            raise HTTPException(404, "unknown policy")
        return result

    class PolicyDraft(BaseModel):
        model_config = ConfigDict(extra="forbid")
        name: str = Field(min_length=1, max_length=100)
        mapping: dict
        actor: str = Field(min_length=1, max_length=200)
        rationale: str = Field("", max_length=2000)
        training: dict = Field(default_factory=dict)

    class PolicyDecision(BaseModel):
        model_config = ConfigDict(extra="forbid")
        actor: str = Field(min_length=1, max_length=200)
        rationale: str = Field("", max_length=2000)
        scope: str = Field("default", pattern=r"^[\w.:-]{1,100}$")
        confirm: str | None = None
        report: dict | None = None

    @api.get("/v1/policies")
    def policies(principal: str = Depends(authenticate)):
        with store.connect() as db:
            rows = db.execute("""SELECT key, name, version, state, config, rationale, created_by, created_at, approved_by,
                                        approved_at, rollback_target FROM aethyros_policies ORDER BY created_at""").fetchall()
            scopes = db.execute("SELECT * FROM aethyros_policy_active ORDER BY scope").fetchall()
            visible = access.scopes(db, principal)
        # 8.04: another principal sees which version is active only in the scopes it may use.
        return {"policies": [public(r) for r in rows],
                "active": [public(s) for s in scopes if visible is None or s["scope"] in visible]}

    def readable(scope, principal):
        with store.connect() as db:
            allowed = access.check(db, principal, scope, "read")
        if not allowed:
            raise HTTPException(404, "unknown policy scope")

    @api.get("/v1/policies/active")
    def active_policy(scope: str = Query("default", pattern=r"^[\w.:-]{1,100}$"), principal: str = Depends(authenticate)):
        readable(scope, principal)
        with store.connect() as db:
            row = policy.active(db, scope)
        return public(row) or {"scope": scope, "policy_key": None, "default": policy.DEFAULT}

    @api.get("/v1/policies/history")
    def policy_history(scope: str = Query("default", pattern=r"^[\w.:-]{1,100}$"), principal: str = Depends(authenticate)):
        # The scope's activation stack, oldest first; rollback pops it.
        readable(scope, principal)
        with store.connect() as db:
            rows = db.execute("SELECT seq, policy_key, at FROM aethyros_policy_history WHERE scope=%s ORDER BY seq", (scope,)).fetchall()
        return {"scope": scope, "history": [public(r) for r in rows]}

    # ---- 8.04 · scope permissions (owner-only changes, append-only audit) -------------------------------------------

    class Grant(BaseModel):
        model_config = ConfigDict(extra="forbid")
        actor: str = Field(min_length=1, max_length=200)

    @api.get("/v1/scopes")
    def scope_listing(principal: str = Depends(authenticate)):
        with store.connect() as db:
            if principal != "local":
                return {"principal": principal, "scopes": sorted(access.scopes(db, principal))}
            body = access.listing(db)
        return {"principal": principal, "principals": sorted(principals.values()),
                "grants": [public(g) for g in body["grants"]], "audit": [public(a) for a in body["audit"]]}

    @api.put("/v1/scopes/{scope}/grants/{grantee}")
    def scope_grant(scope: str, grantee: str, request: Grant,
                    principal: str = Depends(throttle("admin"))):
        owned(principal)
        if not re.fullmatch(r"[\w.:-]{1,100}", scope):
            raise HTTPException(422, "invalid scope")
        try:
            with store.connect() as db:
                return access.grant(db, who(request.actor, principal), scope, grantee, set(principals.values()))
        except ValueError as error:
            raise HTTPException(422, str(error)) from None

    @api.delete("/v1/scopes/{scope}/grants/{grantee}")
    def scope_revoke(scope: str, grantee: str, actor: str = Query(..., min_length=1, max_length=200),
                     principal: str = Depends(throttle("admin"))):
        owned(principal)
        with store.connect() as db:
            return access.revoke(db, who(actor, principal), scope, grantee)

    # ---- Priority 3 · evaluation inputs and server-side evaluation --------------------------------------------------

    @api.put("/v1/evaluation-inputs/{kind}", status_code=201)
    async def evaluation_input(kind: str, request: Request, actor: str = Query(..., min_length=1, max_length=200),
                               principal: str = Depends(throttle("evaluation"))):
        # The exact bytes are stored under their SHA-256 and never change; the hash is how an evaluation names them.
        owned(principal)
        raw = await request.body()
        try:
            with store.connect() as db:
                return recompute.store_input(db, who(actor, principal), kind, raw)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None

    class EvaluationRequest(BaseModel):
        model_config = ConfigDict(extra="forbid")
        actor: str = Field(min_length=1, max_length=200)
        declaration: str = Field(pattern="^[0-9a-f]{64}$")
        items: str = Field(pattern="^[0-9a-f]{64}$")
        training_runs: list[Annotated[str, Field(pattern="^[0-9a-f]{64}$")]] = Field(min_length=1, max_length=16)
        holdout_runs: str = Field(pattern="^[0-9a-f]{64}$")
        rubric_patch: str | None = Field(None, pattern="^[0-9a-f]{64}$")

    @api.post("/v1/policies/{key}/evaluate")
    def policy_evaluate(key: str, request: EvaluationRequest, principal: str = Depends(throttle("evaluation"))):
        """The service computes the evaluation itself from stored inputs named by hash (no model call)."""
        owned(principal)
        refs = request.model_dump(exclude={"actor"})
        refused = None
        try:
            with store.connect() as db:
                try:
                    row = recompute.evaluate(db, key, who(request.actor, principal), refs)
                except recompute.Refused as error:
                    refused = str(error)      # the refusal's audit row commits; the policy is unchanged
        except PermissionError as error:
            raise HTTPException(409, str(error)) from None
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        if refused:
            raise HTTPException(422, f"evaluation refused: {refused}")
        if row is None:
            raise HTTPException(404, "unknown policy")
        return public(row)

    @api.get("/v1/policies/{key}")
    def policy_detail(key: str, principal: str = Depends(authenticate)):
        with store.connect() as db:
            row = policy.get(db, key)
            audit = db.execute("SELECT action, actor, scope, from_state, to_state, detail, at FROM aethyros_policy_audit "
                               "WHERE policy_key=%s ORDER BY id", (key,)).fetchall()
        if row is None:
            raise HTTPException(404, "unknown policy")
        body = {**public(row), "audit": [public(a) for a in audit]}
        if principal != "local":
            # Per-item evaluation results and training references are the owner's; others see the mapping and states.
            body.pop("evaluation", None)
            body.pop("training", None)
        return body

    @api.post("/v1/policies", status_code=201)
    def policy_create(draft: PolicyDraft, principal: str = Depends(throttle("admin"))):
        owned(principal)
        return public(guarded(lambda db: policy.create(db, who(draft.actor, principal), draft.name, draft.mapping,
                                                           rationale=draft.rationale, training=draft.training)))

    @api.post("/v1/policies/{key}/evaluation")
    def policy_evaluation(key: str, decision: PolicyDecision, principal: str = Depends(authenticate)):
        # The authorized evaluation job: the owner submits the guardrail report produced offline from stored runs.
        owned(principal)
        if not policy.submitted_allowed():
            # Phase 8: the service computes evaluations itself; a submitted report is not accepted.
            raise HTTPException(410, "submit the inputs and POST /v1/policies/{key}/evaluate; the service computes the report")
        if not decision.report or "passed" not in decision.report or "guardrails" not in decision.report:
            raise HTTPException(422, "an evaluation report with guardrails is required")
        # Trust model: the report is produced offline by qa/policy_learn.py from hashed inputs and submitted by the
        # owner; it must name this policy's exact mapping. A model, task or document has no route to this call.
        return public(guarded(lambda db: policy.record_evaluation(db, key, who(decision.actor, principal), decision.report)))

    @api.post("/v1/policies/{key}/approve")
    def policy_approve(key: str, decision: PolicyDecision, principal: str = Depends(throttle("admin"))):
        owned(principal)
        return public(guarded(lambda db: policy.approve(db, key, who(decision.actor, principal), decision.rationale)))

    @api.post("/v1/policies/{key}/reject")
    def policy_reject(key: str, decision: PolicyDecision, principal: str = Depends(authenticate)):
        owned(principal)
        return public(guarded(lambda db: policy.reject(db, key, who(decision.actor, principal), decision.rationale)))

    @api.post("/v1/policies/{key}/activate")
    def policy_activate(key: str, decision: PolicyDecision, principal: str = Depends(throttle("admin")),
                        idempotency_key: Annotated[str | None, Header(max_length=128)] = None):
        owned(principal)
        return guarded(lambda db: policy.activate(db, key, decision.scope, who(decision.actor, principal), decision.confirm,
                                                  idempotency_key))

    @api.post("/v1/policies/rollback")
    def policy_rollback(decision: PolicyDecision, principal: str = Depends(throttle("admin")),
                        idempotency_key: Annotated[str | None, Header(max_length=128)] = None):
        owned(principal)
        return guarded(lambda db: policy.rollback(db, decision.scope, who(decision.actor, principal), idempotency_key))

    @api.post("/v1/tasks/{id}/cancel")
    async def cancel(id:str, principal:str=Depends(authenticate)):
        require(id, principal)
        if store.update(id,"CANCELLED"):
            if job := running.get(id):
                job.cancel()
        return {"status":require(id, principal)["status"]}
    return api

