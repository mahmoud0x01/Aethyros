# Aethyros — architecture and flow

Aethyros is a desktop app (macOS and Linux) in which an AI **worker** does real work on your computer (reads and edits files, runs
commands, uses the web and your MCP tools). A second model, **Aethyros**, watches that work in the background. It steps
in only when it has something solid, asks you when only you can decide, and remembers what each session teaches.

This document describes the product as built.

![Problem domain](diagrams/problem-domain.png)

*The problem domain: who and what Aethyros deals with, and how they relate (source: `diagrams/problem-domain.svg`).*

---

## 1. The problem

One model left alone on a long task drifts. It loops on the same failure, patches symptoms, loses the plan, and forgets
everything when the chat ends. A human watching every step defeats the point of an agent. Aethyros splits the job:

| Role | Who | What it does |
|---|---|---|
| **Worker (Y)** | the model you pick | does the task, with the full toolset, in one engine session per chat |
| **Aethyros (X)** | the brain model | reads the worker's whole session; investigates in its own sessions; steps in with evidence |
| **You** | — | give the task, answer questions, grant permissions, can talk to either one |
| **Rules (code)** | the service | enforce what neither model may decide alone: release, demotion, budgets, validation of memory |

Authority runs **you > Aethyros rules (code) > Aethyros (X) > worker (Y)**.

---

## 2. Components

```mermaid
flowchart LR
  subgraph App["Aethyros.app (SwiftUI, macOS 26)"]
    UI["Chat · Composer dock · Aethyros panel · Memory · Settings"]
    Model["AethyrosModel / DuoLive<br/>(rebuilds the chat from the trace)"]
    Store["SessionStore<br/>(engine catalog, providers)"]
  end
  subgraph Engine["Aethyros Engine (Node sidecar)"]
    Sessions["Sessions · tools · permissions<br/>questions · to-do · snapshots"]
    Providers["Providers you connect<br/>(numes, openrouter, nvidia, google, …)"]
    MCPc["MCP clients"]
    Events["Event stream (GET /event)"]
  end
  subgraph Service["Aethyros service (Python · FastAPI)"]
    API["HTTP API /v1/*"]
    Duo["duo2 runtime<br/>(worker loop, lenses, gate)"]
    Control["Control<br/>(pause, directives, asks, permissions)"]
    Knowledge["Knowledge · patterns · memory"]
  end
  DB[("Embedded PostgreSQL<br/>tasks · trace · knowledge")]
  MCPs["Aethyros MCP server<br/>aethyros_ask · memory · patterns"]
  UserMCP["Your MCP servers<br/>(context7, playwright, …)"]

  UI --> Model --> API
  Store --> Sessions
  API --> Duo --> Control
  Duo -->|"prompt / read / revert"| Sessions
  Events -->|"thinking & reply deltas"| Duo
  Duo --> Knowledge --> DB
  API --> DB
  Sessions --> Providers
  MCPc --> MCPs --> API
  MCPc --> UserMCP
```

| Component | Where | Notes |
|---|---|---|
| **App** | `packages/desktop-native` (macOS), `packages/desktop-linux` (Linux) | Starts and supervises the engine and the service; shows the chat; polls the trace (0.4 s while live). On Linux the host (`aethyros/host.py`) starts both and serves the web interface. |
| **Aethyros Engine** | `packages/opencode`, `packages/core`, … built by `packages/desktop` into the app's `sidecar` | Own profile in `~/.aethyros/engine`. Agents: `aethyros-worker`, `aethyros-brain`, `aethyros-direct`, each with Aethyros's own prompt. Only providers you connect are used. |
| **Service** | `packages/aethyros/aethyros` | FastAPI on loopback with a bearer token; `desktop.py` starts it with its embedded PostgreSQL (`~/.aethyros/postgres`). |
| **Aethyros MCP server** | `mcp_server.py` | Gives engine sessions `aethyros_ask`, `aethyros_memory_search`, `aethyros_pattern_search` and `aethyros_pattern_record`. |

### Data on disk (`~/.aethyros`)

| Path | Holds |
|---|---|
| `chats.json` (macOS), `chats-web.json` (Linux) | Your chats: which tasks belong together, messages, attachments, rewind marks |
| `providers.json` | Providers registered in Settings (their keys live in the engine profile) |
| `postgres/` | Tasks, the trace (`aethyros_events`), knowledge, patterns, memory, policies |
| `workspace/` | The folder the service and the engine work in by default |
| `engine/{data,config,cache,state}/aethyros` | The engine's keys, sessions, snapshots and config |
| `attachments/`, `uploads/` | Images and files you pasted or dropped into the prompt bar |

Logs: `~/Library/Logs/Aethyros/{engine,service}.log` on macOS, `~/.aethyros/logs/` on Linux.

---

## 3. A turn, end to end

```mermaid
sequenceDiagram
  autonumber
  actor You
  participant App
  participant Svc as Service (duo2)
  participant Eng as Aethyros Engine
  participant Y as Worker session
  participant X as Brain sessions
  You->>App: message (+ files, reasoning levels, mode)
  App->>Svc: POST /v1/tasks {objective, model, brain, variant, brain_variant, attachments, session}
  Svc->>Svc: recognize known projects in memory (no model call)
  Svc->>Eng: prompt worker (aethyros-worker, brief, files, variant)
  Eng->>Y: run
  loop until the worker finishes
    Eng-->>Svc: event stream: thinking / reply deltas
    Svc->>Eng: read the stored session (tools, results, plan)
    Svc-->>App: trace events (duo.y.*, duo.ask, duo.permission, duo.error …)
    alt a signal (failure, loop, many edits, new plan, time)
      Svc->>X: lens consult in its own session (brain_variant)
      X-->>Svc: verdict JSON (none · note · instruct · pause · ask_user · hold)
      Svc->>Y: note / DIRECTIVE (only if solid: evidence and confidence ≥ 0.7)
    end
    opt the worker or Aethyros needs you
      App->>You: question card / permission on the tool card
      You->>App: answer
      App->>Svc: POST /v1/tasks/{id}/control
      Svc->>Eng: reply (question / permission)
    end
  end
  Svc->>Svc: release, or the gate reviews first (open failures, ignored directive, you asked to check)
  Svc-->>App: COMPLETED
  Svc->>X: learn lens (after release, in the background)
  X-->>Svc: lessons → checked by code → saved as knowledge
```

### Modes

- **Aethyros**: the worker under supervision, with memory and learning. A message can go to the worker or to
  Aethyros itself; Aethyros answers you and may direct the worker.
- **Direct**: the worker alone (`aethyros-direct`). No lenses, no memory, no gate.

### What Aethyros watches for (lenses)

| Signal | Lens | Typical outcome |
|---|---|---|
| Chat starts | abstraction | a short note on the underlying principle |
| A tool fails | causal, or pattern if it looks familiar | root cause and fix with evidence; saved to pattern memory |
| Same failure twice | stuck | different approach, pause, or ask you |
| Several files changed | systems | a concrete break, or nothing |
| The worker writes or changes its plan | plan | "revise your to-do list" with evidence, or nothing |
| Minutes without an answer | progress | offer a remembered technique, redirect, or ask you |
| Time budget mostly used | budget | cheapest path to a good-enough answer, or stop |
| The worker asks for help | ask | advice or a directive |
| You write to Aethyros | chat | a reply, optionally a directive to the worker |
| The worker finishes with something open | gate | release, block with a directive, or ask you |
| Released | learn (background) | knowledge, techniques, the episode, principles |

**Attention budget.** Failures are triaged in code first: a declined tool call is skipped; a web lookup or an empty
search is minor and noted, not investigated, unless it repeats three times; a build or test failing after the worker's
edits is high priority. Background investigations share a number of slots you set (1-4), wait by priority, are
dropped when the worker resolves the failure first, and each has a time and tool budget (Quick, Balanced, Thorough).

**Context.** The service reports how full the worker's context is (`duo.context`). A continued chat past the share you
set (80% by default) is compacted before the next message (`duo.compacting`, `duo.compacted`); you can also compact on
demand from the ring in the prompt bar.

### Memory across sessions

- Known projects and paths in your message are recognized by code and handed to the worker with what changed since.
- Recall and progress lenses offer memories when they help: at once, or held as a hint for a harder moment.
- After release, the learn lens writes lessons; code validates each one (an abstraction must generalize from more than
  one session). Lessons saved while the next message already runs go straight to its supervisor.

### What you see live

| Trace event | In the chat |
|---|---|
| `duo.y.reasoning` (with the engine's start and end times) | thinking card with a live timer |
| `duo.y.draft`, then `duo.y.text` | the reply as it is written, with a caret |
| `duo.y.tool` (output while it runs) and `duo.permission` (by call id) | tool cards; Allow / Always / Reject inside the card |
| `duo.y.todo` | the plan card, and a progress pill above the composer |
| `duo.ask` / `duo.ask_answered` | question card (options, multi-select, typed answer) |
| `duo.error` / `duo.retrying` | failure card (kind, provider, HTTP status, advice, Try again) and retry countdown |
| `duo.stepped_in`, `duo.x.*` | Aethyros's interjections; its investigations in the right panel |
| `duo.learning`, `duo.memory.*` | learning cards; "In parallel" lanes when the next message is already running |
| `duo.context`, `duo.compacting`, `duo.compacted` | the context ring in the prompt bar; a line where the chat was compacted |
| `duo.triaged`, `duo.queued`, `duo.dropped`, `duo.x.timeboxed` | the panel's minor failures, waiting investigations and budgets |

---

## 4. Engine profile and isolation

- The engine runs with `XDG_DATA_HOME`, `XDG_CONFIG_HOME`, `XDG_CACHE_HOME` and `XDG_STATE_HOME` under
  `~/.aethyros/engine`. Its own folder inside each is `aethyros`.
- Its settings are `AETHYROS_ENGINE_*`, its folder header is `x-aethyros-directory`, and its login name is `aethyros`.
- The app, the service and the engine process all work in `~/.aethyros/workspace` by default. That gives one engine
  context, and so **one** set of MCP servers.
- Providers: only those you connect. The engine's built-in free provider is disabled.

## 5. Security notes

- Everything listens on `127.0.0.1` only. The service needs a random bearer token, and the engine a random password,
  both generated at each start.
- In *Ask* mode, commands, edits and browser actions by Aethyros's agents ask you first; reading, searching and fetching do
  not. *Full access* approves every request of the turn, and each card shows it.
- On Linux the interface reaches the engine and the service only through the host, with a key that is new at each launch.
- Attachments are local paths you chose; nothing is uploaded except to the model provider, as part of the prompt.

## 6. Build and install

| Step | Command |
|---|---|
| Engine | `bun install --ignore-scripts` (repo root), `bun script/build-node.ts` (packages/opencode), `vite build --config sidecar.vite.config.ts` (packages/desktop) → `out/main/{sidecar.js,chunks/}` |
| App | `swift build -c release` (packages/desktop-native) |
| Service tests | `uv run pytest -q tests` (packages/aethyros) |
| Package | `Scripts/package-macos.sh` assembles `Aethyros.app` (engine, Python runtime, service, licenses) and signs it |

### Linux

| Step | Command |
|---|---|
| Everything | `packages/desktop-linux/build.sh` → `Aethyros_<version>_amd64.AppImage` |
| Engine sidecar only | `vite build --config sidecar.vite.config.ts` (packages/desktop), after `bun script/build-node.ts` |
| In a browser | `python -m aethyros.host --open` from the built resources folder |

On Linux the macOS app's Swift parts are replaced by the host (`aethyros/host.py`: engine profile and configuration,
starting the engine and the service, serving the interface and relaying to both) and a web interface
(`packages/desktop-linux/ui`) in a Tauri window. The engine, the service, the trace and the data folder are the same.

## 7. License

Aethyros is MIT-licensed (`LICENSE`). The engine includes MIT-licensed third-party code; its notice is kept in
`THIRD-PARTY-NOTICES.md` and ships with the apps, as that license requires.
