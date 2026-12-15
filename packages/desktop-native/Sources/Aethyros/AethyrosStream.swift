import SwiftUI

/// How much of Aethyros's work a reply shows. Presentation only: every level runs the same task.
enum Verbosity: String, CaseIterable, Identifiable {
    case low, mid, high
    var id: String { rawValue }
    static let key = "aethyros.verbosity"
    static var current: Verbosity { Verbosity(rawValue: UserDefaults.standard.string(forKey: key) ?? "") ?? .mid }

    var title: String {
        switch self {
        case .low: "Low"
        case .mid: "Mid"
        case .high: "High"
        }
    }
    var summary: String {
        switch self {
        case .low: "The answer and whether it was released."
        case .mid: "The answer, open questions, claims, evidence and model."
        case .high: "Everything, plus each step Aethyros takes, live, as it happens."
        }
    }
}

/// One visible step of a task, read from its trace. Built from Aethyros's own recorded decisions and results; the
/// model's private reasoning is never part of a trace (spec §0.1 rule 10), so it never appears here.
struct StreamEvent: Identifiable, Equatable {
    enum Tone { case neutral, signal, amber, alert, faint }
    let id: Int
    let kind: String
    let symbol: String
    let title: String
    let detail: String?
    let tone: Tone
    let at: Date?

    static func from(_ event: JSONValue) -> StreamEvent? {
        guard let seq = event["seq"]?.int, let kind = event["kind"]?.string else { return nil }
        let d = event["detail"] ?? .null
        let at = parse(event["created_at"]?.string)
        func make(_ symbol: String, _ title: String, _ detail: String? = nil, _ tone: Tone = .neutral) -> StreamEvent {
            StreamEvent(id: seq, kind: kind, symbol: symbol, title: title, detail: detail.flatMap { $0.isEmpty ? nil : $0 }, tone: tone, at: at)
        }
        switch kind {
        case "CLASSIFYING":
            guard let profile = d["profile"] else { return nil }
            let type = (profile["task_type"]?.string ?? "question").replacingOccurrences(of: "_", with: " ")
            let stakes = profile["consequence"]?.string == "elevated" ? "high stakes" : "ordinary stakes"
            let effort = profile["complexity"]?.string == "higher" ? "needs checking" : "straightforward"
            return make("scope", "Read the request", "\(type.capitalizedFirst), \(stakes), \(effort)")
        case "cascade.first_pass":
            let confidence = Int(((d["confidence"]?.number) ?? 0) * 100)
            var parts = ["\(confidence)% confident"]
            if d["has_program"]?.bool == true { parts.append("wrote a program to check its maths") }
            if d["needs_information"]?.bool == true { parts.append("says facts are missing") }
            return make("bolt.horizontal", "First answer", parts.joined(separator: ", "), confidence >= 70 ? .signal : .amber)
        case "cascade.computed":
            if d["agrees"]?.bool == true {
                return make("function", "Maths verified by running it", d["result"]?.number.map { "Result \(String(format: "%.6g", $0))" }, .signal)
            }
            if let error = d["error"]?.string { return make("function", "Program could not run", error.humanized.capitalizedFirst, .amber) }
            return make("function", "Answer and program disagree", d["result"]?.number.map { "Program gives \(String(format: "%.6g", $0))" }, .amber)
        case "cascade.grounded":
            return d["settled"]?.bool == true
                ? make("checkmark.seal", "Sources answer the question", "Answer rewritten from what was fetched", .signal)
                : make("questionmark.circle", "Sources did not settle it", "The answer says what is still unknown", .amber)
        case "cascade.vote":
            let attempts = d["attempts"]?.int ?? 0, agreeing = d["agreeing"]?.int ?? 0
            return make("person.3", "\(agreeing) of \(attempts) attempts agree", agreeing >= 2 ? "Majority answer kept" : "Sent to adjudication", agreeing >= 2 ? .signal : .amber)
        case "evidence.planned":
            let links = d["links"]?.array.count ?? 0
            if d["search"]?.bool == true { return make("magnifyingglass", "Looking for evidence", "Searching reference sources") }
            if links > 0 { return make("link", "Reading your links", "\(links) link\(links == 1 ? "" : "s")") }
            return nil
        case "evidence.fetched":
            let host = Self.host(d["uri"]?.string)
            return make("doc.text.magnifyingglass", d["title"]?.string ?? host, "Fetched from \(host), kept as \(d["source_id"]?.string ?? "a record")", .signal)
        case "evidence.unavailable":
            let reason = (d["reason"]?.string ?? "unavailable").humanized
            return make("doc.questionmark", "Could not use \(Self.host(d["uri"]?.string))", reason.capitalizedFirst, .faint)
        case "evidence.denied":
            return make("hand.raised", "Blocked \(Self.host(d["uri"]?.string))", "Private or disallowed address", .alert)
        case "PLANNING":
            let nodes = d["nodes"]?.array.compactMap { $0["name"]?.string } ?? []
            guard !nodes.isEmpty else { return nil }
            let iteration = d["iteration"]?.int ?? 1
            return make("point.topleft.down.to.point.bottomright.curvepath", iteration > 1 ? "Revision \(iteration - 1): new plan" : "Planned \(nodes.count) step\(nodes.count == 1 ? "" : "s")",
                        nodes.map(Self.stepName).joined(separator: ", "))
        case "node.started":
            guard let node = d["node"]?.string else { return nil }
            return make("circle.dotted", "Running \(Self.stepName(node))", nil, .amber)
        case "operation.completed":
            let name = d["name"]?.string ?? "operation"
            let answer = d["result"]?["answer"]?.string.map { String($0.prefix(160)) }
            let findings = d["result"]?["findings"]?.array.count ?? 0
            return make("checkmark.circle", "\(Self.stepName(name).capitalizedFirst) done", answer ?? "\(findings) finding\(findings == 1 ? "" : "s")", .signal)
        case "node.completed":
            return d["node"]?.string == "synthesis" ? make("text.alignleft", "Draft answer written", nil, .signal) : nil
        case "node.skipped":
            return make("arrow.turn.down.right", "Skipped \(Self.stepName(d["node"]?.string ?? "a step"))", (d["reason"]?.string ?? "").humanized.capitalizedFirst, .faint)
        case "node.limited":
            return make("exclamationmark.triangle", "\(Self.stepName(d["node"]?.string ?? "A step").capitalizedFirst) unavailable", (d["error_type"]?.string ?? "").humanized.capitalizedFirst, .amber)
        case "critic.completed":
            let audit = d["audit"] ?? .null
            let revisions = audit["required_revisions"]?.array.compactMap(\.string) ?? []
            switch audit["audit_status"]?.string {
            case "revise": return make("pencil.and.outline", "Critic asked for \(revisions.count) revision\(revisions.count == 1 ? "" : "s")", revisions.first, .amber)
            case "limited": return make("questionmark.diamond", "Critic: the records cannot settle everything", revisions.first ?? audit["answer"]?.string, .amber)
            default: return make("checkmark.seal", "Critic passed the draft", audit["answer"]?.string.map { String($0.prefix(140)) }, .signal)
            }
        case "verifier.completed":
            let verdicts = d["verdicts"]?.array.compactMap { $0["verdict"]?.string } ?? []
            let counts = Dictionary(grouping: verdicts, by: { $0 }).mapValues(\.count)
            let text = ["supported", "unsupported", "contradicted", "not_checkable"].compactMap { key in counts[key].map { "\($0) \(key.humanized)" } }.joined(separator: ", ")
            let bad = (counts["unsupported"] ?? 0) + (counts["contradicted"] ?? 0)
            return make("person.2.badge.gearshape", "Second model checked \(verdicts.count) claim\(verdicts.count == 1 ? "" : "s")", text, bad > 0 ? .amber : .signal)
        case "plan.proposal_accepted":
            let picked = d["selected"]?.array.compactMap(\.string) ?? []
            return make("plus.circle", "Planner added \(picked.map(Self.stepName).joined(separator: ", "))", d["reason"]?.string, .neutral)
        case "dispatch.retry_scheduled":
            return make("arrow.clockwise", d["reason"]?.string == "provider_overloaded" ? "Provider busy, retrying" : "Retrying the connection", nil, .amber)
        case "validation.failed":
            return make("wrench.adjustable", "Reply did not fit the contract, repairing", nil, .amber)
        case "attempt.finished":
            let seconds = (d["duration_ms"]?.number ?? 0) / 1000
            let input = d["tokens"]?["input"]?.int, output = d["tokens"]?["output"]?.int
            let tokens = [input.map { "\($0) in" }, output.map { "\($0) out" }].compactMap { $0 }.joined(separator: ", ")
            return make("bolt", "Model call \(d["number"]?.int ?? 0)", String(format: "%.1f s", seconds) + (tokens.isEmpty ? "" : ", \(tokens) tokens"), .faint)
        case "gate.decided":
            let decision = d["decision"]?.string ?? ""
            let reasons = d["reasons"]?.array.compactMap(\.string).map(\.humanized).joined(separator: ", ")
            switch decision {
            case "PASS": return make("checkmark.shield", "Gate: release", reasons, .signal)
            case "PASS_WITH_LIMITATIONS": return make("checkmark.shield", "Gate: release with limitations", reasons, .signal)
            case "REVISE": return make("arrow.uturn.backward", "Gate: revise", reasons, .amber)
            case "NEEDS_MORE_EVIDENCE": return make("questionmark.circle", "Gate: needs more evidence", reasons, .amber)
            default: return make("xmark.shield", "Gate: \(decision.humanized)", reasons, .alert)
            }
        case "COMPLETED": return make("sparkle", "Answer released", nil, .signal)
        case "NEEDS_USER_INPUT": return make("bubble.left", "Asked you a question", d["question"]?.string, .amber)
        case "BUDGET_EXCEEDED": return make("gauge.with.dots.needle.100percent", "Stopped at a limit", (d["reason"]?.string ?? "").humanized.capitalizedFirst, .alert)
        case "FAILED": return make("xmark.octagon", "Run failed", (d["error_type"]?.string ?? d["reason"]?.string ?? "").humanized.capitalizedFirst, .alert)
        case "CANCELLED": return make("stop.circle", "Stopped", nil, .faint)
        default: return nil
        }
    }

    static func stepName(_ node: String) -> String {
        switch node {
        case "epistemic": "evidence check"
        case "causal": "causal analysis"
        case "systems": "systems map"
        case "flexibility": "alternative explanation"
        case "metacognition": "process audit"
        case "pattern": "pattern search"
        case "abstraction": "abstraction"
        case "metareasoning": "planner"
        case "first_pass": "first answer"
        case "repair": "repair"
        case "grounded", "grounded_2": "answer from evidence"
        case "adjudicate": "adjudication"
        case "sample_2", "sample_3": "independent attempt"
        case "synthesis": "answer"
        case "critic": "critic"
        case "verifier": "second-model check"
        default: node.humanized
        }
    }

    static func host(_ uri: String?) -> String {
        guard let uri, let host = URL(string: uri)?.host() else { return "a source" }
        return host.hasPrefix("www.") ? String(host.dropFirst(4)) : host
    }

    private static func parse(_ text: String?) -> Date? { DuoLive.date(text) }
}

extension String {
    var humanized: String { replacingOccurrences(of: "_", with: " ") }
    var capitalizedFirst: String { prefix(1).uppercased() + dropFirst() }
}

extension AethyrosModel {
    /// Appends the new steps of one task's trace to its stream. Cheap when nothing changed (an empty page).
    func refreshStream(_ store: SessionStore, _ id: String) async {
        if let running = streamRefreshes[id] { await running.value; return }
        let task = Task {
            var after = streamCursor[id] ?? 0
            var live = duoLive[id] ?? DuoLive()
            var steps: [StreamEvent] = []
            var lines: [DuoEntry] = []
            var changed = false
            while !Task.isCancelled {
                guard let page = try? await json(store, "v1/tasks/\(id)/trace", query: [URLQueryItem(name: "after", value: String(after))]) else { break }
                let events = page.array
                guard let last = events.last?["seq"]?.int, last > after else {
                    if streamCursor[id] == nil { streamCursor[id] = after }
                    break
                }
                after = last
                steps.append(contentsOf: events.compactMap(StreamEvent.from))
                lines.append(contentsOf: events.compactMap(DuoEntry.from))
                if live.seq > 0 || events.contains(where: { ($0["kind"]?.string ?? "").hasPrefix("duo.") }) {
                    for event in events { live.apply(event) }
                    changed = true
                }
                if events.count < 100 { break }
            }
            // Publish one replay per turn; archived pages must not each trigger a layout and scroll.
            if !steps.isEmpty { streams[id, default: []].append(contentsOf: steps) }
            if !lines.isEmpty { duo[id, default: []].append(contentsOf: lines) }
            if changed { duoLive[id] = live }
            if after > 0 { streamCursor[id] = after }
        }
        streamRefreshes[id] = task
        await task.value
        streamRefreshes.removeValue(forKey: id)
    }

    /// Steps, model calls and wall time of a finished stream, for its folded summary line.
    func streamSummary(_ id: String) -> String {
        let events = streams[id] ?? []
        let steps = events.filter { !["attempt.finished"].contains($0.kind) }.count
        let calls = events.filter { $0.kind == "attempt.finished" }.count
        var parts = ["\(steps) step\(steps == 1 ? "" : "s")", "\(calls) model call\(calls == 1 ? "" : "s")"]
        if let first = events.first?.at, let last = events.last?.at {
            let seconds = Int(last.timeIntervalSince(first).rounded())
            if seconds > 0 { parts.append(seconds >= 90 ? "\(seconds / 60) min \(seconds % 60) s" : "\(seconds) s") }
        }
        return parts.joined(separator: ", ")
    }
}

// MARK: - Motion

/// The dock's row motion as a transition: arrive 14 pt below with a clearing blur, leave 10 pt upward.
struct RowLift: ViewModifier {
    let state: Int   // 0 shown, 1 arriving, -1 leaving
    func body(content: Content) -> some View {
        content.opacity(state == 0 ? 1 : 0).offset(y: state == 1 ? 14 : state == -1 ? -10 : 0).blur(radius: state == 1 ? 6 : 0)
    }
}

extension AnyTransition {
    static func aethyrosRow(reduced: Bool) -> AnyTransition {
        reduced ? .opacity : .asymmetric(insertion: .modifier(active: RowLift(state: 1), identity: RowLift(state: 0)),
                                         removal: .modifier(active: RowLift(state: -1), identity: RowLift(state: 0)))
    }
}
