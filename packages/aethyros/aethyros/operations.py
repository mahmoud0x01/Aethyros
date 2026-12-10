from collections import Counter
from statistics import median
from typing import Literal
from pydantic import Field, model_validator
from .contracts import Answer, Contract, Finding, Identifier, Task, Text, verify

class Pattern(Answer):
    patterns: list[Text]
    anomalies: list[Text]
    alternative_interpretations: list[Text]
    spurious_pattern_risks: list[Text]

class Abstraction(Answer):
    abstraction_levels: list[Text] = Field(min_length=2)
    essential_properties: list[Text]
    discarded_details: list[Text]
    general_principles: list[Text]
    transfer_examples: list[Text]
    transfer_limitations: list[Text]

class Hypothesis(Contract):
    statement: Text
    confounders: list[Text]
    distinguishing_test: Text
    supporting_refs: list[Identifier]
    contradicting_refs: list[Identifier]

class Causal(Answer):
    hypotheses: list[Hypothesis]
    identification_limits: list[Text]

class Edge(Contract):
    source: Identifier
    target: Identifier
    relationship: Text
    status: Literal["supported", "hypothesis", "unknown"]

class Systems(Answer):
    components: list[Identifier]
    edges: list[Edge]
    feedback_loops: list[Text]
    bottlenecks: list[Text]
    downstream_effects: list[Text]

class Audit(Answer):
    critical_weaknesses: list[Text]
    missed_alternatives: list[Text]
    required_revisions: list[Text]
    audit_status: Literal["pass", "limited", "revise"]

class Epistemic(Answer):
    missing_sources: list[Text]
    contested_claims: list[Text]

class Revision(Contract):
    original: Text
    alternative: Text
    decision: Literal["retain", "revise", "reject"]
    reason: Text
    falsification_condition: Text
    new_evidence: list[Identifier]

class Flexibility(Answer):
    revisions: list[Revision]

class Plan(Answer):
    selected: list[Literal["pattern","abstraction","causal","systems","metacognition","epistemic","flexibility"]]
    decision: Literal["continue", "stop", "clarify"]
    stopping_reason: Text
    estimated_dispatches: int = Field(ge=0, le=4)

class ClaimVerdict(Contract):
    claim: int = Field(ge=0, le=23)
    verdict: Literal["supported", "unsupported", "contradicted", "not_checkable"]
    reason: Text

class Verification(Contract):
    """An independent check of each evidence-backed claim against only the records it cites."""
    verdicts: list[ClaimVerdict] = Field(max_length=24)
    missed_disagreements: list[Text] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def unique(self):
        if len({v.claim for v in self.verdicts}) != len(self.verdicts):
            raise ValueError("duplicate claim verdict")
        return self

METHODS = {
    "pattern": (Pattern, "Find repeated observations or outliers. State the alternative interpretation and coincidence risk."),
    "abstraction": (Abstraction, "Derive a mechanism from examples. Separate essential and discarded properties; test transfer on a structurally different example and explain where it breaks."),
    "causal": (Causal, "Develop competing causes; separate observational from intervention evidence. Identify confounding and a test that discriminates. State whether causation is identifiable."),
    "systems": (Systems, "Map sourced components, boundaries, feedback, bottlenecks, failure propagation and downstream effects. Mark uncertain edges."),
    "metacognition": (Audit, "Audit supplied observable answers and task requirements for missing coverage, unsupported assumptions, contradictions or anchoring. Describe precise revisions."),
    "epistemic": (Epistemic, "Classify material claims by support. Identify conflicting records, uncertainty, missing provenance and unsupported conclusions."),
    "flexibility": (Flexibility, "Reconstruct an original hypothesis from the supplied context. Evaluate a plausible alternative against new evidence. Retain the original statement and name a falsification condition."),
    "metareasoning": (Plan, "Propose the least costly sufficient operations for this objective considering risk, evidence gaps and the remaining dispatch allowance. Explain why to stop or clarify."),
}

class InsufficientInput(Exception):
    """The task lacks what the operation declares it needs. Raised before any dispatch."""
    def __init__(self, operation, needed, supplied):
        super().__init__(f"{operation} needs at least {needed} source record(s); {supplied} supplied")
        self.operation, self.needed, self.supplied = operation, needed, supplied

# Minimum source records each operation declares. Epistemic and metareasoning can run on the
# objective alone: reporting missing sources or choosing to stop is a valid result for them.
REQUIRES = {"pattern": 2, "abstraction": 2, "causal": 1, "systems": 1,
            "metacognition": 1, "epistemic": 0, "flexibility": 1, "metareasoning": 0}

def check_inputs(name, task: Task):
    if len(task.sources) < REQUIRES[name]:
        raise InsufficientInput(name, REQUIRES[name], len(task.sources))

async def execute(name, task: Task, generate):
    check_inputs(name, task)
    schema, instruction = METHODS[name]
    if name == "pattern" and task.sources and all(s.value is not None for s in task.sources):
        counts = Counter(s.value for s in task.sources)
        findings = [Finding(statement=f"{value:g} occurs {n} times.", status="observed",
                            evidence_refs=[s.id for s in task.sources if s.value == value])
                    for value, n in counts.items() if n > 1]
        anomalies = []
        if len(task.sources) >= 5:
            center = median(s.value for s in task.sources)
            deviation = median(abs(s.value-center) for s in task.sources)
            if deviation > 0:
                for source in task.sources:
                    if abs(source.value-center) / deviation > 3.5 / 0.6745:
                        anomalies.append(f"{source.id} is a candidate outlier by median absolute deviation.")
        return Pattern(answer=f"{len(findings)} repeated numeric values across {len(task.sources)} records.",
                       findings=findings, uncertainties=["Sampling context is unknown."], patterns=[f.statement for f in findings],
                       anomalies=anomalies, alternative_interpretations=["Repeated measurements can share a source."],
                       spurious_pattern_risks=["Frequency alone does not establish a causal relationship."])
    result = await generate(schema, instruction)
    validate_result(result, task)
    return result


def validate_result(result, task):
    if not isinstance(result, Answer):
        return
    verify(result, task.sources)
    known = {source.id for source in task.sources}
    if isinstance(result, Causal) and any(set(h.supporting_refs + h.contradicting_refs) - known for h in result.hypotheses):
        raise ValueError("unknown hypothesis evidence")
    if isinstance(result, Systems) and any({edge.source, edge.target} - set(result.components) for edge in result.edges):
        raise ValueError("unknown system component")
    if isinstance(result, Flexibility) and any(set(r.new_evidence) - known for r in result.revisions):
        raise ValueError("unknown revision evidence")
    if isinstance(result, Plan) and result.estimated_dispatches > task.max_dispatches:
        raise ValueError("proposal exceeds task allowance")

