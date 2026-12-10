import Foundation

/// A provider Aethyros adds to the engine on its own: any OpenAI-compatible service (base URL + API key), with the
/// model list read from the service itself. Stored in ~/.aethyros/providers.json (no keys there); the key goes to the
/// engine's own credential store through /auth/<id>, like every other provider.
struct CustomProvider: Codable, Identifiable, Equatable {
    var id: String
    var name: String
    var baseURL: String
    var models: [CustomModel]
    var refreshed: Date?
}

struct CustomModel: Codable, Equatable, Hashable, Identifiable {
    var id: String
    var name: String
    var context: Int?
    var output: Int?
    var tools: Bool
}

enum AethyrosProviders {
    nonisolated static var root: URL {
        ProcessInfo.processInfo.environment["AETHYROS_DATA"].map { URL(filePath: $0) }
            ?? FileManager.default.homeDirectoryForCurrentUser.appending(path: ".aethyros")
    }
    nonisolated static var file: URL { root.appending(path: "providers.json") }

    private struct Registry: Codable { var providers: [CustomProvider] }

    nonisolated static func load() -> [CustomProvider] {
        guard let data = try? Data(contentsOf: file) else { return [] }
        let decoder = JSONDecoder(); decoder.dateDecodingStrategy = .iso8601
        return (try? decoder.decode(Registry.self, from: data))?.providers ?? []
    }

    nonisolated static func save(_ providers: [CustomProvider]) throws {
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let encoder = JSONEncoder(); encoder.dateEncodingStrategy = .iso8601; encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        try encoder.encode(Registry(providers: providers)).write(to: file, options: .atomic)
    }

    /// Provider entries for the engine configuration (the `provider` map of the engine config).
    nonisolated static func engineEntries() -> [String: Any] {
        var entries: [String: Any] = [:]
        for provider in load() {
            var models: [String: Any] = [:]
            for model in provider.models {
                var entry: [String: Any] = ["name": model.name, "tool_call": model.tools]
                var limit: [String: Any] = [:]
                if let context = model.context { limit["context"] = context }
                limit["output"] = model.output ?? min(model.context ?? 8192, 16384)
                if limit["context"] != nil { entry["limit"] = limit }
                models[model.id] = entry
            }
            entries[provider.id] = ["npm": "@ai-sdk/openai-compatible", "name": provider.name,
                                    "options": ["baseURL": provider.baseURL], "models": models]
        }
        return entries
    }

    /// Reads the service's own model list: GET <base>/models (OpenAI and OpenRouter shapes).
    static func fetchModels(baseURL: String, key: String) async throws -> [CustomModel] {
        guard var url = URL(string: baseURL.trimmingCharacters(in: .whitespacesAndNewlines)), url.scheme == "https" || url.host == "localhost" || url.host == "127.0.0.1" else {
            throw EngineError("Use an https base URL, for example https://api.example.com/v1.")
        }
        url.append(path: "models")
        var request = URLRequest(url: url, timeoutInterval: 20)
        request.setValue("Bearer " + key.trimmingCharacters(in: .whitespacesAndNewlines), forHTTPHeaderField: "Authorization")
        let (data, response) = try await URLSession.shared.data(for: request)
        let code = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard (200..<300).contains(code) else { throw EngineError("The provider answered \(code) when asked for its models.") }
        let json = try JSONDecoder().decode(JSONValue.self, from: data)
        let rows = json["data"]?.array ?? json.array
        let models = rows.compactMap { row -> CustomModel? in
            guard let id = row["id"]?.string else { return nil }
            // Skip models that only embed or only make images: Aethyros needs text out.
            if row["embeddings"]?.bool == true { return nil }
            let outputs = row["architecture"]?["output_modalities"]?.array.compactMap(\.string) ?? ["text"]
            if !outputs.contains("text") { return nil }
            let parameters = row["supported_parameters"]?.array.compactMap(\.string)
            return CustomModel(id: id, name: row["name"]?.string ?? id,
                               context: row["context_length"]?.int ?? row["top_provider"]?["context_length"]?.int,
                               output: row["top_provider"]?["max_completion_tokens"]?.int,
                               tools: parameters.map { $0.contains("tools") } ?? true)
        }
        guard !models.isEmpty else { throw EngineError("The provider listed no text models.") }
        return models.sorted { $0.id.localizedStandardCompare($1.id) == .orderedAscending }
    }

    /// A provider id the engine accepts: lowercase letters, digits and dashes.
    static func slug(_ name: String) -> String {
        let cleaned = name.lowercased().map { $0.isLetter || $0.isNumber ? $0 : "-" }
        return String(cleaned).split(separator: "-").joined(separator: "-")
    }
}
