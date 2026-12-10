"""Exercise the actual review app against an isolated engine. Saves only that app's window."""
import argparse
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess
import tempfile
import time
import httpx

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("app",type=Path)
    parser.add_argument("connection",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("scene",choices=["Today","Runs","Agents","Memory","Skills","Palette","Preferences","Task","Smoke","Scroll","Aethyros"])
    parser.add_argument("--model", default="halo-fixture/halo-stream-fixture")
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--analysis-mode", choices=("fast", "adaptive", "deep", "custom"))
    parser.add_argument("--withdraw-receipt", action="store_true")
    parser.add_argument("--managed", action="store_true", help="use the app's own engine and service")
    parser.add_argument("--light",action="store_true")
    parser.add_argument("--width",type=int,default=1156)
    parser.add_argument("--height",type=int,default=900)
    parser.add_argument("--hold",type=float,default=0,help="keep the app open this many seconds after the capture")
    parser.add_argument("--dock",action="store_true",help="Aethyros scene: capture with the composer dock open")
    parser.add_argument("--strategy",default="adaptive",help="Aethyros scene: task strategy")
    parser.add_argument("--verbosity",choices=("low","mid","high"),help="Aethyros scene: detail level of replies")
    parser.add_argument("--stream-open",action="store_true",help="Aethyros scene: show finished work streams unfolded")
    args=parser.parse_args()
    if args.analysis_mode:
        profile = plistlib.loads((args.app / "Contents/Info.plist").read_bytes())
        if args.scene != "Task" or args.compare or args.managed or profile.get("LSUIElement") is not True:
            parser.error("analysis QA requires the private Task scene on a background diagnostics build")
    args.output.mkdir(parents=True,exist_ok=True)
    connection=json.loads(args.connection.read_text())
    if args.managed:
        connection={"AETHYROS_WORKSPACE": connection["AETHYROS_WORKSPACE"]}
    provider, model = args.model.split("/", 1)
    label=f"{args.scene}-{'light' if args.light else 'dark'}-{args.width}"
    if args.compare: label += "-compare"
    if args.analysis_mode: label += "-" + args.analysis_mode
    if args.withdraw_receipt: label += "-withdrawn"
    if args.dock: label += "-dock"
    if args.verbosity: label += "-" + args.verbosity
    if args.stream_open: label += "-open"
    with tempfile.TemporaryDirectory() as tmp:
        env={**os.environ,**connection,"AETHYROS_MEASURE":"1","CFFIXED_USER_HOME":tmp,
             "AETHYROS_QA_SCENE":args.scene,"AETHYROS_QA_WIDTH":str(args.width),"AETHYROS_QA_HEIGHT":str(args.height),"AETHYROS_QA_DOCK":str(int(args.dock)),"AETHYROS_QA_STRATEGY":args.strategy}
        if args.verbosity:
            env["AETHYROS_QA_VERBOSITY"] = args.verbosity
        if args.stream_open:
            env["AETHYROS_QA_STREAM_OPEN"] = "1"
        env.update(AETHYROS_QA_PROVIDER=provider, AETHYROS_QA_MODEL=model,
                   AETHYROS_QA_COMPARE=str(int(args.compare)), AETHYROS_QA_WITHDRAW=str(int(args.withdraw_receipt)))
        if args.analysis_mode:
            env["AETHYROS_QA_MODE"] = args.analysis_mode
        for k in ("CONFIG","DATA","STATE","CACHE"):
            path=Path(tmp)/k
            path.mkdir()
            env[f"XDG_{k}_HOME"]=str(path)
        if args.scene=="Smoke":
            env.update(AETHYROS_SMOKE_WORKSPACE=connection["AETHYROS_WORKSPACE"],AETHYROS_SMOKE_PROMPT="Stream the QA fixture.",
                       AETHYROS_SMOKE_EXPECTED="Native Aethyros stream verified.",AETHYROS_SMOKE_MODEL="halo-stream-fixture")
        if args.scene=="Scroll": env["AETHYROS_BENCHMARK_ROWS"]="120"
        frames=args.output/(label+"-frames")
        frames.mkdir(exist_ok=True)
        if args.scene != "Scroll":
            env["AETHYROS_QA_CAPTURE_DIR"]=str(frames)
        marker={"Task":"AETHYROS_TASK_RESULT","Aethyros":"AETHYROS_TASK_RESULT","Smoke":"AETHYROS_SMOKE_PASSED","Scroll":"AETHYROS_SCROLL"}.get(args.scene,"AETHYROS_CAPTURED")
        logfile=args.output/(label+".log")
        with logfile.open("wb") as output:
            process=subprocess.Popen([args.app/"Contents/MacOS/Aethyros","-aethyros.dark","NO" if args.light else "YES",
                                      "-aethyros.restoreLastSession","NO"],env=env,stdout=output,stderr=output)
            try:
                start=time.monotonic()
                for _ in range(1900 if args.scene in ("Task", "Aethyros") else 500):
                    data=logfile.read_text(errors="replace")
                    if args.analysis_mode and "AETHYROS_QA_ACTIVE" in data:
                        raise RuntimeError("QA app became active")
                    if marker in data or process.poll() is not None or "AETHYROS_SMOKE_FAILED" in data or "AETHYROS_TASK_ERROR" in data: break
                    time.sleep(.1)
                if marker not in data:
                    raise RuntimeError(f"Missing {marker} in {logfile}")
                if args.scene=="Task" and "COMPLETED findings=" not in data:
                    raise RuntimeError("native task did not complete")
                if args.compare and "baseline=COMPLETED" not in data:
                    raise RuntimeError("native direct comparison arm did not complete")
                if args.scene=="Smoke" and "partial=true" not in data:
                    raise RuntimeError("first visible partial was not observed")
                stats={"scene":label,"marker_seconds":round(time.monotonic()-start,3),
                       "rss_kib":int(subprocess.check_output(["ps","-o","rss=","-p",str(process.pid)]).strip())}
                window=re.search(r"AETHYROS_WINDOW_ID [\d.]+ (\d+)",data)
                if window:
                    time.sleep(1.5)
                    stats["content_frames"]=len(list(frames.glob("frame-*.png")))
                if args.analysis_mode:
                    if "AETHYROS_QA_ACTIVE" in logfile.read_text(errors="replace"):
                        raise RuntimeError("QA app became active")
                    marker = re.search(r"AETHYROS_TASK_RESULT .* mode=(\w+) id=([\w-]+)", data)
                    if not marker or marker[1] != args.analysis_mode:
                        raise RuntimeError("the task sheet reported a different preset")
                    with httpx.Client(base_url=connection["AETHYROS_URL"], trust_env=False,
                                      headers={"Authorization": "Bearer " + connection["AETHYROS_TOKEN"]}) as api:
                        snapshot = api.get(f"/v1/tasks/{marker[2]}/replay").raise_for_status().json()
                    events = snapshot["events"]
                    classified = next(e["detail"] for e in events if e["kind"] == "CLASSIFYING")
                    plan = next(e["detail"] for e in events if e["kind"] == "PLANNING")
                    attempts = [e["detail"] for e in events if e["kind"] == "attempt.started"]
                    expected = {"fast": {"synthesis"}, "adaptive": {"epistemic", "flexibility", "synthesis"},
                                "deep": {"epistemic", "synthesis", "critic"}, "custom": {"epistemic", "synthesis"}}
                    if classified["mode"] != args.analysis_mode or {n["name"] for n in plan["nodes"]} != expected[args.analysis_mode]:
                        raise RuntimeError("submitted task did not use the requested preset graph")
                    if not list(frames.glob("result-*.png")):
                        raise RuntimeError("task result sheet was not captured")
                    stats.update(active=False, policy=classified["mode"], graph=[n["name"] for n in plan["nodes"]],
                                 model_turns=len(attempts), answer=snapshot["result"]["answer"])
                print(json.dumps(stats),flush=True)
                if args.hold: time.sleep(args.hold)
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=10)

if __name__=="__main__":
    main()

