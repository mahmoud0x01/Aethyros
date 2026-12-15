import AppKit
import Foundation
import Observation
import UniformTypeIdentifiers

struct Run: Decodable, Identifiable, Equatable {
    struct Times: Decodable, Equatable { let created: Double; let updated: Double; let archived: Double? }
    let id: String
    let title: String
    let directory: String
    let parentID: String?
    let time: Times
}

struct AgentInfo: Decodable, Identifiable {
    var id: String { name }
    let name: String
    let description: String?
    let mode: String?
    let hidden: Bool?
}

struct SkillInfo: Decodable, Identifiable {
    var id: String { name }
    let name: String
    let description: String?
    let location: String?
}

struct ProjectInfo: Decodable, Identifiable { let id: String; let worktree: String; let name: String? }
struct ModelReference: Codable, Hashable { let providerID: String; let modelID: String }

struct ModelInfo: Decodable, Equatable {
    struct Limit: Decodable, Equatable { let context: Int? }
    let name: String
    let limit: Limit?
    /// The reasoning levels the provider exposes for this model (the engine's variants: "low", "high", "max", ...).
    let variants: [String: JSONValue]?
}

enum ProviderCatalogStatus { case idle, loading, ready, failed }

struct ProviderInfo: Decodable, Identifiable, Equatable {
    let id: String
    let name: String
    let models: [String: ModelInfo]
}

struct ModelChoice: Identifiable, Hashable {
    var id: ModelReference { reference }
    let reference: ModelReference
    let title: String
    let limit: Int?
    var variants: [String] = []
}

enum OutputMode: String, CaseIterable, Codable, Sendable {
    case compact, mid, verbose

    var title: String {
        switch self {
        case .compact: return "Compact"
        case .mid: return "Mid"
        case .verbose: return "Verbose"
        }
    }

    var maxLines: Int {
        switch self {
        case .compact: return 0
        case .mid: return 5
        case .verbose: return 12
        }
    }
}

struct MCPInfo: Decodable, Identifiable, Equatable {
    let id: String
    let name: String
    let status: String
    let error: String?
}

struct NativePart: Codable, Identifiable, Equatable {
    struct Tool: Codable, Equatable {
        let title: String?
        let status: String
        let output: String?
        let error: String?
    }
    let id: String
    let type: String
    let messageID: String
    let sessionID: String?
    var text: String?
    let tool: String?
    let state: Tool?
    let filename: String?
    let mime: String?
    let prompt: String?
    let description: String?
    let agent: String?
    let name: String?
    let command: String?
}

struct NativeMessage: Decodable {
    struct Stamp: Decodable { let created: Double; let completed: Double? }
    struct Tokens: Decodable { let input: Int; let output: Int; let reasoning: Int? }
    let id: String
    let role: String
    let sessionID: String
    let time: Stamp
    let tokens: Tokens?
    let providerID: String?
    let modelID: String?
    let error: EngineJSON?
}

struct NativeMessageRecord: Decodable { var info: NativeMessage; var parts: [NativePart] }

indirect enum EngineJSON: Codable, Sendable {
    case object([String: Self]), array([Self]), string(String), number(Double), bool(Bool), null

    init(from decoder: Decoder) throws {
        let value = try decoder.singleValueContainer()
        if value.decodeNil() { self = .null }
        else if let result = try? value.decode(Bool.self) { self = .bool(result) }
        else if let result = try? value.decode(String.self) { self = .string(result) }
        else if let result = try? value.decode(Double.self) { self = .number(result) }
        else if let result = try? value.decode([Self].self) { self = .array(result) }
        else { self = .object(try value.decode([String: Self].self)) }
    }

    func encode(to encoder: Encoder) throws {
        var value = encoder.singleValueContainer()
        switch self {
        case .null: try value.encodeNil()
        case .bool(let item): try value.encode(item)
        case .string(let item): try value.encode(item)
        case .number(let item): try value.encode(item)
        case .array(let item): try value.encode(item)
        case .object(let item): try value.encode(item)
        }
    }

    subscript(_ key: String) -> Self? { if case .object(let values) = self { return values[key] }; return nil }
    var text: String? { if case .string(let value) = self { return value }; return nil }
    func decode<T: Decodable>(_ type: T.Type) -> T? {
        guard let data = try? JSONEncoder().encode(self) else { return nil }
        return try? JSONDecoder().decode(type, from: data)
    }
}

struct TranscriptRow: Identifiable, Equatable {
    enum Kind: String { case user, assistant, tool, reasoning, notice }
    let id: String
    let kind: Kind
    let title: String
    let detail: String
    let status: String
}

struct PendingPermission: Decodable, Identifiable {
    let id: String
    let sessionID: String
    let permission: String
    let patterns: [String]
}

struct PendingQuestion: Decodable, Identifiable {
    struct Question: Decodable { struct Option: Decodable { let label: String; let description: String }; let question: String; let options: [Option]; let multiple: Bool? }
    let id: String
    let sessionID: String
    let questions: [Question]
}

private struct EventEnvelope: Decodable, Sendable {
    struct Payload: Decodable, Sendable { let type: String; let properties: EngineJSON }
    let directory: String?
    let payload: Payload
}

enum ThinkingLevel: String, CaseIterable, Codable, Sendable {
    case off, low, medium, high

    var title: String {
        switch self {
        case .off: return "Off"
        case .low: return "Low"
        case .medium: return "Medium"
        case .high: return "High"
        }
    }
}

struct SessionSettings: Codable {
    var providerID: String
    var modelID: String
    var thinking: ThinkingLevel
}

@Observable @MainActor
final class SessionStore {
    var runs: [Run] = []
    var projects: [ProjectInfo] = []
    var agents: [AgentInfo] = []
    var skills: [SkillInfo] = []
    var instructions: [String] = []
    var models: [ModelChoice] = []
    var model: ModelReference? {
        didSet {
            if let model { UserDefaults.standard.set([model.providerID, model.modelID], forKey: "aethyros.lastModel") }
            if !isLoadingSettings { persistSettings(for: selectedID ?? "") }
        }
    }
    var thinkingLevel = ThinkingLevel(rawValue: UserDefaults.standard.string(forKey: "aethyros.thinkingLevel") ?? "") ?? .medium {
        didSet {
            UserDefaults.standard.set(thinkingLevel.rawValue, forKey: "aethyros.thinkingLevel")
            if thinkingLevel == .off { showReasoning = false }
            if !isLoadingSettings { persistSettings(for: selectedID ?? "") }
        }
    }
    var agent: String?
    var providers: [ProviderInfo] = []
    var connectedProviderIDs: Set<String> = []
    private(set) var providerCatalogStatus: ProviderCatalogStatus = .idle
    var mcpServers: [MCPInfo] = []
    var mcpLoaded = UserDefaults.standard.object(forKey: "aethyros.mcpLoaded") == nil ? true : UserDefaults.standard.bool(forKey: "aethyros.mcpLoaded")
    var messages: [TranscriptRow] = []
    var selectedID: String?
    var workspace: String?
    var input = ""
    var attachments: [URL] = []
    var permissions: [PendingPermission] = []
    var questions: [PendingQuestion] = []
    var shellMode = false
    private(set) var sending = false
    var showReasoning = UserDefaults.standard.object(forKey: "aethyros.showReasoning") == nil ? true : UserDefaults.standard.bool(forKey: "aethyros.showReasoning") {
        didSet { UserDefaults.standard.set(showReasoning, forKey: "aethyros.showReasoning"); publish() }
    }
    var outputMode = OutputMode(rawValue: UserDefaults.standard.string(forKey: "aethyros.outputMode") ?? "") ?? .compact {
        didSet { UserDefaults.standard.set(outputMode.rawValue, forKey: "aethyros.outputMode") }
    }
    var restoreLastSession = UserDefaults.standard.object(forKey: "aethyros.restoreLastSession") == nil ? true : UserDefaults.standard.bool(forKey: "aethyros.restoreLastSession") {
        didSet { UserDefaults.standard.set(restoreLastSession, forKey: "aethyros.restoreLastSession") }
    }
    var busy = Set<String>()
    var tokenUsage: Int?
    var error: String?
    var connecting = true
    var connected = false
    var historyLimit = 80
    var olderAvailable = false
    private let sidecar = LocalSidecar()
    private var connection: EngineConnection?
    private var stream: Task<Void, Never>?
    private var refresh: Task<Void, Never>?
    private var catalogLoad: Task<Void, Never>?
    private var catalogDirectory: String?
    private var providerLoad: Task<Void, Never>?
    private var providerDirectory: String?
    private var records: [String: NativeMessageRecord] = [:]
    private var sessionSettings: [String: SessionSettings] = SessionStore.loadSessionSettings()
    private var isLoadingSettings = false
    private var queuedEvents: [EventEnvelope.Payload] = []
    private var pendingParts: [String: [NativePart]] = [:]
    private var pendingDeltas: [String: String] = [:]
    private var snapshotSession: String?
    private var paint: Task<Void, Never>?

    var active: Run? { runs.first { $0.id == selectedID } }
    var currentDirectory: String? { active?.directory ?? workspace }
    var controlledSessionIDs: Set<String> {
        guard let selectedID else { return [] }
        var found: Set<String> = [selectedID]
        while true {
            let children = runs.filter { run in run.parentID.map(found.contains) ?? false }.map(\.id)
            let previous = found.count
            found.formUnion(children)
            if found.count == previous { return found }
        }
    }
    var isBusy: Bool { selectedID.map(busy.contains) ?? false }
    var visiblePermissions: [PendingPermission] { permissions.filter { controlledSessionIDs.contains($0.sessionID) } }
    var visibleQuestions: [PendingQuestion] { questions.filter { controlledSessionIDs.contains($0.sessionID) } }
    var contextLimit: Int? { models.first { $0.reference == model }?.limit }
    var currentChildren: [Run] { selectedID.map { id in runs.filter { $0.parentID == id } } ?? [] }

    var engineURL: URL? { connection?.url }

    func taskService() async throws -> (URL, String) {
        guard let connection else { throw EngineError("The engine is still starting.") }
        // Aethyros tasks carry their own records, so they do not need a project. Without one, or when the saved one
        // has since been deleted, they run in a private folder next to the Aethyros database.
        // The app's own runtime always uses ~/.aethyros/workspace: its embedded database belongs to that folder and
        // refuses any other, so a saved folder (e.g. one a test run left in the preferences) must never reach it.
        // Only an external service or database (development, QA) follows the chosen folder.
        let env = ProcessInfo.processInfo.environment
        let external = env["AETHYROS_URL"] != nil || env["AETHYROS_DATABASE_URL"] != nil
        let directory = external ? (currentDirectory.flatMap { FileManager.default.fileExists(atPath: $0) ? $0 : nil } ?? Self.aethyrosWorkspace())
                                 : Self.aethyrosWorkspace()
        return try await sidecar.prepareTasks(connection: connection, workspace: directory)
    }

    nonisolated static func aethyrosWorkspace() -> String {
        let root = ProcessInfo.processInfo.environment["AETHYROS_DATA"].map { URL(filePath: $0) }
            ?? FileManager.default.homeDirectoryForCurrentUser.appending(path: ".aethyros")
        let folder = root.appending(path: "workspace")
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        return folder.path(percentEncoded: false)
    }

    func connect() async {
        if connection != nil { return }
        connecting = true
        error = nil
        do {
            let engine = try await sidecar.start()
            connection = engine
            connected = true
            connecting = false
            if ProcessInfo.processInfo.environment["AETHYROS_MEASURE"] == "1" { try? FileHandle.standardOutput.write(contentsOf: Data("AETHYROS_ENGINE_READY\n".utf8)) }
            if workspace == nil { workspace = UserDefaults.standard.string(forKey: "aethyros.workspace") }
            refreshProviders()
            startEvents(engine)
            Task {
                await syncServer()
                if selectedID == nil, restoreLastSession, ProcessInfo.processInfo.environment["AETHYROS_BENCHMARK_ROWS"].flatMap(Int.init) == nil,
                   let previous = UserDefaults.standard.string(forKey: "aethyros.lastSession"), runs.contains(where: { $0.id == previous }) {
                    select(previous)
                }
            }
        } catch {
            connecting = false
            self.error = error.localizedDescription
            sidecar.stop()
        }
    }

    func reconnect() async {
        stop()
        previouslyConnected = false
        await connect()
    }

    func stop() {
        stream?.cancel()
        refresh?.cancel()
        catalogLoad?.cancel()
        catalogLoad = nil
        providerLoad?.cancel()
        providerLoad = nil
        providerCatalogStatus = .idle
        paint?.cancel()
        sidecar.stop()
        connection = nil
        connected = false
    }

    func setWorkspace(_ path: String) {
        let canonical = URL(filePath: path).resolvingSymlinksInPath().path(percentEncoded: false)
        workspace = canonical
        UserDefaults.standard.set(canonical, forKey: "aethyros.workspace")
        selectedID = nil
        records.removeAll()
        pendingParts.removeAll()
        pendingDeltas.removeAll()
        messages.removeAll()
        tokenUsage = nil
        olderAvailable = false
        UserDefaults.standard.removeObject(forKey: "aethyros.lastSession")
        refreshCatalog()
    }

    func chooseWorkspace() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.canCreateDirectories = true
        if panel.runModal() == .OK, let url = panel.url { setWorkspace(url.path(percentEncoded: false)) }
    }

    func attachFiles() {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = true
        panel.canChooseDirectories = false
        if panel.runModal() == .OK { attachments.append(contentsOf: panel.urls.filter { !attachments.contains($0) }) }
    }

    func newDraft() {
        if let currentDirectory { setWorkspace(currentDirectory) }
        else { chooseWorkspace() }
    }

    func select(_ id: String, reloadHistory: Bool = true) {
        if selectedID == id { return }
        selectedID = id
        UserDefaults.standard.set(id, forKey: "aethyros.lastSession")
        historyLimit = 80
        records.removeAll()
        pendingParts.removeAll()
        pendingDeltas.removeAll()
        messages.removeAll()
        tokenUsage = nil
        olderAvailable = false
        queuedEvents = []
        snapshotSession = nil
        refresh?.cancel()
        if reloadHistory { refresh = Task { await loadHistory(id) } }
        refreshCatalog()
        loadSettings(for: id)
    }

    // Per-session model + thinking persistence.
    func loadSettings(for id: String) {
        guard let saved = sessionSettings[id] else { return }
        isLoadingSettings = true
        if models.contains(where: { $0.reference == ModelReference(providerID: saved.providerID, modelID: saved.modelID) }) {
            model = ModelReference(providerID: saved.providerID, modelID: saved.modelID)
        }
        thinkingLevel = saved.thinking
        if saved.thinking == .off { showReasoning = false }
        isLoadingSettings = false
        publish()
    }

    func persistSettings(for id: String) {
        guard !isLoadingSettings, !id.isEmpty, let model else { return }
        sessionSettings[id] = SessionSettings(providerID: model.providerID, modelID: model.modelID, thinking: thinkingLevel)
        saveSessionSettings()
    }

    /// Once the provider list is known: the selected session's model, else the last model picked in the app, else
    /// the model of the most recently used session.
    private func restoreModel() {
        if let id = selectedID, sessionSettings[id] != nil { loadSettings(for: id) }
        if model == nil, let last = UserDefaults.standard.stringArray(forKey: "aethyros.lastModel"), last.count == 2,
           models.contains(where: { $0.reference == ModelReference(providerID: last[0], modelID: last[1]) }) {
            isLoadingSettings = true
            model = ModelReference(providerID: last[0], modelID: last[1])
            isLoadingSettings = false
        }
        if model == nil { inheritLastSettings() }
        publish()
    }

    func inheritLastSettings() {
        guard model == nil else { return }
        for run in runs.sorted(by: { $0.time.updated > $1.time.updated }) {
            if let saved = sessionSettings[run.id] {
                isLoadingSettings = true
                if models.contains(where: { $0.reference == ModelReference(providerID: saved.providerID, modelID: saved.modelID) }) {
                    model = ModelReference(providerID: saved.providerID, modelID: saved.modelID)
                }
                thinkingLevel = saved.thinking
                isLoadingSettings = false
                return
            }
        }
    }

    private func saveSessionSettings() {
        guard let data = try? JSONEncoder().encode(sessionSettings) else { return }
        UserDefaults.standard.set(data, forKey: "aethyros.sessionSettings")
    }

    private static func loadSessionSettings() -> [String: SessionSettings] {
        guard let data = UserDefaults.standard.data(forKey: "aethyros.sessionSettings"),
              let decoded = try? JSONDecoder().decode([String: SessionSettings].self, from: data) else { return [:] }
        return decoded
    }

    func loadEarlier() {
        guard let selectedID, snapshotSession == nil else { return }
        historyLimit += 80
        refresh = Task { await loadHistory(selectedID) }
    }

    private func loadHistory(_ id: String) async {
        guard let connection else { return }
        let directory = runs.first { $0.id == id }?.directory
        snapshotSession = id
        queuedEvents = []
        pendingParts.removeAll()
        pendingDeltas.removeAll()
        do {
            let history: [NativeMessageRecord] = try await connection.get("/session/\(id)/message?limit=\(historyLimit)", directory: directory)
            guard selectedID == id, !Task.isCancelled else { return }
            records = Dictionary(history.map { ($0.info.id, $0) }, uniquingKeysWith: { _, latest in latest })
            olderAvailable = history.count >= historyLimit
        } catch is CancellationError { return }
        catch { if selectedID == id { self.error = error.localizedDescription } }
        guard selectedID == id else { return }
        snapshotSession = nil
        let events = queuedEvents
        queuedEvents = []
        events.forEach(updateMessages)
        publish()
    }

    func send() async {
        let draft = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !sending, !draft.isEmpty || !attachments.isEmpty, let connection else { return }
        sending = true
        defer { sending = false }
        if currentDirectory == nil { chooseWorkspace() }
        guard let directory = currentDirectory else { return }
        let files = attachments
        do {
            let engineSession: String
            let engineDirectory: String
            if let run = active {
                engineSession = run.id
                engineDirectory = run.directory
            } else {
                // A new session inherits the most recently used session's model + thinking.
                inheritLastSettings()
                let bytes = try await connection.post("/session", directory: directory, body: [String: String]())
                let run = try JSONDecoder().decode(Run.self, from: bytes)
                updateRun(run)
                select(run.id, reloadHistory: false)
                persistSettings(for: run.id)
                engineSession = run.id
                engineDirectory = run.directory
            }
            _ = await refresh?.value
            let name = agent ?? AethyrosAgent.direct
            if shellMode {
                struct ShellRequest: Encodable { let agent: String; let model: ModelReference?; let command: String }
                _ = try await connection.post("/session/\(engineSession)/shell", directory: engineDirectory,
                                              body: ShellRequest(agent: name, model: model, command: draft))
            } else {
                struct Prompt: Encodable { let agent: String; let model: ModelReference?; let parts: [[String: String]] }
                var parts: [[String: String]] = draft.isEmpty ? [] : [["type": "text", "text": draft]]
                for file in files {
                    let type = UTType(filenameExtension: file.pathExtension)?.preferredMIMEType ?? "application/octet-stream"
                    let content = try Data(contentsOf: file)
                    parts.append(["type": "file", "url": "data:\(type);base64,\(content.base64EncodedString())", "filename": file.lastPathComponent, "mime": type])
                }
                _ = try await connection.post("/session/\(engineSession)/prompt_async", directory: engineDirectory,
                                              body: Prompt(agent: name, model: model, parts: parts))
            }
            if input.trimmingCharacters(in: .whitespacesAndNewlines) == draft { input = "" }
            attachments.removeAll { files.contains($0) }
        } catch { self.error = error.localizedDescription }
    }

    func interrupt() async {
        guard let connection, let run = active else { return }
        do { _ = try await connection.post("/session/\(run.id)/abort", directory: run.directory, body: [String: String]()) }
        catch { self.error = error.localizedDescription }
    }

    func reply(_ permission: PendingPermission, value: String) async {
        guard let connection else { return }
        do {
            _ = try await connection.post("/permission/\(permission.id)/reply", directory: currentDirectory, body: ["reply": value])
            permissions.removeAll { $0.id == permission.id }
        } catch { self.error = error.localizedDescription }
    }

    func answer(_ question: PendingQuestion, answers: [[String]]?) async {
        guard let connection else { return }
        do {
            if let answers {
                _ = try await connection.post("/question/\(question.id)/reply", directory: currentDirectory, body: ["answers": answers])
            } else {
                _ = try await connection.post("/question/\(question.id)/reject", directory: currentDirectory, body: [String: String]())
            }
            questions.removeAll { $0.id == question.id }
        } catch { self.error = error.localizedDescription }
    }

    private func syncServer() async {
        guard let connection else { return }
        do {
            let next: [Run] = try await connection.get("/session?limit=150")
            runs = next.filter { $0.time.archived == nil && !$0.title.hasPrefix("[Aethyros internal] ") }.sorted { $0.time.updated > $1.time.updated }
            async let nextProjects: [ProjectInfo]? = try? connection.get("/project")
            async let nextPermissions: [PendingPermission]? = try? connection.get("/permission", directory: currentDirectory)
            async let nextQuestions: [PendingQuestion]? = try? connection.get("/question", directory: currentDirectory)
            async let nextStatus: [String: EngineJSON]? = try? connection.get("/session/status")
            let loaded = await (nextProjects, nextPermissions, nextQuestions, nextStatus)
            projects = loaded.0 ?? []
            permissions = loaded.1 ?? []
            questions = loaded.2 ?? []
            let status = loaded.3 ?? [:]
            busy = Set(status.compactMap { key, value in value["type"]?.text == "idle" ? nil : key })
            if workspace == nil { workspace = UserDefaults.standard.string(forKey: "aethyros.workspace") }
            refreshCatalog()
            refreshMCP()
        } catch { self.error = error.localizedDescription }
    }

    private func refreshMCP() {
        guard let connection else { return }
        Task {
            guard let rows: [String: EngineJSON] = try? await connection.get("/mcp", directory: currentDirectory) else { return }
            mcpServers = rows.map { name, value in
                MCPInfo(id: name, name: name, status: value["status"]?.text ?? "unknown", error: value["error"]?.text)
            }.sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
        }
    }

    func connectProvider(id: String, key: String) async {
        guard let connection, !key.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        struct APIKeyAuth: Encodable { let type = "api"; let key: String }
        do {
            let encodedID = id.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? id
            let body = try JSONEncoder().encode(APIKeyAuth(key: key.trimmingCharacters(in: .whitespacesAndNewlines)))
            _ = try await connection.data("/auth/\(encodedID)", directory: currentDirectory, method: "PUT", body: body)
            refreshProviders(force: true)
        } catch { self.error = error.localizedDescription }
    }

    func disconnectProvider(id: String) async {
        guard let connection else { return }
        do {
            let encodedID = id.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? id
            _ = try await connection.data("/auth/\(encodedID)", directory: currentDirectory, method: "DELETE", body: nil)
            refreshProviders(force: true)
        } catch { self.error = error.localizedDescription }
    }

    func setMCPLoaded(_ loaded: Bool) async {
        mcpLoaded = loaded
        UserDefaults.standard.set(loaded, forKey: "aethyros.mcpLoaded")
        for server in mcpServers { await setMCPServerLoaded(name: server.name, loaded: loaded) }
        refreshMCP()
    }

    func setMCPServerLoaded(name: String, loaded: Bool) async {
        guard let connection else { return }
        do {
            let encodedName = name.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? name
            let path = "/mcp/\(encodedName)/\(loaded ? "connect" : "disconnect")"
            _ = try await connection.post(path, directory: currentDirectory, body: [String: String]())
            refreshMCP()
        } catch { self.error = error.localizedDescription }
    }

    private func refreshCatalog() {
        guard let connection else { return }
        refreshProviders()
        let directory = currentDirectory
        if catalogLoad != nil && catalogDirectory == directory { return }
        catalogLoad?.cancel()
        catalogDirectory = directory
        catalogLoad = Task {
            defer { if !Task.isCancelled { catalogLoad = nil } }
            struct Config: Decodable { let instructions: [String]? }
            async let incomingAgents: [AgentInfo]? = try? connection.get("/agent", directory: directory)
            async let incomingSkills: [SkillInfo]? = try? connection.get("/skill", directory: directory)
            async let incomingConfig: Config? = try? connection.get("/config", directory: directory)
            let (newAgents, newSkills, config) = await (incomingAgents, incomingSkills, incomingConfig)
            guard !Task.isCancelled, currentDirectory == directory else { return }
            agents = (newAgents ?? []).filter { $0.hidden != true }
            skills = newSkills ?? []
            instructions = config?.instructions ?? []
        }
    }

    /// The model picker can load as soon as the engine is healthy, even if session or skill discovery fails.
    func refreshProviders(force: Bool = false) {
        guard let connection else { return }
        let directory = currentDirectory
        if !force && providerDirectory == directory && (providerLoad != nil || providerCatalogStatus == .ready) { return }
        providerLoad?.cancel()
        providerDirectory = directory
        providerCatalogStatus = .loading
        providerLoad = Task {
            defer { if !Task.isCancelled { providerLoad = nil } }
            struct Catalog: Decodable { let all: [ProviderInfo]; let connected: [String] }
            for delay in [Duration.zero, .milliseconds(350), .seconds(1)] {
                do {
                    try await Task.sleep(for: delay)
                    let catalog: Catalog = try await connection.get("/provider", directory: directory)
                    guard !Task.isCancelled, currentDirectory == directory else { return }
                    providers = catalog.all.sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
                    connectedProviderIDs = Set(catalog.connected)
                    models = providers.filter { connectedProviderIDs.contains($0.id) }.flatMap { provider in
                        provider.models.map { id, model in
                            ModelChoice(reference: .init(providerID: provider.id, modelID: id), title: model.name, limit: model.limit?.context,
                                        variants: ReasoningLevel.ordered(model.variants.map { Array($0.keys) } ?? []))
                        }
                    }.sorted { $0.title.localizedStandardCompare($1.title) == .orderedAscending }
                    providerCatalogStatus = .ready
                    if let model, !models.contains(where: { $0.reference == model }) { self.model = nil }
                    if model == nil { restoreModel() }
                    return
                } catch {
                    if Task.isCancelled || currentDirectory != directory { return }
                }
            }
            providerCatalogStatus = .failed
        }
    }

    private func startEvents(_ connection: EngineConnection) {
        stream?.cancel()
        stream = Task.detached { [weak self] in
            var retryDelay = 250
            while !Task.isCancelled {
                do {
                    let bytes = try await connection.events()
                    retryDelay = 250
                    await self?.streamOpened()
                    var dataLines = [String]()
                    for try await line in bytes.lines {
                        if line.hasPrefix("data:") {
                            let value = String(line.dropFirst(5)).trimmingCharacters(in: .whitespaces)
                            dataLines.append(value)
                            // The engine emits one JSON data line per event. Flush on a
                            // full envelope, including readers that skip blank lines.
                            // Always clear the buffer: a non-envelope line (for example
                            // a sync event without `properties`) must not poison every
                            // later event joined onto it.
                            let joined = Data(dataLines.joined(separator: "\n").utf8)
                            let payload = (try? JSONDecoder().decode(EventEnvelope.self, from: joined))
                                ?? (try? JSONDecoder().decode(EventEnvelope.self, from: Data(value.utf8)))
                            dataLines.removeAll(keepingCapacity: true)
                            if let payload { await self?.receive(payload.payload) }
                        } else if line.isEmpty { dataLines.removeAll(keepingCapacity: true) }
                    }
                } catch is CancellationError { return }
                catch {}
                if Task.isCancelled { return }
                await self?.streamClosed()
                try? await Task.sleep(for: .milliseconds(retryDelay))
                retryDelay = min(retryDelay * 2, 4000)
            }
        }
    }

    private var previouslyConnected = false
    private func streamOpened() async {
        connected = true
        if previouslyConnected {
            refreshProviders(force: true)
            await syncServer()
            if let selectedID { await loadHistory(selectedID) }
        }
        previouslyConnected = true
    }
    private func streamClosed() { connected = false }

    private func receive(_ event: EventEnvelope.Payload) {
        let props = event.properties
        if event.type == "session.created" || event.type == "session.updated" {
            if let run = props["info"]?.decode(Run.self) { updateRun(run) }
            return
        }
        if event.type == "session.deleted", let id = props["info"]?["id"]?.text {
            runs.removeAll { $0.id == id }
            if id == selectedID { newDraft() }
            return
        }
        if event.type == "session.idle", let id = props["sessionID"]?.text {
            busy.remove(id)
            schedulePaint()
            return
        }
        if event.type == "session.status", let id = props["sessionID"]?.text {
            if props["status"]?["type"]?.text == "idle" { busy.remove(id) } else { busy.insert(id) }
            schedulePaint()
            return
        }
        if event.type == "permission.asked", let item = props.decode(PendingPermission.self) {
            permissions.removeAll { $0.id == item.id }; permissions.append(item)
        }
        if event.type == "permission.replied", let id = props["requestID"]?.text { permissions.removeAll { $0.id == id } }
        if event.type == "question.asked", let item = props.decode(PendingQuestion.self) {
            questions.removeAll { $0.id == item.id }; questions.append(item)
        }
        if ["question.replied", "question.rejected"].contains(event.type), let id = props["requestID"]?.text { questions.removeAll { $0.id == id } }
        if event.type == "session.error", props["sessionID"]?.text == selectedID {
            error = props["error"]?["data"]?["message"]?.text ?? "The run could not complete."
        }
        guard event.type.hasPrefix("message."), let selectedID else { return }
        let target = props["sessionID"]?.text ?? props["info"]?["sessionID"]?.text ?? props["part"]?["sessionID"]?.text
        guard target == selectedID else { return }
        if snapshotSession == selectedID { queuedEvents.append(event); return }
        updateMessages(event)
        schedulePaint()
    }

    // Coalesce transcript repaints to one per frame so streamed deltas animate
    // instead of reloading the table on every token.
    private func schedulePaint() {
        if paint != nil { return }
        paint = Task {
            try? await Task.sleep(for: .milliseconds(16))
            if !Task.isCancelled { publish() }
            paint = nil
        }
    }

    private func updateMessages(_ event: EventEnvelope.Payload) {
        let props = event.properties
        switch event.type {
        case "message.updated":
            guard let info = props["info"]?.decode(NativeMessage.self) else { return }
            var parts = records[info.id]?.parts ?? []
            if let buffered = pendingParts.removeValue(forKey: info.id) {
                buffered.forEach { part in
                    let index = parts.firstIndex(where: { $0.id == part.id })
                    if let index = index { parts[index] = part }
                    else { parts.append(part) }
                }
            }
            let merged = parts.map { part -> NativePart in
                var updated = part
                updated.text = mergedText(part.text, with: pendingDeltas[part.id])
                return updated
            }
            parts.map { $0.id }.forEach { pendingDeltas.removeValue(forKey: $0) }
            records[info.id] = NativeMessageRecord(info: info, parts: merged)
        case "message.part.updated":
            guard var part = props["part"]?.decode(NativePart.self) else { return }
            part.text = mergedText(part.text, with: pendingDeltas[part.id])
            pendingDeltas.removeValue(forKey: part.id)
            if records[part.messageID] != nil {
                let index = records[part.messageID]?.parts.firstIndex(where: { $0.id == part.id })
                if let index = index { records[part.messageID]?.parts[index] = part }
                else { records[part.messageID]?.parts.append(part) }
            } else {
                let index = pendingParts[part.messageID]?.firstIndex(where: { $0.id == part.id })
                if let index = index { pendingParts[part.messageID]?[index] = part }
                else { pendingParts[part.messageID, default: []].append(part) }
            }
        case "message.part.delta":
            guard let message = props["messageID"]?.text, let partID = props["partID"]?.text,
                  let delta = props["delta"]?.text, props["field"]?.text == "text" else { return }
            let currentText: String
            if let index = records[message]?.parts.firstIndex(where: { $0.id == partID }) {
                currentText = records[message]?.parts[index].text ?? ""
            } else if let index = pendingParts[message]?.firstIndex(where: { $0.id == partID }) {
                currentText = pendingParts[message]?[index].text ?? ""
            } else {
                currentText = pendingDeltas[partID] ?? ""
            }
            let accumulated = currentText + delta
            pendingDeltas[partID] = accumulated
            let part = NativePart(id: partID, type: "text", messageID: message, sessionID: props["sessionID"]?.text,
                                  text: accumulated, tool: nil, state: nil, filename: nil, mime: nil,
                                  prompt: nil, description: nil, agent: nil, name: nil, command: nil)
            if records[message] != nil {
                if let index = records[message]?.parts.firstIndex(where: { $0.id == partID }) {
                    let text = mergedText(records[message]?.parts[index].text, with: accumulated)
                    records[message]?.parts[index].text = text
                } else {
                    records[message]?.parts.append(part)
                }
            } else if let index = pendingParts[message]?.firstIndex(where: { $0.id == partID }) {
                let text = mergedText(pendingParts[message]?[index].text, with: accumulated)
                pendingParts[message]?[index].text = text
            } else {
                pendingParts[message, default: []].append(part)
            }
        case "message.removed":
            if let id = props["messageID"]?.text { records.removeValue(forKey: id) }
        default: break
        }
    }

    private func mergedText(_ text: String?, with delta: String?) -> String? {
        guard let delta, !delta.isEmpty else { return text }
        let current = text ?? ""
        return delta.count > current.count ? delta : current
    }

    private func updateRun(_ run: Run) {
        guard !run.title.hasPrefix("[Aethyros internal] ") else { return }
        runs.removeAll { $0.id == run.id }
        if run.time.archived == nil { runs.append(run) }
        runs.sort { $0.time.updated > $1.time.updated }
    }

    func publish() {
        let ordered = records.values.sorted { $0.info.time.created < $1.info.time.created }
        let usage = ordered.last { record in record.info.role == "assistant" && record.info.tokens.map { $0.input + $0.output > 0 } == true }?.info.tokens
        tokenUsage = usage.map { $0.input + $0.output + ($0.reasoning ?? 0) }
        var rows = ordered.flatMap { record in
            if record.info.role == "user" {
                let content = record.parts.compactMap { part in part.type == "file" ? part.filename : part.text }.joined(separator: "\n")
                return content.isEmpty ? [] : [TranscriptRow(id: record.info.id, kind: .user, title: "", detail: content, status: "")]
            }
            return record.parts.sorted { $0.id < $1.id }.compactMap { part -> TranscriptRow? in
                if part.type == "tool", let tool = part.tool, let state = part.state {
                    let mcp = tool.localizedCaseInsensitiveContains("mcp")
                    return TranscriptRow(id: part.id, kind: .tool, title: (mcp ? "MCP · " : "") + (state.title ?? tool), detail: state.output ?? state.error ?? tool, status: state.status)
                }
                if part.type == "subtask" {
                    let title = "Subagent · " + (part.agent ?? part.name ?? "spawned")
                    return TranscriptRow(id: part.id, kind: .notice, title: title, detail: part.description ?? part.prompt ?? part.command ?? "", status: "spawned")
                }
                if part.type == "agent" {
                    return TranscriptRow(id: part.id, kind: .notice, title: "Agent · " + (part.name ?? part.agent ?? "selected"), detail: part.name ?? part.agent ?? "", status: "")
                }
                guard let text = part.text, !text.isEmpty else { return nil }
                if part.type == "text" { return TranscriptRow(id: part.id, kind: .assistant, title: "", detail: text, status: "") }
                if part.type == "reasoning", showReasoning { return TranscriptRow(id: part.id, kind: .reasoning, title: "Reasoning", detail: text, status: "") }
                return nil
            }
        }
        // The orb belongs in the transcript while the run is live, not only in
        // the chrome: it is the last row and autoscroll follows it.
        if selectedID.map(busy.contains) == true {
            rows.append(TranscriptRow(id: "aethyros-thinking", kind: .notice, title: "Thinking", detail: "", status: "thinking"))
        }
        messages = rows
    }
}

struct FileChange: Decodable, Identifiable {
    var id: String { file }
    let file: String
    let patch: String?
    let after: String?
    let additions: Int
    let deletions: Int
}

struct WorkspaceFile: Decodable, Identifiable {
    var id: String { path }
    let name: String
    let path: String
    let type: String
}

extension SessionStore {
    func review() async throws -> [FileChange] {
        guard let connection, let run = active else { return [] }
        return try await connection.get("/session/\(run.id)/diff", directory: run.directory)
    }

    func listFiles(at path: String) async throws -> [WorkspaceFile] {
        guard let connection, let currentDirectory else { return [] }
        var parts = URLComponents()
        parts.path = "/file"
        parts.queryItems = [URLQueryItem(name: "path", value: path)]
        return try await connection.get(parts.string ?? "/file", directory: currentDirectory)
    }

    func readFile(_ path: String) async throws -> String {
        struct FileContent: Decodable { let content: String }
        guard let connection, let currentDirectory else { return "" }
        var parts = URLComponents()
        parts.path = "/file/content"
        parts.queryItems = [URLQueryItem(name: "path", value: path)]
        let file: FileContent = try await connection.get(parts.string ?? "/file/content", directory: currentDirectory)
        return file.content
    }
}
