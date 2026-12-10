import SwiftUI

/// A question for you: the worker asks with the engine's question tool, Aethyros with ask_user. One card for
/// both: the question, its options with what each means, one or several to pick, a typed answer of your own, and, for
/// several questions at once, a step through them. Answered, it folds to one line with what you chose.
struct AskCard: View {
    let ask: DuoLive.Ask
    /// The turn is still running: an open question can be answered (a finished turn shows it as unanswered).
    let live: Bool
    let palette: AethyrosPalette
    let reduced: Bool
    /// The answers, one list per question; nil skips the question.
    let answer: ([[String]]?) -> Void

    @State private var step = 0
    @State private var chosen: [Int: Set<String>] = [:]
    @State private var typed: [Int: String] = [:]
    @State private var hovered: String?
    @State private var sending = false
    @FocusState private var typing: Bool

    private var p: AethyrosPalette { palette }
    private var aethyros: Bool { ask.who == "aethyros" }
    private var accent: Color { aethyros ? p.gold : p.signal }

    var body: some View {
        Group {
            if ask.open && live { open } else { folded }
        }
        .animation(AethyrosMotion.or(AethyrosMotion.open, reduced: reduced), value: ask.open)
    }

    // MARK: open

    private var open: some View {
        let shape = RoundedRectangle(cornerRadius: 20, style: .continuous)
        let question = ask.questions[min(step, max(0, ask.questions.count - 1))]
        return VStack(alignment: .leading, spacing: 14) {
            HStack(spacing: 9) {
                avatar
                Text(aethyros ? "Aethyros asks you" : "The worker asks you")
                    .font(AethyrosFont.font(12, .semibold)).foregroundStyle(accent)
                if !question.header.isEmpty {
                    Text(question.header.uppercased()).font(AethyrosFont.font(9.5, .semibold)).tracking(1.1).foregroundStyle(p.muted)
                        .padding(.horizontal, 7).frame(height: 18).background(Capsule().fill(p.chip))
                }
                Spacer(minLength: 6)
                if ask.questions.count > 1 {
                    HStack(spacing: 4) {
                        ForEach(0..<ask.questions.count, id: \.self) { index in
                            Capsule().fill(index == step ? accent : (answered(index) ? accent.opacity(0.45) : p.hairline))
                                .frame(width: index == step ? 16 : 6, height: 6)
                        }
                    }
                    .animation(AethyrosMotion.or(AethyrosMotion.slide, reduced: reduced), value: step)
                }
            }
            Text(question.question).font(AethyrosFont.font(15.5, .medium)).lineSpacing(3).fixedSize(horizontal: false, vertical: true)
                .id("q\(step)").transition(.asymmetric(insertion: .move(edge: .trailing).combined(with: .opacity), removal: .opacity))
            if question.multiple {
                Text("Choose any that apply").font(AethyrosFont.font(11.5)).foregroundStyle(p.faint).padding(.top, -8)
            }
            VStack(spacing: 6) {
                ForEach(Array(question.options.enumerated()), id: \.element) { index, option in
                    optionRow(option, index: index, multiple: question.multiple)
                }
                if question.custom || question.options.isEmpty { customRow(multiple: question.multiple) }
            }
            HStack(spacing: 10) {
                Button("Skip") { send(nil) }
                    .buttonStyle(.plain).font(AethyrosFont.font(12.5, .medium)).foregroundStyle(p.muted)
                    .help(aethyros ? "Aethyros goes on without your answer" : "The worker goes on without your answer")
                if step > 0 {
                    Button("Back") { withAnimation(AethyrosMotion.or(AethyrosMotion.slide, reduced: reduced)) { step -= 1 } }
                        .buttonStyle(.plain).font(AethyrosFont.font(12.5, .medium)).foregroundStyle(p.muted)
                }
                Spacer(minLength: 0)
                Text(aethyros ? "The worker keeps going while you decide" : "The worker waits for your answer")
                    .font(AethyrosFont.font(11)).foregroundStyle(p.faint).lineLimit(1)
                Button { advance() } label: {
                    HStack(spacing: 6) {
                        Text(step < ask.questions.count - 1 ? "Next" : "Answer").font(AethyrosFont.font(13, .semibold))
                        Image(systemName: step < ask.questions.count - 1 ? "arrow.right" : "arrow.up").font(.system(size: 10.5, weight: .bold))
                    }
                    .foregroundStyle(answered(step) ? p.goldInk : p.faint)
                    .padding(.horizontal, 14).frame(height: 30)
                    .background(Capsule().fill(answered(step) ? p.gold : p.chip))
                    .shadow(color: p.gold.opacity(answered(step) ? 0.3 : 0), radius: 8, y: 2)
                }
                .buttonStyle(.plain).disabled(!answered(step) || sending)
            }
        }
        .padding(16)
        .background {
            ZStack {
                shape.fill(p.card)
                shape.fill(LinearGradient(colors: [accent.opacity(p.dark ? 0.13 : 0.09), .clear], startPoint: .topLeading, endPoint: .center))
            }
        }
        .overlay(shape.strokeBorder(accent.opacity(0.42), lineWidth: 1))
        .shadow(color: p.shadow, radius: 18, y: 8)
        .transition(.aethyrosArrive(reduced: reduced))
    }

    private var avatar: some View {
        Group {
            if aethyros {
                AethyrosMark(size: 22, ink: p.gold, core: p.gold)
            } else {
                ZStack {
                    Circle().fill(p.chip)
                    Text("W").font(AethyrosFont.font(10.5, .bold)).foregroundStyle(p.ink.opacity(0.8))
                }
                .frame(width: 22, height: 22)
            }
        }
    }

    private func optionRow(_ option: DuoLive.Ask.Option, index: Int, multiple: Bool) -> some View {
        let picked = chosen[step]?.contains(option.label) == true
        let key = "\(step)|\(option.label)"
        return Button { toggle(option.label, multiple: multiple) } label: {
            HStack(alignment: .top, spacing: 11) {
                ZStack {
                    if multiple {
                        RoundedRectangle(cornerRadius: 5, style: .continuous).strokeBorder(picked ? accent : p.faint.opacity(0.7), lineWidth: 1.4)
                        if picked {
                            RoundedRectangle(cornerRadius: 5, style: .continuous).fill(accent)
                            Image(systemName: "checkmark").font(.system(size: 9, weight: .heavy)).foregroundStyle(p.goldInk)
                                .transition(.scale(scale: 0.3).combined(with: .opacity))
                        }
                    } else {
                        Circle().strokeBorder(picked ? accent : p.faint.opacity(0.7), lineWidth: 1.4)
                        if picked { Circle().fill(accent).padding(4).transition(.scale(scale: 0.2).combined(with: .opacity)) }
                    }
                }
                .frame(width: 17, height: 17).padding(.top, 1)
                VStack(alignment: .leading, spacing: 3) {
                    Text(option.label).font(AethyrosFont.font(13.5, .medium)).foregroundStyle(p.ink)
                    if !option.description.isEmpty {
                        Text(option.description).font(AethyrosFont.font(12)).foregroundStyle(p.muted).lineSpacing(1.5)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                Spacer(minLength: 6)
            }
            .padding(.horizontal, 12).padding(.vertical, 10)
            .background(RoundedRectangle(cornerRadius: 13, style: .continuous)
                .fill(picked ? accent.opacity(p.dark ? 0.16 : 0.12) : (hovered == key ? p.chip.opacity(0.9) : p.chip.opacity(0.5))))
            .overlay(RoundedRectangle(cornerRadius: 13, style: .continuous).strokeBorder(picked ? accent.opacity(0.55) : .clear, lineWidth: 1))
            .contentShape(RoundedRectangle(cornerRadius: 13, style: .continuous))
        }
        .buttonStyle(.plain)
        .onHover { inside in withAnimation(AethyrosMotion.hover) { hovered = inside ? key : (hovered == key ? nil : hovered) } }
        .animation(AethyrosMotion.or(AethyrosMotion.open, reduced: reduced), value: picked)
    }

    private func customRow(multiple: Bool) -> some View {
        let value = Binding(get: { typed[step] ?? "" }, set: { typed[step] = $0 })
        let active = !(typed[step] ?? "").trimmingCharacters(in: .whitespaces).isEmpty
        return HStack(spacing: 11) {
            Image(systemName: "pencil.line").font(.system(size: 11.5, weight: .medium)).foregroundStyle(active ? accent : p.faint).frame(width: 17)
            TextField("Something else…", text: value, axis: .vertical).textFieldStyle(.plain).font(AethyrosFont.font(13.5))
                .lineLimit(1...4).focused($typing)
                .onSubmit { if answered(step) { advance() } }
        }
        .padding(.horizontal, 12).padding(.vertical, 10)
        .background(RoundedRectangle(cornerRadius: 13, style: .continuous).fill(p.chip.opacity(typing || active ? 0.9 : 0.5)))
        .overlay(RoundedRectangle(cornerRadius: 13, style: .continuous).strokeBorder(active ? accent.opacity(0.55) : .clear, lineWidth: 1))
        .onChange(of: typed[step] ?? "") { _, new in
            // A typed answer replaces a single choice; with several allowed it joins them.
            if !multiple, !new.trimmingCharacters(in: .whitespaces).isEmpty { chosen[step] = [] }
        }
    }

    // MARK: folded

    private var folded: some View {
        HStack(alignment: .firstTextBaseline, spacing: 9) {
            Image(systemName: ask.dismissed ? "arrow.uturn.right" : ask.answers != nil ? "checkmark.circle.fill" : "questionmark.circle")
                .font(.system(size: 12, weight: .semibold)).foregroundStyle(ask.answers != nil ? accent : p.faint)
            VStack(alignment: .leading, spacing: 5) {
                ForEach(Array(ask.questions.enumerated()), id: \.offset) { index, question in
                    HStack(alignment: .firstTextBaseline, spacing: 7) {
                        Text((aethyros ? "Aethyros asked: " : "The worker asked: ") + question.question)
                            .font(AethyrosFont.font(12.5)).foregroundStyle(p.muted).lineLimit(2)
                        if let row = ask.answers?[safe: index], !row.isEmpty {
                            ForEach(row, id: \.self) { choice in
                                Text(choice).font(AethyrosFont.font(11.5, .semibold)).foregroundStyle(p.ink).lineLimit(1)
                                    .padding(.horizontal, 8).frame(height: 20).background(Capsule().fill(accent.opacity(0.18)))
                            }
                        }
                    }
                }
                if ask.dismissed { Text("Skipped").font(AethyrosFont.font(11.5)).foregroundStyle(p.faint) }
                else if ask.answers == nil { Text("Not answered").font(AethyrosFont.font(11.5)).foregroundStyle(p.faint) }
            }
        }
        .transition(.opacity)
    }

    // MARK: actions

    private func answered(_ index: Int) -> Bool {
        !(chosen[index] ?? []).isEmpty || !(typed[index] ?? "").trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    private func toggle(_ label: String, multiple: Bool) {
        var set = chosen[step] ?? []
        if multiple { if set.contains(label) { set.remove(label) } else { set.insert(label) } }
        else { set = set.contains(label) ? [] : [label]; typed[step] = "" }
        withAnimation(AethyrosMotion.or(AethyrosMotion.open, reduced: reduced)) { chosen[step] = set }
    }

    private func advance() {
        guard answered(step) else { return }
        if step < ask.questions.count - 1 {
            withAnimation(AethyrosMotion.or(AethyrosMotion.slide, reduced: reduced)) { step += 1 }
            return
        }
        let rows = ask.questions.indices.map { index -> [String] in
            let picked = ask.questions[index].options.map(\.label).filter { chosen[index]?.contains($0) == true }
            let own = (typed[index] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            return picked + (own.isEmpty ? [] : [own])
        }
        send(rows)
    }

    private func send(_ rows: [[String]]?) {
        sending = true
        answer(rows)
    }
}

extension Array {
    subscript(safe index: Int) -> Element? { indices.contains(index) ? self[index] : nil }
}
