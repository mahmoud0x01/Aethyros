import AppKit
import CoreText
import SwiftUI

/// Aethyros is the whole app: one window, the Aethyros workspace. The Aethyros Engine and the Aethyros service run
/// underneath; every chat message is an Aethyros task.
@main
struct AethyrosApp: App {
    @NSApplicationDelegateAdaptor(AethyrosDelegate.self) private var delegate
    @State private var store: SessionStore = SessionStore()
    @AppStorage("aethyros.dark") private var dark = true
    @State private var settings = false

    var body: some Scene {
        Window("Aethyros", id: "aethyros") {
            AethyrosWorkspace(store: store, dark: $dark, settings: $settings)
                .preferredColorScheme(dark ? .dark : .light)
                .frame(minWidth: 860, minHeight: 600)
                .task {
                    delegate.store = store
                    #if AETHYROS_DIAGNOSTICS
                    AethyrosDiagnostics.report("WINDOW_MOUNTED")
                    #endif
                    await store.connect()
                }
                .sheet(isPresented: $settings) { AethyrosSettings(store: store, dark: $dark) { settings = false } }
        }
        .defaultSize(width: 1440, height: 900)
        .windowStyle(.hiddenTitleBar)
        .commands {
            CommandGroup(replacing: .newItem) {
                Button("New Chat") { NotificationCenter.default.post(name: .aethyrosNewChat, object: nil) }.keyboardShortcut("n")
            }
            CommandGroup(replacing: .appSettings) {
                Button("Settings…") { settings = true }.keyboardShortcut(",")
            }
        }
    }
}

extension Notification.Name { static let aethyrosNewChat = Notification.Name("aethyros.newChat") }

@MainActor final class AethyrosDelegate: NSObject, NSApplicationDelegate {
    var store: SessionStore?
    func applicationDidFinishLaunching(_ notification: Notification) {}
    #if AETHYROS_DIAGNOSTICS
    func applicationDidBecomeActive(_ notification: Notification) { AethyrosDiagnostics.report("QA_ACTIVE") }
    #endif
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func applicationWillTerminate(_ notification: Notification) { store?.stop() }
}

// MARK: - Model picker

/// provider / model, grouped by connected provider, searchable.
struct AethyrosModelPicker: View {
    let store: SessionStore
    let palette: AethyrosPalette
    @Binding var selection: ModelReference?
    var allowNone: String? = nil
    let addProvider: () -> Void
    let close: () -> Void
    @State private var query = ""
    @FocusState private var focused: Bool

    private var groups: [(ProviderInfo, [ModelChoice])] {
        let q = query.trimmingCharacters(in: .whitespaces)
        return store.providers.filter { store.connectedProviderIDs.contains($0.id) }.compactMap { provider in
            let models = provider.models.map { ModelChoice(reference: .init(providerID: provider.id, modelID: $0.key), title: $0.value.name, limit: $0.value.limit?.context,
                                                           variants: ReasoningLevel.ordered($0.value.variants.map { Array($0.keys) } ?? [])) }
                .filter { q.isEmpty || $0.title.localizedCaseInsensitiveContains(q) || $0.reference.modelID.localizedCaseInsensitiveContains(q)
                    || provider.name.localizedCaseInsensitiveContains(q) || provider.id.localizedCaseInsensitiveContains(q) }
                .sorted { $0.title.localizedStandardCompare($1.title) == .orderedAscending }
            return models.isEmpty ? nil : (provider, models)
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 8) {
                Image(systemName: "magnifyingglass").foregroundStyle(palette.muted)
                TextField("Search providers and models", text: $query).textFieldStyle(.plain).focused($focused)
                if store.providerCatalogStatus == .ready || !store.connectedProviderIDs.isEmpty {
                    Text("\(store.connectedProviderIDs.count) providers").font(AethyrosFont.font(11)).foregroundStyle(palette.faint)
                }
            }
            .font(AethyrosFont.font(14)).padding(.horizontal, 14).frame(height: 44)
            Divider().opacity(0.5)
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 2, pinnedViews: [.sectionHeaders]) {
                    if let allowNone {
                        row(title: allowNone, detail: "", selected: selection == nil) { selection = nil; close() }
                    }
                    ForEach(groups, id: \.0.id) { provider, models in
                        Section {
                            ForEach(models) { model in
                                row(title: model.title, detail: model.limit.map { "\($0 >= 1000 ? "\($0 / 1000)k" : "\($0)") ctx" } ?? "",
                                    subtitle: "\(provider.id) / \(model.reference.modelID)", selected: selection == model.reference) {
                                    selection = model.reference; close()
                                }
                            }
                        } header: {
                            HStack {
                                Text(provider.name).font(AethyrosFont.font(12, .semibold))
                                Text(provider.id).font(.system(size: 10, design: .monospaced)).foregroundStyle(palette.faint)
                                Spacer()
                                Text("\(models.count)").font(AethyrosFont.font(11)).foregroundStyle(palette.faint)
                            }
                            .padding(.horizontal, 14).padding(.vertical, 6).background(palette.panel)
                        }
                    }
                    if groups.isEmpty {
                        VStack(alignment: .leading, spacing: 10) {
                            switch store.providerCatalogStatus {
                            case .idle, .loading:
                                ProgressView(store.connected ? "Loading providers…" : "Starting the engine…").controlSize(.small)
                            case .failed:
                                Text("Couldn’t load providers.")
                                Button("Retry") { store.refreshProviders(force: true) }.buttonStyle(.bordered)
                            case .ready:
                                Text(query.isEmpty ? "No connected providers have models." : "No models match “\(query)”.")
                            }
                        }
                        .font(AethyrosFont.font(13)).foregroundStyle(palette.muted).padding(16)
                    }
                }
            }
            Divider().opacity(0.5)
            Button(action: addProvider) {
                Label("Add a provider…", systemImage: "plus").font(AethyrosFont.font(13, .medium)).frame(maxWidth: .infinity, alignment: .leading)
            }.buttonStyle(.plain).padding(.horizontal, 14).frame(height: 40)
        }
        .frame(width: 420, height: 480)
        .background(palette.panel)
        .onAppear { focused = true; store.refreshProviders() }
    }

    private func row(title: String, detail: String, subtitle: String = "", selected: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 10) {
                Image(systemName: selected ? "checkmark.circle.fill" : "circle").foregroundStyle(selected ? palette.signal : palette.faint).font(.system(size: 13))
                VStack(alignment: .leading, spacing: 1) {
                    Text(title).font(AethyrosFont.font(13.5, .medium)).lineLimit(1)
                    if !subtitle.isEmpty { Text(subtitle).font(.system(size: 10.5, design: .monospaced)).foregroundStyle(palette.faint).lineLimit(1) }
                }
                Spacer()
                Text(detail).font(AethyrosFont.font(11)).foregroundStyle(palette.faint)
            }
            .padding(.horizontal, 14).padding(.vertical, 6).contentShape(Rectangle())
        }.buttonStyle(.plain)
    }
}

// MARK: - Settings

struct AethyrosSettings: View {
    @Bindable var store: SessionStore
    @Binding var dark: Bool
    let done: () -> Void
    @State private var search = ""
    @State private var keys: [String: String] = [:]
    /// Read when the sheet opens, not in the initializer: the sheet's content is rebuilt whenever the window updates.
    @State private var custom: [CustomProvider] = []
    /// The one engine provider whose key field is open (a key field per provider made the sheet slow to open).
    @State private var connecting: String?
    @State private var newName = ""
    @State private var newURL = ""
    @State private var newKey = ""
    @State private var working = false
    @State private var status: String?
    @AppStorage(Verbosity.key) private var verbosity: Verbosity = .mid
    @AppStorage(AethyrosBrain.key) private var brainRaw = ""
    @AppStorage(AethyrosAttention.parallelKey) private var parallel = 2
    @AppStorage(AethyrosAttention.depthKey) private var depth = "balanced"
    @AppStorage(AethyrosCompaction.key) private var compactAt = 0.8
    @AppStorage(AethyrosPermissions.key) private var permissionMode = "ask"
    @State private var pickingBrain = false
    @State private var settingsTab = "General"
    @AppStorage(AethyrosAccent.key) private var accent = ""

    private var brainName: String {
        let brain = AethyrosBrain.decode(brainRaw)
        let name = store.providers.first { $0.id == brain.providerID }?.models[brain.modelID]?.name ?? brain.modelID
        return "\(name)  ·  \(brain.providerID)"
    }

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
            Picker("Settings section", selection: $settingsTab) {
                ForEach(["General", "Appearance", "Skills"], id: \.self) { Text($0).tag($0) }
            }.pickerStyle(.segmented).labelsHidden().padding(.horizontal, 22).padding(.top, 12)
            if settingsTab == "Skills" {
                AethyrosSkillsSettings(store: store)
            } else if settingsTab == "Appearance" {
                Form {
                    Section("Appearance") { Toggle("Dark appearance", isOn: $dark) }
                    Section("Accent color") {
                        HStack(spacing: 12) {
                            ForEach(AethyrosAccent.presets, id: \.0) { name, value in
                                Button { accent = value } label: {
                                    Circle().fill(Color(hex: UInt32(value, radix: 16) ?? 0xD4B26A))
                                        .frame(width: 26, height: 26)
                                        .overlay {
                                            if accent == value { Circle().strokeBorder(.primary, lineWidth: 2).padding(-3) }
                                        }
                                }.buttonStyle(.plain).help(name).accessibilityLabel(name)
                            }
                        }.padding(.vertical, 4)
                        ColorPicker("Custom accent", selection: Binding(get: {
                            Color(hex: UInt32(accent, radix: 16) ?? 0xD4B26A)
                        }, set: { color in
                            guard let rgb = NSColor(color).usingColorSpace(.sRGB) else { return }
                            accent = String(format: "%02X%02X%02X", Int((rgb.redComponent * 255).rounded()),
                                            Int((rgb.greenComponent * 255).rounded()), Int((rgb.blueComponent * 255).rounded()))
                        }), supportsOpacity: false)
                    }
                }.formStyle(.grouped)
            } else {
            Form {
                Section {
                    HStack {
                        Text("Brain model")
                        Spacer()
                        Button { pickingBrain = true } label: {
                            HStack(spacing: 6) {
                                Text(brainName).lineLimit(1)
                                Image(systemName: "chevron.up.chevron.down").font(.system(size: 10))
                            }
                        }
                        .popover(isPresented: $pickingBrain, arrowEdge: .bottom) {
                            AethyrosModelPicker(store: store, palette: AethyrosPalette(dark: dark),
                                              selection: Binding(get: { AethyrosBrain.decode(brainRaw) },
                                                                 set: { brainRaw = $0.map(AethyrosBrain.encode) ?? "" }),
                                              addProvider: { pickingBrain = false }, close: { pickingBrain = false })
                        }
                    }
                    if !brainRaw.isEmpty {
                        Button("Reset to Ergo (default)") { brainRaw = "" }
                    }
                } header: { Text("Aethyros brain") } footer: {
                    Text("In Aethyros mode your chat model is the worker; this model is Aethyros's brain. It watches the worker's steps, steps in only when it is stuck, unsupported, over budget or about to answer, and can pause and instruct it. Pick a different, reliable model from the worker.")
                }
                Section {
                    Stepper(value: $parallel, in: 1...4) {
                        HStack {
                            Text("Parallel investigations")
                            Spacer()
                            Text("\(parallel)").monospacedDigit().foregroundStyle(.secondary)
                        }
                    }
                    Picker("Investigation depth", selection: $depth) {
                        ForEach(AethyrosAttention.depths, id: \.0) { item in Text(item.1).tag(item.0) }
                    }
                    .pickerStyle(.segmented)
                    Picker("Compact the context at", selection: $compactAt) {
                        ForEach(AethyrosCompaction.choices, id: \.0) { value, title in Text(title).tag(value) }
                    }
                    .pickerStyle(.segmented)
                    Picker("Permissions", selection: $permissionMode) {
                        Text("Ask").tag("ask")
                        Text("Full access").tag("full")
                    }
                    .pickerStyle(.segmented)
                } header: { Text("Aethyros's attention") } footer: {
                    Text("How many background investigations Aethyros's brain runs at once, and how long each may take (\(AethyrosAttention.summary(depth)); more for failures after the worker's edits, less for minor ones). Minor failures, like a web page that returned 404, are noted but not investigated unless they keep happening. Fewer and quicker investigations keep Aethyros in step with the worker and spend fewer tokens. A chat whose context passes the chosen share of the model's window is compacted before your next message. Full access runs the worker's commands and edits without asking.")
                }
                Section {
                    Picker("Detail in replies", selection: $verbosity) {
                        ForEach(Verbosity.allCases) { level in Text(level.title).tag(level) }
                    }
                    .pickerStyle(.segmented)
                } header: { Text("Chat") } footer: {
                    VStack(alignment: .leading, spacing: 3) {
                        ForEach(Verbosity.allCases) { level in
                            Text("\(level.title): \(level.summary)").fontWeight(level == verbosity ? .semibold : .regular)
                        }
                        Text("Every level runs the same work; only what a reply shows changes. High shows Aethyros's own steps, not the model's private reasoning.")
                            .padding(.top, 2)
                    }
                }
                Section {
                    TextField("Name", text: $newName, prompt: Text("Numes"))
                    TextField("Base URL", text: $newURL, prompt: Text("https://api.example.com/v1"))
                    SecureField("API key", text: $newKey)
                    HStack {
                        if let status { Text(status).font(.footnote).foregroundStyle(.secondary).lineLimit(2) }
                        Spacer()
                        if working { ProgressView().controlSize(.small) }
                        Button("Add provider") { Task { await add() } }
                            .disabled(working || newName.isEmpty || newURL.isEmpty || newKey.isEmpty)
                    }
                } header: { Text("Add an OpenAI-compatible provider") } footer: {
                    Text("Aethyros reads the provider's own model list (GET /models) and registers it with the engine. The key goes to the engine's credential store, not to Aethyros's files.")
                }
                if !custom.isEmpty {
                    Section("Providers added by Aethyros") {
                        ForEach(custom) { provider in
                            HStack {
                                VStack(alignment: .leading) {
                                    Text(provider.name).fontWeight(.medium)
                                    Text("\(provider.id) · \(provider.models.count) models · \(provider.baseURL)").font(.footnote).foregroundStyle(.secondary).lineLimit(1)
                                }
                                Spacer()
                                Button("Remove") { remove(provider) }
                            }
                        }
                    }
                }
                Section {
                    TextField("Search providers", text: $search)
                    ForEach(engineRows) { provider in providerRow(provider) }
                } header: { Text("Engine providers") } footer: {
                    let hidden = store.providers.count - store.connectedProviderIDs.count
                    if search.trimmingCharacters(in: .whitespaces).isEmpty && hidden > 0 {
                        Text("\(hidden) more providers can be connected. Search for one by name to add its key.")
                    } else if engineRows.count >= Self.searchLimit {
                        Text("Showing the first \(Self.searchLimit) matches. Type more of the name to narrow it down.")
                    }
                }
            }
            .formStyle(.grouped)
            }
            }
            .navigationTitle("Aethyros settings")
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done", action: done).keyboardShortcut(.defaultAction) } }
        }
        .frame(width: 600, height: 640)
        .task { custom = AethyrosProviders.load() }
    }

    private static let searchLimit = 25

    /// Connected providers always; the rest of the engine catalog only when searched for, and at most
    /// a page of matches. A grouped Form is not lazy, so listing the whole catalog built every row at once.
    private var engineRows: [ProviderInfo] {
        let q = search.trimmingCharacters(in: .whitespaces)
        let connected = store.providers.filter { store.connectedProviderIDs.contains($0.id) }
        guard !q.isEmpty else { return connected }
        let matches = store.providers.filter { $0.name.localizedCaseInsensitiveContains(q) || $0.id.localizedCaseInsensitiveContains(q) }
        return Array(matches.prefix(Self.searchLimit))
    }

    @ViewBuilder private func providerRow(_ provider: ProviderInfo) -> some View {
        let connected = store.connectedProviderIDs.contains(provider.id)
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                VStack(alignment: .leading) {
                    Text(provider.name).fontWeight(.medium)
                    Text("\(provider.id) · \(provider.models.count) models · \(connected ? "connected" : "not connected")")
                        .font(.footnote).foregroundStyle(connected ? .green : .secondary)
                }
                Spacer()
                if connected {
                    Button("Disconnect") { Task { await store.disconnectProvider(id: provider.id) } }
                } else if connecting != provider.id {
                    Button("Connect…") { keys[provider.id] = ""; connecting = provider.id }
                }
            }
            if !connected && connecting == provider.id {
                HStack {
                    SecureField("API key", text: Binding(get: { keys[provider.id] ?? "" }, set: { keys[provider.id] = $0 }))
                    Button("Cancel") { keys[provider.id] = nil; connecting = nil }
                    Button("Connect") {
                        let key = keys[provider.id] ?? ""
                        keys[provider.id] = nil; connecting = nil
                        Task { await store.connectProvider(id: provider.id, key: key) }
                    }
                    .disabled((keys[provider.id] ?? "").isEmpty)
                }
            }
        }
    }

    private func add() async {
        working = true; status = "Reading the provider's models…"
        defer { working = false }
        do {
            let models = try await AethyrosProviders.fetchModels(baseURL: newURL, key: newKey)
            let id = AethyrosProviders.slug(newName)
            var list = AethyrosProviders.load()
            list.removeAll { $0.id == id }
            list.append(CustomProvider(id: id, name: newName, baseURL: newURL.trimmingCharacters(in: .whitespaces), models: models, refreshed: Date()))
            try AethyrosProviders.save(list)
            await store.connectProvider(id: id, key: newKey)
            status = "Restarting the engine with \(newName)…"
            await store.reconnect()
            custom = AethyrosProviders.load()
            status = "Added \(newName): \(models.count) models."
            newName = ""; newURL = ""; newKey = ""
        } catch { status = error.localizedDescription }
    }

    private func remove(_ provider: CustomProvider) {
        var list = AethyrosProviders.load()
        list.removeAll { $0.id == provider.id }
        try? AethyrosProviders.save(list)
        custom = list
        Task { await store.disconnectProvider(id: provider.id); await store.reconnect() }
    }
}
