import Foundation
import SwiftUI

/// One chat: an ordered list of Aethyros tasks. The tasks themselves (objective, answer, trace, claims) live in the
/// Aethyros service; the chat only remembers which tasks belong together.
struct AethyrosChat: Codable, Identifiable, Equatable {
    var id: String
    var title: String
    var turns: [TurnRef]
    var created: Date
    var updated: Date
    var project: String? = nil
    /// Rewound to just before a turn: the turns from `rewind.index` on are hidden, and dropped for good when
    /// the chat continues; Undo brings them back until then.
    var rewind: ChatRewind?
    /// The turns the chat shows: all of them, or those before the rewind point.
    var shown: [TurnRef] { rewind.map { Array(turns.prefix($0.index)) } ?? turns }
}

/// Where a chat was rewound to, and what the engine restored.
struct ChatRewind: Codable, Equatable {
    var index: Int
    /// The worker's engine session the chat continues in; nil when nothing reached a worker before the rewind point.
    var session: String?
    var files = 0
    var additions = 0
    var deletions = 0
    /// The engine had snapshots to restore files from: only git-tracked files are restored.
    var tracked = false
}

struct TurnRef: Codable, Equatable, Hashable {
    var id: String
    /// The evidence-check half of a comparison turn.
    var partner: String?
    var message: String = ""
    var strategy: String = "auto"
    var mode: String?
    var model: String?
    /// An Aethyros turn's addressee: the worker (nil) or Aethyros itself.
    var address: String?
    /// Direct: the worker alone, nothing of Aethyros ran (nil on turns from before Direct existed).
    var direct: Bool?
    /// Files sent with the message.
    var attachments: [String]?
}

/// What the thread shows for a turn, read from the service.
struct TurnSummary: Equatable {
    var id: String
    var objective: String
    var status: String
    var strategy: String
    var mode: String?
    var chosen: String?
    var answer: String?
    var question: String?
    var uncertainties: [String]
    var claims: Int
    var backed: Int
    var memoryUsed: Int
    var model: String?
    /// Why a run stopped without an answer: time_limit, dispatch_cap, revision_required, plan_constraints, or an error type.
    var stop: String?
    var limitSeconds: Int?
    /// Evidence Aethyros fetched for this turn: (record id, site, address).
    var evidence: [FetchedEvidence] = []
    var terminal: Bool { ["COMPLETED", "FAILED", "CANCELLED", "BUDGET_EXCEEDED", "NEEDS_USER_INPUT"].contains(status) }
}

struct FetchedEvidence: Equatable, Identifiable {
    let id: String
    let site: String
    let uri: String
    var title: String?
    /// The page title when there is one, so two pages from one site stay distinguishable.
    var label: String { title.map { $0.count > 34 ? String($0.prefix(33)) + "…" : $0 } ?? site }
}

enum AethyrosChats {
    static var file: URL { AethyrosProviders.root.appending(path: "chats.json") }
    static func load() -> [AethyrosChat] {
        guard let data = try? Data(contentsOf: file) else { return [] }
        let decoder = JSONDecoder(); decoder.dateDecodingStrategy = .iso8601
        var chats = (try? decoder.decode([AethyrosChat].self, from: data)) ?? []
        // Chats from before the rename address the brain as "cortex".
        for c in chats.indices { for t in chats[c].turns.indices where chats[c].turns[t].address == "cortex" { chats[c].turns[t].address = "aethyros" } }
        return chats.sorted { $0.updated > $1.updated }
    }
    static func save(_ chats: [AethyrosChat]) {
        try? FileManager.default.createDirectory(at: AethyrosProviders.root, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let encoder = JSONEncoder(); encoder.dateEncodingStrategy = .iso8601
        try? encoder.encode(chats).write(to: file, options: .atomic)
    }
}

/// The strategy a message is sent with. Aethyros (the default) is the dual-brain mode: the chat's model works the task
/// step by step while Aethyros's brain supervises it. Auto lets the active policy decide.
/// How a message runs: with Aethyros (the worker under Aethyros's brain, with memory) or Direct (the worker alone).
enum ChatStrategy: String, CaseIterable, Identifiable {
    case aethyros = "Aethyros", direct = "Direct"
    var id: String { rawValue }
}

struct ChatOptions {
    var strategy = ChatStrategy.aethyros
    /// Who an Aethyros message is for: the worker (Y), or Aethyros itself (X), which reads the whole session.
    var address = "worker"
    /// Worker steps plus Aethyros's lenses; an Aethyros task may wait for you (pauses, questions), so it gets 30 minutes.
    static let calls = 16
    static let seconds = 1800
}

extension AethyrosModel {
    var activeChat: AethyrosChat? { chats.first { $0.id == activeChatID } }
    private static let historyPageSize = 5
    var visibleTurns: ArraySlice<TurnRef> { (activeChat?.shown ?? []).dropFirst(historyStart) }
    var currentProject: String? { activeChat == nil ? draftProject : activeChat?.project }
    var knownProjects: [String] {
        Array(Set(projects + chats.compactMap(\.project))).sorted { $0.localizedStandardCompare($1) == .orderedAscending }
    }

    func newChat() {
        draftProject = currentProject
        activeChatID = nil
        historyStart = 0
        selectedID = nil
    }

    func newChat(in project: String?) {
        newChat()
        draftProject = project
        if let project, !projects.contains(project) {
            projects.append(project)
            UserDefaults.standard.set(projects, forKey: "aethyros.projects")
        }
    }

    func openChat(_ id: String, store: SessionStore) {
        guard activeChatID != id else { return }
        activeChatID = id
        historyStart = max(0, (activeChat?.shown.count ?? 0) - Self.historyPageSize)
        selectedID = activeChat?.shown.last?.id
        Task { await refreshTurns(store) }
    }

    func deleteChat(_ id: String) {
        chats.removeAll { $0.id == id }
        if activeChatID == id { newChat() }
        AethyrosChats.save(chats)
    }

    /// Reopen at the latest exchange. Older turns load when the reader asks for them.
    func refreshTurns(_ store: SessionStore) async {
        guard store.connected, let chat = activeChat else { return }
        for ref in visibleTurns.reversed() {
            guard !Task.isCancelled, activeChatID == chat.id else { return }
            await refreshTurn(store, ref)
        }
        // The worker session may be older than the visible window after a long supervisor conversation.
        if let worker = chat.shown.last(where: { $0.address != "aethyros" }), turns[worker.id] == nil,
           activeChatID == chat.id, !Task.isCancelled { await refreshTurn(store, worker) }
    }

    func loadEarlierTurns(_ store: SessionStore) async -> Bool {
        guard store.connected, let chat = activeChat, historyStart > 0, !loadingOlderTurns else { return false }
        let start = max(0, historyStart - Self.historyPageSize)
        loadingOlderTurns = true
        defer { loadingOlderTurns = false }
        for ref in chat.shown.dropFirst(start).prefix(historyStart - start).reversed() {
            guard !Task.isCancelled, activeChatID == chat.id else { return false }
            await refreshTurn(store, ref)
        }
        guard activeChatID == chat.id, !Task.isCancelled else { return false }
        historyStart = start
        return true
    }

    private func refreshTurn(_ store: SessionStore, _ ref: TurnRef) async {
        if let running = turnRefreshes[ref.id] { await running.value; return }
        let task = Task {
            let streaming = Verbosity.current == .high
            for (id, strategy) in [(ref.id, ref.partner == nil ? ref.strategy : "direct")] + (ref.partner.map { [($0, "fixed")] } ?? []) {
                if (streaming || strategy == "duo") && streamWanted(id) { await refreshStream(store, id) }
                if let known = turns[id], known.terminal, known.answer != nil || known.status != "COMPLETED" { continue }
                if let summary = try? await summarize(store, id, ref: ref, strategy: strategy), turns[id] != summary { turns[id] = summary }
            }
        }
        turnRefreshes[ref.id] = task
        await task.value
        turnRefreshes.removeValue(forKey: ref.id)
    }

    /// Whether a turn's stream still has steps to read: never read, still running, or finished but its final step
    /// not read yet.
    private func streamWanted(_ id: String) -> Bool {
        guard streamCursor[id] != nil, let turn = turns[id], turn.terminal else { return true }
        // duo-v4: Aethyros keeps learning from an Aethyros turn after its answer; follow the trace until it is done.
        if duoLive[id]?.learningActive == true { return true }
        let ends: Set = ["COMPLETED", "FAILED", "CANCELLED", "BUDGET_EXCEEDED", "NEEDS_USER_INPUT"]
        return !(streams[id]?.contains { ends.contains($0.kind) } ?? false)
    }

    private func summarize(_ store: SessionStore, _ id: String, ref: TurnRef, strategy: String) async throws -> TurnSummary {
        let head = try await json(store, "v1/tasks/\(id)")
        let status = head["status"]?.string ?? ""
        var summary = TurnSummary(id: id, objective: ref.message, status: status, strategy: strategy, mode: ref.mode,
                                  chosen: nil, answer: nil, question: nil, uncertainties: [], claims: 0, backed: 0, memoryUsed: 0,
                                  model: ref.model)
        if strategy == "duo" {
            if summary.terminal, let result = try? await json(store, "v1/tasks/\(id)/result") {
                summary.answer = result["result"]?["answer"]?.string
                summary.uncertainties = result["result"]?["uncertainties"]?.array.compactMap(\.string) ?? []
            }
            if status == "BUDGET_EXCEEDED" || status == "FAILED" {
                summary.stop = duoLive[id]?.stopReason
            }
            return summary
        }
        if let sources = try? await json(store, "v1/tasks/\(id)/sources") {
            summary.memoryUsed = sources.array.filter { $0["type"]?.string == "memory" }.count
            summary.evidence = sources.array.compactMap { source in
                guard ["retrieved_page", "reference_search"].contains(source["type"]?.string ?? ""),
                      let id = source["id"]?.string, let uri = source["uri"]?.string else { return nil }
                return FetchedEvidence(id: id, site: StreamEvent.host(uri), uri: uri, title: source["title"]?.string)
            }
        }
        if let result = try? await json(store, "v1/tasks/\(id)/result") {
            summary.answer = result["result"]?["answer"]?.string
            summary.uncertainties = result["result"]?["uncertainties"]?.array.compactMap(\.string) ?? []
            summary.question = result["question"]?.string ?? result["result"]?["question"]?.string
        }
        if summary.terminal, let ledger = try? await json(store, "v1/tasks/\(id)/claims") {
            let claims = ledger["claims"]?.array ?? []
            summary.claims = claims.count
            // A claim counts as backed when a document, fetched page or computation supports it; one resting only on
            // the conversation (chat-N) or the user's own message is not evidence about the world.
            summary.backed = claims.filter { claim in
                guard ["observed", "supported"].contains(claim["classification"]?.string ?? "") else { return false }
                let refs = claim["evidence"]?.array.compactMap { $0["source_id"]?.string } ?? []
                return refs.contains { !($0.hasPrefix("chat-") || $0 == "message") }
            }.count
        }
        if let profile = try? await json(store, "v1/tasks/\(id)/strategy") {
            summary.chosen = profile["selection"]?["strategy"]?.string ?? profile["task_characteristics"]?["strategy"]?.string
        }
        if status == "NEEDS_USER_INPUT", summary.question == nil {
            let trace = (try? await json(store, "v1/tasks/\(id)/trace"))?.array ?? []
            summary.question = trace.last { $0["kind"]?.string == "NEEDS_USER_INPUT" }?["detail"]?["question"]?.string
        }
        if status == "BUDGET_EXCEEDED" || status == "FAILED" {
            let trace = (try? await json(store, "v1/tasks/\(id)/trace"))?.array ?? []
            let detail = trace.last { $0["kind"]?.string == status }?["detail"]
            summary.stop = detail?["reason"]?.string ?? detail?["error_type"]?.string
            summary.limitSeconds = detail?["duration_seconds"]?.int
        }
        return summary
    }

    /// Sends a chat message. Both modes run the worker in the chat's own engine session (one per chat, ADR 0018):
    /// Aethyros adds its brain, memory and learning; Direct runs the worker alone.
    func send(_ store: SessionStore, text: String, options: ChatOptions, supervisor: Bool = false) async -> Bool {
        let files = supervisor ? [] : attachments.map { $0.url.path(percentEncoded: false) }
        var message = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if message.isEmpty && !files.isEmpty { message = files.count == 1 ? "Take a look at the attached file." : "Take a look at the attached files." }
        guard !message.isEmpty, !submitting else { return false }
        guard let model = store.model else { error = "Choose a model first: provider / model, at the top of the chat."; return false }
        let startingChatID = activeChatID
        let project = currentProject
        submitting = true
        defer { submitting = false }
        if let latest = activeChat?.shown.last, latest.strategy == "duo", turns[latest.id] == nil {
            await refreshTurn(store, latest)
            guard activeChatID == startingChatID else { return false }
            guard turns[latest.id] != nil else {
                error = "Couldn’t load the last turn. Try sending again."
                return false
            }
        }
        // A running turn: the message joins it instead of starting a new turn.
        if let live = liveDuo {
            do {
                try await say(store, live, message, to: supervisor ? "aethyros" : options.strategy == .direct ? "worker" : options.address, files: files)
                if !files.isEmpty { attachments = [] }
                return true
            } catch let failure as EngineError where failure.statusCode == 409 {
                await refreshTurns(store)
                guard turns[live]?.terminal == true, activeChatID == startingChatID, liveDuo == nil else {
                    error = failure.localizedDescription
                    return false
                }
            } catch {
                self.error = error.localizedDescription
                return false
            }
        }
        let direct = !supervisor && options.strategy == .direct
        // An Aethyros message goes to Aethyros itself when the composer says so, or when it starts with @aethyros.
        let mention = !direct && message.lowercased().hasPrefix("@aethyros")
        let address = !direct && (supervisor || mention || options.address == "aethyros") ? "aethyros" : "worker"
        let objective = mention ? String(message.dropFirst("@aethyros".count)).trimmingCharacters(in: .whitespaces) : message
        // A rewound chat continues in its session from the rewind point (the service drops what was rewound first).
        let rewound = activeChat?.rewind
        if rewound == nil, let chat = activeChat, chatSession(chat) == nil {
            for ref in chat.shown.reversed() where ref.strategy == "duo" && ref.address != "aethyros" {
                await refreshTurn(store, ref)
                guard activeChatID == startingChatID else { return false }
                if chatSession(chat) != nil { break }
                guard streamCursor[ref.id] != nil else {
                    error = "Couldn’t restore the worker’s session. Try sending again."
                    return false
                }
            }
        }
        let session: String? = rewound != nil ? rewound?.session : activeChat.flatMap { chatSession($0) }
        do {
            if !direct && memoryOn { try await enableMemory(store) }
            var body: [String: Any] = ["objective": objective.isEmpty ? message : objective, "strategy": "duo",
                                       "sources": session == nil ? chatSources(message: message) : [],
                                       "model": ["providerID": model.providerID, "modelID": model.modelID],
                                       "max_dispatches": ChatOptions.calls, "duration_seconds": ChatOptions.seconds,
                                       // ask or full access, and when to compact the chat's context.
                                       "permission_mode": AethyrosPermissions.mode, "compact_at": AethyrosCompaction.threshold]
            if let session { body["session"] = session }
            if let project { body["project"] = project }
            if !files.isEmpty { body["attachments"] = files }
            // Each model's reasoning level, when one was chosen and the model still offers it.
            if let level = ReasoningLevel.chosen(model, among: ReasoningLevel.variants(model, in: store)) { body["variant"] = level }
            if direct {
                body["supervision"] = "direct"
            } else {
                let brain = AethyrosBrain.current
                body["brain"] = ["providerID": brain.providerID, "modelID": brain.modelID]
                if let level = ReasoningLevel.chosen(brain, among: ReasoningLevel.variants(brain, in: store)) { body["brain_variant"] = level }
                body["brain_parallel"] = AethyrosAttention.parallel
                body["brain_depth"] = AethyrosAttention.depth
                body["address"] = address
                if address == "aethyros" {
                    body["supervisor_history"] = supervisorMessages.suffix(8).map {
                        String((($0.fromUser ? "You: " : "Aethyros: ") + $0.text).prefix(4000))
                    }
                }
                body["retrieval"] = ["search": true, "urls": true]
                if memoryOn { body["memory"] = ["record": true, "retrieve": true] }
            }
            let modelName = "\(model.providerID) / \(model.modelID)"
            let ref = TurnRef(id: try await post(store, "v1/tasks", body, key: UUID().uuidString), message: objective.isEmpty ? message : objective,
                              strategy: "duo", model: modelName, address: address == "aethyros" ? "aethyros" : nil, direct: direct ? true : nil,
                              attachments: files.isEmpty ? nil : files)
            if !files.isEmpty { attachments = [] }
            let now = Date()
            if let index = chats.firstIndex(where: { $0.id == startingChatID }) {
                if let rewound {
                    chats[index].turns.removeSubrange(min(rewound.index, chats[index].turns.count)...)
                    chats[index].rewind = nil
                    if chats[index].turns.isEmpty { chats[index].title = String(message.prefix(70)) }
                }
                chats[index].turns.append(ref); chats[index].updated = now
                let chat = chats.remove(at: index); chats.insert(chat, at: 0)
            } else {
                let chat = AethyrosChat(id: UUID().uuidString, title: String(message.prefix(70)), turns: [ref], created: now, updated: now, project: project)
                chats.insert(chat, at: 0)
                if activeChatID == startingChatID { activeChatID = chat.id }
            }
            AethyrosChats.save(chats)
            turns[ref.id] = TurnSummary(id: ref.id, objective: message, status: "QUEUED", strategy: "duo", mode: nil, chosen: nil,
                                        answer: nil, question: nil, uncertainties: [], claims: 0, backed: 0, memoryUsed: 0, model: modelName)
            if activeChat?.turns.contains(where: { $0.id == ref.id }) == true { select(ref.id) }
            error = nil
            return true
        } catch {
            self.error = error.localizedDescription
            return false
        }
    }

    struct SupervisorMessage: Identifiable {
        let id: String
        let fromUser: Bool
        let text: String
    }

    var supervisorMessages: [SupervisorMessage] {
        guard let chat = activeChat else { return [] }
        var messages: [SupervisorMessage] = []
        for ref in chat.shown {
            if ref.address == "aethyros" {
                messages.append(SupervisorMessage(id: ref.id, fromUser: true, text: ref.message))
            }
            for entry in duoLive[ref.id]?.items ?? [] {
                switch entry {
                case .you(_, let text, true): messages.append(.init(id: ref.id + entry.id, fromUser: true, text: text))
                case .reply(_, let text): messages.append(.init(id: ref.id + entry.id, fromUser: false, text: text))
                default: break
                }
            }
            if ref.address == "aethyros", let turn = turns[ref.id], turn.terminal,
               !messages.contains(where: { !$0.fromUser && $0.id.hasPrefix(ref.id) }) {
                messages.append(.init(id: ref.id + "result", fromUser: false, text: turn.answer ?? "Aethyros couldn't answer this message."))
            }
        }
        return messages
    }


    /// The records a chat message carries:
    /// - `chat-N`: the last three turns of this chat, labelled as conversation. Every earlier message goes in even when
    ///   it got no answer (a question, a time limit), so a follow-up never loses what the user already said.
    /// - `message`: the user's own message, when it carries material (several lines or a long paragraph), so observations
    ///   written into the chat are evidence Aethyros can cite and check, labelled as the user's unverified account.
    /// - `source-N`: records pasted into the composer's Records field, one per line.
    func chatSources(message: String) -> [[String: String]] {
        var sources: [[String: String]] = []
        if let chat = activeChat {
            for (index, ref) in chat.shown.suffix(3).enumerated() {
                let turn = turns[ref.id]
                let asked = String(ref.message.prefix(1500))
                let reply: String
                if let answer = turn?.answer { reply = "Aethyros answered: " + String(answer.prefix(900)) }
                else if let question = turn?.question { reply = "Aethyros asked: " + question }
                else { reply = "Aethyros gave no answer (" + (turn?.status.lowercased().replacingOccurrences(of: "_", with: " ") ?? "unknown") + ")." }
                sources.append(["id": "chat-\(index + 1)",
                                "text": "Earlier in this chat (conversation, not a source document). The user wrote: \(asked) \(reply)"])
            }
        }
        let lines = message.split(separator: "\n").filter { !$0.trimmingCharacters(in: .whitespaces).isEmpty }
        if lines.count >= 3 || message.count >= 280 {
            sources.append(["id": "message", "text": "The user's own account in this message (not independently verified): "
                            + String(message.prefix(11000))])
        }
        return sources
    }

    /// The worker's engine session of a chat: one per chat, recorded in its turns' traces.
    func chatSession(_ chat: AethyrosChat) -> String? {
        chat.turns.reversed().lazy.compactMap { self.duoLive[$0.id]?.session }.first
    }

    /// Rewinds the open chat to just before turn `index`. The service turns the worker's session back to the
    /// first worker turn from there: the engine hides those messages and restores the files their steps changed where
    /// its snapshots cover them (git-tracked files). The chat hides the turns; sending drops them, Undo restores them.
    func rewind(_ store: SessionStore, to index: Int) async -> Bool {
        guard let c = chats.firstIndex(where: { $0.id == activeChatID }), chats[c].turns.indices.contains(index) else { return false }
        var mark = ChatRewind(index: index, session: chats[c].rewind?.session ?? chatSession(chats[c]))
        if let first = rewindTarget(chats[c], from: index) {
            do {
                let reply = try JSONDecoder().decode(JSONValue.self, from: await raw(store, "v1/tasks/\(first.id)/rewind", method: "POST",
                                                                                 body: JSONSerialization.data(withJSONObject: ["action": "revert"])))
                mark.session = reply["session"]?.string ?? mark.session
                mark.files = reply["files"]?.int ?? 0
                mark.additions = reply["additions"]?.int ?? 0
                mark.deletions = reply["deletions"]?.int ?? 0
                mark.tracked = reply["tracked"]?.bool ?? false
            } catch {
                self.error = "Could not rewind: " + error.localizedDescription
                return false
            }
        }
        guard let c = chats.firstIndex(where: { $0.id == activeChatID }) else { return false }
        chats[c].rewind = mark
        AethyrosChats.save(chats)
        if let selectedID, !chats[c].shown.contains(where: { $0.id == selectedID }) { self.selectedID = chats[c].shown.last?.id }
        error = nil
        return true
    }

    /// Takes a rewind back: the engine brings the hidden messages and the restored files back as they were.
    func undoRewind(_ store: SessionStore) async {
        guard let c = chats.firstIndex(where: { $0.id == activeChatID }), let mark = chats[c].rewind else { return }
        if let first = rewindTarget(chats[c], from: mark.index) {
            do {
                _ = try await raw(store, "v1/tasks/\(first.id)/rewind", method: "POST", body: JSONSerialization.data(withJSONObject: ["action": "undo"]))
            } catch {
                self.error = "Could not undo the rewind: " + error.localizedDescription
                return
            }
        }
        guard let c = chats.firstIndex(where: { $0.id == activeChatID }) else { return }
        chats[c].rewind = nil
        AethyrosChats.save(chats)
        error = nil
    }

    /// The turn the service rewinds the session at: the first worker turn from `index` that reached a worker session (a
    /// turn that failed before its session started has nothing to rewind), else the first worker turn.
    private func rewindTarget(_ chat: AethyrosChat, from index: Int) -> TurnRef? {
        let rest = chat.turns[min(index, chat.turns.count)...].filter { $0.strategy == "duo" }
        return rest.first { duoLive[$0.id]?.session != nil } ?? rest.first
    }

    /// Edits an earlier message: rewinds to just before it and sends the new text the way that message went (Aethyros or
    /// Direct, to the worker or to Aethyros). A failed send keeps the rewind, so the edit can be retried or undone.
    func edit(_ store: SessionStore, at index: Int, text: String) async -> Bool {
        guard let chat = activeChat, chat.turns.indices.contains(index) else { return false }
        let ref = chat.turns[index]
        var options = ChatOptions()
        options.strategy = ref.direct == true ? .direct : .aethyros
        options.address = ref.address ?? "worker"
        if chat.rewind?.index != index, !(await rewind(store, to: index)) { return false }
        // The message's files go again with it (those still on disk).
        let files = (ref.attachments ?? []).filter { FileManager.default.fileExists(atPath: $0) }
        if !files.isEmpty { attachments = files.map { ComposerAttachment(url: URL(fileURLWithPath: $0)) } }
        return await send(store, text: text, options: options)
    }

    /// Promotes one claim of the selected answer to a remembered fact. The service accepts only a
    /// record-backed claim from a finished task that asked to be recorded; the validation is the verifier's
    /// "supported" verdict when there is one, otherwise the user's own approval as the named reviewer.
    func remember(_ store: SessionStore, _ claim: Claim) async {
        guard let task = selectedID else { return }
        let validation: [String: Any] = claim.verdict == "supported" ? ["kind": "verifier"]
            : ["kind": "human", "reviewer": "workspace owner (Aethyros app)", "note": "Approved from the chat inspector."]
        do {
            if memoryOn { try await enableMemory(store) }
            let body: [String: Any] = ["task_id": task, "ordinal": claim.ordinal, "validation": validation]
            let data = try await raw(store, "v1/memory/semantic", method: "POST", body: JSONSerialization.data(withJSONObject: body))
            let reply = try JSONDecoder().decode(JSONValue.self, from: data)
            if reply["memory_id"]?.string != nil {
                remembered["\(task)#\(claim.ordinal)"] = "Remembered"
            } else {
                remembered["\(task)#\(claim.ordinal)"] = Self.refusal(reply["refused"]?.string)
            }
        } catch {
            // 422 carries the refusal reason in the body; other errors are shown as they are.
            let text = error.localizedDescription
            let reason = ["task_recording_disabled", "semantic_recording_disabled", "not_record_backed", "no_record_evidence",
                          "memory_dependent", "no_supporting_evidence", "evidence_changed", "evidence_withdrawn", "task_not_completed",
                          "already_promoted", "no_passing_verification"].first { text.contains($0) }
            remembered["\(task)#\(claim.ordinal)"] = reason.map { Self.refusal($0) } ?? text
        }
    }

    static func refusal(_ reason: String?) -> String {
        switch reason {
        case "task_recording_disabled": "Not remembered: this message was sent with Memory off."
        case "semantic_recording_disabled": "Not remembered: remembering facts is off in Memory settings."
        case "not_record_backed", "no_record_evidence", "no_supporting_evidence": "Not remembered: no record supports this claim."
        case "memory_dependent": "Not remembered: this claim rests on memory already."
        case "evidence_changed", "evidence_withdrawn": "Not remembered: its record changed or was withdrawn."
        case "task_not_completed": "Not remembered: the answer was not released."
        case "no_passing_verification": "Not remembered: the verifier did not support it."
        case "already_promoted": "Remembered"
        default: "Not remembered" + (reason.map { " (\($0.replacingOccurrences(of: "_", with: " ")))" } ?? ".")
        }
    }

    /// Memory needs both the workspace switches and the task's own; turning memory on in the chat sets both.
    func enableMemory(_ store: SessionStore) async throws {
        var current = memory
        if current == nil { current = try? await json(store, "v1/memory/settings") }
        let on = current?["episodic"]?["record"]?.bool == true && current?["semantic"]?["retrieve"]?.bool == true
            && current?["semantic"]?["record"]?.bool == true && current?["episodic"]?["retrieve"]?.bool == true
        guard !on else { return }
        let body: [String: Any] = ["episodic": ["record": true, "retrieve": true], "semantic": ["record": true, "retrieve": true],
                                   "retention_days": current?["retention_days"]?.int ?? 90, "store_text": current?["store_text"]?.bool ?? false]
        _ = try await raw(store, "v1/memory/settings", method: "PUT", body: JSONSerialization.data(withJSONObject: body))
        memory = try? await json(store, "v1/memory/settings")
    }

    private func post(_ store: SessionStore, _ path: String, _ body: [String: Any], key: String) async throws -> String {
        let data = try await raw(store, path, method: "POST", body: JSONSerialization.data(withJSONObject: body), key: key)
        return (try JSONDecoder().decode(JSONValue.self, from: data))["id"]?.string ?? ""
    }
}
