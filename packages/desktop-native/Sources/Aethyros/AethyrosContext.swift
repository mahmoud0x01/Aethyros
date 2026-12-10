import SwiftUI

// the permission mode (ask, or full access) and the chat's context: how full it is, compaction on demand and
// automatically before a message once it passes the chosen share of the model's window.

/// Ask: each file change, command and browser action waits for you on its card. Full access: all of them are approved.
enum AethyrosPermissions {
    static let key = "aethyros.permissionMode"
    static var mode: String { UserDefaults.standard.string(forKey: key) == "full" ? "full" : "ask" }
}

/// The share of the model's context window at which Aethyros compacts the chat before the next message (0: never).
enum AethyrosCompaction {
    static let key = "aethyros.compactAt"
    static let choices: [(Double, String)] = [(0, "Off"), (0.7, "70%"), (0.8, "80%"), (0.9, "90%")]
    static var threshold: Double {
        guard UserDefaults.standard.object(forKey: key) != nil else { return 0.8 }
        let value = UserDefaults.standard.double(forKey: key)
        return choices.contains { $0.0 == value } ? value : 0.8
    }
}

extension AethyrosModel {
    /// The open chat's last turn.
    private var lastTurnID: String? { activeChat?.shown.last?.id }

    /// How full the open chat's context is: the running turn's own reports first, else what was read for the chat.
    var contextNow: ContextUse? {
        if let id = lastTurnID, let live = duoLive[id]?.context { return live }
        return activeChatID.flatMap { chatContext[$0] }
    }

    var compactingNow: Bool {
        if let id = lastTurnID, duoLive[id]?.compacting == true { return true }
        return compactingChat != nil && compactingChat == activeChatID
    }

    /// The mode for the next message, and for the running turn at once.
    func setPermissionMode(_ store: SessionStore, _ mode: String) async {
        UserDefaults.standard.set(mode, forKey: AethyrosPermissions.key)
        guard let id = liveDuo else { return }
        do {
            _ = try await raw(store, "v1/tasks/\(id)/control", method: "POST",
                              body: JSONSerialization.data(withJSONObject: ["action": "permission_mode", "mode": mode]))
            await refreshStream(store, id)
        } catch {
            self.error = "The running turn kept its mode: " + error.localizedDescription
        }
    }

    /// Reads how full the open chat's context is (after a turn ends, or when the chat is opened).
    func refreshContext(_ store: SessionStore) async {
        guard let chat = activeChatID, let id = lastTurnID, liveDuo == nil else { return }
        guard let reply = try? await json(store, "v1/tasks/\(id)/context"), reply["session"]?.string != nil else { return }
        chatContext[chat] = ContextUse(used: reply["used"]?.int ?? 0, limit: reply["limit"]?.int, compactAt: AethyrosCompaction.threshold)
    }

    /// Compact now: the chat's session is summarized, so the next message starts with a small context.
    func compactChat(_ store: SessionStore) async {
        guard let chat = activeChatID, let id = lastTurnID, liveDuo == nil, compactingChat == nil else { return }
        compactingChat = chat
        defer { compactingChat = nil }
        do {
            let reply = try JSONDecoder().decode(JSONValue.self, from: await raw(store, "v1/tasks/\(id)/compact", method: "POST"))
            chatContext[chat] = ContextUse(used: reply["after"]?.int ?? 0, limit: reply["limit"]?.int, compactAt: AethyrosCompaction.threshold)
            await refreshStream(store, id)
        } catch {
            self.error = "Could not compact this chat: " + error.localizedDescription
        }
    }
}

/// The permission mode in the composer: a shield that turns amber for full access.
struct PermissionToggle: View {
    @Bindable var model: AethyrosModel
    let store: SessionStore
    let palette: AethyrosPalette
    let fg: Color
    let well: Color
    @AppStorage(AethyrosPermissions.key) private var mode = "ask"
    @State private var hovered = false

    var body: some View {
        let full = mode == "full"
        Button {
            let next = full ? "ask" : "full"
            withAnimation(AethyrosMotion.hover) { mode = next }
            Task { await model.setPermissionMode(store, next) }
        } label: {
            HStack(spacing: 5) {
                Image(systemName: full ? "bolt.shield.fill" : "checkmark.shield").font(.system(size: 11.5, weight: .semibold))
                    .contentTransition(.symbolEffect(.replace))
                Text(full ? "Full access" : "Ask").font(AethyrosFont.font(11.5, .semibold))
            }
            .foregroundStyle(full ? palette.amber : fg.opacity(0.62))
            .padding(.horizontal, 9).frame(height: 26)
            .background(Capsule().fill(full ? palette.amber.opacity(0.14) : well))
            .overlay(Capsule().strokeBorder(full ? palette.amber.opacity(0.45) : .clear, lineWidth: 1))
            .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .help(full ? "Full access: the worker's commands, file edits and browser actions run without asking. Click to ask first again."
                   : "Ask: commands, file edits and browser actions wait for your OK on their card. Click for full access.")
        .accessibilityLabel(full ? "Permission mode: full access" : "Permission mode: ask")
    }
}

/// How full the chat's context is: a ring that warms as it fills; it opens to the numbers and "Compact now".
struct ContextGauge: View {
    @Bindable var model: AethyrosModel
    let store: SessionStore
    let palette: AethyrosPalette
    let fg: Color
    let well: Color
    let reduced: Bool
    @State private var open = false
    @AppStorage(AethyrosCompaction.key) private var threshold = 0.8

    private var use: ContextUse? { model.contextNow }
    private var share: Double { use?.share ?? 0 }
    private var tint: Color {
        let at = threshold > 0 ? threshold : 0.8
        return share >= at ? palette.alert : share >= at - 0.15 ? palette.amber : palette.gold
    }

    var body: some View {
        Button { open.toggle() } label: {
            ZStack {
                if model.compactingNow {
                    Spinner(color: palette.gold, active: true).frame(width: 16, height: 16)
                } else {
                    ProgressRing(value: share, color: tint, track: fg.opacity(0.14), width: 2.4, reduced: reduced).frame(width: 16, height: 16)
                }
            }
            .frame(width: 30, height: 26).background(Capsule().fill(well)).contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .help(use.map { u in u.limit.map { "Context: \(Int((share * 100).rounded()))% of \(ContextUse.tokens($0)) tokens" } ?? "Context: \(ContextUse.tokens(u.used)) tokens" } ?? "Context: nothing yet")
        .accessibilityLabel("Context \(Int((share * 100).rounded())) percent full")
        .popover(isPresented: $open, arrowEdge: .bottom) { card }
        .task(id: model.activeChat?.shown.last?.id) { await model.refreshContext(store) }
        .onChange(of: model.liveDuo) { _, live in if live == nil { Task { await model.refreshContext(store) } } }
    }

    /// The popover sits on the system's own popover material, not on the app's background, so its text and track use the
    /// system's semantic styles (readable in light and dark whatever the app's own theme is); only the tint stays the app's.
    private var card: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .firstTextBaseline) {
                Text("Context").font(AethyrosFont.font(13, .semibold)).foregroundStyle(.primary)
                Spacer()
                Text(use?.limit != nil ? "\(Int((share * 100).rounded()))%" : "—")
                    .font(.system(size: 22, weight: .semibold, design: .rounded)).foregroundStyle(tint)
                    .contentTransition(.numericText())
            }
            GeometryReader { geo in
                ZStack(alignment: .leading) {
                    Capsule().fill(Color.primary.opacity(0.12))
                    Capsule().fill(LinearGradient(colors: [palette.gold, tint], startPoint: .leading, endPoint: .trailing))
                        .frame(width: max(6, geo.size.width * share))
                    if threshold > 0 {
                        Rectangle().fill(Color.primary.opacity(0.55)).frame(width: 1.5, height: 12)
                            .offset(x: geo.size.width * threshold - 0.75)
                    }
                }
            }
            .frame(height: 8)
            if let use {
                Text(use.limit.map { "\(ContextUse.tokens(use.used)) of \(ContextUse.tokens($0)) tokens in the conversation" }
                     ?? "\(ContextUse.tokens(use.used)) tokens in the conversation")
                    .font(AethyrosFont.font(12)).foregroundStyle(.primary)
            } else {
                Text("Nothing in this chat's context yet.").font(AethyrosFont.font(12)).foregroundStyle(.secondary)
            }
            Text(threshold > 0 ? "Aethyros compacts the conversation once it passes \(Int(threshold * 100))%, before your next message: earlier turns become a summary and the work goes on with room to think."
                               : "Automatic compaction is off. The engine still compacts on its own if the window fills up.")
                .font(AethyrosFont.font(11.5)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            HStack {
                Picker("Compact at", selection: $threshold) {
                    ForEach(AethyrosCompaction.choices, id: \.0) { value, title in Text(title).tag(value) }
                }
                .pickerStyle(.segmented).labelsHidden().frame(width: 200)
                Spacer()
                Button {
                    Task { await model.compactChat(store) }
                } label: {
                    HStack(spacing: 6) {
                        if model.compactingNow { ProgressView().controlSize(.small) }
                        Text(model.compactingNow ? "Compacting…" : "Compact now")
                    }
                }
                .disabled(model.liveDuo != nil || model.compactingNow || (use?.used ?? 0) == 0)
                .help(model.liveDuo != nil ? "Compaction waits until the running turn ends" : "Summarize this chat now")
            }
        }
        .padding(16).frame(width: 360)
    }
}
