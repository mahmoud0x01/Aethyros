import SwiftUI

/// The dual-brain chat. One thread, three participants: you, the Worker (the chat's model, Y) and Aethyros
/// (its brain, X). Everything shown is read from the task's trace (`duo.*` events), so the thread is the record.

/// Aethyros's brain model (X), chosen in Settings → Aethyros brain. Ergo by default.
enum AethyrosBrain {
    static let key = "aethyros.brain"
    static let fallback = ModelReference(providerID: "numes", modelID: "amazon/ergo-1.0:free")
    static func decode(_ raw: String) -> ModelReference {
        let parts = raw.split(separator: "|", maxSplits: 1).map(String.init)
        return parts.count == 2 ? ModelReference(providerID: parts[0], modelID: parts[1]) : fallback
    }
    static func encode(_ model: ModelReference) -> String { "\(model.providerID)|\(model.modelID)" }
    static var current: ModelReference { decode(UserDefaults.standard.string(forKey: key) ?? "") }
}

/// How much of its attention Aethyros's brain spends, chosen in Settings → Aethyros's attention.
enum AethyrosAttention {
    static let parallelKey = "aethyros.parallel"
    static let depthKey = "aethyros.depth"
    static let depths = [("quick", "Quick"), ("balanced", "Balanced"), ("thorough", "Thorough")]
    /// Background investigations that may run at once (1–4).
    static var parallel: Int {
        let value = UserDefaults.standard.integer(forKey: parallelKey)
        return value == 0 ? 2 : min(4, max(1, value))
    }
    static var depth: String {
        let value = UserDefaults.standard.string(forKey: depthKey) ?? ""
        return depths.contains { $0.0 == value } ? value : "balanced"
    }
    static func summary(_ depth: String) -> String {
        ["quick": "about 1 min and 6 tool calls per investigation",
         "balanced": "about 2½ min and 15 tool calls per investigation",
         "thorough": "about 6 min and 40 tool calls per investigation"][depth] ?? ""
    }
}

/// One line of the group chat.
struct DuoEntry: Identifiable, Equatable {
    enum Role { case you, worker, aethyros, system }
    enum Style { case plain, step, directive, verdict, pause, question, warning, quiet }
    let id: Int
    let kind: String
    let role: Role
    let style: Style
    let text: String
    var detail: String? = nil
    var options: [String] = []
    /// The least verbosity at which the line shows.
    var level: Verbosity = .mid
    /// A permission request's id (duo.permission), so the card can answer it.
    var ref: String? = nil

    static func from(_ event: JSONValue) -> DuoEntry? {
        guard let seq = event["seq"]?.int, let kind = event["kind"]?.string, kind.hasPrefix("duo.") || kind.hasPrefix("evidence.") else { return nil }
        let d = event["detail"] ?? .null
        func s(_ key: String) -> String { d[key]?.string ?? "" }
        switch kind {
        // duo-v2: the worker as a real engine session, Aethyros's brain investigating in the background.
        case "duo.y.text":
            return DuoEntry(id: seq, kind: kind, role: .worker, style: .plain, text: s("text"), level: .low)
        case "duo.y.tool":
            let title = s("title").isEmpty ? s("target") : s("title")
            let failed = s("status") == "error"
            return DuoEntry(id: seq, kind: kind, role: .worker, style: failed ? .warning : .step, text: "\(s("tool")) \(title)",
                            detail: failed ? String(s("output").suffix(200)) : nil, level: failed ? .mid : .high)
        case "duo.permission":
            let who = s("who") == "aethyros" ? "Aethyros's brain" : "The worker"
            let what = [s("tool"), d["patterns"]?.array.compactMap(\.string).joined(separator: ", ") ?? ""].filter { !$0.isEmpty }.joined(separator: " · ")
            return DuoEntry(id: seq, kind: kind, role: .system, style: .question, text: "\(who) asks to use \(what)",
                            detail: s("title").isEmpty ? nil : s("title"), level: .low, ref: s("id"))
        case "duo.permission_answered":
            let reply = ["once": "Allowed once", "always": "Always allowed", "reject": "Rejected"][s("reply")] ?? s("reply")
            return DuoEntry(id: seq, kind: kind, role: .you, style: .plain, text: reply, level: .mid, ref: s("id"))
        case "duo.held":
            return DuoEntry(id: seq, kind: kind, role: .aethyros, style: .quiet, text: "Kept it to itself: \(s("reason")).", detail: lens(s("lens")), level: .high)
        case "duo.resolved":
            return DuoEntry(id: seq, kind: kind, role: .system, style: .quiet, text: "The worker fixed it on its own.", level: .high)
        case "duo.triaged":
            return DuoEntry(id: seq, kind: kind, role: .aethyros, style: .quiet, text: "Minor failure, not investigated: \(s("signature"))", level: .high)
        case "duo.queued":
            return DuoEntry(id: seq, kind: kind, role: .aethyros, style: .quiet, text: "Waiting for a free slot: \(s("reason"))", detail: lens(s("lens")), level: .high)
        case "duo.dropped":
            return DuoEntry(id: seq, kind: kind, role: .aethyros, style: .quiet, text: "Dropped an investigation: \(s("reason")).", detail: lens(s("lens")), level: .high)
        case "duo.x.timeboxed":
            return DuoEntry(id: seq, kind: kind, role: .aethyros, style: .quiet, text: "Its time for this investigation was up; answering from what it found.", detail: lens(s("lens")), level: .high)
        case "duo.pattern.hit":
            return DuoEntry(id: seq, kind: kind, role: .aethyros, style: .quiet, text: "Seen something like this before; checking pattern memory.", level: .mid)
        case "duo.pattern.saved":
            return DuoEntry(id: seq, kind: kind, role: .aethyros, style: .plain, text: "Learned a pattern: \(s("cause"))",
                            detail: "Fix: \(s("fix"))", level: .mid)
        case "duo.session":
            return nil
        case "duo.worker_unavailable":
            return DuoEntry(id: seq, kind: kind, role: .system, style: .warning, text: "The worker's model did not respond; Aethyros is retrying.", level: .mid)
        case "duo.step":
            let ok = d["ok"]?.bool ?? true
            let action = s("action"), input = s("input"), result = s("result")
            switch action {
            case "compute":
                return DuoEntry(id: seq, kind: kind, role: .worker, style: .step, text: s("thought"),
                                detail: ok ? "Ran a computation → \(result)" : "Computation failed: \(result)", level: .high)
            case "search":
                return DuoEntry(id: seq, kind: kind, role: .worker, style: .step, text: s("thought"),
                                detail: "Searched \(input.replacingOccurrences(of: "'", with: "\u{201C}"))" + (ok ? "" : " — nothing relevant"), level: .high)
            default:
                if result.hasPrefix("not executed") {
                    return DuoEntry(id: seq, kind: kind, role: .worker, style: .warning, text: "Ignored Aethyros's directive; the step was not run.", level: .mid)
                }
                return DuoEntry(id: seq, kind: kind, role: .worker, style: .step, text: s("thought"), detail: "Proposed a final answer", level: .high)
            }
        case "duo.signal":
            let background = d["background"]?.bool == true
            return DuoEntry(id: seq, kind: kind, role: .aethyros, style: .quiet,
                            text: (background ? "Investigating in the background: " : "Noticed: ") + s("reason"), detail: lens(s("lens")), level: .high)
        case "duo.intervention":
            let message = s("message"), reason = s("reason")
            switch s("action") {
            case "none": return DuoEntry(id: seq, kind: kind, role: .aethyros, style: .quiet, text: "Looked closer: no change needed.", detail: lens(s("lens")), level: .high)
            case "note", "instruct":
                // A background finding only shows when Aethyros actually passed it to the worker (otherwise "Kept it").
                if d["background"]?.bool == true {
                    let evidence = d["evidence"]?.array.compactMap(\.string).prefix(2).joined(separator: " · ") ?? ""
                    return DuoEntry(id: seq, kind: kind, role: .aethyros, style: .quiet, text: "Finding: \(d["cause"]?.string ?? message)",
                                    detail: evidence.isEmpty ? lens(s("lens")) : evidence, level: .high)
                }
                return DuoEntry(id: seq, kind: kind, role: .aethyros, style: s("action") == "instruct" ? .directive : .plain, text: message,
                                detail: reason.isEmpty ? lens(s("lens")) : reason)
            case "release": return DuoEntry(id: seq, kind: kind, role: .aethyros, style: .verdict, text: message.isEmpty ? "Released the answer." : message, level: .low)
            case "block": return DuoEntry(id: seq, kind: kind, role: .aethyros, style: .directive, text: "Held the answer back. \(message)", detail: reason.isEmpty ? nil : reason)
            case "stop": return DuoEntry(id: seq, kind: kind, role: .aethyros, style: .warning, text: "Stopped the work. \(message)", level: .low)
            default: return nil      // pause and ask_user arrive as duo.paused and duo.question
            }
        case "duo.paused":
            let by = s("by") == "user" ? "You paused the worker." : "Paused the worker: \(s("reason"))"
            return DuoEntry(id: seq, kind: kind, role: s("by") == "user" ? .you : .aethyros, style: .pause, text: by,
                            detail: d["instruction"]?.string, level: .low)
        case "duo.resumed":
            let how = ["as_instructed": "as instructed", "overruled": "overruling Aethyros", "edited": "with your edited instruction",
                       "timeout": "as instructed (no reply in time)"][s("how")] ?? s("how")
            return DuoEntry(id: seq, kind: kind, role: .system, style: .quiet, text: "Worker resumed \(how).", level: .low)
        case "duo.question":
            return DuoEntry(id: seq, kind: kind, role: .aethyros, style: .question, text: s("text"),
                            options: d["options"]?.array.compactMap(\.string) ?? [], level: .low)
        case "duo.answered": return DuoEntry(id: seq, kind: kind, role: .you, style: .plain, text: s("text"), level: .low)
        case "duo.unanswered": return DuoEntry(id: seq, kind: kind, role: .system, style: .quiet, text: "No reply in time; Aethyros went on without it.", level: .low)
        case "duo.user_message":
            return DuoEntry(id: seq, kind: kind, role: .you, style: .plain, text: (s("to") == "aethyros" ? "@aethyros " : "") + s("text"), level: .low)
        case "duo.acknowledged": return DuoEntry(id: seq, kind: kind, role: .worker, style: .plain, text: s("text"))
        case "duo.objection": return DuoEntry(id: seq, kind: kind, role: .worker, style: .warning, text: s("text"))
        case "duo.rule":
            let refs = d["refs"]?.array.compactMap(\.string).joined(separator: ", ") ?? ""
            return DuoEntry(id: seq, kind: kind, role: .aethyros, style: .directive, text: "Step \(d["step"]?.int ?? 0) cites sources that don't exist (\(refs)). Rejected; the worker must cite real ones.",
                            detail: "Aethyros rules")
        case "duo.violation":
            return DuoEntry(id: seq, kind: kind, role: .system, style: .quiet, text: "Aethyros's brain made an invalid move (\(s("rule"))).", level: .high)
        case "duo.demoted":
            return DuoEntry(id: seq, kind: kind, role: .system, style: .warning, text: "Aethyros's brain was demoted to observer: \(s("reason")). The rules still apply.", level: .low)
        case "duo.brain_unavailable":
            return DuoEntry(id: seq, kind: kind, role: .system, style: .quiet, text: "Aethyros's brain did not answer (\(s("error_type"))); the worker carries on under the rules.", level: .mid)
        case "evidence.fetched":
            return DuoEntry(id: seq, kind: kind, role: .system, style: .quiet, text: "Read \(d["title"]?.string ?? StreamEvent.host(s("uri")))", level: .high)
        default: return nil
        }
    }

    private static func lens(_ name: String) -> String? {
        ["stuck": "Metacognition · Flexibility", "epistemic": "Epistemic", "budget": "Metareasoning",
         "gate": "Release gate", "user": "Your instruction", "causal": "Causal", "pattern": "Pattern recognition",
         "systems": "Systems thinking", "abstraction": "Abstraction"][name]
    }
}

extension AethyrosModel {
    /// A pause from Aethyros (or the user) that has not been resumed, with its instruction.
    func duoPause(_ id: String) -> DuoEntry? {
        let entries = duo[id] ?? []
        guard let pause = entries.last(where: { $0.kind == "duo.paused" }) else { return nil }
        return entries.contains { $0.kind == "duo.resumed" && $0.id > pause.id } ? nil : pause
    }

    /// Tool permission requests still waiting for the user (duo-v2).
    func duoPermissions(_ id: String) -> [DuoEntry] {
        let entries = duo[id] ?? []
        let answered = Set(entries.filter { $0.kind == "duo.permission_answered" }.compactMap(\.ref))
        return entries.filter { $0.kind == "duo.permission" && !answered.contains($0.ref ?? "") }
    }

    /// Answers a question to the user: one list of choices or typed text per question; nil skips it. Questions
    /// from before (duo.question) take the first answer as text.
    func answerAsk(_ store: SessionStore, _ id: String, _ ask: String, _ rows: [[String]]?) async {
        var body: [String: Any]
        if ask.hasPrefix("legacy-") {
            guard let first = rows?.first?.joined(separator: ", "), !first.isEmpty else { return }
            body = ["action": "answer", "text": first]
        } else {
            body = ["action": "question", "id": ask]
            if let rows { body["answers"] = rows }
        }
        do {
            _ = try await raw(store, "v1/tasks/\(id)/control", method: "POST", body: JSONSerialization.data(withJSONObject: body))
            await refreshStream(store, id)
        } catch {
            self.error = "The answer did not reach the task: " + error.localizedDescription
        }
    }

    /// The running duo turn of the open chat, which the composer talks to instead of starting a new turn.
    var liveDuo: String? {
        guard let last = activeChat?.shown.last, last.strategy == "duo", let turn = turns[last.id], !turn.terminal else { return nil }
        return last.id
    }

    /// A message into a running duo task: to the worker, or to Aethyros (the composer's addressee, or @aethyros).
    func say(_ store: SessionStore, _ id: String, _ text: String, to address: String = "worker", files: [String] = []) async -> Bool {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        let mention = trimmed.lowercased().hasPrefix("@aethyros")
        let aethyros = mention || address == "aethyros"
        var body: [String: Any] = ["text": mention ? String(trimmed.dropFirst("@aethyros".count)).trimmingCharacters(in: .whitespaces) : trimmed,
                                   "to": aethyros ? "aethyros" : "worker"]
        if !files.isEmpty && !aethyros { body["attachments"] = files }
        do {
            _ = try await raw(store, "v1/tasks/\(id)/messages", method: "POST", body: JSONSerialization.data(withJSONObject: body))
            await refreshStream(store, id)
            return true
        } catch {
            self.error = "The message did not reach the task: " + error.localizedDescription
            return false
        }
    }

    /// Pause, resume as instructed, overrule, edit the instruction, answer Aethyros's question, or stop.
    func steer(_ store: SessionStore, _ id: String, _ action: String, _ text: String? = nil) async {
        var body: [String: Any] = ["action": action]
        if action.hasPrefix("permission:") {
            // "permission:once|always|reject" with the request id as text.
            body = ["action": "permission", "reply": String(action.dropFirst(11)), "id": text ?? ""]
        } else if let text { body["text"] = text }
        do {
            _ = try await raw(store, "v1/tasks/\(id)/control", method: "POST", body: JSONSerialization.data(withJSONObject: body))
            await refreshStream(store, id)
        } catch {
            self.error = error.localizedDescription
        }
    }
}
