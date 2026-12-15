<p align="center">
  <a href="https://aethyros.com"><img src="docs/assets/logo.png" alt="Aethyros" width="200"></a>
</p>

<h1 align="center">Aethyros: AI Agent with Cognitive Architecture</h1>

<p align="center"><b>Your same model + a cognitive layer running in the background = your model does the same work better, and evolves on your own projects.</b></p>

<p align="center">AI agent that adds cognitive abilities to your model. Aethyros watches the session, steps in when it matters, and remembers what each project teaches.</p>

<p align="center">
  <a href="https://github.com/mahmoud0x01/Aethyros/stargazers"><img alt="GitHub stars" src="https://img.shields.io/github/stars/mahmoud0x01/Aethyros?style=flat&logo=github&label=stars&color=D4B26A" /></a>
  <a href="https://github.com/mahmoud0x01/Aethyros/releases"><img alt="Latest release" src="https://img.shields.io/github/v/release/mahmoud0x01/Aethyros?style=flat&label=release" /></a>
  <a href="https://www.reddit.com/r/aethyros"><img alt="Reddit" src="https://img.shields.io/badge/reddit-r%2Faethyros-FF4500?style=flat&logo=reddit&logoColor=white" /></a>
  <a href="https://aethyros.com"><img alt="Website" src="https://img.shields.io/badge/website-aethyros.com-D4B26A?style=flat" /></a>
  <a href="LICENSE"><img alt="License" src="https://img.shields.io/badge/license-MIT-16181B?style=flat" /></a>
  <img alt="Platforms" src="https://img.shields.io/badge/platforms-macOS%20%7C%20Linux-25272C?style=flat" />
</p>

<p align="center">
  <a href="README.md">English</a> |
  <a href="README.zh.md">简体中文</a> |
  <a href="README.es.md">Español</a> |
  <a href="README.ru.md">Русский</a> |
  <a href="README.ar.md">العربية</a>
</p>

<p align="center">
  <a href="https://aethyros.com/#compare">
    <img src="docs/assets/session-comparison.svg" alt="A CSV importer drops leading zeros from an ID. With any other agent, you point out the issue. Aethyros spots the loop, identifies the cause, and steers the worker so the test passes." width="900">
  </a>
</p>

<p align="center">
  <a href="https://aethyros.com/#demo">
    <picture>
      <source media="(prefers-reduced-motion: reduce)" srcset="docs/assets/warehouse-demo.webp">
      <img src="docs/assets/warehouse-demo-zoom.webp" alt="Two Aethyros chats. Aethyros learns how to avoid counting a warehouse reservation twice, then guides the worker as it adds a CSV recovery import." width="900">
    </picture>
  </a>
</p>

---

### What it is

Aethyros is a second mind watching the session. It notices when your model is stuck, looping or heading the wrong way, and steers it with cognitive reasoning that catches what a person may miss. the goal is to make same model more intelligent even without changing the model design itself

- **Aethyros mode**: the worker under supervision, with memory , Learning and Congnitive reasoning for the model behaviour around your task / project .
- **Direct mode**: the worker alone, when you want speed and nothing else.

The core idea of Aethyros is **eight cognitive intelligences**: its brain is built on them, and each one wakes at the moment it is needed while the worker runs.

---

### Eight cognitive intelligences

Aethyros's brain is built on eight cognitive intelligences. Each one wakes at the moment it is needed while the worker runs:

| # | Intelligence | What it does |
| --- | --- | --- |
| 1 | **Pattern recognition** | Recognizes a failure it has seen before and brings back the fix. |
| 2 | **Abstraction** | Names the big picture when a task starts, and turns finished sessions into reusable principles. |
| 3 | **Causal reasoning** | Finds the root cause behind a failure, not just the symptom. |
| 4 | **Systems thinking** | Traces what an edit touches elsewhere: side effects, broken callers, downstream breakage. |
| 5 | **Metacognition** | Notices when the worker is stuck, looping, or drifting from its plan. |
| 6 | **Epistemic vigilance** | Checks claims against the evidence (tool results, files) before an answer reaches you. |
| 7 | **Cognitive flexibility** | Changes the approach when the current one stops working. |
| 8 | **Metareasoning** | Decides what is worth thinking about: priorities, and how much time and how many tokens to spend. |

---

### Features

- **Project chats**: open a folder, group its conversations in the sidebar, and inherit the selected chat’s project when starting a new one.
- **Talk to Aethyros**: use the right sidebar to ask about the current session or ask Aethyros to steer the worker.
- **Researcher and implementer**: the worker can delegate bounded work. Open a subagent’s live session and return to the main chat at any time.
- **Skills**: import local skills, enable them by task type, and let the built-in skills router suggest what to load.
- **Appearance**: pick a preset accent or choose a custom color in Settings.
- **Live session**: thinking as it streams with real durations, every tool call as a card with its output and diff,
  the worker's plan as a to-do list, questions from either model as cards you answer in place.
- **Permissions your way**: *Ask* puts each command, file edit and browser action to you on its card; *Full access*
  approves them all for the turn. Switch at any time from the prompt bar.
- **A brain that keeps pace**: minor failures (a page that returned 404, an empty search) are noted, not investigated;
  investigations share a number of slots you choose, run by priority, and each has a time and tool budget.
- **Context you can see**: a ring in the prompt bar shows how full the conversation is; Aethyros compacts it before
  your next message once it passes the share you set, or when you press *Compact now*.
- **Memory**: lessons from finished sessions (root causes, fixes, project facts) come back when a later task touches
  the same ground. Aethyros checks whether a principle from another project applies to the current task before sharing it with the worker. You can read and forget memories.
- **Any model**: connect a provider with its API key, or add any OpenAI-compatible endpoint. Pick each model's
  reasoning level where the provider offers one.
- **Attachments**: drop or paste files, folders and images into the prompt bar.
- **Local first**: everything runs on `127.0.0.1` with an embedded PostgreSQL; your data stays in `~/.aethyros`.

---

### Installation

**macOS** (macOS 26 or later, Intel; runs on Apple silicon through Rosetta 2): download `Aethyros-1.1.0-macOS-x64.zip` from the [Releases](https://github.com/mahmoud0x01/Aethyros/releases) page, unzip it and move `Aethyros.app` to Applications. The app is not notarized yet, so macOS blocks it on first launch: open **System Settings → Privacy & Security** and click **Open Anyway**, or run:

```bash
xattr -dr com.apple.quarantine /Applications/Aethyros.app
```

**Linux** (x86_64, glibc 2.39 or later: Ubuntu 24.04, Debian 13, Fedora 40 and newer): download `Aethyros-1.1.0-x86_64.AppImage` from the Releases page, then:

```bash
chmod +x Aethyros-1.1.0-x86_64.AppImage && ./Aethyros-1.1.0-x86_64.AppImage
```

Each release has a `SHA256SUMS` file attached, so you can verify your download.

On first launch, open **Settings**, connect a provider with its API key, and choose a model at the top of the window.

---

### Building from source

You need [Bun](https://bun.sh) 1.3.14, Node.js 22 or later and Python 3.12. Clone the repository, then:

```bash
bun install --ignore-scripts
cd packages/opencode && bun script/build-node.ts                       # the Aethyros Engine
cd ../desktop && ./node_modules/.bin/vite build --config sidecar.vite.config.ts
```

**macOS app** (Xcode 26 / Swift 6.2):

```bash
cd packages/desktop-native
Scripts/package-macos.sh ~/Desktop/Aethyros.app     # builds, assembles and signs the app
```

**Linux AppImage** (Rust, [uv](https://docs.astral.sh/uv/), and the WebKitGTK development packages):

```bash
sudo apt install libwebkit2gtk-4.1-dev libgtk-3-dev librsvg2-dev libayatana-appindicator3-dev patchelf file
packages/desktop-linux/build.sh
```

**Service tests**:

```bash
cd packages/aethyros && uv run pytest -q tests
```

See the [developer guide](docs/aethyros/README.md) and the [architecture](docs/aethyros/ARCHITECTURE.md) for how the
pieces fit together.

---

### How it works

```
 You ──▶ Aethyros app ──▶ Aethyros service (Python, embedded PostgreSQL)
                                │
                                ├─▶ Worker session ──┐
                                │                    ├──▶ Aethyros Engine ──▶ your model provider
                                └─▶ Brain sessions ──┘     (tools, MCP, sessions, compaction)
```

| Part | Where | What it does |
| --- | --- | --- |
| Aethyros Engine | `packages/opencode`, `packages/desktop` | Runs model sessions with tools, permissions, MCP servers and compaction on a local port. |
| Aethyros service | `packages/aethyros` | Runs each turn: the worker, the brain's lenses, the rules, memory and learning; keeps the trace. |
| macOS app | `packages/desktop-native` | The native SwiftUI interface. |
| Linux app | `packages/desktop-linux` | The web interface in a Tauri window, with the host that starts the engine and the service. |

---

### Community

- Reddit: [r/aethyros](https://www.reddit.com/r/aethyros)
- Website: [aethyros.com](https://aethyros.com)
- Bugs and ideas: [Issues](https://github.com/mahmoud0x01/Aethyros/issues)

Contributions are welcome; read [CONTRIBUTING.md](CONTRIBUTING.md) first. To report a security issue, see
[SECURITY.md](SECURITY.md).

---

### Be an early contributor

Aethyros is at 1.1, and the people who join now shape where it goes. There are two ways in:

- **Open a useful pull request**: fixes, new tests, docs, translations, platform work. Read [CONTRIBUTING.md](CONTRIBUTING.md), and for anything big, start with an issue so we can agree on the approach first.
- **Join [r/aethyros](https://www.reddit.com/r/aethyros)**: share ideas, report bugs, show sessions where Aethyros helped or got in the way, and talk about where it should go. Bugs can also go to [GitHub Issues](https://github.com/mahmoud0x01/Aethyros/issues).

Early contributors appear here:

<p align="center">
  <a href="https://github.com/mahmoud0x01/Aethyros/graphs/contributors"><img src="https://contrib.rocks/image?repo=mahmoud0x01/Aethyros" alt="Contributors" /></a>
</p>

If Aethyros is useful to you, a [star on GitHub](https://github.com/mahmoud0x01/Aethyros) helps others find it.

---

### License

Aethyros is released under the [MIT License](LICENSE). It includes third-party software under its own licenses; see
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
