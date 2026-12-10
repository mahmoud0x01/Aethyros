# Aethyros for Linux

The Linux app: a Tauri window around the Aethyros host, packaged as an x86_64 AppImage.

```
Tauri window (src-tauri) ──starts──▶ python -m aethyros.host ──starts──▶ Aethyros Engine (bin/node + sidecar)
        │                                    │                     └──▶ Aethyros service (aethyros.desktop:
        └── shows http://127.0.0.1:<port> ◀──┘ serves ui/, relays          embedded PostgreSQL + task API)
                                               /api → service, /engine → engine, /host → chats, prefs, uploads
```

| Path | What it holds |
| --- | --- |
| `ui/` | The interface, plain ES modules with no build step: chat, live thinking, tool cards with permissions, questions, the plan, failures, the permission mode and the context ring, the Aethyros panel, memory and settings. `live.js` reads a turn's trace exactly as the macOS app does. |
| `src-tauri/` | The window: a splash while the host starts, then the interface. Links to other sites open in the system browser; closing the window stops the host, which stops the engine, the service and PostgreSQL. |
| `splash/` | The splash page. |
| `build.sh` | Builds the engine, a self-contained Python runtime with the service, the interface and the window into an AppImage. |

Build it with `./build.sh` (see the [developer guide](../../docs/aethyros/README.md) for the requirements). The AppImage
lands in `src-tauri/target/release/bundle/appimage/`.

Data lives in `~/.aethyros`, as on macOS: the engine's profile in `~/.aethyros/engine`, logs in `~/.aethyros/logs`. On
first launch the engine copies keys and history from `~/.local/share/opencode` and `~/.config/opencode` if they exist.

The same interface runs in a browser, without the window:

```bash
cd build/resources && python/bin/python3.12 -E -s -B -m aethyros.host --open
```
