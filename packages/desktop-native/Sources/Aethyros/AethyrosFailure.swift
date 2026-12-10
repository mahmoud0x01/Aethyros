import AppKit
import SwiftUI

/// A model call that failed, as a card in the chat: what went wrong in plain words, who failed (the worker or
/// Aethyros's brain), the provider, model and HTTP status, what to do about it, the provider's own message on request,
/// and the ways out: try the message again, pick another model, or open Settings for a key.
struct FailureCard: View {
    let failure: DuoLive.Failure
    /// The turn is over: the ways out apply.
    let final: Bool
    let palette: AethyrosPalette
    let reduced: Bool
    var retry: (() -> Void)? = nil
    var changeModel: (() -> Void)? = nil
    var settings: (() -> Void)? = nil
    @State private var details = false
    @State private var copied = false

    private var p: AethyrosPalette { palette }
    /// Transient failures (a retry is coming, a busy provider) read as a warning, the rest as an error.
    private var tint: Color { failure.retrying ? p.amber : p.alert }

    static func symbol(_ kind: String) -> String {
        ["auth": "key.fill", "quota": "creditcard", "rate_limit": "hourglass", "overloaded": "server.rack",
         "network": "wifi.exclamationmark", "context": "text.badge.xmark", "model": "cube.transparent",
         "output_length": "scissors", "aborted": "stop.circle"][kind] ?? "exclamationmark.triangle"
    }

    static func advice(_ kind: String) -> String {
        switch kind {
        case "auth": return "Check this provider's API key in Settings → Providers, or pick another model."
        case "quota": return "The account has run out of credit or quota. Top it up, or pick another model."
        case "rate_limit": return "The provider wants fewer requests. Wait a moment and try again, or switch models."
        case "overloaded": return "The provider is busy or down. Try again in a minute, or pick another model."
        case "network": return "Check the connection, or whether the provider is reachable."
        case "context": return "This chat no longer fits the model's context. Start a new chat, or pick a model with a larger window."
        case "model": return "The provider no longer offers this model. Pick another one."
        case "output_length": return "The reply ran past the model's output limit. Ask it to continue, or for something shorter."
        case "aborted": return "The run was stopped before it finished."
        default: return "Try again, or pick another model."
        }
    }

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 16, style: .continuous)
        VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .top, spacing: 11) {
                Image(systemName: Self.symbol(failure.kind)).font(.system(size: 13, weight: .semibold)).foregroundStyle(tint)
                    .frame(width: 32, height: 32)
                    .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(tint.opacity(0.14)))
                VStack(alignment: .leading, spacing: 4) {
                    Text(failure.title).font(AethyrosFont.font(14, .semibold)).fixedSize(horizontal: false, vertical: true)
                    HStack(spacing: 6) {
                        Text(failure.who == "aethyros" ? "Aethyros's brain" : "The worker").font(AethyrosFont.font(11.5, .medium)).foregroundStyle(p.muted)
                        ForEach(facts, id: \.self) { fact in
                            Text(fact).font(.system(size: 10.5, weight: .medium, design: .monospaced)).foregroundStyle(p.muted)
                                .padding(.horizontal, 6).frame(height: 18).background(Capsule().fill(p.chip))
                        }
                    }
                }
                Spacer(minLength: 0)
            }
            if failure.retrying {
                HStack(spacing: 7) {
                    Spinner(color: p.amber, active: !reduced).frame(width: 12, height: 12)
                    Text("Retrying in a moment…").font(AethyrosFont.font(12.5)).foregroundStyle(p.muted)
                }
            } else {
                Text(Self.advice(failure.kind)).font(AethyrosFont.font(12.5)).foregroundStyle(p.muted).lineSpacing(2)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if !failure.message.isEmpty && details {
                ScrollView {
                    Text(failure.message).font(.system(size: 11, design: .monospaced)).foregroundStyle(p.ink.opacity(0.8))
                        .textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading)
                }
                .frame(maxHeight: 150)
                .padding(10)
                .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(p.chip.opacity(0.7)))
                .transition(.aethyrosRow(reduced: reduced))
            }
            HStack(spacing: 8) {
                if final && !failure.retrying {
                    if let retry {
                        button("Try again", symbol: "arrow.clockwise", primary: true, run: retry)
                    }
                    if failure.kind == "auth", let settings {
                        button("Open Settings", symbol: "gearshape", run: settings)
                    }
                    if let changeModel, failure.kind != "aborted" {
                        button("Change model", symbol: "arrow.triangle.swap", run: changeModel)
                    }
                }
                Spacer(minLength: 0)
                if !failure.message.isEmpty {
                    if details {
                        Button {
                            NSPasteboard.general.clearContents()
                            NSPasteboard.general.setString(failure.message, forType: .string)
                            copied = true
                            DispatchQueue.main.asyncAfter(deadline: .now() + 1.4) { copied = false }
                        } label: {
                            Label(copied ? "Copied" : "Copy", systemImage: copied ? "checkmark" : "doc.on.doc")
                        }
                        .buttonStyle(.plain).font(AethyrosFont.font(11.5, .medium)).foregroundStyle(p.muted)
                    }
                    Button(details ? "Hide details" : "Show details") {
                        withAnimation(AethyrosMotion.or(details ? AethyrosMotion.close : AethyrosMotion.open, reduced: reduced)) { details.toggle() }
                    }
                    .buttonStyle(.plain).font(AethyrosFont.font(11.5, .medium)).foregroundStyle(p.muted)
                }
            }
        }
        .padding(13)
        .background(shape.fill(tint.opacity(p.dark ? 0.08 : 0.055)))
        .overlay(shape.strokeBorder(tint.opacity(0.38), lineWidth: 1))
    }

    private var facts: [String] {
        var out: [String] = []
        if let status = failure.status { out.append("HTTP \(status)") }
        if !failure.provider.isEmpty { out.append(failure.provider) }
        if !failure.model.isEmpty { out.append(failure.model.split(separator: "/").last.map(String.init) ?? failure.model) }
        return out
    }

    private func button(_ title: String, symbol: String, primary: Bool = false, run: @escaping () -> Void) -> some View {
        Button(action: run) {
            HStack(spacing: 5) {
                Image(systemName: symbol).font(.system(size: 10.5, weight: .semibold))
                Text(title).font(AethyrosFont.font(12.5, .medium))
            }
            .foregroundStyle(primary ? p.goldInk : p.ink)
            .padding(.horizontal, 11).frame(height: 27)
            .background(Capsule().fill(primary ? p.gold : p.chip))
        }
        .buttonStyle(.plain)
    }
}

/// The engine retrying a provider call by itself: one quiet line with a countdown.
struct RetryLine: View {
    let retry: DuoLive.Retry
    let palette: AethyrosPalette
    let reduced: Bool
    private var p: AethyrosPalette { palette }

    var body: some View {
        TimelineView(.periodic(from: .now, by: 1)) { context in
            let left = retry.next.map { max(0, Int($0.timeIntervalSince(context.date).rounded())) }
            HStack(spacing: 8) {
                Image(systemName: "hourglass").font(.system(size: 11, weight: .semibold)).foregroundStyle(p.amber)
                    .symbolEffect(.pulse, isActive: !reduced)
                Text(retry.title.isEmpty ? "The provider failed" : retry.title).font(AethyrosFont.font(12.5, .medium)).foregroundStyle(p.ink.opacity(0.85))
                Text("·").foregroundStyle(p.faint)
                Text(left.map { $0 > 0 ? "retrying in \($0) s (attempt \(retry.attempt))" : "retrying now (attempt \(retry.attempt))" }
                     ?? "retrying (attempt \(retry.attempt))")
                    .font(AethyrosFont.font(12)).foregroundStyle(p.muted).contentTransition(.numericText())
            }
            .help(retry.message)
        }
        .padding(.horizontal, 11).frame(height: 30)
        .background(Capsule().fill(p.amber.opacity(0.1)))
        .overlay(Capsule().strokeBorder(p.amber.opacity(0.3), lineWidth: 1))
    }
}
