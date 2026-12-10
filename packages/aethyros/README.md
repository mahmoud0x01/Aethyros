# Aethyros service

The service runs every Aethyros turn. It drives the worker's session in the Aethyros Engine, decides when Aethyros's
brain should look closer and with which lens, enforces the rules neither model may break, keeps the trace the apps read,
and remembers what finished sessions taught. Python 3.12, FastAPI, and an embedded PostgreSQL.

The apps start it for you. To work on it directly, see the [developer guide](../../docs/aethyros/README.md).

## Layout (`aethyros/`)

| Module | Role |
| --- | --- |
| `api.py` | The HTTP API (`/v1/*`): tasks, trace, messages and control, context and compaction, memory, status. |
| `duo2.py` | The turn runtime: the worker's loop, signals, triage and the attention budget, lens consults, the final review, learning. |
| `sessions.py` | Engine sessions: prompts, messages, the event stream, permissions, questions, the plan, context and compaction. |
| `control.py` | What you and the brain can do to a running turn: pause, directives, questions, permissions, the permission mode. |
| `brain.py`, `signals.py` | The brain's lenses and the signals that wake them. |
| `knowledge.py`, `patterns.py`, `memory.py` | What Aethyros learns: project knowledge, failure patterns (cause and fix), and permissioned memory. |
| `mcp_server.py` | Aethyros's MCP server for engine sessions: `aethyros_ask`, memory and pattern search. |
| `engine.py` | The engine connection and its health. |
| `storage.py`, `*.sql` | The database and its migrations. |
| `desktop.py` | Starts the embedded PostgreSQL and the API for the apps. |
| `host.py` | The Linux host: starts the engine and the service, serves the web interface. |
| `contracts.py` | The task contract (what `POST /v1/tasks` accepts). |

Older strategies that answer from supplied records (`cascade`, `adaptive`, `strategy`, `retrieval`, `evaluation`,
`policy`) remain available through the same API.

## Run it on its own

```bash
uv sync --locked
export AETHYROS_TOKEN=$(openssl rand -hex 32)
export AETHYROS_SERVER_URL=http://127.0.0.1:<engine port> AETHYROS_SERVER_PASSWORD=<engine password>
export AETHYROS_DATA=~/.aethyros-dev AETHYROS_PORT=4183 AETHYROS_WORKSPACE=~/.aethyros-dev/workspace
mkdir -p "$AETHYROS_WORKSPACE"
uv run --with pgserver python -m aethyros.desktop
```

`desktop.py` creates the database under `$AETHYROS_DATA/postgres` on first run. With an external PostgreSQL instead,
set `AETHYROS_DATABASE_URL` and run `uv run uvicorn aethyros.api:app --factory --host 127.0.0.1 --port 4183`.

## Tests

```bash
uv run pytest -q tests
```

Turn logic is tested against a scripted engine (`tests/test_duo*_unit.py`); database tests run when
`AETHYROS_DATABASE_URL` points at a scratch database. `eval/` holds the datasets and recorded runs the evaluation
tests replay, and `qa/` the tools that produced them.
