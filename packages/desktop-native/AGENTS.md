# Aethyros macOS app · notes for agents

- Everything a turn shows comes from its trace (`GET /v1/tasks/{id}/trace`); `DuoLive.apply` in `AethyrosLive.swift`
  is the single place that turns events into what the chat and the panel draw. The Linux interface mirrors it in
  `packages/desktop-linux/ui/live.js`: keep the two in step.
- The task body is built in `AethyrosChat.swift` (`send`); its fields must match `packages/aethyros/aethyros/contracts.py`.
- The composer's text view (`AethyrosComposer.swift`) is AppKit because SwiftUI cannot tell Return from Shift+Return
  or take pasted images; keep it that way.
- Build with `swift build -c release` before you say a change compiles, and look at the running app before you say a
  UI change works.
