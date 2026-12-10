import SwiftUI

// Aethyros's memory of earlier sessions in the chat (duo-v4): Aethyros recognizing what it already knows, handing
// it to the worker with what changed since, keeping a hint for a harder moment, the worker asking Aethyros for help, and
// Aethyros learning from the session after the answer. Rebuilt from the duo.recall, duo.memory.*, duo.help and
// duo.learn* events of the trace.

/// One memory as the trace describes it.
struct MemoryCard: Equatable, Identifiable {
    struct Since: Equatable {
        var state = "unknown"
        var commits = 0
        var files: [String] = []
        var more = 0
    }

    let id: Int
    var kind = "knowledge"
    var subject = ""
    var title = ""
    var learned: Date?
    var match = ""
    var uses = 0
    var since: Since?

    static func from(_ v: JSONValue) -> MemoryCard? {
        guard let id = v["id"]?.int else { return nil }
        var card = MemoryCard(id: id, kind: v["kind"]?.string ?? "knowledge", subject: v["subject"]?.string ?? "",
                              title: v["title"]?.string ?? "", learned: stamp(v["learned"]?.string), match: v["match"]?.string ?? "",
                              uses: v["uses"]?.int ?? 0)
        if let s = v["since"], s["state"] != nil {
            card.since = Since(state: s["state"]?.string ?? "unknown", commits: s["commits"]?.int ?? 0,
                               files: s["files"]?.array.compactMap(\.string) ?? [], more: s["more"]?.int ?? 0)
        }
        return card
    }

    nonisolated(unsafe) private static let iso: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        return f
    }()
    static func stamp(_ text: String?) -> Date? { text.flatMap { iso.date(from: $0) } }

    var symbol: String { Self.symbol(kind) }
    static func symbol(_ kind: String) -> String {
        ["knowledge": "books.vertical", "technique": "lightbulb", "abstraction": "circle.hexagongrid", "episode": "clock.arrow.circlepath"][kind] ?? "brain"
    }
    var kindLabel: String { Self.label(kind) }
    static func label(_ kind: String) -> String {
        ["knowledge": "Knowledge", "technique": "Technique", "abstraction": "Principle", "episode": "Session"][kind] ?? kind.capitalizedFirst
    }

    /// "learned 2 Dec", "learned today at 05:31".
    var learnedText: String {
        guard let learned else { return "learned earlier" }
        let f = DateFormatter()
        if Calendar.current.isDateInToday(learned) { f.dateFormat = "'today at' HH:mm" }
        else if Calendar.current.isDate(learned, equalTo: .now, toGranularity: .year) { f.dateFormat = "d MMM" }
        else { f.dateFormat = "d MMM yyyy" }
        return "learned " + f.string(from: learned)
    }
}

/// Aethyros checking its memory at one moment (the user's message, or a project the worker's tools reached).
struct MemoryRecall: Equatable {
    var trigger = "message"
    var anchors: [String] = []
    var found: [Int] = []
    var handed: [Int] = []
    var held = false
    var dismissed = false
}

/// What Aethyros learned after the answer was released.
struct MemoryLearning: Equatable {
    struct Saved: Equatable, Identifiable {
        let id: Int
        var kind: String
        var title: String
        var subject: String
        var updated: Bool
    }
    var pending = true
    var done = false
    var started: Date?
    var saved: [Saved] = []
    var refused = 0

    /// Still worth reading the trace for (bounded, in case the service stopped while learning).
    var active: Bool { pending && !done && (started.map { Date.now.timeIntervalSince($0) < 600 } ?? true) }
    var lessons: [Saved] { saved.filter { $0.kind != "episode" } }
}

// MARK: - Cards

/// A small glyph for Aethyros's memory: the mark inside two rings, which ripple outward while Aethyros is still deciding.
struct MemoryGlyph: View {
    let active: Bool
    let palette: AethyrosPalette
    let reduced: Bool
    var size: CGFloat = 22

    var body: some View {
        ZStack {
            if active && !reduced {
                TimelineView(.animation(minimumInterval: 1 / 30)) { context in
                    let t = context.date.timeIntervalSinceReferenceDate
                    ZStack {
                        ForEach(0..<2, id: \.self) { ring in
                            let phase = (t / 1.6 + Double(ring) * 0.5).truncatingRemainder(dividingBy: 1)
                            Circle().strokeBorder(palette.signal.opacity(0.55 * (1 - phase)), lineWidth: 1.2)
                                .scaleEffect(0.55 + 0.75 * phase)
                        }
                    }
                }
            } else {
                Circle().strokeBorder(palette.signal.opacity(0.35), lineWidth: 1).scaleEffect(0.95)
            }
            AethyrosMark(size: size * 0.62, ink: palette.ink, core: palette.lime)
        }
        .frame(width: size, height: size)
    }
}

/// Aethyros recognized something it learned in an earlier session: what was named, the memories found (with how fresh
/// each is), and what Aethyros did with them. A band of light passes over the card once when it arrives.
struct RecallCard: View {
    let recall: MemoryRecall
    let memories: [Int: MemoryCard]
    let running: Bool
    let verbosity: Verbosity
    let palette: AethyrosPalette
    let reduced: Bool
    @State private var shown = false
    @State private var sweep: CGFloat = -0.3

    private var p: AethyrosPalette { palette }
    private var found: [MemoryCard] { recall.found.compactMap { memories[$0] } }
    private var deciding: Bool { running && recall.handed.isEmpty && !recall.held && !recall.dismissed && !found.isEmpty }

    var body: some View {
        if found.isEmpty {
            if verbosity == .high { quiet }
        } else {
            card
        }
    }

    private var quiet: some View {
        HStack(spacing: 7) {
            Image(systemName: "brain").font(.system(size: 10.5)).foregroundStyle(p.faint)
            Text("Aethyros checked its memory: nothing from earlier sessions about this.").font(AethyrosFont.font(12)).foregroundStyle(p.faint)
        }
    }

    private var card: some View {
        let shape = RoundedRectangle(cornerRadius: 16, style: .continuous)
        return VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .center, spacing: 10) {
                MemoryGlyph(active: deciding, palette: p, reduced: reduced)
                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 6) {
                        Text("Aethyros").font(AethyrosFont.font(12, .semibold)).foregroundStyle(p.signal)
                        Text(recall.trigger == "tool" ? "recognized a project the worker opened" : "recognized this from earlier sessions")
                            .font(AethyrosFont.font(12)).foregroundStyle(p.muted)
                    }
                    if !recall.anchors.isEmpty {
                        HStack(spacing: 5) {
                            ForEach(recall.anchors.prefix(3), id: \.self) { anchor in
                                HStack(spacing: 4) {
                                    Image(systemName: anchor.hasPrefix("/") ? "folder" : "shippingbox").font(.system(size: 9))
                                    Text(Self.short(anchor)).font(.system(size: 10.5, design: .monospaced)).lineLimit(1).truncationMode(.head)
                                }
                                .foregroundStyle(p.muted).padding(.horizontal, 7).frame(height: 19).background(Capsule().fill(p.chip))
                            }
                        }
                    }
                }
                Spacer(minLength: 0)
            }
            VStack(alignment: .leading, spacing: 6) {
                ForEach(Array(found.prefix(verbosity == .low ? 2 : 5).enumerated()), id: \.element.id) { index, memory in
                    row(memory)
                        .opacity(shown || reduced ? 1 : 0)
                        .offset(x: shown || reduced ? 0 : -12)
                        .animation(reduced ? nil : .timingCurve(0.22, 1, 0.36, 1, duration: 0.5).delay(0.12 + 0.09 * Double(index)), value: shown)
                }
            }
            status
        }
        .padding(12)
        .background(shape.fill(p.signal.opacity(0.06)))
        .overlay(shape.strokeBorder(p.signal.opacity(0.3), lineWidth: 1))
        .overlay {
            if !reduced {
                GeometryReader { geo in
                    LinearGradient(colors: [p.signal.opacity(0), p.signal.opacity(0.22), p.signal.opacity(0)], startPoint: .leading, endPoint: .trailing)
                        .frame(width: geo.size.width * 0.3)
                        .offset(x: geo.size.width * sweep)
                }
                .clipShape(shape)
                .allowsHitTesting(false)
            }
        }
        .onAppear {
            guard !reduced else { shown = true; return }
            withAnimation(.easeOut(duration: 0.3)) { shown = true }
            withAnimation(.easeInOut(duration: 1.1).delay(0.1)) { sweep = 1.05 }
        }
    }

    private func row(_ memory: MemoryCard) -> some View {
        HStack(spacing: 9) {
            Image(systemName: memory.symbol).font(.system(size: 11, weight: .medium)).foregroundStyle(p.limeInk)
                .frame(width: 24, height: 24).background(RoundedRectangle(cornerRadius: 7, style: .continuous).fill(p.lime.opacity(0.85)))
            VStack(alignment: .leading, spacing: 1) {
                Text(memory.title).font(AethyrosFont.font(13, .medium)).lineLimit(1)
                Text([memory.kindLabel, memory.learnedText, memory.uses > 0 ? "used \(memory.uses)×" : nil].compactMap { $0 }.joined(separator: " · "))
                    .font(AethyrosFont.font(11)).foregroundStyle(p.faint).lineLimit(1)
            }
            Spacer(minLength: 6)
            if let since = memory.since { freshness(since) }
        }
    }

    @ViewBuilder private func freshness(_ since: MemoryCard.Since) -> some View {
        switch since.state {
        case "unchanged": badge("unchanged since", "checkmark", tint: p.signal)
        case "changed":
            let files = since.files.count + since.more
            badge([since.commits > 0 ? "\(since.commits) commit\(since.commits == 1 ? "" : "s")" : nil,
                   files > 0 ? "\(files) file\(files == 1 ? "" : "s") changed" : nil].compactMap { $0 }.joined(separator: " · "),
                  "arrow.triangle.2.circlepath", tint: p.amber)
                .help(since.files.prefix(12).joined(separator: "\n"))
        case "missing": badge("no longer on disk", "exclamationmark.triangle", tint: p.alert)
        default: EmptyView()
        }
    }

    private func badge(_ text: String, _ symbol: String, tint: Color) -> some View {
        HStack(spacing: 4) {
            Image(systemName: symbol).font(.system(size: 9, weight: .semibold))
            Text(text).font(AethyrosFont.font(10.5, .medium)).lineLimit(1)
        }
        .foregroundStyle(tint).padding(.horizontal, 7).frame(height: 19).background(Capsule().fill(tint.opacity(0.13)))
    }

    @ViewBuilder private var status: some View {
        if !recall.handed.isEmpty {
            HStack(spacing: 5) {
                Image(systemName: "arrow.turn.down.right").font(.system(size: 10, weight: .semibold))
                Text("Handed to the worker, so it does not have to investigate again").font(AethyrosFont.font(11.5, .medium))
            }
            .foregroundStyle(p.signal).transition(.aethyrosRow(reduced: reduced))
        } else if recall.held {
            HStack(spacing: 5) {
                Image(systemName: "lightbulb").font(.system(size: 10, weight: .semibold))
                Text("Kept as a hint, in case the worker needs it").font(AethyrosFont.font(11.5, .medium))
            }
            .foregroundStyle(p.amber).transition(.aethyrosRow(reduced: reduced))
        } else if recall.dismissed {
            Text("Not relevant to this task").font(AethyrosFont.font(11.5)).foregroundStyle(p.faint)
        } else if deciding {
            Text("Aethyros is checking whether it applies…").font(AethyrosFont.font(11.5)).foregroundStyle(p.muted).shimmer(p.ink, active: !reduced)
        }
    }

    /// The last two components of a path.
    static func short(_ anchor: String) -> String {
        let parts = anchor.split(separator: "/")
        return parts.count > 2 ? "…/" + parts.suffix(2).joined(separator: "/") : anchor
    }
}

/// A hint Aethyros took from memory and keeps until the worker needs it.
struct HeldHintCard: View {
    let hint: String
    let memories: [MemoryCard]
    let palette: AethyrosPalette
    @State private var open = false

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 14, style: .continuous)
        Button { withAnimation(AethyrosMotion.open) { open.toggle() } } label: {
            HStack(alignment: .top, spacing: 9) {
                Image(systemName: "lightbulb").font(.system(size: 11.5, weight: .medium)).foregroundStyle(palette.amber).padding(.top, 1)
                VStack(alignment: .leading, spacing: 3) {
                    Text("Aethyros keeps a hint from memory for later").font(AethyrosFont.font(12, .semibold)).foregroundStyle(palette.ink.opacity(0.85))
                    Text(hint).font(AethyrosFont.font(12.5)).foregroundStyle(palette.muted).lineLimit(open ? 8 : 1)
                    if open, !memories.isEmpty {
                        Text("From: " + memories.map { "\($0.title) (\($0.learnedText))" }.joined(separator: "; "))
                            .font(AethyrosFont.font(11)).foregroundStyle(palette.faint)
                    }
                }
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 11).padding(.vertical, 9)
            .background(shape.fill(palette.amber.opacity(0.06)))
            .overlay(shape.strokeBorder(palette.amber.opacity(0.4), style: StrokeStyle(lineWidth: 1, dash: [4, 3])))
            .contentShape(shape)
        }
        .buttonStyle(.plain)
    }
}

/// The worker asking Aethyros for help (aethyros_ask): a line from the worker to Aethyros that draws itself once.
struct HelpCard: View {
    let question: String
    let tried: String
    let palette: AethyrosPalette
    let reduced: Bool
    @State private var drawn: CGFloat = 0

    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            HStack(spacing: 4) {
                ZStack {
                    Circle().strokeBorder(palette.muted.opacity(0.55), lineWidth: 1.2)
                    Text("W").font(AethyrosFont.font(9.5, .semibold)).foregroundStyle(palette.muted)
                }
                .frame(width: 18, height: 18)
                Canvas { context, size in
                    var line = Path()
                    line.move(to: CGPoint(x: 0, y: size.height / 2))
                    line.addLine(to: CGPoint(x: size.width, y: size.height / 2))
                    context.stroke(line.trimmedPath(from: 0, to: drawn), with: .color(palette.signal),
                                   style: StrokeStyle(lineWidth: 1.4, lineCap: .round, dash: [3, 3]))
                }
                .frame(width: 26, height: 18)
                AethyrosMark(size: 16, ink: palette.ink, core: palette.lime).opacity(0.4 + 0.6 * drawn)
            }
            .padding(.top, 1)
            VStack(alignment: .leading, spacing: 3) {
                Text("The worker asked Aethyros for help").font(AethyrosFont.font(12, .semibold)).foregroundStyle(palette.ink.opacity(0.85))
                Text("“\(question)”").font(AethyrosFont.font(13)).foregroundStyle(palette.muted).fixedSize(horizontal: false, vertical: true)
                if !tried.isEmpty {
                    Text("Tried: \(tried)").font(AethyrosFont.font(11.5)).foregroundStyle(palette.faint).lineLimit(2)
                }
            }
            Spacer(minLength: 0)
        }
        .onAppear {
            if reduced { drawn = 1 } else { withAnimation(.easeOut(duration: 0.7).delay(0.15)) { drawn = 1 } }
        }
    }
}

/// After the answer: Aethyros learning from the session, then what it kept, each lesson sliding in.
struct LearnedCard: View {
    let learning: MemoryLearning
    let verbosity: Verbosity
    let palette: AethyrosPalette
    let reduced: Bool
    @State private var shown = false

    private var p: AethyrosPalette { palette }

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 16, style: .continuous)
        VStack(alignment: .leading, spacing: 9) {
            HStack(spacing: 9) {
                if learning.active {
                    AethyrosOrb(mode: .investigating, palette: p, reduced: reduced).frame(width: 20, height: 20)
                    Text("Aethyros is learning from this session…").font(AethyrosFont.font(12.5, .medium)).foregroundStyle(p.muted)
                        .shimmer(p.ink, active: !reduced)
                } else {
                    Image(systemName: "books.vertical.fill").font(.system(size: 11.5)).foregroundStyle(p.signal).frame(width: 20)
                    Text(headline).font(AethyrosFont.font(12.5, .semibold)).foregroundStyle(p.ink.opacity(0.85))
                }
                Spacer(minLength: 0)
            }
            if !learning.lessons.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(Array(learning.lessons.enumerated()), id: \.element.id) { index, item in
                        lesson(item)
                            .opacity(shown || reduced ? 1 : 0)
                            .offset(y: shown || reduced ? 0 : 10)
                            .blur(radius: shown || reduced ? 0 : 4)
                            .animation(reduced ? nil : .timingCurve(0.22, 1, 0.36, 1, duration: 0.5).delay(0.08 * Double(index)), value: shown)
                    }
                }
                .onAppear { shown = true }
            }
        }
        .padding(.horizontal, 12).padding(.vertical, 10)
        .background(shape.fill(p.card.opacity(0.7)))
        .overlay(shape.strokeBorder(p.hairline, lineWidth: 1))
        .animation(AethyrosMotion.or(AethyrosMotion.rowIn, reduced: reduced), value: learning)
    }

    private var headline: String {
        let n = learning.lessons.count
        if n > 0 { return "Aethyros learned \(n) thing\(n == 1 ? "" : "s") for later sessions" }
        return learning.saved.isEmpty ? "Nothing new to remember from this session" : "Aethyros remembered this session; nothing new to learn"
    }

    private func lesson(_ item: MemoryLearning.Saved) -> some View {
        HStack(alignment: .top, spacing: 9) {
            Image(systemName: MemoryCard.symbol(item.kind)).font(.system(size: 10.5, weight: .medium))
                .foregroundStyle(item.kind == "abstraction" ? p.limeInk : p.ink.opacity(0.75))
                .frame(width: 22, height: 22)
                .background(RoundedRectangle(cornerRadius: 7, style: .continuous).fill(item.kind == "abstraction" ? p.lime.opacity(0.9) : p.chip))
            VStack(alignment: .leading, spacing: 1) {
                HStack(spacing: 5) {
                    Text(MemoryCard.label(item.kind)).font(AethyrosFont.font(10.5, .semibold)).tracking(0.3).foregroundStyle(p.faint)
                    if item.updated {
                        Text("updated").font(AethyrosFont.font(10, .medium)).foregroundStyle(p.signal)
                            .padding(.horizontal, 5).frame(height: 15).background(Capsule().fill(p.signal.opacity(0.12)))
                    }
                }
                Text(item.title).font(AethyrosFont.font(13)).lineLimit(verbosity == .high ? 3 : 1)
                if verbosity == .high, !item.subject.isEmpty, item.subject != item.title {
                    Text(item.subject).font(.system(size: 10.5, design: .monospaced)).foregroundStyle(p.faint).lineLimit(1).truncationMode(.head)
                }
            }
            Spacer(minLength: 0)
        }
    }
}

/// "From memory" under an Aethyros interjection that used what it remembered.
struct FromMemory: View {
    let memories: [MemoryCard]
    let palette: AethyrosPalette

    var body: some View {
        HStack(spacing: 5) {
            Image(systemName: "brain").font(.system(size: 9.5)).foregroundStyle(palette.signal)
            Text("From memory").font(AethyrosFont.font(10.5, .semibold)).foregroundStyle(palette.signal)
            ForEach(memories.prefix(3)) { memory in
                HStack(spacing: 3) {
                    Image(systemName: memory.symbol).font(.system(size: 8.5))
                    Text(memory.title).lineLimit(1)
                    Text("· " + memory.learnedText.replacingOccurrences(of: "learned ", with: "")).foregroundStyle(palette.faint)
                }
                .font(AethyrosFont.font(10.5)).foregroundStyle(palette.muted)
                .padding(.horizontal, 7).frame(height: 19).background(Capsule().fill(palette.chip))
            }
        }
    }
}
