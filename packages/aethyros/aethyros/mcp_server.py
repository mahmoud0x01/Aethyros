"""Aethyros MCP server (duo-v2; duo-v4): gives engine sessions (the worker, and Aethyros's brain)
Aethyros's pattern memory and its memory of earlier sessions directly, and lets the worker ask Aethyros for help.

The engine names tools <server>_<tool>, so sessions see aethyros_pattern_search, aethyros_pattern_record,
aethyros_memory_search and aethyros_ask.

Standard input/output, JSON-RPC 2.0, newline-delimited (MCP stdio transport). Standard library only, so the engine can
start it with the app's bundled Python as a plain script:

    python3.12 -E -s -B <Resources>/aethyros/mcp_server.py

It reaches the Aethyros service with the address and token the service writes to <AETHYROS_DATA>/service.json at start.
"""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

PROTOCOL = "2024-11-05"
TOOLS = [
    {"name": "pattern_search",
     "description": ("Search Aethyros's pattern memory: problems met in earlier tasks with their root cause and fix. Use it "
                     "when you hit an error or a failing test: pass the error line or a short description."),
     "inputSchema": {"type": "object", "properties": {
         "query": {"type": "string", "description": "The error message, failing command or a short description"},
         "limit": {"type": "integer", "minimum": 1, "maximum": 10, "default": 3}}, "required": ["query"]}},
    {"name": "pattern_record",
     "description": ("Add a solved problem to Aethyros's pattern memory so later tasks can reuse it: what failed, why, and "
                     "what fixed it. Record only problems you actually solved."),
     "inputSchema": {"type": "object", "properties": {
         "signature": {"type": "string", "description": "What failed: the tool or command and the error line"},
         "cause": {"type": "string", "description": "The root cause"},
         "fix": {"type": "string", "description": "What fixed it"}}, "required": ["signature", "fix"]}},
    {"name": "memory_search",
     "description": ("Search what Aethyros learned in earlier sessions: knowledge about projects and paths (with when it was "
                     "learned), techniques that solved problems, principles, and past sessions. Pass a path, a project "
                     "name or a description of the problem."),
     "inputSchema": {"type": "object", "properties": {
         "query": {"type": "string", "description": "A path, a project name, or the problem in a few words"},
         "limit": {"type": "integer", "minimum": 1, "maximum": 10, "default": 4}}, "required": ["query"]}},
    {"name": "ask",
     "description": ("Ask Aethyros, the team's lead, for help when you are stuck, going in circles, or unsure which way to "
                     "go. Aethyros reads your whole session and its memory of earlier sessions; its answer arrives as a "
                     "[Aethyros] message. Continue with what you can meanwhile."),
     "inputSchema": {"type": "object", "properties": {
         "question": {"type": "string", "description": "What you need to know or decide"},
         "tried": {"type": "string", "description": "What you tried and what happened"}}, "required": ["question"]}},
]


def service():
    root = Path(os.environ.get("AETHYROS_DATA") or Path.home() / ".aethyros").expanduser()
    data = json.loads((root / "service.json").read_text())
    return data["url"].rstrip("/"), data["token"]


def call(method, path, body=None):
    url, token = service()
    request = urllib.request.Request(url + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.loads(response.read() or b"{}")


def run_tool(name, args):
    if name == "pattern_search":
        query = str(args.get("query") or "").strip()
        if len(query) < 2:
            return "Give a query: the error line or a short description."
        found = call("GET", "/v1/patterns?" + urllib.parse.urlencode({"q": query[:600], "limit": int(args.get("limit") or 3)}))
        rows = found.get("patterns") or []
        if not rows:
            return "No matching pattern in Aethyros's memory."
        return "\n\n".join(f"#{r['id']} (seen in: {r.get('objective') or 'an earlier task'})\nProblem: {r['signature']}\n"
                           f"Cause: {r.get('cause') or 'unknown'}\nFix: {r.get('fix') or 'unknown'}" for r in rows)
    if name == "memory_search":
        query = str(args.get("query") or "").strip()
        if len(query) < 2:
            return "Give a query: a path, a project name or the problem."
        found = call("GET", "/v1/aethyros/memory?" + urllib.parse.urlencode({"q": query[:600], "limit": int(args.get("limit") or 4)}))
        rows = [r for r in found.get("memories") or [] if r.get("kind") != "episode"] or found.get("memories") or []
        if not rows:
            return "Aethyros has nothing about this from earlier sessions."
        return "\n\n".join(f"#{r['id']} {r['kind']} · learned {r.get('learned') or 'earlier'}: {r['title']}\n"
                           + (f"Subject: {r['subject']}\n" if r.get("subject") else "")
                           + (f"Applies when: {r['applies']}\n" if r.get("applies") else "") + r.get("body", "")[:2500]
                           for r in rows)
    if name == "ask":
        question = str(args.get("question") or "").strip()
        if len(question) < 3:
            return "Say what you need help with."
        try:
            call("POST", "/v1/duo/help", {"question": question[:2000], "tried": str(args.get("tried") or "")[:2000]})
        except urllib.error.HTTPError as error:
            if error.code == 409:
                return "Aethyros is not supervising a running task right now; continue on your own."
            raise
        return ("Aethyros is looking into it. Its answer will arrive as a [Aethyros] message; continue with what you can, or "
                "end your turn and wait for it.")
    if name == "pattern_record":
        saved = call("POST", "/v1/patterns", {"signature": str(args.get("signature") or "")[:600],
                                              "cause": str(args.get("cause") or "")[:1000], "fix": str(args.get("fix") or "")[:1000]})
        return f"Recorded as pattern #{saved.get('id')}."
    raise KeyError(name)


def handle(message):
    method, mid = message.get("method"), message.get("id")
    if method == "initialize":
        return {"protocolVersion": (message.get("params") or {}).get("protocolVersion") or PROTOCOL,
                "capabilities": {"tools": {"listChanged": False}}, "serverInfo": {"name": "aethyros", "version": "1"}}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        params = message.get("params") or {}
        try:
            text = run_tool(params.get("name"), params.get("arguments") or {})
            return {"content": [{"type": "text", "text": text}], "isError": False}
        except KeyError:
            raise ValueError(f"unknown tool {params.get('name')}")
        except Exception as error:   # the service is down or refused: reported to the model, not a protocol error
            return {"content": [{"type": "text", "text": f"Aethyros pattern memory is unavailable ({type(error).__name__})."}], "isError": True}
    if method == "ping":
        return {}
    if mid is None:      # notifications (initialized, cancelled) need no answer
        return None
    raise LookupError(method)


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        mid = message.get("id")
        try:
            result = handle(message)
            if mid is None:
                continue
            reply = {"jsonrpc": "2.0", "id": mid, "result": result}
        except LookupError as error:
            reply = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {error}"}}
        except ValueError as error:
            reply = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": str(error)}}
        sys.stdout.write(json.dumps(reply) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
