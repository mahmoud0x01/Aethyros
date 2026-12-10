"""Same-moment comparison of the three ways to reach one free model through the staged engine:
  A  native prompt route, native agent (what the Aethyros app sends)
  B  native prompt route, Aethyros agent with all tools denied
  C  Aethyros bounded route (/experimental/aethyros/turn)
Prints one line per case plus the provider diagnostics the engine recorded. Spends at most 3 requests.
Usage: .venv/bin/python qa/native_probe.py [provider] [model]"""
import json, os, secrets, shutil, signal, socket, subprocess, sys, tempfile, time
from pathlib import Path
from urllib.parse import quote
import httpx

PROVIDER = sys.argv[1] if len(sys.argv) > 1 else "opencode"
MODEL = sys.argv[2] if len(sys.argv) > 2 else "hy4-flash-free"
BUNDLE = Path("/Applications/Aethyros.app/Contents/Resources")
HERE = Path(__file__).resolve().parents[1]

def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); return s.getsockname()[1]

def main():
    ws = Path("/tmp/aethyros-ws"); ws.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="aethyros-probe-") as tmp:
        root = Path(tmp); diag = root / "diag.jsonl"
        cfg = {"model": f"{PROVIDER}/{MODEL}", "enabled_providers": [PROVIDER], "share": "disabled",
               "agent": {"aethyros-analysis": {"mode": "subagent", "description": "Read-only Aethyros model operation",
                                            "steps": 1, "permission": {"*": "deny"}},
                         "aethyros-native": {"mode": "primary", "description": "Aethyros turn through the native agent path",
                                          "steps": 1, "permission": {"*": "ask"}}}}
        src = Path.home() / ".config/opencode/opencode.json"
        conf = json.loads(src.read_text()) if src.exists() else {}
        if conf.get("provider", {}).get(PROVIDER):
            cfg["provider"] = {PROVIDER: conf["provider"][PROVIDER]}
        auth = {}
        af = Path.home() / ".local/share/opencode/auth.json"
        if af.exists() and PROVIDER in json.loads(af.read_text()):
            auth[PROVIDER] = json.loads(af.read_text())[PROVIDER]
        xdg = {"XDG_" + k.upper() + "_HOME": str(root / k) for k in ("state", "data", "cache", "config")}
        for p in xdg.values(): Path(p).mkdir()
        env = {**os.environ, **xdg, "HOME": str(root), "AETHYROS_ENGINE_DB": ":memory:", "AETHYROS_ENGINE_AUTH_CONTENT": json.dumps(auth),
               "AETHYROS_ENGINE_CLIENT": "desktop", "AETHYROS_ENGINE_ZEN_TRANSPORT": os.getenv("AETHYROS_ENGINE_ZEN_TRANSPORT", "bun"),
               "AETHYROS_ENGINE_CONFIG_CONTENT": json.dumps(cfg), "AETHYROS_ENGINE_DISABLE_EMBEDDED_WEB_UI": "true",
               "AETHYROS_ENGINE_PROVIDER_DIAGNOSTICS": str(diag), "AETHYROS_ENGINE_DEBUG": "1"}
        if bun := os.environ.get("AETHYROS_ENGINE_BUN_PATH") or shutil.which("bun"): env["AETHYROS_ENGINE_BUN_PATH"] = bun
        pw, p = secrets.token_urlsafe(24), port()
        url = f"http://127.0.0.1:{p}"
        log = (root / "engine.log").open("wb")
        eng = subprocess.Popen([BUNDLE / "bin/node", "--import", HERE / "aethyros/bounded-engine.mjs", BUNDLE / "sidecar/sidecar-host.mjs"],
                               cwd=root, env=env, stdin=subprocess.PIPE, stdout=log, stderr=log, text=True)
        try:
            eng.stdin.write(json.dumps({"type": "start", "hostname": "127.0.0.1", "port": p, "password": pw,
                                        "userDataPath": str(root / "state")}) + "\n"); eng.stdin.flush()
            with httpx.Client(base_url=url, auth=("aethyros", pw), trust_env=False, timeout=150,
                              headers={"x-aethyros-directory": quote(str(ws.resolve()), safe="/")}) as c:
                for _ in range(150):
                    try:
                        if c.get("/global/health", timeout=1).is_success: break
                    except httpx.TransportError: pass
                    time.sleep(.1)
                model = {"providerID": PROVIDER, "modelID": MODEL}
                def seen():
                    return [json.loads(l) for l in diag.read_text().splitlines()] if diag.exists() else []
                def report(name, outcome):
                    rows = seen()
                    req = [r for r in rows if r["phase"] == "request"]
                    res = {r["id"]: r for r in rows if r["phase"] == "response"}
                    print(json.dumps({"case": name, "outcome": outcome, "upstream": [
                        {"bodyBytes": r["bodyBytes"], "toolCount": r["toolCount"], "system": r["messageBytesByRole"]["system"],
                         "status": res.get(r["id"], {}).get("status"), "error": res.get(r["id"], {}).get("errorType"),
                         "retryAfter": res.get(r["id"], {}).get("retryAfter")} for r in req]}), flush=True)
                    diag.write_text("")
                def native(agent, system=None):
                    sid = c.post("/session", json={"title": "probe"}).raise_for_status().json()["id"]
                    body = {"agent": agent, "model": model, "parts": [{"type": "text", "text": "Reply with the single word: ready"}]}
                    if system: body["system"] = system
                    r = c.post(f"/session/{sid}/message", json=body)
                    body = r.json() if r.content else {}
                    info = body.get("info", {})
                    text = "".join(x.get("text", "") for x in body.get("parts", []) if x.get("type") == "text")
                    return {"http": r.status_code, "error": (info.get("error") or {}).get("name"), "text": text[:60],
                            "finish": info.get("finish"), "tokens": info.get("tokens"), "part_types": [x.get("type") for x in body.get("parts", [])]}
                if os.getenv("PROBE_CASES") == "D":
                    report("D native route, aethyros-native agent (ask-all permission)", native("aethyros-native", "Reply briefly."))
                    return
                report("A native agent build", native("build")); time.sleep(3)
                report("B native route, aethyros-analysis agent", native("aethyros-analysis")); time.sleep(3)
                r = c.post("/experimental/aethyros/turn", json={**model, "outputLimit": "64", "system": "Reply briefly.",
                           "input": "Reply with the single word: ready"})
                report("C aethyros bounded route", r.json() if r.content else {"http": r.status_code})
        finally:
            log.flush()
            print("ENGINE LOG TAIL:", (root / "engine.log").read_text()[-1500:], flush=True)
            if eng.poll() is None:
                eng.stdin.close()
                try: eng.wait(timeout=8)
                except subprocess.TimeoutExpired: eng.terminate()

if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    main()
