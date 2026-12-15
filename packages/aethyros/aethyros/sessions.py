"""Real engine sessions for the dual-brain runtime (duo-v2).

The worker (Y) and Aethyros's brain (X) run as ordinary sessions of the Aethyros Engine with its full agent: its tools, the
user's MCP servers and skills. Aethyros drives them through the engine's session API:

  POST /session                         create (title, optional parentID)
  POST /session/{id}/prompt_async       send a message and return at once; a message sent while the session is busy
                                        joins the running loop at its next step (how X speaks to Y mid-run)
  GET  /session/{id}/message            the transcript: messages with parts (text, reasoning, tool calls and results)
  GET  /session/status                  busy / idle per session
  POST /session/{id}/abort              stop the current run (a pause)
  GET  /permission, POST /permission/{id}/reply   tool permission requests, answered once / always / reject
  POST /session/{id}/revert, /unrevert  rewind the session to before a message, and take that back
  DELETE /session/{id}/message/{mid}    drop a message for good
  GET  /question, POST /question/{id}/reply|reject   the engine's question tool: the worker asks the user
  GET  /session/{id}/todo               the worker's to-do list (todowrite)
  GET  /event                           the live event stream: thinking and replies arrive here as deltas
                                        (message.part.delta) and are stored only when the part ends
"""
import asyncio
import hashlib
import json
import mimetypes
import os
import re
from urllib.parse import quote

import httpx

WORKER_AGENT = "aethyros-worker"
BRAIN_AGENT = "aethyros-brain"
SOLO_AGENT = "aethyros-direct"   # Direct: the worker alone, with Aethyros's base prompt and nothing of the supervision


AGENT_TIMEOUT = 20
CLIENT_ABORT = 499   # the engine's answer while an abandoned request is still loading the folder's state


class EngineUnavailable(Exception):
    """The project's engine could not be reached or its state could not be loaded; the message names the status."""


class AgentsNotConfigured(Exception):
    """The engine answered, but this build does not carry the Aethyros agents (an older app)."""


class Sessions:
    def __init__(self, client):
        self.client = client

    async def available(self):
        """Whether the engine has the Aethyros agents (older app builds do not).

        A project folder's state is loaded on the first request for it, and on a cold machine that can outlast the
        request timeout. When the abandoned request's load is still pending, the engine answers every later /agent
        request for that folder with 499 until it restarts, so `AgentConfigError` carries the status rather than a bare
        False: the caller can recover (dispose the folder instance and load again) instead of blaming the project."""
        response = None
        for attempt in (0, 1):
            try:
                response = await self.client.get("/agent", timeout=AGENT_TIMEOUT)
            except (httpx.HTTPError, ValueError) as error:
                raise EngineUnavailable(type(error).__name__) from error
            if response.status_code != CLIENT_ABORT:
                break
            # The folder's load was abandoned mid-flight: drop that instance's state, then let the next request load it.
            if attempt == 0:
                await self.client.post("/instance/dispose", json={}, timeout=10)
        if response.status_code == CLIENT_ABORT:
            raise EngineUnavailable("the project's engine state did not load (HTTP 499)")
        if response.is_error:
            raise EngineUnavailable(f"GET /agent answered HTTP {response.status_code}")
        try:
            agents = response.json()
        except ValueError as error:
            raise EngineUnavailable("the engine's agent list was not JSON") from error
        names = {a.get("name") for a in agents}
        missing = {WORKER_AGENT, BRAIN_AGENT, SOLO_AGENT} - names
        if missing:
            raise AgentsNotConfigured(", ".join(sorted(missing)))
        return True

    async def create(self, title, parent=None):
        body = {"title": title, **({"parentID": parent} if parent else {})}
        return (await self.client.post("/session", json=body, timeout=15)).raise_for_status().json()["id"]

    async def prompt(self, session, text, *, agent, model, system=None, variant=None, files=()):
        """files: local paths attached to the message; the engine reads text files, lists folders and hands images and
        PDFs to the model."""
        parts = [{"type": "text", "text": text}] + [file_part(path) for path in files or ()]
        body = {"agent": agent, "model": model.model_dump(), "parts": parts,
                **({"system": system} if system else {}), **({"variant": variant} if variant else {})}
        (await self.client.post(f"/session/{session}/prompt_async", json=body, timeout=30)).raise_for_status()

    async def limit(self, model):
        """The model's context window in tokens (the engine's catalog), or None when unknown."""
        cache = getattr(self, "_limits", None)
        if cache is None:
            cache = self._limits = {}
        key = (model.providerID, model.modelID)
        if key not in cache:
            try:
                catalog = (await self.client.get("/provider", timeout=15)).raise_for_status().json()
                for provider in catalog.get("all") or []:
                    for mid, entry in (provider.get("models") or {}).items():
                        context = ((entry or {}).get("limit") or {}).get("context")
                        cache[(provider.get("id"), mid)] = context or None
            except (httpx.HTTPError, ValueError):
                return None
        return cache.get(key)

    async def compact(self, session, model):
        """Summarizes the session (the engine's compaction): earlier messages give way to a summary, and the session
        continues from it with a small context. Waits until the summary is written."""
        body = {"providerID": model.providerID, "modelID": model.modelID, "auto": False}
        (await self.client.post(f"/session/{session}/summarize", json=body, timeout=600)).raise_for_status()

    async def messages(self, session):
        return (await self.client.get(f"/session/{session}/message", timeout=30)).raise_for_status().json()

    async def status(self, session):
        """The session's run state: {"type": "idle" | "busy" | "retry", and for retry "attempt", "message", "next"}."""
        status = (await self.client.get("/session/status", timeout=10)).raise_for_status().json()
        return status.get(session) or {"type": "idle"}

    async def busy(self, session):
        return (await self.status(session)).get("type") in ("busy", "retry")

    async def abort(self, session):
        try:
            await self.client.post(f"/session/{session}/abort", json={}, timeout=10)
        except httpx.HTTPError:
            pass

    async def delete(self, session):
        try:
            await self.client.delete(f"/session/{session}", timeout=10)
        except httpx.HTTPError:
            pass

    async def info(self, session):
        return (await self.client.get(f"/session/{session}", timeout=10)).raise_for_status().json()

    async def revert(self, session, message):
        """Rewinds the session to just before `message`. The engine hides that message and every later one, and
        restores the files their steps changed from its own snapshots; those exist only for git-tracked files, so in any
        other folder only the conversation is rewound. The hidden messages come back on unrevert."""
        body = {"messageID": message}
        return (await self.client.post(f"/session/{session}/revert", json=body, timeout=60)).raise_for_status().json()

    async def unrevert(self, session):
        return (await self.client.post(f"/session/{session}/unrevert", json={}, timeout=60)).raise_for_status().json()

    async def settle(self, session):
        """Drops the messages a revert hid, before the session continues. The engine would drop them itself at the next
        prompt, but the runner counts the session's history before it prompts, so they must be gone first."""
        mark = ((await self.info(session)).get("revert") or {}).get("messageID")
        if not mark:
            return 0
        ids = [(m.get("info") or {}).get("id") for m in await self.messages(session)]
        if mark not in ids:
            return 0
        dropped = ids[ids.index(mark):]
        for message in dropped:
            (await self.client.delete(f"/session/{session}/message/{message}", timeout=10)).raise_for_status()
        return len(dropped)

    async def permissions(self):
        data = (await self.client.get("/permission", timeout=10)).raise_for_status().json()
        return data.get("data", data) if isinstance(data, dict) else data

    async def reply(self, request, decision):
        (await self.client.post(f"/permission/{request}/reply", json={"reply": decision}, timeout=10)).raise_for_status()

    async def questions(self):
        """Questions the engine's question tool is waiting on, across sessions."""
        data = (await self.client.get("/question", timeout=10)).raise_for_status().json()
        return data.get("data", data) if isinstance(data, dict) else data

    async def answer(self, request, answers):
        """answers: one list of chosen labels (or typed text) per question, in order."""
        (await self.client.post(f"/question/{request}/reply", json={"answers": answers}, timeout=10)).raise_for_status()

    async def dismiss(self, request):
        (await self.client.post(f"/question/{request}/reject", json={}, timeout=10)).raise_for_status()

    async def todos(self, session):
        try:
            data = (await self.client.get(f"/session/{session}/todo", timeout=10)).raise_for_status().json()
        except (httpx.HTTPError, ValueError):
            return []
        return data if isinstance(data, list) else []

    async def events(self, handle, stop):
        """Follows the engine's event stream and calls handle(event) for each event until stop() is true. Reconnects
        after a dropped connection; returns quietly when the engine has no stream."""
        delay = 0.5
        while not stop():
            try:
                async with self.client.stream("GET", "/event", timeout=httpx.Timeout(10, read=None)) as response:
                    if response.status_code >= 400:
                        return
                    delay = 0.5
                    async for line in response.aiter_lines():
                        if stop():
                            return
                        if not line.startswith("data:"):
                            continue
                        try:
                            event = json.loads(line[5:].strip())
                        except ValueError:
                            continue
                        handle(event.get("payload") if isinstance(event.get("payload"), dict) else event)
            except (httpx.HTTPError, asyncio.TimeoutError):
                pass
            await asyncio.sleep(delay)
            delay = min(delay * 2, 5)

    async def child_output(self, child, handle, stop):
        """An explicit viewer or a timed check may subscribe to one child's text and reasoning deltas."""
        def filter_event(event):
            data = event.get("properties") or {}
            if (event.get("type") == "message.part.delta" and data.get("sessionID") == child
                    and data.get("field") == "text" and isinstance(data.get("delta"), str)):
                handle({"id": data.get("partID"), "delta": data["delta"]})
        await self.events(filter_event, stop)


# ---- reading a transcript ----------------------------------------------------------------------------------------------

def parts(messages):
    """Every part of every message, in order, with its message's role and error."""
    for message in messages or []:
        info = message.get("info") or {}
        for part in message.get("parts") or []:
            yield info, part


def tool_view(part):
    """A compact, comparable view of one tool part."""
    state = part.get("state") or {}
    data = state.get("input") or {}
    target = data.get("command") or data.get("filePath") or data.get("path") or data.get("url") or data.get("pattern") or ""
    output = state.get("output") if isinstance(state.get("output"), str) else ""
    return {"tool": part.get("tool") or "", "status": state.get("status") or "", "title": state.get("title") or "",
            "target": str(target)[:300], "output": (output or state.get("error") or "")[-1500:],
            "error": state.get("status") == "error", "exit": (state.get("metadata") or {}).get("exit")}


EDIT_TOOLS = ("edit", "write", "patch", "apply_patch", "multiedit")


def kind_of(tool):
    name = (tool or "").lower()
    if name in EDIT_TOOLS:
        return "edit"
    if name in ("bash", "shell"):
        return "shell"
    if name in ("read", "list", "ls"):
        return "read"
    if name in ("grep", "glob", "search", "codesearch", "lsp"):
        return "search"
    if name in ("webfetch", "websearch") or name.startswith(("browse", "browser")):
        return "web"
    if name in ("todowrite", "todoread", "task", "skill", "question"):
        return "agent"
    return "mcp" if "_" in name else "other"


def diff_of(data, metadata, limit=80):
    """A unified diff of an edit, from the engine's metadata when it has one, else from the edit's own input."""
    import difflib
    text = metadata.get("diff") if isinstance(metadata.get("diff"), str) else None
    if not text and isinstance(data.get("oldString"), str) and isinstance(data.get("newString"), str):
        text = "\n".join(difflib.unified_diff(data["oldString"].splitlines(), data["newString"].splitlines(), lineterm="", n=2))
    if not text and isinstance(data.get("content"), str):
        text = "\n".join("+" + line for line in data["content"].splitlines()[:limit])
    if not text and isinstance(data.get("patchText") or data.get("patch"), str):
        text = data.get("patchText") or data.get("patch")
    lines = [l for l in (text or "").splitlines() if not l.startswith(("---", "+++", "Index:", "===="))]
    return "\n".join(lines[:limit])


def tool_card(part):
    """Everything the group chat needs to draw one tool call: what kind, on what, and what came back."""
    state = part.get("state") or {}
    data = state.get("input") or {}
    metadata = state.get("metadata") or {}
    tool = part.get("tool") or ""
    kind = kind_of(tool)
    card = {"pid": part.get("id"), "tool": tool, "kind": kind, "status": state.get("status") or "pending",
            "title": str(state.get("title") or "")[:200], "call": part.get("callID") or ""}
    path = data.get("filePath") or data.get("path")
    if path:
        card["path"] = str(path)[:300]
    if kind == "shell":
        card["command"] = str(data.get("command") or "")[:600]
        if "exit" in metadata:
            card["exit"] = metadata.get("exit")
    if kind == "edit" and state.get("status") in ("completed", "error"):
        diff = diff_of(data, metadata)
        card["diff"] = diff
        card["added"] = sum(1 for l in diff.splitlines() if l.startswith("+"))
        card["removed"] = sum(1 for l in diff.splitlines() if l.startswith("-"))
    if kind == "search":
        card["query"] = str(data.get("pattern") or data.get("query") or "")[:200]
    if kind == "web":
        card["url"] = str(data.get("url") or data.get("query") or "")[:300]
    if kind == "mcp":
        server, _, name = tool.partition("_")
        card["server"], card["name"] = server, name
    output = state.get("output") if isinstance(state.get("output"), str) else (metadata.get("output") or metadata.get("preview") or "")
    if state.get("status") == "error":
        output = str(state.get("error") or output)
    if output:
        card["output"] = str(output)[-1200:]
    times = state.get("time") or {}
    if times.get("start") and times.get("end"):
        card["ms"] = times["end"] - times["start"]
    return card


def transcript(messages, budget=24000):
    """The whole session as text for Aethyros's brain: what was asked, the worker's thinking summaries, its tool calls
    and results, its replies, and Aethyros's own earlier messages. Long sessions keep the first request and the most
    recent part."""
    lines = []
    for info, part in parts(messages):
        role = info.get("role") or "?"
        kind = part.get("type")
        if kind == "text" and part.get("text"):
            who = "user" if role == "user" else "worker"
            lines.append(f"[{who}] {part['text'].strip()}")
        elif kind == "reasoning" and part.get("text"):
            lines.append(f"[worker thinking] {part['text'].strip()}")
        elif kind == "tool":
            view = tool_view(part)
            lines.append(f"[tool {view['tool']} {view['status']}] {view['target'] or view['title']}"
                         + (f"\n  -> {view['output'][-600:]}" if view["output"] else ""))
    text = "\n".join(lines)
    if len(text) <= budget:
        return text
    head = lines[0][:2000] if lines else ""
    return head + "\n[... earlier part of the session omitted ...]\n" + text[-(budget - len(head) - 60):]


FAILURE_MARKS = ("traceback (most recent call last)", "error:", "failed", "fail:", " fails", "exception", "exit code 1",
                 "command not found", "no such file", "assertionerror", "syntaxerror", "cannot find")


def context_used(messages):
    """Tokens in the session's context: what the latest model call read and wrote (its input, cached input and output),
    or 0 before the first call. A summary (compaction) resets it: the next call reads only the summary and what came
    after it."""
    for message in reversed(messages or []):
        info = message.get("info") or {}
        tokens = info.get("tokens") if info.get("role") == "assistant" else None
        if not tokens:
            continue
        total = tokens.get("total") or 0
        if not total:
            cache = tokens.get("cache") or {}
            total = (tokens.get("input") or 0) + (tokens.get("output") or 0) + (cache.get("read") or 0) + (cache.get("write") or 0)
        if total:
            return int(total)
    return 0


def compactions(messages):
    """Ids of the session's compaction parts (where the engine summarized what came before)."""
    return [part.get("id") for message in messages or [] for part in message.get("parts") or []
            if part.get("type") == "compaction" and part.get("id")]


def failed(view):
    """A tool result that reports a failure (a tool error, or a command whose output says it failed)."""
    if view["error"]:
        return True
    if view.get("exit") not in (None, 0):
        return True
    if view.get("exit") == 0:
        return False
    text = view["output"].lower()
    return view["tool"] in ("bash", "shell") and any(mark in text for mark in FAILURE_MARKS)


def signature(view):
    """What makes two failures 'the same': the tool, its target, and the first error-looking line."""
    lines = [l.strip() for l in view["output"].splitlines() if l.strip()]
    first = next((l for l in lines if any(m in l.lower() for m in FAILURE_MARKS)), lines[-1] if lines else "")
    return f"{view['tool']}: {view['target'][:120]} :: {first[:200]}"


def digest_of(text):
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def turn_start(messages, since_ms):
    """The first user message the engine recorded at or after `since_ms` (a turn's admission): where that turn, and
    everything after it, begins in the worker's session. None when nothing of it reached the worker."""
    for message in messages or []:
        info = message.get("info") or {}
        if info.get("role") == "user" and ((info.get("time") or {}).get("created") or 0) >= since_ms:
            return info.get("id")
    return None


def last_text(messages):
    """The final assistant text of the last assistant message, and its error if any."""
    for message in reversed(messages or []):
        info = message.get("info") or {}
        if info.get("role") != "assistant":
            continue
        text = "".join(p.get("text", "") for p in message.get("parts") or [] if p.get("type") == "text").strip()
        return text, info.get("error")
    return "", None


def file_part(path):
    """An attachment as the engine's file part (file:// URL)."""
    path = os.path.abspath(os.path.expanduser(path))
    mime = "application/x-directory" if os.path.isdir(path) else (mimetypes.guess_type(path)[0] or "text/plain")
    if mime.startswith("text/") or mime in ("application/json", "application/xml", "application/javascript"):
        mime = "text/plain"
    return {"type": "file", "mime": mime, "url": "file://" + quote(path), "filename": os.path.basename(path) or path}


def todos_of(part):
    """The to-do list a todowrite call wrote (its input), or None for any other tool."""
    if (part.get("tool") or "").lower() != "todowrite":
        return None
    data = (part.get("state") or {}).get("input") or {}
    items = data.get("todos")
    if not isinstance(items, list):
        return None
    return [{"content": str(t.get("content") or "")[:300], "status": str(t.get("status") or "pending"),
             "priority": str(t.get("priority") or "medium"), "id": str(t.get("id") or i)}
            for i, t in enumerate(items) if isinstance(t, dict) and t.get("content")][:40]


RATE = re.compile(r"rate.?limit|too many requests|\b429\b", re.I)
QUOTA = re.compile(r"quota|insufficient.?(credit|balance|funds)|billing|payment required|\b402\b|exceeded your|free.?usage|credits", re.I)
AUTH = re.compile(r"unauthori[sz]ed|invalid.{0,12}(api.?key|token)|authentication|forbidden|\b40[13]\b|api key", re.I)
CONTEXT = re.compile(r"context.{0,20}(length|window|limit)|maximum context|too many tokens|prompt is too long|token limit", re.I)
OVERLOAD = re.compile(r"overloaded|unavailable|\b50[0234]\b|bad gateway|server error|capacity", re.I)
NETWORK = re.compile(r"timed? ?out|timeout|econn|enotfound|network|socket|fetch failed|connection", re.I)
MODEL = re.compile(r"model.{0,30}(not found|does not exist|not supported|unavailable)|no such model|unknown model", re.I)


def classify_error(error, model=None):
    """A failure of a model call, as the chat shows it: kind, a short title, the provider's message, and the facts that
    help (HTTP status, provider, model, whether retrying could help)."""
    if not error:
        return None
    if isinstance(error, str):
        error = {"name": "UnknownError", "data": {"message": error}}
    name = str(error.get("name") or "UnknownError")
    data = error.get("data") if isinstance(error.get("data"), dict) else {}
    message = str(data.get("message") or error.get("message") or "")
    body = str(data.get("responseBody") or "")
    status = data.get("statusCode")
    text = " ".join([name, message, body, str(status or "")])
    if name == "MessageAbortedError":
        kind = "aborted"
    elif name == "ProviderAuthError" or (status in (401, 403)) or AUTH.search(text):
        kind = "auth"
    elif name == "MessageOutputLengthError":
        kind = "output_length"
    elif name == "ContextOverflowError" or CONTEXT.search(text):
        kind = "context"
    elif status == 402 or QUOTA.search(text):
        kind = "quota"
    elif status == 429 or RATE.search(text):
        kind = "rate_limit"
    elif MODEL.search(text) or status == 404:
        kind = "model"
    elif (isinstance(status, int) and status >= 500) or OVERLOAD.search(text):
        kind = "overloaded"
    elif NETWORK.search(text):
        kind = "network"
    else:
        kind = "unknown"
    title = {"aborted": "The run was stopped", "auth": "The provider refused the API key",
             "output_length": "The reply hit the model's output limit", "context": "The conversation no longer fits the model",
             "quota": "The provider's quota or credit ran out", "rate_limit": "The provider is rate limiting requests",
             "model": "The provider does not offer this model", "overloaded": "The provider is overloaded or down",
             "network": "The provider could not be reached", "unknown": "The model call failed"}[kind]
    detail = message or body or name
    if body and body not in detail:
        detail = f"{detail}\n{body}"
    out = {"kind": kind, "title": title, "name": name, "message": detail[:1500],
           "retryable": bool(data.get("isRetryable")) or kind in ("rate_limit", "overloaded", "network")}
    if isinstance(status, int):
        out["status"] = status
    provider = data.get("providerID") or (model.providerID if model is not None else None)
    if provider:
        out["provider"] = str(provider)
    if model is not None:
        out["model"] = model.modelID
    return out
