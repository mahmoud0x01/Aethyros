import Charts
import SwiftUI

/// Foundation parses the blocks and inline spans together, so a table, heading, or code fence is never flattened into prose.
struct AethyrosReplyContent: View {
    let source: String
    let palette: AethyrosPalette
    var size: CGFloat = 15
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency

    private var frameTint: Color { Color(hex: palette.dark ? 0x244C60 : 0xC1E3ED) }
    private var frameShape: RoundedRectangle { RoundedRectangle(cornerRadius: 13, style: .continuous) }

    var body: some View {
        let document = ReplyDocument.parse(source)
        VStack(alignment: .leading, spacing: 9) {
            ForEach(document.blocks) { block in blockView(block) }
        }
        .textSelection(.enabled)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder private func blockView(_ block: ReplyDocument.Block) -> some View {
        switch block.kind {
        case .header(let level):
            prose(block.text, size: size + CGFloat(max(1, 7 - level * 2)), weight: .semibold)
                .accessibilityAddTraits(.isHeader)
        case .codeBlock(let language):
            let code = String(block.text.characters).trimmingCharacters(in: .newlines)
            if language?.lowercased() == "chart", let chart = ReplyChart(code) {
                chartView(chart)
            } else if language?.lowercased() == "mermaid", let diagram = ReplyFlowchart(code) {
                flowchart(diagram)
            } else {
                ScrollView(.horizontal) {
                    Text(code).font(.system(size: max(11, size - 2), design: .monospaced))
                        .fixedSize().padding(11)
                }
                .background { frameSurface }
                .accessibilityLabel(language.map { "\($0) code" } ?? "Code")
            }
        case .thematicBreak:
            Divider().overlay(palette.hairline)
        case .table:
            table(block)
        default:
            if block.quoted {
                prose(block.text, size: size).foregroundStyle(palette.muted)
                    .padding(.leading, 10)
                    .overlay(alignment: .leading) { Rectangle().fill(palette.hairline).frame(width: 2) }
            } else if let marker = block.marker {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(marker).font(AethyrosFont.font(size)).foregroundStyle(palette.muted)
                        .accessibilityHidden(true)
                    prose(block.text, size: size)
                }.padding(.leading, CGFloat(max(0, block.depth - 1)) * 14)
            } else {
                prose(block.text, size: size)
            }
        }
    }

    private func prose(_ text: AttributedString, size: CGFloat, weight: Font.Weight = .regular) -> some View {
        var styled = text
        for run in text.runs where run.inlinePresentationIntent?.contains(.code) == true {
            styled[run.range].font = .system(size: size - 1, design: .monospaced)
            styled[run.range].foregroundColor = palette.signal
        }
        return Text(styled).font(AethyrosFont.font(size, weight)).lineSpacing(4)
            .fixedSize(horizontal: false, vertical: true)
    }

    /// Keep a glass-style rim without a refractive layer that can intercept or blur the foreground.
    @ViewBuilder private var frameSurface: some View {
        let shape = frameShape
        if reduceTransparency {
            shape.fill(Color(hex: palette.dark ? 0x1B3543 : 0xE0EFF3))
                .overlay(shape.strokeBorder(frameTint))
        } else {
            shape.fill(LinearGradient(
                colors: [frameTint.opacity(palette.dark ? 0.62 : 0.72), frameTint.opacity(palette.dark ? 0.29 : 0.31)],
                startPoint: .topLeading, endPoint: .bottomTrailing
            ))
            .overlay {
                shape.strokeBorder(LinearGradient(
                    colors: [.white.opacity(palette.dark ? 0.26 : 0.9),
                             frameTint.opacity(palette.dark ? 0.48 : 0.8), palette.hairline],
                    startPoint: .topLeading, endPoint: .bottomTrailing
                ), lineWidth: 1)
            }
        }
    }

    private func table(_ block: ReplyDocument.Block) -> some View {
        let columns: [PresentationIntent.TableColumn] = if case .table(let columns) = block.kind { columns } else { [] }
        return ScrollView(.horizontal) {
            Grid(alignment: .leading, horizontalSpacing: 0, verticalSpacing: 0) {
                ForEach(block.rows.indices, id: \.self) { row in
                    GridRow {
                        ForEach(block.rows[row].cells.indices, id: \.self) { column in
                            let alignment: HorizontalAlignment = if !columns.indices.contains(column) { .leading } else {
                                switch columns[column].alignment {
                                case .right: .trailing
                                case .center: .center
                                default: .leading
                                }
                            }
                            prose(block.rows[row].cells[column], size: max(11, size - 1),
                                  weight: block.rows[row].header ? .semibold : .regular)
                                .multilineTextAlignment(alignment == .trailing ? .trailing : alignment == .center ? .center : .leading)
                                .padding(.horizontal, 12).padding(.vertical, 7)
                                .frame(minWidth: 76, maxWidth: 250, alignment: Alignment(horizontal: alignment, vertical: .center))
                                .gridColumnAlignment(alignment)
                        }
                    }
                    .background(block.rows[row].header ? frameTint.opacity(palette.dark ? 0.22 : 0.36) : .clear)
                    if row < block.rows.count - 1 { Divider().gridCellUnsizedAxes(.horizontal) }
                }
            }
            .clipShape(frameShape)
            .background { frameSurface }
        }
    }

    private func chartView(_ chart: ReplyChart) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            if let title = chart.title { Text(title).font(AethyrosFont.font(size, .semibold)) }
            Chart(Array(chart.data.enumerated()), id: \.offset) { _, point in
                if chart.type == .bar {
                    BarMark(x: .value("Category", point.label), y: .value("Value", point.value))
                } else {
                    LineMark(x: .value("Category", point.label), y: .value("Value", point.value)).symbol(.circle)
                }
            }
            .foregroundStyle(palette.signal)
            .chartForegroundStyleScale(range: [palette.signal])
            .chartXAxis {
                AxisMarks { _ in
                    AxisGridLine().foregroundStyle(palette.hairline)
                    AxisValueLabel().foregroundStyle(palette.muted)
                }
            }
            .chartYAxis {
                AxisMarks { _ in
                    AxisGridLine().foregroundStyle(palette.hairline)
                    AxisValueLabel().foregroundStyle(palette.muted)
                }
            }
            .frame(height: 180)
            .accessibilityLabel(chart.title ?? "Chart")
        }
        .padding(12)
        .background { frameSurface }
    }

    private func flowchart(_ chart: ReplyFlowchart) -> some View {
        let box = CGSize(width: 124, height: 46)
        let pitch = CGSize(width: 150, height: 74)
        let width = CGFloat(chart.columns) * pitch.width
        let height = CGFloat(chart.rows) * pitch.height
        func point(_ id: String) -> CGPoint {
            let cell = chart.positions[id] ?? .zero
            return CGPoint(x: (cell.x + 0.5) * pitch.width, y: (cell.y + 0.5) * pitch.height)
        }
        return ScrollView(.horizontal) {
            ZStack(alignment: .topLeading) {
                Canvas { context, _ in
                    for edge in chart.edges {
                        let from = point(edge.from), to = point(edge.to)
                        let dx = to.x - from.x, dy = to.y - from.y
                        let length = hypot(dx, dy)
                        guard length > 0 else { continue }
                        let x = dx / length, y = dy / length
                        let inset = min(box.width / 2 / max(abs(x), 0.0001), box.height / 2 / max(abs(y), 0.0001))
                        let tail = CGPoint(x: from.x + x * inset, y: from.y + y * inset)
                        let tip = CGPoint(x: to.x - x * inset, y: to.y - y * inset)
                        let path = Path { p in
                            p.move(to: tail); p.addLine(to: tip)
                            p.move(to: CGPoint(x: tip.x - x * 7 - y * 4, y: tip.y - y * 7 + x * 4))
                            p.addLine(to: tip)
                            p.addLine(to: CGPoint(x: tip.x - x * 7 + y * 4, y: tip.y - y * 7 - x * 4))
                        }
                        context.stroke(path, with: .color(palette.signal), lineWidth: 1.2)
                    }
                }
                .accessibilityHidden(true)
                ForEach(chart.nodes, id: \.id) { node in
                    Text(node.label).font(AethyrosFont.font(12, .medium)).multilineTextAlignment(.center)
                        .lineLimit(2).padding(.horizontal, 6)
                        .frame(width: box.width, height: box.height)
                        .background(palette.panel.opacity(0.84), in: RoundedRectangle(cornerRadius: 7))
                        .overlay(RoundedRectangle(cornerRadius: 7).strokeBorder(frameTint.opacity(0.65)))
                        .position(point(node.id))
                }
            }
            .frame(width: width, height: height)
            .background { frameSurface }
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Flowchart")
    }
}

private final class ReplyDocument {
    struct Row {
        let id: Int
        let header: Bool
        var cells: [AttributedString] = []
    }

    struct Block: Identifiable {
        let id: Int
        let kind: PresentationIntent.Kind
        var text = AttributedString()
        var rows: [Row] = []
        var quoted = false
        var marker: String?
        var depth = 0
    }

    var blocks: [Block] = []
    @MainActor private static let cache: NSCache<NSString, ReplyDocument> = {
        let cache = NSCache<NSString, ReplyDocument>()
        cache.countLimit = 160
        cache.totalCostLimit = 2_000_000
        return cache
    }()

    @MainActor static func parse(_ source: String) -> ReplyDocument {
        if let document = cache.object(forKey: source as NSString) { return document }
        let document = ReplyDocument()
        let text = (try? AttributedString(markdown: source)) ?? AttributedString(source)
        for run in text.runs {
            let components = run.presentationIntent?.components ?? []
            let leaf = components.first
            var value = AttributedString(text[run.range])
            if let link = run.link, !["https", "http", "mailto"].contains(link.scheme?.lowercased() ?? "") { value.link = nil }
            if let table = components.last(where: { if case .table = $0.kind { return true }; return false }),
               let row = components.first(where: { if case .tableRow = $0.kind { return true }; if case .tableHeaderRow = $0.kind { return true }; return false }),
               let leaf, case .tableCell(let column) = leaf.kind {
                if document.blocks.last?.id != table.identity { document.blocks.append(Block(id: table.identity, kind: table.kind)) }
                let index = document.blocks.count - 1
                if document.blocks[index].rows.last?.id != row.identity {
                    document.blocks[index].rows.append(Row(id: row.identity, header: row.kind == .tableHeaderRow))
                }
                let rowIndex = document.blocks[index].rows.count - 1
                while document.blocks[index].rows[rowIndex].cells.count <= column {
                    document.blocks[index].rows[rowIndex].cells.append(AttributedString())
                }
                document.blocks[index].rows[rowIndex].cells[column] += value
                continue
            }
            let id = leaf?.identity ?? 0
            if document.blocks.last?.id != id {
                var block = Block(id: id, kind: leaf?.kind ?? .paragraph)
                block.quoted = components.contains { $0.kind == .blockQuote }
                block.depth = components.filter { if case .listItem = $0.kind { return true }; return false }.count
                if let item = components.firstIndex(where: { if case .listItem = $0.kind { return true }; return false }),
                   case .listItem(let ordinal) = components[item].kind {
                    block.marker = components.dropFirst(item + 1).first?.kind == .orderedList ? "\(ordinal)." : "•"
                }
                document.blocks.append(block)
            }
            document.blocks[document.blocks.count - 1].text += value
        }
        if source.utf8.count <= 100_000 { cache.setObject(document, forKey: source as NSString, cost: source.utf8.count * 2) }
        return document
    }
}

private struct ReplyChart: Decodable {
    enum Kind: String, Decodable { case bar, line }
    struct Point: Decodable { let label: String; let value: Double }
    let type: Kind
    let title: String?
    let data: [Point]

    init?(_ source: String) {
        guard let value = try? JSONDecoder().decode(Self.self, from: Data(source.utf8)),
              (1...24).contains(value.data.count),
              Set(value.data.map(\.label)).count == value.data.count,
              value.data.allSatisfy({ !$0.label.isEmpty && $0.label.count <= 40 && $0.value.isFinite }) else { return nil }
        self = value
    }
}

private struct ReplyFlowchart {
    struct Node { let id: String; let label: String }
    struct Edge { let from: String; let to: String }
    let nodes: [Node]
    let edges: [Edge]
    let positions: [String: CGPoint]
    let columns: Int
    let rows: Int

    init?(_ source: String) {
        let lines = source.split(whereSeparator: \.isNewline).map { $0.trimmingCharacters(in: .whitespaces) }
        let heading = lines.first?.split(separator: " ") ?? []
        guard heading.count == 2, ["flowchart", "graph"].contains(String(heading[0])),
              ["TD", "TB", "LR"].contains(String(heading[1])), lines.count <= 28 else { return nil }
        let horizontal = heading[1] == "LR"
        let nodePattern = #/^([A-Za-z0-9_]+)(?:\[(.+)\]|\((.+)\)|\{(.+)\})?$/#
        var labels: [String: String] = [:]
        var order: [String] = []
        var edges: [Edge] = []
        for line in lines.dropFirst() where !line.hasPrefix("%%") && !line.isEmpty {
            let parts = line.trimmingCharacters(in: CharacterSet(charactersIn: ";")).components(separatedBy: "-->")
            var previous: String?
            for part in parts {
                guard let match = part.trimmingCharacters(in: .whitespaces).wholeMatch(of: nodePattern) else { return nil }
                let id = String(match.1)
                if labels[id] == nil { order.append(id); labels[id] = id }
                if let title = match.2 ?? match.3 ?? match.4 {
                    labels[id] = String(title.trimmingCharacters(in: CharacterSet(charactersIn: "\"")).prefix(80))
                }
                if let previous { edges.append(Edge(from: previous, to: id)) }
                previous = id
            }
        }
        guard !edges.isEmpty, (2...20).contains(order.count), edges.count <= 32 else { return nil }
        var remaining = Set(order)
        var levels: [[String]] = []
        while !remaining.isEmpty {
            let level = order.filter { id in remaining.contains(id) && !edges.contains { $0.to == id && remaining.contains($0.from) } }
            guard !level.isEmpty else { return nil }
            levels.append(level)
            remaining.subtract(level)
        }
        let breadth = levels.map(\.count).max() ?? 1
        self.nodes = order.map { Node(id: $0, label: labels[$0] ?? $0) }
        self.edges = edges
        columns = horizontal ? levels.count : breadth
        rows = horizontal ? breadth : levels.count
        positions = Dictionary(uniqueKeysWithValues: levels.enumerated().flatMap { depth, level in
            level.enumerated().map { index, id in
                let cross = CGFloat(index) + CGFloat(breadth - level.count) / 2
                return (id, horizontal ? CGPoint(x: CGFloat(depth), y: cross) : CGPoint(x: cross, y: CGFloat(depth)))
            }
        })
    }
}
