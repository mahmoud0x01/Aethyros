"""Start an isolated, in-memory installed OpenCode engine and the local task API.
Run from packages/aethyros with uv run python qa/runtime.py --help.
"""
import argparse
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import signal
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import httpx

# The account's real home: QA suites run this script with HOME pointed at a private directory.
REAL_HOME=Path(pwd.getpwuid(os.getuid()).pw_dir)

# Hosted providers Aethyros can evaluate against with the account's own key (auth.json), through the fork engine.
OPENAI_COMPATIBLE={"openrouter":"https://openrouter.ai/api/v1","nvidia":"https://integrate.api.nvidia.com/v1"}

def read_jsonc(path):
    """The user's OpenCode config may be JSONC (comments, trailing commas)."""
    text=re.sub(r'(?m)^\s*//.*$','',path.read_text())
    text=re.sub(r',(\s*[}\]])',r'\1',text)
    try:
        return json.loads(text)
    except ValueError:
        return {}

def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1",0))
        return s.getsockname()[1]

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--provider",required=True)
    parser.add_argument("--model",required=True)
    parser.add_argument("--fixture-url")
    parser.add_argument("--public-opencode", action="store_true", help="use built-in OpenCode catalog without loading user configuration")
    parser.add_argument("--connection-file",required=True,type=Path)
    parser.add_argument("--workspace",required=True,type=Path)
    parser.add_argument("--route",choices=["native","bounded"],default="native")
    parser.add_argument("--bundle",type=Path,default=Path("/Applications/Aethyros.app"))
    args=parser.parse_args()
    signal.signal(signal.SIGTERM,lambda *_: sys.exit(0))  # let finally-cleanup stop children
    if args.connection_file.exists():
        parser.error("choose a new private connection-file path")
    if args.public_opencode and (args.provider != "opencode" or not args.model.endswith("-free") or args.fixture_url):
        parser.error("public OpenCode QA requires an OpenCode free model")
    workspace=args.workspace.resolve(strict=True)
    base=args.bundle/"Contents/Resources"
    bridge=base/"aethyros"/"bounded-engine.mjs"
    if not bridge.is_file() or not args.public_opencode:
        bridge=Path(__file__).resolve().parents[1]/"aethyros/bounded-engine.mjs"
    provider=args.provider
    with tempfile.TemporaryDirectory(prefix="aethyros-engine-") as tmp:
        root=Path(tmp)
        password,token=secrets.token_urlsafe(32),secrets.token_urlsafe(32)
        cfg={"model":f"{provider}/{args.model}","enabled_providers":[provider],"share":"disabled",
             "agent":{"aethyros-analysis":{"mode":"subagent","description":"Read-only Aethyros model operation","steps":1,
                                        "permission":{"*":"deny"}},
                    "aethyros-native":{"mode":"primary","description":"Aethyros turn through the native session route","steps":1,
                                    "permission":{"*":"ask"}}}}
        auth={}
        if args.fixture_url:
            cfg["provider"]={provider:{"npm":"@ai-sdk/openai-compatible","name":"QA model",
                "options":{"baseURL":args.fixture_url,"apiKey":"fixture"},
                "models":{args.model:{"name":"fixture","limit":{"context":64000,"output":4000}},
                          # A second scripted model for the independent verifier.
                          "halo-verify-fixture":{"name":"verifier fixture","limit":{"context":64000,"output":4000}}}}}
        elif not args.public_opencode:
            source=REAL_HOME/".config/opencode/opencode.json"
            if not source.exists():
                source=source.with_suffix(".jsonc")
            config=read_jsonc(source) if source.exists() else {}
            selected=config.get("provider",{}).get(provider)
            if selected:
                cfg["provider"]={provider:selected}
            elif provider in OPENAI_COMPATIBLE:
                # Reached through the provider's OpenAI-compatible endpoint; the key comes from auth.json below.
                cfg["provider"]={provider:{"npm":"@ai-sdk/openai-compatible","name":provider,
                    "options":{"baseURL":OPENAI_COMPATIBLE[provider]},
                    "models":{model_id:{"name":model_id,"limit":{"context":131072,"output":8192}}
                              for model_id in {args.model,*filter(None,(os.getenv("AETHYROS_EXTRA_MODELS") or "").split(","))}}}}
            auth_file=REAL_HOME/".local/share/opencode/auth.json"
            credentials=json.loads(auth_file.read_text()) if auth_file.exists() else {}
            if provider in credentials:
                auth[provider]=credentials[provider]
        xdg={"XDG_"+k.upper()+"_HOME":str(root/k) for k in ("state","data","cache","config")}
        for path in xdg.values():
            Path(path).mkdir()
        env={**os.environ,**xdg,"HOME":str(root),"AETHYROS_ENGINE_DB":":memory:","AETHYROS_ENGINE_AUTH_CONTENT":json.dumps(auth),
             "AETHYROS_ENGINE_CLIENT":"desktop","AETHYROS_ENGINE_ZEN_TRANSPORT":os.getenv("AETHYROS_ENGINE_ZEN_TRANSPORT","bun"),
             "AETHYROS_ENGINE_CONFIG_CONTENT":json.dumps(cfg),"AETHYROS_ENGINE_DISABLE_EMBEDDED_WEB_UI":"true"}
        if os.getenv("AETHYROS_PROVIDER_DIAGNOSTICS"):
            env["AETHYROS_ENGINE_PROVIDER_DIAGNOSTICS"]=os.environ["AETHYROS_PROVIDER_DIAGNOSTICS"]
        bun = os.environ.get("AETHYROS_ENGINE_BUN_PATH") or shutil.which("bun")
        if bun:
            env["AETHYROS_ENGINE_BUN_PATH"] = bun
        engine_port=port()
        url=f"http://127.0.0.1:{engine_port}"
        public_port=port()
        connection={"AETHYROS_URL":f"http://127.0.0.1:{public_port}","AETHYROS_TOKEN":token,
                    "AETHYROS_SERVER_URL":url,"AETHYROS_SERVER_PASSWORD":password,"AETHYROS_WORKSPACE":str(workspace),"AETHYROS_ROUTE":args.route,
                    "AETHYROS_SERVER_USERNAME":"aethyros"}
        # The staged Aethyros Engine logs in as "aethyros", as in the app.
        env["AETHYROS_ENGINE_SERVER_USERNAME"]="aethyros"
        api=None
        with (root/"engine.log").open("wb") as log:
            engine=subprocess.Popen([base/"bin/node","--import",bridge,base/"sidecar/sidecar-host.mjs"],cwd=root,env=env,
                          stdin=subprocess.PIPE,stdout=log,stderr=log,text=True)
            try:
                engine.stdin.write(json.dumps({"type":"start","hostname":"127.0.0.1","port":engine_port,
                    "password":password,"userDataPath":str(root/"state")})+"\n")
                engine.stdin.flush()
                ready="/global/health"
                with httpx.Client(auth=("aethyros",password),trust_env=False) as client:
                    for _ in range(300):
                        if engine.poll() is not None:
                            raise RuntimeError("staged engine exited")
                        try:
                            response=client.get(url+ready,timeout=1)
                            if response.is_success:
                                break
                        except httpx.TransportError:
                            pass
                        time.sleep(.1)
                    else:
                        raise RuntimeError("engine readiness timeout")
                api=subprocess.Popen([sys.executable,"-m","uvicorn","aethyros.api:app","--factory","--host","127.0.0.1",
                                      "--port",str(public_port),"--no-access-log"],env={**os.environ,**connection})
                with os.fdopen(os.open(args.connection_file,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600),"w") as out:
                    json.dump(connection,out)
                api.wait()
            finally:
                args.connection_file.unlink(missing_ok=True)
                if api and api.poll() is None:
                    api.terminate()
                    api.wait(timeout=10)
                if engine.poll() is None:
                    engine.stdin.close()
                    try: engine.wait(timeout=8)
                    except subprocess.TimeoutExpired:
                        engine.terminate()
                        engine.wait(timeout=5)

if __name__=="__main__":
    main()

