"""duo-v1 with scripted models (MOCK generate for both X and Y) and a MOCK search: the worker loop, the
signal layer, Aethyros's lenses, binding directives, pauses, demotion of X, and the release gate."""
import asyncio
import time

import pytest

from aethyros import brain, retrieval, signals, worker
from aethyros.contracts import Source, Task
from aethyros.control import REGISTRY

Y = {"providerID": "p", "modelID": "worker"}
X = {"providerID": "p", "modelID": "brain"}


def step(action, thought="t", **kw):
    return worker.Step(thought=thought, action=action, **kw)


def iv(action, message="", **kw):
    return brain.Intervention(action=action, message=message, **kw)


class Models:
    """Scripted outputs: worker steps in order; Aethyros outputs per lens (a list consumed in order, or one value)."""
    def __init__(self, steps, lenses=None):
        self.steps, self.lenses, self.calls = list(steps), dict(lenses or {}), []

    async def __call__(self, schema, instruction, prior=None, *, node=None, model=None, sources=None, **_):
        self.calls.append((node, prior, model))
        if node.startswith("worker_"):
            await asyncio.sleep(0.01)      # the worker is slower than Aethyros's brain: X's notes land in time
            out = self.steps.pop(0)
            return out(prior) if callable(out) else out
        lens = node.removeprefix("aethyros_")
        out = self.lenses[lens]
        if isinstance(out, list):
            out = out.pop(0) if len(out) > 1 else out[0]
        return out(prior) if callable(out) else out


def run(models, objective="What is 6 times 7?", allowance=10, pages=None, during=None):
    task = Task(objective=objective, model=Y, brain=X, strategy="duo", max_dispatches=allowance,
                retrieval={"search": True, "urls": True})
    notes, added = [], []

    async def acquire(t, want):
        got = retrieval.Acquired()
        for i, text in enumerate((pages or {}).get(tuple(want["queries"]), []), len(t.sources) + 1):
            got.sources.append(Source(id=f"ref-{i}", text=text))
            got.records.append({"source_id": f"ref-{i}", "text": text, "sha256": str(i), "uri": f"https://e.org/{i}",
                                "title": f"page {i}", "evidence_type": "reference_search", "retrieved_at": "t"})
            got.outcomes.append({"status": "fetched", "uri": f"https://e.org/{i}"})
        return got

    async def main():
        job = asyncio.create_task(worker.run(task, "t1", generate=models, note=lambda k, d: notes.append((k, d)),
                                             acquire=acquire, add_evidence=added.extend,
                                             remaining=lambda: allowance - len(models.calls),
                                             deadline=time.monotonic() + 30))
        if during:
            # The scripted user acts while the task runs; a test fails rather than hangs if the moment never comes.
            await asyncio.wait_for(during(notes), 5)
        return await asyncio.wait_for(job, 10)
    answer, details = asyncio.run(main())
    return answer, details, notes, added


def kinds(notes):
    return [k for k, _ in notes]


def test_easy_task_costs_one_worker_step_and_one_gate():
    models = Models([step("answer", answer="42", claims=[{"statement": "6 x 7 = 42", "basis": "model_knowledge"}])],
                    {"gate": iv("release", "Correct.")})
    answer, details, notes, _ = run(models)
    assert [c[0] for c in models.calls] == ["worker_1", "aethyros_gate"] and models.calls[1][2].modelID == "brain"
    assert answer.answer == "42" and answer.findings[0].status == "inferred"
    assert answer.findings[0].limitations == ["From the model's own knowledge"] and details["interventions"] == 1
    assert "duo.step" in kinds(notes) and "duo.intervention" in kinds(notes) and "t1" not in REGISTRY


def test_computed_claims_are_supported_by_the_sandbox_record():
    models = Models([step("compute", program="result = 6 * 7"),
                     step("answer", answer="42", claims=[{"statement": "6 x 7 = 42", "basis": "computed", "refs": ["step-1"]}])],
                    {"gate": iv("release")})
    answer, details, notes, added = run(models)
    assert added[0]["source_id"] == "step-1" and added[0]["evidence_type"] == "deterministic_computation"
    assert answer.findings[0].status == "supported" and answer.findings[0].evidence_refs == ["step-1"]


def test_fabricated_citations_are_caught_by_code_before_the_gate():
    models = Models([step("answer", answer="42", claims=[{"statement": "x", "basis": "fetched", "refs": ["ref-9"]}]),
                     lambda prior: step("answer", answer="42", claims=[{"statement": "x", "basis": "model_knowledge"}])
                     if "ref-9" in " ".join(prior["aethyros_notes"]) else pytest.fail("note not delivered")],
                    {"gate": iv("release")})
    answer, details, notes, _ = run(models)
    assert ("duo.rule", {"rule": "unknown_refs", "step": 1, "refs": ["ref-9"]}) in notes
    assert [c[0] for c in models.calls] == ["worker_1", "worker_2", "aethyros_gate"] and details["blocks"] == 1


def test_a_suspected_contradiction_goes_to_aethyros_which_judges_it():
    """Live run 2026-12-09: a claim mentioned the monthly payment while citing the total-interest computation; a code
    rule took that for a contradiction. The suspicion now goes to X's gate, which decides."""
    models = Models([step("compute", program="result = 6 * 7\nprint(result)"),
                     step("answer", answer="41", claims=[{"statement": "6 x 7 = 41", "basis": "computed", "refs": ["step-1"]}]),
                     lambda prior: step("answer", answer="42", acknowledgement="ok: fixed",
                                        claims=[{"statement": "6 x 7 = 42", "basis": "computed", "refs": ["step-1"]}])
                     if prior["aethyros_directive"] else pytest.fail("directive missing")],
                    {"gate": [iv("block", "step-1 computed 42, not 41."), iv("release")]})
    answer, details, notes, added = run(models)
    assert added[0]["source_id"] == "step-1"                      # print() in the program is accepted
    gate = [d for k, d in notes if k == "duo.signal" and d["lens"] == "gate"]
    assert "check this claim" in gate[0]["reason"] and "check this claim" not in gate[1]["reason"]
    assert answer.answer == "42" and details["blocks"] == 1


def test_worker_outage_releases_the_proposal_with_the_limit_stated(monkeypatch):
    from aethyros.engine import ProviderFailure
    monkeypatch.setattr(worker, "WORKER_RETRY_SECONDS", 0.01)

    def down(prior):
        raise ProviderFailure("provider_overloaded")
    models = Models([step("answer", answer="Paris is in Italy"), down, down],
                    {"gate": iv("block", "Paris is in France.")})
    answer, details, notes, _ = run(models)
    assert answer.answer == "Paris is in Italy" and "stopped responding" in answer.uncertainties[-1]
    assert kinds(notes).count("duo.worker_unavailable") == 1


def test_stuck_worker_gets_a_binding_directive_and_must_acknowledge_it():
    same = step("search", queries=["zzz unknown"])
    seen = []

    def after(prior):
        seen.append(prior["aethyros_directive"])
        if prior["aethyros_directive"]:
            return step("answer", answer="done", acknowledgement="ok: switching to computation")
        return step("search", queries=["zzz unknown"])
    models = Models([same, same, after, after, after], {"stuck": iv("instruct", "Stop searching; compute it."),
                                                        "gate": iv("release")})
    answer, details, notes, _ = run(models)
    assert ("duo.signal", {"lens": "stuck", "reason": "step 2 repeats step 1 exactly"}) in notes
    assert "Stop searching; compute it." in seen and "duo.acknowledged" in kinds(notes) and answer.answer == "done"


def test_an_ignored_directive_pauses_the_worker_until_the_user_resumes():
    def ignores(prior):
        return step("answer", answer="still searching") if prior["aethyros_directive"] else step("search", queries=["qq"])

    async def user(notes):
        while "duo.paused" not in kinds(notes):
            await asyncio.sleep(0.01)
        REGISTRY["t1"].resume("user", "overruled")
    models = Models([step("search", queries=["qq"]), step("search", queries=["qq"]), ignores, ignores,
                     step("answer", answer="final")],
                    {"stuck": iv("instruct", "Answer now."), "gate": iv("release")})
    answer, details, notes, _ = run(models, during=user)
    paused = dict(notes)["duo.paused"]
    assert paused["by"] == "aethyros rules" and paused["instruction"] == "Answer now."
    assert ("duo.resumed", {"by": "user", "how": "overruled"}) in notes and answer.answer == "final"
    skipped = [d for k, d in notes if k == "duo.step" and d["result"].startswith("not executed")]
    assert len(skipped) == 1 and skipped[0]["action"] == "answer"   # the ignoring answer never reached the gate


def test_invalid_brain_actions_demote_aethyros_to_observer():
    models = Models([step("search", queries=["qq"]), step("search", queries=["qq"]), step("search", queries=["rr"]),
                     step("search", queries=["ss"]), step("answer", answer="a")],
                    {"stuck": iv("release", "not allowed here"), "gate": iv("release")})
    answer, details, notes, _ = run(models, pages={("rr",): ["x"]})
    assert details["brain_demoted"] and "duo.demoted" in kinds(notes)
    assert "aethyros_gate" not in [c[0] for c in models.calls] and any("demoted" in u for u in answer.uncertainties)


def test_gate_block_sends_a_directive_then_releases():
    models = Models([step("answer", answer="Paris is in Italy"),
                     lambda prior: step("answer", answer="Paris is in France", acknowledgement="ok")],
                    {"gate": [iv("block", "Paris is in France; fix it."), iv("release")]})
    answer, details, *_ = run(models)
    assert answer.answer == "Paris is in France" and details["blocks"] == 1


def test_gate_question_to_the_user_reaches_the_worker():
    async def user(notes):
        while "duo.question" not in kinds(notes):
            await asyncio.sleep(0.01)
        REGISTRY["t1"].reply("metric units")
    models = Models([step("answer", answer="5 miles"),
                     lambda prior: step("answer", answer="8 km") if any("metric" in m for m in prior["user_messages"])
                     else pytest.fail("answer not delivered")],
                    {"gate": [iv("ask_user", "Which units?", options=["metric units", "imperial units"]), iv("release")]})
    answer, *_ = run(models, during=user)
    assert answer.answer == "8 km"


def test_user_message_to_aethyros_wakes_the_user_lens():
    async def user(notes):
        while "duo.step" not in kinds(notes):
            await asyncio.sleep(0.005)
        REGISTRY["t1"].message("make it shorter", "aethyros")
    models = Models([step("search", queries=["qq"]), step("search", queries=["rr"]),
                     lambda prior: step("answer", answer="short") if "Be brief." in prior["aethyros_notes"] else step("search", queries=["tt"]),
                     step("answer", answer="short")],
                    {"user": iv("note", "Be brief."), "gate": iv("release")})
    answer, details, notes, _ = run(models, during=user)
    assert ("duo.user_message", {"to": "aethyros", "text": "make it shorter"}) in notes and "aethyros_user" in [c[0] for c in models.calls]


def test_budget_runs_out_with_an_honest_release():
    models = Models([step("search", queries=[f"q{i}"]) for i in range(6)], {"budget": iv("none"), "stuck": iv("none")})
    answer, details, notes, _ = run(models, allowance=4)
    assert "ran out" in answer.uncertainties[-1] and answer.answer.startswith("Aethyros stopped")


def test_null_list_fields_read_as_empty():
    raw = '{"thought": "t", "action": "answer", "answer": "a", "queries": null, "claims": null, "program": null}'
    assert worker.Step.model_validate_json(raw).queries == [] and worker.Step.model_validate_json(raw).claims == []
    got = brain.Intervention.model_validate_json('{"action": "none", "message": null, "options": null, "restrict": null}')
    assert got.options == [] and got.message == ""


def test_signals_unit():
    assert signals.unknown_refs({"claims": [{"refs": ["a", "b"]}]}, {"a"}) == ["b"]
    assert signals.contradiction({"claims": [{"basis": "computed", "refs": ["step-1"], "statement": "it is 41"}]}, {"step-1": 42.0})
    assert not signals.contradiction({"claims": [{"basis": "computed", "refs": ["step-1"], "statement": "it is 42"}]}, {"step-1": 42.0})
    assert brain.check("gate", iv("instruct", "x")) and brain.check("stuck", iv("ask_user", "q")) and not brain.check("gate", iv("release"))
