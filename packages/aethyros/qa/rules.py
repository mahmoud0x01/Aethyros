"""Print the redacted validation rules recorded for recent tasks that retried or failed (rule names only)."""
import json
from pathlib import Path
import sys
import httpx
env=json.loads(Path(sys.argv[1]).read_text())
with httpx.Client(base_url=env["AETHYROS_URL"],headers={"Authorization":"Bearer "+env["AETHYROS_TOKEN"]},trust_env=False) as c:
    for t in c.get("/v1/tasks",params={"limit":30}).json():
        rules=[(e["detail"].get("schema"),e["detail"].get("rule")) for e in c.get(f"/v1/tasks/{t['id']}/trace").json() if e["kind"]=="validation.failed"]
        if rules: print(t["status"],t["strategy"],rules)
