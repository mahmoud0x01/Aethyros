import Foundation
import SwiftUI

// Phase 6.09 · the Memory view: what Aethyros remembers for this workspace, where each item came from, how it was
// checked, how fresh it is, and a way to delete it. Instruction files stay listed beside it.

struct MemoryEvidence: Decodable, Hashable { let source_id: String; let text: String }
struct MemoryValidation: Decodable, Hashable {
    let kind: String
    let reviewer: String?
    let imported_from: String?
    let scorer: String?
}
struct MemoryContent: Decodable, Hashable {
    let statement: String?
    let classification: String?
    let evidence: [MemoryEvidence]?
    let validation: MemoryValidation?
    let outcome: String?
    let strategy: String?
    let mode: String?
    let dispatches: Int?
    let findings: Int?
}
struct MemoryRecord: Decodable, Identifiable, Hashable {
    let id: String
    let kind: String
    let source_task: String?
    let content: MemoryContent
    let status: String
    let retention_class: String
    let created_at: String
    let verified_at: String?
    let expires_at: String?
}
/// What Aethyros learned in Aethyros sessions (duo-v4): project knowledge, techniques, principles, sessions.
struct SessionMemory: Decodable, Identifiable, Hashable {
    let id: Int
    let kind: String
    let subject: String
    let title: String
    let learned: String?
    let uses: Int
    let body: String
    let applies: String
}
struct SessionMemoryList: Decodable { let memories: [SessionMemory] }
struct MemorySwitch: Codable, Equatable { var record: Bool; var retrieve: Bool }
struct MemorySettings: Codable, Equatable {
    var episodic: MemorySwitch
    var semantic: MemorySwitch
    var retention_days: Int
    var store_text: Bool
}

@Observable @MainActor
final class MemoryModel {
    var facts: [MemoryRecord] = []
    var episodes: [MemoryRecord] = []
    var learned: [SessionMemory] = []
    var settings: MemorySettings?
    var query = ""
    var searched = ""
    var available = true
    var loading = false
    var error: String?

    func request(_ store: SessionStore, _ path: String, method: String = "GET", query items: [URLQueryItem] = [],
                 body: Data? = nil) async throws -> Data {
        let (url, token) = try await store.taskService()
        guard ["localhost", "127.0.0.1", "::1"].contains(url.host ?? "") else { throw EngineError("Memory needs the local Aethyros service.") }
        var endpoint = url.appending(path: path)
        if !items.isEmpty { endpoint.append(queryItems: items) }
        var request = URLRequest(url: endpoint)
        request.httpMethod = method
        request.httpBody = body
        request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        let (data, response) = try await URLSession.shared.data(for: request)
        guard let http = response as? HTTPURLResponse, (200..<300).contains(http.statusCode) else {
            throw EngineError("Aethyros memory request failed (\((response as? HTTPURLResponse)?.statusCode ?? 0)).")
        }
        return data
    }

    func load(_ store: SessionStore) async {
        loading = true
        defer { loading = false }
        do {
            let decoder = JSONDecoder()
            settings = try decoder.decode(MemorySettings.self, from: try await request(store, "v1/memory/settings"))
            let text = query.trimmingCharacters(in: .whitespacesAndNewlines)
            var items = [URLQueryItem(name: "kind", value: "semantic"), URLQueryItem(name: "limit", value: "200")]
            if !text.isEmpty { items.append(URLQueryItem(name: "q", value: text)) }
            facts = try decoder.decode([MemoryRecord].self, from: try await request(store, "v1/memory", query: items))
            episodes = try decoder.decode([MemoryRecord].self, from: try await request(
                store, "v1/memory", query: [URLQueryItem(name: "kind", value: "episodic"), URLQueryItem(name: "limit", value: "50")]))
            var learnedQuery = [URLQueryItem(name: "limit", value: "200")]
            if text.count >= 2 { learnedQuery.append(URLQueryItem(name: "q", value: text)) }
            learned = (try? decoder.decode(SessionMemoryList.self, from: try await request(store, "v1/aethyros/memory", query: learnedQuery)))?.memories ?? []
            searched = text
            available = true
            error = nil
        } catch {
            available = false
            self.error = error.localizedDescription
        }
    }

    /// Sends only the changed setting, so two quick changes cannot overwrite each other.
    func save(_ store: SessionStore, _ change: [String: Any]) async {
        do {
            settings = try JSONDecoder().decode(MemorySettings.self, from: try await request(
                store, "v1/memory/settings", method: "PUT", body: try JSONSerialization.data(withJSONObject: change)))
            error = nil
        } catch { self.error = error.localizedDescription }
    }

    func forget(_ store: SessionStore, _ memory: SessionMemory) async {
        do {
            _ = try await request(store, "v1/aethyros/memory/\(memory.id)", method: "DELETE")
            await load(store)
        } catch { self.error = error.localizedDescription }
    }

    func delete(_ store: SessionStore, _ record: MemoryRecord, everythingFromTask: Bool) async {
        do {
            _ = try await request(store, "v1/memory/\(record.id)", method: "DELETE", query: [
                URLQueryItem(name: "scope", value: everythingFromTask ? "source" : "record"),
                URLQueryItem(name: "reason", value: "deleted in Aethyros")])
            await load(store)
        } catch { self.error = error.localizedDescription }
    }
}

struct MemoryPane: View {
    let store: SessionStore
    let accent: Color
    @State private var model = MemoryModel()
    @State private var pending: MemoryRecord?
    @State private var showEpisodes = false
    @State private var showSessions = false
    @State private var forgetting: SessionMemory?

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            if model.available, let settings = model.settings {
                switches(settings)
                search
                sessionMemory
                facts
                episodes
            } else if !model.loading {
                Text("Aethyros memory appears here when the local task service is running.")
                    .font(.system(size: 13)).foregroundStyle(.secondary)
            }
            if let error = model.error, model.available {
                Text(error).font(.system(size: 12)).foregroundStyle(.red)
            }
            instructions
        }
        .task(id: store.workspace) { await model.load(store) }
        .confirmationDialog("Forget this?", isPresented: Binding(get: { forgetting != nil }, set: { if !$0 { forgetting = nil } }),
                            presenting: forgetting) { memory in
            Button("Forget it", role: .destructive) { Task { await model.forget(store, memory) } }
        } message: { memory in
            Text("Aethyros will no longer recall \u{201C}\(memory.title)\u{201D} in later sessions.")
        }
        .confirmationDialog("Delete this memory?", isPresented: Binding(get: { pending != nil }, set: { if !$0 { pending = nil } }),
                            presenting: pending) { record in
            Button(record.kind == "episodic" ? "Delete this summary" : "Delete this fact", role: .destructive) {
                Task { await model.delete(store, record, everythingFromTask: false) }
            }
            if record.source_task != nil {
                Button("Delete all memory from its task", role: .destructive) {
                    Task { await model.delete(store, record, everythingFromTask: true) }
                }
            }
        } message: { _ in
            Text("The text is removed now. Tasks that used it keep a marker instead of the text, and the fact cannot be promoted again.")
        }
    }

    private func switches(_ settings: MemorySettings) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            toggle("Remember checked facts", "A claim becomes a fact only after a verifier or a named reviewer approves it.",
                   settings.semantic.record) { ["semantic": ["record": $0]] }
            toggle("Use facts in new tasks", "A task still asks for memory itself; retrieved facts are marked as memory, never as records.",
                   settings.semantic.retrieve) { ["semantic": ["retrieve": $0]] }
            toggle("Keep task history", "A short summary of each finished task, without its text, for performance figures.",
                   settings.episodic.record) { ["episodic": ["record": $0]] }
            Text("Only this workspace's owner can change these. Items expire after \(settings.retention_days) days.")
                .font(.system(size: 12)).foregroundStyle(.secondary)
        }
    }

    private func toggle(_ title: String, _ detail: String, _ value: Bool, _ change: @escaping (Bool) -> [String: Any]) -> some View {
        HStack(alignment: .center, spacing: 16) {
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.system(size: 14, weight: .medium))
                Text(detail).font(.system(size: 12)).foregroundStyle(.secondary)
            }.frame(maxWidth: .infinity, alignment: .leading)
            Toggle(title, isOn: Binding(get: { value }, set: { on in Task { await model.save(store, change(on)) } }))
                .toggleStyle(.switch).labelsHidden().tint(accent)
        }
    }

    private var search: some View {
        TextField("Search facts", text: $model.query)
            .textFieldStyle(.roundedBorder)
            .onSubmit { Task { await model.load(store) } }
            .accessibilityLabel("Search remembered facts")
    }

    /// What Aethyros learned from Aethyros sessions and recalls in later ones (follows the chat's Memory switch).
    @ViewBuilder private var sessionMemory: some View {
        let lessons = model.learned.filter { $0.kind != "episode" }
        let sessions = model.learned.filter { $0.kind == "episode" }
        VStack(alignment: .leading, spacing: 0) {
            Text("Learned in sessions").font(.system(size: 13, weight: .semibold)).padding(.bottom, 4)
            if lessons.isEmpty {
                Text("Nothing yet. After an Aethyros session that investigates a project or solves a problem, what Aethyros learned appears here.")
                    .font(.system(size: 13)).foregroundStyle(.secondary).padding(.vertical, 8)
            }
            ForEach(lessons) { memory in sessionRow(memory) }
            if !sessions.isEmpty {
                DisclosureGroup("Sessions (\(sessions.count))", isExpanded: $showSessions) {
                    ForEach(sessions) { memory in sessionRow(memory) }
                }
                .font(.system(size: 13, weight: .semibold)).padding(.top, 6)
            }
        }
    }

    private func sessionRow(_ memory: SessionMemory) -> some View {
        VStack(spacing: 0) {
            HStack(alignment: .top, spacing: 12) {
                Image(systemName: MemoryCard.symbol(memory.kind)).font(.system(size: 12)).foregroundStyle(accent).frame(width: 18).padding(.top, 2)
                VStack(alignment: .leading, spacing: 3) {
                    Text(memory.title).font(.system(size: 14, weight: .medium))
                    Text([MemoryCard.label(memory.kind), memory.learned.map { "learned \(day($0))" },
                          memory.uses > 0 ? "recalled \(memory.uses)×" : nil].compactMap { $0 }.joined(separator: " · "))
                        .font(.system(size: 12)).foregroundStyle(.secondary)
                    if !memory.subject.isEmpty && memory.subject != memory.title {
                        Text(memory.subject).font(.system(size: 11.5, design: .monospaced)).foregroundStyle(.secondary).lineLimit(1).truncationMode(.head)
                    }
                    Text(memory.body).font(.system(size: 12)).foregroundStyle(.secondary).lineLimit(3)
                }
                Spacer(minLength: 8)
                Button { forgetting = memory } label: { Image(systemName: "trash") }
                    .buttonStyle(.plain).foregroundStyle(.secondary).accessibilityLabel("Forget")
            }.padding(.vertical, 10).contentShape(Rectangle())
            Divider().opacity(0.35)
        }
        .contextMenu { Button("Forget…", role: .destructive) { forgetting = memory } }
    }

    @ViewBuilder private var facts: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text("Facts").font(.system(size: 13, weight: .semibold)).padding(.bottom, 4)
            if model.facts.isEmpty {
                Text(model.searched.isEmpty
                     ? "Nothing remembered yet. Turn on Remember checked facts, then promote a checked claim from a finished task."
                     : "No memory matched \u{201C}\(model.searched)\u{201D}.")
                    .font(.system(size: 13)).foregroundStyle(.secondary).padding(.vertical, 8)
            }
            ForEach(model.facts) { record in factRow(record) }
        }
    }

    private func factRow(_ record: MemoryRecord) -> some View {
        VStack(spacing: 0) {
            HStack(alignment: .top, spacing: 14) {
                VStack(alignment: .leading, spacing: 4) {
                    Text(record.content.statement ?? "").font(.system(size: 14, weight: .medium))
                        .strikethrough(record.status != "active").foregroundStyle(record.status == "active" ? .primary : .secondary)
                    Text(provenance(record)).font(.system(size: 12)).foregroundStyle(.secondary)
                    Text(freshness(record)).font(.system(size: 12)).foregroundStyle(record.status == "active" ? .secondary : Color.orange)
                }
                Spacer(minLength: 8)
                Button { pending = record } label: { Image(systemName: "trash") }
                    .buttonStyle(.plain).foregroundStyle(.secondary).accessibilityLabel("Delete fact")
            }.padding(.vertical, 11).contentShape(Rectangle())
            Divider().opacity(0.35)
        }
        .contextMenu { Button("Delete…", role: .destructive) { pending = record } }
    }

    @ViewBuilder private var episodes: some View {
        if !model.episodes.isEmpty {
            DisclosureGroup("Task history (\(model.episodes.count))", isExpanded: $showEpisodes) {
                ForEach(model.episodes) { record in
                    HStack {
                        Text(episodeTitle(record)).font(.system(size: 13))
                        Spacer()
                        Text(day(record.created_at)).font(.system(size: 12)).foregroundStyle(.secondary)
                        Button { pending = record } label: { Image(systemName: "trash") }
                            .buttonStyle(.plain).foregroundStyle(.secondary).accessibilityLabel("Delete task summary")
                    }.padding(.vertical, 6)
                }
            }.font(.system(size: 13, weight: .semibold))
        }
    }

    @ViewBuilder private var instructions: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text("Instruction files").font(.system(size: 13, weight: .semibold)).padding(.bottom, 4)
            if store.instructions.isEmpty {
                Text("No additional instruction files are configured for this workspace.").font(.system(size: 13)).foregroundStyle(.secondary)
            }
            ForEach(store.instructions, id: \.self) { rule in
                Text(rule).font(.system(size: 14, weight: .medium)).padding(.vertical, 8)
                Divider().opacity(0.35)
            }
        }
    }

    private func provenance(_ record: MemoryRecord) -> String {
        let records = (record.content.evidence ?? []).map(\.source_id).joined(separator: ", ")
        let origin = record.source_task.map { "From task \($0.prefix(8)), records \(records)" }
            ?? "Imported from \(record.content.validation?.imported_from ?? "a snapshot"), records \(records)"
        let check: String
        switch record.content.validation?.kind {
        case "verifier": check = "checked by the independent verifier"
        case "human": check = "approved by \(record.content.validation?.reviewer ?? "a reviewer")"
        case "reference": check = "checked against a reference (\(record.content.validation?.scorer ?? "rubric"))"
        default: check = "check not recorded"
        }
        return "\(origin); \(check)"
    }

    private func freshness(_ record: MemoryRecord) -> String {
        switch record.status {
        case "retracted": return "Retracted: a record it relied on was withdrawn or changed"
        case "stale": return "Stale: its records changed since it was checked"
        default:
            let verified = record.content.validation?.imported_from != nil ? "Imported \(day(record.created_at))"
                : record.verified_at.map { "Verified \(day($0))" } ?? "Recorded \(day(record.created_at))"
            return record.expires_at.map { "\(verified), expires \(day($0))" } ?? verified
        }
    }

    private func episodeTitle(_ record: MemoryRecord) -> String {
        let content = record.content
        let outcome = (content.outcome ?? "unknown").lowercased().replacingOccurrences(of: "_", with: " ")
        let calls = content.dispatches.map { $0 == 1 ? "1 call" : "\($0) calls" } ?? ""
        return "\((content.strategy ?? "task").capitalized) task, \(outcome)" + (calls.isEmpty ? "" : ", \(calls)")
    }

    private func day(_ iso: String) -> String {
        let parser = ISO8601DateFormatter()
        parser.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let plain = ISO8601DateFormatter()
        guard let date = parser.date(from: iso) ?? plain.date(from: iso) else { return String(iso.prefix(10)) }
        return date.formatted(date: .abbreviated, time: .omitted)
    }
}
