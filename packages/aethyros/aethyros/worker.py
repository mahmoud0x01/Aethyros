"""Duo strategy (duo-v1): Y, the worker, solves the task step by step inside Aethyros; X, Aethyros's brain,
supervises through lenses woken by the signal layer; the runtime (control.py) enforces X's and the user's authority.

Y's step is one model call returning a typed Step (thought + one action: compute, search or answer). Aethyros executes
the action, records the result, checks the step with code (signals.py), and wakes X in parallel only when a lens is
needed. Y never waits for X except at the release gate, a pause, or a question to the user.
"""
import asyncio
import hashlib
import time
from typing import Annotated, ClassVar, Literal

from pydantic import Field, StringConstraints, model_validator

from . import brain, retrieval, sandbox, signals
from .contracts import Answer, Contract, Finding, Identifier, Text
from .control import REGISTRY, Control
from .engine import InvalidOutput, ProviderFailure

VERSION = "duo-v1"
Query = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1500)]
Basis = Literal["model_knowledge", "computed", "fetched", "tool_result", "user"]


class Claim(Contract):
    statement: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    basis: Basis
    refs: list[Identifier] = Field(default_factory=list, max_length=8)


class Step(Contract):
    """Models often send null for list fields they do not use; null is read as empty (live run 2026-12-09)."""
    FRAME: ClassVar[str] = "agent"

    @model_validator(mode="before")
    @classmethod
    def nulls(cls, data):
        if isinstance(data, dict):
            data = {**data, **{k: [] for k in ("queries", "claims") if data.get(k, ...) is None}}
        return data
    thought: Short = Field(description="Brief reasoning for this step")
    action: Literal["compute", "search", "answer"]
    program: str | None = Field(None, max_length=4000, description="compute: plain Python, arithmetic and math only, no imports, assigns result")
    queries: list[Query] = Field(default_factory=list, max_length=3, description="search: up to 3 short web search queries")
    answer: Text | None = Field(None, description="answer: the final answer to the objective")
    claims: list[Claim] = Field(default_factory=list, max_length=16, description="answer: the key claims, each with its basis and ids")
    acknowledgement: Annotated[str, StringConstraints(strip_whitespace=True, max_length=600)] | None = Field(
        None, description="Only when aethyros_directive is set: 'ok: <what you will do>' or 'objection: <reason>'")


WORKER = ("You are the worker inside Aethyros. Solve the objective step by step; each reply is one step: a short thought "
          "and one action. compute: give program, plain Python using only arithmetic and the math module (no imports), "
          "assigning the final number to result; Aethyros runs it and shows the result as step-N. search: give up to 3 "
          "short web search queries naming the specific subject; Aethyros returns pages as records ref-N. answer: give the "
          "final answer. You may use your own knowledge. With an answer, list its key claims, each with its basis: "
          "model_knowledge, computed or fetched (cite the step-N or ref-N ids it rests on), tool_result, or user. Never "
          "cite an id you were not given. Aethyros supervises you: aethyros_notes are advice; aethyros_directive is binding: "
          "start acknowledgement with 'ok:' and follow it, or with 'objection:' and a reason. user_messages come from "
          "the user. Do not use unavailable_actions.")
MAX_BLOCKS = 2
WORKER_RETRY_SECONDS = 15   # a worker call that failed at the provider is tried once more after this wait


def history(steps):
    return [{"step": f"step-{s['n']}", "action": s["action"], "input": str(s["input"])[:800],
             "result": str(s["result"])[:1500]} for s in steps[-10:]]


def finding(claim, known):
    refs = [r for r in claim["refs"] if r in known]
    grounded = claim["basis"] in ("computed", "fetched", "tool_result") and refs
    limitations = [] if grounded else ["From the model's own knowledge"] if claim["basis"] == "model_knowledge" else []
    return Finding(statement=claim["statement"], status="supported" if grounded else "inferred",
                   evidence_refs=refs if grounded else [], limitations=limitations)


async def run(task, task_id, *, generate, note, acquire, add_evidence, remaining, deadline):
    control = REGISTRY[task_id] = Control(note)
    try:
        return await _run(task, control, generate, note, acquire, add_evidence, remaining, deadline)
    finally:
        REGISTRY.pop(task_id, None)


async def _run(task, control, generate, note, acquire, add_evidence, remaining, deadline):
    steps, sources = [], list(task.sources)
    known = {s.id for s in task.sources}
    computed, fired, pending = {}, set(), set()
    limitations, blocks, interventions = [], 0, 0
    x_model = task.brain or task.model

    async def consult(lens, reason, proposed=None):
        nonlocal interventions
        note("duo.signal", {"lens": lens, "reason": reason})
        try:
            iv = await generate(brain.Intervention, brain.LENSES[lens][0],
                                brain.digest(task, steps, list(control.user_to_aethyros), proposed),
                                node=f"aethyros_{lens}", model=x_model,
                                sources=sources if lens in ("epistemic", "gate") else [])
        except asyncio.CancelledError:
            raise
        except Exception as error:        # X unavailable: Y continues under the code rules
            note("duo.brain_unavailable", {"lens": lens, "error_type": type(error).__name__, "detail": str(error)[:120]})
            return None
        if problem := brain.check(lens, iv):
            control.violation(lens, problem)
            return None
        interventions += iv.action != "none"
        note("duo.intervention", {"lens": lens, **iv.model_dump()})
        return iv

    def apply(iv, step_n):
        if iv is None or iv.action == "none":
            return
        if iv.restrict:
            control.restricted |= set(iv.restrict)
        if iv.action == "note":
            control.add_note(iv.message)
        elif iv.action == "instruct":
            control.instruct(iv.message, "aethyros", step_n)
        elif iv.action == "pause":
            control.pause(iv.reason or "Aethyros paused the worker", "aethyros", instruction=iv.message, step=step_n)
        elif iv.action == "stop":
            control.stop(iv.message or iv.reason, "aethyros")

    def spawn(lens, reason, step_n):
        async def job():
            apply(await consult(lens, reason), step_n)
        handle = asyncio.create_task(job())
        pending.add(handle)
        handle.add_done_callback(pending.discard)

    control.aethyros_hook = lambda text: spawn("user", f"the user wrote to Aethyros: {text[:300]}", len(steps))

    def release(step, extra=()):
        claims = step["claims"] if step else []
        text = step["answer"] if step else "Aethyros stopped before the worker produced an answer."
        answer = Answer(answer=text, findings=[finding(c, known) for c in claims][:24],
                        uncertainties=[*limitations, *extra][:24])
        details = {"version": VERSION, "steps": len(steps), "interventions": interventions,
                   "brain": x_model.model_dump(), "brain_demoted": control.demoted,
                   "violations": control.violations, "blocks": blocks}
        return answer, details

    proposal = None
    try:
        while True:
            if control.stopped:
                return release(proposal, [f"Stopped by {control.stopped['by']}: {control.stopped['reason']}"])
            await control.wait_if_paused(deadline)
            if control.stopped:
                continue
            reserve = 0 if control.demoted else 1
            if remaining() - reserve < 1:
                return release(proposal, ["The call budget ran out before a released answer."])
            n = len(steps) + 1
            inbox = control.inbox()
            delivered = control.directive       # the directive Y sees in this step (a newer one may arrive meanwhile)
            try:
                step = await generate(Step, WORKER, {"steps": history(steps), **inbox}, node=f"worker_{n}", sources=sources)
            except (ProviderFailure, InvalidOutput) as error:
                # The worker's provider failed (after the engine's own retry). Wait once and try again; if that fails
                # too, release the answer the worker already proposed, with the limit stated, or stop honestly.
                note("duo.worker_unavailable", {"step": n, "error_type": type(error).__name__, "detail": str(error)[:120]})
                if remaining() - reserve >= 1 and time.monotonic() + WORKER_RETRY_SECONDS < deadline:
                    await asyncio.sleep(WORKER_RETRY_SECONDS)
                    try:
                        step = await generate(Step, WORKER, {"steps": history(steps), **inbox}, node=f"worker_{n}", sources=sources)
                    except (ProviderFailure, InvalidOutput):
                        step = None
                else:
                    step = None
                if step is None:
                    if proposal is not None:
                        return release(proposal, ["The worker's model stopped responding before Aethyros finished reviewing this answer."])
                    raise

            # Binding directives: acknowledged, objected to, or ignored (which pauses the worker).
            if delivered is not None:
                ack = (step.acknowledgement or "").strip()
                current = control.directive is delivered
                if ack.lower().startswith("ok"):
                    note("duo.acknowledged", {"step": n, "text": ack[:300]})
                    if current:
                        control.directive = None
                elif ack.lower().startswith("objection"):
                    note("duo.objection", {"step": n, "text": ack[:300]})
                    control.add_note("Your objection was recorded; Aethyros will review it.")
                    if current:
                        control.directive = None
                    if not control.demoted:
                        spawn("stuck", f"the worker objected to a directive: {ack[:200]}", n)
                elif current:
                    # A step that ignores a binding directive is not executed; the worker waits for the user or the
                    # pause timeout, then gets the directive again.
                    control.pause("The worker ignored a binding directive", "aethyros rules",
                                  instruction=delivered["text"], step=n)
                    steps.append({"n": n, "thought": step.thought, "action": step.action, "input": None, "ok": False,
                                  "result": "not executed: ignored a binding directive", "claims": [], "answer": None})
                    note("duo.step", {"n": n, "thought": step.thought[:600], "action": step.action, "input": "",
                                      "ok": False, "result": "not executed: ignored a binding directive", "claims": 0})
                    continue

            action, ok, result, input_ = step.action, True, None, None
            if action in control.restricted:
                ok, result, input_ = False, f"action {action} is unavailable: Aethyros took it away", action
            elif action == "compute":
                input_ = step.program or ""
                ran = await asyncio.to_thread(sandbox.run, input_) if input_ else {"error": "no program"}
                ok = "result" in ran
                result = ran.get("result") if ok else f"error: {ran.get('error')}"
                if ok:
                    sid = f"step-{n}"
                    computed[sid] = ran["result"]
                    known.add(sid)
                    record = f"Deterministic computation ({sandbox.VERSION}). Program:\n{input_}\nResult: {ran['result']!r}"
                    add_evidence([{"source_id": sid, "text": record, "evidence_type": "deterministic_computation",
                                   "uri": "sandbox", "sha256": hashlib.sha256(record.encode()).hexdigest(), "title": None}])
            elif action == "search":
                input_ = list(step.queries)
                got = await acquire(task.model_copy(update={"sources": sources}),
                                    {"links": [], "search": True, "queries": input_, "reason": "worker_search",
                                     "version": retrieval.VERSION})
                for outcome in got.outcomes:
                    note("evidence." + outcome["status"], outcome)
                if got.records:
                    add_evidence(got.records)
                    sources += got.sources
                    known |= {s.id for s in got.sources}
                ok = bool(got.records)
                result = [{"id": r["source_id"], "title": r.get("title"), "uri": r.get("uri")} for r in got.records] or "no relevant pages"
            else:
                input_ = (step.answer or "")[:300]
                result = "proposed final answer"
            record = {"n": n, "thought": step.thought, "action": action, "input": input_, "ok": ok, "result": result,
                      "claims": [c.model_dump() for c in step.claims], "answer": step.answer}
            steps.append(record)
            note("duo.step", {"n": n, "thought": step.thought[:600], "action": action, "input": str(input_)[:600],
                              "ok": ok, "result": str(result)[:600], "claims": len(step.claims)})

            # Code rules first: fabricated citations never reach X or the user unflagged.
            if bad := signals.unknown_refs(record, known):
                note("duo.rule", {"rule": "unknown_refs", "step": n, "refs": bad})
                control.add_note(f"Step {n} cites ids that do not exist ({', '.join(bad)}). Cite only ids Aethyros gave you, "
                                 "or mark the claim model_knowledge.")
                if action == "answer":
                    blocks += 1
                    if blocks > MAX_BLOCKS:
                        return release(record, ["Some claims cited sources that do not exist; those citations were removed."])
                    continue

            if action != "answer":
                for lens, why in signals.detect(steps, known=known, computed=computed, used=task.max_dispatches - remaining(),
                                                allowance=task.max_dispatches, fired=fired):
                    if not control.demoted:
                        spawn(lens, why, n)
                continue

            # The release gate: X judges the proposed answer (code rules only when X is demoted or unavailable). A
            # possible mismatch between a computed claim and its computation is flagged to X, which judges it: a claim
            # can mention intermediate numbers that are not the computation's result.
            proposal = record
            said = signals.contradiction(record, computed)
            if control.demoted:
                return release(record, ["Aethyros's brain was demoted during this task; released under code rules only."]
                               + ([f"A computed claim may not match its computation: {said[:200]}"] if said else []))
            iv = await consult("gate", "the worker proposed a final answer" + (f"; check this claim against the computation it cites: {said[:200]}" if said else ""),
                               proposed=step.answer)
            if iv is None:
                return release(record, ["The release gate could not run; the answer was not reviewed by Aethyros."])
            if iv.action == "release":
                return release(record)
            if iv.action == "ask_user":
                control.ask(iv.message, list(iv.options))
                answer = await control.wait_for_answer(deadline)
                if not answer:
                    return release(record, ["Aethyros asked you a question that went unanswered: " + iv.message[:200]])
                control.user_to_worker.append(f"The user answered Aethyros's question ('{iv.message[:200]}'): {answer}")
                continue
            blocks += 1
            if blocks > MAX_BLOCKS:
                return release(record, ["Aethyros did not approve this answer: " + iv.message[:300]])
            control.instruct(iv.message, "aethyros", n)
    finally:
        for handle in list(pending):
            handle.cancel()
