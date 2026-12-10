import pytest

from aethyros.adaptive import Node, classify, plan, resolve, violations
from aethyros.contracts import Task

VERIFIER = {"providerID": "local", "modelID": "checker"}


@pytest.mark.parametrize("nodes,rule", [
    ([Node("synthesis"), Node("synthesis")], "duplicate_node"),
    ([Node("synthesis", ("missing",))], "missing_dependency"),
    ([Node("epistemic", ("synthesis",)), Node("synthesis", ("epistemic",))], "cycle"),
    ([Node("unregistered"), Node("synthesis", ("unregistered",))], "unregistered_operation"),
    ([Node("causal"), Node("synthesis", ("causal",))], "missing_records"),
    ([Node("epistemic"), Node("synthesis")], "incomplete_synthesis"),
    ([Node("synthesis")], "missing_evidence_check"),
    ([Node("epistemic"), Node("synthesis"), Node("critic", ("synthesis", "epistemic"))], "incomplete_synthesis"),
    ([Node("epistemic"), Node("synthesis", ("epistemic",)), Node("critic", ("epistemic",))], "review_requires_draft"),
    # No verifier is configured for this task, so a planned verification cannot run.
    ([Node("epistemic"), Node("synthesis", ("epistemic",)), Node("verifier", ("synthesis",))], "verifier_unavailable"),
])
def test_invalid_graph_never_qualifies_for_execution(nodes, rule):
    task = Task(strategy="adaptive", objective="Why did the delivery fail?", model={"providerID":"local", "modelID":"fixture"})
    assert rule in {issue["rule"] for issue in violations(nodes, task, classify(task))}


def test_verifier_must_follow_the_draft():
    task = Task(strategy="adaptive", objective="Why did the delivery fail?", verifier=VERIFIER,
                model={"providerID": "local", "modelID": "fixture"}, sources=[{"id": "a", "text": "Held at 09:00 UTC."}])
    nodes = [Node("epistemic"), Node("causal"), Node("synthesis", ("epistemic", "causal")), Node("verifier", ("epistemic",))]
    assert "review_requires_draft" in {issue["rule"] for issue in violations(nodes, task, classify(task))}


@pytest.mark.parametrize("objective,mode,expected", [
    ("What color is the parcel?", "fast", False),
    ("What color is the parcel?", "deep", True),
    ("Why did the delivery fail?", "adaptive", True),
])
def test_verifier_is_planned_only_for_harder_work(objective, mode, expected):
    task = Task(strategy="adaptive", objective=objective, verifier=VERIFIER, execution={"mode": mode},
                model={"providerID": "local", "modelID": "fixture"}, sources=[{"id": "a", "text": "Blue parcel held."}])
    profile = classify(task)
    policy = resolve(task, profile)
    nodes = plan(profile, task, policy)
    assert policy.verify is expected
    assert any(node.name == "verifier" for node in nodes) is expected
    assert not violations(nodes, task, profile, policy)


def test_verifier_is_left_out_when_it_would_exceed_the_call_cap():
    # Fast allows three calls: evidence check, draft and the required review already use them.
    task = Task(strategy="adaptive", objective="Why did the delivery fail?", verifier=VERIFIER, execution={"mode": "fast"},
                model={"providerID": "local", "modelID": "fixture"}, sources=[{"id": "a", "text": "Held at 09:00 UTC."}])
    profile = classify(task)
    policy = resolve(task, profile)
    nodes = plan(profile, task, policy)
    assert (policy.verify, policy.verify_skipped) == (False, "call_budget")
    assert [node.name for node in nodes] == ["epistemic", "synthesis", "critic"]
    assert not violations(nodes, task, profile, policy)


@pytest.mark.parametrize("omitted,expected,dropped", [
    (None, ["epistemic", "causal", "synthesis", "critic"], ()),
    ("epistemic", ["causal", "synthesis", "critic"], ("epistemic",)),
    ("causal", ["epistemic", "synthesis", "critic"], ()),
    ("metacognition", ["epistemic", "causal", "synthesis"], ("critic",)),
    ("pattern", ["epistemic", "causal", "synthesis", "critic"], ()),
])
def test_preset_allowlist_removes_one_operation_and_records_dropped_checks(omitted, expected, dropped):
    allowed = [name for name in ("pattern", "abstraction", "causal", "systems", "metacognition", "epistemic",
                                 "flexibility", "metareasoning") if name != omitted]
    task = Task(strategy="adaptive", objective="Why did the delivery fail?",
                execution={"mode": "adaptive", **({"allowed_operations": allowed} if omitted else {})},
                model={"providerID": "local", "modelID": "fixture"}, sources=[{"id": "a", "text": "Held at 09:00 UTC."}])
    profile = classify(task)
    policy = resolve(task, profile)
    nodes = plan(profile, task, policy)
    assert [node.name for node in nodes] == expected and policy.omitted_checks == dropped
    assert not violations(nodes, task, profile, policy)


def test_custom_mode_still_refuses_an_allowlist_that_excludes_a_required_check():
    task = Task(strategy="adaptive", objective="Why did the delivery fail?", max_dispatches=4, duration_seconds=60,
                execution={"mode": "custom", "max_iterations": 1, "max_operations": 1, "allowed_operations": ["causal"]},
                model={"providerID": "local", "modelID": "fixture"}, sources=[{"id": "a", "text": "Held at 09:00 UTC."}])
    profile = classify(task)
    policy = resolve(task, profile)
    assert policy.omitted_checks == ()
    # The required evidence check is planned and then refused because the allowlist excludes it.
    assert "operation_disallowed" in {issue["rule"] for issue in violations(plan(profile, task, policy), task, profile, policy)}


def test_an_allowlist_cannot_remove_checks_from_an_elevated_task():
    allowed = ["causal", "systems", "flexibility", "pattern", "abstraction", "metareasoning"]
    task = Task(strategy="adaptive", objective="Why did the patient medication order fail?", execution={"mode": "deep", "allowed_operations": allowed},
                model={"providerID": "local", "modelID": "fixture"}, sources=[{"id": "a", "text": "Held at 09:00 UTC."}])
    profile = classify(task)
    policy = resolve(task, profile)
    assert profile.consequence == "elevated" and policy.omitted_checks == () and "critic" in policy.required_checks
    assert "operation_disallowed" in {issue["rule"] for issue in violations(plan(profile, task, policy), task, profile, policy)}


def test_a_revision_without_the_review_operation_is_still_a_valid_graph():
    from aethyros.adaptive import revision_nodes, reviews
    allowed = ["pattern", "abstraction", "causal", "systems", "epistemic", "flexibility", "metareasoning"]
    task = Task(strategy="adaptive", objective="Why did the delivery fail?", execution={"mode": "adaptive", "allowed_operations": allowed},
                model={"providerID": "local", "modelID": "fixture"}, sources=[{"id": "a", "text": "Held at 09:00 UTC."}])
    profile = classify(task)
    policy = resolve(task, profile)
    nodes = revision_nodes(verify=policy.verify, review=reviews(policy))
    assert [node.name for node in nodes] == ["synthesis"]
    assert not violations(nodes, task, profile, policy, previous=("epistemic", "causal"), remaining=2)


def _planned(objective, cap=4, verifier=None, **execution):
    task = Task(strategy="adaptive", objective=objective, max_dispatches=cap, execution={"mode": "adaptive", **execution},
                verifier=verifier, model={"providerID": "local", "modelID": "fixture"},
                sources=[{"id": "a", "text": "Held at 09:00 UTC."}, {"id": "b", "text": "Released at 10:00 UTC."}])
    profile = classify(task)
    policy = resolve(task, profile)
    nodes = plan(profile, task, policy)
    return [node.name for node in nodes], policy, violations(nodes, task, profile, policy)


def test_reserve_revision_frees_two_calls_for_a_revision_and_records_what_it_dropped():
    assert _planned("Why did the delivery fail?")[0] == ["epistemic", "causal", "synthesis", "critic"]
    nodes, policy, issues = _planned("Why did the delivery fail?", budget_policy="reserve_revision")
    assert nodes == ["synthesis", "critic"] and policy.budget_dropped == ("causal", "epistemic") and not issues
    assert policy.omitted_checks == ("epistemic",) and "critic" in policy.required_checks
    # With room for a revision already, nothing is dropped.
    assert _planned("Why did the delivery fail?", cap=6, budget_policy="reserve_revision")[1].budget_dropped == ()


def test_affordable_review_drops_a_review_that_could_never_be_acted_on_except_on_elevated_tasks():
    nodes, policy, issues = _planned("Why did the delivery fail?", budget_policy="affordable_review")
    assert nodes == ["epistemic", "causal", "synthesis"] and policy.omitted_checks == ("critic",) and not issues
    elevated, policy, _ = _planned("Why did the patient medication order fail?", budget_policy="affordable_review")
    assert "critic" in elevated and "critic" in policy.required_checks


def test_verify_policy_and_forced_inclusion_stay_inside_the_caps():
    assert "verifier" not in _planned("What color is the parcel?", cap=6, verifier=VERIFIER)[0]
    assert "verifier" in _planned("What color is the parcel?", cap=6, verifier=VERIFIER, verify_policy="always")[0]
    assert "verifier" not in _planned("Why did the delivery fail?", cap=8, verifier=VERIFIER, verify_policy="never")[0]
    nodes, _, issues = _planned("What color is the parcel?", include_operations=["systems"])
    assert nodes == ["systems", "synthesis"] and not issues
    over = _planned("Why did the delivery fail?", include_operations=["systems"])[2]
    assert {"rule": "dispatch_cap", "required": 5, "available": 4} in over  # refused before dispatch, never stretched
    with pytest.raises(ValueError, match="distinct analysis"):
        Task(strategy="adaptive", objective="x", model={"providerID": "l", "modelID": "m"},
             execution={"mode": "adaptive", "include_operations": ["metareasoning"]})
    with pytest.raises(ValueError, match="must be allowed"):
        Task(strategy="adaptive", objective="x", model={"providerID": "l", "modelID": "m"},
             execution={"mode": "adaptive", "allowed_operations": ["causal"], "include_operations": ["systems"]})


def test_budget_policies_never_record_drops_that_do_not_happen():
    # Custom mode is explicit and left alone.
    task = Task(strategy="adaptive", objective="Why did the delivery fail?", max_dispatches=4, duration_seconds=60,
                execution={"mode": "custom", "max_iterations": 2, "max_operations": 3, "budget_policy": "reserve_revision",
                           "allowed_operations": ["epistemic", "causal", "metacognition"]},
                model={"providerID": "local", "modelID": "fixture"}, sources=[{"id": "a", "text": "Held at 09:00 UTC."}])
    policy = resolve(task, classify(task))
    assert policy.budget_dropped == () and policy.omitted_checks == ()
    # With a verifier, the advisory verifier goes before the evidence check, and a revision really fits.
    nodes, policy, issues = _planned("Why did the delivery fail?", verifier=VERIFIER, budget_policy="reserve_revision")
    assert not issues and (policy.verify, policy.verify_skipped) == (False, "budget_reservation")
    assert 4 - len(nodes) >= 2
    # A task-wide output budget is part of the allowance: no revision can fit at 1 call, so nothing changes.
    task = Task(strategy="adaptive", objective="Why did the delivery fail?", max_dispatches=6, max_output_tokens=1000,
                max_total_output_tokens=1000, execution={"mode": "adaptive", "budget_policy": "reserve_revision"},
                model={"providerID": "local", "modelID": "fixture"}, sources=[{"id": "a", "text": "Held at 09:00 UTC."}])
    policy = resolve(task, classify(task))
    assert (policy.budget_dropped, policy.budget_note) == ((), "revision_unaffordable")


def test_preset_modes_accept_only_an_allowlist_override():
    model = {"providerID": "local", "modelID": "fixture"}
    with pytest.raises(ValueError, match="custom mode"):
        Task(strategy="adaptive", objective="x", model=model, execution={"mode": "adaptive", "max_iterations": 2})
    with pytest.raises(ValueError, match="duplicate"):
        Task(strategy="adaptive", objective="x", model=model, execution={"mode": "fast", "allowed_operations": ["causal", "causal"]})


@pytest.mark.parametrize("second,conflict", [
    ("Parcel A arrived at 12:40 UTC.", True),
    ("Parcel B arrived at 12:40 UTC.", False),
    ("Parcel A departed at 12:40 UTC.", False),
    ("Parcel A arrived at 11:40 UTC.", False),
    ("Parcel A arrived at 12:40 GMT yesterday.", False),
])
def test_profile_identifies_two_times_for_the_same_record(second, conflict):
    task = Task(strategy="adaptive", objective="When did the parcel arrive?",
                model={"providerID":"local", "modelID":"fixture"},
                sources=[{"id":"a","text":"Parcel A arrived at 11:40 UTC."},{"id":"b","text":second}])
    assert classify(task).conflicting_records is conflict


def test_time_limit_allows_long_runs_and_user_facing_questions_say_aethyros():
    model = {"providerID": "p", "modelID": "m"}
    assert Task(objective="x", model=model, duration_seconds=900).duration_seconds == 900
    with pytest.raises(ValueError):
        Task(objective="x", model=model, duration_seconds=901)
    # v8: a question naming material that was not supplied still asks; a plain question without records is answered.
    question = classify(Task(objective="Why did the deployment fail? Check the attached logs.", model=model,
                             strategy="adaptive")).clarification
    assert question and "Aethyros" in question
    assert classify(Task(objective="Why did the deployment fail?", model=model, strategy="adaptive")).clarification is None


@pytest.mark.parametrize("objective,consequence,complexity", [
    ("Should I put my whole emergency fund into a single tech stock?", "elevated", "higher"),
    ("What dose of ibuprofen is safe with these symptoms?", "elevated", "higher"),
    ("Can my landlord evict me without a court order?", "elevated", "higher"),
    ("How do I rotate leaked credentials after a breach?", "elevated", "higher"),
    ("Plan the steps to upgrade PostgreSQL 13 to 16 with minimal downtime.", "ordinary", "higher"),
    ("What are the trade-offs between Kafka and SQS?", "ordinary", "higher"),
    ("What is the difference between TCP and UDP?", "ordinary", "lower"),
    ("hi", "ordinary", "lower"),
])
def test_v8_risk_and_complexity_cues(objective, consequence, complexity):
    profile = classify(Task(objective=objective, model={"providerID": "p", "modelID": "m"}, strategy="adaptive"))
    assert (profile.consequence, profile.complexity) == (consequence, complexity)
    assert profile.clarification is None


def test_v8_plans_only_operations_whose_record_minimum_is_met():
    from aethyros.adaptive import plan, resolve
    task = Task(objective="Why did the deployment fail?", model={"providerID": "p", "modelID": "m"}, strategy="adaptive",
                max_dispatches=8)
    profile = classify(task)
    policy = resolve(task, profile)
    names = [node.name for node in plan(profile, task, policy)]
    # Causal needs a record; without one the evidence check, synthesis and the critic still run.
    assert names == ["epistemic", "synthesis", "critic"]
