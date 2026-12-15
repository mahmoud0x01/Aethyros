import AppKit
import SwiftUI

// Aethyros visual language: charcoal and gold in dark mode, warm ivory and deep gold in light mode, SF Pro
// throughout, the wordmark set in wide-tracked capitals. Gold is the one accent: the selection, the send button, what
// Aethyros does. Amber and red keep their meaning (attention, failure).
struct AethyrosPalette {
    let dark: Bool
    var accent = UserDefaults.standard.string(forKey: AethyrosAccent.key) ?? ""
    private var custom: UInt32? { UInt32(accent, radix: 16) }
    var canvas: Color { dark ? Color(hex: 0x0E0F11) : Color(hex: 0xF5F1E8) }
    var panel: Color { dark ? Color(hex: 0x15171A) : Color(hex: 0xFAF7F0) }
    var card: Color { dark ? Color(hex: 0x1A1C20) : Color(hex: 0xFFFDF8) }
    var soft: Color { dark ? Color(hex: 0x202226) : Color(hex: 0xF7F3EA) }
    var chip: Color { dark ? Color(hex: 0x25272C) : Color(hex: 0xEEE8DC) }
    var ink: Color { dark ? Color(hex: 0xECE8E0) : Color(hex: 0x1C1B18) }
    var muted: Color { dark ? Color(hex: 0xA8A49C) : Color(hex: 0x6C665B) }
    var faint: Color { dark ? Color(hex: 0x77746D) : Color(hex: 0x9A9385) }
    var hairline: Color { dark ? gold.opacity(0.12) : Color(hex: 0x1C1B18).opacity(0.07) }
    /// The accent: AETHYROS gold. On ivory a deeper gold keeps text and strokes readable.
    var gold: Color { Color(hex: custom ?? (dark ? 0xD4B26A : 0xB8933F)) }
    var goldInk: Color { custom.map { AethyrosAccent.luminance($0) > 0.179 ? .black : .white } ?? Color(hex: 0x16181B) }
    /// The filled accent (selected pills, buttons, chips) and the ink on it.
    var lime: Color { gold }
    var limeInk: Color { goldInk }
    /// Accent for strokes and text on the page.
    var signal: Color {
        guard let custom else { return Color(hex: dark ? 0xD9B46C : 0x9C7A31) }
        return Color(hex: AethyrosAccent.readable(custom, dark: dark))
    }
    var alert: Color { Color(hex: 0xE5484D) }
    var amber: Color { dark ? Color(hex: 0xE3A548) : Color(hex: 0xC9822A) }
    var shadow: Color { dark ? .black.opacity(0.4) : Color(hex: 0x1C1B18).opacity(0.07) }
}

enum AethyrosAccent {
    static let key = "aethyros.accent"
    static let presets: [(String, String)] = [("Gold", ""), ("Sky", "70B8F4"), ("Jade", "65CFAB"),
                                              ("Lavender", "B7A2EF"), ("Rose", "F08EA9"), ("Copper", "E49763")]

    static func luminance(_ hex: UInt32) -> Double {
        let channels = [16, 8, 0].map { Double((hex >> $0) & 255) / 255 }
        let linear = channels.map { $0 <= 0.04045 ? $0 / 12.92 : pow(($0 + 0.055) / 1.055, 2.4) }
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]
    }

    static func readable(_ hex: UInt32, dark: Bool) -> UInt32 {
        let background = luminance(dark ? 0x1A1C20 : 0xF5F1E8)
        let channels = [16, 8, 0].map { Double((hex >> $0) & 255) }
        for step in 0...20 {
            let amount = Double(step) / 20
            let mix = channels.reduce(UInt32(0)) { ($0 << 8) | UInt32(($1 * (1 - amount) + (dark ? 255 : 0) * amount).rounded()) }
            let value = luminance(mix)
            if (max(background, value) + 0.05) / (min(background, value) + 0.05) >= 4.5 { return mix }
        }
        return dark ? 0xFFFFFF : 0x000000
    }
}

extension Color {
    init(hex: UInt32, opacity: Double = 1) {
        self.init(.sRGB, red: Double((hex >> 16) & 0xFF) / 255, green: Double((hex >> 8) & 0xFF) / 255,
                  blue: Double(hex & 0xFF) / 255, opacity: opacity)
    }
}

/// SF Pro, the system face, as in the Aethyros reference. `wordmark` is the wide-tracked capital setting of the name.
enum AethyrosFont {
    static func font(_ size: CGFloat, _ weight: Font.Weight = .regular) -> Font {
        let key = "\(size)|\(weight)"
        if let hit = cache[key] { return hit }
        let font = Font.system(size: size, weight: weight)
        cache[key] = font
        return font
    }
    nonisolated(unsafe) private static var cache: [String: Font] = [:]
}

/// AETHYROS in gold capitals, tracked wide, with the small-caps line beneath when asked for.
struct Wordmark: View {
    var size: CGFloat = 17
    var tagline = false
    let palette: AethyrosPalette

    var body: some View {
        VStack(alignment: tagline ? .center : .leading, spacing: size * 0.45) {
            Text("AETHYROS").font(.system(size: size, weight: .medium)).tracking(size * 0.32).foregroundStyle(palette.gold)
                .accessibilityLabel("Aethyros")
            if tagline {
                Text("COGNITIVE INTELLIGENCE ARCHITECTURE").font(.system(size: max(9, size * 0.36), weight: .medium))
                    .tracking(size * 0.06).foregroundStyle(palette.muted)
            }
        }
    }
}

// MARK: - Dot-matrix numerals

/// Digits drawn as a 5×7 grid of round dots, the way main_x sets its figures. Vector, so it stays crisp and costs a
/// handful of ellipses per glyph.
struct DotMatrix: View {
    let text: String
    var dot: CGFloat = 3
    var color: Color = .primary
    var dim: Color? = nil

    private static let glyphs: [Character: [String]] = [
        "0": ["01110", "10001", "10001", "10001", "10001", "10001", "01110"],
        "1": ["00100", "01100", "00100", "00100", "00100", "00100", "01110"],
        "2": ["01110", "10001", "00001", "00010", "00100", "01000", "11111"],
        "3": ["11110", "00001", "00001", "01110", "00001", "00001", "11110"],
        "4": ["00010", "00110", "01010", "10010", "11111", "00010", "00010"],
        "5": ["11111", "10000", "11110", "00001", "00001", "10001", "01110"],
        "6": ["00110", "01000", "10000", "11110", "10001", "10001", "01110"],
        "7": ["11111", "00001", "00010", "00100", "01000", "01000", "01000"],
        "8": ["01110", "10001", "10001", "01110", "10001", "10001", "01110"],
        "9": ["01110", "10001", "10001", "01111", "00001", "00010", "01100"],
        ".": ["0", "0", "0", "0", "0", "0", "1"],
        ":": ["0", "0", "1", "0", "1", "0", "0"],
        "/": ["00001", "00010", "00010", "00100", "01000", "01000", "10000"],
        "%": ["11001", "11010", "00010", "00100", "01000", "01011", "10011"],
        "-": ["000", "000", "000", "111", "000", "000", "000"],
        "k": ["10000", "10000", "10010", "10100", "11000", "10100", "10010"],
        " ": ["00", "00", "00", "00", "00", "00", "00"],
    ]

    private var layout: (width: CGFloat, glyphs: [(Character, CGFloat)]) {
        var x: CGFloat = 0
        var placed: [(Character, CGFloat)] = []
        for character in text {
            let columns = CGFloat(Self.glyphs[character]?.first?.count ?? 5)
            placed.append((character, x))
            x += columns * dot * 1.6 + dot * 1.4
        }
        return (max(0, x - dot * 1.4), placed)
    }

    var body: some View {
        let layout = layout
        Canvas { context, _ in
            for (character, origin) in layout.glyphs {
                guard let rows = Self.glyphs[character] else { continue }
                for (row, pattern) in rows.enumerated() {
                    for (column, bit) in pattern.enumerated() {
                        let rect = CGRect(x: origin + CGFloat(column) * dot * 1.6, y: CGFloat(row) * dot * 1.6, width: dot, height: dot)
                        if bit == "1" { context.fill(Path(ellipseIn: rect), with: .color(color)) }
                        else if let dim, character != " " { context.fill(Path(ellipseIn: rect.insetBy(dx: dot * 0.3, dy: dot * 0.3)), with: .color(dim)) }
                    }
                }
            }
        }
        .frame(width: layout.width, height: dot * 1.6 * 6 + dot)
        .accessibilityElement().accessibilityLabel(text)
    }
}

// MARK: - Logo

/// The Aethyros mark: a hairline orbit open at the top right, an A-shaped peak rising through it, and a gold core
/// where the two meet. Drawn as vector strokes, so it stays crisp at every size.
struct AethyrosMark: View {
    var size: CGFloat = 28
    var ink: Color = Color(hex: 0xD4B26A)
    var core: Color? = nil

    var body: some View {
        Canvas { context, canvas in
            let s = canvas.width / 100
            let line = max(1, 5.5 * s)
            var orbit = Path()
            orbit.addArc(center: CGPoint(x: 50 * s, y: 54 * s), radius: 38 * s, startAngle: .degrees(-35), endAngle: .degrees(235), clockwise: false)
            context.stroke(orbit, with: .color(ink.opacity(0.55)), style: StrokeStyle(lineWidth: line * 0.7, lineCap: .round))
            var peak = Path()
            peak.move(to: CGPoint(x: 24 * s, y: 84 * s))
            peak.addLine(to: CGPoint(x: 50 * s, y: 12 * s))
            peak.addLine(to: CGPoint(x: 76 * s, y: 84 * s))
            context.stroke(peak, with: .color(ink), style: StrokeStyle(lineWidth: line, lineCap: .round, lineJoin: .round))
            let r = 7.5 * s
            context.fill(Path(ellipseIn: CGRect(x: 50 * s - r, y: 54 * s - r, width: r * 2, height: r * 2)), with: .color(core ?? ink))
        }
        .frame(width: size, height: size)
        .accessibilityLabel("Aethyros")
    }
}

// MARK: - Liquid glass

/// The liquid-glass settings from the ExodeUI converter reference: Bubble material, Squircle bezel,
/// refraction 1.50, dispersion 0.57. The lensing itself is the system's Liquid Glass (macOS 26), which the window
/// server renders on the GPU; the bezel light and the RGB dispersion fringe are drawn here as vector strokes derived
/// from the same numbers, so they stay crisp at every size and cost nothing per frame once rendered.
struct GlassSpec {
    var refraction: CGFloat = 1.50
    var dispersion: CGFloat = 0.57
    /// Squircle bezel y = ⁴√(1 − (1 − x)⁴): steep rise, early flat. Its visible width grows with the index.
    var bezel: CGFloat { 10 * (refraction - 1) }
    /// Fringe offset between the red and blue sampling indices.
    var fringe: CGFloat { dispersion * 1.4 }
    static let bubble = GlassSpec()
}

struct GlassRim<S: InsettableShape>: View {
    let shape: S
    var spec = GlassSpec.bubble
    var dark = false
    var strength: Double = 1

    var body: some View {
        ZStack {
            // Bezel light: the squircle profile rises fast, so the light gathers in a narrow band at the edge.
            shape.inset(by: spec.bezel / 2)
                .stroke(LinearGradient(stops: [.init(color: .white.opacity(dark ? 0.30 : 0.75), location: 0),
                                               .init(color: .white.opacity(0.0), location: 0.42),
                                               .init(color: .white.opacity(0.0), location: 0.70),
                                               .init(color: .white.opacity(dark ? 0.12 : 0.35), location: 1)],
                                        startPoint: .top, endPoint: .bottom), lineWidth: spec.bezel)
                .blur(radius: spec.bezel * 0.35)
                .blendMode(.plusLighter)
                .opacity(0.55 * strength)
            // Dispersion: the red and blue channels refract by slightly different amounts, so the rim splits.
            shape.inset(by: 0.6).stroke(Color(red: 1, green: 0.25, blue: 0.35).opacity(0.5 * spec.dispersion * strength), lineWidth: 1)
                .offset(x: spec.fringe, y: spec.fringe * 0.6).blendMode(.plusLighter)
            shape.inset(by: 0.6).stroke(Color(red: 0.2, green: 0.75, blue: 1).opacity(0.5 * spec.dispersion * strength), lineWidth: 1)
                .offset(x: -spec.fringe, y: -spec.fringe * 0.6).blendMode(.plusLighter)
            // Specular edge, brightest where the light hits.
            shape.inset(by: 0.5)
                .stroke(LinearGradient(colors: [.white.opacity(dark ? 0.55 : 0.95), .white.opacity(dark ? 0.06 : 0.25), .white.opacity(dark ? 0.25 : 0.6)],
                                       startPoint: .topLeading, endPoint: .bottomTrailing), lineWidth: 1)
                .opacity(strength)
        }
        .clipShape(shape)
        .drawingGroup()
        .allowsHitTesting(false)
    }
}

extension View {
    /// Bubble glass: the system lens, a light tint and the rim above.
    func aethyrosGlass<S: InsettableShape>(_ shape: S, tint: Color? = nil, dark: Bool, interactive: Bool = false) -> some View {
        let base: Glass = interactive ? .clear.interactive() : .clear
        return self
            .glassEffect(tint.map { base.tint($0) } ?? base, in: shape)
            .overlay { GlassRim(shape: shape, dark: dark) }
    }
}

// MARK: - Motion (anim_1 curves)

enum AethyrosMotion {
    /// Dock opening and the active pill's settle: a short overshoot.
    static let open = Animation.timingCurve(0.3, 1.18, 0.5, 1, duration: 0.45)
    static let close = Animation.timingCurve(0.5, 0, 0.2, 1, duration: 0.36)
    static let slide = Animation.timingCurve(0.3, 1.1, 0.4, 1, duration: 0.42)
    static let crossfade = Animation.easeInOut(duration: 0.35)
    static let rowIn = Animation.timingCurve(0.22, 1, 0.36, 1, duration: 0.45)
    static let hover = Animation.timingCurve(0.3, 0, 0.2, 1, duration: 0.14)

    static func or(_ animation: Animation, reduced: Bool) -> Animation { reduced ? .easeOut(duration: 0.12) : animation }
}

/// The anim_1 sliding selection: a solid pill and a blurred copy that trails it and fades, which reads as motion blur.
struct SlidingPill: View {
    let fill: AnyShapeStyle
    let trail: Bool
    @State private var smear = 0.0

    var body: some View {
        ZStack {
            Capsule().fill(fill).blur(radius: 7).opacity(smear)
            Capsule().fill(fill)
        }
        .onChange(of: trail) { _, _ in
            smear = 0.8
            withAnimation(.easeOut(duration: 0.2)) { smear = 0 }
        }
    }
}
