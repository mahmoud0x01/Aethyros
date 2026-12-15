import SwiftUI

struct AethyrosDelegateCard: View {
    let delegate: DuoLive.Delegate
    let palette: AethyrosPalette
    let reduced: Bool
    let open: () -> Void

    private var running: Bool { delegate.status == "running" }

    var body: some View {
        Button(action: open) {
            HStack(spacing: 10) {
                ZStack {
                    Circle().fill(palette.gold.opacity(0.10)).frame(width: 32, height: 32)
                    Image(systemName: AethyrosSubagentDock.symbol(delegate.role))
                        .font(.system(size: 12, weight: .medium)).foregroundStyle(palette.signal)
                }
                VStack(alignment: .leading, spacing: 2) {
                    Text(delegate.title).font(AethyrosFont.font(13, .semibold)).lineLimit(1)
                    HStack(spacing: 5) {
                        StatusDot(color: delegate.status == "error" ? palette.alert : running ? palette.gold : palette.muted,
                                  live: running, reduced: reduced)
                        Text("\(delegate.role.capitalized) · \(running ? "Working" : delegate.status == "error" ? "Failed" : "Finished")")
                            .font(AethyrosFont.font(11.5)).foregroundStyle(palette.muted)
                    }
                }
                Spacer(minLength: 4)
                Image(systemName: "arrow.up.right").font(.system(size: 11, weight: .semibold)).foregroundStyle(palette.muted)
            }
            .padding(9).background(RoundedRectangle(cornerRadius: 12).fill(palette.card))
            .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(running ? palette.gold.opacity(0.35) : palette.hairline))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain).help("Open \(delegate.role) session")
    }
}

struct AethyrosDelegateFocus: View {
    let task: String
    let delegate: DuoLive.Delegate
    let store: SessionStore
    let palette: AethyrosPalette
    let back: () -> Void
    @State private var records: [JSONValue] = []
    @State private var deltas: [String: String] = [:]
    @State private var failure: String?
    @State private var loading = true

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Button(action: back) { Label("Main chat", systemImage: "arrow.left") }
                    .buttonStyle(.plain).foregroundStyle(palette.signal).keyboardShortcut(.escape)
                Spacer()
                Text(delegate.role.capitalized).foregroundStyle(palette.muted)
            }.font(.system(size: 13, weight: .medium)).padding(18)
            Divider()
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 13) {
                    Text(delegate.title).font(.title2.weight(.semibold))
                    Text(delegate.status == "running" ? "Working" : delegate.status == "error" ? "Failed" : "Finished")
                        .font(.footnote).foregroundStyle(palette.muted)
                    if loading { ProgressView("Opening subagent session…").controlSize(.small) }
                    if let failure { Text(failure).foregroundStyle(palette.alert) }
                    if records.isEmpty && !delegate.prompt.isEmpty { block("Delegation prompt", delegate.prompt) }
                    ForEach(Array(records.enumerated()), id: \.offset) { _, record in
                        if let tool = record["tool"] {
                            block(tool["tool"]?.string?.capitalized ?? "Tool", [tool["title"]?.string, tool["command"]?.string,
                                  tool["path"]?.string, tool["output"]?.string].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: "\n"))
                        } else if let text = record["text"]?.string {
                            let title = record["role"]?.string == "user" ? "Delegation prompt" : record["kind"]?.string == "reasoning" ? "Thinking" : delegate.role.capitalized
                            block(title, text)
                        }
                    }
                    ForEach(deltas.keys.sorted(), id: \.self) { id in
                        if let text = deltas[id] { block("Live output", text) }
                    }
                }.frame(maxWidth: 720, alignment: .leading).padding(24).frame(maxWidth: .infinity)
            }.defaultScrollAnchor(.bottom, for: .sizeChanges)
        }
        .task(id: "\(delegate.session)|\(delegate.status)") {
            while !Task.isCancelled {
                do {
                    let data = try await AethyrosModel.request(store, "v1/tasks/\(task)/delegates/\(delegate.session)")
                    records = try JSONDecoder().decode(JSONValue.self, from: data)["entries"]?.array ?? []
                    for record in records {
                        if let id = record["id"]?.string { deltas.removeValue(forKey: id) }
                    }
                    failure = nil
                } catch { failure = error.localizedDescription }
                loading = false
                if delegate.status != "running" && failure == nil { break }
                try? await Task.sleep(for: .seconds(1))
            }
        }
        .task(id: "\(delegate.session)|\(delegate.status)") {
            guard delegate.status == "running" else { deltas = [:]; return }
            do {
                let (url, token) = try await store.taskService()
                var request = URLRequest(url: url.appending(path: "v1/tasks/\(task)/delegates/\(delegate.session)/stream"))
                request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
                let (stream, _) = try await URLSession.shared.bytes(for: request)
                for try await line in stream.lines where line.hasPrefix("data: ") {
                    let event = try JSONDecoder().decode(JSONValue.self, from: Data(line.dropFirst(6).utf8))
                    if let id = event["id"]?.string, let delta = event["delta"]?.string,
                       !records.contains(where: { $0["id"]?.string == id }) {
                        deltas[id] = String(((deltas[id] ?? "") + delta).suffix(24000))
                    }
                }
            } catch { /* The saved child transcript remains available when the stream closes. */ }
        }
    }

    private func block(_ label: String, _ text: String) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(label).font(.system(size: 12, weight: .semibold)).foregroundStyle(palette.signal)
            AethyrosReplyContent(source: text, palette: palette, size: 14)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(12).frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 12).fill(palette.card))
    }
}

/// The subagent dock under the main composer: a compact strip of the worker's running and finished subagents, with
/// their state, how long they have run, and a way into each one's log. It never covers the composer (it sits below it)
/// and folds away when nothing is delegated. Everything shown is read from the turn's `duo.delegate` trace.
struct AethyrosSubagentDock: View {
    let delegates: [DuoLive.Delegate]
    let palette: AethyrosPalette
    let reduced: Bool
    let open: (String) -> Void
    @State private var expanded = true
    private var p: AethyrosPalette { palette }
    private var running: Int { delegates.filter { $0.status == "running" }.count }

    var body: some View {
        VStack(spacing: 0) {
            header
            if expanded && !delegates.isEmpty {
                ScrollView(.horizontal) {
                    HStack(spacing: 8) {
                        ForEach(delegates) { delegate in cell(delegate) }
                    }
                    .padding(.horizontal, 12).padding(.bottom, 10)
                }
                .scrollIndicators(.never)
                .transition(.opacity.combined(with: .move(edge: .bottom)))
            }
        }
        .background {
            RoundedRectangle(cornerRadius: 18, style: .continuous).fill(p.card.opacity(p.dark ? 0.55 : 0.8))
                .aethyrosGlass(RoundedRectangle(cornerRadius: 18, style: .continuous), dark: p.dark)
        }
        .overlay(RoundedRectangle(cornerRadius: 18, style: .continuous).strokeBorder(p.gold.opacity(0.18), lineWidth: 1))
        .animation(AethyrosMotion.or(AethyrosMotion.open, reduced: reduced), value: expanded)
        .animation(AethyrosMotion.or(AethyrosMotion.rowIn, reduced: reduced), value: delegates.map(\.id))
    }

    private var header: some View {
        Button { withAnimation(AethyrosMotion.or(AethyrosMotion.slide, reduced: reduced)) { expanded.toggle() } } label: {
            HStack(spacing: 8) {
                Image(systemName: "person.2").font(.system(size: 10.5, weight: .semibold)).foregroundStyle(p.signal)
                Text("SUBAGENTS").font(AethyrosFont.font(10.5, .semibold)).tracking(1.2).foregroundStyle(p.gold)
                if running > 0 {
                    HStack(spacing: 5) {
                        PulseDot(color: p.gold, reduced: reduced)
                        Text("\(running) running").font(AethyrosFont.font(10.5, .medium)).foregroundStyle(p.muted)
                    }
                } else {
                    Text(delegates.isEmpty ? "none" : "\(delegates.count) finished").font(AethyrosFont.font(10.5)).foregroundStyle(p.faint)
                }
                Spacer(minLength: 0)
                Image(systemName: expanded ? "chevron.down" : "chevron.up")
                    .font(.system(size: 9, weight: .bold)).foregroundStyle(p.faint)
            }
            .padding(.horizontal, 14).frame(height: 34).contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("Subagents: \(running) running")
    }

    private func cell(_ delegate: DuoLive.Delegate) -> some View {
        let live = delegate.status == "running"
        let tint: Color = delegate.status == "error" ? p.alert : live ? p.gold : p.muted
        return Button { open(delegate.id) } label: {
            VStack(alignment: .leading, spacing: 5) {
                HStack(spacing: 6) {
                    Image(systemName: Self.symbol(delegate.role)).font(.system(size: 10, weight: .medium)).foregroundStyle(p.signal)
                    Text(delegate.role.replacingOccurrences(of: "-", with: " ").capitalized)
                        .font(AethyrosFont.font(11.5, .semibold)).lineLimit(1).layoutPriority(1)
                    Spacer(minLength: 4)
                    if let started = delegate.started {
                        TimelineView(.animation(minimumInterval: 1, paused: !live)) { context in
                            if let end = delegate.ended ?? (live ? context.date : nil) {
                                Text(DuoLive.Thought.span(max(0, Int(end.timeIntervalSince(started)))))
                                    .font(.system(size: 10, weight: .medium, design: .rounded)).foregroundStyle(p.faint).monospacedDigit()
                            }
                        }
                    }
                }
                Text(delegate.title).font(AethyrosFont.font(11)).foregroundStyle(p.muted).lineLimit(1).truncationMode(.tail)
                HStack(spacing: 5) {
                    StatusDot(color: tint, live: live, reduced: reduced)
                    Text(live ? "Working" : delegate.status == "error" ? "Failed" : "Finished")
                        .font(AethyrosFont.font(10)).foregroundStyle(tint)
                    Spacer(minLength: 2)
                    Text("Logs").font(AethyrosFont.font(10, .medium)).foregroundStyle(p.signal)
                    Image(systemName: "arrow.up.right").font(.system(size: 8, weight: .bold)).foregroundStyle(p.signal)
                }
            }
            .padding(9).frame(width: 184, alignment: .leading)
            .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(p.card.opacity(p.dark ? 0.6 : 0.9)))
            .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(live ? p.gold.opacity(0.3) : p.hairline, lineWidth: 1))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help(delegate.title)
        .transition(.aethyrosRow(reduced: reduced))
    }

    static func symbol(_ role: String) -> String {
        switch role.lowercased() {
        case "researcher": return "magnifyingglass"
        case "implementer": return "hammer"
        case "evaluator", "reviewer": return "checkmark.seal"
        default: return "person.crop.circle"
        }
    }
}
