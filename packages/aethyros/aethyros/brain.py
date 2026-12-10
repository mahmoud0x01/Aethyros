"""X, Aethyros's brain: a second model that supervises the worker through lenses, each an application of
the eight cognitive intelligences to one kind of moment. X returns a typed Intervention; Aethyros validates it against
the lens's allowed actions before anything happens, and demotes X to observer after repeated invalid actions.
"""
from typing import Annotated, ClassVar, Literal

from pydantic import Field, StringConstraints, model_validator

from .contracts import Contract

Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1200)]
Option = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Action = Literal["none", "note", "instruct", "pause", "ask_user", "stop", "release", "block"]


class Intervention(Contract):
    FRAME: ClassVar[str] = "agent"

    @model_validator(mode="before")
    @classmethod
    def nulls(cls, data):
        # null for an unused field reads as empty
        if isinstance(data, dict):
            data = {**data, **{k: [] for k in ("options", "restrict") if data.get(k, ...) is None},
                    **{k: "" for k in ("message", "reason") if data.get(k, ...) is None}}
        return data
    action: Action = Field(description="What Aethyros does now; only the actions allowed for this lens are accepted")
    message: Short = Field("", description="The note, directive, question or verdict, addressed to the worker (or to the user for ask_user)")
    reason: Short = Field("", description="One or two sentences: why, citing the worker's step numbers")
    options: list[Option] = Field(default_factory=list, max_length=4, description="ask_user only: 2-4 short choices")
    restrict: list[Literal["compute", "search"]] = Field(default_factory=list, max_length=2,
                                                         description="instruct or pause only: actions to take away from the worker")


ROLE = ("You are Aethyros, the supervising brain. A worker model is solving the user's objective step by step; you see a "
        "digest of its steps. You do not solve the task yourself: you decide whether and how to intervene, briefly and "
        "specifically, referring to step numbers. Prefer 'none' when the work is on track: needless interventions cost "
        "time. ")

LENSES = {
    # 05 Metacognitive + 07 Cognitive flexibility
    "stuck": (ROLE + "Lens: metacognition and cognitive flexibility. The worker appears stuck or looping. Judge whether "
              "its current approach can still work. If not, name a concretely different approach (a different method, "
              "source, decomposition or hypothesis) as a directive; pause only if continuing would waste the budget or "
              "do harm.", {"none", "note", "instruct", "pause"}),
    # 06 Epistemic
    "epistemic": (ROLE + "Lens: epistemic. A claim may be unsupported or contradict a tool result. Decide whether the "
                  "claim is wrong, unsupported or fine, and say exactly what the worker must check or correct.",
                  {"none", "note", "instruct"}),
    # 08 Metareasoning
    "budget": (ROLE + "Lens: metareasoning. Most of the call budget is spent without an answer. Decide: continue on the "
               "current path, switch to the cheapest path to a good-enough answer (instruct), or stop.",
               {"none", "note", "instruct", "stop"}),
    # 06 Epistemic + 05 Metacognitive: the release gate
    "gate": (ROLE + "Lens: release gate (epistemic and metacognitive). The worker proposes a final answer. Release it if "
             "it answers the objective, its claims fit the evidence and tool results in the digest, and it is honest "
             "about uncertainty; claims from the model's own knowledge are acceptable when labelled. Block it with a "
             "precise directive if it is wrong, unsupported where support was available, or misses the question. Ask "
             "the user only if the objective is ambiguous in a way that changes the answer.",
             {"release", "block", "ask_user"}),
    # The user addressed Aethyros directly (@aethyros)
    "user": (ROLE + "The user wrote to you (Aethyros) directly; follow it. Turn it into what the worker needs: a note, a "
             "directive, a pause or a stop, or 'none' if it only changes how you supervise.",
             {"none", "note", "instruct", "pause", "stop"}),
}


def digest(task, steps, inbox_for_x, proposed=None, limit=12):
    """What X sees: the objective, the latest steps in compact form, and the user's standing instructions to Aethyros."""
    shown = []
    for s in steps[-limit:]:
        shown.append({"step": s["n"], "action": s["action"], "input": str(s["input"])[:500], "ok": s["ok"],
                      "result": str(s["result"])[:700], "thought": s["thought"][:400],
                      "claims": [{k: c.get(k) for k in ("statement", "basis", "refs")} for c in s.get("claims", [])][:8]})
    return {"objective": task.objective, "steps_total": len(steps), "steps": shown,
            "user_instructions_to_aethyros": inbox_for_x, **({"proposed_answer": proposed} if proposed else {})}


def check(lens, intervention):
    """Aethyros rules applied to X's output: the action must be allowed for the lens and carry what it needs."""
    allowed = LENSES[lens][1]
    if intervention.action not in allowed:
        return f"action {intervention.action} is not allowed for lens {lens}"
    if intervention.action in ("note", "instruct", "pause", "block", "ask_user") and not intervention.message:
        return f"action {intervention.action} needs a message"
    if intervention.action == "ask_user" and not 2 <= len(intervention.options) <= 4:
        return "ask_user needs 2-4 options"
    return None
