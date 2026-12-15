import Foundation
import SwiftUI

/// A lenient JSON value: the workspace reads many service documents and only needs a few fields of each.
enum JSONValue: Decodable, Equatable, Sendable {
    case string(String), number(Double), bool(Bool), array([JSONValue]), object([String: JSONValue]), null

    init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if c.decodeNil() { self = .null }
        else if let v = try? c.decode(Bool.self) { self = .bool(v) }
        else if let v = try? c.decode(Double.self) { self = .number(v) }
        else if let v = try? c.decode(String.self) { self = .string(v) }
        else if let v = try? c.decode([JSONValue].self) { self = .array(v) }
        else { self = .object(try c.decode([String: JSONValue].self)) }
    }
    subscript(key: String) -> JSONValue? { if case .object(let o) = self { return o[key] }; return nil }
    var string: String? { if case .string(let s) = self { return s }; return nil }
    var number: Double? { if case .number(let n) = self { return n }; return nil }
    var int: Int? { number.map { Int($0) } }
    var bool: Bool? { if case .bool(let b) = self { return b }; return nil }
    var array: [JSONValue] { if case .array(let a) = self { return a }; return [] }
    var object: [String: JSONValue] { if case .object(let o) = self { return o }; return [:] }
}

struct AethyrosTask: Identifiable, Equatable {
    let id: String
    let objective: String
    let strategy: String
    let mode: String?
    let status: String
    let maxCalls: Int?

    var terminal: Bool { ["COMPLETED", "FAILED", "CANCELLED", "BUDGET_EXCEEDED", "NEEDS_USER_INPUT"].contains(status) }
    var statusLabel: String {
        switch status {
        case "COMPLETED": "Done"
        case "FAILED": "Failed"
        case "CANCELLED": "Stopped"
        case "BUDGET_EXCEEDED": "Over budget"
        case "NEEDS_USER_INPUT": "Needs input"
        default: "Running"
        }
    }
    var strategyLabel: String {
        switch strategy {
        case "adaptive": "Analysis · \(mode ?? "adaptive")"
        case "fixed": "Evidence check"
        case "operation": "Operation"
        default: "Direct"
        }
    }
}

struct TraceEvent: Identifiable, Equatable {
    let seq: Int
    let kind: String
    let detail: JSONValue
    let at: Date?
    var id: Int { seq }
}

struct Claim: Identifiable, Equatable {
    let ordinal: Int
    let statement: String
    let classification: String
    let verdict: String?
    let sources: [String]
    let stale: Bool
    var id: Int { ordinal }
}

/// Everything the workspace shows, read from the local Aethyros service. Polls fast only while a task runs.
@Observable @MainActor
final class AethyrosModel {
    var tasks: [AethyrosTask] = []
    var selectedID: String?
    var events: [TraceEvent] = []
    var answer: String?
    var uncertainties: [String] = []
    var claims: [Claim] = []
    var disagreements = 0
    var sources: [(id: String, text: String)] = []
    var profile: JSONValue?
    var created: Date?
    var updated: Date?
    var status = ""
    var health: JSONValue?
    var healthChecked: Date?
    var memory: JSONValue?
    var error: String?
    var available = true
    var submitting = false
    /// Files attached to the next message.
    var attachments: [ComposerAttachment] = []
    /// How full each chat's context is, read when a chat is opened; a running turn reports its own.
    var chatContext: [String: ContextUse] = [:]
    var compactingChat: String?
    // Chats: each turn is one Aethyros task (two for a comparison). Kept in ~/.aethyros/chats.json.
    var chats: [AethyrosChat] = AethyrosChats.load()
    var projects = UserDefaults.standard.stringArray(forKey: "aethyros.projects") ?? []
    var draftProject: String?
    var activeChatID: String?
    var historyStart = 0
    var loadingOlderTurns = false
    @ObservationIgnored var turnRefreshes: [String: Task<Void, Never>] = [:]
    @ObservationIgnored var streamRefreshes: [String: Task<Void, Never>] = [:]
    var turns: [String: TurnSummary] = [:]
    var memoryOn = true
    /// Outcome of "Remember" per claim, keyed "taskID#ordinal".
    var remembered: [String: String] = [:]
    /// High verbosity: each turn's visible steps (AethyrosStream.swift) and how far its trace has been read.
    var streams: [String: [StreamEvent]] = [:]
    var streamCursor: [String: Int] = [:]
    /// Dual-brain turns: the group chat of each, read from the same trace (AethyrosDuo.swift).
    var duo: [String: [DuoEntry]] = [:]
    /// The same turns as a live session: the worker's thinking, tools and replies, Aethyros stepping in, and Aethyros's
    /// background work for the panel (AethyrosLive.swift).
    var duoLive: [String: DuoLive] = [:]
    private var traceCursor = 0
    private var loadedFor: String?
    /// A finished task's documents do not change; it is not re-read until it is selected again or re-checked.
    private var settledFor: String?

    var selected: AethyrosTask? { tasks.first { $0.id == selectedID } }
    var running: Bool { !status.isEmpty && !AethyrosTask(id: "", objective: "", strategy: "", mode: nil, status: status, maxCalls: nil).terminal }

    // Derived run facts, all from stored events.
    var calls: Int { events.filter { $0.kind == "dispatch.settled" }.count }
    var allowance: Int? {
        events.last { $0.kind == "CLASSIFYING" }?.detail["max_dispatches"]?.int ?? selected?.maxCalls
    }
    var tokens: (input: Int, output: Int) {
        events.filter { $0.kind == "dispatch.settled" }.reduce((0, 0)) { total, event in
            let usage = event.detail["usage"]
            let input = usage?["input"]?.int ?? usage?["inputTokens"]?.int ?? 0
            let output = usage?["output"]?.int ?? usage?["outputTokens"]?.int ?? 0
            return (total.0 + input, total.1 + output)
        }
    }
    var callDurations: [Double] { events.filter { $0.kind == "attempt.finished" }.compactMap { $0.detail["duration_ms"]?.number } }
    var elapsed: Double? {
        guard let created else { return nil }
        return (running ? Date() : (updated ?? Date())).timeIntervalSince(created)
    }
    var gate: String? { events.last { $0.kind == "gate.decided" }?.detail["decision"]?.string }
    var reason: String? { events.last { $0.kind == status }?.detail["reason"]?.string }
    var question: String? { events.last { $0.kind == "NEEDS_USER_INPUT" }?.detail["question"]?.string }
    var planned: [(name: String, dependencies: [String])] {
        guard let plan = events.last(where: { $0.kind == "PLANNING" && $0.detail["nodes"] != nil }) else { return [] }
        return plan.detail["nodes"]?.array.map { ($0["name"]?.string ?? "?", $0["dependencies"]?.array.compactMap(\.string) ?? []) } ?? []
    }
    func nodeState(_ name: String) -> String {
        guard let last = events.last(where: { $0.kind.hasPrefix("node.") && $0.detail["node"]?.string == name }) else {
            return running ? "waiting" : "not run"
        }
        return String(last.kind.dropFirst(5))
    }
    var verdicts: [String: Int] {
        Dictionary(grouping: claims.compactMap(\.verdict), by: { $0 }).mapValues(\.count)
    }
    var backed: Int { claims.filter { ["observed", "supported"].contains($0.classification) }.count }

    // MARK: networking

    static func request(_ store: SessionStore, _ path: String, method: String = "GET", query: [URLQueryItem] = [],
                         body: Data? = nil, key: String? = nil) async throws -> Data {
        let (url, token) = try await store.taskService()
        guard ["localhost", "127.0.0.1", "::1"].contains(url.host ?? "") else { throw EngineError("Aethyros needs its local service.") }
        var endpoint = url.appending(path: path)
        if !query.isEmpty { endpoint.append(queryItems: query) }
        var request = URLRequest(url: endpoint, timeoutInterval: 15)
        request.httpMethod = method
        request.httpBody = body
        request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        if let key { request.setValue(key, forHTTPHeaderField: "Idempotency-Key") }
        let (data, response) = try await URLSession.shared.data(for: request)
        let code = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard (200..<300).contains(code) else {
            let reply = try? JSONDecoder().decode(JSONValue.self, from: data)
            let detail = reply?["detail"]
            // Validation errors come as a list; show their messages rather than a bare status code. Memory refusals
            // carry a typed reason instead.
            let text = detail?.string ?? reply?["refused"]?.string ?? detail?.array.compactMap { $0["msg"]?.string }.joined(separator: "; ")
            throw EngineError(text.flatMap { $0.isEmpty ? nil : $0 } ?? "The Aethyros service answered \(code).", statusCode: code)
        }
        return data
    }

    func raw(_ store: SessionStore, _ path: String, method: String = "GET", body: Data? = nil, key: String? = nil) async throws -> Data {
        try await Self.request(store, path, method: method, body: body, key: key)
    }

    func json(_ store: SessionStore, _ path: String, query: [URLQueryItem] = []) async throws -> JSONValue {
        try JSONDecoder().decode(JSONValue.self, from: await Self.request(store, path, query: query))
    }

    private static let dates: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f
    }()
    private static func date(_ value: JSONValue?) -> Date? {
        guard let text = value?.string else { return nil }
        return dates.date(from: text) ?? ISO8601DateFormatter().date(from: text)
    }

    func refreshTasks(_ store: SessionStore) async {
        do {
            let rows = try await json(store, "v1/tasks", query: [URLQueryItem(name: "limit", value: "40")])
            tasks = rows.array.map { row in
                AethyrosTask(id: row["id"]?.string ?? "", objective: row["objective"]?.string ?? "", strategy: row["strategy"]?.string ?? "direct",
                           mode: row["execution"]?["mode"]?.string, status: row["status"]?.string ?? "", maxCalls: row["max_dispatches"]?.int)
            }
            available = true
            if selectedID == nil { selectedID = tasks.first?.id }
        } catch {
            available = false
            self.error = error.localizedDescription
        }
    }

    /// Whether the service has answered a status check since the app started; until then the sidebar says Starting.
    private(set) var answered = false

    /// The status indicator's data: each part of the system checked by the service now (/v1/status), and whether the
    /// service answered at all.
    func refreshSystem(_ store: SessionStore) async {
        do {
            health = try await json(store, "v1/status")
            available = true
            answered = true
        } catch {
            health = nil
            available = false
        }
        healthChecked = .now
        if memory == nil { memory = try? await json(store, "v1/memory/settings") }
    }

    struct SystemHealth {
        enum Level { case up, degraded, down, starting }
        struct Part { let name: String; let state: String; let note: String }
        var level: Level
        var title: String
        var detail: String
        var parts: [Part]
        var busy: Bool
    }

    /// What the sidebar shows: the engine connection is the app's own knowledge; everything else comes from the service.
    func systemHealth(engineConnected: Bool) -> SystemHealth {
        let p = health?["parts"]
        func part(_ key: String, _ name: String) -> SystemHealth.Part {
            let state = p?[key]?["state"]?.string ?? "unknown"
            var note = ["up": "Running", "down": "Down", "off": "Off", "unknown": "Not checked"][state] ?? state
            if state == "up", let ms = p?[key]?["ms"]?.int { note += " · \(ms) ms" }
            if state == "down", let error = p?[key]?["error"]?.string { note += " · " + error }
            return .init(name: name, state: state, note: note)
        }
        let running = p?["service"]?["running"]?.int ?? 0
        let learning = p?["service"]?["learning"]?.int ?? 0
        var parts = [SystemHealth.Part(name: "Aethyros Engine", state: engineConnected ? "up" : "down", note: engineConnected ? "Connected" : "Not connected"),
                     .init(name: "Aethyros service", state: available && health != nil ? "up" : "down",
                           note: available && health != nil ? (running + learning == 0 ? "Idle" : "\(running) running · \(learning) learning") : "Not answering")]
        if health != nil { parts += [part("database", "Database"), part("engine", "Engine, seen by the service"), part("memory_tools", "Memory tools (MCP)")] }
        let busy = running + learning > 0
        if health == nil && (!answered || !engineConnected) {
            return .init(level: .starting, title: "Starting…", detail: "Waiting for the engine and the service", parts: parts, busy: false)
        }
        let down = parts.filter { $0.state == "down" }
        if down.contains(where: { $0.name == "Aethyros service" || $0.name == "Database" || $0.name == "Aethyros Engine" }) {
            return .init(level: .down, title: "Aethyros · Down", detail: down.map(\.name).joined(separator: ", ") + " not working", parts: parts, busy: false)
        }
        if !down.isEmpty || parts.contains(where: { $0.state == "unknown" }) {
            return .init(level: .degraded, title: "Aethyros · Degraded",
                         detail: (down.isEmpty ? parts.filter { $0.state == "unknown" } : down).map(\.name).joined(separator: ", "),
                         parts: parts, busy: busy)
        }
        return .init(level: .up, title: "Aethyros · Live",
                     detail: running > 0 ? "Working on \(running) turn\(running == 1 ? "" : "s")" : learning > 0 ? "Learning from a session" : "All parts running",
                     parts: parts, busy: busy)
    }

    /// Loads the selected task; on later calls fetches only new trace events.
    func refreshSelected(_ store: SessionStore) async {
        guard let id = selectedID, settledFor != id else { return }
        if loadedFor != id {
            loadedFor = id
            traceCursor = 0
            events = []; claims = []; answer = nil; uncertainties = []; sources = []; profile = nil; status = ""
        }
        do {
            let head = try await json(store, "v1/tasks/\(id)")
            status = head["status"]?.string ?? ""
            created = Self.date(head["created_at"])
            updated = Self.date(head["updated_at"])
            while true {
                let page = try await json(store, "v1/tasks/\(id)/trace", query: [URLQueryItem(name: "after", value: String(traceCursor))]).array
                let parsed = page.compactMap { row -> TraceEvent? in
                    guard let seq = row["seq"]?.int, let kind = row["kind"]?.string else { return nil }
                    return TraceEvent(seq: seq, kind: kind, detail: row["detail"] ?? .null, at: Self.date(row["created_at"]))
                }
                guard loadedFor == id else { return }
                events.append(contentsOf: parsed)
                traceCursor = parsed.last?.seq ?? traceCursor
                if page.count < 100 { break }
            }
            if sources.isEmpty {
                sources = (try? await json(store, "v1/tasks/\(id)/sources"))?.array.map { ($0["id"]?.string ?? "", $0["text"]?.string ?? "") } ?? []
            }
            let result = try await json(store, "v1/tasks/\(id)/result")
            answer = result["result"]?["answer"]?.string
            uncertainties = result["result"]?["uncertainties"]?.array.compactMap(\.string) ?? []
            if let ledger = try? await json(store, "v1/tasks/\(id)/claims") {
                claims = ledger["claims"]?.array.map { row in
                    let links = row["evidence"]?.array ?? []
                    return Claim(ordinal: row["ordinal"]?.int ?? 0, statement: row["statement"]?.string ?? "",
                                 classification: row["classification"]?.string ?? "", verdict: row["verification"]?["verdict"]?.string,
                                 sources: links.compactMap { $0["source_id"]?.string },
                                 stale: links.contains { $0["stale"]?.bool == true || $0["withdrawn"]?.bool == true })
                } ?? []
                disagreements = ledger["disagreements"]?.array.count ?? 0
            }
            profile = try? await json(store, "v1/tasks/\(id)/strategy")
            if let index = tasks.firstIndex(where: { $0.id == id }), tasks[index].status != status {
                let t = tasks[index]
                tasks[index] = AethyrosTask(id: t.id, objective: t.objective, strategy: t.strategy, mode: t.mode, status: status, maxCalls: t.maxCalls)
            }
            error = nil
            if !running { settledFor = id }
        } catch {
            self.error = error.localizedDescription
        }
    }

    func select(_ id: String) {
        selectedID = id
        settledFor = nil
    }

    // MARK: actions

    struct Draft {
        var objective = ""
        var records = ""
        var strategy = "direct"     // direct | adaptive | compare
        var mode = "adaptive"       // fast | adaptive | deep
    }

    func submit(_ store: SessionStore, draft: Draft) async -> Bool {
        guard let model = store.model else { error = "Choose a model in the Aethyros composer first."; return false }
        submitting = true
        defer { submitting = false }
        let sources: [[String: String]] = draft.records.split(separator: "\n").map(String.init)
            .filter { !$0.trimmingCharacters(in: .whitespaces).isEmpty }.enumerated()
            .map { ["id": "source-\($0.offset + 1)", "text": $0.element] }
        func body(_ strategy: String, comparison: String? = nil) -> [String: Any] {
            var body: [String: Any] = ["objective": draft.objective, "strategy": strategy, "sources": sources,
                                       "model": ["providerID": model.providerID, "modelID": model.modelID]]
            if strategy == "adaptive" { body["execution"] = ["mode": draft.mode] }
            if let comparison { body["comparison_id"] = comparison }
            return body
        }
        do {
            let key = UUID().uuidString
            var admitted: String
            if draft.strategy == "compare" {
                _ = try await Self.request(store, "v1/tasks", method: "POST", body: JSONSerialization.data(withJSONObject: body("direct", comparison: key)), key: key + "-direct")
                admitted = try await admit(store, body("fixed", comparison: key), key: key)
            } else {
                admitted = try await admit(store, body(draft.strategy), key: key)
            }
            await refreshTasks(store)
            select(admitted)
            error = nil
            return true
        } catch {
            self.error = error.localizedDescription
            return false
        }
    }

    private func admit(_ store: SessionStore, _ body: [String: Any], key: String) async throws -> String {
        let data = try await Self.request(store, "v1/tasks", method: "POST", body: JSONSerialization.data(withJSONObject: body), key: key)
        return (try JSONDecoder().decode(JSONValue.self, from: data))["id"]?.string ?? ""
    }

    func cancel(_ store: SessionStore) async {
        guard let id = selectedID else { return }
        do { _ = try await Self.request(store, "v1/tasks/\(id)/cancel", method: "POST") } catch { self.error = error.localizedDescription }
    }

    func revalidate(_ store: SessionStore) async {
        guard let id = selectedID else { return }
        do {
            _ = try await Self.request(store, "v1/tasks/\(id)/revalidate", method: "POST")
            settledFor = nil
            await refreshSelected(store)
        } catch { self.error = error.localizedDescription }
    }

    func assess(_ store: SessionStore, outcome: String) async {
        guard let id = selectedID else { return }
        let body: [String: Any] = ["assessor": "workspace owner", "method": "reviewed in the Aethyros workspace", "outcome": outcome]
        do {
            _ = try await Self.request(store, "v1/observations/\(id)/assessment", method: "POST", body: JSONSerialization.data(withJSONObject: body))
            await refreshSystem(store)
        } catch { self.error = error.localizedDescription }
    }
}
