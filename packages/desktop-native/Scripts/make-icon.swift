// Renders the Aethyros app icon: the Aethyros mark (a hairline orbit, an A-shaped peak and a gold core) in gold on a
// charcoal squircle, following the macOS icon grid (824 pt body on a 1024 pt canvas). Same geometry as AethyrosMark in
// AethyrosTheme.swift (a 100-unit square, y down there and y up here).
//   swift Scripts/make-icon.swift <output.png>     (1024 × 1024)
import AppKit

let output = URL(fileURLWithPath: CommandLine.arguments[1])
let canvas = 1024.0
let gold = NSColor(red: 0xD4 / 255, green: 0xB2 / 255, blue: 0x6A / 255, alpha: 1)
let image = NSImage(size: NSSize(width: canvas, height: canvas), flipped: false) { _ in
    guard let context = NSGraphicsContext.current?.cgContext else { return false }
    let body = CGRect(x: 100, y: 100, width: 824, height: 824)
    let tile = CGPath(roundedRect: body, cornerWidth: 186, cornerHeight: 186, transform: nil)

    // Drop shadow under the tile, as macOS draws for app icons.
    context.saveGState()
    context.setShadow(offset: CGSize(width: 0, height: -12), blur: 28, color: NSColor.black.withAlphaComponent(0.35).cgColor)
    context.addPath(tile)
    context.setFillColor(NSColor(red: 0.055, green: 0.06, blue: 0.067, alpha: 1).cgColor)
    context.fillPath()
    context.restoreGState()

    context.saveGState()
    context.addPath(tile)
    context.clip()
    let space = CGColorSpace(name: CGColorSpace.sRGB)!
    // Charcoal, a little lighter at the top.
    let fill = CGGradient(colorsSpace: space, colors: [NSColor(red: 0.13, green: 0.135, blue: 0.15, alpha: 1).cgColor,
                                                       NSColor(red: 0.07, green: 0.075, blue: 0.085, alpha: 1).cgColor] as CFArray,
                          locations: [0, 1])!
    context.drawLinearGradient(fill, start: CGPoint(x: 512, y: 924), end: CGPoint(x: 512, y: 100), options: [])
    // A warm gold glow behind the core.
    let bloom = CGGradient(colorsSpace: space, colors: [gold.withAlphaComponent(0.22).cgColor, gold.withAlphaComponent(0).cgColor] as CFArray,
                           locations: [0, 1])!
    let center = CGPoint(x: 512, y: 512)
    context.drawRadialGradient(bloom, startCenter: center, startRadius: 0, endCenter: center, endRadius: 330, options: [])
    // A thin gold inner rim.
    context.addPath(CGPath(roundedRect: body.insetBy(dx: 10, dy: 10), cornerWidth: 176, cornerHeight: 176, transform: nil))
    context.setStrokeColor(gold.withAlphaComponent(0.28).cgColor)
    context.setLineWidth(3)
    context.strokePath()
    context.restoreGState()

    // The mark, 560 pt across: unit u maps the app's 100-unit square (y down) onto the icon (y up).
    let size = 560.0, origin = CGPoint(x: 512 - 280, y: 512 + 280)
    func u(_ x: Double, _ y: Double) -> CGPoint { CGPoint(x: origin.x + x * size / 100, y: origin.y - y * size / 100) }
    let line = 5.5 * size / 100
    context.setLineCap(.round)
    context.setLineJoin(.round)
    // Orbit, open at the top right (the app draws it from -35° to 235°, clockwise in a y-down space).
    context.setStrokeColor(gold.withAlphaComponent(0.55).cgColor)
    context.setLineWidth(line * 0.7)
    context.addArc(center: u(50, 54), radius: 38 * size / 100, startAngle: 35 * .pi / 180, endAngle: -235 * .pi / 180, clockwise: true)
    context.strokePath()
    // Peak.
    context.setStrokeColor(gold.cgColor)
    context.setLineWidth(line)
    context.move(to: u(24, 84))
    context.addLine(to: u(50, 12))
    context.addLine(to: u(76, 84))
    context.strokePath()
    // Core.
    let core = u(50, 54), r = 7.5 * size / 100
    context.setShadow(offset: .zero, blur: 36, color: gold.withAlphaComponent(0.9).cgColor)
    context.setFillColor(gold.cgColor)
    context.fillEllipse(in: CGRect(x: core.x - r, y: core.y - r, width: r * 2, height: r * 2))
    return true
}
guard let tiff = image.tiffRepresentation, let bitmap = NSBitmapImageRep(data: tiff),
      let png = bitmap.representation(using: .png, properties: [:]) else { fatalError("render failed") }
try png.write(to: output)
