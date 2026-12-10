"""Diagnose why a live operation fails validation: run one dispatch and print the raw model text and the
pydantic error locations. Benign QA fixture records only; never run on private records.

  .venv/bin/python qa/diagnose.py /tmp/aethyros-live.json causal opencode/deepseek-v4.1-flash-free
"""
import asyncio
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from pydantic import ValidationError
from aethyros.contracts import Task
from aethyros.engine import Engine
from aethyros.operations import METHODS
from qa.operations import CASES

async def main():
    env=json.loads(Path(sys.argv[1]).read_text())
    name=sys.argv[2]
    provider,model=sys.argv[3].split("/",1)
    question,texts=CASES[name]
    task=Task(objective=question,strategy="operation",operation=name,max_dispatches=2,model={"providerID":provider,"modelID":model},
              sources=[{"id":f"S{i+1}","text":t} for i,t in enumerate(texts)])
    engine=Engine(env["AETHYROS_SERVER_URL"],env["AETHYROS_SERVER_PASSWORD"],env["AETHYROS_WORKSPACE"],"native")
    schema,instruction=METHODS[name]
    captured={}
    original=engine.native
    async def spy(task,system,text_input,note):
        record=await original(task,system,text_input,note)
        captured.update(record)
        return record
    engine.native=spy
    try:
        await engine.generate(task,schema,instruction,lambda *a,**k:None)
        print("VALID")
    except ValidationError as error:
        print("RAW:",captured.get("text","")[:3000])
        for e in error.errors():
            print("ERR",e["loc"],e["type"],e["msg"])
    except Exception as error:
        print("OTHER",type(error).__name__,str(error)[:300],"RAW:",captured.get("text","")[:1500])
    finally:
        await engine.close()
asyncio.run(main())
