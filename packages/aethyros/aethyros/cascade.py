"""Cascade strategy (cascade-v1): answer first, check cheaply, spend more calls only when a check fails or the model
reports a gap.

Phases 5-7 and the 2026-12-08 live runs showed that more passes of the same model over the same text (evidence
audit, self-critique, revisions) did not beat one direct call, while new information did. Model self-critique is a
weak check; execution, agreement between independent attempts and grounding in fetched sources are strong ones. So:

1. First pass (1 call): the answer, a stated confidence, whether facts are missing (with search queries the model
   writes), and for a numeric question a small program that computes the answer.
2. Checks, by what the first pass offers:
   - program  -> run it in the sandbox (no model call). Agreement with the stated answer releases the answer as
     verified by execution; disagreement costs one repair call, then the executed value decides.
   - missing facts (stated by the model, or the question asks for recent or outside information) -> fetch evidence
     with the model's queries and answer again from the records, with citations (1 call).
   - low confidence or high stakes, with a short answer that can be compared -> two more independent attempts in
     parallel and a majority vote; one adjudication call only when all three differ.
3. Otherwise the first answer is released: one call, the cost of a direct answer.

The model's confidence is one signal among others, never the only reason to stop (spec §4.9): execution and
retrieval checks run whatever the stated confidence.
"""
import asyncio
import hashlib
import re
from typing import Annotated

from pydantic import Field, StringConstraints

from .contracts import Answer, Finding, Source
from . import retrieval, sandbox

VERSION = "cascade-v2"
LOW_CONFIDENCE = 0.7
Query = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)]


class FirstPass(Answer):
    confidence: float = Field(ge=0, le=1, description="Probability from 0 to 1 that the answer is correct")
    needs_information: bool = Field(False, description="True when the answer depends on facts you may not have")
    search_queries: list[Query] = Field(default_factory=list, max_length=3,
                                         description="Up to three short web search queries naming the specific subject")
    program: str | None = Field(None, max_length=4000,
                                description="For a numeric question: plain Python, arithmetic and math module only, no imports, that assigns the final number to result")


class Grounded(Answer):
    settled: bool = Field(description="True only when the supplied records state the answer to the objective itself")
    next_queries: list[Query] = Field(default_factory=list, max_length=2,
                                      description="When not settled: up to two more specific search queries for the missing fact")


FIRST = ("Answer the objective concisely and state the final answer clearly. Give your confidence (0 to 1) that the "
         "answer is correct. If the answer depends on facts you may not have, such as events after your training or "
         "specific figures you are unsure of, set needs_information to true and give up to three short web search "
         "queries that name the specific subject. If the question involves numbers, also give program: plain Python "
         "using only arithmetic and the math module (no imports) that computes the final numeric answer and assigns it "
         "to a variable named result.")
REPAIR = ("Your earlier answer and the result of executing your own program disagree, or the program could not run. "
          "Work the problem again from the start, correct the program if it is wrong, and state the final answer that "
          "the corrected program computes. Give the corrected program.")
GROUNDED = ("Answer the objective from the supplied records. Cite the record ids for every claim they support, with "
            "status observed or supported. Set settled to true only when the records state the answer itself; where "
            "they do not, say so, set settled to false and give up to two more specific search queries for the missing "
            "fact (for example the title of a more specific article). The earlier draft is given for reference only; "
            "where it disagrees with the records, the records win.")
ADJUDICATE = ("Independent attempts at this objective disagree. Check each candidate's reasoning step by step, decide "
              "which final answer is correct (or give the correct one if none is), and state it clearly with a "
              "one-sentence reason.")
NUMBER = re.compile(r"-?\d[\d,]*\.?\d*(?:[eE][-+]?\d+)?")


def last_number(text):
    found = [n for n in NUMBER.findall(text or "") if any(c.isdigit() for c in n)]
    for raw in reversed(found):
        try:
            return float(raw.replace(",", ""))
        except ValueError:
            continue
    return None


def agrees(stated, computed):
    """The stated number matches the computed one, allowing rounding and a percent/fraction difference."""
    if stated is None or computed is None:
        return False
    for value in (computed, computed * 100, computed / 100):
        # Rounding to cents or to a few significant figures passes; a different answer (1,500 for 1,498.88) does not.
        if abs(stated - value) <= max(0.01, 0.0005 * abs(value)):
            return True
    return False


def key(answer):
    """What two attempts are compared by: the final number when there is one, else the short answer text."""
    number = last_number(answer)
    if number is not None:
        return ("n", round(number, 2))
    words = re.sub(r"[^\w\s]", " ", answer.casefold()).split()
    return ("t", " ".join(words[:12])) if len(words) <= 25 else None


async def run(task, profile, *, generate, note, add_evidence, acquire, wanted, decide):
    """Returns (answer, details, extra_limitations). Raises like generate does."""
    first = await generate(FirstPass, FIRST, node="first_pass")
    info = {"version": VERSION, "confidence": first.confidence, "needs_information": first.needs_information,
            "has_program": bool(first.program), "queries": first.search_queries}
    note("cascade.first_pass", info)
    answer = Answer(answer=first.answer, findings=first.findings, uncertainties=first.uncertainties)
    checks, limitations, verified = [], [], None

    # 1. Execution check for a numeric answer.
    if first.program:
        result = await asyncio.to_thread(sandbox.run, first.program)
        stated = last_number(first.answer)
        ok = "result" in result and agrees(stated, result["result"])
        note("cascade.computed", {"sandbox": sandbox.VERSION, **result, "stated": stated, "agrees": ok})
        program, computed = first.program, result.get("result")
        if not ok:
            prior = {"previous_answer": first.answer, "program": first.program,
                     **({"executed_result": result["result"]} if "result" in result else {"execution_error": result.get("error")})}
            second = await generate(FirstPass, REPAIR, prior, node="repair")
            if second.program:
                again = await asyncio.to_thread(sandbox.run, second.program)
                stated2 = last_number(second.answer)
                ok = "result" in again and agrees(stated2, again["result"])
                note("cascade.computed", {"sandbox": sandbox.VERSION, **again, "stated": stated2, "agrees": ok, "repair": True})
                if "result" in again:
                    program, computed = second.program, again["result"]
                answer = Answer(answer=second.answer, findings=second.findings, uncertainties=second.uncertainties)
                if not ok and "result" in again:
                    answer = answer.model_copy(update={"answer": answer.answer + f"\n\nExecuting the program gives {again['result']:.6g}."})
            checks.append("repair")
        if computed is not None:
            record = (f"Deterministic computation ({sandbox.VERSION}, no model involved). Program:\n{program}\n"
                      f"Result: {computed!r}")
            add_evidence([{"source_id": "computation-1", "text": record, "evidence_type": "deterministic_computation",
                           "uri": "sandbox", "sha256": hashlib.sha256(record.encode()).hexdigest(), "title": None}])
            answer = answer.model_copy(update={"findings": [*answer.findings[:23], Finding(
                statement=f"Executing the program gives {computed:.6g}.", status="observed", evidence_refs=["computation-1"])]})
            verified = "execution" if ok else None
            if not ok:
                limitations.append("The stated answer and the executed program did not agree after one repair.")
        else:
            limitations.append("The program for this answer could not be executed.")
        checks.append("execution")

    # 2. Evidence: links written in the message are always read; a search runs only when the model says facts are
    #    missing, the question asks for outside information, or confidence is low, and never for a computation or a
    #    question about the user's own situation.
    base = wanted(task, profile) if task.retrieval else {}
    missing = first.needs_information or profile.needs_external_evidence
    blocked = base.get("reason") in ("computation_needs_no_search", "about_the_users_own_situation", "document_records_supplied")
    search = bool(task.retrieval and task.retrieval.search and verified is None and not first.program and not blocked
                  and (missing or first.confidence < LOW_CONFIDENCE))
    want = {"links": base.get("links", []), "search": search, "queries": first.search_queries,
            "reason": ("model_reported_missing_information" if first.needs_information else
                       "external_information_requested" if profile.needs_external_evidence else
                       "low_confidence" if search else base.get("reason") or "not_needed"), "version": retrieval.VERSION}
    if want["search"] or want["links"]:
        note("evidence.planned", want)
        got = await acquire(task, want)
        for outcome in got.outcomes:
            note("evidence." + outcome["status"], outcome)
        checks.append("evidence")
        if got.records:
            add_evidence(got.records)
            sources = [*task.sources, *got.sources]
            grounded = await generate(Grounded, GROUNDED, {"draft": first.answer}, node="grounded", sources=sources)
            # v2: one more search round when the records did not settle the question and the model names what to look for.
            if not grounded.settled and grounded.next_queries and want["search"]:
                more = await acquire(task.model_copy(update={"sources": sources}),
                                     {**want, "links": [], "queries": grounded.next_queries, "reason": "records_did_not_settle"})
                for outcome in more.outcomes:
                    note("evidence." + outcome["status"], {**outcome, "round": 2})
                fresh = [r for r in more.records if r["uri"] not in {g["uri"] for g in got.records}]
                if fresh:
                    add_evidence(fresh)
                    sources += [s for s in more.sources if s.id in {r["source_id"] for r in fresh}]
                    grounded = await generate(Grounded, GROUNDED, {"draft": grounded.answer}, node="grounded_2", sources=sources)
                checks.append("evidence_round_2")
            answer = Answer(answer=grounded.answer, findings=grounded.findings, uncertainties=grounded.uncertainties)
            fetched = {s.id for s in sources} - {s.id for s in task.sources}
            cited = any(f.status in ("observed", "supported") and set(f.evidence_refs) & fetched for f in answer.findings)
            note("cascade.grounded", {"settled": grounded.settled, "cited": cited})
            if grounded.settled and cited:
                verified = "evidence"
            else:
                limitations.append("The fetched sources did not settle the question.")
        elif missing:
            limitations.append("No relevant evidence could be found for facts the model said it lacked.")

    # 3. Agreement between independent attempts when doubt remains.
    doubtful = first.confidence < LOW_CONFIDENCE or profile.consequence == "elevated"
    if verified is None and doubtful and key(answer.answer) is not None:
        samples = await asyncio.gather(*(generate(FirstPass, FIRST, node=f"sample_{n}") for n in (2, 3)),
                                       return_exceptions=True)
        candidates = [answer.answer] + [s.answer for s in samples if not isinstance(s, BaseException)]
        keys = [key(c) for c in candidates]
        counts = {}
        for k in keys:
            counts[k] = counts.get(k, 0) + 1
        best, votes = max(counts.items(), key=lambda kv: kv[1])
        note("cascade.vote", {"attempts": len(candidates), "agreeing": votes,
                              "failed": sum(isinstance(s, BaseException) for s in samples)})
        checks.append("vote")
        if votes >= 2 and best is not None:
            winner = candidates[keys.index(best)]
            if winner != answer.answer:
                answer = next(Answer(answer=s.answer, findings=s.findings, uncertainties=s.uncertainties)
                              for s in samples if not isinstance(s, BaseException) and s.answer == winner)
            verified = "agreement"
        elif len(candidates) >= 2:
            answer = await generate(Answer, ADJUDICATE, {"candidates": candidates}, node="adjudicate")
            checks.append("adjudicate")
            limitations.append("Independent attempts disagreed; the released answer comes from an adjudication pass.")
    elif verified is None and doubtful:
        limitations.append("The model reported low confidence and the answer is too long to compare across attempts.")

    details = {"version": VERSION, "checks": checks, "verified_by": verified, "confidence": first.confidence}
    return answer, details, limitations
