import SwiftUI

/// The Aethyros window. The chat is the centre: each message runs the worker in the chat's engine session, either under
/// Aethyros (its brain watches, steps in, remembers and learns) or Direct (the worker alone). The sidebar
/// holds the chats and the live status of the system; the inspector shows Aethyros's work on the selected turn and memory.
struct AethyrosWorkspace: View {
    let store: SessionStore
    @Binding var dark: Bool
    @Binding var settings: Bool
    @State private var model = AethyrosModel()
    @State private var text = ""
    @State private var options = ChatOptions()
    @State private var inspector = InspectorTab.aethyros
    @State private var inspectorShown = true
    @State private var picking = false
    @State private var statusShown = false
    /// Bumped to put the caret in the composer.
    @State private var dockFocus = 0
    /// The turns of the open chat that are in view, for the position rail.
    @State private var inView: Set<String> = []
    /// How much of Aethyros's work each reply shows (Settings → Chat).
    @AppStorage(Verbosity.key) private var verbosity: Verbosity = .mid
    @Environment(\.accessibilityReduceMotion) private var reduced
    @Namespace private var glass

    enum InspectorTab: String, CaseIterable { case aethyros = "Aethyros", memory = "Memory" }
    private var p: AethyrosPalette { AethyrosPalette(dark: dark) }
    private let sideWidth: CGFloat = 250
    private let inspectorWidth: CGFloat = 340

    var body: some View {
        GeometryReader { geo in
            let w = geo.size.width
            let docked = w >= 1180
            let showInspector = docked && inspectorShown
            let gutter = max(sideWidth, showInspector ? inspectorWidth : 0)
            let windowCentered = w - 2 * gutter - 56 >= 460
            let room = windowCentered ? w - 2 * gutter - 56 : w - sideWidth - (showInspector ? inspectorWidth : 0) - 48
            // The composer rests at 620 and grows with what you type, evenly on both sides, up to the chat column's
            // text (780 less its padding) or the room there is; past that the text wraps and the dock grows taller.
            let dockWidth = max(min(620, room), 380)
            let dockWide = max(min(840, room), 380)
            ZStack(alignment: .bottom) {
                AethyrosAmbient(dark: dark).ignoresSafeArea()
                HStack(spacing: 0) {
                    sidebar.frame(width: sideWidth)
                    conversation.frame(maxWidth: .infinity)
                    if showInspector { inspectorPanel.frame(width: inspectorWidth).transition(.move(edge: .trailing).combined(with: .opacity)) }
                }
                .padding(.top, 40)
                if !docked && inspectorShown && model.selectedID != nil {
                    inspectorPanel.frame(width: inspectorWidth).padding(.top, 40)
                        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .trailing)
                        .shadow(color: .black.opacity(0.2), radius: 30, x: -8).transition(.move(edge: .trailing))
                }
                // The composer: centred on the window when the side panels leave room, otherwise on the chat column.
                AethyrosDock(model: model, store: store, palette: p, text: $text, options: $options, width: dockWidth, wide: dockWide,
                             focus: dockFocus)
                    .padding(.bottom, 18)
                    .offset(x: windowCentered ? 0 : (sideWidth - (showInspector ? inspectorWidth : 0)) / 2)
                header(width: w).frame(maxHeight: .infinity, alignment: .top)
            }
            .animation(AethyrosMotion.or(AethyrosMotion.slide, reduced: reduced), value: showInspector)
        }
        .foregroundStyle(p.ink)
        .tint(p.gold)
        .ignoresSafeArea(.container, edges: .top)
        .task(id: store.connected) { await poll() }
        .onChange(of: model.selectedID) { _, _ in Task { await model.refreshSelected(store) } }
        .onChange(of: model.activeChatID) { _, _ in
            // A chat keeps the mode it was last used in.
            if let last = model.activeChat?.shown.last { options.strategy = last.direct == true ? .direct : .aethyros }
        }
        .onChange(of: verbosity) { _, _ in Task { await model.refreshTurns(store) } }
        .onReceive(NotificationCenter.default.publisher(for: .aethyrosNewChat)) { _ in model.newChat() }
    }

    private func poll() async {
        guard store.connected else { return }
        await model.refreshSystem(store)
        await model.refreshTurns(store)
        var tick = 0
        while !Task.isCancelled {
            let live = model.activeChat?.turns.contains {
                model.turns[$0.id].map { !$0.terminal } ?? true || model.duoLive[$0.id]?.learningActive == true } ?? false
            await model.refreshSelected(store)
            if live || !model.available { await model.refreshTurns(store) }
            // While a turn runs its thinking and reply stream in: read the trace often.
            try? await Task.sleep(for: live ? .milliseconds(400) : .seconds(3))
            tick += 1
            // The status indicator: every 3 s at rest, every 4 s while a turn runs.
            if !live || tick % 10 == 0 || !model.available { await model.refreshSystem(store) }
        }
    }

    // MARK: - Header (title bar row)

    private func header(width: CGFloat) -> some View {
        HStack(spacing: 10) {
            Spacer().frame(width: 72)
            Spacer()
            Button { picking = true } label: {
                HStack(spacing: 7) {
                    Circle().fill(store.model == nil ? p.alert : p.gold).frame(width: 7, height: 7)
                    if let m = store.model {
                        Text(providerName(m.providerID)).font(AethyrosFont.font(12.5, .medium)).foregroundStyle(p.muted)
                        Text("/").font(AethyrosFont.font(12.5)).foregroundStyle(p.faint)
                        Text(modelName(m)).font(AethyrosFont.font(12.5, .semibold)).lineLimit(1)
                    } else {
                        Text("Choose provider / model").font(AethyrosFont.font(12.5, .semibold))
                    }
                    Image(systemName: "chevron.down").font(.system(size: 9, weight: .semibold)).foregroundStyle(p.faint)
                }
                .padding(.horizontal, 12).frame(height: 28)
                .aethyrosGlass(Capsule(), dark: dark, interactive: true)
            }
            .buttonStyle(.plain)
            .popover(isPresented: $picking, arrowEdge: .bottom) {
                AethyrosModelPicker(store: store, palette: p, selection: Binding(get: { store.model }, set: { store.model = $0 }),
                                  addProvider: { picking = false; settings = true }, close: { picking = false })
            }
            .help("The worker's model: it does the task. Aethyros's brain model is in Settings.")
            Spacer()
            HStack(spacing: 6) {
                iconButton(dark ? "moon" : "sun.max", "Toggle appearance") { withAnimation { dark.toggle() } }
                iconButton("gearshape", "Settings") { settings = true }
                iconButton("sidebar.right", inspectorShown ? "Hide inspector" : "Show inspector") { inspectorShown.toggle() }
            }
            .padding(.trailing, 14)
        }
        .frame(height: 40)
    }

    private func iconButton(_ symbol: String, _ label: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: symbol).font(.system(size: 13)).frame(width: 30, height: 28).contentShape(Rectangle())
        }.buttonStyle(.plain).foregroundStyle(p.muted).accessibilityLabel(label).help(label)
    }

    private func providerName(_ id: String) -> String { store.providers.first { $0.id == id }?.name ?? id }
    private func modelName(_ m: ModelReference) -> String {
        store.providers.first { $0.id == m.providerID }?.models[m.modelID]?.name ?? m.modelID
    }

    // MARK: - Sidebar

    private var sidebar: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 10) {
                AethyrosMark(size: 22, ink: p.gold)
                Wordmark(size: 15, palette: p)
            }
            .padding(.top, 8).padding(.horizontal, 8)
            Button { model.newChat() } label: {
                HStack(spacing: 8) {
                    Image(systemName: "plus").font(.system(size: 12, weight: .bold))
                    Text("New chat").font(AethyrosFont.font(14, .semibold))
                    Spacer()
                    Text("⌘N").font(AethyrosFont.font(11, .medium)).opacity(0.55)
                }
                .foregroundStyle(p.goldInk).padding(.horizontal, 14).frame(height: 40)
                .background(Capsule().fill(p.gold))
            }
            .buttonStyle(.plain).padding(.top, 18)
            Text("Chats").font(AethyrosFont.font(12, .medium)).foregroundStyle(p.faint).padding(.top, 22).padding(.bottom, 8).padding(.horizontal, 6)
            ScrollView {
                VStack(spacing: 4) {
                    if model.chats.isEmpty {
                        Text("Your chats appear here.").font(AethyrosFont.font(13)).foregroundStyle(p.muted).padding(.horizontal, 6)
                    }
                    ForEach(model.chats) { chat in chatRow(chat) }
                }
            }
            .scrollIndicators(.never)
            Spacer(minLength: 10)
            statusIndicator
        }
        .padding(12)
        .background {
            RoundedRectangle(cornerRadius: 26, style: .continuous).fill(p.panel.opacity(dark ? 0.6 : 0.55))
                .aethyrosGlass(RoundedRectangle(cornerRadius: 26, style: .continuous), dark: dark)
        }
        .padding(.leading, 12).padding(.bottom, 12).padding(.top, 4)
    }

    private func chatRow(_ chat: AethyrosChat) -> some View {
        let selected = model.activeChatID == chat.id
        let running = chat.shown.last.flatMap { model.turns[$0.id] }.map { !$0.terminal } ?? false
        return Button { model.openChat(chat.id, store: store) } label: {
            HStack(spacing: 9) {
                Circle().fill(running ? p.gold : (selected ? p.ink : p.faint.opacity(0.5))).frame(width: 6, height: 6)
                VStack(alignment: .leading, spacing: 1) {
                    Text(chat.title).font(AethyrosFont.font(13.5, selected ? .medium : .regular)).lineLimit(1)
                    Text("\(chat.shown.count) message\(chat.shown.count == 1 ? "" : "s") · \(chat.updated.formatted(.relative(presentation: .named)))"
                         + (chat.shown.last?.direct == true ? " · Direct" : "") + (chat.rewind != nil ? " · Rewound" : ""))
                        .font(AethyrosFont.font(11)).foregroundStyle(p.faint).lineLimit(1)
                }
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 12).frame(height: 48)
            .background {
                if selected {
                    RoundedRectangle(cornerRadius: 16, style: .continuous).fill(p.card.opacity(dark ? 0.55 : 0.9))
                        .aethyrosGlass(RoundedRectangle(cornerRadius: 16, style: .continuous), dark: dark)
                        .matchedGeometryEffect(id: "chat", in: glass)
                }
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .contextMenu { Button("Delete chat", role: .destructive) { model.deleteChat(chat.id) } }
        .animation(AethyrosMotion.or(AethyrosMotion.slide, reduced: reduced), value: model.activeChatID)
    }

    /// The live status of the system, checked every few seconds: the Aethyros Engine, the Aethyros service, its
    /// database and the memory tools the worker and the brain use. One line; the parts on click.
    private var statusIndicator: some View {
        let health = model.systemHealth(engineConnected: store.connected)
        let tint: Color = health.level == .up ? p.gold : health.level == .degraded ? p.amber : p.alert
        return Button { statusShown.toggle() } label: {
            HStack(spacing: 8) {
                StatusDot(color: tint, live: health.level == .up && health.busy, reduced: reduced)
                VStack(alignment: .leading, spacing: 1) {
                    Text(health.title).font(AethyrosFont.font(12.5, .semibold)).foregroundStyle(health.level == .up ? p.ink : tint)
                    Text(health.detail).font(AethyrosFont.font(11)).foregroundStyle(p.faint).lineLimit(1)
                }
                Spacer(minLength: 0)
                Image(systemName: "chevron.up").font(.system(size: 9, weight: .semibold)).foregroundStyle(p.faint)
            }
            .padding(.horizontal, 12).frame(height: 46)
            .background(RoundedRectangle(cornerRadius: 16, style: .continuous).fill(p.card.opacity(dark ? 0.4 : 0.75)))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        // Above the button (arrow on the popover's bottom edge, as the context ring's popover), its arrow on the button's right part so the card stays inside the window's left edge: the button is at
        // the bottom-left of the window, and a popover beside it ran off the bottom edge. The
        // rows are laid out as name over note so that a long reason wraps instead of being cut, and use the system's
        // semantic text styles because the popover sits on the system material, not on the app's background.
        .popover(isPresented: $statusShown, attachmentAnchor: .point(UnitPoint(x: 0.82, y: 0)), arrowEdge: .bottom) {
            VStack(alignment: .leading, spacing: 12) {
                Text("System").font(AethyrosFont.font(13, .semibold)).foregroundStyle(.primary)
                ForEach(health.parts, id: \.name) { part in
                    HStack(alignment: .firstTextBaseline, spacing: 9) {
                        Circle().fill(part.state == "up" ? p.gold : part.state == "off" ? Color.secondary : part.state == "unknown" ? p.amber : p.alert)
                            .frame(width: 7, height: 7)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(part.name).font(AethyrosFont.font(12.5)).foregroundStyle(.primary)
                            Text(part.note).font(AethyrosFont.font(11.5)).foregroundStyle(.secondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
                if let checked = model.healthChecked {
                    Text("Checked \(checked.formatted(.relative(presentation: .named)))").font(AethyrosFont.font(11)).foregroundStyle(.secondary)
                }
            }
            .padding(14).frame(width: 320, alignment: .leading).fixedSize(horizontal: false, vertical: true)
        }
    }

    // MARK: - Conversation

    private var conversation: some View {
        ScrollViewReader { reader in
            ScrollView {
                // Eager, not lazy. A chat holds tens of turns, each of very different height (long replies, tool cards,
                // thinking that folds). A LazyVStack builds the turns above the viewport only when scrolling up reaches
                // them, measures them against its estimate, and moves the content to compensate; with rows that settle
                // their height after appearing (animated growth, state restored on re-creation) that correction fed back
                // into itself and the main thread spun in layout until macOS reported the app as hung. Laid out once,
                // scrolling is only a translation.
                VStack(alignment: .leading, spacing: 22) {
                    if let chat = model.activeChat {
                        ForEach(Array(chat.shown.enumerated()), id: \.element.id) { index, ref in
                            turnView(ref, index: index).id(ref.id)
                                .onScrollVisibilityChange(threshold: 0.01) { shown in
                                    if shown { inView.insert(ref.id) } else { inView.remove(ref.id) }
                                }
                        }
                        if let mark = chat.rewind {
                            RewindBanner(mark: mark, hidden: chat.turns.count - mark.index, palette: p, reduced: reduced) {
                                Task { await model.undoRewind(store) }
                            }
                        }
                    } else {
                        emptyState
                    }
                    Color.clear.frame(height: 190).id("bottom")
                }
                .frame(maxWidth: 780)
                .padding(.horizontal, 28).padding(.top, 34)
                // The position rail sits in its own gutter, clear of the messages.
                .padding(.trailing, (model.activeChat?.shown.count ?? 0) > 1 ? 30 : 0)
                .frame(maxWidth: .infinity)
                .animation(AethyrosMotion.or(AethyrosMotion.open, reduced: reduced), value: model.activeChat?.rewind)
            }
            .scrollIndicators(.never)
            .overlay(alignment: .trailing) {
                if let chat = model.activeChat, chat.shown.count > 1 {
                    ChatRail(turns: chat.shown, visible: inView, palette: p, reduced: reduced) { id in
                        withAnimation(AethyrosMotion.or(AethyrosMotion.slide, reduced: reduced)) { reader.scrollTo(id, anchor: .top) }
                    }
                    .padding(.trailing, 12).padding(.top, 24).padding(.bottom, 170)
                    .transition(.opacity)
                }
            }
            .onChange(of: model.activeChat?.shown.count) { _, _ in withAnimation(.easeOut(duration: 0.3)) { reader.scrollTo("bottom", anchor: .bottom) } }
            .onChange(of: model.activeChatID) { _, _ in inView = []; reader.scrollTo("bottom", anchor: .bottom) }
        }
    }

    private var emptyState: some View {
        VStack(alignment: .center, spacing: 0) {
            AethyrosMark(size: 46, ink: p.gold).padding(.top, 70)
            Wordmark(size: 30, tagline: true, palette: p).padding(.top, 22)
            Rectangle().fill(p.gold.opacity(0.35)).frame(width: 420, height: 1).padding(.vertical, 26)
            Text("Beyond conventional inference.").font(AethyrosFont.font(26, .regular)).tracking(-0.3)
            Text("Give the worker a task. Aethyros watches in the background, steps in when it should, and remembers what each session teaches.")
                .font(AethyrosFont.font(14)).foregroundStyle(p.muted).multilineTextAlignment(.center).lineSpacing(3)
                .frame(maxWidth: 520).padding(.top, 12)
            HStack(spacing: 12) {
                suggestion("Investigate a project", "Investigate the project in ", symbol: "folder")
                suggestion("Fix a failing test", "Find out why this test fails and fix it: ", symbol: "wrench.and.screwdriver")
                suggestion("Plan a change", "Plan how to add ", symbol: "list.bullet.rectangle")
            }
            .padding(.top, 34)
        }
        .frame(maxWidth: .infinity)
    }

    private func suggestion(_ title: String, _ prompt: String, symbol: String) -> some View {
        Button { text = prompt; dockFocus += 1 } label: {
            VStack(alignment: .leading, spacing: 8) {
                Image(systemName: symbol).font(.system(size: 13, weight: .medium)).foregroundStyle(p.gold)
                Text(title).font(AethyrosFont.font(14, .medium))
                Text(prompt + "…").font(AethyrosFont.font(12)).foregroundStyle(p.muted).lineLimit(2).multilineTextAlignment(.leading)
            }
            .padding(14).frame(maxWidth: .infinity, minHeight: 104, alignment: .topLeading)
            .background(RoundedRectangle(cornerRadius: 18, style: .continuous).fill(p.card.opacity(dark ? 0.6 : 0.85)))
            .overlay(RoundedRectangle(cornerRadius: 18, style: .continuous).strokeBorder(p.hairline, lineWidth: 1))
        }.buttonStyle(.plain)
    }

    @ViewBuilder private func turnView(_ ref: TurnRef, index: Int) -> some View {
        let locked = model.submitting || (model.activeChat?.turns.contains { model.turns[$0.id].map { !$0.terminal } ?? false } ?? false)
        VStack(alignment: .leading, spacing: 12) {
            UserMessage(ref: ref, palette: p, locked: locked, reduced: reduced,
                        rewind: {
                            Task {
                                // The rewound message goes back into the composer, ready to send again or change.
                                if await model.rewind(store, to: index) { text = ref.message; dockFocus += 1 }
                            }
                        },
                        edit: { newText in await model.edit(store, at: index, text: newText) })
            if ref.strategy == "duo" { duoTurn(ref, index: index) } else { earlierTurn(ref.id) }
        }
    }

    /// A turn from before Aethyros mode (an analysis or comparison run): its answer, or why there was none.
    private func earlierTurn(_ id: String) -> some View {
        let turn = model.turns[id]
        return VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Text("Earlier answer").font(AethyrosFont.font(12.5, .semibold)).foregroundStyle(p.muted)
                Spacer(minLength: 4)
                if let turn { statusChip(turn) }
            }
            if let answer = turn?.answer {
                Text(DuoSession.markdown(answer)).font(AethyrosFont.font(15)).lineSpacing(4).textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
            } else if let turn, turn.terminal {
                Text(failureLine(turn)).font(AethyrosFont.font(14)).foregroundStyle(p.muted)
            }
        }
        .padding(.leading, 14)
        .overlay(alignment: .leading) { Capsule().fill(p.hairline).frame(width: 2) }
    }

    /// A worker turn: no answer box. The worker's session flows in the chat (thinking, tools, edits, replies)
    /// and Aethyros appears in it only where it stepped in or answered you; its background work is in the panel.
    private func duoTurn(_ ref: TurnRef, index: Int) -> some View {
        let id = ref.id
        let turn = model.turns[id]
        let live = model.duoLive[id] ?? DuoLive()
        // Released in the trace counts as finished, and a turn not read yet is not shown as working (a turn just sent has
        // its summary at once), so a reopened chat does not show "working" while it loads.
        let running = live.reviewed == nil && (turn.map { !$0.terminal } ?? false)
        let direct = ref.direct == true || live.direct
        let selected = model.selectedID == id
        let level = verbosity
        let growth = "\(turn?.status ?? "")|\(live.seq)|\(level.rawValue)"
        return VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 8) {
                if ref.address == "aethyros" {
                    AethyrosMark(size: 18, ink: p.gold)
                } else {
                    ZStack {
                        Circle().strokeBorder(p.muted.opacity(0.55), lineWidth: 1.2)
                        Text("W").font(AethyrosFont.font(9.5, .semibold)).foregroundStyle(p.muted)
                    }
                    .frame(width: 18, height: 18)
                }
                Text(ref.address == "aethyros" ? "Aethyros" : "Worker").font(AethyrosFont.font(12.5, .semibold))
                if let m = ref.model, ref.address != "aethyros" {
                    Text(m.split(separator: "/").last.map { String($0).trimmingCharacters(in: .whitespaces) } ?? m)
                        .font(AethyrosFont.font(11.5)).foregroundStyle(p.faint).lineLimit(1)
                }
                if direct {
                    Text("Direct").font(AethyrosFont.font(10.5, .semibold)).foregroundStyle(p.muted)
                        .padding(.horizontal, 7).frame(height: 18).background(Capsule().fill(p.chip))
                }
                Spacer(minLength: 4)
                if running && !live.active.isEmpty {
                    HStack(spacing: 5) {
                        AethyrosOrb(mode: .investigating, palette: p, reduced: reduced).frame(width: 16, height: 16)
                        Text("Aethyros is looking into \(live.active.count == 1 ? "something" : "\(live.active.count) things")")
                            .font(AethyrosFont.font(11.5)).foregroundStyle(p.muted)
                    }
                    .transition(.opacity)
                }
                if let turn { statusChip(turn) }
            }
            .contentShape(Rectangle())
            .onTapGesture { model.select(id); inspector = .aethyros; inspectorShown = true }
            let retry: () -> Void = {
                // The same message again, from where it was sent: the chat rewinds to it and sends it once more.
                Task { _ = await model.edit(store, at: index, text: ref.message) }
            }
            DuoSession(live: live, verbosity: level, running: running, pause: model.duoPause(id),
                       permissions: model.duoPermissions(id), palette: p, reduced: reduced,
                       steer: { action, text in Task { await model.steer(store, id, action, text) } },
                       answer: { ask, rows in Task { await model.answerAsk(store, id, ask, rows) } },
                       retry: index == (model.activeChat?.shown.count ?? 0) - 1 ? retry : nil,
                       changeModel: { picking = true }, settings: { settings = true })
            if let turn, turn.terminal {
                // A turn that ended on a failure shows the failure card, not the stand-in answer.
                if let answer = turn.answer, !live.hasReply, live.failures.isEmpty || !answer.hasPrefix("The worker stopped before") {
                    Text(DuoSession.markdown(answer)).font(AethyrosFont.font(15)).lineSpacing(4).textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true).transition(.aethyrosRow(reduced: reduced))
                } else if turn.answer == nil, turn.status == "FAILED", live.failures.isEmpty {
                    // A failure the trace did not classify (the run itself broke): the same card, from the task's status.
                    FailureCard(failure: DuoLive.Failure(kind: "unknown", title: "This run failed",
                                                         message: (turn.stop ?? "").replacingOccurrences(of: "_", with: " ")),
                                final: true, palette: p, reduced: reduced,
                                retry: index == (model.activeChat?.shown.count ?? 0) - 1 ? retry : nil, changeModel: { picking = true })
                        .transition(.aethyrosRow(reduced: reduced))
                } else if turn.answer == nil, turn.status != "COMPLETED" {
                    Text(failureLine(turn)).font(AethyrosFont.font(14)).foregroundStyle(p.muted).transition(.aethyrosRow(reduced: reduced))
                }
                if level != .low {
                    ForEach(Array(turn.uncertainties.filter { u in !live.failures.values.contains { !$0.title.isEmpty && u.hasPrefix($0.title) } }.enumerated()), id: \.offset) { _, item in
                        HStack(alignment: .top, spacing: 7) {
                            Image(systemName: "exclamationmark.circle").font(.system(size: 11)).foregroundStyle(p.amber).padding(.top, 2)
                            Text(item).font(AethyrosFont.font(12.5)).foregroundStyle(p.muted)
                        }
                    }
                }
            }
        }
        .padding(.leading, 14)
        .overlay(alignment: .leading) {
            Capsule().fill(selected ? p.gold.opacity(0.75) : p.hairline).frame(width: 2)
        }
        .animation(AethyrosMotion.hover, value: selected)
        .animation(AethyrosMotion.or(AethyrosMotion.open, reduced: reduced), value: growth)
    }

    private func failureLine(_ turn: TurnSummary) -> String {
        switch (turn.status, turn.stop) {
        case ("BUDGET_EXCEEDED", "time_limit"): return "Stopped at the time limit while the model was still working."
        case ("BUDGET_EXCEEDED", _): return "Held back: a budget ran out before the answer was ready."
        case ("CANCELLED", _): return "Stopped."
        case ("FAILED", let reason?): return "This run failed (\(reason.replacingOccurrences(of: "_", with: " ")))."
        case ("FAILED", _): return "This run failed."
        default: return "No answer was released."
        }
    }

    private func statusChip(_ turn: TurnSummary) -> some View {
        let (label, fill, ink): (String, Color, Color) = {
            switch turn.status {
            case "COMPLETED": return ("Released", p.gold, p.goldInk)
            case "NEEDS_USER_INPUT": return ("Needs input", p.amber.opacity(0.2), p.ink)
            case "BUDGET_EXCEEDED": return (turn.stop == "time_limit" ? "Time limit" : "Over budget", p.alert.opacity(0.14), p.alert)
            case "FAILED": return ("Failed", p.alert.opacity(0.14), p.alert)
            case "CANCELLED": return ("Stopped", p.chip, p.muted)
            default: return ("Working", p.chip, p.ink)
            }
        }()
        return Text(label).font(AethyrosFont.font(11, .semibold)).foregroundStyle(ink).lineLimit(1)
            .padding(.horizontal, 9).frame(height: 22).background(Capsule().fill(fill))
    }

    // MARK: - Inspector

    private var inspectorPanel: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 4) {
                ForEach(InspectorTab.allCases, id: \.self) { tab in
                    Button { withAnimation(AethyrosMotion.or(AethyrosMotion.slide, reduced: reduced)) { inspector = tab } } label: {
                        Text(tab.rawValue).font(AethyrosFont.font(13, .medium)).frame(maxWidth: .infinity).frame(height: 30)
                            .foregroundStyle(inspector == tab ? p.goldInk : p.muted)
                            .background {
                                if inspector == tab { Capsule().fill(p.gold).matchedGeometryEffect(id: "inspector", in: glass) }
                            }
                    }.buttonStyle(.plain)
                }
            }
            .padding(4).background(Capsule().fill(p.chip.opacity(0.7)))
            ScrollView {
                switch inspector {
                case .aethyros: aethyrosInspector
                case .memory: MemoryPane(store: store, accent: p.gold).padding(.top, 4)
                }
            }
            .scrollIndicators(.never)
        }
        .padding(14)
        .background {
            RoundedRectangle(cornerRadius: 26, style: .continuous).fill(p.panel.opacity(dark ? 0.6 : 0.55))
                .aethyrosGlass(RoundedRectangle(cornerRadius: 26, style: .continuous), dark: dark)
        }
        .padding(.trailing, 12).padding(.bottom, 12).padding(.top, 4)
    }

    /// The message before `id`, when Aethyros was still learning from it as `id` started.
    private func beside(_ id: String) -> BesideLearning? {
        guard let chat = model.activeChat, let index = chat.shown.firstIndex(where: { $0.id == id }), index > 0,
              model.duoLive[id]?.learningBeside != nil else { return nil }
        let previous = chat.shown[index - 1]
        let learning = model.duoLive[previous.id]?.learning
        return BesideLearning(message: previous.message, learning: learning, active: model.duoLive[previous.id]?.learningActive ?? false)
    }

    @ViewBuilder private var aethyrosInspector: some View {
        if let id = model.selectedID, let ref = model.activeChat?.turns.first(where: { $0.id == id }), ref.strategy == "duo" {
            AethyrosPanel(live: model.duoLive[id] ?? DuoLive(), running: model.duoLive[id]?.reviewed == nil && (model.turns[id].map { !$0.terminal } ?? false),
                        brain: "Brain: " + (AethyrosBrain.current.modelID.split(separator: "/").last.map(String.init) ?? AethyrosBrain.current.modelID)
                            + (model.duoLive[id]?.brainVariant.map { " · \(ReasoningLevel.title($0))" } ?? ""),
                        worker: ref.model, beside: beside(id), palette: p, reduced: reduced)
                .padding(.top, 2)
        } else {
            VStack(alignment: .leading, spacing: 10) {
                AethyrosOrb(mode: .resting, palette: p, reduced: reduced).frame(width: 46, height: 46)
                Text("Select a turn to see what Aethyros did while the worker ran: what it checked, where it stepped in, what it recalled and what it learned.")
                    .font(AethyrosFont.font(13)).foregroundStyle(p.muted)
            }
            .padding(.top, 6)
        }
    }
}

/// A soft, static field of warm light behind the glass, so the panels refract something. Drawn once; no animation.
struct AethyrosAmbient: View {
    let dark: Bool
    var body: some View {
        let p = AethyrosPalette(dark: dark)
        ZStack {
            p.canvas
            Canvas { context, size in
                let blobs: [(CGPoint, CGFloat, Color, Double)] = [
                    (CGPoint(x: size.width * 0.14, y: size.height * 0.18), 0.42, Color(hex: 0xD4B26A), dark ? 0.10 : 0.20),
                    (CGPoint(x: size.width * 0.86, y: size.height * 0.14), 0.38, Color(hex: 0xC9A35A), dark ? 0.07 : 0.14),
                    (CGPoint(x: size.width * 0.74, y: size.height * 0.94), 0.46, Color(hex: 0x8C7A5B), dark ? 0.10 : 0.12),
                    (CGPoint(x: size.width * 0.3, y: size.height * 0.96), 0.36, Color(hex: 0xE8D7B0), dark ? 0.05 : 0.22),
                ]
                for (center, scale, color, opacity) in blobs {
                    let r = max(size.width, size.height) * scale
                    let rect = CGRect(x: center.x - r, y: center.y - r, width: r * 2, height: r * 2)
                    context.fill(Path(ellipseIn: rect), with: .radialGradient(Gradient(colors: [color.opacity(opacity), color.opacity(0)]),
                                                                            center: center, startRadius: 0, endRadius: r))
                }
            }
            .drawingGroup()
        }
        .allowsHitTesting(false)
    }
}

/// The status dot: steady when the system is fine, a slow ring while Aethyros is working, no timer under Reduce Motion.
struct StatusDot: View {
    let color: Color
    let live: Bool
    let reduced: Bool
    @State private var on = false
    var body: some View {
        Circle().fill(color).frame(width: 8, height: 8)
            .overlay {
                if live && !reduced {
                    Circle().stroke(color.opacity(0.5), lineWidth: 3).scaleEffect(on ? 2 : 1).opacity(on ? 0 : 1)
                        .onAppear { withAnimation(.easeOut(duration: 1.4).repeatForever(autoreverses: false)) { on = true } }
                        .onDisappear { on = false }
                }
            }
    }
}

/// A small breathing dot for work in progress (no timer when Reduce Motion is on).
struct PulseDot: View {
    let color: Color
    let reduced: Bool
    @State private var on = false
    var body: some View {
        Circle().fill(color).frame(width: 8, height: 8)
            .overlay(Circle().stroke(color.opacity(0.5), lineWidth: 3).scaleEffect(on ? 2 : 1).opacity(on ? 0 : 1))
            .onAppear { if !reduced { withAnimation(.easeOut(duration: 1.1).repeatForever(autoreverses: false)) { on = true } } }
    }
}
