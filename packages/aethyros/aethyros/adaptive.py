"""Versioned analysis policies and execution graphs for supplied records."""
import asyncio
import re
from dataclasses import dataclass, replace
from graphlib import CycleError, TopologicalSorter
from typing import get_args

from .contracts import BACKED, Answer, Mode, Operation, Task
from .engine import InvalidOutput, Limit, ProviderFailure
from .operations import Audit, METHODS, REQUIRES, Plan, Verification, execute

# v8 (2026-12-08): wider risk and complexity cues; a question without records is answered (claims marked as
# inference) instead of asking for records; retrieved evidence requires the evidence check; operations are planned
# only when their record minimum is met. Task types are unchanged, so policy cells (policy.TASK_TYPES) are too.
POLICY = "adaptive-records-v8"
EXTERNAL_QUESTION = "Which dated source records should Aethyros use for the requested external information?"
RECORDS_QUESTION = "Which source record should Aethyros use to examine this question?"
# Steps the controller adds around analysis operations. They are not operations themselves.
CONTROL_NODES = frozenset({"synthesis", "critic", "verifier"})
# Marks a node that finished without a model call because it had nothing to examine.
SKIPPED = object()
VERIFY_INSTRUCTION = (
    "You are an independent checker. For each listed claim, judge only whether the cited records justify the claim "
    "with its stated classification. Use supported when they do, unsupported when they do not, contradicted when the "
    "records state the opposite, and not_checkable when the records cannot decide it. Give a one-sentence reason. "
    "List any disagreement between the cited records that the claims ignore."
)
FOLLOWUP_OPERATIONS = tuple(name for name in get_args(Operation) if name != "metareasoning")
# Ordered by specificity. A question mark alone gives no indication of complexity.
INTENTS = (
    ("code_analysis", r"\b(code|function|repository|implementation|source file)\b"),
    ("technical_review", r"\b(architecture|design review|technical review)\b"),
    ("causal_investigation", r"\b(why|cause[ds]?|causal|competing explanations)\b"),
    ("diagnostic", r"\b(diagnos\w*|troubleshoot\w*|failure|symptoms?)\b"),
    ("comparison", r"\b(compar\w*|contrast|versus|conflict\w*|contradict\w*)\b"),
    ("planning", r"\b(plan|schedule|roadmap|sequence the steps)\b"),
    ("research", r"\b(research|literature|investigate|survey)\b"),
    ("creative", r"\b(brainstorm|story|poem|invent)\b"),
    ("question_answering", r"\b(what|when|where|who|which|how|lookup|look up|calculate)\b|\?"),
)


# Domains and whether they raise the consequence category. Elevated tasks get a required critic and must cite
# records when records exist (spec §3.3, §5.3, §5.4).
DOMAINS = (
    ("software", r"\b(code|software|architecture|repository|api|database|server|kubernetes|docker)\b", False),
    ("operations", r"\b(production|outage|downtime|data loss|backups?|restore|migrat\w*|upgrad\w*|rollback|incident|failover|"
                   r"disaster recovery|deploy\w*)\b", False),
    ("security", r"\b(vulnerab\w*|exploit\w*|credentials?|passwords?|(data|security) breach\w*|breached (accounts?|passwords?|"
                 r"credentials?|systems?|data)|malware|ransomware|phishing|cve-\d{4}-\d+|"
                 r"privilege escalation|sql injection|xss|csrf|authenticat\w*|authoriz\w*|pentest\w*|penetration test\w*)\b", True),
    ("logistics", r"\b(parcel|shipment|deliver\w*|dispatch|receipt)\b", False),
    ("health", r"\b(medical|patient|medications?|medicine|dos(e|es|age|ing)|symptoms?|diagnosis|diagnosed|disease|illness|"
               r"injur\w*|pregnan\w*|prescri\w*|side effects?|allerg\w*|overdose|vaccin\w*|surgery|doctor|mental health|"
               r"blood pressure|insulin)\b", True),
    # Inventory "stock", "cost savings" and "technical debt" are not finance.
    ("finance", r"\b(invest\w*|loans?|portfolio|stock (market|prices?|picks?|options?)|(tech|single|individual|penny|growth|"
                r"dividend) stocks?|shares of|equit(y|ies)|crypto\w*|bitcoin|(my|life|retirement) savings|savings accounts?|"
                r"emergency fund|retirement|pension|mortgage|credit card debt|student (loans?|debt)|pay off (my |the )?debt|"
                r"credit cards?|tax(es)?|brokerage|trading|etfs?|index funds?|401k|interest rates?)\b", True),
    ("legal", r"\b(lawsuit|legal\w*|contract law|lawyers?|attorneys?|sue|suing|court|liab(le|ility)|evict\w*|custody|divorce|"
              r"copyright|trademark|gdpr|regulation\w*|regulatory|visa|immigration)\b", True),
)
# A question that asks for a number computed from numbers it states: answered by calculation, not by looking things up.
COMPUTE_CUES = (r"\b(calculate|compute|estimate|how (many|much|long|far|tall|fast)|what (is|was|are) the (probability|rate|"
                r"value|payment|distance|area|volume|speed|mass|percentage|average|total|net present value|number)|"
                r"probability|percent|interest rate|compounded|equation|formula|solve|in (dollars|metres|meters|grams|"
                r"mg|ml/h|ml/min|hours|minutes|seconds|percent))\b")


def looks_computational(text):
    text = text.casefold()
    return len(re.findall(r"\d+(?:[.,]\d+)?", text)) >= 2 and bool(re.search(COMPUTE_CUES, text))


# Asking for a judgement or a decision, or several questions at once, makes the task harder than a lookup.
ADVICE = (r"\b(should (i|we)|is it (safe|wise|ok|okay|worth)|recommend\w*|best (way|approach|option|practice)\w*|"
          r"trade-?offs?|pros and cons|risks?|decide|decision)\b")


@dataclass(frozen=True)
class Profile:
    objective: str
    task_type: str
    domains: tuple[str, ...]
    requested_output: str
    complexity: str
    uncertainty: str
    consequence: str
    conflicting_records: bool
    conflicting_source_groups: tuple[tuple[str, ...], ...]
    needs_external_evidence: bool
    tools_needed: tuple[str, ...]
    clarification: str | None
    rationale: str
    # Records added by evidence acquisition (retrieval.py) before planning; set by the service, never by classify.
    retrieved_records: int = 0


def classify(task: Task) -> Profile:
    text = task.objective.casefold()
    vague = re.fullmatch(r"(help( me)?|do (it|this)|continue|analy[sz]e( this)?)[.!? ]*", text)
    kind = "unknown" if vague else next((name for name, pattern in INTENTS if re.search(pattern, text)), "other")
    conflict = bool(re.search(r"\b(conflict\w*|contradict\w*|inconsistent|disagree\w*|supersed\w*)\b",
                              " ".join([text, *(s.text.casefold() for s in task.sources)])))
    # Same dated assertion and time zone, differing clock value. Separate dates,
    # subjects, and event descriptions stay distinct. Multiple times are ambiguous.
    observations = {}
    clock = r"(?<!\d)(?:[01]\d|2[0-3]):[0-5]\d(?!\d)"
    for source in task.sources:
        record = " ".join(source.text.casefold().split()).rstrip(".")
        times = re.findall(clock, record)
        if len(times) == 1 and re.search(r"\b(utc|gmt)\b", record):
            statement = re.sub(clock, "{time}", record)
            observations.setdefault(statement, {}).setdefault(times[0], []).append(source.id)
    conflict_groups = tuple(tuple(id for ids in values.values() for id in ids)
                            for values in observations.values() if len(values) > 1)
    conflict |= bool(conflict_groups)
    domains = tuple(name for name, pattern, _ in DOMAINS if re.search(pattern, text))
    elevated = any(raised for name, _, raised in DOMAINS if raised and name in domains)
    external = bool(re.search(r"\b(latest|current (price|version|status)|today'?s|news|search the web|look it up online|"
                              r"external sources)\b", text))
    # An operations word alone ("incident tickets", "deployed") is a lookup; planning and advice cues decide.
    complex_task = (conflict or elevated
                    or kind in ("causal_investigation", "diagnostic", "technical_review", "research", "planning")
                    or bool(re.search(ADVICE, text)) or text.count("?") >= 2 or len(text) > 400)
    searching = bool(task.retrieval and task.retrieval.search)
    question = None
    if kind == "unknown":
        question = "What question should the answer resolve?"
    elif external and not task.sources and not searching:
        question = EXTERNAL_QUESTION
    elif not task.sources and re.search(r"\b(these|supplied|attached|the following) (records|sources|files|documents|logs)\b", text):
        # The question names material that was not supplied. A question without records is otherwise answered,
        # with its claims marked as inference and the missing evidence stated (spec §0.1 rule 11).
        question = RECORDS_QUESTION
    requested = next((fmt for fmt in ("table", "checklist", "json", "timeline", "list") if re.search(rf"\b{fmt}\b", text)), "answer")
    rationale = ("The task needs clarification before choosing operations." if question else
                 "Possible source disagreement needs an evidence check." if conflict else
                 "The objective calls for independent checks." if complex_task else
                 "A direct synthesis can address the stated objective.")
    return Profile(task.objective, kind, domains or ("general",), requested,
                   "higher" if complex_task else "lower", "higher" if conflict or external or not task.sources else "lower",
                   "elevated" if elevated else "ordinary", conflict, conflict_groups, external,
                   ("retrieval",) if external else (), question, rationale)


def release_issues(profile, draft, *, has_records):
    refs = {ref for finding in draft.findings for ref in finding.evidence_refs}
    issues = []
    if has_records and (profile.consequence == "elevated" or profile.task_type == "causal_investigation") and not refs:
        issues.append({"rule": "decision_needs_record_references"})
    # A supported claim in an answer about competing timestamps must account for the
    # whole detected conflict, including records that disagree with the chosen answer.
    if any(finding.status == "supported" for finding in draft.findings):
        issues.extend({"rule": "conflicting_records_omitted", "missing": sorted(set(group) - refs)}
                      for group in profile.conflicting_source_groups if not set(group) <= refs)
    return issues


@dataclass(frozen=True)
class Node:
    name: str
    dependencies: tuple[str, ...] = ()


@dataclass(frozen=True)
class Policy:
    mode: Mode
    max_iterations: int
    max_operations: int
    max_dispatches: int
    duration_seconds: int
    allowed_operations: tuple[str, ...]
    required_checks: tuple[str, ...]
    alternatives: int
    verify: bool = False
    # Why a configured verifier is not planned, when it is not.
    verify_skipped: str | None = None
    # Required checks removed because a preset-mode allowlist excludes their operation (ablations) or, under
    # affordable_review, because no revision could follow the review.
    omitted_checks: tuple[str, ...] = ()
    # Phase 5.1 strategy variants and what they changed.
    budget_policy: str = "current"
    verify_policy: str = "escalate"
    include_operations: tuple[str, ...] = ()
    budget_dropped: tuple[str, ...] = ()
    # Set when a budget policy could not make room for a revision and therefore changed nothing.
    budget_note: str | None = None


def resolve(task, profile):
    settings = task.execution
    mode = settings.mode if settings else "adaptive"
    presets = {"fast": (1, 2, 3, 1), "adaptive": (3, 5, 5, 2), "deep": (6, 8, 12, 3)}
    if mode == "custom":
        iterations, operations, calls, alternatives = settings.max_iterations, settings.max_operations, task.max_dispatches, 2
        allowed = tuple(sorted(settings.allowed_operations))
    else:
        iterations, operations, calls, alternatives = presets[mode]
        allowed = tuple(sorted(settings.allowed_operations)) if settings and settings.allowed_operations is not None else tuple(METHODS)
    if "max_dispatches" in task.model_fields_set:
        calls = task.max_dispatches
    material = profile.consequence == "elevated" or profile.task_type == "causal_investigation"
    checks = ()
    # Retrieved evidence is untrusted content: its claims always go through the evidence check (plan 4.04).
    if profile.complexity == "higher" or mode == "deep" or profile.retrieved_records:
        checks = ("epistemic",)
    if material or mode == "deep":
        checks += ("critic",)
    # A preset restricted by an allowlist drops the checks it excludes and records them. Custom mode and
    # elevated-consequence tasks keep every required check, so such an allowlist is refused before dispatch.
    omitted = () if mode == "custom" or profile.consequence == "elevated" else tuple(
        check for check in checks if ("metacognition" if check == "critic" else check) not in allowed)
    checks = tuple(check for check in checks if check not in omitted)
    # Escalation by default: a configured second model checks claims on harder or higher-stakes work.
    escalate = profile.complexity == "higher" or profile.consequence == "elevated" or mode == "deep"
    verify_policy = (settings.verify_policy if settings else None) or "escalate"
    budget_policy = (settings.budget_policy if settings else None) or "current"
    include = tuple(settings.include_operations or ()) if settings else ()
    policy = Policy(mode, iterations, operations, calls, task.duration_seconds, allowed, checks, alternatives,
                    task.verifier is not None and (escalate if verify_policy == "escalate" else verify_policy == "always"),
                    omitted_checks=omitted, budget_policy=budget_policy, verify_policy=verify_policy, include_operations=include)
    # The effective call allowance also honours a task-wide output budget (one call per per-call ceiling).
    effective = min(calls, task.max_total_output_tokens // task.max_output_tokens) if task.max_total_output_tokens else calls
    policy = _budget(policy, profile, task, effective)
    # Never let the optional check push the planned graph past the call cap; record why it was left out.
    if policy.verify and len(model_nodes(plan(profile, task, policy), task)) > calls:
        return replace(policy, verify=False, verify_skipped="call_budget")
    return policy


def _budget(policy, profile, task, allowance):
    """Apply a budget policy when a planned review could not be followed by a revision within the call allowance.
    Custom mode is left alone: its allowlist and caps are explicit. A policy that cannot make room changes nothing."""
    if policy.budget_policy == "current" or policy.mode == "custom" or "critic" not in policy.required_checks:
        return policy
    need = 2 + policy.verify  # one revision: a new draft and a new review, plus a new verification when planned
    nodes = plan(profile, task, policy)
    spare = allowance - len(model_nodes(nodes, task))
    if spare >= need:
        return policy
    if policy.budget_policy == "affordable_review":
        # A review nobody can act on only withholds the draft. Elevated-consequence tasks keep it regardless.
        if profile.consequence == "elevated":
            return policy
        return replace(policy, required_checks=tuple(c for c in policy.required_checks if c != "critic"),
                       omitted_checks=policy.omitted_checks + ("critic",))
    # reserve_revision: drop optional analyses, latest first, until one revision fits. Required checks stay.
    optional = [n.name for n in nodes if n.name not in CONTROL_NODES and n.name not in policy.required_checks
                and n.name in model_nodes(nodes, task)]
    dropped, reduced = [], policy
    for name in reversed(optional):
        if spare >= need:
            break
        dropped.append(name)
        spare += 1
    # Next the optional verifier: it is advisory, and a revision it cannot follow is worth more.
    if spare < need and reduced.verify:
        reduced = replace(reduced, verify=False, verify_skipped="budget_reservation")
        spare, need = spare + 1, need - 1
    # Last resort: the evidence check, except on elevated-consequence tasks. The review itself always stays.
    if spare < need and "epistemic" in reduced.required_checks and profile.consequence != "elevated":
        dropped.append("epistemic")
        spare += 1
        reduced = replace(reduced, required_checks=tuple(c for c in reduced.required_checks if c != "epistemic"),
                          omitted_checks=reduced.omitted_checks + ("epistemic",))
    if spare < need:
        return replace(policy, budget_note="revision_unaffordable")
    return replace(reduced, budget_dropped=tuple(dropped))


def plan(profile, task, policy):
    analyses = []
    if "epistemic" in policy.required_checks:
        analyses.append("epistemic")
    if profile.complexity == "higher" and policy.mode != "fast":
        secondary = {
            "causal_investigation": "causal", "diagnostic": "systems", "technical_review": "systems",
            "comparison": "flexibility",
        }.get(profile.task_type, "flexibility" if profile.conflicting_records else "metacognition")
        # A draft-aware critic supersedes a standalone audit of the supplied records.
        if secondary != "metacognition" or "critic" not in policy.required_checks:
            # An operation is planned only when its declared record minimum is met; without records the evidence
            # check, synthesis and critic still run, and the answer states what evidence is missing.
            if secondary in policy.allowed_operations and len(task.sources) >= REQUIRES[secondary]:
                analyses.append(secondary)
    if not analyses and profile.task_type == "comparison" and len(task.sources) >= 2 and "epistemic" in policy.allowed_operations:
        analyses.append("epistemic")
    # Pattern search looks across the user's own records; fetched pages, conversation and memory are not a dataset
    # (2026-12-08: deep mode searched patterns across Wikipedia pages fetched for a mortgage question).
    documents = [s for s in task.sources if not re.match(r"^(chat-\d+|message|memory\..+|ref-\d+|web-\d+|computation-\d+)$", s.id)]
    if (policy.mode == "deep" and len(documents) >= 2 and "pattern" not in analyses and "pattern" in policy.allowed_operations
            and len(analyses) + 2 + policy.verify < policy.max_dispatches):
        analyses.append("pattern")
    # Forced inclusion (5.1.04) adds an operation the planner skipped; budget reservation may remove optional ones.
    analyses.extend(name for name in policy.include_operations if name not in analyses and name in policy.allowed_operations)
    analyses = [name for name in analyses if name not in policy.budget_dropped]
    if policy.mode == "custom":
        analyses.extend(name for name in policy.allowed_operations if name not in analyses
                        and name != "metareasoning"
                        and not (name == "metacognition" and "critic" in policy.required_checks))
    nodes = tuple(Node(name) for name in analyses) + (Node("synthesis", tuple(analyses)),)
    if "critic" in policy.required_checks:
        nodes += (Node("critic", ("synthesis", *analyses)),)
    return nodes + (Node("verifier", ("synthesis",)),) if policy.verify else nodes


def violations(nodes, task, profile, policy=None, *, previous=(), remaining=None):
    policy = policy or resolve(task, profile)
    issues = []
    names = {node.name for node in nodes}
    if len(nodes) != len(names):
        issues.append({"rule": "duplicate_node"})
    spend = model_nodes(nodes, task)
    available = policy.max_dispatches if remaining is None else remaining
    if len(spend) > available:
        issues.append({"rule": "dispatch_cap", "required": len(spend), "available": available})
    operation_count = len(names - CONTROL_NODES) + len(set(previous) - CONTROL_NODES)
    if operation_count > policy.max_operations:
        issues.append({"rule": "operation_cap", "required": operation_count, "available": policy.max_operations})
    graph = TopologicalSorter()
    for node in nodes:
        if node.name not in CONTROL_NODES and node.name not in METHODS:
            issues.append({"rule": "unregistered_operation", "node": node.name})
        elif node.name == "verifier":
            if not policy.verify:
                issues.append({"rule": "verifier_unavailable", "node": node.name})
        elif node.name != "synthesis" and ("metacognition" if node.name == "critic" else node.name) not in policy.allowed_operations:
            issues.append({"rule": "operation_disallowed", "node": node.name})
        if REQUIRES.get(node.name, 0) > len(task.sources):
            issues.append({"rule": "missing_records", "node": node.name})
        for dep in node.dependencies:
            if dep not in names:
                issues.append({"rule": "missing_dependency", "node": node.name, "dependency": dep})
        graph.add(node.name, *node.dependencies)
    try:
        graph.prepare()
    except CycleError:
        issues.append({"rule": "cycle"})
    dependencies = {n.name: n.dependencies for n in nodes}
    reachable = set()
    remaining = list(dependencies.get("synthesis", ()))
    while remaining:
        name = remaining.pop()
        if name not in reachable:
            reachable.add(name)
            remaining.extend(dependencies.get(name, ()))
    if "synthesis" not in names or reachable != names - CONTROL_NODES:
        issues.append({"rule": "incomplete_synthesis"})
    for check in ("critic", "verifier"):
        if check in names and "synthesis" not in dependencies.get(check, ()):
            issues.append({"rule": "review_requires_draft", "node": check})
    for required in policy.required_checks:
        if required not in names and not (required == "epistemic" and required in previous):
            issues.append({"rule": "missing_evidence_check" if required == "epistemic" else "missing_critic"})
    return issues


def revision_nodes(operation=None, verify=False, review=True):
    dependencies = (operation,) if operation else ()
    analyses = (Node(operation),) if operation else ()
    nodes = analyses + (Node("synthesis", dependencies),)
    nodes += (Node("critic", ("synthesis", *dependencies)),) if review else ()
    return nodes + (Node("verifier", ("synthesis",)),) if verify else nodes


def reviews(policy):
    # A preset ablation without metacognition revises without the review it removed; custom mode keeps the
    # review so an allowlist without metacognition is still refused there.
    return policy.mode == "custom" or "metacognition" in policy.allowed_operations


def assess_proposal(proposal: Plan, task, profile, policy, previous, remaining):
    if proposal.decision != "continue":
        return None, [{"rule": f"planner_{proposal.decision}"}]
    if len(proposal.selected) != 1:
        return None, [{"rule": "select_one_followup"}]
    operation = proposal.selected[0]
    nodes = revision_nodes(operation, policy.verify, reviews(policy))
    if operation in previous:
        return None, [{"rule": "operation_already_completed", "node": operation}]
    if proposal.estimated_dispatches != len(model_nodes(nodes, task)):
        return None, [{"rule": "proposal_cost_mismatch", "node": operation}]
    issues = violations(nodes, task, profile, policy, previous=previous, remaining=remaining)
    return (nodes, []) if not issues else (None, issues)


async def propose_revision(task, profile, policy, previous, remaining, snapshot, generate, note):
    baseline = revision_nodes(verify=policy.verify, review=reviews(policy))
    if "metareasoning" not in policy.allowed_operations or remaining < 4 + policy.verify:
        return baseline
    candidates = [name for name in FOLLOWUP_OPERATIONS if name not in previous and not violations(
        revision_nodes(name, policy.verify, reviews(policy)), task, profile, policy, previous=previous, remaining=remaining - 1
    )]
    if not candidates:
        return baseline
    try:
        proposal = await generate(
            Plan,
            "Suggest at most one new analysis operation that could address a material audit issue using existing records. "
            "Choose from candidate_operations. Count the new operation if model-backed, plus one synthesis and one review"
            + (" and one verification" if policy.verify else "") + ". Use stop if no operation adds value.",
            {**snapshot, "candidate_operations": candidates, "remaining_dispatches": remaining - 1},
            node="metareasoning", repair=False,
        )
    except (InvalidOutput, ProviderFailure) as error:
        if isinstance(error, ProviderFailure) and str(error) not in {"provider_failure", "provider_unreachable"}:
            raise
        note("plan.proposal_rejected", {"violations": [{"rule": "planner_unavailable"}]})
        return baseline
    revised, issues = assess_proposal(proposal, task, profile, policy, previous, remaining - 1)
    note("plan.proposal_accepted" if revised else "plan.proposal_rejected",
         {"selected": proposal.selected, "decision": proposal.decision,
          "reason": proposal.stopping_reason, "violations": issues})
    return revised or baseline


def model_nodes(nodes, task):
    numeric = bool(task.sources) and all(source.value is not None for source in task.sources)
    return {node.name for node in nodes if node.name != "pattern" or not numeric}


async def run_graph(nodes, task, policy, generate, note, update, snapshot):
    graph = TopologicalSorter({n.name: n.dependencies for n in nodes})
    graph.prepare()
    results = {}
    incomplete = set()
    dependencies = {n.name: n.dependencies for n in nodes}
    workers = asyncio.Semaphore(2)

    async def run_node(name):
        async with workers:
            prior = {**snapshot, **{dep: results[dep].model_dump() for dep in dependencies[name] if dep in results}}
            missing = incomplete.intersection(dependencies[name])
            if missing:
                prior["incomplete_operations"] = sorted(missing)
            note("node.started", {"node": name, "dependencies": dependencies[name]})
            if name == "synthesis":
                update("EVALUATING", {"check": "validated dependency results"})
                update("SYNTHESIZING", {"method": POLICY})
                output = await generate(Answer, "Answer the objective. Use the supplied records and checked findings. "
                                        "Preserve disagreements, limitations and missing evidence. If an earlier draft "
                                        "and audit are present, address the audit's supported revision requests and "
                                        "any verification issues.", prior, node=name)
            elif name == "verifier":
                draft = results["synthesis"]
                claims = [{"claim": index, "statement": finding.statement, "classification": finding.status,
                           "evidence_refs": finding.evidence_refs}
                          for index, finding in enumerate(draft.findings) if finding.status in BACKED and finding.evidence_refs]
                if not claims:
                    note("node.skipped", {"node": name, "reason": "no_evidence_backed_claims"})
                    return name, SKIPPED
                cited = {ref for claim in claims for ref in claim["evidence_refs"]}
                # Compact on purpose: the objective, the claims and the records they cite. The draft prose
                # and earlier drafting context never reach the second provider.
                try:
                    output = await generate(Verification, VERIFY_INSTRUCTION, {"claims": claims},
                                            node=name, model=task.verifier,
                                            sources=[s for s in task.sources if s.id in cited
                                                     # Memory is never shown to the verifier as a record.
                                                     and not s.id.startswith("memory.")])
                except (ProviderFailure, InvalidOutput, Limit) as error:
                    # The check is advisory to release: losing it is a visible limitation, never a lost draft.
                    reason = (str(error) if isinstance(error, ProviderFailure) else
                              "repair_budget" if isinstance(error, Limit) else "invalid_output")
                    # Cancellation and infrastructure failures (allowance, credentials, a model or agent other than
                    # the one requested) say nothing about the system under test: the run stops and is excluded,
                    # instead of completing as if the check were merely unavailable.
                    if reason in {"cancelled", "provider_quota", "provider_auth", "model_mismatch"}:
                        raise
                    note("node.limited", {"node": name, "error_type": reason})
                    return name, None
            elif name == "critic":
                output = await generate(Audit, "Audit the draft labeled synthesis against the original objective and records. "
                                        "Use audit_status revise for actionable material defects and list each in required_revisions. "
                                        "Use limited when the records cannot resolve a question, and pass where coverage is sufficient.",
                                        prior, node=name)
            else:
                async def dispatch(schema, instruction):
                    if name in {"causal", "flexibility"}:
                        instruction += f" Examine up to {policy.alternatives} plausible alternatives if the available evidence warrants them."
                    return await generate(schema, instruction, prior, node=name)
                try:
                    output = await execute(name, task, dispatch)
                except (ProviderFailure, InvalidOutput) as error:
                    optional = (policy.mode == "deep" and name == "pattern") or (
                        policy.mode == "adaptive" and name == "flexibility"
                    )
                    reason = str(error) if isinstance(error, ProviderFailure) else "invalid_output"
                    if not optional or reason not in {"provider_failure", "provider_unreachable", "invalid_output"}:
                        raise
                    note("node.limited", {"node": name, "error_type": reason})
                    return name, None
                note("operation.completed", {"name": name, "version": 1, "result": output.model_dump()})
            note("node.completed", {"node": name})
            return name, output

    pending = set()
    try:
        while graph.is_active():
            pending.update(asyncio.create_task(run_node(name)) for name in graph.get_ready())
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            # Observe every done task even when two siblings fail in the same tick.
            outcomes = await asyncio.gather(*done, return_exceptions=True)
            for outcome in outcomes:
                if isinstance(outcome, BaseException):
                    raise outcome
                name, output = outcome
                if output is None:
                    incomplete.add(name)
                elif output is not SKIPPED:
                    results[name] = output
                graph.done(name)
    finally:
        for job in pending:
            job.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
    return results, incomplete
