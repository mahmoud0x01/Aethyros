"""Run fixture tests or the public OpenCode live check using only private local resources."""
import argparse
from contextlib import ExitStack
from http.server import ThreadingHTTPServer
import json
import os
import secrets
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import quote

import httpx

from fixture import Handler
from live_adaptive import CASES

PACKAGE = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pg-bin", type=Path, help="PostgreSQL bin directory containing initdb and pg_ctl")
    parser.add_argument("--bundle", type=Path, default=Path("/Applications/Aethyros.app"))
    parser.add_argument("--route", choices=("native", "bounded"), default="native")
    parser.add_argument("--live-opencode", metavar="FREE_MODEL", help="run the synthetic Phase 3 live check")
    parser.add_argument("--live-verifier", metavar="FREE_MODEL", help="second free model for --live-case verified_conflict")
    parser.add_argument("--live-case", choices=(*(case["name"] for case in CASES), "cancel", "revision", "catalog"),
                        help="run only the selected live case")
    parser.add_argument("--native-memory", action="store_true", help="seed memory and capture the native Memory view")
    parser.add_argument("--native-aethyros", action="append", metavar="ARGS",
                        help="capture the Aethyros workspace; ARGS are extra qa/native.py flags, e.g. '--light --dock'")
    parser.add_argument("--phase6-exit", action="store_true", help="run the Phase 6 exit demonstration")
    parser.add_argument("--phase7-exit", type=Path, metavar="ARTIFACTS", help="run the Phase 7 exit demonstration")
    parser.add_argument("--native-mode", action="append", choices=("fast", "adaptive", "deep", "custom"),
                        help="run the native Task scene on a diagnostics bundle")
    parser.add_argument("--report", type=Path, help="directory for the redacted live report")
    parser.add_argument("--evaluate", choices=("dev", "holdout"), help="run the Phase 5 matched-arm evaluation split")
    parser.add_argument("--eval-items", help="comma-separated item IDs for --evaluate")
    parser.add_argument("--unseal-holdout", action="store_true", help="allow --evaluate holdout")
    parser.add_argument("--eval-arms", help="comma-separated arms for --evaluate, including adaptive-no-<operation> ablations")
    parser.add_argument("--eval-repetitions", type=int, default=1, help="independent repetitions per item and arm")
    parser.add_argument("--live-provider", metavar="PROVIDER/MODEL",
                        help="evaluate against another provider through the fork engine with the account's own credentials, "
                             "e.g. openrouter/google/gemma-4-31b-it:free (only with --evaluate)")
    parser.add_argument("--eval-dataset", type=Path, help="dataset file for --evaluate (default: evaluate's default)")
    parser.add_argument("--eval-scorer", help="rule-based scorer for --evaluate")
    parser.add_argument("--eval-primary", help="primary grader for the frontier")
    parser.add_argument("--eval-judge", action="append", default=[], metavar="MODEL", help="grade the runs with a judge model")
    parser.add_argument("--eval-replay", type=Path, help="grade stored runs instead of generating new ones (with --eval-judge)")
    parser.add_argument("--decision-file", type=Path, help="pre-declared decision rule, required to unseal the holdout")
    parser.add_argument("--eval-only-differing", action="store_true", help="run ablations only where the plan differs")
    parser.add_argument("--eval-resume", type=Path, help="continue a stopped evaluation runs file")
    parser.add_argument("--eval-pace", type=float, default=0, help="seconds between evaluation runs")
    parser.add_argument("--eval-verifier", metavar="MODEL", help="second model for every adaptive arm")
    parser.add_argument("--eval-memory-snapshot", type=Path, help="frozen memory snapshot imported before the runs (memory arms)")
    parser.add_argument("-k", help="pytest test selection")
    args = parser.parse_args()
    if args.live_opencode and (not args.live_opencode.endswith("-free") or args.route != "native" or args.k or not args.report):
        parser.error("live QA requires an OpenCode free model, the native route and --report")
    if args.live_provider and (args.live_opencode or not args.evaluate or "/" not in args.live_provider):
        parser.error("--live-provider PROVIDER/MODEL needs --evaluate (native or bounded route), "
                     "and replaces --live-opencode")
    if args.live_case and not args.live_opencode:
        parser.error("--live-case requires --live-opencode")
    if args.evaluate and (not args.report or args.live_case or args.native_mode or args.k):
        parser.error("--evaluate needs --report and no other test selection")
    if args.native_mode and (args.route != "native" or args.live_case or args.k or not args.report):
        parser.error("native QA needs the native route and --report, with no other test selection")
    if args.live_opencode and not (os.getenv("AETHYROS_ENGINE_BUN_PATH") or shutil.which("bun")):
        parser.error("set AETHYROS_ENGINE_BUN_PATH to the Bun executable for the native OpenCode transport")
    bin_dir = args.pg_bin
    if not bin_dir and shutil.which("initdb"):
        bin_dir = Path(shutil.which("initdb")).parent
    if not bin_dir:
        parser.error("pass --pg-bin or add PostgreSQL to PATH")
    bin_dir = bin_dir.resolve()
    with ExitStack() as cleanup:
        root = Path(cleanup.enter_context(tempfile.TemporaryDirectory(dir="/tmp", prefix="aethyros-suite-"))).resolve()
        workspace = root / "test workspace"
        workspace.mkdir()
        if args.report:
            # Keep the runtime log with the report; ExitStack runs this before the private directory is removed.
            args.report.mkdir(parents=True, exist_ok=True)
            cleanup.callback(lambda: shutil.copyfile(root / "stack.log", args.report / "stack.log")
                             if (root / "stack.log").exists() else None)
        log = cleanup.enter_context((root / "stack.log").open("wb"))
        env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": str(root), "CFFIXED_USER_HOME": str(root),
               "LC_ALL": "C", "AETHYROS_ENGINE_DISABLE_MODELS_FETCH": "1", "AETHYROS_ENGINE_DISABLE_EXTERNAL_SKILLS": "1",
               "AETHYROS_ENGINE_DISABLE_DEFAULT_PLUGINS": "1"}
        # A second principal, so memory isolation is tested against a real token (Phase 6).
        env["AETHYROS_TOKENS"] = "second:" + secrets.token_urlsafe(32)
        # The deletion ledger lives outside the database, so a restored backup cannot bring deleted memory back (6.08).
        env["AETHYROS_MEMORY_LEDGER"] = str(root / "memory-deletions.jsonl")
        # Tests and evaluation runs send many requests a minute; the evaluation class stays low so its limit is tested.
        env["AETHYROS_RATE_LIMITS"] = "tasks=100000,admin=100000,evaluation=30"
        # Evidence acquisition uses the MOCK web (retrieval.fixture_transport); tests never reach the network.
        env["AETHYROS_RETRIEVAL_FIXTURE"] = "1"
        subprocess.run([bin_dir / "initdb", "-A", "trust", "-E", "UTF8", "-U", "postgres", "-D", root / "db"],
                       env=env, check=True, stdout=log)
        pg = [bin_dir / "pg_ctl", "-D", root / "db", "-w"]
        subprocess.run([*pg, "-l", root / "db.log", "-o", f"-k {root} -c listen_addresses=''", "start"],
                       env=env, check=True, stdout=log)
        cleanup.callback(subprocess.run, [*pg, "-m", "fast", "stop"], env=env, check=True, stdout=log)
        connection = root / "connection.json"
        env.update(AETHYROS_DATABASE_URL=f"postgresql://postgres@/postgres?host={root}",
                   AETHYROS_TEST_CONNECTION=str(connection), AETHYROS_TEST_PRIVATE_DATABASE="1")
        if args.live_provider:
            # A real provider with the account's credentials from auth.json (never printed or stored).
            live_provider, live_model = args.live_provider.split("/", 1)
            env.update(AETHYROS_ENGINE_BUN_PATH=os.getenv("AETHYROS_ENGINE_BUN_PATH") or shutil.which("bun") or "")
            if args.eval_judge:
                env["AETHYROS_EXTRA_MODELS"] = ",".join(args.eval_judge)
            provider = ["--provider", live_provider, "--model", live_model]
        elif args.live_opencode:
            diagnostics = root / "provider.jsonl"
            env.update(AETHYROS_PROVIDER_DIAGNOSTICS=str(diagnostics),
                       AETHYROS_ENGINE_BUN_PATH=os.getenv("AETHYROS_ENGINE_BUN_PATH") or shutil.which("bun"))
            provider = ["--provider", "opencode", "--model", args.live_opencode, "--public-opencode"]
        else:
            fixture = cleanup.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
            worker = threading.Thread(target=fixture.serve_forever, daemon=True)
            worker.start()
            cleanup.callback(worker.join)
            cleanup.callback(fixture.shutdown)
            url = f"http://127.0.0.1:{fixture.server_port}"
            env.update(AETHYROS_FIXTURE_STATS=url + "/stats", AETHYROS_REUSE_MODEL="halo-fixture/halo-stream-fixture",
                       AETHYROS_REUSE_MODEL_REVISION="fixture-v1",
                       # Fixture deployments only: lifecycle tests may approve synthetic submitted reports. Live and
                       # evaluation deployments never set it; the Phase 8 tests check that a server-computed
                       # evaluation is the one approvals cite.
                       AETHYROS_ALLOW_SUBMITTED_EVALUATIONS="1")
            provider = ["--provider", "halo-fixture", "--model", "halo-stream-fixture", "--fixture-url", url + "/v1"]
        child = subprocess.Popen([sys.executable, "qa/runtime.py", "--bundle", args.bundle.resolve(),
                                  *provider, "--route", args.route, "--workspace", workspace,
                                  "--connection-file", connection], cwd=PACKAGE, env=env, stdout=log, stderr=log)
        cleanup.callback(child.wait, timeout=30)
        cleanup.callback(child.terminate)
        with httpx.Client(trust_env=False, timeout=2) as http:
            end = time.monotonic() + 40
            while time.monotonic() < end:
                if child.poll() is not None:
                    raise RuntimeError("private runtime exited during startup")
                if connection.exists() and connection.stat().st_size:
                    cfg = json.loads(connection.read_text())
                    try:
                        if http.get(cfg["AETHYROS_URL"] + "/ready", headers={"Authorization": "Bearer " + cfg["AETHYROS_TOKEN"]}).is_success:
                            break
                    except httpx.TransportError:
                        pass
                time.sleep(.15)
            else:
                raise TimeoutError("private runtime did not become ready")
        selection = ["-k", args.k] if args.k else []
        if args.live_opencode:
            with httpx.Client(base_url=cfg["AETHYROS_SERVER_URL"], auth=("aethyros", cfg["AETHYROS_SERVER_PASSWORD"]),
                              headers={"x-aethyros-directory": quote(cfg["AETHYROS_WORKSPACE"], safe="/")},
                              trust_env=False, timeout=15) as engine:
                catalog = engine.get("/provider").raise_for_status().json()
            provider_row = next((row for row in catalog["all"] if row["id"] == "opencode"), None)
            models = sorted(model for model in (provider_row or {}).get("models", {}) if model.endswith("-free"))
        if args.live_opencode:
            args.report.mkdir(parents=True, exist_ok=True)
            catalog_result = {"provider": "opencode", "requested_model": args.live_opencode, "engine": "fork",
                              "listed": None if models is None else args.live_opencode in models, "free_models": models}
            (args.report / "provider-catalog.json").write_text(json.dumps(catalog_result, indent=2) + "\n")
            if args.live_case == "catalog" or catalog_result["listed"] is False:
                print(json.dumps(catalog_result), flush=True)
                return int(catalog_result["listed"] is False)
        if args.evaluate:
            provider_id, model_id = ((live_provider, live_model) if args.live_provider else
                                     ("opencode", args.live_opencode) if args.live_opencode else ("halo-fixture", "halo-stream-fixture"))
            selection = ["--items", args.eval_items] if args.eval_items else []
            selection += ["--dataset", str(args.eval_dataset.resolve())] if args.eval_dataset else []
            selection += ["--scorer", args.eval_scorer] if args.eval_scorer else []
            selection += ["--primary", args.eval_primary] if args.eval_primary else []
            selection += ["--unseal-holdout"] if args.unseal_holdout else []
            selection += ["--arms", args.eval_arms] if args.eval_arms else []
            selection += ["--repetitions", str(args.eval_repetitions)]
            selection += [flag for model in args.eval_judge for flag in ("--judge", model)]
            selection += ["--replay", str(args.eval_replay.resolve())] if args.eval_replay else []
            selection += ["--decision-file", str(args.decision_file.resolve())] if args.decision_file else []
            selection += ["--only-differing"] if args.eval_only_differing else []
            selection += ["--resume", str(args.eval_resume.resolve())] if args.eval_resume else []
            selection += ["--pace", str(args.eval_pace)] if args.eval_pace else []
            selection += ["--verifier", args.eval_verifier] if args.eval_verifier else []
            selection += ["--memory-snapshot", str(args.eval_memory_snapshot.resolve())] if args.eval_memory_snapshot else []
            return subprocess.call([sys.executable, "-m", "qa.evaluate", connection, "--split", args.evaluate,
                                    "--provider", provider_id, "--model", model_id,
                                    "--bundle", str(args.bundle.resolve()),
                                    "--output", args.report.resolve(), *selection], cwd=PACKAGE, env=env)
        if args.phase7_exit:
            return subprocess.call([sys.executable, "-m", "qa.phase7_exit", connection, args.phase7_exit.resolve(),
                                    args.report.resolve()], cwd=PACKAGE, env=env)
        if args.phase6_exit:
            return subprocess.call([sys.executable, "qa/phase6_exit.py", connection, args.report.resolve()],
                                   cwd=PACKAGE, env=env)
        if args.native_aethyros:
            for extra in args.native_aethyros:
                status = subprocess.call([sys.executable, "qa/native.py", args.bundle.resolve(), connection, args.report.resolve(),
                                          "Aethyros", *extra.split()], cwd=PACKAGE, env=env)
                if status:
                    return status
            return 0
        if args.native_memory:
            return subprocess.call([sys.executable, "qa/memory_view.py", args.bundle.resolve(), connection,
                                    args.report.resolve()], cwd=PACKAGE, env=env)
        if args.native_mode:
            model = f"opencode/{args.live_opencode}" if args.live_opencode else "halo-fixture/halo-stream-fixture"
            for mode in args.native_mode:
                status = subprocess.call([sys.executable, "qa/native.py", args.bundle.resolve(), connection,
                                          args.report.resolve(), "Task", "--model", model, "--analysis-mode", mode],
                                         cwd=PACKAGE, env=env)
                if status:
                    return status
            return 0
        if args.live_opencode:
            live_selection = ["--case", args.live_case] if args.live_case else []
            if args.live_verifier:
                live_selection += ["--verifier", args.live_verifier]
            return subprocess.call([sys.executable, "-m", "qa.live_adaptive", connection, diagnostics,
                                    args.live_opencode, args.report.resolve(), *live_selection], cwd=PACKAGE, env=env)
        return subprocess.call([sys.executable, "-m", "pytest", "-q", "-rs", *selection], cwd=PACKAGE, env=env)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    sys.exit(main())
