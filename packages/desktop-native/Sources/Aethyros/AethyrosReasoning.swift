import SwiftUI

/// How hard each model reasons: the engine's model variants, which each provider exposes per model ("low",
/// "medium", "high", "max", ...). The worker and Aethyros's brain have their own level; each is kept per model, so
/// switching models brings back what you chose for that model. No choice keeps the model's default.
enum ReasoningLevel {
    private static let rank = ["none", "minimal", "low", "medium", "high", "xhigh", "max"]

    /// The provider's variants in a sensible order: the usual ladder first, anything else after it by name.
    static func ordered(_ names: [String]) -> [String] {
        names.sorted { a, b in
            let ra = rank.firstIndex(of: a.lowercased()) ?? rank.count, rb = rank.firstIndex(of: b.lowercased()) ?? rank.count
            return ra != rb ? ra < rb : a.localizedStandardCompare(b) == .orderedAscending
        }
    }

    static func title(_ name: String) -> String {
        ["xhigh": "Extra high", "max": "Max", "none": "None", "minimal": "Minimal"][name.lowercased()] ?? name.capitalizedFirst
    }

    private static func key(_ model: ModelReference) -> String { "aethyros.variant.\(model.providerID)|\(model.modelID)" }

    /// The level chosen for a model, if it still offers it.
    static func chosen(_ model: ModelReference?, among variants: [String]) -> String? {
        guard let model, let value = UserDefaults.standard.string(forKey: key(model)), variants.contains(value) else { return nil }
        return value
    }

    static func choose(_ value: String?, for model: ModelReference) {
        if let value { UserDefaults.standard.set(value, forKey: key(model)) } else { UserDefaults.standard.removeObject(forKey: key(model)) }
    }

    /// The variants a model offers, from the providers the engine has connected.
    @MainActor static func variants(_ model: ModelReference?, in store: SessionStore) -> [String] {
        guard let model else { return [] }
        return store.models.first { $0.reference == model }?.variants ?? []
    }
}

/// The reasoning level of one model, as a compact menu in the composer's bar.
struct ReasoningMenu: View {
    let who: String
    let model: ModelReference?
    let variants: [String]
    let palette: AethyrosPalette
    let fg: Color
    let well: Color
    var gold = false
    /// Bumped when a level is chosen, so the label refreshes.
    @State private var version = 0

    var body: some View {
        let current = ReasoningLevel.chosen(model, among: variants)
        Menu {
            Section(who == "Worker" ? "The worker's reasoning" : "Aethyros's reasoning") {
                Button { pick(nil) } label: { if current == nil { Label("Default", systemImage: "checkmark") } else { Text("Default") } }
                ForEach(variants, id: \.self) { name in
                    Button { pick(name) } label: {
                        if current == name { Label(ReasoningLevel.title(name), systemImage: "checkmark") } else { Text(ReasoningLevel.title(name)) }
                    }
                }
            }
        } label: {
            HStack(spacing: 5) {
                if gold { AethyrosMark(size: 11, ink: palette.gold) } else { Image(systemName: "brain").font(.system(size: 10.5, weight: .medium)) }
                Text(current.map(ReasoningLevel.title) ?? "Default").font(AethyrosFont.font(12, .medium))
                Image(systemName: "chevron.up.chevron.down").font(.system(size: 7.5, weight: .bold)).opacity(0.6)
            }
            .foregroundStyle(fg.opacity(0.72))
            .padding(.horizontal, 9).frame(height: 26)
            .background(Capsule().fill(well))
            .contentShape(Capsule())
            .id(version)
        }
        .menuStyle(.button).buttonStyle(.plain).menuIndicator(.hidden).fixedSize()
        .help("\(who) reasoning: how hard the model thinks before it answers (\(variants.map(ReasoningLevel.title).joined(separator: ", ")))")
        .accessibilityLabel("\(who) reasoning level")
    }

    private func pick(_ value: String?) {
        guard let model else { return }
        ReasoningLevel.choose(value, for: model)
        version += 1
    }
}
