from typing import Annotated, Literal
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, StringConstraints, model_validator

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12000)]
Identifier = Annotated[str, StringConstraints(pattern=r"^[\w.:-]{1,100}$")]
Operation = Literal["pattern", "abstraction", "causal", "systems", "metacognition", "epistemic", "flexibility", "metareasoning"]
Mode = Literal["fast", "adaptive", "deep", "custom"]

class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, allow_inf_nan=False)

class Source(Contract):
    id: Identifier
    text: Text
    value: float | None = None

class Model(Contract):
    providerID: Identifier
    modelID: Annotated[str, StringConstraints(min_length=1, max_length=200)]

class Execution(Contract):
    mode: Mode
    max_iterations: int | None = Field(None, ge=1, le=6)
    max_operations: int | None = Field(None, ge=0, le=8)
    allowed_operations: list[Operation] | None = Field(None, max_length=8)
    # Phase 5.1 strategy variants. Each changes which steps run inside the same caps; none raises a limit.
    include_operations: list[Operation] | None = Field(None, max_length=7)
    verify_policy: Literal["escalate", "always", "never"] | None = None
    budget_policy: Literal["current", "reserve_revision", "affordable_review"] | None = None

    @model_validator(mode="after")
    def coherent(self):
        # A preset mode accepts an operation allowlist as a pure restriction (used by ablations) and the strategy
        # variants; iteration and operation caps still require custom mode.
        explicit = self.model_fields_set - {"mode", "allowed_operations", "include_operations", "verify_policy", "budget_policy"}
        if self.allowed_operations is not None and len(set(self.allowed_operations)) != len(self.allowed_operations):
            raise ValueError("duplicate allowed operation")
        if self.include_operations is not None:
            if len(set(self.include_operations)) != len(self.include_operations) or "metareasoning" in self.include_operations:
                raise ValueError("included operations must be distinct analysis operations")
            if self.allowed_operations is not None and set(self.include_operations) - set(self.allowed_operations):
                raise ValueError("an included operation must be allowed")
        if self.mode == "custom":
            if any(getattr(self, name) is None for name in ("max_iterations", "max_operations", "allowed_operations")):
                raise ValueError("custom mode requires iteration and operation caps and an operation allowlist")
        elif explicit:
            raise ValueError("operation and iteration overrides require custom mode")
        return self

class MemoryUse(Contract):
    """Per-task memory switches (Phase 6). Effective only where the workspace settings also allow them."""
    record: bool = False
    retrieve: bool = False


class Retrieval(Contract):
    """Evidence acquisition for one task (plan 4.04, retrieval.py): read-only, bounded, recorded with provenance.
    Fetched text is untrusted content: it enters the analysis only as a labelled record."""
    # Reference search when the task supplies no document records (conversation and memory do not count).
    search: bool = False
    # Fetch the http(s) links written in the objective or the records.
    urls: bool = False


class Task(Contract):
    objective: Text
    model: Model
    # "auto": the active selection policy for policy_scope picks the strategy at admission (Phase 7).
    # "cascade": answer first, then execution, evidence and agreement checks only when needed (cascade.py).
    # "duo": a worker model (model) solves the task step by step under Aethyros's brain (brain).
    strategy: Literal["direct", "fixed", "operation", "adaptive", "auto", "cascade", "duo"] = "fixed"
    operation: Operation | None = None
    execution: Execution | None = None
    sources: list[Source] = Field(default_factory=list, max_length=32)
    max_dispatches: int = Field(3, ge=1, le=16, validation_alias=AliasChoices("max_dispatches","max_model_calls"))
    max_output_tokens: int = Field(3500, ge=1, le=3500)
    max_total_output_tokens: int | None = Field(None, ge=1, le=56000)
    reuse_analysis: bool = False
    # Optional independent claim checker on a different model, reached through the same engine.
    verifier: Model | None = None
    # duo only: the model of Aethyros's brain (X). Without it the worker's model also supervises.
    brain: Model | None = None
    # duo only: the worker's engine session to continue (one session per chat), and who the message is for:
    # the worker (default) or Aethyros's brain directly.
    session: Identifier | None = None
    address: Literal["worker", "aethyros"] = "worker"
    project: Annotated[str, StringConstraints(min_length=2, max_length=4096, pattern=r"^/")] | None = None
    supervisor_history: list[Annotated[str, StringConstraints(max_length=4000)]] = Field(default_factory=list, max_length=8)
    # duo only: "direct" runs the worker alone, with no brain at all (no lenses, no recall, no learning, no gate).
    supervision: Literal["supervised", "direct"] = "supervised"
    # duo only: the reasoning level (the engine's model variant, e.g. "low", "high", "max") of the worker and of
    # Aethyros's brain; None keeps the model's default. Each model lists the variants its provider exposes.
    variant: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)] | None = None
    brain_variant: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)] | None = None
    # duo only: local files the user attached to the message (absolute paths), sent to the worker with it.
    attachments: list[Annotated[str, StringConstraints(min_length=2, max_length=1024, pattern=r"^/")]] = Field(default_factory=list, max_length=16)
    # duo only: how many of Aethyros's background investigations may run at once, and how much time and how
    # many tool calls each may spend (quick, balanced, thorough; scaled by the investigation's priority).
    brain_parallel: int = Field(2, ge=1, le=4)
    brain_depth: Literal["quick", "balanced", "thorough"] = "balanced"
    # duo: "ask" puts each file change, command and browser action to the user first; "full" approves them
    # all for this turn. And when the chat's context passes this share of the model's window at the start of a turn, the
    # session is compacted first (0 turns it off).
    permission_mode: Literal["ask", "full"] = "ask"
    compact_at: float = Field(0.8, ge=0, le=0.95)
    # Wall-clock limit for the whole task. 900 s leaves room for a 16-call adaptive run on a slow hosted model; a duo
    # task may run 1800 s because it can wait for the user (pauses, questions).
    duration_seconds: int = Field(120, ge=1, le=1800)
    comparison_id: Identifier | None = None
    memory: MemoryUse | None = None
    policy_scope: Identifier | None = None
    retrieval: Retrieval | None = None

    @model_validator(mode="before")
    @classmethod
    def legacy_names(cls, data):
        # Tasks stored before the rename address the brain as "cortex".
        if isinstance(data, dict) and data.get("address") == "cortex":
            data = {**data, "address": "aethyros"}
        return data

    @model_validator(mode="after")
    def coherent(self):
        if self.duration_seconds > 900 and self.strategy != "duo":
            raise ValueError("tasks longer than 900 s require the duo strategy")
        if self.brain is not None and self.strategy != "duo":
            raise ValueError("a brain model applies to the duo strategy only")
        if (self.session is not None or self.address != "worker" or self.project is not None) and self.strategy != "duo":
            raise ValueError("a worker session, project and addressee apply to the duo strategy only")
        if self.supervisor_history and self.address != "aethyros":
            raise ValueError("supervisor history applies to messages addressed to Aethyros only")
        if self.supervision == "direct" and (self.strategy != "duo" or self.address != "worker" or self.brain is not None
                                             or self.brain_variant is not None):
            raise ValueError("direct supervision is a duo task for the worker alone, without a brain")
        if (self.variant or self.brain_variant or self.attachments) and self.strategy != "duo":
            raise ValueError("reasoning levels and attachments apply to the duo strategy only")
        if self.retrieval is not None and self.strategy not in ("adaptive", "auto", "cascade", "duo"):
            # The direct and fixed arms stay baselines without external evidence (plan 1.09). Under auto the
            # option applies only when the policy chooses an adaptive strategy.
            raise ValueError("evidence retrieval requires the adaptive strategy")
        if self.policy_scope is not None and self.strategy != "auto":
            raise ValueError("a policy scope applies to the auto strategy only")
        if (self.operation is not None) != (self.strategy == "operation"):
            raise ValueError("select one operation for the operation strategy")
        if self.strategy != "adaptive" and self.execution is not None:
            raise ValueError("execution policies require the adaptive strategy")
        if self.strategy not in ("adaptive", "cascade", "duo") and self.max_dispatches > 4:
            raise ValueError("larger call budgets require the adaptive, cascade or duo strategy")
        if self.strategy == "cascade" and self.max_dispatches > 8:
            raise ValueError("the cascade strategy uses at most 8 model calls")
        if self.reuse_analysis and self.strategy != "adaptive":
            raise ValueError("analysis reuse requires the adaptive strategy")
        if self.verifier is not None and self.strategy != "adaptive":
            raise ValueError("an independent verifier requires the adaptive strategy")
        if self.verifier == self.model:
            raise ValueError("an independent verifier must use a different model")
        if self.execution and self.execution.mode == "custom" and not {"max_dispatches", "duration_seconds"} <= self.model_fields_set:
            raise ValueError("custom mode requires explicit model call and time caps")
        if self.max_total_output_tokens is not None and "max_output_tokens" not in self.model_fields_set:
            raise ValueError("a task-wide output budget requires an explicit per-call output ceiling")
        if len({s.id for s in self.sources}) != len(self.sources):
            raise ValueError("duplicate evidence ID")
        if sum(len(s.text) for s in self.sources) > 40000:
            raise ValueError("source context exceeds limit")
        return self

class Finding(Contract):
    statement: Text
    status: Literal["observed", "supported", "inferred", "hypothesis", "unknown", "contradicted"]
    evidence_refs: list[Identifier] = Field(max_length=32)
    limitations: list[Text] = Field(default_factory=list, max_length=12)
    # Optional stated probability that the statement is true given the records (Phase 5 calibration).
    confidence: float | None = Field(None, ge=0, le=1, description="Probability from 0 to 1 that the statement is true given the records")

class Answer(Contract):
    answer: Text
    findings: list[Finding] = Field(max_length=24)
    uncertainties: list[Text] = Field(max_length=24)

# Classifications that assert something about a record and therefore need a cited record.
BACKED = frozenset({"observed", "supported", "contradicted"})

def verify(answer: Answer, sources: list[Source]):
    known = {source.id for source in sources}
    for finding in answer.findings:
        if set(finding.evidence_refs) - known:
            raise ValueError("unknown evidence reference")
        if finding.status in {"observed", "supported", "contradicted"} and not finding.evidence_refs:
            raise ValueError("missing supporting observation")

