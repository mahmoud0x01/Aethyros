import SwiftUI

// The live session of an Aethyros turn. The chat is the worker's: its thinking, tool calls and replies, in
// order, with Aethyros stepping in where it reached the worker or you. What Aethyros does in the background (its
// investigations, what it kept to itself, what it learned) goes to the Aethyros panel on the right. Both are rebuilt
// from the task's duo.* trace, so they are the record.

struct DuoLive: Equatable {
    struct Delegate: Equatable, Identifiable {
        let id: String
        let session: String
        let role: String
        let title: String
        let prompt: String
        let status: String
        /// When the worker handed the task over (duo.delegate carries the engine's start), for the dock's duration.
        var started: Date?
        var ended: Date?
    }
    var delegates: [Delegate] = []
    var stopReason: String?
    struct Thought: Equatable {
        var text = ""
        var done = false
        /// The engine's own start and end of the thought, else when the trace first and last saw it.
        var started: Date?
        var ended: Date?
        var seconds: Int { max(1, Int((ended ?? started ?? .now).timeIntervalSince(started ?? .now).rounded())) }
        /// How long it took, in words: "4 s", "1 min 12 s".
        var duration: String { Self.span(seconds) }
        static func span(_ seconds: Int) -> String { seconds < 60 ? "\(seconds) s" : "\(seconds / 60) min" + (seconds % 60 == 0 ? "" : " \(seconds % 60) s") }
    }

    struct Tool: Equatable, Identifiable {
        let id: String
        var tool = "", kind = "other", status = "running", title = "", path = "", command = "", query = "", url = ""
        var server = "", name = "", output = "", diff = ""
        var exit: Int?
        var added = 0, removed = 0
        /// The engine's call id, which ties a permission request to this card.
        var call = ""
        /// A permission this call asked for: its request id, and the answer once given (once, always, reject).
        var permission: String?
        var allowed: String?
        /// When the trace first saw the call and when it settled, for the Activity feed's timestamps.
        var started: Date?
        var ended: Date?
        var asking: Bool { permission != nil && allowed == nil }
        var running: Bool { status == "running" || status == "pending" }
        var failed: Bool { status == "error" || (exit.map { $0 != 0 } ?? false) }
        /// What the call was about, for one line.
        var target: String {
            switch kind {
            case "shell": return command.isEmpty ? title : command
            case "search": return query.isEmpty ? title : query
            case "web": return url.isEmpty ? title : StreamEvent.host(url)
            case "mcp": return [server, name].filter { !$0.isEmpty }.joined(separator: " · ")
            default: return path.isEmpty ? title : path
            }
        }
    }

    struct Step: Equatable {
        var consult: Int?
        var lens = "", action = "", message = "", reason = "", cause = ""
        var evidence: [String] = []
        /// duo-v4: the memories this interjection used, and whether it handed remembered context to the worker.
        var memories: [Int] = []
        var handed = false
        /// When Aethyros stepped in, for the Activity feed.
        var at: Date? = nil
    }

    struct Consult: Equatable, Identifiable {
        let id: Int
        var lens = "", reason = ""
        var background = false
        var thought = Thought()
        var tools: [String] = []
        var outcome: String?
        var finding = ""
        var started: Date?
        var ended: Date?
        var priority = ""                     // high, normal or low (background investigations)
        var allowed: TimeInterval?            // ... and the time it may take
        var timeboxed = false
        var running: Bool { outcome == nil }
    }

    struct Held: Equatable, Identifiable { let id: Int; var lens: String; var reason: String; var finding: String; var at: Date? }

    /// A model call that failed (duo.error), as the chat shows it.
    struct Failure: Equatable {
        var who = "worker", kind = "unknown", title = "", message = "", name = ""
        var provider = "", model = ""
        var status: Int?
        var retrying = false
        var retryable = false
        var lens = ""
        /// When the failure was recorded, for the Activity feed.
        var at: Date? = nil
    }

    /// The engine retrying a provider call on its own (duo.retrying).
    struct Retry: Equatable { var attempt = 1; var next: Date?; var title = ""; var message = "" }

    /// A question for the user: the worker's (the engine's question tool) or Aethyros's.
    struct Ask: Equatable, Identifiable {
        struct Option: Equatable, Hashable { var label: String; var description: String }
        struct Question: Equatable { var question: String; var header: String; var options: [Option]; var multiple: Bool; var custom: Bool }
        let id: String
        var who: String
        var questions: [Question]
        var call = ""
        var answers: [[String]]?
        var dismissed = false
        var open: Bool { answers == nil && !dismissed }
    }

    /// The worker's to-do list (todowrite), as last written.
    struct Plan: Equatable {
        struct Item: Equatable, Identifiable { let id: String; var content: String; var status: String; var priority: String }
        var items: [Item] = []
        var revisions = 0
        var carried = false
        var done: Int { items.filter { $0.status == "completed" }.count }
        var current: Item? { items.first { $0.status == "in_progress" } ?? items.first { $0.status == "pending" } }
    }
    struct Learned: Equatable, Identifiable { let id: Int; var cause: String; var fix: String; var by: String }
    struct FileStat: Equatable { var added = 0; var removed = 0; var edits = 0 }

    enum Item: Equatable, Identifiable {
        case you(Int, String, Bool)          // seq, text, to Aethyros
        case thought(String)                 // reasoning part id
        case tools(String, [String])         // group id, tool part ids (consecutive calls)
        case worker(Int, String)
        case aethyros(Int, Step)               // Aethyros reached the worker
        case reply(Int, String)              // Aethyros answered you
        case note(Int, String, Bool)         // a system line; true = warning
        case recall(Int)                     // duo-v4: Aethyros checked its memory (index into recalls)
        case held(Int, String, [Int])        // a hint Aethyros keeps from memory
        case help(Int, String, String)       // the worker asked Aethyros for help: question, what it tried
        case learned(Int)                    // Aethyros learning from the session after the answer
        case draft(String)                   // the worker's reply as it is written (part id)
        case failure(Int)                    // a model call failed (index into failures)
        case retry(Int)                      // the engine is retrying a provider call
        case ask(String)                     // a question for the user (ask id)
        case plan                            // the worker's to-do list, where it first appeared
        case arrived(Int, [String])          // lessons from the previous message reached Aethyros mid-turn

        var id: String {
            switch self {
            case .you(let n, _, _): "u\(n)"
            case .thought(let p): "t\(p)"
            case .tools(let g, _): "g\(g)"
            case .worker(let n, _): "w\(n)"
            case .aethyros(let n, _): "c\(n)"
            case .reply(let n, _): "r\(n)"
            case .note(let n, _, _): "n\(n)"
            case .recall(let n): "m\(n)"
            case .held(let n, _, _): "h\(n)"
            case .help(let n, _, _): "a\(n)"
            case .learned(let n): "l\(n)"
            case .draft(let p): "d\(p)"
            case .failure(let n): "f\(n)"
            case .retry(let n): "y\(n)"
            case .ask(let q): "q\(q)"
            case .plan: "plan"
            case .arrived(let n, _): "v\(n)"
            }
        }
    }

    var items: [Item] = []
    var thoughts: [String: Thought] = [:]
    var tools: [String: Tool] = [:]
    var consults: [Int: Consult] = [:]
    var order: [Int] = []
    var stepped: [Step] = []
    var held: [Held] = []
    var learned: [Learned] = []
    var files: [String] = []
    var fileStats: [String: FileStat] = [:]
    var resolved = 0
    var patternHits = 0
    // failures noted but not investigated, and investigations waiting for a slot.
    var triaged: [Held] = []
    var waiting = 0
    var slots = 0
    var session: String?
    var reviewed: Bool?
    var permissionTools: [String: String] = [:]
    private var permissionCards: [String: String] = [:]    // permission id -> call id
    private var legacyAsk: String?
    var seq = -1
    // duo-v4: Aethyros's memory of earlier sessions in this turn.
    var recalls: [Int: MemoryRecall] = [:]
    var memories: [Int: MemoryCard] = [:]
    var learning: MemoryLearning?
    var learningActive: Bool { learning?.active ?? false }
    /// Direct: the worker alone; nothing of Aethyros ran in this turn.
    var direct = false
    var drafts: [String: String] = [:]
    var failures: [Int: Failure] = [:]
    var retries: [Int: Retry] = [:]
    var asks: [String: Ask] = [:]
    var plan: Plan?
    /// Reviews of the plan by Aethyros (plan lens): how many ran, and whether one told the worker to revise.
    var planReviews = 0
    var planRevised = false
    /// The previous message of the chat was still being learned from when this turn started.
    var learningBeside: String?
    var variant: String?
    var brainVariant: String?
    var attachments: [String] = []
    // how full the worker's context is, and compactions.
    var context: ContextUse?
    var compacting = false
    var permissionMode = "ask"
    private var callTools: [String: String] = [:]          // call id -> tool part id
    private var waitingPermissions: [String: String] = [:] // call id -> permission id, before the card arrived
    private var drafted: [String: Int] = [:]               // draft part id -> index in items

    var openAsks: [Ask] { asks.values.filter(\.open).sorted { $0.id < $1.id } }

    var active: [Consult] { order.compactMap { consults[$0] }.filter(\.running) }
    var finished: [Consult] { order.compactMap { consults[$0] }.filter { !$0.running } }
    var failedTools: Int { tools.values.filter(\.failed).count }
    var hasReply: Bool { items.contains { if case .worker = $0 { true } else if case .reply = $0 { true } else { false } } }
    var hasWorkerActivity: Bool {
        items.contains { item in
            switch item {
            case .worker, .draft, .tools, .thought, .ask: true
            default: false
            }
        }
    }
    /// Something of the worker's is visibly in progress (a thought being written or a tool running).
    var busy: Bool {
        switch items.last {
        case .thought(let p): return thoughts[p]?.done == false
        case .tools(_, let pids): return pids.contains { tools[$0]?.running == true }
        case .draft: return true
        default: return false
        }
    }

    mutating func apply(_ event: JSONValue) {
        guard let n = event["seq"]?.int, n > seq, let kind = event["kind"]?.string else { return }
        seq = n
        let d = event["detail"] ?? .null
        let at = Self.date(event["created_at"]?.string)
        // Traces from before the rename name the brain "cortex".
        func s(_ key: String) -> String { let v = d[key]?.string ?? ""; return v == "cortex" ? "aethyros" : v }
        switch kind {
        case "FAILED", "BUDGET_EXCEEDED": stopReason = d["reason"]?.string ?? d["error_type"]?.string
        case "duo.session":
            if s("role") == "worker" {
                session = s("session"); direct = d["direct"]?.bool ?? false
                variant = d["variant"]?.string; brainVariant = d["brain_variant"]?.string
                attachments = d["attachments"]?.array.compactMap(\.string) ?? []
                permissionMode = d["permission_mode"]?.string ?? "ask"
            }
        case "duo.context":
            context = ContextUse(used: d["used"]?.int ?? 0, limit: d["limit"]?.int, compactAt: d["compact_at"]?.number ?? 0.8)
        case "duo.compacting":
            compacting = true
            items.append(.note(n, "Compacting the conversation: its context passed \(Int(((d["compact_at"]?.number ?? 0.8) * 100).rounded()))% of the model's window.", false))
        case "duo.compacted":
            compacting = false
            let before = d["before"]?.int, after = d["after"]?.int
            let how = s("by") == "engine" ? "The engine compacted the conversation to make room." : s("by") == "user" ? "You compacted the conversation." : "Compacted the conversation."
            let sizes = before.flatMap { b in after.map { " \(ContextUse.tokens(b)) → \(ContextUse.tokens($0)) tokens." } } ?? ""
            items.append(.note(n, how + sizes, false))
            if let after { context = ContextUse(used: after, limit: d["limit"]?.int ?? context?.limit, compactAt: context?.compactAt ?? 0.8) }
        case "duo.compact_failed":
            compacting = false
            items.append(.note(n, "Compaction failed (\(s("error_type"))); the turn goes on with the full context.", true))
        case "duo.permission_mode":
            permissionMode = s("mode")
            items.append(.note(n, s("mode") == "full" ? "Full access: the worker's commands and edits run without asking." : "Ask mode: commands and edits ask you first.", false))
        case "duo.user_message":
            items.append(.you(n, s("text"), s("to") == "aethyros"))
        case "duo.y.reasoning":
            let pid = s("pid")
            let start = Self.epoch(d["start"]), end = Self.epoch(d["end"])
            if thoughts[pid] == nil { thoughts[pid] = Thought(started: start ?? at); items.append(.thought(pid)) }
            if let start { thoughts[pid]?.started = start }
            thoughts[pid]?.text += s("delta")
            if d["done"]?.bool == true { thoughts[pid]?.done = true; thoughts[pid]?.ended = end ?? at }
        case "duo.y.draft":
            let pid = s("pid")
            if drafts[pid] == nil { drafted[pid] = items.count; items.append(.draft(pid)) }
            drafts[pid, default: ""] += s("delta")
        case "duo.delegate":
            var delegate = Delegate(id: s("id"), session: s("session"), role: s("role"), title: s("title"), prompt: s("prompt"), status: s("status"))
            // The engine's own start (epoch ms), else when this trace first saw the delegation.
            delegate.started = d["started"]?.number.map { Date(timeIntervalSince1970: $0 / 1000) }
            if ["completed", "error"].contains(delegate.status) { delegate.ended = at }
            if let index = delegates.firstIndex(where: { $0.id == delegate.id }) {
                delegate.started = delegate.started ?? delegates[index].started ?? at
                delegate.ended = delegates[index].ended ?? delegate.ended
                delegates[index] = delegate
            } else {
                delegate.started = delegate.started ?? at
                delegates.append(delegate)
            }
        case "duo.y.tool":
            // The plan and questions have their own cards; their tool calls add nothing in the chat.
            if ["todowrite", "todoread", "question"].contains(s("tool").lowercased()) { return }
            let pid = d["pid"]?.string ?? "seq\(n)"
            let fresh = tools[pid] == nil
            var tool = tools[pid] ?? Tool(id: pid)
            if tool.started == nil { tool.started = at }
            tool.tool = s("tool")
            tool.kind = d["kind"]?.string ?? Self.kind(of: tool.tool)
            tool.status = s("status").isEmpty ? "completed" : s("status")
            if !tool.running { tool.ended = at }
            tool.title = s("title").isEmpty ? s("target") : s("title")
            tool.path = d["path"]?.string ?? ""; tool.command = d["command"]?.string ?? ""
            tool.query = d["query"]?.string ?? ""; tool.url = d["url"]?.string ?? ""
            tool.server = d["server"]?.string ?? ""; tool.name = d["name"]?.string ?? ""
            tool.output = s("output"); tool.diff = s("diff"); tool.exit = d["exit"]?.int
            tool.added = d["added"]?.int ?? 0; tool.removed = d["removed"]?.int ?? 0
            if let call = d["call"]?.string, !call.isEmpty {
                tool.call = call
                callTools[call] = pid
                if let request = waitingPermissions.removeValue(forKey: call) { tool.permission = request }
            }
            if tool.kind == "shell", tool.command.isEmpty, tool.title.isEmpty { tool.command = s("target") }
            if tool.kind != "shell", tool.path.isEmpty, tool.kind != "mcp", tool.kind != "web" { tool.path = s("target") }
            tools[pid] = tool
            if !tool.running, tool.kind == "edit", !tool.path.isEmpty {
                if fileStats[tool.path] == nil { files.append(tool.path) }
                fileStats[tool.path, default: FileStat()].added += tool.added
                fileStats[tool.path, default: FileStat()].removed += tool.removed
                fileStats[tool.path, default: FileStat()].edits += 1
            }
            if fresh {
                if case .tools(let group, let pids) = items.last { items[items.count - 1] = .tools(group, pids + [pid]) }
                else { items.append(.tools(pid, [pid])) }
            }
        case "duo.y.text":
            let text = s("text").trimmingCharacters(in: .whitespacesAndNewlines)
            // The reply streamed as a draft: the stored text takes its place.
            if let pid = d["pid"]?.string, let index = drafted.removeValue(forKey: pid), index < items.count, items[index] == .draft(pid) {
                drafts[pid] = nil
                if text.isEmpty { items.remove(at: index); drafted = drafted.mapValues { $0 > index ? $0 - 1 : $0 } }
                else { items[index] = .worker(n, text) }
            } else if !text.isEmpty {
                items.append(.worker(n, text))
            }
        case "duo.stepped_in":
            let step = Step(consult: d["consult"]?.int, lens: s("lens"), action: s("action"), message: s("message"),
                            reason: s("reason"), cause: s("cause"), evidence: d["evidence"]?.array.compactMap(\.string) ?? [],
                            memories: d["memories"]?.array.compactMap(\.int) ?? [], handed: d["handed"]?.bool ?? false, at: at)
            stepped.append(step)
            if !step.memories.isEmpty, let key = recalls.keys.sorted().last(where: { !Set(recalls[$0]!.found).isDisjoint(with: step.memories) }) {
                recalls[key]?.handed += step.memories
            }
            // Context handed over from memory shows on the recall card itself; anything else is an interjection.
            if !(step.handed && recalls.values.contains { !Set($0.found).isDisjoint(with: step.memories) }) {
                items.append(.aethyros(n, step))
            }
        case "duo.recall":
            var recall = MemoryRecall(trigger: s("trigger").isEmpty ? "message" : s("trigger"),
                                      anchors: d["anchors"]?.array.compactMap(\.string) ?? [])
            for value in d["found"]?.array ?? [] {
                guard let card = MemoryCard.from(value) else { continue }
                memories[card.id] = card
                recall.found.append(card.id)
            }
            recalls[n] = recall
            items.append(.recall(n))
        case "duo.memory.held":
            let ids = d["memories"]?.array.compactMap(\.int) ?? []
            if let key = recalls.keys.sorted().last(where: { !Set(recalls[$0]!.found).isDisjoint(with: ids) }) { recalls[key]?.held = true }
            items.append(.held(n, s("message"), ids))
        case "duo.help":
            items.append(.help(n, s("question"), s("tried")))
        case "duo.learning":
            if d["learn"]?.bool == true || (d["investigations"]?.int ?? 0) > 0 {
                learning = MemoryLearning(started: at)
                if d["learn"]?.bool == true { items.append(.learned(n)) }
            }
        case "duo.memory.saved":
            let saved = MemoryLearning.Saved(id: d["id"]?.int ?? n, kind: s("kind"), title: s("title"), subject: s("subject"),
                                             updated: d["replaces"]?.int != nil)
            learning = learning ?? MemoryLearning(started: at)
            learning?.saved.append(saved)
            memories[saved.id] = MemoryCard(id: saved.id, kind: saved.kind, subject: saved.subject, title: saved.title, learned: at)
        case "duo.memory.refused":
            learning?.refused += 1
        case "duo.learned":
            learning = learning ?? MemoryLearning(started: at)
            learning?.done = true
        case "duo.x.reply":
            items.append(.reply(n, s("text")))
        case "duo.signal":
            guard let c = d["consult"]?.int else { return }
            consults[c] = Consult(id: c, lens: s("lens"), reason: s("reason"), background: d["background"]?.bool ?? false, started: at,
                                  priority: s("priority"), allowed: d["seconds"]?.int.map(TimeInterval.init))
            order.append(c)
            if d["seconds"] != nil { waiting = max(0, waiting - 1) }
        case "duo.triaged":
            triaged.append(Held(id: n, lens: s("tool"), reason: s("reason"), finding: s("signature"), at: at))
        case "duo.queued":
            waiting = d["waiting"]?.int ?? waiting + 1
            slots = d["limit"]?.int ?? slots
        case "duo.dropped":
            if s("reason") != "the turn ended" && !s("reason").hasPrefix("made room") { waiting = max(0, waiting - 1) }
            if s("reason") == "the turn ended" { waiting = 0 }
        case "duo.x.timeboxed":
            guard let c = d["consult"]?.int else { return }
            consults[c]?.timeboxed = true
        case "duo.x.reasoning":
            guard let c = d["consult"]?.int else { return }
            if consults[c]?.thought.started == nil { consults[c]?.thought.started = at }
            consults[c]?.thought.text += s("delta")
            if d["done"]?.bool == true { consults[c]?.thought.done = true; consults[c]?.thought.ended = at }
        case "duo.x.tool":
            guard let c = d["consult"]?.int else { return }
            let what = [s("title"), s("path"), s("command"), s("tool")].first { !$0.isEmpty } ?? "a tool"
            consults[c]?.tools.append(what)
        case "duo.intervention":
            guard let c = d["consult"]?.int else { return }
            if s("lens") == "plan" {
                planReviews += 1
                if ["note", "instruct"].contains(s("action")) { planRevised = true }
            }
            let cause = s("cause")
            consults[c]?.finding = cause.isEmpty ? s("message") : cause
        case "duo.x.done":
            guard let c = d["consult"]?.int else { return }
            consults[c]?.outcome = s("outcome").isEmpty ? "done" : s("outcome")
            consults[c]?.ended = at
            consults[c]?.thought.done = true
            if consults[c]?.thought.ended == nil { consults[c]?.thought.ended = at }
        case "duo.held":
            if s("lens") == "recall", let key = recalls.keys.sorted().last(where: { !recalls[$0]!.found.isEmpty }) { recalls[key]?.dismissed = true }
            let finding = order.reversed().compactMap { consults[$0] }.first { $0.lens == s("lens") }?.finding ?? ""
            held.append(Held(id: n, lens: s("lens"), reason: s("reason"), finding: finding, at: at))
        case "duo.resolved":
            resolved += 1
        case "duo.pattern.hit":
            patternHits += 1
        case "duo.pattern.saved":
            learned.append(Learned(id: n, cause: s("cause"), fix: s("fix"), by: s("found_by")))
        case "duo.released":
            reviewed = d["reviewed"]?.bool
            if reviewed == true { items.append(.note(n, "Aethyros reviewed the answer and released it.", false)) }
        case "duo.permission":
            permissionTools[s("id")] = s("tool")
            // The request belongs to a tool call: its card asks for it.
            if let call = d["call"]?.string, !call.isEmpty {
                if let pid = callTools[call] { tools[pid]?.permission = s("id") } else { waitingPermissions[call] = s("id") }
                permissionCards[s("id")] = call
            }
        case "duo.permission_answered":
            if let call = permissionCards[s("id")], let pid = callTools[call] {
                tools[pid]?.allowed = d["auto"]?.bool == true ? "auto" : s("reply")
            } else {
                let tool = permissionTools[s("id")].map { " \($0)" } ?? ""
                let reply = ["once": "You allowed\(tool) once.", "always": "You always allow\(tool).", "reject": "You rejected\(tool)."][s("reply")]
                if let reply { items.append(.note(n, reply, false)) }
            }
        case "duo.error":
            var failure = Failure(who: s("who"), kind: s("kind"), title: s("title"), message: s("message"), name: s("name"),
                                  provider: s("provider"), model: s("model"), status: d["status"]?.int,
                                  retrying: d["retrying"]?.bool ?? false, retryable: d["retryable"]?.bool ?? false, lens: s("lens"))
            if failure.title.isEmpty { failure.title = "The model call failed" }
            failure.at = at
            failures[n] = failure
            if failure.who == "worker" { items.append(.failure(n)) }
        case "duo.retrying":
            let next = d["next"]?.number.map { Date(timeIntervalSinceNow: $0 > 1e11 ? ($0 / 1000 - Date().timeIntervalSince1970) : $0) }
            retries[n] = Retry(attempt: d["attempt"]?.int ?? 1, next: next, title: s("title"), message: s("message"))
            if case .retry = items.last { items.removeLast() }
            items.append(.retry(n))
        case "duo.ask":
            let questions = (d["questions"]?.array ?? []).map { q in
                Ask.Question(question: q["question"]?.string ?? "", header: q["header"]?.string ?? "",
                             options: (q["options"]?.array ?? []).map { Ask.Option(label: $0["label"]?.string ?? "", description: $0["description"]?.string ?? "") },
                             multiple: q["multiple"]?.bool ?? false, custom: q["custom"]?.bool ?? true)
            }
            let id = s("id")
            if asks[id] == nil { items.append(.ask(id)) }
            asks[id] = Ask(id: id, who: s("who").isEmpty ? "worker" : s("who"), questions: questions, call: s("call"))
        case "duo.ask_answered":
            asks[s("id")]?.answers = d["answers"]?.array.map { $0.array.compactMap(\.string) }
            asks[s("id")]?.dismissed = d["dismissed"]?.bool ?? false
        case "duo.question":
            // Before Aethyros asked with a single question of plain options.
            let id = "legacy-\(n)"
            asks[id] = Ask(id: id, who: "aethyros", questions: [Ask.Question(question: s("text"), header: "Aethyros",
                           options: (d["options"]?.array.compactMap(\.string) ?? []).map { Ask.Option(label: $0, description: "") },
                           multiple: false, custom: true)])
            items.append(.ask(id))
            legacyAsk = id
        case "duo.y.todo":
            let list = (d["todos"]?.array ?? []).enumerated().map { index, t in
                Plan.Item(id: t["id"]?.string ?? "\(index)", content: t["content"]?.string ?? "",
                          status: t["status"]?.string ?? "pending", priority: t["priority"]?.string ?? "medium")
            }
            if plan == nil { plan = Plan(); items.append(.plan) }
            if plan?.items.map(\.content) != list.map(\.content), plan?.items.isEmpty == false { plan?.revisions += 1 }
            plan?.items = list
            plan?.carried = d["carried"]?.bool ?? false
        case "duo.memory.arrived":
            items.append(.arrived(n, d["titles"]?.array.compactMap(\.string) ?? []))
        case "duo.learning_parallel":
            learningBeside = s("task")
        case "duo.paused":
            if s("by") == "user" { items.append(.note(n, "You paused the worker.", false)) }
        case "duo.resumed":
            let how = ["as_instructed": "as instructed", "overruled": "overruling Aethyros", "edited": "with your edited instruction",
                       "timeout": "on its own after no reply"][s("how")] ?? s("how")
            items.append(.note(n, "The worker resumed \(how).", false))
        case "duo.answered":
            if let id = legacyAsk { asks[id]?.answers = [[s("text")]]; legacyAsk = nil }
        case "duo.worker_unavailable":
            // Before an unclassified failure.
            failures[n] = Failure(who: "worker", kind: "unknown", title: "The worker's model did not respond", message: s("error"), retrying: true)
            items.append(.failure(n))
        case "duo.demoted":
            items.append(.note(n, "Aethyros's brain was set to observe only (\(s("reason"))). The rules still apply.", true))
        case "duo.unanswered":
            if let id = legacyAsk { asks[id]?.dismissed = true; legacyAsk = nil }
        default:
            break
        }
    }

    /// An engine time (milliseconds since 1970) in a trace detail.
    static func epoch(_ value: JSONValue?) -> Date? {
        guard let ms = value?.number, ms > 1e11 else { return nil }
        return Date(timeIntervalSince1970: ms / 1000)
    }

    static func kind(of tool: String) -> String {
        let t = tool.lowercased()
        if ["edit", "write", "patch", "apply_patch", "multiedit"].contains(t) { return "edit" }
        if ["bash", "shell"].contains(t) { return "shell" }
        if ["read", "list", "ls"].contains(t) { return "read" }
        if ["grep", "glob", "search", "codesearch"].contains(t) { return "search" }
        if t.hasPrefix("web") || t.hasPrefix("browse") || t.hasPrefix("browser") { return "web" }
        if ["task", "agent"].contains(t) { return "agent" }
        return t.contains("_") ? "mcp" : "other"
    }

    private static let stamp: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX"); f.timeZone = TimeZone(identifier: "UTC"); f.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
        return f
    }()
    /// The trace's timestamp, with its UTC offset applied ("2026-12-09T05:28:33.123+07:00", "...Z", or none = UTC).
    static func date(_ text: String?) -> Date? {
        guard let text, text.count >= 19, let base = stamp.date(from: String(text.prefix(19))) else { return nil }
        let rest = text.dropFirst(19).drop { $0 == "." || $0.isNumber }
        guard let sign = rest.first, sign == "+" || sign == "-" else { return base }
        let digits = rest.dropFirst().filter(\.isNumber)
        guard digits.count >= 2, let hours = Int(digits.prefix(2)) else { return base }
        let minutes = digits.count >= 4 ? Int(digits.dropFirst(2).prefix(2)) ?? 0 : 0
        let offset = TimeInterval(hours * 3600 + minutes * 60)
        return base.addingTimeInterval(sign == "+" ? -offset : offset)
    }

    static func lens(_ name: String) -> String {
        ["abstraction": "Principle", "causal": "Root cause", "pattern": "Pattern", "systems": "Ripple effects", "stuck": "Loop check",
         "budget": "Budget", "ask": "The worker's question", "chat": "Your message", "gate": "Answer review", "user": "Your instruction",
         "epistemic": "Evidence", "recall": "Memory", "progress": "Progress check", "learn": "Learning",
         "plan": "Plan review", "delegate_prompt": "Delegation review", "delegate_progress": "Subagent progress"][name] ?? name.capitalizedFirst
    }

    static func lensSymbol(_ name: String) -> String {
        ["abstraction": "circle.hexagongrid", "causal": "arrow.triangle.branch", "pattern": "square.stack.3d.up", "systems": "point.3.filled.connected.trianglepath.dotted",
         "stuck": "arrow.triangle.2.circlepath", "budget": "gauge.with.dots.needle.67percent", "ask": "questionmark.bubble", "chat": "bubble.left.and.text.bubble.right",
         "gate": "checkmark.seal", "recall": "brain", "progress": "gauge.with.needle", "learn": "books.vertical",
         "plan": "checklist"][name] ?? "sparkle"
    }
}

// MARK: - The chat of an Aethyros turn

struct DuoSession: View {
    let live: DuoLive
    let verbosity: Verbosity
    let running: Bool
    let pause: DuoEntry?
    var permissions: [DuoEntry] = []
    let palette: AethyrosPalette
    let reduced: Bool
    let steer: (String, String?) -> Void
    /// answer a question (its id, one list per question; nil skips it), and the ways out of a failure.
    var answer: (String, [[String]]?) -> Void = { _, _ in }
    var retry: (() -> Void)? = nil
    var changeModel: (() -> Void)? = nil
    var settings: (() -> Void)? = nil
    @State private var editing = false
    @State private var edited = ""
    @State private var reply = ""

    private var p: AethyrosPalette { palette }

    private var shown: [DuoLive.Item] {
        live.items.filter { item in
            switch item {
            case .thought(let pid):
                // A thought shows from its start while the turn runs (its text streams in), and later only with text.
                guard verbosity != .low, let thought = live.thoughts[pid] else { return false }
                return !thought.text.isEmpty || (running && !thought.done)
            case .tools(_, let pids):
                // A call that asked for your permission shows at every level: you decided on it.
                return pids.contains { pid in
                    let tool = live.tools[pid]
                    return tool?.permission != nil || (verbosity != .low && !live.delegates.contains(where: { $0.id == pid }))
                }
            case .note(_, _, let warning): return warning || verbosity != .low
            case .retry: return running && item == live.items.last
            case .arrived: return verbosity != .low
            case .reply, .you(_, _, true): return false
            default: return true
            }
        }
    }

    /// Permission requests with no tool card to sit on (the brain's, or ones from before).
    private var loosePermissions: [DuoEntry] {
        let carded = Set(live.tools.values.compactMap(\.permission))
        return permissions.filter { !carded.contains($0.ref ?? "") }
    }

    @State private var activityLimit = 36

    var body: some View {
        let items = shown
        let hidden = running ? 0 : max(0, items.count - activityLimit)
        VStack(alignment: .leading, spacing: 12) {
            if hidden > 0 {
                Button("Show earlier activity") { activityLimit += 36 }
                    .buttonStyle(.bordered).font(AethyrosFont.font(12))
            }
            ForEach(items.dropFirst(hidden)) { item in
                row(item).transition(item.isAethyros ? .aethyrosArrive(reduced: reduced) : .aethyrosRow(reduced: reduced))
            }
            if running && !live.busy && pause == nil && live.openAsks.isEmpty && permissions.isEmpty && !waitingRetry {
                WorkingLine(text: live.items.isEmpty ? "The worker is starting" : "The worker is working", palette: p, reduced: reduced)
                    .transition(.opacity)
            }
            if let pause, running { pauseCard(pause).transition(.aethyrosArrive(reduced: reduced)) }
            if running { ForEach(loosePermissions) { request in permissionCard(request).transition(.aethyrosRow(reduced: reduced)) } }
        }
    }

    private var waitingRetry: Bool { if case .retry = live.items.last { true } else { false } }

    @ViewBuilder private func row(_ item: DuoLive.Item) -> some View {
        switch item {
        case .draft(let pid):
            DraftText(text: live.drafts[pid] ?? "", live: running, palette: p, reduced: reduced)
        case .failure(let n):
            if let failure = live.failures[n] {
                FailureCard(failure: failure, final: !running && !failure.retrying, palette: p, reduced: reduced,
                            retry: retry, changeModel: changeModel, settings: settings)
            }
        case .retry(let n):
            if let retry = live.retries[n] { RetryLine(retry: retry, palette: p, reduced: reduced) }
        case .ask(let id):
            if let ask = live.asks[id] {
                AskCard(ask: ask, live: running, palette: p, reduced: reduced) { rows in answer(id, rows) }
            }
        case .plan:
            if let plan = live.plan {
                PlanCard(plan: plan, live: running, reviews: live.planReviews, revised: live.planRevised, palette: p, reduced: reduced)
            }
        case .arrived(_, let titles):
            HStack(alignment: .top, spacing: 8) {
                Image(systemName: "sparkles").font(.system(size: 11, weight: .semibold)).foregroundStyle(p.gold).padding(.top, 1)
                VStack(alignment: .leading, spacing: 2) {
                    Text("Aethyros finished learning from your last message").font(AethyrosFont.font(12, .medium)).foregroundStyle(p.ink.opacity(0.8))
                    Text(titles.prefix(3).joined(separator: " · ")).font(AethyrosFont.font(11.5)).foregroundStyle(p.muted).lineLimit(2)
                }
            }
        case .you(_, let text, let toAethyros):
            YouBubble(text: text, toAethyros: toAethyros, palette: p)
        case .thought(let pid):
            if let thought = live.thoughts[pid] {
                ThinkingCard(thought: thought, live: running, rows: verbosity == .high ? 4 : 1, palette: p, tint: p.muted, reduced: reduced)
            }
        case .tools(_, let pids):
            ToolGroup(tools: pids.compactMap { live.tools[$0] }, expanded: verbosity == .high, live: running, palette: p, reduced: reduced) { request, reply in
                steer("permission:\(reply)", request)
            }
        case .worker(_, let text):
            AethyrosReplyContent(source: text, palette: p)
        case .aethyros(_, let step):
            AethyrosInterjection(step: step, memories: step.memories.compactMap { live.memories[$0] }, palette: p, reduced: reduced)
        case .recall(let n):
            if let recall = live.recalls[n] {
                RecallCard(recall: recall, memories: live.memories, running: running, verbosity: verbosity, palette: p, reduced: reduced)
            }
        case .held(_, let hint, let ids):
            HeldHintCard(hint: hint, memories: ids.compactMap { live.memories[$0] }, palette: p)
        case .help(_, let question, let tried):
            HelpCard(question: question, tried: tried, palette: p, reduced: reduced)
        case .learned:
            if let learning = live.learning { LearnedCard(learning: learning, verbosity: verbosity, palette: p, reduced: reduced) }
        case .reply(_, let text):
            AethyrosReply(text: text, palette: p)
        case .note(_, let text, let warning):
            HStack(spacing: 7) {
                Rectangle().fill(p.hairline).frame(width: 14, height: 1)
                Text(text).font(AethyrosFont.font(12)).foregroundStyle(warning ? p.amber : p.faint)
            }
        }
    }

    /// Parsed once per text: a body runs on every update of the chat, and re-parsing long replies each time made
    /// scrolling and live updates re-do the work for every visible message.
    static func markdown(_ text: String) -> AttributedString {
        if let hit = markdownCache[text] { return hit }
        let parsed = (try? AttributedString(markdown: text, options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace))) ?? AttributedString(text)
        if markdownCache.count > 400 { markdownCache.removeAll(keepingCapacity: true) }
        markdownCache[text] = parsed
        return parsed
    }
    @MainActor private static var markdownCache: [String: AttributedString] = [:]

    // MARK: cards that wait for you

    private func pauseCard(_ pause: DuoEntry) -> some View {
        let shape = RoundedRectangle(cornerRadius: 16, style: .continuous)
        return VStack(alignment: .leading, spacing: 9) {
            HStack(spacing: 7) {
                Image(systemName: "pause.circle.fill").foregroundStyle(p.amber)
                Text(pause.text).font(AethyrosFont.font(13.5, .semibold)).fixedSize(horizontal: false, vertical: true)
            }
            if let instruction = pause.detail, !instruction.isEmpty {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Instruction to the worker").font(AethyrosFont.font(11, .medium)).foregroundStyle(p.faint)
                    Text(instruction).font(AethyrosFont.font(13.5)).lineSpacing(2).fixedSize(horizontal: false, vertical: true)
                }
            }
            if editing {
                HStack(spacing: 8) {
                    TextField("New instruction for the worker", text: $edited, axis: .vertical).textFieldStyle(.plain)
                        .font(AethyrosFont.font(13)).padding(8)
                        .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(p.chip))
                    action("Send", primary: true) { steer("edit", edited); editing = false }.disabled(edited.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
            HStack(spacing: 8) {
                action(pause.detail == nil ? "Resume" : "Resume as instructed", primary: true) { steer("resume", nil) }
                if pause.detail != nil { action("Overrule") { steer("overrule", nil) } }
                action(editing ? "Cancel edit" : "Edit instruction") { edited = pause.detail ?? ""; editing.toggle() }
                Spacer(minLength: 0)
                Text("Resumes by itself in 2 min").font(AethyrosFont.font(11)).foregroundStyle(p.faint)
            }
        }
        .padding(13)
        .background(shape.fill(p.amber.opacity(0.08)))
        .overlay(shape.strokeBorder(p.amber.opacity(0.45), lineWidth: 1))
    }

    private func permissionCard(_ request: DuoEntry) -> some View {
        let shape = RoundedRectangle(cornerRadius: 16, style: .continuous)
        return VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 7) {
                Image(systemName: "lock.shield").foregroundStyle(p.amber)
                Text(request.text).font(AethyrosFont.font(13.5, .semibold)).fixedSize(horizontal: false, vertical: true)
            }
            if let detail = request.detail, !detail.isEmpty {
                Text(detail).font(.system(size: 11.5, design: .monospaced)).foregroundStyle(p.muted).lineLimit(4)
            }
            HStack(spacing: 8) {
                action("Allow once", primary: true) { steer("permission:once", request.ref) }
                action("Always allow") { steer("permission:always", request.ref) }
                action("Reject") { steer("permission:reject", request.ref) }
            }
        }
        .padding(13)
        .background(shape.fill(p.amber.opacity(0.08)))
        .overlay(shape.strokeBorder(p.amber.opacity(0.45), lineWidth: 1))
    }

    private func action(_ title: String, primary: Bool = false, _ run: @escaping () -> Void) -> some View {
        Button(action: run) {
            Text(title).font(AethyrosFont.font(12.5, .medium)).padding(.horizontal, 11).frame(height: 26)
                .foregroundStyle(primary ? p.limeInk : p.ink)
                .background(Capsule().fill(primary ? p.lime : p.chip))
        }
        .buttonStyle(.plain)
    }
}

private extension DuoLive.Item {
    var isAethyros: Bool { if case .aethyros = self { true } else if case .reply = self { true } else { false } }
}

// MARK: - Pieces

struct YouBubble: View {
    let text: String
    let toAethyros: Bool
    let palette: AethyrosPalette
    /// Shown beside the bubble, at its foot (a sent message's Edit / Rewind / Copy), so it adds no height.
    var actions: AnyView? = nil
    /// Files sent with the message.
    var files: [String] = []
    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 18, style: .continuous)
        HStack(alignment: .bottom, spacing: 6) {
            Spacer(minLength: 80)
            if let actions { actions }
            VStack(alignment: .trailing, spacing: 4) {
                if toAethyros {
                    HStack(spacing: 5) {
                        Text("To Aethyros").font(AethyrosFont.font(11, .medium)).foregroundStyle(palette.signal)
                        AethyrosMark(size: 12, ink: palette.ink, core: palette.lime)
                    }
                }
                if !files.isEmpty { SentAttachments(paths: files, palette: palette) }
                Text(text).font(AethyrosFont.font(14.5)).lineSpacing(2).textSelection(.enabled)
                    .foregroundStyle(toAethyros ? palette.ink : palette.canvas)
                    .padding(.horizontal, 14).padding(.vertical, 9)
                    .background(shape.fill(toAethyros ? palette.lime.opacity(0.1) : palette.ink.opacity(0.9)))
                    .overlay(shape.strokeBorder(toAethyros ? palette.signal.opacity(0.65) : .clear, lineWidth: 1.2))
            }
        }
    }
}

/// Aethyros reaching the worker: a lime-railed card that slides in from the left with one glow.
struct AethyrosInterjection: View {
    let step: DuoLive.Step
    var memories: [MemoryCard] = []
    let palette: AethyrosPalette
    let reduced: Bool
    @State private var glow = 1.0

    private var warm: Bool { ["instruct", "block", "pause", "stop"].contains(step.action) }
    private var label: String {
        if step.handed || (step.lens == "recall" && step.action == "note") { return "handed over context" }
        return ["note": "note to the worker", "instruct": "directive", "block": "held the answer back", "pause": "paused the worker",
                "stop": "stopped the work"][step.action] ?? step.action
    }

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 16, style: .continuous)
        let tone = warm ? palette.amber : palette.signal
        HStack(alignment: .top, spacing: 10) {
            AethyrosMark(size: 20, ink: palette.ink, core: palette.lime)
            VStack(alignment: .leading, spacing: 5) {
                HStack(spacing: 6) {
                    Text("Aethyros").font(AethyrosFont.font(12, .semibold)).foregroundStyle(palette.signal)
                    if !step.lens.isEmpty {
                        Image(systemName: DuoLive.lensSymbol(step.lens)).font(.system(size: 9.5)).foregroundStyle(palette.faint)
                        Text(DuoLive.lens(step.lens)).font(AethyrosFont.font(11.5)).foregroundStyle(palette.faint)
                    }
                    Text(label).font(AethyrosFont.font(10.5, .semibold)).foregroundStyle(tone)
                        .padding(.horizontal, 7).frame(height: 17).background(Capsule().fill(tone.opacity(0.14)))
                }
                Text(DuoSession.markdown(step.message.isEmpty ? step.reason : step.message)).font(AethyrosFont.font(14)).lineSpacing(3)
                    .textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                if !step.cause.isEmpty && !step.message.contains(step.cause) {
                    Text("Cause: \(step.cause)").font(AethyrosFont.font(12.5)).foregroundStyle(palette.muted).fixedSize(horizontal: false, vertical: true)
                }
                if !memories.isEmpty {
                    FromMemory(memories: memories, palette: palette)
                } else if !step.evidence.isEmpty {
                    HStack(spacing: 5) {
                        ForEach(Array(step.evidence.prefix(3).enumerated()), id: \.offset) { _, item in
                            Text(item).font(.system(size: 10.5, design: .monospaced)).foregroundStyle(palette.muted).lineLimit(1)
                                .padding(.horizontal, 7).frame(height: 19).background(Capsule().fill(palette.chip))
                        }
                    }
                }
            }
            Spacer(minLength: 0)
        }
        .padding(.leading, 14).padding([.trailing, .vertical], 12)
        .background(shape.fill(tone.opacity(0.08)))
        .overlay(alignment: .leading) { Capsule().fill(tone).frame(width: 3).padding(.vertical, 11).padding(.leading, 5) }
        .overlay(shape.strokeBorder(tone.opacity(0.28), lineWidth: 1))
        .shadow(color: tone.opacity(0.4 * glow), radius: 18 * glow)
        .onAppear { if !reduced { withAnimation(.easeOut(duration: 1.4).delay(0.25)) { glow = 0 } } else { glow = 0 } }
    }
}

/// Aethyros answering you directly.
struct AethyrosReply: View {
    let text: String
    let palette: AethyrosPalette
    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 18, style: .continuous)
        HStack(alignment: .top, spacing: 10) {
            AethyrosMark(size: 22, ink: palette.ink, core: palette.lime).padding(.top, 2)
            VStack(alignment: .leading, spacing: 5) {
                Text("Aethyros to you").font(AethyrosFont.font(11.5, .semibold)).foregroundStyle(palette.signal)
                Text(DuoSession.markdown(text)).font(AethyrosFont.font(14.5)).lineSpacing(3).textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(.horizontal, 14).padding(.vertical, 11)
            .background(shape.fill(palette.card))
            .overlay(shape.strokeBorder(palette.signal.opacity(0.5), lineWidth: 1.2))
            Spacer(minLength: 60)
        }
    }
}

struct WorkingLine: View {
    let text: String
    let palette: AethyrosPalette
    let reduced: Bool
    var body: some View {
        HStack(spacing: 8) {
            PulseDot(color: palette.signal, reduced: reduced)
            Text(text).font(AethyrosFont.font(13)).foregroundStyle(palette.muted).shimmer(palette.ink, active: !reduced)
        }
    }
}

// MARK: - Thinking

/// A thinking summary being written: its lines arrive one by one from below and wipe in, the card keeps only the last
/// few (older ones fade out under the top edge), and when the thought ends it folds to "Thought for N s".
struct ThinkingCard: View {
    let thought: DuoLive.Thought
    let live: Bool
    var rows = 4
    let palette: AethyrosPalette
    let tint: Color
    let reduced: Bool
    @State private var open = false
    @State private var revealed = -1

    private var lines: [String] { Self.lines(thought.text) }
    private static var lineCache: [String: [String]] = [:]
    private var writing: Bool { live && !thought.done }

    var body: some View {
        VStack(alignment: .leading, spacing: 7) {
            Button { if !writing { withAnimation(AethyrosMotion.or(open ? AethyrosMotion.close : AethyrosMotion.open, reduced: reduced)) { open.toggle() } } } label: {
                HStack(spacing: 6) {
                    ThinkingGlyph(active: writing, color: tint, reduced: reduced)
                    if writing {
                        Text("Thinking").font(AethyrosFont.font(12.5, .medium)).foregroundStyle(palette.muted).shimmer(palette.ink, active: !reduced)
                        if let started = thought.started {
                            // The time so far, from the engine's own start of the thought.
                            TimelineView(.periodic(from: .now, by: 1)) { context in
                                Text(DuoLive.Thought.span(max(0, Int(context.date.timeIntervalSince(started)))))
                                    .font(.system(size: 11.5, weight: .medium, design: .rounded)).foregroundStyle(palette.faint)
                                    .monospacedDigit().contentTransition(.numericText())
                            }
                        }
                    } else {
                        Text("Thought for \(thought.duration)").font(AethyrosFont.font(12.5, .medium)).foregroundStyle(palette.muted)
                        Image(systemName: "chevron.right").font(.system(size: 9, weight: .semibold)).foregroundStyle(palette.faint)
                            .rotationEffect(.degrees(open ? 90 : 0))
                    }
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            if writing {
                stream
            } else if open {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(Array(lines.enumerated()), id: \.offset) { _, line in lineText(line, latest: false) }
                }
                .padding(.leading, 12)
                .overlay(alignment: .leading) { Rectangle().fill(palette.hairline).frame(width: 1.5) }
                .transition(.aethyrosRow(reduced: reduced))
            }
        }
        .task(id: lines.count) { await reveal() }
    }

    private var stream: some View {
        let count = min(max(revealed, 0), lines.count)
        let visible = Array(lines.prefix(count).enumerated()).suffix(rows)
        return VStack(alignment: .leading, spacing: 4) {
            ForEach(visible, id: \.offset) { index, line in
                lineText(line, latest: index == count - 1)
                    .modifier(WipeIn(active: index == count - 1 && !reduced))
                    .transition(reduced ? .opacity : .asymmetric(insertion: .move(edge: .bottom).combined(with: .opacity),
                                                                 removal: .opacity.combined(with: .offset(y: -8))))
            }
        }
        .frame(maxWidth: .infinity, alignment: .bottomLeading)
        .padding(.leading, 12)
        .overlay(alignment: .leading) {
            Capsule().fill(LinearGradient(colors: [tint.opacity(0), tint.opacity(0.7)], startPoint: .top, endPoint: .bottom)).frame(width: 1.5)
        }
        .mask(LinearGradient(stops: [.init(color: .black.opacity(visible.count >= rows && rows > 1 ? 0.15 : 1), location: 0),
                                     .init(color: .black, location: rows > 1 ? 0.45 : 0)], startPoint: .top, endPoint: .bottom))
        .clipped()
        .animation(AethyrosMotion.or(AethyrosMotion.rowIn, reduced: reduced), value: count)
    }

    @ViewBuilder private func lineText(_ line: String, latest: Bool) -> some View {
        let heading = line.hasPrefix("**") && line.hasSuffix("**") && line.count > 4
        Text(heading ? String(line.dropFirst(2).dropLast(2)) : line)
            .font(AethyrosFont.font(12.5, heading ? .semibold : .regular))
            .foregroundStyle(latest || heading ? palette.ink.opacity(0.82) : palette.muted)
            .lineSpacing(2).fixedSize(horizontal: false, vertical: true)
    }

    /// Lines appear one at a time (about seven a second), whatever size the chunk that brought them.
    private func reveal() async {
        if revealed < 0 { revealed = writing ? max(0, lines.count - rows) : lines.count }
        while revealed < lines.count && !Task.isCancelled {
            if reduced || !writing { revealed = lines.count; return }
            try? await Task.sleep(for: .milliseconds(150))
            revealed += 1
        }
    }

    /// The summary broken into display lines: its own line breaks, then long paragraphs at sentence ends and spaces.
    static func lines(_ text: String) -> [String] {
        if let hit = lineCache[text] { return hit }
        let out = split(text)
        if lineCache.count > 400 { lineCache.removeAll(keepingCapacity: true) }
        lineCache[text] = out
        return out
    }

    private static func split(_ text: String) -> [String] {
        var out: [String] = []
        for raw in text.split(separator: "\n") {
            var rest = raw.trimmingCharacters(in: .whitespaces)
            while rest.count > 92 {
                let window = rest.prefix(92)
                let cut = window.range(of: ". ", options: .backwards).map { window.distance(from: window.startIndex, to: $0.upperBound) }
                    ?? window.lastIndex(of: " ").map { window.distance(from: window.startIndex, to: $0) + 1 } ?? 92
                let index = rest.index(rest.startIndex, offsetBy: max(cut, 30))
                out.append(String(rest[..<index]).trimmingCharacters(in: .whitespaces))
                rest = String(rest[index...]).trimmingCharacters(in: .whitespaces)
            }
            if !rest.isEmpty { out.append(rest) }
        }
        return out
    }
}

/// The worker's reply while it is being written: the text so far and a gold caret.
struct DraftText: View {
    let text: String
    let live: Bool
    let palette: AethyrosPalette
    let reduced: Bool
    var body: some View {
        let parsed = (try? AttributedString(markdown: text, options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace))) ?? AttributedString(text)
        TimelineView(.periodic(from: .now, by: 0.5)) { context in
            let on = reduced || !live || Int(context.date.timeIntervalSinceReferenceDate * 2) % 2 == 0
            let caret = Text(" \u{258D}").foregroundStyle(palette.gold.opacity(live && on ? 0.9 : 0))
            Text("\(parsed)\(caret)")
                .font(AethyrosFont.font(15)).lineSpacing(4).textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}

/// The newest line of a thought wipes in from the left.
struct WipeIn: ViewModifier {
    let active: Bool
    @State private var shown = false
    func body(content: Content) -> some View {
        content.mask(alignment: .leading) {
            GeometryReader { geo in
                LinearGradient(stops: [.init(color: .black, location: 0), .init(color: .black, location: 0.82), .init(color: .clear, location: 1)],
                               startPoint: .leading, endPoint: .trailing)
                    .frame(width: (shown || !active) ? geo.size.width * 1.25 : 0)
            }
        }
        .onAppear { if active { withAnimation(.easeOut(duration: 0.6)) { shown = true } } }
    }
}

struct ThinkingGlyph: View {
    let active: Bool
    let color: Color
    let reduced: Bool
    var body: some View {
        TimelineView(.animation(minimumInterval: 1 / 30, paused: !active || reduced)) { context in
            let t = context.date.timeIntervalSinceReferenceDate
            Image(systemName: "sparkle").font(.system(size: 11, weight: .semibold)).foregroundStyle(color)
                .rotationEffect(.degrees(active && !reduced ? t * 90 : 0))
                .scaleEffect(active && !reduced ? 0.85 + 0.15 * sin(t * 4) : 1)
        }
        .frame(width: 14, height: 14)
    }
}

struct Shimmer: ViewModifier {
    let color: Color
    let active: Bool
    func body(content: Content) -> some View {
        if !active { content } else {
            content.overlay {
                // 20 fps, not 30: the sweep is a soft highlight, and every extra frame re-renders the whole text it masks.
                TimelineView(.animation(minimumInterval: 1 / 20)) { context in
                    let t = context.date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: 1.8) / 1.8
                    GeometryReader { geo in
                        LinearGradient(colors: [color.opacity(0), color.opacity(0.9), color.opacity(0)], startPoint: .leading, endPoint: .trailing)
                            .frame(width: geo.size.width * 0.45)
                            .offset(x: -geo.size.width * 0.45 + (geo.size.width * 1.45) * t)
                    }
                }
                // The sweep is a plain gradient over text: one flattened layer instead of a per-frame mask pass.
                .drawingGroup()
                .mask(content)
                .allowsHitTesting(false)
            }
        }
    }
}

extension View {
    func shimmer(_ color: Color, active: Bool) -> some View { modifier(Shimmer(color: color, active: active)) }
}

extension AnyTransition {
    /// Aethyros arriving: from the left, a little small, clearing a blur.
    static func aethyrosArrive(reduced: Bool) -> AnyTransition {
        reduced ? .opacity : .asymmetric(insertion: .modifier(active: Arrive(on: false), identity: Arrive(on: true)), removal: .opacity)
    }
}

private struct Arrive: ViewModifier {
    let on: Bool
    func body(content: Content) -> some View {
        content.opacity(on ? 1 : 0).offset(x: on ? 0 : -26).scaleEffect(on ? 1 : 0.96, anchor: .leading).blur(radius: on ? 0 : 5)
    }
}

// MARK: - Tools

/// Consecutive tool calls. At high verbosity every call is a card (diffs, terminal output); otherwise one line sums
/// them up and opens into the cards.
struct ToolGroup: View {
    let tools: [DuoLive.Tool]
    let expanded: Bool
    /// Whether the turn is still running. A call whose completion never reached the trace stays "running" in the
    /// record; once the turn is over it is drawn as finished, so no sweep or shimmer keeps animating in history.
    var live = true
    let palette: AethyrosPalette
    let reduced: Bool
    /// Answers a call's permission request: its id and once, always or reject.
    var permit: (String, String) -> Void = { _, _ in }
    @State private var open = false

    /// Calls that asked for your permission stay open as cards, so you see what you allowed run and what it printed.
    private var pinned: [DuoLive.Tool] { expanded ? [] : tools.filter { $0.permission != nil } }
    private var rest: [DuoLive.Tool] { expanded ? tools : tools.filter { $0.permission == nil } }

    var body: some View {
        VStack(alignment: .leading, spacing: 7) {
            if !expanded && !rest.isEmpty { summary }
            if expanded || open {
                VStack(alignment: .leading, spacing: 7) {
                    ForEach(rest) { tool in ToolCard(tool: tool, live: live, palette: palette, reduced: reduced, permit: permit).transition(.aethyrosRow(reduced: reduced)) }
                }
                .transition(.aethyrosRow(reduced: reduced))
            }
            ForEach(pinned) { tool in
                ToolCard(tool: tool, live: live, palette: palette, reduced: reduced, permit: permit).transition(.aethyrosRow(reduced: reduced))
            }
        }
        .animation(AethyrosMotion.or(AethyrosMotion.rowIn, reduced: reduced), value: tools.count)
        .animation(AethyrosMotion.or(AethyrosMotion.open, reduced: reduced), value: tools.map(\.allowed))
    }

    private var summary: some View {
        let tools = rest
        let running = live ? tools.last { $0.running } : nil
        return Button { withAnimation(AethyrosMotion.or(open ? AethyrosMotion.close : AethyrosMotion.open, reduced: reduced)) { open.toggle() } } label: {
            HStack(spacing: 8) {
                HStack(spacing: -5) {
                    ForEach(Array(Set(tools.map(\.kind))).sorted().prefix(4), id: \.self) { kind in
                        Image(systemName: ToolCard.symbol(kind)).font(.system(size: 9.5, weight: .semibold)).foregroundStyle(palette.muted)
                            .frame(width: 20, height: 20).background(Circle().fill(palette.chip)).overlay(Circle().strokeBorder(palette.card, lineWidth: 1.5))
                    }
                }
                if let running {
                    Text("\(ToolCard.verb(running)) \(running.target)").font(AethyrosFont.font(12.5)).foregroundStyle(palette.muted).lineLimit(1)
                        .shimmer(palette.ink, active: !reduced)
                } else {
                    Text(Self.sentence(tools)).font(AethyrosFont.font(12.5)).foregroundStyle(palette.muted).lineLimit(1)
                }
                if tools.contains(where: \.failed) {
                    Text("\(tools.filter(\.failed).count) failed").font(AethyrosFont.font(11, .medium)).foregroundStyle(palette.alert)
                }
                Image(systemName: "chevron.right").font(.system(size: 9, weight: .semibold)).foregroundStyle(palette.faint)
                    .rotationEffect(.degrees(open ? 90 : 0))
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }

    static func sentence(_ tools: [DuoLive.Tool]) -> String {
        let count = Dictionary(grouping: tools, by: \.kind).mapValues(\.count)
        func n(_ k: String, _ one: String, _ many: String) -> String? { count[k].map { "\($0 == 1 ? one : "\($0) \(many)")" } }
        let parts = [n("read", "read a file", "files read"), n("edit", "edited a file", "files edited"), n("shell", "ran a command", "commands run"),
                     n("search", "searched the code", "searches"), n("web", "read a page", "pages read"), n("mcp", "used an MCP tool", "MCP tool calls"),
                     n("agent", "ran a subagent", "subagent runs"), n("other", "used a tool", "other tools")].compactMap { $0 }
        return parts.joined(separator: ", ").capitalizedFirst
    }
}

struct ToolCard: View {
    let tool: DuoLive.Tool
    var live = true
    let palette: AethyrosPalette
    let reduced: Bool
    var permit: (String, String) -> Void = { _, _ in }
    @State private var open = false
    @State private var answering: String?

    static let added = Color(hex: 0x2FA36B)
    private var running: Bool { tool.running && live }

    static func symbol(_ kind: String) -> String {
        ["read": "doc.text", "edit": "pencil.line", "shell": "terminal", "search": "magnifyingglass", "web": "globe",
         "mcp": "puzzlepiece.extension", "agent": "person.2"][kind] ?? "wrench.and.screwdriver"
    }
    static func verb(_ tool: DuoLive.Tool, live: Bool = true) -> String {
        let done = !(tool.running && live)
        switch tool.kind {
        case "read": return done ? "Read" : "Reading"
        case "edit": return done ? "Edited" : "Editing"
        case "shell": return done ? "Ran" : "Running"
        case "search": return done ? "Searched" : "Searching"
        case "web": return done ? "Read" : "Opening"
        case "mcp": return done ? "Used" : "Using"
        case "agent": return done ? "Delegated" : "Delegating"
        default: return done ? "Used \(tool.tool)" : "Using \(tool.tool)"
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            switch tool.kind {
            case "edit": diffCard
            case "shell": terminalCard
            default: lineCard
            }
            if tool.asking && live { permissionBar.transition(.aethyrosRow(reduced: reduced)) }
        }
        .animation(AethyrosMotion.or(AethyrosMotion.open, reduced: reduced), value: tool.asking)
    }

    /// The call waits for your permission: allow it once, always, or reject it, right under what it will do.
    private var permissionBar: some View {
        let shape = UnevenRoundedRectangle(bottomLeadingRadius: 12, bottomTrailingRadius: 12, style: .continuous)
        return HStack(spacing: 8) {
            Image(systemName: "lock.shield").font(.system(size: 12, weight: .semibold)).foregroundStyle(palette.amber)
            Text(tool.kind == "shell" ? "Run this command?" : tool.kind == "edit" ? "Make this change?" : "Allow this?")
                .font(AethyrosFont.font(12.5, .semibold))
            Spacer(minLength: 6)
            ForEach([("once", "Allow once"), ("always", "Always allow"), ("reject", "Reject")], id: \.0) { reply, title in
                Button {
                    guard let request = tool.permission, answering == nil else { return }
                    answering = reply
                    permit(request, reply)
                } label: {
                    HStack(spacing: 4) {
                        if answering == reply { ProgressView().controlSize(.mini) }
                        Text(title).font(AethyrosFont.font(12, .medium))
                    }
                    .foregroundStyle(reply == "once" ? palette.goldInk : reply == "reject" ? palette.alert : palette.ink)
                    .padding(.horizontal, 10).frame(height: 25)
                    .background(Capsule().fill(reply == "once" ? palette.gold : reply == "reject" ? palette.alert.opacity(0.12) : palette.chip))
                }
                .buttonStyle(.plain).disabled(answering != nil)
            }
        }
        .padding(.horizontal, 11).padding(.vertical, 8)
        .background(shape.fill(palette.amber.opacity(0.1)))
        .overlay(shape.strokeBorder(palette.amber.opacity(0.4), lineWidth: 1))
        .padding(.top, -1)
    }

    /// How you answered this call's permission request.
    @ViewBuilder private var allowedChip: some View {
        if let allowed = tool.allowed {
            let rejected = allowed == "reject"
            Text(["once": "Allowed once", "always": "Always allowed", "reject": "Rejected", "auto": "Full access"][allowed] ?? allowed)
                .font(AethyrosFont.font(10.5, .semibold)).foregroundStyle(rejected ? palette.alert : palette.signal)
                .padding(.horizontal, 7).frame(height: 18)
                .background(Capsule().fill((rejected ? palette.alert : palette.gold).opacity(0.14)))
        }
    }

    // A read, search, page, MCP call: one line that opens to its output.
    private var lineCard: some View {
        VStack(alignment: .leading, spacing: 6) {
            Button { if !tool.output.isEmpty { withAnimation(AethyrosMotion.or(open ? AethyrosMotion.close : AethyrosMotion.open, reduced: reduced)) { open.toggle() } } } label: {
                HStack(spacing: 8) {
                    Image(systemName: Self.symbol(tool.kind)).font(.system(size: 10.5, weight: .medium)).foregroundStyle(palette.muted)
                        .frame(width: 22, height: 22).background(RoundedRectangle(cornerRadius: 7, style: .continuous).fill(palette.chip))
                    Text(Self.verb(tool, live: live)).font(AethyrosFont.font(12.5, .medium)).foregroundStyle(palette.ink.opacity(0.85))
                    Text(tool.target).font(.system(size: 11.5, design: tool.kind == "read" || tool.kind == "search" ? .monospaced : .default))
                        .foregroundStyle(palette.muted).lineLimit(1).truncationMode(.middle)
                    Spacer(minLength: 4)
                    allowedChip
                    status
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            if open {
                Text(String(tool.output.suffix(900))).font(.system(size: 11, design: .monospaced)).foregroundStyle(palette.muted)
                    .lineLimit(12).textSelection(.enabled)
                    .padding(10).frame(maxWidth: .infinity, alignment: .leading)
                    .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(palette.chip.opacity(0.6)))
                    .transition(.aethyrosRow(reduced: reduced))
            }
        }
        .padding(.horizontal, 8).padding(.vertical, 6)
        .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(palette.card.opacity(0.7)))
        .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(tool.failed ? palette.alert.opacity(0.35) : palette.hairline, lineWidth: 1))
        .overlay { if running { RunSweep(color: palette.signal, reduced: reduced).clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous)) } }
    }

    @ViewBuilder private var status: some View {
        if running {
            PulseDot(color: palette.signal, reduced: reduced)
        } else if tool.failed {
            Image(systemName: "xmark.circle.fill").font(.system(size: 11)).foregroundStyle(palette.alert)
        } else {
            Image(systemName: "checkmark").font(.system(size: 9.5, weight: .bold)).foregroundStyle(palette.faint)
        }
    }

    // An edit: the file, its +/- counts, and the change itself.
    private var diffCard: some View {
        let shape = RoundedRectangle(cornerRadius: 12, style: .continuous)
        let lines = tool.diff.split(separator: "\n", omittingEmptySubsequences: false).map(String.init)
            .filter { !$0.hasPrefix("---") && !$0.hasPrefix("+++") }
        let limit = open ? 240 : 12
        let url = URL(fileURLWithPath: tool.path)
        return VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 8) {
                Image(systemName: "pencil.line").font(.system(size: 11, weight: .medium)).foregroundStyle(palette.muted)
                Text(url.lastPathComponent.isEmpty ? tool.title : url.lastPathComponent).font(AethyrosFont.font(13, .semibold)).lineLimit(1)
                Text(url.deletingLastPathComponent().path).font(.system(size: 11, design: .monospaced)).foregroundStyle(palette.faint)
                    .lineLimit(1).truncationMode(.head)
                Spacer(minLength: 4)
                allowedChip
                if tool.asking && live {
                    Text("Waiting for you").font(AethyrosFont.font(11.5)).foregroundStyle(palette.amber)
                } else if running {
                    Text("Editing").font(AethyrosFont.font(11.5)).foregroundStyle(palette.muted).shimmer(palette.ink, active: !reduced)
                } else {
                    Text("+\(tool.added)").font(.system(size: 11.5, weight: .semibold, design: .monospaced)).foregroundStyle(Self.added)
                    Text("−\(tool.removed)").font(.system(size: 11.5, weight: .semibold, design: .monospaced)).foregroundStyle(palette.alert)
                    if tool.failed { Image(systemName: "xmark.circle.fill").font(.system(size: 11)).foregroundStyle(palette.alert) }
                }
            }
            .padding(.horizontal, 11).frame(height: 34)
            if !lines.isEmpty {
                Rectangle().fill(palette.hairline).frame(height: 1)
                VStack(alignment: .leading, spacing: 0) {
                    ForEach(Array(lines.prefix(limit).enumerated()), id: \.offset) { _, line in diffLine(line) }
                }
                .padding(.vertical, 4)
                if lines.count > 12 {
                    Button(open ? "Show less" : "Show all \(lines.count) lines") {
                        withAnimation(AethyrosMotion.or(open ? AethyrosMotion.close : AethyrosMotion.open, reduced: reduced)) { open.toggle() }
                    }
                    .buttonStyle(.plain).font(AethyrosFont.font(11.5, .medium)).foregroundStyle(palette.muted)
                    .padding(.horizontal, 11).padding(.bottom, 8)
                }
            } else if tool.failed && !tool.output.isEmpty {
                Text(String(tool.output.suffix(300))).font(.system(size: 11, design: .monospaced)).foregroundStyle(palette.alert)
                    .padding(.horizontal, 11).padding(.bottom, 9).lineLimit(4)
            }
        }
        .background(shape.fill(palette.card.opacity(0.85)))
        .overlay(shape.strokeBorder(tool.failed ? palette.alert.opacity(0.35) : palette.hairline, lineWidth: 1))
        .overlay { if running { RunSweep(color: palette.signal, reduced: reduced).clipShape(shape) } }
        .clipShape(shape)
    }

    private func diffLine(_ line: String) -> some View {
        let sign = line.first
        let color: Color = sign == "+" ? Self.added : sign == "-" ? palette.alert : palette.faint
        let fill: Color = sign == "+" ? Self.added.opacity(0.1) : sign == "-" ? palette.alert.opacity(0.09) : .clear
        let hunk = line.hasPrefix("@@")
        return HStack(spacing: 0) {
            Text(hunk ? " " : sign.map(String.init) ?? " ").foregroundStyle(color).frame(width: 16)
            Text(hunk ? line : String(line.dropFirst())).foregroundStyle(hunk ? palette.faint : palette.ink.opacity(sign == " " ? 0.6 : 0.9))
                .lineLimit(1).truncationMode(.tail)
            Spacer(minLength: 0)
        }
        .font(.system(size: 11.5, design: .monospaced))
        .padding(.horizontal, 6).frame(height: 18)
        .background(fill)
    }

    // A command: the prompt, the output's tail and how it exited.
    private var terminalCard: some View {
        let shape = RoundedRectangle(cornerRadius: 12, style: .continuous)
        let tail = tool.output.split(separator: "\n", omittingEmptySubsequences: false).suffix(open ? 60 : 8).joined(separator: "\n")
        return VStack(alignment: .leading, spacing: 7) {
            HStack(alignment: .top, spacing: 7) {
                Text("$").foregroundStyle(Color(hex: 0xD4B26A))
                Text(tool.target).foregroundStyle(.white.opacity(0.92)).lineLimit(open || tool.asking ? 8 : 2).textSelection(.enabled)
                Spacer(minLength: 4)
                allowedChip
                if tool.asking && live {
                    Text("waiting for you").font(.system(size: 10.5, weight: .semibold, design: .monospaced)).foregroundStyle(palette.amber)
                } else if running {
                    PulseDot(color: Color(hex: 0xD4B26A), reduced: reduced)
                } else if let exit = tool.exit {
                    Text(exit == 0 ? "exit 0" : "exit \(exit)").font(.system(size: 10.5, weight: .semibold, design: .monospaced))
                        .foregroundStyle(exit == 0 ? Self.added : palette.alert)
                        .padding(.horizontal, 6).frame(height: 17)
                        .background(Capsule().fill((exit == 0 ? Self.added : palette.alert).opacity(0.18)))
                }
            }
            .font(.system(size: 12, weight: .medium, design: .monospaced))
            if !tail.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                Text(tail).font(.system(size: 11, design: .monospaced)).foregroundStyle(.white.opacity(0.62))
                    .lineSpacing(1.5).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
            }
            if running && !(tool.asking && live) { Cursor(reduced: reduced) }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(shape.fill(Color(hex: 0x17181C)))
        .overlay(shape.strokeBorder(tool.failed ? palette.alert.opacity(0.5) : .white.opacity(0.06), lineWidth: 1))
        .contentShape(shape)
        .onTapGesture { withAnimation(AethyrosMotion.or(open ? AethyrosMotion.close : AethyrosMotion.open, reduced: reduced)) { open.toggle() } }
    }
}

/// A light sweep across something still running.
struct RunSweep: View {
    let color: Color
    let reduced: Bool
    var body: some View {
        if reduced { color.opacity(0.05) } else {
            // 20 fps: a soft sweep on a card whose contents barely change, so halving the frames halves the GPU work
            // without a visible difference on a slow (or software-rendered) display.
            TimelineView(.animation(minimumInterval: 1 / 20)) { context in
                let t = context.date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: 1.6) / 1.6
                GeometryReader { geo in
                    LinearGradient(colors: [color.opacity(0), color.opacity(0.13), color.opacity(0)], startPoint: .leading, endPoint: .trailing)
                        .frame(width: geo.size.width * 0.4)
                        .offset(x: -geo.size.width * 0.4 + geo.size.width * 1.4 * t)
                }
            }
            .drawingGroup()
            .allowsHitTesting(false)
        }
    }
}

struct Cursor: View {
    let reduced: Bool
    var body: some View {
        TimelineView(.periodic(from: .now, by: 0.5)) { context in
            let on = reduced || Int(context.date.timeIntervalSinceReferenceDate * 2) % 2 == 0
            Rectangle().fill(Color(hex: 0xD4B26A)).frame(width: 7, height: 13).opacity(on ? 0.85 : 0)
        }
    }
}

// MARK: - The Aethyros panel

/// The right panel for an Aethyros turn: Aethyros itself, at work in the background. What it is investigating right now
/// (with its thinking written live), where it stepped in, what it kept to itself, what it learned, and the session's
/// facts as it sees them.
/// The previous message of the chat, still being learned from while this one runs.
struct BesideLearning: Equatable {
    var message: String
    var learning: MemoryLearning?
    var active: Bool
}

struct AethyrosPanel: View {
    let live: DuoLive
    let running: Bool
    let brain: String
    var beside: BesideLearning? = nil
    let palette: AethyrosPalette
    let reduced: Bool
    @State private var openHeld = false
    @State private var openConsult: Int?

    private var p: AethyrosPalette { palette }
    /// Memories recalled during this turn, in the order they were found.
    private var recalled: [MemoryCard] {
        var seen = Set<Int>()
        return live.recalls.keys.sorted().flatMap { live.recalls[$0]!.found }.filter { seen.insert($0).inserted }.compactMap { live.memories[$0] }
    }
    private var handedIDs: Set<Int> { Set(live.recalls.values.flatMap(\.handed)) }
    /// Aethyros is still at work on this turn: while the worker runs, and afterwards while it learns from the session.
    private var working: Bool { running || live.learningActive }
    /// Checks still running; none once the turn and its learning are over (one cut off with it counts as finished).
    private var active: [DuoLive.Consult] { working ? live.active : [] }
    private var finished: [DuoLive.Consult] { working ? live.finished : live.order.compactMap { live.consults[$0] } }
    private var state: (String, String) {
        if live.direct { return ("Direct", "Not running in this chat: the worker answers alone, with no review, memory or learning.") }
        if live.learningActive {
            let lesson = active.first { $0.lens == "learn" }
            return ("Learning", lesson == nil ? "Finishing what it looked into, then saving what this session taught."
                                              : "Reading the finished session to keep what is worth remembering.")
        }
        if !active.isEmpty {
            let n = active.count
            let queue = live.waiting > 0 ? " · \(live.waiting) waiting for a slot" : ""
            return ("Investigating", (n == 1 ? DuoLive.lens(active[0].lens) + ": " + active[0].reason : "\(n) things at once, in the background") + queue)
        }
        if running { return ("Watching", "Following the worker's session. It steps in only with something solid.") }
        if live.consults.isEmpty && live.items.isEmpty { return ("Idle", "Nothing to watch yet.") }
        return ("Done", live.stepped.isEmpty ? "Stayed in the background this turn." : "Stepped in \(live.stepped.count) time\(live.stepped.count == 1 ? "" : "s") this turn.")
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            header
            if let beside, !live.direct { parallel(beside).transition(.aethyrosRow(reduced: reduced)) }
            if let plan = live.plan {
                section("The worker's plan", "\(plan.done)/\(plan.items.count)") {
                    PlanCard(plan: plan, live: running, reviews: live.planReviews, revised: live.planRevised, compact: true,
                             palette: p, reduced: reduced)
                }
            }
            if !active.isEmpty {
                section("Now", nil) {
                    ForEach(active) { consult in consultCard(consult, live: true).transition(.aethyrosRow(reduced: reduced)) }
                }
            }
            if !live.direct {
            section("Stepped in", live.stepped.isEmpty ? nil : "\(live.stepped.count)") {
                if live.stepped.isEmpty {
                    empty(running ? "Nothing yet. When Aethyros reaches the worker, it shows here and in the chat." : "It didn't need to.")
                }
                ForEach(Array(live.stepped.enumerated()), id: \.offset) { _, step in
                    HStack(alignment: .top, spacing: 8) {
                        Image(systemName: DuoLive.lensSymbol(step.lens)).font(.system(size: 10.5)).foregroundStyle(p.signal).frame(width: 16).padding(.top, 2)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(DuoLive.lens(step.lens)).font(AethyrosFont.font(11.5, .medium)).foregroundStyle(p.faint)
                            Text(step.message.isEmpty ? step.reason : step.message).font(AethyrosFont.font(12.5)).lineLimit(3)
                        }
                    }
                }
            }
            }
            if !live.triaged.isEmpty {
                section("Minor, not investigated", "\(live.triaged.count)") {
                    ForEach(live.triaged.suffix(3)) { item in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(item.finding).font(.system(size: 11.5, design: .monospaced)).foregroundStyle(p.muted).lineLimit(2).truncationMode(.middle)
                            Text(item.reason.capitalizedFirst + ".").font(AethyrosFont.font(11.5)).foregroundStyle(p.faint)
                        }
                    }
                }
            }
            if !live.held.isEmpty {
                section("Kept to itself", "\(live.held.count)") {
                    ForEach(live.held.suffix(openHeld ? 50 : 3)) { item in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(DuoLive.lens(item.lens)).font(AethyrosFont.font(11.5, .medium)).foregroundStyle(p.faint)
                            if !item.finding.isEmpty { Text(item.finding).font(AethyrosFont.font(12.5)).foregroundStyle(p.muted).lineLimit(3) }
                            Text(item.reason.capitalizedFirst + ".").font(AethyrosFont.font(11.5)).foregroundStyle(p.faint)
                        }
                    }
                    if live.held.count > 3 {
                        Button(openHeld ? "Show fewer" : "Show all \(live.held.count)") { withAnimation(AethyrosMotion.slide) { openHeld.toggle() } }
                            .buttonStyle(.plain).font(AethyrosFont.font(11.5, .medium)).foregroundStyle(p.muted)
                    }
                }
            }
            if !recalled.isEmpty {
                section("From memory", "\(recalled.count)") {
                    ForEach(recalled) { memory in
                        HStack(alignment: .top, spacing: 8) {
                            Image(systemName: memory.symbol).font(.system(size: 10.5)).foregroundStyle(p.signal).frame(width: 16).padding(.top, 2)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(memory.title).font(AethyrosFont.font(12.5, .medium)).lineLimit(2)
                                Text([memory.kindLabel, memory.learnedText, handedIDs.contains(memory.id) ? "handed to the worker" : nil]
                                        .compactMap { $0 }.joined(separator: " · "))
                                    .font(AethyrosFont.font(11)).foregroundStyle(p.faint)
                            }
                        }
                    }
                }
            }
            if let lessons = live.learning?.lessons, !lessons.isEmpty {
                section("Remembered for later", "\(lessons.count)") {
                    ForEach(lessons) { item in
                        HStack(alignment: .top, spacing: 8) {
                            Image(systemName: MemoryCard.symbol(item.kind)).font(.system(size: 10.5)).foregroundStyle(p.signal).frame(width: 16).padding(.top, 2)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(item.title).font(AethyrosFont.font(12.5, .medium)).lineLimit(3)
                                Text(MemoryCard.label(item.kind) + (item.updated ? " · updated" : "")).font(AethyrosFont.font(11)).foregroundStyle(p.faint)
                            }
                        }
                    }
                }
            }
            if !live.learned.isEmpty {
                section("Learned", "\(live.learned.count)") {
                    ForEach(live.learned) { item in
                        VStack(alignment: .leading, spacing: 3) {
                            Text(item.cause).font(AethyrosFont.font(12.5, .medium)).lineLimit(3)
                            if !item.fix.isEmpty {
                                HStack(alignment: .top, spacing: 5) {
                                    Image(systemName: "arrow.turn.down.right").font(.system(size: 9.5)).foregroundStyle(p.signal).padding(.top, 2)
                                    Text(item.fix).font(AethyrosFont.font(12)).foregroundStyle(p.muted).lineLimit(3)
                                }
                            }
                            Text(item.by == "worker" ? "The worker fixed it; Aethyros kept the lesson" : "Found by Aethyros")
                                .font(AethyrosFont.font(11)).foregroundStyle(p.faint)
                        }
                    }
                }
            }
            if !finished.isEmpty {
                section("Checks", "\(finished.count)") {
                    ForEach(finished.reversed()) { consult in consultCard(consult, live: false) }
                }
            }
        }
        .animation(AethyrosMotion.or(AethyrosMotion.rowIn, reduced: reduced), value: live.seq)
    }

    /// Two Aethyros at once: one supervises this message, another still learns from the previous one.
    private func parallel(_ beside: BesideLearning) -> some View {
        let shape = RoundedRectangle(cornerRadius: 14, style: .continuous)
        let saved = beside.learning?.saved.count ?? 0
        return VStack(alignment: .leading, spacing: 9) {
            Text("IN PARALLEL").font(AethyrosFont.font(10, .semibold)).tracking(1.2).foregroundStyle(p.faint)
            lane(symbol: "eye", title: "Supervising this message", detail: running ? state.1 : "Done", busy: running)
            lane(symbol: "books.vertical", title: "Learning from “\(beside.message.prefix(60))”",
                 detail: beside.active ? (saved == 0 ? "Reading the finished session" : "\(saved) saved so far")
                                       : (saved == 0 ? "Nothing new to keep" : "\(saved) lesson\(saved == 1 ? "" : "s") kept, offered to this message"),
                 busy: beside.active)
        }
        .padding(12)
        .background(shape.fill(p.gold.opacity(p.dark ? 0.06 : 0.05)))
        .overlay(shape.strokeBorder(p.gold.opacity(0.22), lineWidth: 1))
    }

    private func lane(symbol: String, title: String, detail: String, busy: Bool) -> some View {
        HStack(alignment: .top, spacing: 9) {
            ZStack {
                Circle().fill(p.chip)
                Image(systemName: symbol).font(.system(size: 10, weight: .semibold)).foregroundStyle(busy ? p.gold : p.faint)
                if busy { Spinner(color: p.gold, active: !reduced).padding(-2) }
            }
            .frame(width: 24, height: 24)
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(AethyrosFont.font(12.5, .medium)).lineLimit(2)
                Text(detail).font(AethyrosFont.font(11.5)).foregroundStyle(p.muted).lineLimit(2)
            }
        }
    }

    private var header: some View {
        HStack(spacing: 12) {
            AethyrosOrb(mode: live.direct ? .resting : !active.isEmpty || live.learningActive ? .investigating : running ? .watching : .resting,
                      palette: p, reduced: reduced)
                .frame(width: 46, height: 46)
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Text("Aethyros").font(AethyrosFont.font(16, .semibold))
                    Text(state.0).font(AethyrosFont.font(11, .semibold))
                        .foregroundStyle(active.isEmpty && !live.learningActive ? p.muted : p.limeInk)
                        .padding(.horizontal, 7).frame(height: 18)
                        .background(Capsule().fill(active.isEmpty && !live.learningActive ? p.chip : p.lime))
                        .contentTransition(.opacity)
                }
                Text(state.1).font(AethyrosFont.font(12)).foregroundStyle(p.muted).lineLimit(2).fixedSize(horizontal: false, vertical: true)
                Text(brain).font(AethyrosFont.font(11)).foregroundStyle(p.faint).lineLimit(1)
            }
        }
        .padding(14)
        .background(RoundedRectangle(cornerRadius: 20, style: .continuous).fill(p.card.opacity(0.75)))
    }

    private func consultCard(_ consult: DuoLive.Consult, live running: Bool) -> some View {
        let shape = RoundedRectangle(cornerRadius: 16, style: .continuous)
        let opened = running || openConsult == consult.id
        return VStack(alignment: .leading, spacing: 8) {
            Button { if !running { withAnimation(AethyrosMotion.or(AethyrosMotion.slide, reduced: reduced)) { openConsult = opened ? nil : consult.id } } } label: {
                HStack(spacing: 7) {
                    Image(systemName: DuoLive.lensSymbol(consult.lens)).font(.system(size: 11, weight: .medium))
                        .foregroundStyle(running ? p.limeInk : p.muted)
                        .frame(width: 22, height: 22).background(Circle().fill(running ? p.lime : p.chip))
                    Text(DuoLive.lens(consult.lens)).font(AethyrosFont.font(13, .semibold))
                    if consult.background { Text("background").font(AethyrosFont.font(10.5)).foregroundStyle(p.faint) }
                    if consult.priority == "high" || consult.priority == "low" {
                        Text(consult.priority == "high" ? "high priority" : "low priority").font(AethyrosFont.font(10, .semibold))
                            .foregroundStyle(consult.priority == "high" ? p.signal : p.faint)
                            .padding(.horizontal, 5).frame(height: 15)
                            .background(Capsule().fill(consult.priority == "high" ? p.signal.opacity(0.12) : p.chip))
                    }
                    Spacer(minLength: 4)
                    if running, let start = consult.started {
                        TimelineView(.periodic(from: .now, by: 1)) { context in
                            let limit = consult.allowed.map { " / " + Self.clock($0) } ?? ""
                            Text(Self.clock(context.date.timeIntervalSince(start)) + (consult.timeboxed ? " · wrapping up" : limit))
                                .font(.system(size: 11, weight: .medium, design: .monospaced)).foregroundStyle(consult.timeboxed ? p.signal : p.muted)
                        }
                    } else {
                        Text(outcome(consult.outcome)).font(AethyrosFont.font(11, .medium)).foregroundStyle(p.faint)
                    }
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            Text(consult.reason.capitalizedFirst).font(AethyrosFont.font(12)).foregroundStyle(p.muted).lineLimit(opened ? 4 : 1)
            if opened {
                if !consult.thought.text.isEmpty {
                    ThinkingCard(thought: consult.thought, live: running, rows: 3, palette: p, tint: p.signal, reduced: reduced)
                } else if running {
                    WorkingLine(text: "Reading the session", palette: p, reduced: reduced)
                }
                if !consult.tools.isEmpty {
                    VStack(alignment: .leading, spacing: 3) {
                        ForEach(Array(consult.tools.suffix(4).enumerated()), id: \.offset) { _, tool in
                            HStack(spacing: 5) {
                                Image(systemName: "arrow.right").font(.system(size: 8.5, weight: .semibold)).foregroundStyle(p.faint)
                                Text(tool).font(.system(size: 11, design: .monospaced)).foregroundStyle(p.muted).lineLimit(1).truncationMode(.middle)
                            }
                        }
                    }
                }
                if !running && !consult.finding.isEmpty {
                    Text(consult.finding).font(AethyrosFont.font(12.5)).lineLimit(5).fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .padding(12)
        .background(shape.fill(running ? p.lime.opacity(0.08) : p.card.opacity(0.6)))
        .overlay(shape.strokeBorder(running ? p.signal.opacity(0.35) : p.hairline, lineWidth: 1))
        .overlay { if running { RunSweep(color: p.signal, reduced: reduced).clipShape(shape) } }
    }

    private func section<Content: View>(_ title: String, _ count: String?, @ViewBuilder _ content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack(spacing: 6) {
                Text(title).font(AethyrosFont.font(12.5, .semibold))
                if let count { Text(count).font(AethyrosFont.font(11, .medium)).foregroundStyle(p.faint) }
            }
            content()
        }
    }

    private func empty(_ text: String) -> some View {
        Text(text).font(AethyrosFont.font(12)).foregroundStyle(p.faint).fixedSize(horizontal: false, vertical: true)
    }

    private func outcome(_ value: String?) -> String {
        ["none": "nothing needed", "note": "noted", "instruct": "directive", "pause": "paused", "stop": "stopped", "release": "released",
         "block": "held back", "ask_user": "asked you", "invalid": "invalid", "unavailable": "no reply",
         "cancelled": "ended with the turn", "timeboxed": "time's up", "": "ended with the turn"][value ?? ""] ?? (value ?? "")
    }

    static func clock(_ seconds: TimeInterval) -> String {
        let s = max(0, Int(seconds))
        return s >= 60 ? String(format: "%d:%02d", s / 60, s % 60) : "\(s) s"
    }
}

/// Aethyros as a living thing: a lime core that breathes; while it investigates, two arcs orbit it.
struct AethyrosOrb: View {
    enum Mode { case investigating, watching, resting }
    let mode: Mode
    let palette: AethyrosPalette
    let reduced: Bool

    var body: some View {
        TimelineView(.animation(minimumInterval: 1 / 30, paused: reduced || mode == .resting)) { context in
            let t = reduced ? 0 : context.date.timeIntervalSinceReferenceDate
            let busy = mode == .investigating
            ZStack {
                Circle().fill(palette.lime.opacity(mode == .resting ? 0.12 : 0.18)).scaleEffect(mode == .resting ? 0.8 : 0.85 + 0.12 * sin(t * (busy ? 3 : 1.4)))
                Circle().strokeBorder(palette.signal.opacity(mode == .resting ? 0.25 : 0.45), lineWidth: 1).scaleEffect(0.62)
                if busy {
                    Circle().trim(from: 0, to: 0.28).stroke(palette.signal, style: StrokeStyle(lineWidth: 2, lineCap: .round))
                        .rotationEffect(.radians(t * 2.4)).padding(3)
                    Circle().trim(from: 0, to: 0.18).stroke(palette.signal.opacity(0.6), style: StrokeStyle(lineWidth: 1.5, lineCap: .round))
                        .rotationEffect(.radians(-t * 1.7 + 2)).padding(8)
                }
                AethyrosMark(size: 20, ink: palette.ink, core: mode == .resting ? palette.faint : palette.lime)
            }
        }
    }
}

/// How full the worker's context is: the tokens the latest model call read and wrote, against the model's
/// window, and the share at which Aethyros compacts the chat before the next message.
struct ContextUse: Equatable {
    var used: Int
    var limit: Int?
    var compactAt: Double = 0.8
    var share: Double? { limit.map { $0 > 0 ? min(1, Double(used) / Double($0)) : 0 } }

    static func tokens(_ n: Int) -> String {
        n >= 1_000_000 ? String(format: "%.1fM", Double(n) / 1_000_000)
            : n >= 10_000 ? "\(n / 1000)k" : n >= 1000 ? String(format: "%.1fk", Double(n) / 1000) : "\(n)"
    }
}
