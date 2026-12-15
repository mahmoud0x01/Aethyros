"""The Aethyros host: runs Aethyros where there is no native app (Linux).

It starts the Aethyros Engine (the bundled Node runtime with the engine sidecar) and the Aethyros service
(``aethyros.desktop``: embedded PostgreSQL and the task API), serves the web interface, and relays the interface's
calls to both. The engine's password and the service's token never reach the interface: it holds one random key for
this launch, given in the ready line and kept in a cookie.

    python -E -s -B -m aethyros.host [--resources DIR] [--port N] [--open]

Prints ``AETHYROS_READY <url>`` on stdout when everything is up (the Tauri shell opens that URL), and stops the engine
and the service when it exits or when the process that started it goes away.

Layout of the resources folder (the same as the macOS bundle's Resources):

    bin/node                       Node runtime
    sidecar/sidecar-host.mjs       the engine sidecar (out/main, node_modules)
    python/bin/python3.12          Python runtime with the service's dependencies
    aethyros/                      this package
    ui/                            the web interface
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import quote

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

ENGINE_USER = "aethyros"
DIRECTORY_HEADER = "x-aethyros-directory"
WORKER, BRAIN, DIRECT = "aethyros-worker", "aethyros-brain", "aethyros-direct"
COOKIE = "aethyros_key"
CSP = "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'"

# What every Aethyros agent is and how it works (the same text as AethyrosAgent.swift).
AGENT_PROMPT = """You are Aethyros, an agent that does software and research work on the user's computer with the tools you are given: reading and searching files, editing them, running commands, fetching pages, and any MCP tools and skills the user has connected. You run inside the Aethyros app, whose chat shows your thinking, your tool calls and their results, and your replies.

# How you work
- Understand the request before you act. Read the code, files or pages that matter; do not guess what you can check.
- For work with several steps, plan first and keep the plan current with the todowrite tool; mark one item in progress at a time and tick items off as you finish them.
- Prefer small, verifiable steps. After a change, run the relevant build, test or command to confirm it works, and say plainly when you could not verify something.
- Follow the conventions of the project you are in: its style, libraries, structure and tests. Never assume a library is available; check how the project already does it.
- Edit files with the edit tools rather than by printing them. Do not create files you do not need, and never commit, push or delete data unless the user asked for it.
- When only the user can decide something that blocks you (an ambiguous requirement, an irreversible or destructive choice, a credential or preference), ask with the question tool: one clear question with a few short options. Do not ask what you can find out yourself.
- Keep secrets secret: never print API keys, tokens or passwords from files or the environment.
- For a task or phase that needs specialized skills, call aethyros_skills_route and read only the chosen skills. If the returned options conflict and the user's request or known preference does not resolve them, use the question tool with those options. Add a skill only when the user explicitly asks.

# How you communicate
- Be direct and concise. Lead with the answer or the result, then what matters about it.
- Refer to code as path:line so the user can find it. Use Markdown where it helps reading.
- Explain a command that changes the user's system before you run it.
- Report what you actually did and saw. If something failed, say what and why, and what you would try next.
- Never invent URLs, paths, APIs or results."""


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def data_root():
    root = Path(os.environ.get("AETHYROS_DATA") or Path.home() / ".aethyros").expanduser()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


# ---- the engine's profile and configuration ----------------------------------------------------------------------------

def profile(root):
    """The engine's own folders, shared with no other app."""
    base = root / "engine"
    folders = {name: base / name for name in ("data", "config", "cache", "state")}
    for folder in folders.values():
        folder.mkdir(parents=True, exist_ok=True)
    adopt(folders, base)
    return folders


def adopt(folders, base):
    """First launch: the keys and history of an OpenCode installation on this machine are copied, once."""
    marker = base / ".adopted"
    if marker.exists():
        return
    home = Path.home()
    for source, target in ((home / ".local/share/opencode", folders["data"] / "aethyros"),
                           (home / ".config/opencode", folders["config"] / "aethyros")):
        if source.is_dir() and not target.exists():
            partial = target.with_name(target.name + ".partial")
            shutil.rmtree(partial, ignore_errors=True)
            shutil.copytree(source, partial, symlinks=True, ignore=shutil.ignore_patterns("node_modules", "*.lock"))
            partial.rename(target)
    marker.write_text(time.strftime("%Y-%m-%dT%H:%M:%S"))


def custom_providers(root):
    try:
        return json.loads((root / "providers.json").read_text()).get("providers") or []
    except (OSError, ValueError):
        return []


def engine_entries(providers):
    """Providers Aethyros added (OpenAI-compatible), as engine configuration."""
    entries = {}
    for provider in providers:
        models = {}
        for model in provider.get("models") or []:
            entry = {"name": model.get("name") or model["id"], "tool_call": bool(model.get("tools", True))}
            if model.get("context"):
                entry["limit"] = {"context": model["context"], "output": model.get("output") or min(model["context"], 16384)}
            models[model["id"]] = entry
        entries[provider["id"]] = {"npm": "@ai-sdk/openai-compatible", "name": provider["name"],
                                   "options": {"baseURL": provider["baseURL"]}, "models": models}
    return entries


def engine_config(root, resources, python):
    raw = os.environ.get("AETHYROS_ENGINE_CONFIG_CONTENT") or "{}"
    try:
        config = json.loads(raw)
    except ValueError:
        config = {}
    providers = config.get("provider") or {}
    for key, entry in engine_entries(custom_providers(root)).items():
        providers.setdefault(key, entry)
    if providers:
        config["provider"] = providers
    disabled = config.get("disabled_providers") or []
    if "opencode" not in disabled:
        disabled.append("opencode")            # no built-in free tier
    config["disabled_providers"] = disabled
    guarded = {"edit": "ask", "bash": "ask", "browse_*": "ask", "browser_*": "ask"}
    skill_write = {"aethyros_skills_add_skill": "ask", "aethyros_add_skill": "ask"}
    guarded.update(skill_write)
    delegation = {"task": {"*": "deny", "aethyros-researcher": "allow", "aethyros-implementer": "allow",
                           "aethyros-evaluator": "allow"}}
    worker_prompt = AGENT_PROMPT + ("\nWhen it materially helps, use task with aethyros-researcher for evidence or "
        "aethyros-implementer for a bounded change, or aethyros-evaluator for an independent review. "
        "State the goal, permitted scope, constraints and expected verification. "
        "Use background mode for independent work and avoid overlapping writes. Integrate and verify the result yourself.")
    agents = config.get("agent") or {}
    agents[WORKER] = {"description": "Aethyros worker: does the user's task under Aethyros's supervision",
                      "mode": "subagent", "hidden": True, "permission": {**guarded, **delegation}, "prompt": worker_prompt}
    agents[BRAIN] = {"description": "Aethyros brain: investigates in the background and supervises the worker",
                     "mode": "subagent", "hidden": True, "permission": {**guarded, "task": "deny"}, "prompt": AGENT_PROMPT}
    agents[DIRECT] = {"description": "Aethyros Direct: the worker alone, no supervision",
                      "mode": "subagent", "hidden": True, "permission": {**skill_write, **delegation}, "prompt": worker_prompt}
    agents["aethyros-researcher"] = {"description": "Read-only researcher. Reports evidence and uncertainty.", "mode": "subagent",
        "prompt": AGENT_PROMPT + "\nInvestigate the brief. Report concrete evidence and what remains uncertain. Do not edit or delegate.",
        "permission": {**guarded, "edit": "deny", "bash": "deny", "task": "deny"}}
    agents["aethyros-implementer"] = {"description": "Implements and verifies a bounded change.", "mode": "subagent",
        "prompt": AGENT_PROMPT + "\nImplement the assigned changes, stay inside their scope, and report exact verification. Do not delegate.",
        "permission": {**guarded, "task": "deny"}}
    agents["aethyros-evaluator"] = {"description": "Evaluator. Reviews work against acceptance criteria.",
        "mode": "subagent", "permission": {**guarded, **dict.fromkeys(skill_write, "deny"), "edit": "deny", "bash": "deny", "task": "deny"},
        "prompt": AGENT_PROMPT + "\nReview the work against the stated acceptance criteria. Check evidence, report concrete gaps and uncertainty, and do not edit or delegate."}
    config["agent"] = agents
    servers = config.get("mcp") or {}
    servers["aethyros"] = {"type": "local", "enabled": True,
                           "command": [str(python), "-E", "-s", "-B", str(resources / "aethyros" / "mcp_server.py")],
                           "environment": {"AETHYROS_DATA": str(root)}}
    servers["aethyros_skills"] = {**servers["aethyros"], "command": [*servers["aethyros"]["command"], "--skills"]}
    config["mcp"] = servers
    return config


# ---- the two processes -------------------------------------------------------------------------------------------------

class Host:
    def __init__(self, resources, root):
        self.resources, self.root = resources, root
        self.python = Path(sys.executable)
        self.node = Path(os.environ.get("AETHYROS_NODE") or resources / "bin" / "node")
        self.sidecar = resources / "sidecar" / "sidecar-host.mjs"
        self.workspace = root / "workspace"
        self.workspace.mkdir(mode=0o700, exist_ok=True)
        self.logs = root / "logs"
        self.logs.mkdir(exist_ok=True)
        self.engine_port, self.engine_password = free_port(), secrets.token_hex(32)
        self.service_port, self.service_token = free_port(), secrets.token_hex(32)
        self.engine = self.service = None
        self.key = secrets.token_urlsafe(24)       # the interface's key for this launch
        self.restarting = threading.Lock()

    @property
    def engine_url(self):
        return f"http://127.0.0.1:{self.engine_port}"

    @property
    def service_url(self):
        return f"http://127.0.0.1:{self.service_port}"

    def engine_auth(self):
        return "Basic " + base64.b64encode(f"{ENGINE_USER}:{self.engine_password}".encode()).decode()

    def start_engine(self):
        if not self.node.exists() or not self.sidecar.exists():
            raise RuntimeError(f"The Aethyros Engine is missing from {self.resources}")
        folders = profile(self.root)
        env = {k: v for k, v in os.environ.items() if k != "DEBUG"}
        env.update({
            "AETHYROS_ENGINE_CONFIG_CONTENT": json.dumps(engine_config(self.root, self.resources, self.python)),
            "AETHYROS_ENGINE_CLIENT": "desktop",
            "AETHYROS_ENGINE_EXPERIMENTAL_BACKGROUND_SUBAGENTS": "true",
            "XDG_DATA_HOME": str(folders["data"]), "XDG_CONFIG_HOME": str(folders["config"]),
            "XDG_CACHE_HOME": str(folders["cache"]), "XDG_STATE_HOME": str(folders["state"]),
            "AETHYROS_ENGINE_EXPERIMENTAL_FILEWATCHER": "true",
            "AETHYROS_ENGINE_DISABLE_EMBEDDED_WEB_UI": "true",
            "AETHYROS_ENGINE_PROVIDER_DIAGNOSTICS": str(folders["state"] / "provider-diagnostics.jsonl"),
            "PATH": os.pathsep.join([str(Path.home() / ".bun/bin"), str(Path.home() / ".local/bin"),
                                     os.environ.get("PATH") or "/usr/local/bin:/usr/bin:/bin"]),
        })
        log = open(self.logs / "engine.log", "wb")
        self.engine = subprocess.Popen([str(self.node), str(self.sidecar)], stdin=subprocess.PIPE, stdout=log, stderr=log,
                                       env=env, cwd=self.workspace, start_new_session=True)
        start = {"type": "start", "hostname": "127.0.0.1", "port": self.engine_port, "password": self.engine_password,
                 "userDataPath": str(folders["state"])}
        self.engine.stdin.write((json.dumps(start) + "\n").encode())
        self.engine.stdin.flush()
        self.wait(f"{self.engine_url}/global/health", {"Authorization": self.engine_auth()}, self.engine, 30, "engine.log")

    def start_service(self):
        env = {"AETHYROS_TOKEN": self.service_token, "AETHYROS_WORKSPACE": str(self.workspace),
               "AETHYROS_SERVER_URL": self.engine_url, "AETHYROS_SERVER_PASSWORD": self.engine_password,
               "AETHYROS_SERVER_USERNAME": ENGINE_USER, "PYTHONDONTWRITEBYTECODE": "1", "AETHYROS_ROUTE": "auto",
               "AETHYROS_DATA": str(self.root), "AETHYROS_PORT": str(self.service_port), "HOME": str(Path.home()),
               "TMPDIR": os.environ.get("TMPDIR") or "/tmp", "LANG": os.environ.get("LANG") or "C.UTF-8",
               "PATH": "/usr/local/bin:/usr/bin:/bin"}
        log = open(self.logs / "service.log", "wb")
        self.service = subprocess.Popen([str(self.python), "-E", "-s", "-B", "-m", "aethyros.desktop"], stdout=log,
                                        stderr=log, env=env, cwd=self.resources, start_new_session=True)
        self.wait(f"{self.service_url}/health", {"Authorization": f"Bearer {self.service_token}"}, self.service, 120,
                  "service.log")

    def wait(self, url, headers, process, seconds, log):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"It stopped while starting; see {self.logs / log}")
            try:
                if httpx.get(url, headers=headers, timeout=2, trust_env=False).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.15)
        raise RuntimeError(f"It did not become ready in {seconds} s; see {self.logs / log}")

    def stop_engine(self):
        engine, self.engine = self.engine, None
        if engine is None or engine.poll() is not None:
            return
        try:
            engine.stdin.write(b'{"type":"stop"}\n')
            engine.stdin.flush()
            engine.wait(5)
        except Exception:
            engine.terminate()
            try:
                engine.wait(3)
            except subprocess.TimeoutExpired:
                engine.kill()

    def restart_engine(self):
        """New providers reach the engine through its configuration: restart it on the same port and password, so the
        service keeps its connection."""
        with self.restarting:
            self.stop_engine()
            self.start_engine()

    def stop(self):
        service, self.service = self.service, None
        if service is not None and service.poll() is None:
            service.terminate()                # it stops PostgreSQL on its way out
            try:
                service.wait(15)
            except subprocess.TimeoutExpired:
                service.kill()
        self.stop_engine()


# ---- the interface's server ----------------------------------------------------------------------------------------------

HOP = {"host", "content-length", "connection", "keep-alive", "transfer-encoding", "cookie", "authorization", "origin",
       "referer", "accept-encoding"}


def app_for(host):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    ui = host.resources / "ui"
    client = httpx.AsyncClient(timeout=httpx.Timeout(60, connect=5), trust_env=False)

    def allowed(request):
        return secrets.compare_digest(request.cookies.get(COOKIE, ""), host.key)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        path = request.url.path
        if path == "/" and request.query_params.get("k"):
            if not secrets.compare_digest(request.query_params["k"], host.key):
                return Response("Forbidden", status_code=403)
            # The page itself, not a redirect: a window opened from elsewhere (the Tauri splash) arrives cross-site, and a
            # same-site cookie set on a redirect would not come back with the redirected request.
            response = FileResponse(ui / "index.html", headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
                                                                "Content-Security-Policy": CSP})
            response.set_cookie(COOKIE, host.key, httponly=True, samesite="strict")
            # The Linux window says so: links to other sites then go to the system browser.
            response.set_cookie("aethyros_shell", "1" if request.query_params.get("shell") else "0", samesite="strict")
            return response
        if path.startswith(("/api/", "/engine/", "/host/")):
            if not allowed(request):
                return JSONResponse({"detail": "This Aethyros window is not signed in; reopen it from the app."}, 401)
            # Only this origin may call in (no cross-site requests from pages in a browser).
            origin = request.headers.get("origin")
            if origin and origin != f"{request.url.scheme}://{request.url.netloc}":
                return JSONResponse({"detail": "cross-origin request refused"}, 403)
        elif path == "/" and not allowed(request):
            return Response("Open Aethyros from its app or from the link it printed when it started.", status_code=401)
        response = await call_next(request)
        if path == "/" or path.startswith("/ui/"):
            response.headers["Cache-Control"] = "no-store"
            response.headers["Content-Security-Policy"] = CSP
        return response

    @app.get("/")
    async def index():
        return FileResponse(ui / "index.html")

    @app.get("/ui/{name:path}")
    async def static(name: str):
        target = (ui / name).resolve()
        if not str(target).startswith(str(ui.resolve())) or not target.is_file():
            return Response(status_code=404)
        return FileResponse(target)

    async def relay(request, url, headers, stream=False):
        forward = {k: v for k, v in request.headers.items() if k.lower() not in HOP}
        forward.update(headers)
        body = await request.body()
        upstream = client.build_request(request.method, url, params=request.query_params, headers=forward, content=body,
                                        timeout=None if stream else httpx.Timeout(60, connect=5))
        try:
            reply = await client.send(upstream, stream=True)
        except httpx.HTTPError as error:
            return JSONResponse({"detail": f"{type(error).__name__}: the {'engine' if '/engine' in str(request.url) else 'service'} did not answer"}, 502)
        keep = {k: v for k, v in reply.headers.items() if k.lower() in ("content-type", "cache-control", "idempotency-key")}
        if "text/event-stream" in reply.headers.get("content-type", ""):
            async def events():
                try:
                    async for chunk in reply.aiter_raw():
                        yield chunk
                finally:
                    await reply.aclose()
            return StreamingResponse(events(), status_code=reply.status_code, headers=keep)
        content = await reply.aread()
        await reply.aclose()
        return Response(content, status_code=reply.status_code, headers=keep)

    @app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def service(path: str, request: Request):
        return await relay(request, f"{host.service_url}/{path}", {"Authorization": f"Bearer {host.service_token}"},
                           stream=path.endswith("/stream") and "/delegates/" in path)

    @app.api_route("/engine/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def engine(path: str, request: Request):
        if host.restarting.locked():
            return JSONResponse({"detail": "the engine is restarting"}, 503)
        headers = {"Authorization": host.engine_auth(), DIRECTORY_HEADER: quote(str(host.workspace), safe="/")}
        return await relay(request, f"{host.engine_url}/{path}", headers, stream=path in ("event", "global/event"))

    # -- what only the host can do --------------------------------------------------------------------------------------

    @app.get("/host/info")
    async def info():
        return {"workspace": str(host.workspace), "data": str(host.root), "logs": str(host.logs),
                "platform": sys.platform, "engine": host.engine is not None and host.engine.poll() is None,
                "service": host.service is not None and host.service.poll() is None}

    chats = host.root / "chats-web.json"

    @app.get("/host/chats")
    async def read_chats():
        try:
            return JSONResponse(json.loads(chats.read_text()))
        except (OSError, ValueError):
            return JSONResponse({"chats": []})

    @app.put("/host/chats")
    async def write_chats(request: Request):
        data = await request.json()
        if not isinstance(data, dict) or not isinstance(data.get("chats"), list):
            return JSONResponse({"detail": "expected {chats: [...]}"}, 422)
        temporary = chats.with_suffix(".tmp")
        temporary.write_text(json.dumps(data))
        temporary.chmod(0o600)
        temporary.replace(chats)
        return {"ok": True}

    prefs = host.root / "prefs-web.json"

    @app.get("/host/prefs")
    async def read_prefs():
        try:
            return JSONResponse(json.loads(prefs.read_text()))
        except (OSError, ValueError):
            return JSONResponse({})

    @app.put("/host/prefs")
    async def write_prefs(request: Request):
        data = await request.json()
        if not isinstance(data, dict):
            return JSONResponse({"detail": "expected an object"}, 422)
        prefs.write_text(json.dumps(data))
        prefs.chmod(0o600)
        return {"ok": True}

    @app.post("/host/upload")
    async def upload(request: Request, name: str = "file"):
        """An attachment: kept under ~/.aethyros/uploads, and the engine reads it from there by path."""
        body = await request.body()
        if len(body) > 50 * 1024 * 1024:
            return JSONResponse({"detail": "Attachments are limited to 50 MB."}, 413)
        safe = "".join(ch if ch.isalnum() or ch in "._- " else "_" for ch in Path(name).name).strip() or "file"
        folder = host.root / "uploads" / uuid.uuid4().hex[:12]
        folder.mkdir(parents=True, mode=0o700)
        target = folder / safe
        target.write_bytes(body)
        return {"path": str(target), "name": safe, "size": len(body)}

    @app.get("/host/providers")
    async def list_providers():
        return {"providers": custom_providers(host.root)}

    @app.post("/host/providers")
    async def add_provider(request: Request):
        """An OpenAI-compatible provider: its model list is read from the provider itself, its key goes to the engine's
        credential store (never to Aethyros's files), and the engine restarts to know it."""
        data = await request.json()
        name, base, key = (data.get("name") or "").strip(), (data.get("baseURL") or "").strip().rstrip("/"), (data.get("key") or "").strip()
        if not (name and base and key):
            return JSONResponse({"detail": "Name, base URL and API key are all needed."}, 422)
        if not (base.startswith("https://") or base.startswith(("http://localhost", "http://127.0.0.1"))):
            return JSONResponse({"detail": "Use an https base URL, for example https://api.example.com/v1."}, 422)
        try:
            reply = await client.get(f"{base}/models", headers={"Authorization": f"Bearer {key}"}, timeout=20)
            reply.raise_for_status()
            listing = reply.json()
        except Exception as error:
            return JSONResponse({"detail": f"The provider did not list its models ({type(error).__name__})."}, 502)
        rows = listing.get("data") if isinstance(listing, dict) else listing
        models = []
        for row in rows or []:
            if not isinstance(row, dict) or not row.get("id") or row.get("embeddings"):
                continue
            outputs = ((row.get("architecture") or {}).get("output_modalities")) or ["text"]
            if "text" not in outputs:
                continue
            parameters = row.get("supported_parameters")
            models.append({"id": row["id"], "name": row.get("name") or row["id"],
                           "context": row.get("context_length") or (row.get("top_provider") or {}).get("context_length"),
                           "output": (row.get("top_provider") or {}).get("max_completion_tokens"),
                           "tools": "tools" in parameters if isinstance(parameters, list) else True})
        if not models:
            return JSONResponse({"detail": "The provider listed no text models."}, 422)
        slug = "-".join("".join(ch if ch.isalnum() else "-" for ch in name.lower()).split("-")).strip("-") or "custom"
        slug = "-".join(part for part in slug.split("-") if part)
        providers = [p for p in custom_providers(host.root) if p.get("id") != slug]
        providers.append({"id": slug, "name": name, "baseURL": base, "models": sorted(models, key=lambda m: m["id"]),
                          "refreshed": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
        (host.root / "providers.json").write_text(json.dumps({"providers": providers}, indent=2))
        await asyncio.to_thread(host.restart_engine)
        auth = {"Authorization": host.engine_auth(), DIRECTORY_HEADER: quote(str(host.workspace), safe="/")}
        await client.put(f"{host.engine_url}/auth/{quote(slug, safe='')}", json={"type": "api", "key": key}, headers=auth)
        return {"id": slug, "models": len(models)}

    @app.delete("/host/providers/{slug}")
    async def remove_provider(slug: str):
        providers = [p for p in custom_providers(host.root) if p.get("id") != slug]
        (host.root / "providers.json").write_text(json.dumps({"providers": providers}, indent=2))
        auth = {"Authorization": host.engine_auth(), DIRECTORY_HEADER: quote(str(host.workspace), safe="/")}
        try:
            await client.delete(f"{host.engine_url}/auth/{quote(slug, safe='')}", headers=auth)
        except httpx.HTTPError:
            pass
        await asyncio.to_thread(host.restart_engine)
        return {"ok": True}

    return app


def watch_parent(parent, stop):
    while True:
        time.sleep(1)
        if os.getppid() != parent:
            stop()
            return


def main(argv=None):
    parser = argparse.ArgumentParser(prog="aethyros.host", description=__doc__.splitlines()[0])
    parser.add_argument("--resources", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--open", action="store_true", help="open the interface in the default browser")
    args = parser.parse_args(argv)
    root = data_root()
    if any(ch.isspace() for ch in str(root)):
        print(f"aethyros: the data folder must not contain spaces: {root}", file=sys.stderr)
        return 2
    host = Host(args.resources.resolve(), root)
    stopping = threading.Event()

    def stop(*_):
        if stopping.is_set():
            return
        stopping.set()
        host.stop()
        os._exit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    if os.getppid() != 1:
        threading.Thread(target=watch_parent, args=(os.getppid(), stop), daemon=True).start()
    try:
        print("AETHYROS_STATUS Starting the engine", flush=True)
        host.start_engine()
        print("AETHYROS_STATUS Opening the database", flush=True)
        host.start_service()
    except Exception as error:
        print(f"AETHYROS_FAILED {error}", flush=True)
        host.stop()
        return 1
    import uvicorn

    port = args.port or free_port()
    url = f"http://127.0.0.1:{port}/?k={host.key}"
    config = uvicorn.Config(app_for(host), host="127.0.0.1", port=port, access_log=False, log_level="warning")
    server = uvicorn.Server(config)
    server.install_signal_handlers = lambda: None

    async def serve():
        task = asyncio.create_task(server.serve())
        while not server.started:
            await asyncio.sleep(0.05)
        print(f"AETHYROS_READY {url}", flush=True)
        if args.open:
            import webbrowser
            webbrowser.open(url)
        await task
    try:
        asyncio.run(serve())
    finally:
        stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
