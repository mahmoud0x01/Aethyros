"""Compare ordinary native chat on two private packaged sidecars with one counted fixture."""
import argparse
import asyncio
from collections import Counter
from contextlib import asynccontextmanager
import hashlib
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import tempfile
import threading
from urllib.parse import quote

import httpx

from fixture import Handler

MODEL = {"providerID": "halo-fixture", "modelID": "halo-stream-fixture"}
REPLY = "Native Aethyros stream verified."


@asynccontextmanager
async def sidecar(bundle, root, workspace, fixture_url, candidate):
    resources = bundle / "Contents/Resources"
    root.mkdir()
    config = {
        "model": "/".join(MODEL.values()), "enabled_providers": [MODEL["providerID"]],
        "share": "disabled", "provider": {MODEL["providerID"]: {
            "name": "Parity fixture", "npm": "@ai-sdk/openai-compatible",
            "options": {"baseURL": fixture_url, "apiKey": "fixture"},
            "models": {MODEL["modelID"]: {"name": "Fixture", "limit": {"context": 64000, "output": 4000}}}
        }}
    }
    args = [resources / "bin/node"]
    if candidate:
        args.extend(["--import", resources / "aethyros/bounded-engine.mjs"])
        config["agent"] = {"aethyros-native": {"description": "Aethyros evidence analysis", "mode": "subagent",
                                           "hidden": True, "steps": 1, "permission": {"*": "ask"}}}
    args.append(resources / "sidecar/sidecar-host.mjs")
    # An allowlist also excludes inherited server URLs, credentials, plugin/preload paths and SQLite overrides.
    env = {"HOME": str(root), "CFFIXED_USER_HOME": str(root), "PATH": os.defpath, "AETHYROS_ENGINE_DB": ":memory:",
           "AETHYROS_ENGINE_AUTH_CONTENT": "{}", "AETHYROS_ENGINE_CLIENT": "desktop", "AETHYROS_ENGINE_ZEN_TRANSPORT": "bun",
           "AETHYROS_ENGINE_DISABLE_EMBEDDED_WEB_UI": "1", "AETHYROS_ENGINE_DISABLE_MODELS_FETCH": "1",
           "AETHYROS_ENGINE_DISABLE_EXTERNAL_SKILLS": "1", "AETHYROS_ENGINE_DISABLE_DEFAULT_PLUGINS": "1",
           "AETHYROS_ENGINE_CONFIG_CONTENT": json.dumps(config)}
    for key in ("CONFIG", "CACHE", "STATE", "DATA"):
        folder = root / key.lower()
        folder.mkdir()
        env[f"XDG_{key}_HOME"] = str(folder)
    if bun := shutil.which("bun"):
        env["AETHYROS_ENGINE_BUN_PATH"] = bun
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    password = secrets.token_urlsafe(32)
    child = await asyncio.create_subprocess_exec(*args, cwd=root, env=env, stdin=asyncio.subprocess.PIPE,
                                                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    try:
        child.stdin.write((json.dumps({"type": "start", "port": port, "hostname": "127.0.0.1",
                                       "password": password, "userDataPath": str(root / "state")}) + "\n").encode())
        await child.stdin.drain()
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", auth=("aethyros", password),
                                     headers={"x-aethyros-directory": quote(str(workspace), safe="/")},
                                     trust_env=False, timeout=20) as client:
            async with asyncio.timeout(25):
                while child.returncode is None:
                    try:
                        if (await client.get("/global/health")).is_success:
                            break
                    except httpx.ConnectError:
                        pass
                    await asyncio.sleep(.1)
                else:
                    raise RuntimeError("private sidecar exited before readiness")
            yield client
    finally:
        child.stdin.close()  # EOF requests shutdown on this child's private control pipe.
        try:
            await asyncio.wait_for(child.wait(), 8)
        except TimeoutError:
            child.kill()
            await child.wait()


async def prompt(client, session, text, *, cancel=False):
    path = f"/session/{session}"
    chunks = []
    aborted = False
    async with asyncio.timeout(25), client.stream("GET", "/global/event") as stream:
        stream.raise_for_status()
        body = {"agent": "build", "model": MODEL, "parts": [{"type": "text", "text": text}]}
        (await client.post(path + "/prompt_async", json=body)).raise_for_status()
        async for line in stream.aiter_lines():
            if not line.startswith("data:"):
                continue
            event = json.loads(line[5:].strip())["payload"]
            props = event.get("properties", {})
            if props.get("sessionID") != session:
                continue
            if event["type"] == "message.part.delta" and props.get("field") == "text":
                chunks.append(props["delta"])
                if cancel and not aborted:
                    (await client.post(path + "/abort", json={})).raise_for_status()
                    aborted = True
            if event["type"] == "session.idle":
                break
        else:
            raise AssertionError("event stream closed before the session became idle")
    history = (await client.get(path + "/message")).raise_for_status().json()
    users = [row["info"] for row in history if row["info"]["role"] == "user"]
    assistant, = [row for row in history if row["info"].get("parentID") == users[-1]["id"]]
    info = assistant["info"]
    assert all(info[key] == value for key, value in MODEL.items()), "selected model changed"
    reply = "".join(p["text"] for p in assistant["parts"] if p["type"] == "text")
    if cancel:
        assert aborted and info.get("error", {}).get("name") == "MessageAbortedError", "missing abort in history"
        assert chunks and REPLY.startswith(chunks[0]) and reply != REPLY, "cancel missed the partial turn"
        return {"aborted_after_delta": True}
    if text in ("parity-expired", "parity-denied"):
        status = info["error"]["data"]["statusCode"]
        assert status == (401 if text == "parity-expired" else 403), "provider status lost"
        return {"provider_error_status": status}
    expected = "Remembered cobalt." if text == "parity-follow-up" else REPLY
    assert reply == expected and "".join(chunks) == expected, "history, stream or conversation context diverged"
    assert len(chunks) >= 2 and chunks[0] != expected and info["finish"] == "stop", "partial/finish missing"
    usage = {key: info["tokens"][key] for key in ("input", "output")}
    assert usage == {"input": 19, "output": 9}, "fixture token usage changed"
    return {"incremental_text": True, "history_matches": True, "finish": info["finish"], "usage": usage}


async def exercise(client, candidate):
    catalog = (await client.get("/provider")).raise_for_status().json()
    assert MODEL["providerID"] in catalog["connected"], "fixture unavailable in catalog"
    provider, = [row for row in catalog["all"] if row["id"] == MODEL["providerID"]]
    assert MODEL["modelID"] in provider["models"]
    if candidate:
        caps = (await client.get("/experimental/aethyros/capabilities")).raise_for_status().json()
        assert caps.get("nativeSingleTurn") is True, "candidate bridge missing"
    assert (await client.get("/provider", auth=None)).status_code == 401, "missing local server auth check"

    async def session():
        return (await client.post("/session", json={"title": "Parity QA"})).raise_for_status().json()["id"]

    conversation = await session()
    first = await prompt(client, conversation, "parity-remember-cobalt")
    follow = await prompt(client, conversation, "parity-follow-up")
    interrupted = await prompt(client, conversation, "parity-cancel", cancel=True)
    resumed = await prompt(client, conversation, "parity-resume")
    return {"model": MODEL, "agent": "build", "connected": True, "unauthenticated_http": 401,
            "stream": first, "follow_up": follow, "interruption": interrupted, "after_abort": resumed,
            "expired": await prompt(client, await session(), "parity-expired"),
            "denied": await prompt(client, await session(), "parity-denied")}


async def main(args):
    with tempfile.TemporaryDirectory(prefix="aethyros-parity-") as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as fixture:
        worker = threading.Thread(target=fixture.serve_forever, daemon=True)
        worker.start()
        root = Path(tmp).resolve()
        workspace = root / "parcel workspace"
        workspace.mkdir()
        report = {}
        try:
            for name, bundle in (("reference", args.reference), ("candidate", args.candidate)):
                start = len(Handler.measurements)
                async with sidecar(bundle.resolve(), root / name, workspace,
                                   f"http://127.0.0.1:{fixture.server_port}/v1", name == "candidate") as client:
                    result = await exercise(client, name == "candidate")
                rows = Handler.measurements[start:]
                turns = [r for r in rows if r["user_head"].startswith("parity-") and r["tool_count"]]
                counts = Counter(r["user_head"] for r in turns)
                assert counts == {f"parity-{case}": 1 for case in (
                    "remember-cobalt", "follow-up", "cancel", "resume", "expired", "denied")}, counts
                assert all(row["model"] == MODEL["modelID"] for row in turns), "wrong model on wire"
                result["main_turn_requests"] = dict(counts)
                result["advertised_tool_counts"] = [row["tool_count"] for row in turns]
                result["total_fixture_requests"] = len(rows)
                chunks = (bundle / "Contents/Resources/sidecar/out/main/chunks").glob("node-*.js")
                chunk, = chunks
                result["engine_sha256"] = hashlib.sha256(chunk.read_bytes()).hexdigest()
                report[name] = result
        finally:
            fixture.shutdown()
            worker.join()
    assert report["reference"] == report["candidate"], "direct chat parity differs: " + json.dumps(report)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, default=Path("/Applications/Aethyros.app"))
    parser.add_argument("--candidate", required=True, type=Path, help="Packaged Aethyros review app")
    asyncio.run(main(parser.parse_args()))
