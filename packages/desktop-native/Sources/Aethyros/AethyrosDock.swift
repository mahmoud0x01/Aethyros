import SwiftUI

/// The chat composer: a dock with the message field, the send button, and the two ways a message runs — with Aethyros
/// (the worker under Aethyros's brain, with memory and learning) or Direct (the worker alone). In Aethyros mode a message
/// can go to the worker or to Aethyros itself. The active mode is a sliding pill (anim_1 curves).
///
/// The dock takes its colours from the palette: warm charcoal with a gold rim in dark mode, warm paper with a gold rim in
/// light mode. It grows with what you type: wider first, evenly on both sides, following the
/// measured width of the text, up to the chat column; past that the text wraps and the dock grows a line at a time up to
/// eight lines, then scrolls inside itself. Files attach with the paperclip, by dropping them on the dock, or by pasting;
/// they show as previews above the text. The bar holds the two modes and each model's reasoning level.
struct AethyrosDock: View {
    @Bindable var model: AethyrosModel
    let store: SessionStore
    let palette: AethyrosPalette
    @Binding var text: String
    @Binding var options: ChatOptions
    /// The resting width, and the width a longer message widens the dock to.
    var width: CGFloat
    var wide: CGFloat
    /// Bumped by the window to put the caret in the field (a rewound message put back, a suggestion picked).
    var focus = 0
    @Environment(\.accessibilityReduceMotion) private var reduced
    @Namespace private var pills
    @State private var bump: ChatStrategy?
    @State private var fieldHeight: CGFloat = 20
    @State private var ownFocus = 0
    @State private var dropping = false

    private let radius: CGFloat = 24
    private static let ink = Color(hex: 0x16181B)

    // MARK: Colours (dark: warm charcoal and gold; light: warm paper and gold)

    private var surface: Color { palette.dark ? Color(hex: 0x1B1A17) : Color(hex: 0xFFFCF5) }
    /// Text and icons on the dock.
    private var fg: Color { palette.dark ? Color(hex: 0xF3EEE4) : Color(hex: 0x1C1B18) }
    /// The selected non-gold pill (Worker, Direct) and the text on it.
    private var solid: Color { palette.dark ? Color(hex: 0xF3EEE4) : Color(hex: 0x1C1B18) }
    private var solidInk: Color { palette.dark ? Self.ink : Color(hex: 0xFFFCF5) }
    private var rim: Color { palette.dark ? Color(hex: 0xD4B26A).opacity(0.2) : Color(hex: 0xB8933F).opacity(0.34) }
    private var well: Color { fg.opacity(palette.dark ? 0.06 : 0.05) }
    private func soft(_ value: Double) -> Color { fg.opacity(palette.dark ? value : min(1, value * 1.2)) }

    private var running: Bool {
        model.activeChat?.shown.last.flatMap { model.turns[$0.id] }.map { !$0.terminal } ?? false
    }
    private var placeholder: String {
        if options.strategy == .aethyros && options.address == "aethyros" { return "Ask Aethyros about this session…" }
        if model.liveDuo != nil { return "Message the worker…" }
        return "Give the worker a task…"
    }
    private var hint: String {
        options.strategy == .aethyros ? "Aethyros supervises, remembers and learns" : "The worker alone: no supervision, memory or learning"
    }
    /// Several lines, or text that filled the widest dock: Shift+Return is worth a hint.
    private var expanded: Bool { text.contains("\n") || target >= max(wide, width) - 1 }

    /// The text's own width on one line (its longest line), for the dock to grow to.
    private var natural: CGFloat {
        let font = NSFont.systemFont(ofSize: 16)
        let longest = text.split(separator: "\n", omittingEmptySubsequences: false).prefix(60)
            .map { (String($0) as NSString).size(withAttributes: [.font: font]).width }.max() ?? 0
        return ceil(longest)
    }
    /// The dock's width: its resting width, growing with the text (padding, send button and a little air around it), up
    /// to the widest it may be. Centred in its place, it grows evenly on both sides.
    private var target: CGFloat {
        let limit = max(wide, width)
        let grown = natural + 16 * 2 + 36 + 10 + 22
        return min(limit, max(width, (grown / 8).rounded(.up) * 8))
    }
    private var plan: DuoLive.Plan? {
        guard let id = model.liveDuo, let plan = model.duoLive[id]?.plan, plan.done < plan.items.count else { return nil }
        return plan
    }
    private var workerVariants: [String] { ReasoningLevel.variants(store.model, in: store) }
    private var brainVariants: [String] { ReasoningLevel.variants(AethyrosBrain.current, in: store) }

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: radius, style: .continuous)
        VStack(spacing: 0) {
            if options.strategy == .aethyros { addressee.transition(.opacity) }
            if !model.attachments.isEmpty {
                AttachmentStrip(items: $model.attachments, palette: palette, fg: fg, well: well, reduced: reduced)
                    .transition(.opacity.combined(with: .move(edge: .top)))
            }
            input
            bar
        }
        .frame(width: target)
        .background {
            ZStack {
                Rectangle().fill(.ultraThinMaterial)
                surface.opacity(palette.dark ? 0.94 : 0.95)
                LinearGradient(stops: [.init(color: .white.opacity(palette.dark ? 0.10 : 0.7), location: 0),
                                       .init(color: .white.opacity(palette.dark ? 0.02 : 0.15), location: 0.14),
                                       .init(color: .clear, location: 0.32)], startPoint: .top, endPoint: .bottom)
            }
        }
        .clipShape(shape)
        .overlay { shape.strokeBorder(rim, lineWidth: 1) }
        .overlay {
            if dropping {
                shape.strokeBorder(palette.gold, style: StrokeStyle(lineWidth: 1.6, dash: [7, 5]))
                    .background(shape.fill(palette.gold.opacity(0.07)))
                    .overlay {
                        Label("Drop to attach", systemImage: "paperclip").font(AethyrosFont.font(13, .semibold)).foregroundStyle(palette.gold)
                    }
                    .allowsHitTesting(false).transition(.opacity)
            }
        }
        .overlay { GlassRim(shape: shape, dark: palette.dark, strength: palette.dark ? 0.45 : 0.6) }
        .background {
            shape.fill(surface)
                .shadow(color: palette.dark ? .black.opacity(0.45) : Color(hex: 0x3D2F14).opacity(0.14), radius: 26, y: 14)
        }
        .overlay(alignment: .top) {
            if let plan {
                PlanPill(plan: plan, reviews: model.liveDuo.flatMap { model.duoLive[$0]?.planReviews } ?? 0,
                         revised: model.liveDuo.flatMap { model.duoLive[$0]?.planRevised } ?? false, palette: palette, reduced: reduced,
                         width: target - radius * 2)
                    .alignmentGuide(.top) { $0[.bottom] + 8 }
                    .transition(.opacity.combined(with: .offset(y: 8)))
            }
        }
        // Files, folders, and images dragged from anywhere (a browser, Photos, a screenshot thumbnail) as data.
        .onDrop(of: ComposerAttachment.dropTypes, isTargeted: Binding(get: { dropping }, set: { inside in
            withAnimation(AethyrosMotion.hover) { dropping = inside }
        })) { providers in
            Task { add(await ComposerAttachment.from(providers)) }
            return !providers.isEmpty
        }
        .environment(\.colorScheme, palette.dark ? .dark : .light)
        .animation(AethyrosMotion.or(AethyrosMotion.open, reduced: reduced), value: options.strategy)
        // Width follows the text as it is typed: a soft spring, so it glides rather than steps.
        .animation(reduced ? .easeOut(duration: 0.12) : .spring(response: 0.42, dampingFraction: 0.86), value: target)
        .animation(AethyrosMotion.or(AethyrosMotion.open, reduced: reduced), value: fieldHeight)
        .animation(AethyrosMotion.or(AethyrosMotion.open, reduced: reduced), value: model.attachments)
        .animation(AethyrosMotion.or(AethyrosMotion.open, reduced: reduced), value: plan != nil)
    }

    /// Who an Aethyros-mode message is for: the worker, or Aethyros itself (which reads the worker's whole session).
    private var addressee: some View {
        HStack(spacing: 8) {
            Text("To").font(AethyrosFont.font(12)).foregroundStyle(soft(0.4))
            HStack(spacing: 2) {
                ForEach([("worker", "Worker"), ("aethyros", "Aethyros")], id: \.0) { key, title in
                    let active = options.address == key
                    Button { withAnimation(AethyrosMotion.or(AethyrosMotion.slide, reduced: reduced)) { options.address = key } } label: {
                        HStack(spacing: 5) {
                            if key == "aethyros" { AethyrosMark(size: 11, ink: active ? Self.ink : palette.gold) }
                            else { Image(systemName: "person.crop.circle").font(.system(size: 10.5, weight: .medium)) }
                            Text(title).font(AethyrosFont.font(12, .medium))
                        }
                        .foregroundStyle(active ? (key == "aethyros" ? Self.ink : solidInk) : soft(0.65))
                        .padding(.horizontal, 10).frame(height: 24)
                        .background {
                            if active { Capsule().fill(key == "aethyros" ? palette.gold : solid).matchedGeometryEffect(id: "addressee", in: pills) }
                        }
                        .contentShape(Capsule())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Send to \(title)").accessibilityAddTraits(active ? .isSelected : [])
                }
            }
            .padding(2).background(Capsule().fill(well))
            Text(options.address == "aethyros" ? "Aethyros reads the whole session and answers you" : "Aethyros watches in the background")
                .font(AethyrosFont.font(11.5)).foregroundStyle(soft(0.38)).lineLimit(1)
                .contentTransition(.opacity)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 16).padding(.top, 10)
    }

    private var input: some View {
        HStack(alignment: .bottom, spacing: 10) {
            ZStack(alignment: .topLeading) {
                if text.isEmpty {
                    Text(placeholder).font(AethyrosFont.font(16)).foregroundStyle(soft(0.36)).lineLimit(1)
                        .allowsHitTesting(false).transition(.opacity)
                }
                ComposerField(text: $text, height: $fieldHeight, size: 16, color: NSColor(fg), caret: NSColor(palette.gold),
                              maxLines: 8, focus: focus &+ ownFocus, submit: { Task { await send() } },
                              attach: { urls in add(urls) })
                    .frame(height: fieldHeight)
                    .accessibilityLabel("Message")
            }
            .padding(.vertical, 8)
            Button { Task { if running && text.isEmpty { await cancelLast() } else { await send() } } } label: {
                Image(systemName: running && text.isEmpty ? "stop.fill" : model.submitting ? "ellipsis" : "arrow.up")
                    .font(.system(size: 14, weight: .bold)).foregroundStyle(canSend || running ? Self.ink : soft(0.4))
                    .frame(width: 36, height: 36)
                    .background(Circle().fill(canSend || running ? palette.gold : well.opacity(1.4)))
                    .shadow(color: palette.gold.opacity(canSend ? 0.35 : 0), radius: 10, y: 3)
                    .contentTransition(.symbolEffect(.replace))
            }
            .buttonStyle(.plain).keyboardShortcut(.return, modifiers: .command)
            .disabled(!canSend && !running)
            .accessibilityLabel(running && text.isEmpty ? "Stop" : "Send")
        }
        .padding(.horizontal, 16).padding(.top, options.strategy == .aethyros ? 4 : 10)
    }

    /// The two modes and what the active one means.
    private var bar: some View {
        HStack(spacing: 12) {
            HStack(spacing: 3) {
                ForEach(ChatStrategy.allCases) { item in
                    let active = options.strategy == item
                    Button { choose(item) } label: {
                        HStack(spacing: 7) {
                            if item == .aethyros { AethyrosMark(size: 14, ink: active ? Self.ink : palette.gold) }
                            else { Image(systemName: "arrow.right.circle").font(.system(size: 13, weight: .medium)) }
                            Text(item.rawValue).font(AethyrosFont.font(14, .medium))
                        }
                        .foregroundStyle(active ? (item == .aethyros ? Self.ink : solidInk) : soft(0.72))
                        .padding(.horizontal, 16).frame(height: 36)
                        .background {
                            if active {
                                SlidingPill(fill: AnyShapeStyle(item == .aethyros ? palette.gold : solid), trail: bump == item)
                                    .matchedGeometryEffect(id: "mode", in: pills)
                            }
                        }
                        .contentShape(Capsule())
                        .scaleEffect(bump == item ? 0.95 : 1)
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel(item == .aethyros ? "Aethyros mode" : "Direct mode").accessibilityAddTraits(active ? .isSelected : [])
                }
            }
            .padding(3).background(Capsule().fill(well))
            Text(hint).font(AethyrosFont.font(12)).foregroundStyle(soft(0.4)).lineLimit(1).contentTransition(.opacity)
                .layoutPriority(-1)
            Spacer(minLength: 0)
            if expanded {
                Text("⇧↩ new line").font(AethyrosFont.font(11)).foregroundStyle(soft(0.32)).lineLimit(1).transition(.opacity)
                    .layoutPriority(-1)
            }
            PermissionToggle(model: model, store: store, palette: palette, fg: fg, well: well)
            ContextGauge(model: model, store: store, palette: palette, fg: fg, well: well, reduced: reduced)
            attachButton
            if !workerVariants.isEmpty {
                ReasoningMenu(who: "Worker", model: store.model, variants: workerVariants, palette: palette, fg: fg, well: well)
            }
            if options.strategy == .aethyros && !brainVariants.isEmpty {
                ReasoningMenu(who: "Aethyros", model: AethyrosBrain.current, variants: brainVariants, palette: palette, fg: fg, well: well, gold: true)
                    .transition(.opacity)
            }
        }
        .padding(.horizontal, 12).padding(.top, 8).padding(.bottom, 12)
    }

    private func choose(_ item: ChatStrategy) {
        guard options.strategy != item else { return }
        withAnimation(AethyrosMotion.or(AethyrosMotion.slide, reduced: reduced)) { options.strategy = item; bump = item }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.14) { withAnimation(AethyrosMotion.hover) { bump = nil } }
    }

    private var canSend: Bool {
        !model.submitting && (!text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !model.attachments.isEmpty)
    }

    private var attachButton: some View {
        Button { pick() } label: {
            Image(systemName: "paperclip").font(.system(size: 12.5, weight: .semibold))
                .foregroundStyle(model.attachments.isEmpty ? soft(0.62) : palette.gold)
                .frame(width: 30, height: 26).background(Capsule().fill(well)).contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .help("Attach files, images or folders (or drop or paste them here)")
        .accessibilityLabel("Attach files")
    }

    private func pick() {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = true
        panel.canChooseDirectories = true
        panel.canChooseFiles = true
        panel.prompt = "Attach"
        panel.message = "Files go to the worker with your message: text is read, images and PDFs are shown to the model."
        if panel.runModal() == .OK { add(panel.urls) }
    }

    private func add(_ urls: [URL]) {
        let known = Set(model.attachments.map(\.url))
        let fresh = urls.filter { !known.contains($0) }.prefix(max(0, 16 - model.attachments.count)).map(ComposerAttachment.init)
        guard !fresh.isEmpty else { return }
        withAnimation(AethyrosMotion.or(AethyrosMotion.open, reduced: reduced)) { model.attachments += fresh }
        ownFocus &+= 1
    }

    private func send() async {
        guard canSend else { return }
        let message = text
        text = ""
        if !(await model.send(store, text: message, options: options)), text.isEmpty { text = message }
        ownFocus &+= 1
    }

    private func cancelLast() async {
        guard let last = model.activeChat?.shown.last else { return }
        model.select(last.id)
        await model.cancel(store)
    }
}
