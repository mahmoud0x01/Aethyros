import AppKit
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
    @State private var inspector = InspectorTab.chat
    @State private var inspectorShown = true
    /// The Activity tab's own scroll and filter state survives switching tabs; it lives in the feed view, not here.
    @State private var activityAsk = ""
    @State private var supervisorDraft = ""
    @State private var sendingSupervisor = false
    @State private var focusedDelegate: (task: String, delegate: String)?
    @State private var followOutput = true
    @State private var userScrolling = false
    @State private var composerCollapsed = false
    @State private var composerActivity = 0
    @State private var collapsedProjects = Set(UserDefaults.standard.stringArray(forKey: "aethyros.collapsedProjects") ?? [])
    @State private var picking = false
    @State private var statusShown = false
    /// Bumped to put the caret in the composer.
    @State private var dockFocus = 0
    /// The turns of the open chat that are in view, for the position rail.
    @State private var inView: Set<String> = []
    /// How much of Aethyros's work each reply shows (Settings → Chat).
    @AppStorage(Verbosity.key) private var verbosity: Verbosity = .mid
    @AppStorage(AethyrosAccent.key) private var accent = ""
    @Environment(\.accessibilityReduceMotion) private var reduced
    @Namespace private var glass

    /// The right sidebar's tabs. Activity is an event feed; Aethyros Chat is a conversation with the supervisor; Memory
    /// is the store. Each keeps its own state, so switching never loses where you were.
    enum InspectorTab: String, CaseIterable { case chat = "Chat", activity = "Activity", memory = "Memory" }
    private var p: AethyrosPalette { AethyrosPalette(dark: dark, accent: accent) }
    private let sideWidth: CGFloat = 250
    private let inspectorWidth: CGFloat = 340
    private var workerOutput: String? {
        guard let id = model.liveDuo, model.activeChat?.shown.last?.address != "aethyros" else { return nil }
        return id
    }
    private var outputRevision: String {
        guard let ref = model.activeChat?.shown.last else { return "" }
        return "\(ref.id)|\(model.duoLive[ref.id]?.seq ?? 0)|\(model.turns[ref.id]?.status ?? "")"
    }
    /// The open chat's last turn, when the worker delegated any of it to subagents: what the dock under the composer
    /// shows. Read from the turn's own trace, so it survives reopening the chat while the work runs.
    private var liveDelegates: (task: String, delegates: [DuoLive.Delegate])? {
        guard let id = workerOutput, let live = model.duoLive[id], !live.delegates.isEmpty else { return nil }
        return (id, live.delegates)
    }

    var body: some View {
        GeometryReader { geo in
            let w = geo.size.width
            let docked = w >= 1180
            let showInspector = docked && inspectorShown && focusedDelegate == nil
            let gutter = max(sideWidth, showInspector ? inspectorWidth : 0)
            let windowCentered = w - 2 * gutter - 56 >= 460
            let room = windowCentered ? w - 2 * gutter - 56 : w - sideWidth - (showInspector ? inspectorWidth : 0) - 48
            // The composer rests at 620 and grows with what you type, evenly on both sides, up to the chat column's
            // text (780 less its padding) or the room there is; past that the text wraps and the dock grows taller.
            let dockWidth = max(min(620, room), 380)
            let dockWide = max(min(840, room), 380)
            ZStack(alignment: .bottom) {
                AethyrosAmbient(palette: p).ignoresSafeArea()
                HStack(spacing: 0) {
                    sidebar.frame(width: sideWidth)
                    Group {
                        if let focus = focusedDelegate, let delegate = model.duoLive[focus.task]?.delegates.first(where: { $0.id == focus.delegate }) {
                            AethyrosDelegateFocus(task: focus.task, delegate: delegate, store: store, palette: p) {
                                withAnimation(AethyrosMotion.or(AethyrosMotion.slide, reduced: reduced)) { focusedDelegate = nil }
                            }
                        } else { conversation }
                    }.frame(maxWidth: .infinity)
                    if showInspector { inspectorPanel.frame(width: inspectorWidth).transition(.move(edge: .trailing).combined(with: .opacity)) }
                }
                .padding(.top, 40)
                if !docked && inspectorShown && model.activeChat != nil && focusedDelegate == nil {
                    inspectorPanel.frame(width: inspectorWidth).padding(.top, 40)
                        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .trailing)
                        .shadow(color: .black.opacity(0.2), radius: 30, x: -8).transition(.move(edge: .trailing))
                }
                // The composer: centred on the window when the side panels leave room, otherwise on the chat column.
                if focusedDelegate == nil {
                    if composerCollapsed {
                        Button {
                            composerActivity += 1
                            composerCollapsed = false
                            dockFocus += 1
                        } label: {
                            AethyrosMark(size: 24, ink: p.signal).frame(width: 50, height: 50)
                                .background(Circle().fill(p.card)).overlay(Circle().strokeBorder(p.signal.opacity(0.45)))
                        }.buttonStyle(.plain).help("Open composer").accessibilityLabel("Open composer")
                            .matchedGeometryEffect(id: "composer", in: glass)
                            .frame(maxWidth: .infinity, alignment: .trailing)
                            .padding(.trailing, (showInspector ? inspectorWidth : 0) + 32).padding(.bottom, 20)
                    } else {
                        VStack(spacing: 8) {
                            AethyrosDock(model: model, store: store, palette: p, text: $text, options: $options, width: dockWidth, wide: dockWide,
                                         focus: dockFocus)
                                .matchedGeometryEffect(id: "composer", in: glass)
                            if let live = liveDelegates {
                                AethyrosSubagentDock(delegates: live.delegates, palette: p, reduced: reduced) { id, session in
                                    withAnimation(AethyrosMotion.or(AethyrosMotion.slide, reduced: reduced)) { focusedDelegate = (live.task, id) }
                                    _ = session
                                }
                                .frame(width: dockWidth)
                                .transition(.opacity.combined(with: .move(edge: .bottom)))
                            }
                        }
                        .padding(.bottom, 18)
                        .offset(x: windowCentered ? 0 : (sideWidth - (showInspector ? inspectorWidth : 0)) / 2)
                        .animation(AethyrosMotion.or(AethyrosMotion.open, reduced: reduced), value: liveDelegates?.delegates.count)
                    }
                }
                header(width: w).frame(maxHeight: .infinity, alignment: .top)
            }
            .animation(AethyrosMotion.or(AethyrosMotion.slide, reduced: reduced), value: showInspector)
        }
        .foregroundStyle(p.ink)
        .tint(p.gold)
        .ignoresSafeArea(.container, edges: .top)
        .task(id: store.connected) { await poll() }
        .task(id: "\(workerOutput ?? "")|\(composerActivity)") {
            guard let id = workerOutput else { composerCollapsed = false; return }
            try? await Task.sleep(for: .seconds(60))
            guard !Task.isCancelled, workerOutput == id else { return }
            composerCollapsed = true
        }
        .animation(AethyrosMotion.or(AethyrosMotion.open, reduced: reduced), value: composerCollapsed)
        .onChange(of: text) { _, _ in composerActivity += 1 }
        .onChange(of: dockFocus) { _, _ in composerCollapsed = false; composerActivity += 1 }
        .onChange(of: model.attachments) { _, _ in composerCollapsed = false; composerActivity += 1 }
        .onChange(of: model.selectedID) { _, _ in Task { await model.refreshSelected(store) } }
        .onChange(of: model.activeChatID) { _, _ in
            // A chat keeps the mode it was last used in.
            if let last = model.activeChat?.shown.last(where: { $0.address != "aethyros" }) {
                options.strategy = last.direct == true ? .direct : .aethyros
            }
            supervisorDraft = ""
            focusedDelegate = nil
            followOutput = true
            composerCollapsed = false
            composerActivity += 1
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
            Button { model.newChat(); revealProject(model.currentProject); dockFocus += 1 } label: {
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
            Menu {
                Button("Open Folder…", action: pickProject)
                Divider()
                Button("No project") { startProject(nil) }
                ForEach(model.knownProjects, id: \.self) { path in
                    Button { startProject(path) } label: { Label(projectName(path), systemImage: path == model.currentProject ? "checkmark" : "folder") }
                        .help(path)
                }
            } label: {
                Label(projectName(model.currentProject), systemImage: "folder")
                    .font(AethyrosFont.font(12, .medium)).lineLimit(1).truncationMode(.middle)
            }
            .menuStyle(.borderlessButton).foregroundStyle(p.muted).padding(.top, 7).padding(.horizontal, 6)
            .accessibilityLabel("Project for a new chat")
            .help(model.currentProject ?? "Choose a project folder for a new chat")
            Text("Projects").font(AethyrosFont.font(12, .medium)).foregroundStyle(p.faint).padding(.top, 18).padding(.bottom, 6).padding(.horizontal, 6)
            ScrollView {
                VStack(spacing: 8) {
                    ForEach(model.knownProjects, id: \.self) { path in projectGroup(path) }
                    if model.chats.contains(where: { $0.project == nil }) { projectGroup(nil) }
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

    private func projectName(_ path: String?) -> String {
        path.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "No project"
    }

    private func startProject(_ path: String?) {
        model.newChat(in: path)
        revealProject(path)
        dockFocus += 1
    }

    private func revealProject(_ path: String?) {
        collapsedProjects.remove(path ?? "")
        UserDefaults.standard.set(Array(collapsedProjects), forKey: "aethyros.collapsedProjects")
    }

    private func pickProject() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.prompt = "Open Project"
        if let path = model.currentProject { panel.directoryURL = URL(fileURLWithPath: path) }
        guard panel.runModal() == .OK, let url = panel.url?.resolvingSymlinksInPath().standardizedFileURL else { return }
        let path = url.path(percentEncoded: false)
        let home = FileManager.default.homeDirectoryForCurrentUser.resolvingSymlinksInPath().path(percentEncoded: false)
        guard path != home, !home.hasPrefix(path.hasSuffix("/") ? path : path + "/"), path != SessionStore.aethyrosWorkspace() else {
            model.error = "Choose a specific project folder."
            return
        }
        startProject(path)
    }

    private func projectGroup(_ path: String?) -> some View {
        let key = path ?? ""
        let open = !collapsedProjects.contains(key)
        return VStack(alignment: .leading, spacing: 3) {
            HStack(spacing: 3) {
                Button {
                    if open { collapsedProjects.insert(key) } else { collapsedProjects.remove(key) }
                    UserDefaults.standard.set(Array(collapsedProjects), forKey: "aethyros.collapsedProjects")
                } label: {
                    HStack(spacing: 7) {
                        Image(systemName: open ? "chevron.down" : "chevron.right").font(.system(size: 9, weight: .semibold)).frame(width: 11)
                        Image(systemName: path == nil ? "tray" : "folder").font(.system(size: 12))
                        Text(projectName(path)).font(AethyrosFont.font(12.5, .semibold)).lineLimit(1).truncationMode(.middle)
                        Spacer(minLength: 0)
                    }.contentShape(Rectangle())
                }
                .buttonStyle(.plain).foregroundStyle(p.muted).padding(.vertical, 6)
                .accessibilityLabel("\(open ? "Collapse" : "Expand") \(projectName(path))")
                .help(path ?? "Chats without a project folder")
                iconButton("plus", "New chat in \(projectName(path))") { startProject(path) }
            }.padding(.leading, 5)
            if open {
                ForEach(model.chats.filter { $0.project == path }) { chat in chatRow(chat).padding(.leading, 10) }
            }
        }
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
                            if ref.address != "aethyros" || model.duoLive[ref.id]?.hasWorkerActivity == true {
                                turnView(ref, index: index).id(ref.id)
                                .onScrollVisibilityChange(threshold: 0.01) { shown in
                                    if shown { inView.insert(ref.id) } else { inView.remove(ref.id) }
                                }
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
                    Color.clear.frame(height: composerCollapsed ? 80 : 190).id("bottom")
                }
                .frame(maxWidth: 780)
                .padding(.horizontal, 28).padding(.top, 34)
                // The position rail sits in its own gutter, clear of the messages.
                .padding(.trailing, (model.activeChat?.shown.count ?? 0) > 1 ? 30 : 0)
                .frame(maxWidth: .infinity)
                .animation(AethyrosMotion.or(AethyrosMotion.open, reduced: reduced), value: model.activeChat?.rewind)
            }
            .scrollIndicators(.never)
            .onScrollPhaseChange { _, phase in
                userScrolling = phase == .interacting || phase == .decelerating
                // Leaving the bottom is the user taking over: stop following until the chat is back at the end.
                if userScrolling { followOutput = false }
            }
            .onScrollGeometryChange(for: Bool.self) { geometry in
                geometry.contentSize.height - geometry.visibleRect.maxY <= 56
            } action: { _, nearBottom in
                // Only a real return to the end resumes following, so streaming output never yanks a reader back.
                if nearBottom { followOutput = true }
            }
            .overlay(alignment: .trailing) {
                if let chat = model.activeChat, chat.shown.filter({ $0.address != "aethyros" }).count > 1 {
                    ChatRail(turns: chat.shown.filter { $0.address != "aethyros" }, visible: inView, palette: p, reduced: reduced) { id in
                        followOutput = false
                        withAnimation(AethyrosMotion.or(AethyrosMotion.slide, reduced: reduced)) { reader.scrollTo(id, anchor: .top) }
                    }
                    .padding(.trailing, 12).padding(.top, 24).padding(.bottom, 170)
                    .transition(.opacity)
                }
            }
            .onChange(of: model.activeChat?.shown.count) { _, _ in
                if followOutput { withAnimation(.easeOut(duration: 0.3)) { reader.scrollTo("bottom", anchor: .bottom) } }
            }
            .onChange(of: model.activeChatID) { _, _ in inView = []; followOutput = true; reader.scrollTo("bottom", anchor: .bottom) }
            .onChange(of: outputRevision) { _, _ in
                if followOutput && !userScrolling { reader.scrollTo("bottom", anchor: .bottom) }
            }
            .overlay(alignment: .bottomTrailing) {
                if !followOutput && workerOutput != nil {
                    Button {
                        followOutput = true
                        reader.scrollTo("bottom", anchor: .bottom)
                    } label: { Label("Latest", systemImage: "arrow.down").font(AethyrosFont.font(12, .medium)) }
                    .buttonStyle(.bordered).padding(.trailing, 22).padding(.bottom, composerCollapsed ? 76 : 174)
                }
            }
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
            if ref.address != "aethyros" { UserMessage(ref: ref, palette: p, locked: locked, reduced: reduced,
                        rewind: {
                            Task {
                                // The rewound message goes back into the composer, ready to send again or change.
                                if await model.rewind(store, to: index) { text = ref.message; dockFocus += 1 }
                            }
                        },
                        edit: { newText in await model.edit(store, at: index, text: newText) }) }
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
            .onTapGesture { model.select(id); inspector = .chat; inspectorShown = true }
            ForEach(live.delegates) { delegate in
                AethyrosDelegateCard(delegate: delegate, palette: p, reduced: reduced) {
                    withAnimation(AethyrosMotion.or(AethyrosMotion.slide, reduced: reduced)) { focusedDelegate = (id, delegate.id) }
                }
                .transition(.aethyrosRow(reduced: reduced))
            }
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
            switch inspector {
            case .memory:
                ScrollView { MemoryPane(store: store, accent: p.gold).padding(.top, 4) }.scrollIndicators(.never)
            case .activity:
                activityTab
            case .chat:
                supervisorChat
            }
        }
        .padding(14)
        .background {
            RoundedRectangle(cornerRadius: 26, style: .continuous).fill(p.panel.opacity(dark ? 0.6 : 0.55))
                .aethyrosGlass(RoundedRectangle(cornerRadius: 26, style: .continuous), dark: dark)
        }
        .padding(.trailing, 12).padding(.bottom, 12).padding(.top, 4)
    }

    /// The Activity tab: the open turn's event feed and a composer to ask Aethyros about it. The feed is rebuilt from
    /// the trace every render (it is cheap and always current); the tab keeps its own filter and expansion state.
    private var activityTab: some View {
        let id = model.selectedID ?? model.activeChat?.shown.last(where: { $0.strategy == "duo" })?.id
        let live = id.flatMap { model.duoLive[$0] } ?? DuoLive()
        return VStack(alignment: .leading, spacing: 9) {
            AethyrosActivityFeed(live: live,
                                 running: id.map { ref in model.turns[ref].map { !$0.terminal } ?? false } ?? false,
                                 palette: p, reduced: reduced,
                                 ask: { question in
                                     activityAsk = question
                                     Task { await sendSupervisorText(question) }
                                 },
                                 openDelegate: { key in
                                     if let id, let delegate = live.delegates.first(where: { $0.id == key }) {
                                         withAnimation(AethyrosMotion.or(AethyrosMotion.slide, reduced: reduced)) { focusedDelegate = (id, delegate.id) }
                                     }
                                 })
                .frame(maxHeight: .infinity)
            HStack(alignment: .bottom, spacing: 8) {
                TextField("Ask about the activity", text: $activityAsk, axis: .vertical)
                    .textFieldStyle(.plain).lineLimit(1...4).font(AethyrosFont.font(13))
                Button { let draft = activityAsk; Task { await sendSupervisorText(draft); if activityAsk == draft { activityAsk = "" } } } label: {
                    Image(systemName: "arrow.up").font(.system(size: 12, weight: .semibold))
                        .frame(width: 26, height: 26).background(Circle().fill(p.gold)).foregroundStyle(p.goldInk)
                }
                .buttonStyle(.plain).accessibilityLabel("Ask Aethyros about the activity")
                .disabled(activityAsk.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || sendingSupervisor)
            }
            .padding(8).background(RoundedRectangle(cornerRadius: 12).fill(p.card))
            .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(p.hairline))
        }
    }

    private var supervisorChat: some View {
        let messages = model.supervisorMessages
        let directRunning = model.liveDuo != nil && model.activeChat?.shown.last?.direct == true
        let working = model.activeChat?.shown.reversed().contains { ref in
            if model.duoLive[ref.id]?.active.contains(where: { $0.lens == "chat" }) == true { return true }
            return ref.address == "aethyros" && model.turns[ref.id]?.terminal == false
        } ?? false
        return VStack(alignment: .leading, spacing: 9) {
            ScrollViewReader { reader in
                ScrollView {
                    VStack(alignment: .leading, spacing: 12) {
                        if messages.isEmpty {
                            Text("Ask about the worker’s progress, decisions, or next step.")
                                .font(AethyrosFont.font(13)).foregroundStyle(p.muted)
                                .frame(maxWidth: .infinity, alignment: .leading).padding(.top, 10)
                        }
                        ForEach(messages) { message in
                            VStack(alignment: .leading, spacing: 4) {
                                Text(message.fromUser ? "You" : "Aethyros")
                                    .font(AethyrosFont.font(11.5, .semibold)).foregroundStyle(message.fromUser ? p.muted : p.signal)
                                Text(DuoSession.markdown(message.text)).font(AethyrosFont.font(13))
                                    .textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                            }
                            .padding(9).frame(maxWidth: .infinity, alignment: .leading)
                            .background(RoundedRectangle(cornerRadius: 10).fill(message.fromUser ? p.chip.opacity(0.65) : p.card))
                        }
                        if working { ProgressView("Aethyros is replying…").controlSize(.small).font(.footnote).foregroundStyle(p.muted) }
                        Color.clear.frame(height: 1).id("supervisor-bottom")
                    }
                }
                .defaultScrollAnchor(.bottom).scrollIndicators(.never)
                .onChange(of: messages.last?.id) { _, _ in reader.scrollTo("supervisor-bottom", anchor: .bottom) }
            }
            if directRunning {
                Text("Aethyros can answer when the Direct turn finishes.").font(.footnote).foregroundStyle(p.muted)
            }
            HStack(alignment: .bottom, spacing: 8) {
                TextField("Message Aethyros", text: $supervisorDraft, axis: .vertical)
                    .textFieldStyle(.plain).lineLimit(1...5).font(AethyrosFont.font(13))
                Button { Task { await sendSupervisor() } } label: {
                    Image(systemName: "arrow.up").font(.system(size: 12, weight: .semibold))
                        .frame(width: 26, height: 26).background(Circle().fill(p.gold)).foregroundStyle(p.goldInk)
                }
                .buttonStyle(.plain).accessibilityLabel("Send to Aethyros")
                .disabled(supervisorDraft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || directRunning || working || sendingSupervisor || model.submitting)
            }
            .padding(8).background(RoundedRectangle(cornerRadius: 12).fill(p.card))
            .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(p.hairline))
        }
        .frame(maxHeight: .infinity)
    }

    private func sendSupervisor() async {
        let draft = supervisorDraft
        guard !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        if await sendSupervisorText(draft), supervisorDraft == draft { supervisorDraft = "" }
    }

    /// Sends a message to Aethyros, from either supervisor composer (the chat, or an Activity card's "Ask"). One path,
    /// one guard, so both wait the same way while Aethyros is replying.
    private func sendSupervisorText(_ text: String) async -> Bool {
        guard !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty, !sendingSupervisor else { return false }
        sendingSupervisor = true
        defer { sendingSupervisor = false }
        return await model.send(store, text: text, options: options, supervisor: true)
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
                        beside: beside(id), palette: p, reduced: reduced)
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
    let palette: AethyrosPalette
    var body: some View {
        let p = palette
        let dark = p.dark
        ZStack {
            p.canvas
            Canvas { context, size in
                let blobs: [(CGPoint, CGFloat, Color, Double)] = [
                    (CGPoint(x: size.width * 0.14, y: size.height * 0.18), 0.42, p.gold, dark ? 0.10 : 0.20),
                    (CGPoint(x: size.width * 0.86, y: size.height * 0.14), 0.38, p.signal, dark ? 0.07 : 0.14),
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
