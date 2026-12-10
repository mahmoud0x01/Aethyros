"""cascade.run with a scripted model (MOCK generate) and a MOCK evidence fetcher: which checks run, how many calls."""
import asyncio

import pytest

from aethyros import adaptive, cascade, retrieval
from aethyros.contracts import Answer, Source, Task

MODEL = {"providerID": "p", "modelID": "m"}


def first(answer, confidence=0.9, needs=False, queries=(), program=None):
    return cascade.FirstPass(answer=answer, findings=[], uncertainties=[], confidence=confidence,
                             needs_information=needs, search_queries=list(queries), program=program)


class Model:
    """Returns scripted outputs per node; records every call."""
    def __init__(self, **script):
        self.script, self.calls = script, []

    async def __call__(self, schema, instruction, prior=None, *, node=None, sources=None, **_):
        self.calls.append((node, prior, [s.id for s in sources] if sources else None))
        out = self.script[node]
        return out(prior) if callable(out) else out


def run(objective, model, records=(), search=True):
    task = Task(objective=objective, model=MODEL, strategy="cascade", max_dispatches=8,
                retrieval={"search": search, "urls": True})
    profile = adaptive.classify(task)
    notes, added, wanted_calls = [], [], []

    async def acquire(t, want):
        wanted_calls.append(want)
        got = retrieval.Acquired()
        for i, text in enumerate(records, 1):
            got.sources.append(Source(id=f"ref-{i}", text=text))
            got.records.append({"source_id": f"ref-{i}", "text": text, "sha256": "x", "evidence_type": "reference_search",
                                "uri": f"https://example.org/{i}", "title": None, "retrieved_at": "t"})
            got.outcomes.append({"status": "fetched", "kind": "reference", "uri": f"https://example.org/{i}"})
        return got

    result = asyncio.run(cascade.run(task, profile, generate=model, note=lambda k, d: notes.append((k, d)),
                                     add_evidence=added.extend, acquire=acquire, wanted=retrieval.wanted,
                                     decide=lambda *a: None))
    return result, notes, added, wanted_calls


MORTGAGE = ("A $250,000 mortgage has a 6% annual interest rate, compounded monthly, and is repaid in equal monthly "
            "payments over 30 years. What is the monthly payment in dollars?")
PROGRAM = "P=250000\nr=0.06/12\nn=360\nresult=P*r/(1-(1+r)**-n)"


def test_confident_simple_answer_costs_one_call_and_no_checks():
    model = Model(first_pass=first("Canberra is the capital of Australia."))
    (answer, details, limits), notes, added, wanted = run("What is the capital of Australia?", model)
    assert len(model.calls) == 1 and details["checks"] == [] and details["verified_by"] is None and not wanted
    assert answer.answer.startswith("Canberra")


def test_numeric_answer_verified_by_execution_without_a_second_call_and_never_searched():
    model = Model(first_pass=first("The payment is $1,498.88.", program=PROGRAM, needs=True, queries=["mortgage"]))
    (answer, details, limits), notes, added, wanted = run(MORTGAGE, model)
    assert len(model.calls) == 1 and details["verified_by"] == "execution" and not wanted
    assert added and added[0]["source_id"] == "computation-1" and added[0]["evidence_type"] == "deterministic_computation"
    assert answer.findings[-1].evidence_refs == ["computation-1"] and answer.findings[-1].status == "observed"


def test_disagreement_with_execution_costs_one_repair_then_execution_decides():
    model = Model(first_pass=first("The payment is $1,600.", program=PROGRAM),
                  repair=lambda prior: first("Corrected: $1,498.88.", program=PROGRAM))
    (answer, details, limits), notes, *_ = run(MORTGAGE, model)
    assert [c[0] for c in model.calls] == ["first_pass", "repair"]
    assert model.calls[1][1]["executed_result"] == pytest.approx(1498.876, rel=1e-4)
    assert details["verified_by"] == "execution" and "1,498.88" in answer.answer and not limits


def test_broken_program_is_reported_not_trusted():
    model = Model(first_pass=first("About 1500.", program="import os\nresult=1"),
                  repair=lambda prior: first("Still about 1500.", program=None))
    (answer, details, limits), *_ = run(MORTGAGE, model)
    assert model.calls[1][1]["execution_error"] == "refused_node_Import"
    assert details["verified_by"] is None and any("could not be executed" in l for l in limits)


def test_missing_facts_fetch_evidence_with_the_models_queries_and_answer_from_records():
    grounded = cascade.Grounded(answer="The Seattle Seahawks won Super Bowl LX.", uncertainties=[], settled=True,
                                findings=[{"statement": "Seattle won.", "status": "supported", "evidence_refs": ["ref-1"]}])
    model = Model(first_pass=first("I don't know.", confidence=0.2, needs=True, queries=["Super Bowl LX"]),
                  grounded=grounded)
    (answer, details, limits), notes, added, wanted = run("Which team won Super Bowl LX?", model,
                                                          records=["Super Bowl LX: Seattle Seahawks 29, Patriots 13."])
    assert wanted[0]["search"] and wanted[0]["queries"] == ["Super Bowl LX"]
    assert model.calls[1][0] == "grounded" and model.calls[1][2] == ["ref-1"]
    assert details["verified_by"] == "evidence" and answer.answer.startswith("The Seattle")


def test_records_that_do_not_settle_the_question_are_not_called_verified():
    """The 2026 Australian Open case: a fetched page is cited for a side fact, but the answer itself is unknown."""
    grounded = cascade.Grounded(answer="The records do not establish who won.", uncertainties=[], settled=False,
                                findings=[{"statement": "Sinner lost in the semifinals.", "status": "supported",
                                           "evidence_refs": ["ref-1"]}])
    model = Model(first_pass=first("Unknown.", confidence=0.0, needs=True, queries=["2026 Australian Open"]),
                  grounded=grounded)
    (answer, details, limits), notes, added, wanted = run("Who won the men's singles at the 2026 Australian Open?", model,
                                                          records=["2026 Australian Open. Sinner lost in the semifinals."])
    assert details["verified_by"] is None and any("did not settle" in l for l in limits)
    assert dict(notes)["cascade.grounded"] == {"settled": False, "cited": True} and len(wanted) == 1


def test_unsettled_records_get_one_more_search_round_with_the_models_queries():
    unsettled = cascade.Grounded(answer="Not in the records.", uncertainties=[], settled=False, findings=[],
                                 next_queries=["2026 Australian Open – Men's singles"])
    settled = cascade.Grounded(answer="Carlos Alcaraz won.", uncertainties=[], settled=True,
                               findings=[{"statement": "Alcaraz won the final.", "status": "observed", "evidence_refs": ["ref-1"]}])
    model = Model(first_pass=first("Unknown.", confidence=0.0, needs=True, queries=["2026 Australian Open"]),
                  grounded=unsettled, grounded_2=settled)
    pages = iter([["2026 Australian Open overview."], ["Men's singles final: Alcaraz defeated Sinner."]])
    task = Task(objective="Who won the men's singles at the 2026 Australian Open?", model=MODEL, strategy="cascade",
                max_dispatches=8, retrieval={"search": True, "urls": True})
    calls = []

    async def acquire(t, want):
        calls.append(want)
        got = retrieval.Acquired()
        n = len(t.sources)
        for i, text in enumerate(next(pages), n + 1):
            got.sources.append(Source(id=f"ref-{i}", text=text))
            got.records.append({"source_id": f"ref-{i}", "text": text, "sha256": str(i), "evidence_type": "reference_search",
                                "uri": f"https://example.org/{len(calls)}", "title": None, "retrieved_at": "t"})
        return got
    answer, details, limits = asyncio.run(cascade.run(task, adaptive.classify(task), generate=model, note=lambda k, d: None,
                                                      add_evidence=lambda r: None, acquire=acquire, wanted=retrieval.wanted,
                                                      decide=lambda *a: None))
    assert calls[1]["queries"] == ["2026 Australian Open – Men's singles"] and calls[1]["reason"] == "records_did_not_settle"
    assert [c[0] for c in model.calls] == ["first_pass", "grounded", "grounded_2"] and model.calls[2][2] == ["ref-1", "ref-2"]
    assert details["verified_by"] == "evidence" and "evidence_round_2" in details["checks"] and answer.answer.startswith("Carlos")


def test_passages_keep_the_introduction_and_add_the_paragraphs_that_answer():
    intro = "The 2026 Australian Open was a Grand Slam tennis tournament. Sinner lost in the semifinals."
    full = intro + "\n== Champions ==\n== Men's singles ==\nCarlos Alcaraz defeated Novak Djokovic in the men's singles final.\n" \
           "The weather in Melbourne was hot during the second week of the event overall.\n"
    text = retrieval.passages(intro, full, ["2026", "Australian", "Open", "men's", "singles", "final", "won"])
    assert text.startswith(intro) and "Carlos Alcaraz defeated" in text and "weather" not in text
    assert retrieval.passages(intro, "", ["Open"]) == intro


def test_low_confidence_short_answer_is_settled_by_majority_of_three_attempts():
    model = Model(first_pass=first("It takes 4 hours.", confidence=0.4),
                  sample_2=first("It takes 3 hours.", confidence=0.6), sample_3=first("3 hours.", confidence=0.7))
    (answer, details, limits), notes, *_ = run("Pipe A fills a tank in 6 hours and pipe B in 4; drain C empties it in 12. "
                                              "Starting empty with all open, how long until full? Give the number.", model, search=False)
    vote = dict(notes)["cascade.vote"]
    assert vote == {"attempts": 3, "agreeing": 2, "failed": 0}
    assert details["verified_by"] == "agreement" and answer.answer == "It takes 3 hours."


def test_three_different_answers_go_to_one_adjudication():
    model = Model(first_pass=first("1", confidence=0.3), sample_2=first("2", confidence=0.3),
                  sample_3=first("3", confidence=0.3),
                  adjudicate=Answer(answer="The answer is 2.", findings=[], uncertainties=[]))
    (answer, details, limits), *_ = run("Which is right, given these options? Pick one number.", model, search=False)
    assert model.calls[-1][0] == "adjudicate" and model.calls[-1][1]["candidates"] == ["1", "2", "3"]
    assert "adjudicate" in details["checks"] and any("disagreed" in l for l in limits)


def test_a_failed_sample_does_not_stop_the_vote():
    async def boom(prior=None):
        raise RuntimeError("provider")
    class Flaky(Model):
        async def __call__(self, schema, instruction, prior=None, *, node=None, **kw):
            if node == "sample_3":
                self.calls.append((node, prior, None))
                raise RuntimeError("provider dropped")
            return await super().__call__(schema, instruction, prior, node=node, **kw)
    model = Flaky(first_pass=first("5 requests.", confidence=0.5), sample_2=first("5 requests.", confidence=0.5))
    (answer, details, limits), notes, *_ = run("1,200 requests per minute, 250 ms each: by Little's law how many are in flight?",
                                              model, search=False)
    assert dict(notes)["cascade.vote"] == {"attempts": 2, "agreeing": 2, "failed": 1}
    assert details["verified_by"] == "agreement"


@pytest.mark.parametrize("text,value", [("Final answer: $1,498.88", 1498.88), ("about 9.17%", 9.17), ("none", None),
                                        ("3 hours (from 1/6 + 1/4 - 1/12)", 12.0)])
def test_last_number(text, value):
    assert cascade.last_number(text) == value


def test_agreement_allows_rounding_and_percent():
    assert cascade.agrees(9.17, 0.0917431) and cascade.agrees(1498.88, 1498.8763) and not cascade.agrees(1500, 1498.88)
