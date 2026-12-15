import AppKit
import Darwin
import Foundation

/// Aethyros Engine: the agent engine the app runs as a sidecar — sessions, tools, providers, MCP. It began
/// as a fork of an open-source engine (MIT; its notice ships in the app's Licenses folder) and is built from this
/// repository with Aethyros's own names: AETHYROS_ENGINE_* settings, the x-aethyros-directory header, the aethyros
/// data folder and login.
struct EngineError: LocalizedError {
    let errorDescription: String?
    let statusCode: Int?
    init(_ message: String, statusCode: Int? = nil) {
        errorDescription = message
        self.statusCode = statusCode
    }
}

struct EngineConnection: Sendable {
    let url: URL
    let authorization: String?
    /// The engine's login name (its sidecar sets it).
    static let user = "aethyros"
    /// The header that names the folder a request works in: part of the engine's protocol.
    static let directoryHeader = "x-aethyros-directory"

    /// The folder a request works in when it names none: Aethyros's workspace, where the service runs every chat.
    /// The engine keeps one context per folder, each with its own MCP servers; a request without a folder used to open
    /// a second context in the engine's own folder and start every MCP server twice.
    let defaultDirectory: String?

    init(url: URL, username: String? = nil, password: String? = nil, defaultDirectory: String? = nil) {
        self.url = url
        self.defaultDirectory = defaultDirectory
        authorization = password.map { "Basic " + Data("\(username ?? Self.user):\($0)".utf8).base64EncodedString() }
    }

    private func request(_ path: String, directory: String?, method: String, body: Data?) throws -> URLRequest {
        guard let endpoint = URL(string: path, relativeTo: url)?.absoluteURL else { throw EngineError("Invalid engine URL") }
        var request = URLRequest(url: endpoint)
        request.httpMethod = method
        request.setValue(authorization, forHTTPHeaderField: "Authorization")
        if let directory = directory ?? defaultDirectory {
            let encoded = directory.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed)
            request.setValue(encoded, forHTTPHeaderField: Self.directoryHeader)
        }
        if let body {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = body
        }
        return request
    }

    func data(_ path: String, directory: String? = nil, method: String = "GET", body: Data? = nil) async throws -> Data {
        let request = try request(path, directory: directory, method: method, body: body)
        #if AETHYROS_DIAGNOSTICS
        if ProcessInfo.processInfo.environment["AETHYROS_SMOKE_PROMPT"] != nil {
            try? FileHandle.standardOutput.write(contentsOf: Data("AETHYROS_HTTP \(method) \(path)\n".utf8))
        }
        #endif
        // Run detached so a cancelled caller never drops the connection mid-flight: the engine tears down the
        // lazily-built skill/agent/provider layers when a first request disconnects, and the next prompt then
        // fails with Interrupt(1). Verified with halo-probe/drop-probe.py.
        let (data, response) = try await Task.detached { try await Self.http.data(for: request) }.value
        guard let http = response as? HTTPURLResponse, (200..<300).contains(http.statusCode) else {
            let status = (response as? HTTPURLResponse)?.statusCode ?? 0
            let detail = (try? JSONDecoder().decode(ServerFailure.self, from: data))?.message
            throw EngineError(detail ?? "The Aethyros Engine answered \(status)")
        }
        return data
    }

    func get<T: Decodable>(_ path: String, directory: String? = nil, as: T.Type = T.self) async throws -> T {
        let payload = try await data(path, directory: directory)
        return try JSONDecoder().decode(T.self, from: payload)
    }

    func post<T: Encodable>(_ path: String, directory: String? = nil, body: T) async throws -> Data {
        try await data(path, directory: directory, method: "POST", body: JSONEncoder().encode(body))
    }

    func events() async throws -> URLSession.AsyncBytes {
        var stream = try request("/global/event", directory: nil, method: "GET", body: nil)
        stream.timeoutInterval = 180
        stream.setValue("text/event-stream", forHTTPHeaderField: "Accept")
        let (bytes, response) = try await Self.http.bytes(for: stream)
        guard (response as? HTTPURLResponse)?.statusCode == 200 else { throw EngineError("The Aethyros Engine's event stream is unavailable") }
        return bytes
    }

    private struct ServerFailure: Decodable { let message: String? }
    private static let http: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 25
        config.timeoutIntervalForResource = 24 * 60 * 60
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        return URLSession(configuration: config)
    }()
}

@MainActor
final class LocalSidecar {
    /// The packaged app's own task runtime: a portable Python with the service and an embedded PostgreSQL.
    /// Used when no external service or database is configured in the environment.
    nonisolated static var bundledPython: URL? {
        guard let python = Bundle.main.resourceURL?.appending(path: "python/bin/python3.12"),
              FileManager.default.isExecutableFile(atPath: python.path(percentEncoded: false)) else { return nil }
        return python
    }

    /// Whether this launch can run Aethyros tasks at all: an external service, an external database, or the bundle's own.
    nonisolated static var tasksAvailable: Bool {
        let env = ProcessInfo.processInfo.environment
        return env["AETHYROS_URL"] != nil || env["AETHYROS_DATABASE_URL"] != nil || bundledPython != nil
    }

    private var process: Process?
    private var taskProcess: Process?
    private(set) var taskURL: URL?
    private(set) var taskToken: String?
    private var input: Pipe?
    private var diagnostics: FileHandle?

    func start() async throws -> EngineConnection {
        let environment = ProcessInfo.processInfo.environment
        if let rawURL = environment["AETHYROS_SERVER_URL"], let url = URL(string: rawURL), url.host != nil {
            return EngineConnection(url: url, username: environment["AETHYROS_SERVER_USERNAME"], password: environment["AETHYROS_SERVER_PASSWORD"])
        }
        guard let resources = Bundle.main.resourceURL else { throw EngineError("Aethyros’s application resources are missing") }
        let host = resources.appending(path: "sidecar/sidecar-host.mjs")
        guard FileManager.default.fileExists(atPath: host.path(percentEncoded: false)) else {
            throw EngineError("The Aethyros Engine is missing from this app bundle")
        }
        let home = FileManager.default.homeDirectoryForCurrentUser
        // The engine's own profile: keys, sessions, config and caches under ~/.aethyros/engine, shared with no
        // other app. A development or QA launch that names its own folders (XDG_*) keeps them.
        let profile = EngineProfile.folders(environment, home: home)
        try await EngineProfile.adopt(profile, home: home)
        let state = profile.state
        try FileManager.default.createDirectory(at: state, withIntermediateDirectories: true)
        let logFolder = environment["XDG_STATE_HOME"] == nil ? home.appending(path: "Library/Logs/Aethyros") : state.appending(path: "aethyros-logs")
        try FileManager.default.createDirectory(at: logFolder, withIntermediateDirectories: true)
        let logURL = logFolder.appending(path: "engine.log")
        if !FileManager.default.fileExists(atPath: logURL.path(percentEncoded: false)) { FileManager.default.createFile(atPath: logURL.path(percentEncoded: false), contents: nil, attributes: [.posixPermissions: 0o600]) }
        let log = try FileHandle(forWritingTo: logURL)
        try log.truncate(atOffset: 0)
        diagnostics = log

        let port = try allocatePort()
        let password = UUID().uuidString + UUID().uuidString
        let service = Process()
        let bundledNode = resources.appending(path: "bin/node")
        guard FileManager.default.isExecutableFile(atPath: bundledNode.path(percentEncoded: false)) else { throw EngineError("The bundled Node runtime is missing") }
        service.executableURL = bundledNode
        let bridge = resources.appending(path: "aethyros/bounded-engine.mjs")
        let enableTasks = (environment["AETHYROS_DATABASE_URL"] != nil || Self.bundledPython != nil) && FileManager.default.fileExists(atPath: bridge.path)
        service.arguments = (enableTasks ? ["--import", bridge.path(percentEncoded: false)] : []) + [host.path(percentEncoded: false)]
        // The engine works in Aethyros's workspace by default: the same context the service uses (one set of MCP servers).
        service.currentDirectoryURL = URL(filePath: SessionStore.aethyrosWorkspace())
        var childEnvironment = environment
        childEnvironment.removeValue(forKey: "DEBUG")
        // Configuration layered over the user's own engine config: Aethyros's registered providers (never replacing a
        // provider of the same id the user defined) and, with tasks enabled, the hidden analysis agent.
        let raw = Data((environment["AETHYROS_ENGINE_CONFIG_CONTENT"] ?? "{}").utf8)
        if var config = (try? JSONSerialization.jsonObject(with: raw, options: [.json5Allowed])) as? [String: Any] {
            var providers = config["provider"] as? [String: Any] ?? [:]
            for (id, entry) in AethyrosProviders.engineEntries() where providers[id] == nil { providers[id] = entry }
            if !providers.isEmpty { config["provider"] = providers }
            // No built-in free tier: the engine's own hosted provider and the free models it fetches are off.
            // Aethyros reaches only the providers you connect.
            var disabled = config["disabled_providers"] as? [String] ?? []
            if !disabled.contains("opencode") { disabled.append("opencode") }
            config["disabled_providers"] = disabled
            if enableTasks {
                var agents = config["agent"] as? [String: Any] ?? [:]
                agents["aethyros-native"] = ["description": "Aethyros evidence analysis", "mode": "subagent",
                                          "hidden": true, "steps": 1, "permission": ["*": "ask"]]
                // Dual-brain Aethyros: the worker and Aethyros's brain are full agents with the engine's tools,
                // the user's MCP servers and skills. Changing files, running commands and driving the browser ask the
                // user first (cards in Aethyros's group chat); reading, searching and fetching do not.
                let skillWrite = ["aethyros_skills_add_skill": "ask", "aethyros_add_skill": "ask"]
                let guarded = ["edit": "ask", "bash": "ask", "browse_*": "ask", "browser_*": "ask"].merging(skillWrite) { _, new in new }
                let delegation = ["*": "deny", AethyrosAgent.researcher: "allow", AethyrosAgent.implementer: "allow", AethyrosAgent.evaluator: "allow"]
                var workerPermission: [String: Any] = guarded
                workerPermission["task"] = delegation
                var directPermission: [String: Any] = skillWrite
                directPermission["task"] = delegation
                let noDelegation = guarded.merging(["task": "deny"]) { _, new in new }
                // Each agent carries Aethyros's own prompt, in place of the engine's stock one.
                agents[AethyrosAgent.worker] = ["description": "Aethyros worker: does the user's task under Aethyros's supervision",
                                                "mode": "subagent", "hidden": true, "permission": workerPermission, "prompt": AethyrosAgent.base + AethyrosAgent.delegation]
                agents[AethyrosAgent.brain] = ["description": "Aethyros brain: investigates in the background and supervises the worker",
                                               "mode": "subagent", "hidden": true, "permission": noDelegation, "prompt": AethyrosAgent.base]
                agents[AethyrosAgent.direct] = ["description": "Aethyros Direct: the worker alone, no supervision",
                                                "mode": "subagent", "hidden": true, "permission": directPermission, "prompt": AethyrosAgent.base + AethyrosAgent.delegation]
                agents[AethyrosAgent.researcher] = ["description": "Read-only researcher. Reports evidence and uncertainty.",
                    "mode": "subagent", "permission": noDelegation.merging(["edit": "deny", "bash": "deny"]) { _, new in new },
                    "prompt": AethyrosAgent.base + "\nInvestigate the brief. Report concrete evidence and what remains uncertain. Do not edit or delegate."]
                agents[AethyrosAgent.implementer] = ["description": "Implements and verifies a bounded change.",
                    "mode": "subagent", "permission": noDelegation,
                    "prompt": AethyrosAgent.base + "\nImplement the assigned changes, stay inside their scope, and report exact verification. Do not delegate."]
                agents[AethyrosAgent.evaluator] = ["description": "Evaluator. Reviews work against acceptance criteria.",
                    "mode": "subagent", "permission": noDelegation.merging(["edit": "deny", "bash": "deny",
                        "aethyros_skills_add_skill": "deny", "aethyros_add_skill": "deny"]) { _, new in new },
                    "prompt": AethyrosAgent.base + "\nReview the work against the stated acceptance criteria. Check evidence, report concrete gaps and uncertainty, and do not edit or delegate."]
                config["agent"] = agents
                // Aethyros's own MCP server (aethyros/mcp_server.py): pattern memory, memory of earlier sessions
                // (aethyros_memory_search) and the worker's aethyros_ask, for the worker and the brain.
                if let python = Self.bundledPython, let resources = Bundle.main.resourceURL {
                    var servers = config["mcp"] as? [String: Any] ?? [:]
                    let command = [python.path(percentEncoded: false), "-E", "-s", "-B",
                                   resources.appending(path: "aethyros/mcp_server.py").path(percentEncoded: false)]
                    let mcpEnvironment = ["AETHYROS_DATA": environment["AETHYROS_DATA"] ?? home.appending(path: ".aethyros").path(percentEncoded: false)]
                    servers["aethyros"] = ["type": "local", "enabled": true, "command": command, "environment": mcpEnvironment]
                    servers["aethyros_skills"] = ["type": "local", "enabled": true,
                                                  "command": command + ["--skills"], "environment": mcpEnvironment]
                    config["mcp"] = servers
                }
            }
            if !config.isEmpty, let data = try? JSONSerialization.data(withJSONObject: config) {
                childEnvironment["AETHYROS_ENGINE_CONFIG_CONTENT"] = String(decoding: data, as: UTF8.self)
            }
        }

        childEnvironment["AETHYROS_ENGINE_CLIENT"] = "desktop"
        childEnvironment["XDG_DATA_HOME"] = profile.data.path(percentEncoded: false)
        childEnvironment["XDG_CONFIG_HOME"] = profile.config.path(percentEncoded: false)
        childEnvironment["XDG_CACHE_HOME"] = profile.cache.path(percentEncoded: false)
        childEnvironment["AETHYROS_ENGINE_EXPERIMENTAL_ICON_DISCOVERY"] = "true"
        childEnvironment["AETHYROS_ENGINE_EXPERIMENTAL_FILEWATCHER"] = "true"
        childEnvironment["AETHYROS_ENGINE_EXPERIMENTAL_BACKGROUND_SUBAGENTS"] = "true"
        childEnvironment["AETHYROS_ENGINE_DISABLE_EMBEDDED_WEB_UI"] = "true"
        childEnvironment["XDG_STATE_HOME"] = state.path(percentEncoded: false)
        childEnvironment["PATH"] = [home.appending(path: ".bun/bin").path(percentEncoded: false), home.appending(path: ".local/bin").path(percentEncoded: false), environment["PATH"] ?? "/usr/bin:/bin:/usr/sbin:/sbin"].joined(separator: ":")
        childEnvironment["AETHYROS_ENGINE_PROVIDER_DIAGNOSTICS"] = environment["AETHYROS_ENGINE_PROVIDER_DIAGNOSTICS"] ?? state.appending(path: "provider-diagnostics.jsonl").path(percentEncoded: false)
        service.environment = childEnvironment
        let pipe = Pipe()
        service.standardInput = pipe
        service.standardOutput = log
        service.standardError = log
        try service.run()
        input = pipe
        process = service
        let args = StartCommand(hostname: "127.0.0.1", port: port, password: password, userDataPath: state.path(percentEncoded: false))
        try sendLine(JSONEncoder().encode(args))
        let connection = EngineConnection(url: URL(string: "http://127.0.0.1:\(port)")!, username: EngineConnection.user, password: password,
                                          defaultDirectory: SessionStore.aethyrosWorkspace())
        for _ in 0..<90 {
            try Task.checkCancellation()
            if !service.isRunning { throw EngineError("The Aethyros Engine stopped during startup. See Library/Logs/Aethyros/engine.log.") }
            if (try? await connection.data("/global/health")) != nil { return connection }
            try await Task.sleep(for: .milliseconds(100))
        }
        stop()
        throw EngineError("The Aethyros Engine did not become ready")
    }

    func prepareTasks(connection: EngineConnection, workspace: String) async throws -> (URL, String) {
        let env = ProcessInfo.processInfo.environment
        if let raw = env["AETHYROS_URL"], let url = URL(string: raw), let token = env["AETHYROS_TOKEN"] {
            return (url, token)
        }
        if taskProcess?.isRunning == true, let taskURL, let taskToken { return (taskURL, taskToken) }
        // An external interpreter and database (development, QA) win; otherwise the bundle's own runtime starts its
        // embedded database under ~/.aethyros.
        let external = env["AETHYROS_PYTHON"].flatMap { python in env["AETHYROS_DATABASE_URL"].map { (python, $0) } }
        guard let python = external.map({ URL(filePath: $0.0) }) ?? Self.bundledPython,
              let resources = Bundle.main.resourceURL, let basic = connection.authorization,
              let encoded = basic.split(separator: " ").last, let data = Data(base64Encoded: String(encoded)),
              let credential = String(data: data, encoding: .utf8), let split = credential.firstIndex(of: ":") else {
            throw EngineError("This build has no Aethyros runtime. Configure AETHYROS_PYTHON and AETHYROS_DATABASE_URL to open a task.")
        }
        let port = try allocatePort()
        let token = UUID().uuidString + UUID().uuidString
        let url = URL(string: "http://127.0.0.1:\(port)")!
        let child = Process()
        child.executableURL = python
        child.currentDirectoryURL = resources
        var childEnvironment = ["AETHYROS_TOKEN":token, "AETHYROS_WORKSPACE":workspace,
                                "AETHYROS_SERVER_URL":connection.url.absoluteString,
                                "AETHYROS_SERVER_PASSWORD":String(credential[credential.index(after: split)...]),
                                "AETHYROS_SERVER_USERNAME":String(credential[..<split]), "PYTHONDONTWRITEBYTECODE":"1",
                                // Per-provider route (engine.py `auto`): keyed providers such as Numes take the bounded
                                // route, which sends only Aethyros's instruction and records instead of the agent prompt
                                // and tool schemas (~20k tokens).
                                "AETHYROS_ROUTE": env["AETHYROS_ROUTE"] ?? "auto"]
        let home = FileManager.default.homeDirectoryForCurrentUser
        var logURL: URL?
        if let external {
            child.arguments = ["-m","uvicorn","aethyros.api:app","--factory","--host","127.0.0.1","--port",String(port),"--no-access-log"]
            childEnvironment["AETHYROS_DATABASE_URL"] = external.1
        } else {
            // -E -s -B: no PYTHON* variables, no user site-packages, no bytecode written into the signed bundle.
            child.arguments = ["-E", "-s", "-B", "-m", "aethyros.desktop"]
            childEnvironment["AETHYROS_DATA"] = env["AETHYROS_DATA"] ?? home.appending(path: ".aethyros").path(percentEncoded: false)
            childEnvironment["AETHYROS_PORT"] = String(port)
            childEnvironment["HOME"] = home.path(percentEncoded: false)
            childEnvironment["TMPDIR"] = NSTemporaryDirectory()
            childEnvironment["LANG"] = "en_US.UTF-8"
            childEnvironment["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
            let folder = env["XDG_STATE_HOME"].map { URL(filePath: $0).appending(path: "aethyros-logs") } ?? home.appending(path: "Library/Logs/Aethyros")
            try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            let file = folder.appending(path: "service.log")
            FileManager.default.createFile(atPath: file.path(percentEncoded: false), contents: nil, attributes: [.posixPermissions: 0o600])
            if let handle = try? FileHandle(forWritingTo: file) {
                child.standardOutput = handle
                child.standardError = handle
                logURL = file
            }
        }
        child.environment = childEnvironment
        try child.run()
        taskProcess = child
        taskURL = url
        taskToken = token
        // The bundled runtime creates its database on first use, which takes a few seconds on a cold machine.
        for _ in 0..<(external == nil ? 600 : 60) {
            if !child.isRunning {
                taskProcess = nil; taskURL = nil; taskToken = nil
                throw EngineError(logURL.map { "Aethyros could not start its service. See \($0.path(percentEncoded: false))." }
                                    ?? "Aethyros could not open its database. Check the configured workspace.")
            }
            var probe = URLRequest(url: url.appending(path: "health"))
            probe.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
            if let (_, response) = try? await URLSession.shared.data(for: probe), (response as? HTTPURLResponse)?.statusCode == 200 {
                return (url, token)
            }
            try await Task.sleep(for: .milliseconds(100))
        }
        throw EngineError("Aethyros service startup timed out.")
    }

    func stop() {
        if taskProcess?.isRunning == true { taskProcess?.terminate() }
        taskProcess = nil
        taskToken = nil
        taskURL = nil
        if process?.isRunning == true { try? sendLine(Data(#"{"type":"stop"}"#.utf8)) }
        try? input?.fileHandleForWriting.close()
        input = nil
        try? diagnostics?.close()
        diagnostics = nil
        process = nil
    }

    private func sendLine(_ payload: Data) throws {
        var line = payload
        line.append(10)
        try input?.fileHandleForWriting.write(contentsOf: line)
    }

    private struct StartCommand: Encodable {
        let type = "start"
        let hostname: String
        let port: UInt16
        let password: String
        let userDataPath: String
    }

    private func allocatePort() throws -> UInt16 {
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else { throw EngineError("Could not allocate a loopback socket") }
        defer { close(fd) }
        var address = sockaddr_in(sin_len: UInt8(MemoryLayout<sockaddr_in>.size), sin_family: sa_family_t(AF_INET),
                                  sin_port: 0, sin_addr: in_addr(s_addr: inet_addr("127.0.0.1")), sin_zero: (0,0,0,0,0,0,0,0))
        var size = socklen_t(MemoryLayout<sockaddr_in>.size)
        let bound = withUnsafePointer(to: &address) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(fd, $0, size) } }
        guard bound == 0 else { throw EngineError("Could not bind the engine to loopback") }
        let named = withUnsafeMutablePointer(to: &address) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { getsockname(fd, $0, &size) } }
        guard named == 0 else { throw EngineError("Could not read the engine's port") }
        return UInt16(bigEndian: address.sin_port)
    }
}


/// The Aethyros Engine's own folders. Before, the engine kept its keys, sessions and config in the folders
/// every OpenCode-based app shares (~/.local/share/opencode, ~/.config/opencode); the first start of this build copies
/// them once into ~/.aethyros/engine and leaves the originals untouched.
enum EngineProfile {
    struct Folders { var data: URL; var config: URL; var cache: URL; var state: URL }

    static func folders(_ environment: [String: String], home: URL) -> Folders {
        let root = home.appending(path: ".aethyros/engine")
        func folder(_ key: String, _ name: String) -> URL { environment[key].map { URL(filePath: $0) } ?? root.appending(path: name) }
        return Folders(data: folder("XDG_DATA_HOME", "data"), config: folder("XDG_CONFIG_HOME", "config"),
                       cache: folder("XDG_CACHE_HOME", "cache"), state: folder("XDG_STATE_HOME", "state"))
    }

    /// Creates the folders; on the first start, copies the shared engine data in (keys, sessions, snapshots, config).
    static func adopt(_ profile: Folders, home: URL) async throws {
        let manager = FileManager.default
        for url in [profile.data, profile.config, profile.cache, profile.state] {
            try manager.createDirectory(at: url, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        }
        // The engine names its own subfolder inside each; that is where the shared data goes.
        // From the folders every OpenCode-based app shares, into the engine's own "aethyros" folders.
        let pairs = [(home.appending(path: ".local/share/opencode"), profile.data.appending(path: "aethyros")),
                     (home.appending(path: ".config/opencode"), profile.config.appending(path: "aethyros"))]
        let marker = profile.data.appending(path: ".adopted")
        guard !manager.fileExists(atPath: marker.path(percentEncoded: false)) else { return }
        let jobs = pairs.map { [$0.0, $0.1] }
        try await Task.detached(priority: .userInitiated) { try copy(jobs) }.value
        manager.createFile(atPath: marker.path(percentEncoded: false), contents: Data(Date().ISO8601Format().utf8))
    }

    /// Copies each [from, to] pair that has a source and no copy yet: beside the target first, then moved into place,
    /// so a copy cut short is never taken for a complete one. The engine's own logs are left behind.
    nonisolated private static func copy(_ jobs: [[URL]]) throws {
        let manager = FileManager.default
        for job in jobs {
            let from = job[0], to = job[1]
            guard manager.fileExists(atPath: from.path(percentEncoded: false)), !manager.fileExists(atPath: to.path(percentEncoded: false)) else { continue }
            let partial = to.deletingLastPathComponent().appending(path: to.lastPathComponent + ".partial")
            try? manager.removeItem(at: partial)
            try manager.copyItem(at: from, to: partial)
            try? manager.removeItem(at: partial.appending(path: "log"))
            try manager.moveItem(at: partial, to: to)
        }
    }
}
