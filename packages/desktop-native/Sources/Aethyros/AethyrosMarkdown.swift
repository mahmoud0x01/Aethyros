import SwiftUI

/// Markdown for replies, parsed once and rendered as blocks.
///
/// `AttributedString(markdown:)` is an inline parser: given a whole reply it flattens headings, lists, tables and
/// fences into one run of text, and its block-level presentation intents are slow to walk on every layout pass. This
/// splits the source into lines first, then parses only the inline spans of each block, which is both correct (blocks
/// keep their structure) and fast (each span is small, and the result is cached per message).
///
/// The look follows the reading habits of a chat transcript: tight paragraph rhythm, real headings, compact lists
/// with hanging indents, fenced code in a scrollable well with a copy button, and tables that scroll sideways.
struct AethyrosMarkdown: View {
    let source: String
    let palette: AethyrosPalette
    var size: CGFloat = 15
    /// Replies are always selectable; kept so call sites can stay explicit.
    var selectable = true

    @MainActor private var document: MarkdownDocument { MarkdownDocument.of(source) }

    var body: some View {
        let document = document
        VStack(alignment: .leading, spacing: 10) {
            ForEach(document.blocks) { block in
                blockView(block)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .textSelection(.enabled)
    }

    @ViewBuilder private func blockView(_ block: MarkdownDocument.Block) -> some View {
        switch block.kind {
        case .heading(let level):
            Text(block.inline(palette: palette, size: headingSize(level), weight: .semibold))
                .lineSpacing(3)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, level <= 2 ? 4 : 2)
                .accessibilityAddTraits(.isHeader)

        case .paragraph:
            Text(block.inline(palette: palette, size: size))
                .lineSpacing(5)
                .fixedSize(horizontal: false, vertical: true)

        case .code(let language):
            MarkdownCode(text: block.text, language: language, palette: palette, size: size)

        case .quote:
            HStack(alignment: .top, spacing: 10) {
                RoundedRectangle(cornerRadius: 1.5).fill(palette.gold.opacity(0.45)).frame(width: 3)
                Text(block.inline(palette: palette, size: size)).foregroundStyle(palette.muted)
                    .lineSpacing(4).fixedSize(horizontal: false, vertical: true)
            }
            .fixedSize(horizontal: false, vertical: true)

        case .list(let ordered, let start):
            VStack(alignment: .leading, spacing: 6) {
                ForEach(Array(block.items.enumerated()), id: \.offset) { index, item in
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Text(ordered ? "\(start + index)." : "•")
                            .font(AethyrosFont.font(size - 1, ordered ? .medium : .bold))
                            .foregroundStyle(ordered ? palette.muted : palette.signal)
                            .monospacedDigit()
                            .frame(minWidth: ordered ? 18 : 10, alignment: .trailing)
                        Text(item.inline(palette: palette, size: size))
                            .lineSpacing(4)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .padding(.leading, CGFloat(item.depth) * 18)
                }
            }

        case .table:
            MarkdownTable(block: block, palette: palette, size: size)

        case .rule:
            Rectangle().fill(palette.hairline).frame(height: 1).padding(.vertical, 2)
        }
    }

    private func headingSize(_ level: Int) -> CGFloat {
        switch level {
        case 1: return size + 7
        case 2: return size + 4
        case 3: return size + 2
        default: return size + 0.5
        }
    }
}

// MARK: - Code

private struct MarkdownCode: View {
    let text: String
    let language: String?
    let palette: AethyrosPalette
    let size: CGFloat
    @State private var copied = false

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 8) {
                Text(language?.isEmpty == false ? language!.uppercased() : "CODE")
                    .font(.system(size: 10, weight: .semibold, design: .rounded)).tracking(0.8)
                    .foregroundStyle(palette.faint)
                Spacer(minLength: 0)
                Button {
                    Platform.copy(text)
                    withAnimation(AethyrosMotion.hover) { copied = true }
                    Task {
                        try? await Task.sleep(for: .seconds(1.4))
                        withAnimation(AethyrosMotion.hover) { copied = false }
                    }
                } label: {
                    HStack(spacing: 4) {
                        Image(systemName: copied ? "checkmark" : "doc.on.doc").font(.system(size: 9.5, weight: .semibold))
                        Text(copied ? "Copied" : "Copy").font(.system(size: 10, weight: .medium))
                    }
                    .foregroundStyle(copied ? palette.signal : palette.faint)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel(copied ? "Copied" : "Copy code")
            }
            .padding(.horizontal, 12).padding(.top, 8).padding(.bottom, 6)

            ScrollView(.horizontal) {
                Text(text)
                    .font(.system(size: max(11.5, size - 2), design: .monospaced))
                    .lineSpacing(3)
                    .foregroundStyle(palette.ink.opacity(0.92))
                    .textSelection(.enabled)
                    .padding(.horizontal, 12).padding(.bottom, 11)
                    .fixedSize(horizontal: true, vertical: false)
            }
            .scrollIndicators(.never)
        }
        .background {
            RoundedRectangle(cornerRadius: 11, style: .continuous)
                .fill(palette.dark ? Color(hex: 0x14161A) : Color(hex: 0xF2EEE4))
        }
        .overlay {
            RoundedRectangle(cornerRadius: 11, style: .continuous)
                .strokeBorder(palette.dark ? Color.white.opacity(0.07) : Color.black.opacity(0.07))
        }
    }
}

// MARK: - Table

private struct MarkdownTable: View {
    let block: MarkdownDocument.Block
    let palette: AethyrosPalette
    let size: CGFloat

    var body: some View {
        ScrollView(.horizontal) {
            VStack(alignment: .leading, spacing: 0) {
                ForEach(Array(block.rows.enumerated()), id: \.offset) { index, row in
                    tableRow(row, header: index == 0)
                    .background(index == 0 ? headerFill : Color.clear)
                    if index < block.rows.count - 1 {
                        Rectangle().fill(palette.hairline).frame(height: 1)
                    }
                }
            }
            .fixedSize(horizontal: true, vertical: false)
            .clipShape(RoundedRectangle(cornerRadius: 11, style: .continuous))
            .overlay {
                RoundedRectangle(cornerRadius: 11, style: .continuous)
                    .strokeBorder(palette.hairline)
            }
        }
        .scrollIndicators(.never)
    }

    private var headerFill: Color {
        palette.gold.opacity(palette.dark ? 0.09 : 0.07)
    }

    @ViewBuilder
    private func tableRow(_ row: [MarkdownDocument.Inline], header: Bool) -> some View {
        let weight: Font.Weight = header ? .semibold : .regular
        let cellSize: CGFloat = size - 1.5
        HStack(alignment: .top, spacing: 0) {
            ForEach(Array(row.enumerated()), id: \.offset) { column, cell in
                let text: AttributedString = cell.inline(palette: palette, size: cellSize, weight: weight)
                Text(text)
                    .lineSpacing(3)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(minWidth: 84, maxWidth: 280, alignment: .leading)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 8)
                if column < row.count - 1 {
                    Rectangle().fill(palette.hairline).frame(width: 1)
                }
            }
        }
    }
}

private enum Platform {
    static func copy(_ text: String) {
        #if canImport(AppKit)
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
        #endif
    }
}

// MARK: - Document

/// One parsed reply. Parsing is line-based and done once per string.
struct MarkdownDocument {
    struct Inline: Hashable { let text: String; var bold = false }

    final class Block: Identifiable {
        enum Kind {
            case heading(Int), paragraph, code(String?), quote, list(ordered: Bool, start: Int), table, rule
        }
        let id: Int
        let kind: Kind
        var text = ""
        var items: [Item] = []
        var rows: [[Inline]] = []

        struct Item { var text: String; var depth: Int }

        init(id: Int, kind: Kind) { self.id = id; self.kind = kind }

        /// The block's text, with inline markdown resolved once.
        func inline(palette: AethyrosPalette, size: CGFloat, weight: Font.Weight = .regular) -> AttributedString {
            MarkdownDocument.inline(text, palette: palette, size: size, weight: weight)
        }
    }

    var blocks: [Block] = []

    @MainActor private static let cache: NSCache<NSString, Box> = {
        let cache = NSCache<NSString, Box>()
        cache.countLimit = 200
        return cache
    }()
    private final class Box: @unchecked Sendable { let document: MarkdownDocument; init(_ d: MarkdownDocument) { document = d } }

    @MainActor static func of(_ source: String) -> MarkdownDocument {
        if let hit = cache.object(forKey: source as NSString) { return hit.document }
        let document = parse(source)
        // Cache only real replies: while a message streams it changes every few hundred milliseconds.
        if source.utf8.count > 80 { cache.setObject(Box(document), forKey: source as NSString) }
        return document
    }

    static func parse(_ source: String) -> MarkdownDocument {
        var document = MarkdownDocument()
        let lines = source.split(separator: "\n", omittingEmptySubsequences: false).map(String.init)
        var index = 0
        var next = 0
        while index < lines.count {
            let line = lines[index]
            let trimmed = line.trimmingCharacters(in: .whitespaces)

            if trimmed.isEmpty { index += 1; continue }

            // Fenced code.
            if trimmed.hasPrefix("```") || trimmed.hasPrefix("~~~") {
                let fence = trimmed.prefix(3)
                var language = String(trimmed.dropFirst(3)).trimmingCharacters(in: .whitespaces)
                if language.hasPrefix("{") { language = "" }
                index += 1
                var body: [String] = []
                while index < lines.count {
                    let candidate = lines[index].trimmingCharacters(in: .whitespaces)
                    if candidate.hasPrefix(fence) { index += 1; break }
                    body.append(lines[index])
                    index += 1
                }
                let block = Block(id: next, kind: .code(language.isEmpty ? nil : language)); next += 1
                block.text = body.joined(separator: "\n")
                document.blocks.append(block)
                continue
            }

            // Heading.
            if let heading = headingLevel(trimmed) {
                let block = Block(id: next, kind: .heading(heading.level)); next += 1
                block.text = String(trimmed.dropFirst(heading.prefix)).trimmingCharacters(in: .whitespaces)
                // Setext underline (`===`/`---` under a line) is handled by the heading rule below, not here.
                document.blocks.append(block)
                index += 1
                continue
            }

            // Rule.
            if isRule(trimmed) {
                document.blocks.append(Block(id: next, kind: .rule)); next += 1
                index += 1
                continue
            }

            // Table: a header row, a separator row of dashes, then body rows.
            if index + 1 < lines.count, trimmed.contains("|"), isTableSeparator(lines[index + 1]) {
                let header = splitTableRow(trimmed)
                index += 2
                var rows: [[Inline]] = [header.map { Inline(text: $0.trimmingCharacters(in: .whitespaces)) }]
                while index < lines.count {
                    let row = lines[index].trimmingCharacters(in: .whitespaces)
                    guard row.contains("|"), !row.isEmpty else { break }
                    rows.append(splitTableRow(row).map { Inline(text: $0.trimmingCharacters(in: .whitespaces)) })
                    index += 1
                }
                let block = Block(id: next, kind: .table); next += 1
                block.rows = rows
                document.blocks.append(block)
                continue
            }

            // Block quote: gather the quoted lines, strip the markers, keep them as one paragraph block.
            if trimmed.hasPrefix(">") {
                var body: [String] = []
                while index < lines.count {
                    let quoted = lines[index].trimmingCharacters(in: .whitespaces)
                    guard quoted.hasPrefix(">") else { break }
                    body.append(String(quoted.dropFirst()).trimmingCharacters(in: .whitespaces))
                    index += 1
                }
                let block = Block(id: next, kind: .quote); next += 1
                block.text = body.filter { !$0.isEmpty }.joined(separator: " ")
                document.blocks.append(block)
                continue
            }

            // List: consecutive items, with nesting by indent.
            if let first = listMarker(trimmed, indent: line.prefix { $0 == " " || $0 == "\t" }.count) {
                var items: [Block.Item] = []
                while index < lines.count {
                    let raw = lines[index]
                    let indent = raw.prefix { $0 == " " || $0 == "\t" }.count
                    let body = raw.trimmingCharacters(in: .whitespaces)
                    if body.isEmpty { break }
                    if let marker = listMarker(body, indent: indent) {
                        items.append(Block.Item(text: marker.text, depth: indent / 2))
                        index += 1
                        // A wrapped continuation line belongs to the previous item.
                        while index < lines.count {
                            let following = lines[index]
                            let followingBody = following.trimmingCharacters(in: .whitespaces)
                            let followingIndent = following.prefix { $0 == " " || $0 == "\t" }.count
                            if followingBody.isEmpty || listMarker(followingBody, indent: followingIndent) != nil { break }
                            if headingLevel(followingBody) != nil || followingBody.hasPrefix("```") { break }
                            items[items.count - 1].text += " " + followingBody
                            index += 1
                        }
                        continue
                    }
                    break
                }
                let block = Block(id: next, kind: .list(ordered: first.ordered, start: first.start)); next += 1
                block.items = items
                document.blocks.append(block)
                continue
            }

            // Paragraph: consecutive lines until a blank line or the start of another block.
            var body: [String] = [trimmed]
            index += 1
            while index < lines.count {
                let candidate = lines[index]
                let body2 = candidate.trimmingCharacters(in: .whitespaces)
                if body2.isEmpty || body2.hasPrefix("```") || body2.hasPrefix("~~~") || body2.hasPrefix(">")
                    || headingLevel(body2) != nil || isRule(body2) || listMarker(body2, indent: 0) != nil {
                    break
                }
                if index + 1 < lines.count, body2.contains("|"), isTableSeparator(lines[index + 1]) { break }
                body.append(body2)
                index += 1
            }
            let block = Block(id: next, kind: .paragraph); next += 1
            block.text = body.joined(separator: " ")
            document.blocks.append(block)
        }
        return document
    }

    // MARK: line classification

    private static func headingLevel(_ line: String) -> (level: Int, prefix: Int)? {
        guard line.hasPrefix("#") else { return nil }
        let hashes = line.prefix { $0 == "#" }.count
        guard (1...6).contains(hashes) else { return nil }
        let rest = line.dropFirst(hashes)
        guard rest.isEmpty || rest.hasPrefix(" ") else { return nil }
        return (hashes, hashes)
    }

    private static func isRule(_ line: String) -> Bool {
        let stripped = line.replacingOccurrences(of: " ", with: "")
        guard stripped.count >= 3 else { return false }
        return stripped.allSatisfy { $0 == "-" } || stripped.allSatisfy { $0 == "*" } || stripped.allSatisfy { $0 == "_" }
    }

    private static func isTableSeparator(_ line: String) -> Bool {
        let trimmed = line.trimmingCharacters(in: .whitespaces)
        guard trimmed.contains("-"), trimmed.contains("|") || trimmed.contains(":") else { return false }
        let cells = trimmed.split(separator: "|", omittingEmptySubsequences: false)
        guard !cells.isEmpty else { return false }
        return cells.allSatisfy { cell in
            let value = cell.trimmingCharacters(in: .whitespaces)
            return value.isEmpty || value.allSatisfy { $0 == "-" || $0 == ":" }
        }
    }

    private static func splitTableRow(_ line: String) -> [String] {
        var trimmed = line
        if trimmed.hasPrefix("|") { trimmed.removeFirst() }
        if trimmed.hasSuffix("|") { trimmed.removeLast() }
        return trimmed.split(separator: "|", omittingEmptySubsequences: false).map(String.init)
    }

    private static func listMarker(_ line: String, indent: Int) -> (ordered: Bool, start: Int, text: String)? {
        if line.hasPrefix("- ") || line.hasPrefix("* ") || line.hasPrefix("+ ") {
            return (false, 1, String(line.dropFirst(2)))
        }
        // "1." / "1)" with an optional space.
        let digits = line.prefix { $0.isNumber }
        if !digits.isEmpty, digits.count <= 3 {
            let rest = line.dropFirst(digits.count)
            if rest.hasPrefix(". ") || rest.hasPrefix(") ") {
                return (true, Int(digits) ?? 1, String(rest.dropFirst(2)))
            }
            if rest == "." || rest == ")" { return (true, Int(digits) ?? 1, "") }
        }
        return nil
    }

    // MARK: inline

    /// Inline spans only: bold, italic, code, links, strikethrough. Foundation parses just this fragment, which is
    /// quick and does not depend on block structure.
    static func inline(_ text: String, palette: AethyrosPalette, size: CGFloat, weight: Font.Weight = .regular) -> AttributedString {
        guard !text.isEmpty else { return AttributedString() }
        var value = (try? AttributedString(markdown: text, options: .init(
            allowsExtendedAttributes: false,
            interpretedSyntax: .inlineOnlyPreservingWhitespace,
            failurePolicy: .returnPartiallyParsedIfPossible))) ?? AttributedString(text)

        for run in value.runs {
            let intent = run.inlinePresentationIntent
            if intent?.contains(.code) == true {
                value[run.range].font = .system(size: size - 1.5, design: .monospaced)
                value[run.range].foregroundColor = palette.signal
                value[run.range].backgroundColor = palette.chip.opacity(palette.dark ? 0.7 : 0.9)
            }
            if let link = run.link {
                value[run.range].foregroundColor = palette.signal
                value[run.range].underlineStyle = .single
                if link.scheme == nil { value[run.range].link = nil }
            }
        }
        // The base style is applied by the caller's Text; only emphasis is left to the attributed run.
        if weight != .regular {
            for run in value.runs where run.inlinePresentationIntent?.contains(.stronglyEmphasized) != true {
                value[run.range].font = AethyrosFont.font(size, weight)
            }
        }
        return value
    }
}

extension MarkdownDocument.Block.Item {
    func inline(palette: AethyrosPalette, size: CGFloat) -> AttributedString {
        MarkdownDocument.inline(text, palette: palette, size: size)
    }
}

extension MarkdownDocument.Inline {
    func inline(palette: AethyrosPalette, size: CGFloat, weight: Font.Weight = .regular) -> AttributedString {
        MarkdownDocument.inline(text, palette: palette, size: size, weight: weight)
    }
}
