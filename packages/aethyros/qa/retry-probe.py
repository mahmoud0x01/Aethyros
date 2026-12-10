"""Run one live operation and print the engine's own retry/status messages (no records involved).
  .venv/bin/python qa/retry-probe.py /tmp/aethyros-live.json flexibility opencode deepseek-v4.1-flash-free
"""
import json,sys,time,uuid
from pathlib import Path
import httpx
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from qa.operations import CASES
env=json.loads(Path(sys.argv[1]).read_text())
name,provider,model=sys.argv[2:5]
q,texts=CASES[name]
eng=httpx.Client(base_url=env["AETHYROS_SERVER_URL"],auth=("aethyros",env["AETHYROS_SERVER_PASSWORD"]),trust_env=False,headers={"x-aethyros-directory":env["AETHYROS_WORKSPACE"]})
c=httpx.Client(base_url=env["AETHYROS_URL"],headers={"Authorization":"Bearer "+env["AETHYROS_TOKEN"]},trust_env=False)
p=c.post("/v1/tasks",json={"objective":q,"strategy":"operation","operation":name,"max_dispatches":2,"model":{"providerID":provider,"modelID":model},
  "sources":[{"id":f"S{i+1}","text":t} for i,t in enumerate(texts)]},headers={"Idempotency-Key":str(uuid.uuid4())}).json()["status_url"]
seen=set()
for i in range(120):
    for sid,s in eng.get("/session/status").json().items():
        k=json.dumps(s,sort_keys=True)
        if k not in seen: seen.add(k); print(round(i*.25,1),k[:600],flush=True)
    r=c.get(p+"/result")
    if r.status_code==200: print("RESULT",r.json()["status"]); break
    time.sleep(.25)
