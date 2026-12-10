"""Show kind sequence and final detail for the newest tasks (redacted fields only)."""
import json
from pathlib import Path
import sys
import httpx
env=json.loads(Path(sys.argv[1]).read_text())
with httpx.Client(base_url=env["AETHYROS_URL"],headers={"Authorization":"Bearer "+env["AETHYROS_TOKEN"]},trust_env=False) as c:
    for t in c.get("/v1/tasks",params={"limit":int(sys.argv[2]) if len(sys.argv)>2 else 8}).json():
        tr=c.get(f"/v1/tasks/{t['id']}/trace").json()
        print(t["status"],t["objective"][:40],"|",[e["kind"] for e in tr if e["kind"] not in {"CREATED","VALIDATING","CLASSIFYING","PLANNING","RUNNING"}],tr[-1]["detail"] if t["status"]!="COMPLETED" else "")
