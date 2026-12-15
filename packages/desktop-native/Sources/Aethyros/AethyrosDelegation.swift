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
                    Image(systemName: delegate.role == "researcher" ? "magnifyingglass" : "hammer")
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
            Text(DuoSession.markdown(text)).font(.system(size: 14)).textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(12).frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 12).fill(palette.card))
    }
}
