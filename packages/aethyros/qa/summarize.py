"""Summarize a qa/operations.py JSONL export: one line per operation."""
import json,sys
for line in open(sys.argv[1]):
    try: d=json.loads(line)
    except ValueError: print(line[:300].strip()); continue
    kinds=[e["kind"] for e in d["trace"]]
    err=[e["detail"].get("error_type") for e in d["trace"] if e["kind"]=="FAILED"]
    print(d["operation"],d["status"],"attempts=%d"%kinds.count("attempt.started"),err or "")
