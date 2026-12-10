"""Compare two freshly admitted tasks and report observable results."""
import argparse
import json
from pathlib import Path
import time
from uuid import uuid4
import httpx

def main():
    p=argparse.ArgumentParser()
    p.add_argument("connection",type=Path)
    p.add_argument("provider")
    p.add_argument("model")
    p.add_argument("--withdraw-receipt",action="store_true")
    args=p.parse_args()
    env=json.loads(args.connection.read_text())
    group=str(uuid4())
    task={"objective":"Determine elapsed transit time and whether lateness or its cause can be established.",
          "model":{"providerID":args.provider,"modelID":args.model},"comparison_id":group,
          "sources":[{"id":"dispatch","text":"Parcel A left at 09:10 UTC."},{"id":"receipt","text":"Parcel A arrived at 11:40 UTC on the same date."}]}
    if args.withdraw_receipt:
        task["sources"]=task["sources"][:1]
    failed=False
    with httpx.Client(base_url=env["AETHYROS_URL"],headers={"Authorization":"Bearer "+env["AETHYROS_TOKEN"]},trust_env=False) as client:
        for strategy in ("direct","fixed"):
            task["strategy"]=strategy
            res=client.post("/v1/tasks",json=task,headers={"Idempotency-Key":group+strategy}).raise_for_status()
            path=res.json()["status_url"]
            for _ in range(250):
                row=client.get(path+"/result").raise_for_status()
                if row.status_code==200: break
                time.sleep(.6)
            trace=client.get(path+"/trace").json()
            print(json.dumps({"strategy":strategy,"id":res.json()["id"],**row.json(),"trace":[[e["kind"],e["detail"]] for e in trace if e["kind"] in ("attempt.finished","FAILED","BUDGET_EXCEEDED")]}),flush=True)
            failed |= row.json()["status"]!="COMPLETED"
    raise SystemExit(int(failed))
if __name__=="__main__":
    main()

