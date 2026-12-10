import SwiftUI

/// The worker's plan: the to-do list it keeps with the engine's todowrite tool. In the chat it is a card where
/// the plan first appeared, updated in place as the worker ticks items off; while the turn runs, a pill above the
/// composer shows the progress and the item in hand and opens the whole list. Aethyros reads the plan too, and its
/// review shows on the card: reviewed, or changes suggested (its message to the worker sits in the chat).
struct PlanCard: View {
    let plan: DuoLive.Plan
    let live: Bool
    var reviews = 0
    var revised = false
    var compact = false
    let palette: AethyrosPalette
    let reduced: Bool
    @State private var more = false

    private var p: AethyrosPalette { palette }
    private var limit: Int { compact ? 14 : 8 }

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 16, style: .continuous)
        let shown = more || plan.items.count <= limit + 1 ? plan.items : Array(plan.items.prefix(limit))
        return VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 9) {
                ProgressRing(value: plan.items.isEmpty ? 0 : Double(plan.done) / Double(plan.items.count), color: p.gold, track: p.hairline,
                             width: 2.4, reduced: reduced)
                    .frame(width: 20, height: 20)
                VStack(alignment: .leading, spacing: 1) {
                    HStack(spacing: 6) {
                        Text("Plan").font(AethyrosFont.font(13.5, .semibold))
                        Text("\(plan.done) of \(plan.items.count)").font(AethyrosFont.font(12)).foregroundStyle(p.muted)
                            .contentTransition(.numericText())
                    }
                    if plan.carried { Text("Carried over from your last message").font(AethyrosFont.font(11)).foregroundStyle(p.faint) }
                }
                Spacer(minLength: 6)
                if plan.revisions > 0 {
                    Text(plan.revisions == 1 ? "Revised" : "Revised ×\(plan.revisions)").font(AethyrosFont.font(10.5, .semibold))
                        .foregroundStyle(p.muted).padding(.horizontal, 7).frame(height: 19).background(Capsule().fill(p.chip))
                }
                if reviews > 0 { reviewBadge }
            }
            .padding(.horizontal, 13).padding(.top, 11).padding(.bottom, 9)
            GeometryReader { geo in
                ZStack(alignment: .leading) {
                    Rectangle().fill(p.hairline)
                    Rectangle().fill(LinearGradient(colors: [p.gold.opacity(0.65), p.gold], startPoint: .leading, endPoint: .trailing))
                        .frame(width: plan.items.isEmpty ? 0 : geo.size.width * CGFloat(plan.done) / CGFloat(plan.items.count))
                }
            }
            .frame(height: 2)
            VStack(alignment: .leading, spacing: 2) {
                ForEach(shown) { item in PlanRow(item: item, live: live, palette: p, reduced: reduced) }
                if plan.items.count > shown.count || more {
                    Button(more ? "Show less" : "Show \(plan.items.count - shown.count) more") {
                        withAnimation(AethyrosMotion.or(more ? AethyrosMotion.close : AethyrosMotion.open, reduced: reduced)) { more.toggle() }
                    }
                    .buttonStyle(.plain).font(AethyrosFont.font(11.5, .medium)).foregroundStyle(p.muted).padding(.leading, 34).padding(.top, 4)
                }
            }
            .padding(.vertical, 8).padding(.horizontal, 6)
        }
        .background(shape.fill(p.card.opacity(p.dark ? 0.75 : 0.9)))
        .overlay(shape.strokeBorder(p.hairline, lineWidth: 1))
        .animation(AethyrosMotion.or(AethyrosMotion.rowIn, reduced: reduced), value: plan)
    }

    private var reviewBadge: some View {
        HStack(spacing: 5) {
            AethyrosMark(size: 11, ink: revised ? p.amber : p.gold)
            Text(revised ? "Aethyros suggested changes" : "Reviewed by Aethyros").font(AethyrosFont.font(10.5, .semibold))
        }
        .foregroundStyle(revised ? p.amber : p.signal)
        .padding(.horizontal, 8).frame(height: 20)
        .background(Capsule().fill((revised ? p.amber : p.gold).opacity(0.13)))
        .help(revised ? "Aethyros read the plan and told the worker what to change; its message is in the chat."
                      : "Aethyros read the plan against your request and the session and found nothing to change.")
    }
}

/// One item of the plan: done, in hand, waiting or dropped.
struct PlanRow: View {
    let item: DuoLive.Plan.Item
    let live: Bool
    let palette: AethyrosPalette
    let reduced: Bool
    private var p: AethyrosPalette { palette }
    private var doing: Bool { item.status == "in_progress" }

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            glyph.frame(width: 16, height: 16).alignmentGuide(.firstTextBaseline) { $0[VerticalAlignment.center] + 4.5 }
            Text(item.content)
                .font(AethyrosFont.font(13, doing ? .semibold : .regular))
                .foregroundStyle(item.status == "completed" ? p.muted : item.status == "cancelled" ? p.faint : p.ink.opacity(doing ? 1 : 0.86))
                .strikethrough(item.status == "cancelled", color: p.faint)
                .lineSpacing(2).fixedSize(horizontal: false, vertical: true)
                .shimmer(p.gold, active: doing && live && !reduced)
            Spacer(minLength: 4)
            if item.priority == "high" && item.status == "pending" {
                Text("High").font(AethyrosFont.font(9.5, .semibold)).foregroundStyle(p.amber)
                    .padding(.horizontal, 6).frame(height: 16).background(Capsule().fill(p.amber.opacity(0.13)))
            }
        }
        .padding(.horizontal, 8).padding(.vertical, 6)
        .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(doing ? p.gold.opacity(p.dark ? 0.1 : 0.08) : .clear))
    }

    @ViewBuilder private var glyph: some View {
        switch item.status {
        case "completed":
            ZStack {
                Circle().fill(p.gold)
                Image(systemName: "checkmark").font(.system(size: 8, weight: .heavy)).foregroundStyle(p.goldInk)
            }
            .transition(.scale(scale: 0.4).combined(with: .opacity))
        case "in_progress":
            ZStack {
                Circle().strokeBorder(p.gold.opacity(0.3), lineWidth: 1.6)
                Spinner(color: p.gold, active: live && !reduced)
            }
        case "cancelled":
            ZStack {
                Circle().strokeBorder(p.faint.opacity(0.6), lineWidth: 1.3)
                Rectangle().fill(p.faint.opacity(0.8)).frame(width: 8, height: 1.3)
            }
        default:
            Circle().strokeBorder(p.faint.opacity(0.75), lineWidth: 1.3)
        }
    }
}

/// The plan while the turn runs: a pill above the composer with the progress and the item in hand; it opens the list.
struct PlanPill: View {
    let plan: DuoLive.Plan
    var reviews = 0
    var revised = false
    let palette: AethyrosPalette
    let reduced: Bool
    /// The bar's width: the composer's, inset by its corner radius on both sides, so it sits centred and square above it.
    var width: CGFloat? = nil
    @State private var open = false
    private var p: AethyrosPalette { palette }

    var body: some View {
        Button { withAnimation(AethyrosMotion.or(open ? AethyrosMotion.close : AethyrosMotion.open, reduced: reduced)) { open.toggle() } } label: {
            HStack(spacing: 10) {
                ProgressRing(value: plan.items.isEmpty ? 0 : Double(plan.done) / Double(plan.items.count), color: p.gold, track: p.hairline,
                             width: 2.2, reduced: reduced)
                    .frame(width: 16, height: 16)
                Text("Plan").font(AethyrosFont.font(11.5, .semibold)).foregroundStyle(p.gold)
                Group {
                    if let current = plan.current {
                        Text(current.content).id(current.id).transition(.push(from: .bottom))
                    } else {
                        Text("All done")
                    }
                }
                .font(AethyrosFont.font(12)).foregroundStyle(p.muted).lineLimit(1).truncationMode(.tail)
                .frame(maxWidth: .infinity, alignment: .center)
                if revised { Circle().fill(p.amber).frame(width: 6, height: 6).help("Aethyros suggested changes to the plan") }
                Text("\(plan.done)/\(plan.items.count)").font(.system(size: 11.5, weight: .semibold, design: .rounded)).foregroundStyle(p.ink)
                    .monospacedDigit().contentTransition(.numericText())
                Image(systemName: "chevron.up").font(.system(size: 8.5, weight: .bold)).foregroundStyle(p.faint)
                    .rotationEffect(.degrees(open ? 180 : 0))
            }
            .padding(.horizontal, 12).frame(height: 32)
            .frame(width: width.map { max(260, $0) })
            .background(Capsule().fill(.ultraThinMaterial))
            .background(Capsule().fill(p.card.opacity(0.85)))
            .overlay(Capsule().strokeBorder(p.gold.opacity(0.28), lineWidth: 1))
            .shadow(color: p.shadow, radius: 12, y: 5)
            .contentShape(Capsule())
        }
        .buttonStyle(.plain)
        .popover(isPresented: $open, arrowEdge: .top) {
            PlanCard(plan: plan, live: true, reviews: reviews, revised: revised, compact: true, palette: p, reduced: reduced)
                .frame(width: 420).padding(10)
        }
        .animation(AethyrosMotion.or(AethyrosMotion.slide, reduced: reduced), value: plan.current?.id)
        .accessibilityLabel("Plan: \(plan.done) of \(plan.items.count) done")
    }
}

/// A ring that fills with progress.
struct ProgressRing: View {
    let value: Double
    let color: Color
    let track: Color
    var width: CGFloat = 2.4
    let reduced: Bool
    var body: some View {
        ZStack {
            Circle().stroke(track, lineWidth: width)
            Circle().trim(from: 0, to: max(0.001, min(1, value))).stroke(color, style: StrokeStyle(lineWidth: width, lineCap: .round))
                .rotationEffect(.degrees(-90))
        }
        .animation(AethyrosMotion.or(AethyrosMotion.open, reduced: reduced), value: value)
    }
}

/// A turning arc, for the item in hand.
struct Spinner: View {
    let color: Color
    let active: Bool
    var body: some View {
        TimelineView(.animation(minimumInterval: 1 / 30, paused: !active)) { context in
            let t = context.date.timeIntervalSinceReferenceDate
            Circle().trim(from: 0, to: 0.32).stroke(color, style: StrokeStyle(lineWidth: 1.8, lineCap: .round))
                .rotationEffect(.degrees(active ? t * 300 : 0))
                .padding(0.8)
        }
    }
}
