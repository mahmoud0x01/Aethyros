"""Run each operation against the selected engine model and export its trace."""
import argparse
import json
from pathlib import Path
import time
from uuid import uuid4
import httpx

CASES = {
    "pattern": ("Which observations recur and how strong is that pattern?", ["Late receipt on Monday","Late receipt on Tuesday","On-time receipt on Wednesday"]),
    "abstraction": ("Derive a reusable rule and test where it breaks in a booking queue.",["Books are allocated to the first eligible reader.","A priority reservation can move ahead."]),
    "causal": ("Evaluate competing explanations for the later deliveries.",["Average receipt time rose after a route change.","The new routes are longer and carry more stops.","No controlled experiment was performed."]),
    "systems": ("Map the known dependencies and possible downstream effects.",["Scanner input feeds dispatch.","Dispatch sends orders to receiving.","Receiving can report rejected transfers to dispatch."]),
    "metacognition": ("Audit the supplied draft against both requested deliverables.",["Original request asks for elapsed time and evidence of lateness.","Draft says transit took 150 minutes and omits lateness.","No promised delivery time was supplied."]),
    "epistemic": ("Which claims about duration and delay can these records support?",["Parcel A left at 09:10 UTC.","Parcel A arrived at 11:40 the same day UTC."]),
    "flexibility": ("Reassess the delay hypothesis using the revised receipt.",["Originally receipt at 12:40 suggested a late arrival against a noon promise.","A signed correction supersedes it with 11:40 the same day."]),
    "metareasoning": ("Choose the least costly sufficient strategy for the unresolved duration question. Allow at most two dispatches.",["The only observation is a departure time. Arrival time is missing."]),
}

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("connection",type=Path)
    parser.add_argument("provider")
    parser.add_argument("model")
    args=parser.parse_args()
    env=json.loads(args.connection.read_text())
    failed=False
    with httpx.Client(base_url=env["AETHYROS_URL"],headers={"Authorization":"Bearer "+env["AETHYROS_TOKEN"]},trust_env=False) as client:
        for name,(question,sources) in CASES.items():
            task={"objective":question,"strategy":"operation","operation":name,"max_dispatches":2,
                "model":{"providerID":args.provider,"modelID":args.model},
                "sources":[{"id":f"S{i+1}","text":s} for i,s in enumerate(sources)]}
            path=client.post("/v1/tasks",json=task,headers={"Idempotency-Key":str(uuid4())}).raise_for_status().json()["status_url"]
            while True:
                response=client.get(path+"/result").raise_for_status()
                if response.status_code==200: break
                time.sleep(.5)
            print(json.dumps({"operation":name,"path":path,**response.json(),
                              "trace":client.get(path+"/trace").raise_for_status().json()}),flush=True)
            failed |= response.json()["status"]!="COMPLETED"
    raise SystemExit(int(failed))
if __name__=="__main__":
    main()

