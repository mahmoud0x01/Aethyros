#!/bin/bash
# Live-provider QA stack through the native (agentic) session route. Uses the isolated staged engine, a
# separate database (aethyros_live) on the embedded Postgres from dev-stack.sh, and real provider models.
#   qa/live-stack.sh up [provider] [model]   default: opencode deepseek-v4.1-flash-free
#   qa/live-stack.sh down
#   AETHYROS_ENGINE=official qa/live-stack.sh up ...   use the installed official OpenCode CLI (needed for the free tier)
# Writes /tmp/aethyros-live.json (mode 600). Never touches an installed Aethyros app's own sidecar.
set -u
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
PGVENV=/tmp/aethyros-pg-venv
PGDATA=/tmp/aethyros-pgdata
CONN=/tmp/aethyros-live.json
PIDS=/tmp/aethyros-live.pids
down() {
  [ -f "$PIDS" ] && while read -r p; do kill "$p" 2>/dev/null; done < "$PIDS"
  sleep 8
  [ -f "$PIDS" ] && while read -r p; do kill -9 "$p" 2>/dev/null; done < "$PIDS"
  rm -f "$PIDS" "$CONN"
}
case "${1:-}" in
  up)
    PROVIDER="${2:-opencode}"; MODEL="${3:-deepseek-v4.1-flash-free}"
    down
    "$PGVENV/bin/python" - <<EOF
import pgserver
s = pgserver.get_server("$PGDATA", cleanup_mode=None)
try: s.psql("CREATE DATABASE aethyros_live;")
except Exception: pass
EOF
    mkdir -p /tmp/aethyros-ws
    cd "$HERE" || exit 1
    AETHYROS_DATABASE_URL="postgresql://postgres:@/aethyros_live?host=/private$PGDATA" \
      .venv/bin/python qa/runtime.py --provider "$PROVIDER" --model "$MODEL" --route native --engine "${AETHYROS_ENGINE:-fork}" \
      --connection-file "$CONN" --workspace /tmp/aethyros-ws >/tmp/aethyros-live-runtime.log 2>&1 & echo $! >> "$PIDS"
    for _ in $(seq 1 60); do [ -f "$CONN" ] && break; sleep 1; done
    sleep 2
    [ -f "$CONN" ] && echo UP || { echo FAILED; tail -5 /tmp/aethyros-live-runtime.log; exit 1; }
    ;;
  down) down; echo DOWN ;;
  *) echo "usage: $0 up [provider model]|down"; exit 2 ;;
esac
