# Aethyros · developer guide

This guide is for people who build, test or change Aethyros. For what Aethyros is and how to install it, see the
[README](../../README.md). For how the parts work together, see [ARCHITECTURE.md](ARCHITECTURE.md).

## Repository layout

| Path | What it is |
| --- | --- |
| `packages/aethyros/` | The **Aethyros service** (Python 3.12, FastAPI, embedded PostgreSQL): runs each turn, the brain's lenses, the rules, memory and learning, and keeps the trace. Also the Linux **host** (`aethyros/host.py`). |
| `packages/desktop-native/` | The **macOS app** (SwiftUI, macOS 26). |
| `packages/desktop-linux/` | The **Linux app**: the web interface (`ui/`), the Tauri window (`src-tauri/`) and the AppImage build (`build.sh`). |
| `packages/opencode/`, `packages/core/`, `packages/llm/`, … | The **Aethyros Engine**: model sessions, tools, permissions, MCP, compaction, providers. |
| `packages/desktop/` | Builds the engine into the sidecar both apps run (`sidecar.vite.config.ts`). |
| `docs/aethyros/` | This guide, the architecture, and its diagrams. |

## Build

Requirements: [Bun](https://bun.sh) 1.3.14, Node.js 22 or later, Python 3.12 with [uv](https://docs.astral.sh/uv/).

```bash
bun install --ignore-scripts                     # at the repository root
cd packages/opencode && bun script/build-node.ts # the engine → packages/opencode/dist/node
cd ../desktop && ./node_modules/.bin/vite build --config sidecar.vite.config.ts   # → packages/desktop/out/main
```

When the build machine cannot reach models.dev, point `MODELS_DEV_API_JSON` at a saved copy of
`https://models.dev/api.json`; the engine embeds that catalog.

### macOS app

Requirements: macOS 26, Xcode 26 (Swift 6.2 or later).

```bash
cd packages/desktop-native
swift build -c release                                  # compile check
Scripts/package-macos.sh ~/Desktop/Aethyros.app         # a complete, signed app bundle
Scripts/fresh-state-check.sh ~/Desktop/Aethyros.app     # first launch from an empty home and preferences
```

`package-macos.sh` copies `node` from your `PATH`, the engine from `packages/desktop/out/main`, a portable CPython with
the service's locked dependencies (`Scripts/stage-runtime.sh`, through uv) and the service itself, then signs the bundle
ad hoc. `AETHYROS_SIGN_IDENTITY="Developer ID Application: …"` signs with a real identity; `AETHYROS_VERSION` sets the
version.

### Linux app

Requirements: an x86_64 Linux with glibc 2.39 or later, Rust, uv, npm, and the Tauri system libraries:

```bash
sudo apt install libwebkit2gtk-4.1-dev libgtk-3-dev librsvg2-dev libayatana-appindicator3-dev patchelf file
packages/desktop-linux/build.sh          # SKIP_ENGINE=1 reuses an engine you already built
```

The AppImage lands in `packages/desktop-linux/src-tauri/target/release/bundle/appimage/`. The interface also runs in
a browser, without the window:

```bash
cd packages/desktop-linux/build/resources
python/bin/python3.12 -E -s -B -m aethyros.host --open
```

## Test

```bash
cd packages/aethyros
uv sync --locked
uv run pytest -q tests
```

Tests that need PostgreSQL run when `AETHYROS_DATABASE_URL` points at a scratch database (with
`AETHYROS_TEST_PRIVATE_DATABASE=1`, and `AETHYROS_TEST_KNOWLEDGE_DSN` for the knowledge store); without it they are
skipped. The runtime's turn logic is tested against a scripted engine (`tests/test_duo*_unit.py`), so most of the suite
needs neither a model nor a network.

## Where things live at run time

| What | macOS | Linux |
| --- | --- | --- |
| Data root (`AETHYROS_DATA` overrides; no spaces) | `~/.aethyros` | `~/.aethyros` |
| Database (embedded PostgreSQL, Unix socket only) | `~/.aethyros/postgres` | same |
| Engine profile: keys, sessions, config | `~/.aethyros/engine` | same |
| Chats | `~/.aethyros/chats.json` | `~/.aethyros/chats-web.json` |
| Providers you added (no keys) | `~/.aethyros/providers.json` | same |
| Logs | `~/Library/Logs/Aethyros/` | `~/.aethyros/logs/` |

Provider keys live only in the engine's credential store, never in Aethyros's own files.

## The service API

The apps talk to the service on a loopback port with a bearer token. The routes they use most:

| Route | Purpose |
| --- | --- |
| `POST /v1/tasks` | Start a turn: `objective`, `model`, `strategy: "duo"`, `brain`, `supervision` (`"direct"` for Direct mode), `session`, `attachments`, `variant`, `brain_variant`, `brain_parallel`, `brain_depth`, `permission_mode`, `compact_at`. |
| `GET /v1/tasks/{id}/trace?after=N` | The turn's events, in order (`duo.*`); the apps rebuild the whole chat from them. |
| `POST /v1/tasks/{id}/messages` | A message into a running turn, to the worker or to Aethyros, with optional files. |
| `POST /v1/tasks/{id}/control` | Pause, resume, stop, answer a permission or a question, change the permission mode. |
| `GET /v1/tasks/{id}/context`, `POST /v1/tasks/{id}/compact` | How full a chat's context is; compact it now. |
| `POST /v1/tasks/{id}/rewind` | Turn a chat back to before a message (macOS). |
| `GET /v1/aethyros/memory` | What Aethyros has learned; `DELETE /v1/aethyros/memory/{id}` forgets one item. |
| `GET /v1/status` | Health of the database, the engine, Aethyros's MCP server and the service. |

## Good to know

- Run the bundled Python with `-E -s -B` (not `-I`: it drops the working directory the service imports from).
- The data folder must not contain spaces: the embedded PostgreSQL passes its socket directory unquoted.
- uvicorn re-raises SIGTERM after it shuts down; `aethyros/desktop.py` turns that into a normal exit so PostgreSQL stops
  with the service.
- Every model call goes through the engine, never to a provider directly.
- The apps hold no model logic: everything they show comes from the trace, so a change to what a turn does belongs in
  the service, and a change to how it looks belongs in both apps.
