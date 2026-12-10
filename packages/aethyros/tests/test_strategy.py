from aethyros import strategy


def event(kind, **detail):
    return {"kind": kind, "detail": detail}


def call(number, contract, usage=None, outcome="completed", **context):
    return [event("dispatch.reserved", number=number, output_ceiling=None, **context),
            *([event("attempt.started", number=number, contract=contract, **context)] if contract else []),
            event("dispatch.settled", number=number, outcome=outcome, usage=usage)]


def task(strategy_name, status="COMPLETED", **extra):
    return {"id": "t", "input": {"strategy": strategy_name, **extra}, "status": status,
            "result": {"answer": "a", "findings": [], "uncertainties": []} if status == "COMPLETED" else None}


def test_a_dispatch_stopped_before_the_model_still_counts_in_cost():
    events = [*call(1, "Epistemic", {"input": 10, "output": 2}), *call(2, None, outcome="not_dispatched"),
              event("BUDGET_EXCEEDED", reason="deadline")]
    found = strategy.profile(task("fixed", status="BUDGET_EXCEEDED"), events)
    assert found["cost"]["calls"] == 2 and found["cost"]["input_tokens"] == 10
    assert [s["outcomes"] for s in found["cost"]["steps"]] == [["completed"], ["not_dispatched"]]
    assert found["outcome"]["release"] == "withheld"


def test_an_explicit_metacognition_run_is_named_for_its_operation_not_the_critic():
    found = strategy.profile(task("operation", operation="metacognition"), [*call(1, "Audit"), event("COMPLETED")])
    assert found["selected"] == ["metacognition"] and set(found["expected"]["steps"]) == {"metacognition"}


def test_an_operation_without_a_model_call_is_still_selected():
    events = [event("operation.completed", name="pattern", version=1, result={"findings": []}), event("COMPLETED")]
    found = strategy.profile(task("operation", operation="pattern"), events)
    assert found["selected"] == ["pattern"] and found["cost"]["calls"] == 0
    assert found["signals"]["operations"] == {"pattern": {"refs": 0, "refs_also_cited_in_answer": 0}}


def test_revisions_are_separate_steps_and_direct_calls_are_synthesis():
    events = [*call(1, "Answer", node="synthesis", iteration=1), *call(2, "Audit", node="critic", iteration=1),
              *call(3, "Answer", node="synthesis", iteration=2), event("COMPLETED")]
    steps = [(s["step"], s["iteration"]) for s in strategy.profile(task("adaptive"), events)["cost"]["steps"]]
    assert steps == [("synthesis", 1), ("critic", 1), ("synthesis", 2)]
    direct = strategy.profile(task("direct", status="FAILED"), [*call(1, None, outcome="not_dispatched"), event("FAILED")])
    assert direct["selected"] == ["synthesis"] and direct["outcome"]["release"] == "failed"
