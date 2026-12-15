import SwiftUI

// The Activity feed (ADR 0027): a live event log of what ran in the open chat's last worker turn, read from the same
// `duo.*` trace the chat and Aethyros panel read, so it is the record and never a mock. Four kinds of event, each drawn
// as a compact, expandable card in the app's own glass styling:
//
//   Progress checks — Aethyros noticing the worker is quiet: how long, how many tool calls, at what priority.
//   Ripple effects — files the worker changed, and the background work Aethyros ran from them.
//   Agent events   — subagents spawned, finished or failed.
//   Execution      — tool calls, decisions Aethyros made, errors and warnings.

struct ActivityEvent: Identifiable, Equatable {
    enum Kind: String { case progress, ripple, agent, execution }
    enum State: String { case live, done, failed, waiting, skipped }

    let id: String
    let kind: Kind
    let title: String
    let detail: String
    struct Chip: Equatable { var text: String; var style: String }   // style: plain | accent | quiet
    var chips: [Chip] = []
    var state: State = .done
    var at: Date?
    /// The subagent this event belongs to, so its card opens that session.
    var delegate: String?

    var symbol: String {
        switch kind {
        case .progress: return "gauge.with.needle"
        case .ripple: return "arrow.triangle.branch"
        case .agent: return "person.2"
        case .execution: return "terminal"
        }
    }

    var glyph: (String, String) {
        switch (kind, state) {
        case (.progress, _): return ("◷", "Progress check")
        case (.ripple, _): return ("✣", "Ripple effects")
        case (.agent, .live): return ("◇", "Subagent running")
        case (.agent, .failed): return ("!", "Subagent failed")
        case (.agent, _): return ("✓", "Subagent finished")
        case (.execution, .failed): return ("!", "Execution error")
        case (.execution, _): return ("▸", "Execution")
        }
    }

    /// Built from the turn's live trace. Newest first when shown; here in trace order.
    static func from(_ live: DuoLive) -> [ActivityEvent] {
        var out: [ActivityEvent] = []

        // Progress checks: Aethyros's own metacognition consults (ADR 0024), plus a stuck/loop check.
        for id in live.order {
            guard let consult = live.consults[id], ["progress", "stuck"].contains(consult.lens) else { continue }
            var chips: [Chip] = []
            if !consult.priority.isEmpty { chips.append(Chip(text: consult.priority == "high" ? "high priority" : "low priority", style: "accent")) }
            if consult.background { chips.append(Chip(text: "background", style: "quiet")) }
            let reason = consult.reason.isEmpty ? DuoLive.lens(consult.lens) : consult.reason
            out.append(ActivityEvent(id: "consult-\(id)", kind: .progress,
                                     title: consult.lens == "stuck" ? "Loop check" : "Progress check",
                                     detail: reason,
                                     chips: chips,
                                     state: consult.running ? .live : (consult.outcome == "none" ? .skipped : .done),
                                     at: consult.started))
        }

        // Ripple effects: files the worker edited, one card each, with the background work Aethyros ran.
        for path in live.files {
            guard let stat = live.fileStats[path] else { continue }
            let background = live.stepped.contains { $0.handed }
            var chips: [Chip] = [Chip(text: "\(stat.edits) edit\(stat.edits == 1 ? "" : "s")", style: "plain")]
            if stat.added > 0 { chips.append(Chip(text: "+\(stat.added)", style: "accent")) }
            if stat.removed > 0 { chips.append(Chip(text: "−\(stat.removed)", style: "quiet")) }
            if background { chips.append(Chip(text: "background", style: "quiet")) }
            out.append(ActivityEvent(id: "file-\(path)", kind: .ripple,
                                     title: (path as NSString).lastPathComponent,
                                     detail: path, chips: chips, state: .done))
        }

        // Agent events: one per subagent, from the trace's own status.
        for delegate in live.delegates {
            let state: State = delegate.status == "running" ? .live : delegate.status == "error" ? .failed : .done
            out.append(ActivityEvent(id: "agent-\(delegate.id)", kind: .agent,
                                     title: "\(delegate.role.replacingOccurrences(of: "-", with: " ").capitalized) \(state == .live ? "running" : state == .failed ? "failed" : "finished")",
                                     detail: delegate.title,
                                     chips: [Chip(text: "subagent", style: "quiet")], state: state, at: delegate.started,
                                     delegate: delegate.id))
        }

        // Execution events: tool calls that mattered (shell, edits, web, MCP), Aethyros's decisions, and failures.
        for id in live.tools.keys.sorted() {
            guard let tool = live.tools[id], tool.kind != "read", tool.kind != "search" else { continue }
            let failed = tool.failed
            out.append(ActivityEvent(id: "tool-\(id)", kind: .execution,
                                     title: failed ? "\(tool.tool) failed" : tool.tool.isEmpty ? "Tool call" : tool.tool,
                                     detail: tool.target,
                                     chips: [Chip(text: tool.kind, style: "quiet")],
                                     state: failed ? .failed : tool.running ? .live : .done,
                                     at: tool.ended ?? tool.started))
        }
        for (index, step) in live.stepped.enumerated() {
            out.append(ActivityEvent(id: "step-\(index)", kind: .execution,
                                     title: step.action == "instruct" ? "Aethyros stepped in" : step.action == "block" ? "Aethyros held the answer" : "Aethyros noted",
                                     detail: step.message.isEmpty ? step.reason : step.message,
                                     chips: [Chip(text: DuoLive.lens(step.lens), style: "accent")], state: .done, at: step.at))
        }
        for (seq, failure) in live.failures.sorted(by: { $0.key < $1.key }) {
            out.append(ActivityEvent(id: "fail-\(seq)", kind: .execution,
                                     title: "\(failure.who.capitalized) call failed",
                                     detail: failure.title.isEmpty ? failure.message : failure.title,
                                     chips: [Chip(text: failure.kind.replacingOccurrences(of: "_", with: " "), style: "accent")],
                                     state: failure.retrying ? .waiting : .failed, at: failure.at))
        }
        for (seq, retry) in live.retries.sorted(by: { $0.key < $1.key }) {
            out.append(ActivityEvent(id: "retry-\(seq)", kind: .execution,
                                     title: "Retrying the worker's call", detail: retry.message,
                                     chips: [Chip(text: "attempt \(retry.attempt)", style: "quiet")], state: .waiting))
        }

        // Newest first: events with a time by that, the rest in trace order after them.
        return out.sorted { left, right in
            switch (left.at, right.at) {
            case let (l?, r?): return l > r
            case (nil, _?): return false
            case (_?, nil): return true
            default: return left.id > right.id
            }
        }
    }
}

/// The Activity tab: the feed, with a filter, and a composer that asks Aethyros about the selected event.
struct AethyrosActivityFeed: View {
    let live: DuoLive
    let running: Bool
    let palette: AethyrosPalette
    let reduced: Bool
    let ask: (String) -> Void
    let openDelegate: (String) -> Void
    @State private var filter: ActivityEvent.Kind?
    @State private var expanded: Set<String> = []

    private var p: AethyrosPalette { palette }
    private var events: [ActivityEvent] { ActivityEvent.from(live) }
    private var shown: [ActivityEvent] { filter.map { kind in events.filter { $0.kind == kind } } ?? events }
    private var counts: [ActivityEvent.Kind: Int] { Dictionary(grouping: events, by: \.kind).mapValues(\.count) }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            filters
            if shown.isEmpty {
                VStack(alignment: .leading, spacing: 8) {
                    Text(live.items.isEmpty ? "Nothing has run in this chat yet." : "Nothing in this category yet.")
                        .font(AethyrosFont.font(12.5)).foregroundStyle(p.muted)
                    Text("Progress checks, ripple effects, agent and execution events appear here as the turn's trace grows.")
                        .font(AethyrosFont.font(11.5)).foregroundStyle(p.faint).fixedSize(horizontal: false, vertical: true)
                }
                .padding(.top, 6)
                Spacer(minLength: 0)
            } else {
                ScrollView {
                    LazyVStack(spacing: 8) {
                        ForEach(shown) { event in card(event) }
                    }
                    .padding(.vertical, 2)
                }
                .scrollIndicators(.never)
            }
        }
    }

    private var filters: some View {
        ScrollView(.horizontal) {
            HStack(spacing: 6) {
                chip("All", events.count, active: filter == nil) { filter = nil }
                ForEach([ActivityEvent.Kind.progress, .ripple, .agent, .execution], id: \.self) { kind in
                    chip(label(kind), counts[kind] ?? 0, active: filter == kind) { filter = filter == kind ? nil : kind }
                }
            }
        }
        .scrollIndicators(.never)
    }

    private func chip(_ title: String, _ count: Int, active: Bool, action: @escaping () -> Void) -> some View {
        Button(action: { withAnimation(AethyrosMotion.hover) { action() } }) {
            HStack(spacing: 5) {
                Text(title).font(AethyrosFont.font(11, .medium))
                Text("\(count)").font(AethyrosFont.font(10, .semibold)).opacity(0.75).monospacedDigit()
            }
            .foregroundStyle(active ? p.goldInk : p.muted)
            .padding(.horizontal, 10).frame(height: 24)
            .background(Capsule().fill(active ? p.gold : p.chip.opacity(0.7)))
            .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(active ? .isSelected : [])
    }

    private func label(_ kind: ActivityEvent.Kind) -> String {
        switch kind {
        case .progress: return "Progress"
        case .ripple: return "Ripples"
        case .agent: return "Agents"
        case .execution: return "Execution"
        }
    }

    private func card(_ event: ActivityEvent) -> some View {
        let open = expanded.contains(event.id)
        let tint: Color = event.state == .failed ? p.alert : event.state == .live ? p.gold : event.kind == .progress ? p.amber : p.muted
        return VStack(alignment: .leading, spacing: 0) {
            Button {
                withAnimation(AethyrosMotion.or(AethyrosMotion.slide, reduced: reduced)) {
                    if open { expanded.remove(event.id) } else { expanded.insert(event.id) }
                }
            } label: {
                VStack(alignment: .leading, spacing: 6) {
                    HStack(spacing: 7) {
                        Text(event.glyph.0).font(.system(size: 11, weight: .semibold)).foregroundStyle(tint)
                            .frame(width: 16)
                        Text(event.glyph.1).font(AethyrosFont.font(11.5, .semibold)).foregroundStyle(p.ink.opacity(0.85)).lineLimit(1)
                        Spacer(minLength: 4)
                        if event.state == .live {
                            PulseDot(color: p.gold, reduced: reduced)
                        } else if let at = event.at {
                            Text(at.formatted(.relative(presentation: .numeric)))
                                .font(AethyrosFont.font(10)).foregroundStyle(p.faint).lineLimit(1)
                        }
                    }
                    HStack(spacing: 6) {
                        Text(event.detail.isEmpty ? event.title : event.detail)
                            .font(AethyrosFont.font(11.5)).foregroundStyle(p.muted)
                            .lineLimit(open ? nil : 1).truncationMode(.middle)
                        Spacer(minLength: 0)
                        Image(systemName: "chevron.right").font(.system(size: 8, weight: .bold)).foregroundStyle(p.faint)
                            .rotationEffect(.degrees(open ? 90 : 0))
                    }
                    if !event.chips.isEmpty {
                        HStack(spacing: 5) {
                            ForEach(Array(event.chips.enumerated()), id: \.offset) { _, chip in
                                Text(chip.text).font(AethyrosFont.font(9.5, .medium))
                                    .foregroundStyle(chip.style == "accent" ? p.signal : chip.style == "quiet" ? p.faint : p.muted)
                                    .padding(.horizontal, 6).frame(height: 16)
                                    .background(Capsule().fill(chip.style == "accent" ? p.signal.opacity(0.12) : p.chip.opacity(0.6)))
                            }
                        }
                    }
                }
                .padding(10).contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            if open {
                HStack(spacing: 10) {
                    if let delegate = event.delegate {
                        Button("Open session") { openDelegate(delegate) }
                            .buttonStyle(.plain).font(AethyrosFont.font(11, .medium)).foregroundStyle(p.signal)
                    }
                    Button("Ask Aethyros") { ask("About this activity event — \(event.glyph.1): \(event.detail.prefix(240)). What does it mean for the current turn?") }
                        .buttonStyle(.plain).font(AethyrosFont.font(11, .medium)).foregroundStyle(p.signal)
                    Spacer(minLength: 0)
                }
                .padding(.horizontal, 10).padding(.bottom, 10)
                .transition(.opacity)
            }
        }
        .background(RoundedRectangle(cornerRadius: 12, style: .continuous)
            .fill(event.state == .live ? p.card.opacity(p.dark ? 0.75 : 0.95) : p.card.opacity(p.dark ? 0.5 : 0.85)))
        .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous)
            .strokeBorder(event.state == .live ? p.gold.opacity(0.28) : p.hairline, lineWidth: 1))
        .transition(.aethyrosRow(reduced: reduced))
    }
}
