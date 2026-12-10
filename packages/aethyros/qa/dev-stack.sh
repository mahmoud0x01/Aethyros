#!/bin/bash
# Local QA stack without Docker: embedded PostgreSQL (pgserver wheel) + scripted fixture provider
# + isolated staged OpenCode engine + Aethyros task API.
#   qa/dev-stack.sh up      start everything, writes /tmp/aethyros-conn.json (mode 600)
#   qa/dev-stack.sh test    run the full pytest suite against the running stack
#   qa/dev-stack.sh down    stop only processes this script started
# Does not touch an installed Aethyros app's own sidecar. Fixture traffic only, no credentials.
set -u
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
PGVENV=/tmp/aethyros-pg-venv
PGDATA=/tmp/aethyros-pgdata
CONN=/tmp/aethyros-conn.json
PIDS=/tmp/aethyros-stack.pids
PORT_FIXTURE=${AETHYROS_FIXTURE_PORT:-18765}

down() {
  [ -f "$PIDS" ] && while read -r p; do kill "$p" 2>/dev/null; done < "$PIDS"
  sleep 10
  [ -f "$PIDS" ] && while read -r p; do kill -9 "$p" 2>/dev/null; done < "$PIDS"
  rm -f "$PIDS" "$CONN"
}

pg_up() {
  if [ ! -x "$PGVENV/bin/python" ]; then
    uv venv "$PGVENV" --python 3.12 >/dev/null && uv pip install --python "$PGVENV/bin/python" pgserver >/dev/null || return 1
  fi
  "$PGVENV/bin/python" - <<EOF
import pgserver
s = pgserver.get_server("$PGDATA", cleanup_mode=None)
try: s.psql("CREATE DATABASE aethyros;")
except Exception: pass
EOF
}

case "${1:-}" in
  up)
    down
    pg_up || { echo "postgres bootstrap failed"; exit 1; }
    mkdir -p /tmp/aethyros-ws
    cd "$HERE" || exit 1
    python3 qa/fixture.py "$PORT_FIXTURE" >/tmp/aethyros-fixture.log 2>&1 & echo $! >> "$PIDS"
    AETHYROS_DATABASE_URL="postgresql://postgres:@/aethyros?host=/private$PGDATA" \
      .venv/bin/python qa/runtime.py --provider halo-fixture --model halo-stream-fixture \
      --fixture-url "http://127.0.0.1:$PORT_FIXTURE/v1" --connection-file "$CONN" --workspace /tmp/aethyros-ws \
      >/tmp/aethyros-runtime.log 2>&1 & echo $! >> "$PIDS"
    for _ in $(seq 1 60); do [ -f "$CONN" ] && break; sleep 1; done
    sleep 2
    [ -f "$CONN" ] && echo UP || { echo FAILED; tail -5 /tmp/aethyros-runtime.log; exit 1; }
    ;;
  test)
    cd "$HERE" || exit 1
    AETHYROS_TEST_CONNECTION="$CONN" AETHYROS_FIXTURE_STATS="http://127.0.0.1:$PORT_FIXTURE/stats" uv run pytest -q -rs "${@:2}"
    ;;
  down) down; echo DOWN ;;
  *) echo "usage: $0 up|test|down"; exit 2 ;;
esac
