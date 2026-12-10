import asyncio
from copy import deepcopy
import pytest
from pydantic import ValidationError
from aethyros.contracts import Answer, Task, verify
from aethyros.operations import METHODS, REQUIRES, InsufficientInput, execute

RECORDS=[{"id":"R1","text":"first record"},{"id":"R2","text":"second record"}]

def task(operation="pattern", sources=None):
    return Task(objective="Analyze supplied observations",strategy="operation",operation=operation,
                model={"providerID":"engine","modelID":"selected"},sources=list(RECORDS if sources is None else sources))

@pytest.mark.parametrize("name",[n for n,k in REQUIRES.items() if k])
def test_insufficient_input_is_typed_and_makes_no_call(name):
    calls=[]
    async def generate(schema,instruction):
        calls.append(schema)
    with pytest.raises(InsufficientInput) as caught:
        asyncio.run(execute(name,task(name,RECORDS[:REQUIRES[name]-1]),generate))
    assert caught.value.needed==REQUIRES[name] and calls==[]

def test_numeric_observations_have_reproducible_evidence():
    t=task(sources=[{"id":f"S{i}","text":"Measurement","value":v} for i,v in enumerate([2.,2.,3.])])
    original=deepcopy(t.model_dump())
    result=asyncio.run(execute("pattern",t,None))
    assert result.patterns == ["2 occurs 2 times."]
    assert result.findings[0].evidence_refs==["S0","S1"]
    assert t.model_dump()==original
    assert result.spurious_pattern_risks

@pytest.mark.parametrize("name",METHODS)
def test_operation_rejects_unstructured_completion(name):
    async def malformed(schema,instruction):
        return schema.model_validate_json('{"answer":"Looks good"}')
    with pytest.raises(ValidationError):
        asyncio.run(execute(name,task(name),malformed))

@pytest.mark.parametrize("name,fields",[
    ("systems",{"components":["A"],"edges":[{"source":"A","target":"missing","status":"hypothesis","relationship":"feeds"}],"feedback_loops":[],"bottlenecks":[],"downstream_effects":[]}),
    ("metareasoning",{"selected":["causal"],"decision":"continue","estimated_dispatches":4,"stopping_reason":"Inspect evidence"}),
    ("causal",{"hypotheses":[{"statement":"A caused B","confounders":[],"distinguishing_test":"Compare routes","supporting_refs":["fabricated"],"contradicting_refs":[]}],"identification_limits":[]}),
    ("flexibility",{"revisions":[{"original":"A","alternative":"B","decision":"revise","reason":"Receipt","falsification_condition":"Earlier receipt","new_evidence":["missing"]}]}),
])
def test_operation_specific_invariants(name,fields):
    async def generate(schema,instruction):
        return schema(answer="Insufficient evidence",findings=[],uncertainties=["Origin unclear"],**fields)
    with pytest.raises(ValueError):
        asyncio.run(execute(name,task(name),generate))

@pytest.mark.parametrize("status,refs",[("supported",[]),("observed",["foreign"]),("contradicted",["deleted"])])
def test_citations_are_scoped(status,refs):
    a=Answer(answer="A",findings=[{"statement":"Claim","status":status,"evidence_refs":refs}],uncertainties=[])
    with pytest.raises(ValueError):
        verify(a,[])

def test_duplicate_source_ids_rejected():
    with pytest.raises(ValueError):
        task(sources=[{"id":"a","text":"one"},{"id":"a","text":"two"}])

