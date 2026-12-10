import AppKit
import SwiftUI

// Edit and rewind: a sent message can be edited and sent again, or the chat rewound to just before it. Either
// turns the chat's worker session back to that point: the engine drops the later messages from the model's context and
// restores the files their steps changed where its snapshots cover them (git-tracked files). Also here: the chat's
// position rail, one tick per turn, bold for the turns in view.

/// A message you sent, with its actions on hover: Edit (in place), Rewind to here, Copy.
struct UserMessage: View {
    let ref: TurnRef
    let palette: AethyrosPalette
    /// A turn of this chat is running: rewinding has to wait for it.
    let locked: Bool
    let reduced: Bool
    var rewind: () -> Void
    var edit: (String) async -> Bool
    @State private var hover = false
    @State private var editing = false
    @State private var draft = ""
    @State private var height: CGFloat = 20
    @State private var sending = false
    @State private var copied = false

    var body: some View {
        Group {
            if editing {
                editor.transition(.aethyrosRow(reduced: reduced))
            } else {
                YouBubble(text: ref.message, toAethyros: ref.address == "aethyros", palette: palette,
                          actions: AnyView(actions.opacity(hover ? 1 : 0).allowsHitTesting(hover)), files: ref.attachments ?? [])
                    .transition(.opacity)
            }
        }
        .contentShape(Rectangle())
        .onHover { hover = $0 }
        .animation(AethyrosMotion.or(AethyrosMotion.open, reduced: reduced), value: editing)
        .animation(AethyrosMotion.hover, value: hover)
    }

    private var actions: some View {
        HStack(spacing: 2) {
            action(copied ? "checkmark" : "doc.on.doc", copied ? "Copied" : "Copy") {
                NSPasteboard.general.clearContents()
                NSPasteboard.general.setString(ref.message, forType: .string)
                copied = true
                DispatchQueue.main.asyncAfter(deadline: .now() + 1.2) { copied = false }
            }
            action("arrow.uturn.backward", locked ? "Stop the running turn to rewind" : "Rewind to here", disabled: locked, run: rewind)
            action("pencil", locked ? "Stop the running turn to edit" : "Edit", disabled: locked) {
                draft = ref.message
                editing = true
            }
        }
    }

    private func action(_ symbol: String, _ label: String, disabled: Bool = false, run: @escaping () -> Void) -> some View {
        ActionIcon(symbol: symbol, palette: palette, disabled: disabled, run: run).help(label).accessibilityLabel(label)
    }

    /// The message in place, editable. Return sends the new text from this point; Escape puts the message back.
    private var editor: some View {
        let shape = RoundedRectangle(cornerRadius: 18, style: .continuous)
        return VStack(alignment: .leading, spacing: 10) {
            ComposerField(text: $draft, height: $height, size: 14.5, color: NSColor(palette.ink), caret: NSColor(palette.gold),
                          maxLines: 10, submit: { Task { await send() } }, cancel: { editing = false })
                .frame(height: height)
            HStack(spacing: 8) {
                Image(systemName: "arrow.uturn.backward").font(.system(size: 10, weight: .semibold)).foregroundStyle(palette.signal)
                Text("Sends from here: this message and everything after it are rewound, and changes to git-tracked files are restored.")
                    .font(AethyrosFont.font(11.5)).foregroundStyle(palette.muted).lineLimit(2).fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 8)
                Button("Cancel") { editing = false }
                    .buttonStyle(.plain).font(AethyrosFont.font(12.5, .medium)).foregroundStyle(palette.muted)
                    .padding(.horizontal, 10).frame(height: 28)
                Button { Task { await send() } } label: {
                    HStack(spacing: 5) {
                        if sending { ProgressView().controlSize(.mini).tint(palette.goldInk) }
                        Text("Send").font(AethyrosFont.font(12.5, .semibold))
                    }
                    .foregroundStyle(palette.goldInk).padding(.horizontal, 14).frame(height: 28)
                    .background(Capsule().fill(palette.gold))
                }
                .buttonStyle(.plain)
                .disabled(sending || draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
        .padding(.horizontal, 14).padding(.top, 11).padding(.bottom, 10)
        .background(shape.fill(palette.card.opacity(palette.dark ? 0.85 : 0.95)))
        .overlay(shape.strokeBorder(palette.gold.opacity(0.55), lineWidth: 1.2))
        .shadow(color: palette.shadow, radius: 14, y: 6)
        .padding(.leading, 60)
        .animation(AethyrosMotion.or(AethyrosMotion.open, reduced: reduced), value: height)
    }

    private func send() async {
        let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, !sending else { return }
        sending = true
        defer { sending = false }
        if await edit(text) { editing = false }
    }
}

/// One small round icon button under a message.
private struct ActionIcon: View {
    let symbol: String
    let palette: AethyrosPalette
    var disabled = false
    let run: () -> Void
    @State private var hover = false
    var body: some View {
        Button(action: run) {
            Image(systemName: symbol).font(.system(size: 11, weight: .medium))
                .foregroundStyle(disabled ? palette.faint.opacity(0.6) : hover ? palette.ink : palette.muted)
                .frame(width: 26, height: 24)
                .background(Capsule().fill(hover && !disabled ? palette.chip : .clear))
                .contentShape(Capsule())
                .contentTransition(.symbolEffect(.replace))
        }
        .buttonStyle(.plain).disabled(disabled)
        .onHover { hover = $0 }
        .animation(AethyrosMotion.hover, value: hover)
    }
}

/// Where a rewound chat stands: what was rewound and restored, and Undo until the chat continues.
struct RewindBanner: View {
    let mark: ChatRewind
    let hidden: Int
    let palette: AethyrosPalette
    let reduced: Bool
    var undo: () -> Void

    private var files: String {
        if mark.session == nil { return "Nothing ran in the engine from there." }
        if !mark.tracked { return "Files were left as they are: this folder is not tracked by git." }
        if mark.files == 0 { return "No file changes to restore." }
        return "Restored \(mark.files) file\(mark.files == 1 ? "" : "s") (+\(mark.additions) −\(mark.deletions))."
    }

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 16, style: .continuous)
        HStack(spacing: 11) {
            Image(systemName: "arrow.uturn.backward.circle").font(.system(size: 15, weight: .medium)).foregroundStyle(palette.signal)
            VStack(alignment: .leading, spacing: 2) {
                Text("Rewound \(hidden) message\(hidden == 1 ? "" : "s")").font(AethyrosFont.font(13, .semibold))
                Text(files + " Your next message continues from here.").font(AethyrosFont.font(11.5)).foregroundStyle(palette.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 8)
            Button(action: undo) {
                Text("Undo").font(AethyrosFont.font(12.5, .semibold)).foregroundStyle(palette.ink)
                    .padding(.horizontal, 13).frame(height: 28)
                    .background(Capsule().strokeBorder(palette.gold.opacity(0.6), lineWidth: 1))
                    .contentShape(Capsule())
            }
            .buttonStyle(.plain)
            .help("Bring the rewound messages and files back")
        }
        .padding(.horizontal, 14).padding(.vertical, 11)
        .background(shape.fill(palette.card.opacity(palette.dark ? 0.6 : 0.85)))
        .overlay(shape.strokeBorder(palette.hairline, lineWidth: 1))
        .transition(.aethyrosRow(reduced: reduced))
    }
}

/// The chat's position rail: one tick per turn, the turns in view drawn bold in gold. Hovering a tick names its message;
/// clicking it scrolls there.
struct ChatRail: View {
    let turns: [TurnRef]
    let visible: Set<String>
    let palette: AethyrosPalette
    let reduced: Bool
    var jump: (String) -> Void
    @State private var hovered: String?

    var body: some View {
        GeometryReader { geo in
            let pitch = min(11, max(3, (geo.size.height - 20) / CGFloat(max(turns.count, 1))))
            VStack(alignment: .trailing, spacing: 0) {
                ForEach(turns, id: \.id) { ref in tick(ref, pitch: pitch) }
            }
            .padding(.vertical, 10).padding(.horizontal, 7)
            .background {
                Capsule().fill(palette.panel.opacity(palette.dark ? 0.55 : 0.7))
                    .overlay(Capsule().strokeBorder(palette.hairline, lineWidth: 1))
                    .opacity(hovered == nil ? 0 : 1)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .trailing)
        }
        .frame(width: 44)
        .animation(AethyrosMotion.or(AethyrosMotion.slide, reduced: reduced), value: visible)
        .animation(AethyrosMotion.hover, value: hovered)
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Chat position")
    }

    private func tick(_ ref: TurnRef, pitch: CGFloat) -> some View {
        let on = visible.contains(ref.id)
        let hot = hovered == ref.id
        return Capsule()
            .fill(hot ? palette.ink : on ? palette.gold : palette.faint.opacity(palette.dark ? 0.5 : 0.45))
            .frame(width: hot ? 20 : on ? 16 : 10, height: hot || on ? 2.5 : 1.5)
            .shadow(color: on && palette.dark ? palette.gold.opacity(0.45) : .clear, radius: 3)
            .frame(width: 22, height: pitch, alignment: .trailing)
            .contentShape(Rectangle())
            .onHover { inside in
                if inside { hovered = ref.id } else if hovered == ref.id { hovered = nil }
            }
            .onTapGesture { jump(ref.id) }
            .overlay(alignment: .trailing) {
                if hot {
                    Text(preview(ref)).font(AethyrosFont.font(11.5, .medium)).foregroundStyle(palette.ink).lineLimit(1)
                        .padding(.horizontal, 10).frame(height: 24)
                        .background(Capsule().fill(palette.card))
                        .overlay(Capsule().strokeBorder(palette.gold.opacity(0.35), lineWidth: 1))
                        .shadow(color: palette.shadow, radius: 8, y: 3)
                        .fixedSize()
                        .offset(x: -34)
                        .allowsHitTesting(false)
                        .transition(.opacity)
                }
            }
            .accessibilityElement()
            .accessibilityLabel(preview(ref))
            .accessibilityAddTraits(.isButton)
            .accessibilityAction { jump(ref.id) }
    }

    private func preview(_ ref: TurnRef) -> String {
        let line = ref.message.split(whereSeparator: \.isNewline).first.map(String.init) ?? ref.message
        return line.count > 46 ? String(line.prefix(45)) + "…" : line
    }
}
