"""Eight-operation conformance export (plan 2.11).

For every operation: one redacted input/result pair, one meaningful failure, and, with --live, a
separate real-provider activation validated against the operation's schema.

  .venv/bin/python qa/conformance.py --fixture /tmp/aethyros-conn.json \
      [--live /tmp/aethyros-live.json --live-model opencode/deepseek-v4.1-flash-free] [--out docs/conformance]

Failures exported per operation:
  insufficient_input  (operations that declare a minimum): NEEDS_USER_INPUT, zero dispatches
  budget              invalid model output with one dispatch allowed: BUDGET_EXCEEDED (repair is charged)
Exit status is non-zero if any check fails. Secrets, task/session/request ids and tokens are not exported.
"""
import argparse
import json
from pathlib import Path
import re
import sys
import time
from uuid import uuid4
import httpx

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from aethyros.operations import METHODS, REQUIRES  # noqa: E402
from qa.operations import CASES  # noqa: E402

ID = re.compile(r"\b(?:ses|msg|prt|per)_[A-Za-z0-9]+\b|\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b")

def redact(value):
    if isinstance(value,str): return ID.sub("<id>",value)
    if isinstance(value,list): return [redact(v) for v in value]
    if isinstance(value,dict):
        return {k:("<redacted>" if k in {"request_id","session","token","Authorization"} else redact(v)) for k,v in value.items()}
    return value

def client(path):
    env=json.loads(Path(path).read_text())
    return httpx.Client(base_url=env["AETHYROS_URL"],headers={"Authorization":"Bearer "+env["AETHYROS_TOKEN"]},trust_env=False,timeout=60)

def run(c,task,wait=240):
    path=c.post("/v1/tasks",json=task,headers={"Idempotency-Key":str(uuid4())}).raise_for_status().json()["status_url"]
    end=time.time()+wait
    while time.time()<end:
        r=c.get(path+"/result").raise_for_status()
        if r.status_code==200:
            return r.json(),c.get(path+"/trace").raise_for_status().json()
        time.sleep(.3)
    raise TimeoutError(task["operation"])

def task_for(name,provider,model,sources=None,**extra):
    question,texts=CASES[name]
    return {"objective":question,"strategy":"operation","operation":name,"max_dispatches":2,
            "model":{"providerID":provider,"modelID":model},
            "sources":sources if sources is not None else [{"id":f"S{i+1}","text":t} for i,t in enumerate(texts)],**extra}

def summary(result,trace):
    kinds=[e["kind"] for e in trace]
    return {"status":result["status"],"dispatches":kinds.count("dispatch.reserved"),"attempts":kinds.count("attempt.started"),
            "detail":redact(trace[-1]["detail"]) if trace else None}

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--fixture",required=True)
    parser.add_argument("--fixture-model",default="halo-fixture/halo-stream-fixture")
    parser.add_argument("--live")
    parser.add_argument("--live-model",default="opencode/deepseek-v4.1-flash-free")
    parser.add_argument("--out",type=Path,default=Path("docs/conformance"))
    args=parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=True)
    fprov,fmodel=args.fixture_model.split("/",1)
    problems=[]
    report={"operations":{}}
    with client(args.fixture) as fx:
        listed={o["name"]:o for o in fx.get("/v1/operations").raise_for_status().json()}
        if set(listed)!=set(METHODS):
            problems.append("operation listing differs from METHODS")
        for name,(schema,_) in METHODS.items():
            row={"version":listed.get(name,{}).get("version")}
            task=task_for(name,fprov,fmodel)
            result,trace=run(fx,task)
            ok=result["status"]=="COMPLETED"
            if ok:
                try: schema.model_validate(result["result"])
                except Exception as error:
                    ok=False; problems.append(f"{name}: result fails schema ({type(error).__name__})")
            else:
                problems.append(f"{name}: fixture pair ended {result['status']}")
            row["pair"]={"input":redact(task),"result":redact(result["result"]),"summary":summary(result,trace),"valid":ok}
            failures={}
            if REQUIRES[name]>0:
                short=task_for(name,fprov,fmodel,sources=[{"id":f"S{i}","text":"record"} for i in range(REQUIRES[name]-1)])
                r,t=run(fx,short)
                failures["insufficient_input"]=summary(r,t)
                if r["status"]!="NEEDS_USER_INPUT" or failures["insufficient_input"]["attempts"]:
                    problems.append(f"{name}: insufficient input did not stop before dispatch")
            bad=task_for(name,fprov,fmodel,max_dispatches=1)
            bad["objective"]="invalid-output-test"
            r,t=run(fx,bad)
            failures["budget"]=summary(r,t)
            if r["status"]!="BUDGET_EXCEEDED" or failures["budget"]["attempts"]!=1:
                problems.append(f"{name}: invalid output with one dispatch did not end BUDGET_EXCEEDED after one attempt")
            row["failures"]=failures
            report["operations"][name]=row
            print(name,"pair",result["status"],"failures",{k:v["status"] for k,v in failures.items()},flush=True)
    if args.live:
        provider,model=args.live_model.split("/",1)
        live={}
        with client(args.live) as lv:
            for name,(schema,_) in METHODS.items():
                task=task_for(name,provider,model)
                result,trace=run(lv,task)
                valid=False
                if result["status"]=="COMPLETED":
                    try: schema.model_validate(result["result"]); valid=True
                    except Exception: pass
                live[name]={"model":args.live_model,"input":redact(task),"result":redact(result["result"]),
                            "summary":summary(result,trace),"schema_valid":valid}
                if not valid: problems.append(f"{name}: live activation not schema-valid ({result['status']})")
                print(name,"live",result["status"],"valid" if valid else "INVALID",flush=True)
        report["live_activation"]=live
    report["problems"]=problems
    (args.out/"conformance.json").write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n")
    print("problems:",problems or "none")
    sys.exit(1 if problems else 0)

if __name__=="__main__":
    main()
