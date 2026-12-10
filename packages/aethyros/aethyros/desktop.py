"""Entry point for the packaged Aethyros app: start the embedded database, then serve the task API.

The app runs ``python -I -m aethyros.desktop`` from its bundled runtime when no external database is configured.
Inputs come from the environment the app sets:

    AETHYROS_DATA     data root (default ~/.aethyros); PostgreSQL lives in <root>/postgres
    AETHYROS_PORT     loopback port for the task API
    AETHYROS_TOKEN, AETHYROS_WORKSPACE, AETHYROS_SERVER_*   as for ``uvicorn aethyros.api:app``

PostgreSQL listens on a Unix socket only. pgserver stops it when the last process holding it exits, and this
process exits when the app that started it goes away, so no server is left behind after a crash.
"""

from __future__ import annotations

import json
import os
import signal
import sys
import threading
import time
from pathlib import Path


def _watch_parent(parent: int) -> None:
    # The app may be killed without a chance to stop us; a reparented process exits on its own.
    while True:
        time.sleep(1)
        if os.getppid() != parent:
            os.kill(os.getpid(), signal.SIGTERM)
            return


def main() -> int:
    root = Path(os.environ.get("AETHYROS_DATA") or Path.home() / ".aethyros").expanduser()
    if any(ch.isspace() for ch in str(root)):
        # pgserver passes the socket directory to pg_ctl unquoted.
        print(f"aethyros: the data folder must not contain spaces: {root}", file=sys.stderr)
        return 2
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    port = int(os.environ["AETHYROS_PORT"])

    import pgserver
    import psycopg

    started = time.monotonic()
    server = pgserver.get_server(root / "postgres", cleanup_mode="stop")
    with psycopg.connect(server.get_uri("postgres"), autocommit=True) as connection:
        names = {r[0] for r in connection.execute("SELECT datname FROM pg_database")}
        if "aethyros" not in names:
            connection.execute("CREATE DATABASE aethyros")
    os.environ["AETHYROS_DATABASE_URL"] = server.get_uri("aethyros")
    print(f"aethyros: database ready in {time.monotonic() - started:.1f}s", file=sys.stderr, flush=True)

    threading.Thread(target=_watch_parent, args=(os.getppid(),), daemon=True).start()

    # Where the Aethyros MCP server (mcp_server.py, started by the engine for the worker) finds this service. Owner-only.
    service = root / "service.json"
    service.write_text(json.dumps({"url": f"http://127.0.0.1:{port}", "token": os.environ["AETHYROS_TOKEN"]}))
    service.chmod(0o600)

    import uvicorn

    # uvicorn shuts down gracefully on SIGTERM and then re-raises the signal with the handler that was installed
    # before it started. With the default handler the process would die there and never stop PostgreSQL, so the
    # re-raised signal becomes an ordinary exit and the database is stopped below.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        uvicorn.run("aethyros.api:app", factory=True, host="127.0.0.1", port=port, access_log=False, log_level="info")
    finally:
        server.cleanup()
        print("aethyros: database stopped", file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
