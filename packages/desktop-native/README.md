# Aethyros for macOS

AI agent that adds cognitive abilities to your model.

The native app: SwiftUI on macOS 26, built with SwiftPM (`Package.swift`, target `Aethyros`). It starts the Aethyros
Engine and the Aethyros service from its own bundle, and shows each turn as it happens: the worker's thinking and tool
calls, Aethyros stepping in, questions, the plan, the context ring and the permission mode in the prompt bar, and the
Aethyros panel with its checks and memory.

```bash
swift build -c release                              # compile
Scripts/package-macos.sh ~/Desktop/Aethyros.app     # build the engine first; see the README
Scripts/fresh-state-check.sh ~/Desktop/Aethyros.app # first launch from an empty profile
```

| Path | What it holds |
| --- | --- |
| `Sources/Aethyros/` | The app. `AethyrosWorkspace` is the window, `AethyrosDock` the prompt bar, `AethyrosLive` a turn rebuilt from its trace and the Aethyros panel, `AethyrosChat` chats and sending, `Engine` the engine and service processes, `SessionStore` providers and models. |
| `Scripts/` | Packaging, signing, the portable Python runtime and the engine sidecar. |
| `Assets/` | The app icon and the licenses that ship in the bundle. |
