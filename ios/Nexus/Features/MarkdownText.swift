// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI
import UIKit

/// Lightweight markdown renderer for chat bubbles and vault files.
/// Block-level structure is parsed here; inline emphasis/links/code go
/// through `AttributedString(markdown:)`. No external dependencies.
struct MarkdownText: View {
    let markdown: String
    /// Chat-search term to highlight (case/diacritic-insensitive), if any.
    var highlight: String? = nil

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            let blocks = parse(markdown)
            ForEach(Array(blocks.enumerated()), id: \.offset) { i, block in
                blockView(block, previous: i > 0 ? blocks[i - 1] : nil)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .environment(\.openURL, OpenURLAction { url in
            // vault://path/note.md opens the note in the vault reader; everything else goes to the system.
            if let path = VaultLink.path(from: url) {
                NotificationCenter.default.post(name: .openVaultNote, object: nil, userInfo: ["path": path])
                return .handled
            }
            return .systemAction
        })
    }

    // MARK: - Block model

    enum Block {
        case paragraph(String)
        case heading(level: Int, text: String)
        case code(lang: String?, body: String)
        case bullet(items: [String])
        case ordered(items: [String])
        case quote(String)
        case table(header: [String], rows: [[String]])
        case divider
    }

    /// Removes the YAML front matter (`---` … `---`) at the top; agent notes can have more than one.
    static func strippingFrontMatter(_ source: String) -> String {
        var text = Substring(source)
        while true {
            let t = text.drop { $0 == "\n" || $0 == " " }
            guard t.hasPrefix("---\n"), let end = t.dropFirst(4).range(of: "\n---") else { break }
            let rest = t[end.upperBound...]
            // The closing fence must end the line (it is not `----` nor `---x`).
            guard rest.isEmpty || rest.first == "\n" || rest.first == "\r" else { break }
            text = rest
        }
        return String(text)
    }

    func parse(_ raw: String) -> [Block] {
        let source = Self.strippingFrontMatter(raw)
        var blocks: [Block] = []
        var paragraph: [String] = []
        var bullets: [String] = []
        var ordered: [String] = []
        var codeLines: [String]?
        var codeLang: String?
        var quote: [String] = []
        var tableLines: [String] = []

        func flushTable() {
            guard !tableLines.isEmpty else { return }
            let cells = tableLines.map(Self.tableCells)
            // A GFM table requires the |---|---| separator on the 2nd line; without it, it's a paragraph.
            if cells.count >= 2, cells[1].allSatisfy({ !$0.isEmpty && $0.allSatisfy { "-: ".contains($0) } }) {
                blocks.append(.table(header: cells[0], rows: Array(cells.dropFirst(2))))
            } else {
                blocks.append(.paragraph(tableLines.joined(separator: " ")))
            }
            tableLines = []
        }
        func flushParagraph() {
            if !paragraph.isEmpty {
                blocks.append(.paragraph(paragraph.joined(separator: " ")))
                paragraph = []
            }
        }
        func flushBullets() {
            if !bullets.isEmpty {
                blocks.append(.bullet(items: bullets))
                bullets = []
            }
        }
        func flushOrdered() {
            if !ordered.isEmpty {
                blocks.append(.ordered(items: ordered))
                ordered = []
            }
        }
        func flushQuote() {
            if !quote.isEmpty {
                blocks.append(.quote(quote.joined(separator: " ")))
                quote = []
            }
        }
        func flushAll() {
            flushParagraph(); flushBullets(); flushOrdered(); flushQuote(); flushTable()
        }

        for rawLine in source.split(separator: "\n", omittingEmptySubsequences: false) {
            let line = String(rawLine)

            if var fence = codeLines {
                if line.hasPrefix("```") {
                    blocks.append(.code(lang: codeLang, body: fence.joined(separator: "\n")))
                    codeLines = nil
                    codeLang = nil
                } else {
                    fence.append(line)
                    codeLines = fence
                }
                continue
            }
            if line.hasPrefix("```") {
                flushAll()
                codeLines = []
                codeLang = String(line.dropFirst(3)).trimmingCharacters(in: .whitespaces)
                continue
            }
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.isEmpty {
                flushAll()
                continue
            }
            if trimmed == "---" || trimmed == "***" {
                flushAll()
                blocks.append(.divider)
                continue
            }
            if let level = headingLevel(trimmed) {
                flushAll()
                blocks.append(.heading(level: level, text: String(trimmed.dropFirst(level)).trimmingCharacters(in: .whitespaces)))
                continue
            }
            if trimmed.hasPrefix("|") && trimmed.dropFirst().contains("|") {
                flushParagraph(); flushBullets(); flushOrdered(); flushQuote()
                tableLines.append(trimmed)
                continue
            }
            if !tableLines.isEmpty { flushTable() }
            if trimmed.hasPrefix("> ") || trimmed == ">" {
                flushParagraph(); flushBullets(); flushOrdered()
                quote.append(String(trimmed.dropFirst(trimmed == ">" ? 1 : 2)))
                continue
            }
            if trimmed.hasPrefix("- ") || trimmed.hasPrefix("* ") || trimmed.hasPrefix("• ") {
                flushParagraph(); flushOrdered(); flushQuote()
                bullets.append(String(trimmed.dropFirst(2)))
                continue
            }
            if let rest = orderedPrefix(trimmed) {
                flushParagraph(); flushBullets(); flushQuote()
                ordered.append(rest)
                continue
            }
            flushBullets(); flushOrdered(); flushQuote()
            paragraph.append(trimmed)
        }
        if let fence = codeLines {
            blocks.append(.code(lang: codeLang, body: fence.joined(separator: "\n")))
        }
        flushAll()
        return blocks
    }

    private func headingLevel(_ line: String) -> Int? {
        guard line.hasPrefix("#") else { return nil }
        var level = 0
        for ch in line {
            if ch == "#" { level += 1 } else { break }
        }
        guard level <= 6, line.count > level, line[line.index(line.startIndex, offsetBy: level)] == " " else { return nil }
        return level
    }

    private func orderedPrefix(_ line: String) -> String? {
        var digits = 0
        for ch in line {
            if ch.isNumber { digits += 1 } else { break }
        }
        guard digits > 0, digits < 3 else { return nil }
        let after = line.dropFirst(digits)
        if after.hasPrefix(". ") || after.hasPrefix(") ") {
            return String(after.dropFirst(2))
        }
        return nil
    }

    // MARK: - Rendering

    @ViewBuilder
    private func blockView(_ block: Block, previous: Block?) -> some View {
        switch block {
        case .paragraph(let text):
            inline(text)
        case .heading(let level, let text):
            inline(text, font: Theme.reading(level <= 2 ? 23 : 19, weight: .semibold))
                .padding(.top, 6)
        case .code(let lang, let body):
            switch lang?.lowercased() {
            case "mermaid": MermaidBlockView(code: body)
            case "chart", "nexus-chart":
                // `from: table` reads the immediately preceding GFM table.
                if case .table(let h, let r)? = previous {
                    ChartBlockView(code: body, table: MdTable(headers: h, rows: r))
                } else {
                    ChartBlockView(code: body, table: nil)
                }
            default: CodeBlockView(lang: lang, code: body)
            }
        case .bullet(let items):
            VStack(alignment: .leading, spacing: 4) {
                ForEach(Array(items.enumerated()), id: \.offset) { _, item in
                    HStack(alignment: .top, spacing: 6) {
                        Text(verbatim: "•").foregroundStyle(Theme.accent)
                        inline(item)
                    }
                }
            }
        case .ordered(let items):
            VStack(alignment: .leading, spacing: 4) {
                ForEach(Array(items.enumerated()), id: \.offset) { idx, item in
                    HStack(alignment: .top, spacing: 6) {
                        Text(verbatim: "\(idx + 1).").monospacedDigit().foregroundStyle(Theme.accent)
                        inline(item)
                    }
                }
            }
        case .quote(let text):
            HStack(spacing: 8) {
                Rectangle().fill(Theme.accent.opacity(0.5)).frame(width: 2)
                inline(text, font: Theme.reading(17, italic: true)).foregroundStyle(Theme.inkSecondary)
            }
        case .table(let header, let rows):
            TableBlockView(header: header, rows: rows, cell: { inline($0, font: .callout) })
        case .divider:
            Divider()
        }
    }

    static func tableCells(_ line: String) -> [String] {
        var t = line.trimmingCharacters(in: .whitespaces)
        if t.hasPrefix("|") { t.removeFirst() }
        if t.hasSuffix("|") { t.removeLast() }
        return t.split(separator: "|", omittingEmptySubsequences: false).map { $0.trimmingCharacters(in: .whitespaces) }
    }

    @ViewBuilder
    private func inline(_ text: String, font: Font = Theme.reading(17.5)) -> some View {
        Group {
            if let attributed = highlightedAttributed(text) {
                Text(attributed)
            } else {
                Text(text)
            }
        }
        .font(font)
        .lineSpacing(5)
        .tint(Theme.accent)
    }

    /// Markdown-resolved attributed string with the optional search
    /// highlight applied; nil when the markdown can't be parsed.
    private func highlightedAttributed(_ text: String) -> AttributedString? {
        guard var attributed = try? AttributedString(
            markdown: VaultLink.encodingDestinations(in: text),
            options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        ) else { return nil }
        if let highlight {
            attributed = MarkdownText.applyingHighlight(highlight, to: attributed)
        }
        return attributed
    }
}

// MARK: - Code block

/// Fenced code block: tapping anywhere on it copies the whole body to the
/// clipboard (success haptic + brief confirmation badge). Long-press still
/// runs native text selection for picking part of the code.
struct CodeBlockView: View {
    let lang: String?
    let code: String

    @State private var copied = false

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                if let lang, !lang.isEmpty {
                    Text(lang.uppercased())
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(Theme.subtleText)
                }
                Spacer(minLength: 0)
                if copied {
                    Label("Copiado", systemImage: "checkmark")
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(Theme.accent)
                        .transition(.opacity)
                }
            }
            Text(code)
                .font(.system(.caption, design: .monospaced))
                .textSelection(.enabled)
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.subtleText.opacity(0.08), in: RoundedRectangle(cornerRadius: 8))
        .contentShape(RoundedRectangle(cornerRadius: 8))
        .onTapGesture { copy() }
    }

    private func copy() {
        UIPasteboard.general.string = code
        UINotificationFeedbackGenerator().notificationOccurred(.success)
        withAnimation(.easeOut(duration: 0.15)) { copied = true }
        Task {
            try? await Task.sleep(for: .seconds(1.2))
            withAnimation(.easeIn(duration: 0.2)) { copied = false }
        }
    }
}

// MARK: - Search highlight

extension MarkdownText {
    /// Paints every case- and diacritic-insensitive occurrence of `term`
    /// with the accent color behind the glyphs.
    ///
    /// Matching runs on the resolved characters (plain string mirror of the
    /// attributed string), so markdown markers already stripped by the
    /// renderer can't skew the offsets; the String.Index ranges are then
    /// mapped back onto the attributed string 1:1.
    static func applyingHighlight(_ term: String, to source: AttributedString) -> AttributedString {
        var attributed = source
        let plain = String(attributed.characters)
        var searchStart = plain.startIndex
        while let found = plain.range(
            of: term,
            options: [.caseInsensitive, .diacriticInsensitive],
            range: searchStart..<plain.endIndex,
            locale: nil
        ) {
            let startOffset = plain.distance(from: plain.startIndex, to: found.lowerBound)
            let length = plain.distance(from: found.lowerBound, to: found.upperBound)
            let aStart = attributed.index(attributed.startIndex, offsetByCharacters: startOffset)
            let aEnd = attributed.index(aStart, offsetByCharacters: length)
            attributed[aStart..<aEnd].backgroundColor = Theme.accent.opacity(0.35)
            searchStart = found.upperBound
        }
        return attributed
    }
}


/// `vault://<path>` (and `vault:<path>`) links the bot writes in replies.
enum VaultLink {
    /// `[note](vault://Folder/My note.md)`: markdown doesn't accept spaces in the destination,
    /// so the spaces (and accents) of `vault:` destinations are encoded before parsing.
    static func encodingDestinations(in text: String) -> String {
        guard text.contains("](vault:"),
              let re = try? NSRegularExpression(pattern: #"\]\((vault:[^)]*)\)"#) else { return text }
        var out = text
        for m in re.matches(in: text, range: NSRange(text.startIndex..., in: text)).reversed() {
            guard let r = Range(m.range(at: 1), in: out) else { continue }
            let dest = String(out[r])
            let enc = dest.addingPercentEncoding(withAllowedCharacters: CharacterSet.urlPathAllowed.union(CharacterSet(charactersIn: ":%"))) ?? dest
            out.replaceSubrange(r, with: enc)
        }
        return out
    }

    static func path(from url: URL) -> String? {
        guard url.scheme?.lowercased() == "vault" else { return nil }
        var raw = url.absoluteString
        raw.removeFirst("vault:".count)
        if raw.hasPrefix("//") { raw.removeFirst(2) }
        let decoded = raw.removingPercentEncoding ?? raw
        let path = decoded.split(separator: "#", maxSplits: 1).first.map(String.init) ?? decoded
        let trimmed = path.trimmingCharacters(in: CharacterSet(charactersIn: "/ "))
        return trimmed.isEmpty ? nil : trimmed
    }
}

extension Notification.Name {
    static let openVaultNote = Notification.Name("nexus.openVaultNote")
}


// MARK: - Table

/// GFM table: highlighted header, light zebra, horizontal scrolling when wide;
/// with expand (full screen) and share (image or CSV).
struct TableBlockView<Cell: View>: View {
    let header: [String]
    let rows: [[String]]
    let cell: (String) -> Cell
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        BlockChrome(
            title: nil, fullTitle: L10n.tr("Tabela"),
            share: { @MainActor in BlockExport.image(grid, dark: scheme == .dark).map { [$0] } },
            extraShare: (L10n.tr("Compartilhar como CSV"), {
                BlockExport.file(named: "tabela.csv", BlockExport.csv(header: header, rows: rows)).map { [$0] }
            }),
            inline: { ScrollView(.horizontal, showsIndicators: false) { grid } },
            full: { grid }
        )
    }

    private var grid: some View {
        Grid(alignment: .leading, horizontalSpacing: 0, verticalSpacing: 0) {
            GridRow {
                ForEach(Array(header.enumerated()), id: \.offset) { _, h in
                    cell(h).fontWeight(.semibold).padding(.horizontal, 10).padding(.vertical, 7)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(Theme.selected)
                }
            }
            ForEach(Array(rows.enumerated()), id: \.offset) { i, r in
                GridRow {
                    ForEach(0..<header.count, id: \.self) { c in
                        cell(c < r.count ? r[c] : "").padding(.horizontal, 10).padding(.vertical, 7)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(i % 2 == 1 ? Theme.background.opacity(0.6) : Color.clear)
                    }
                }
            }
        }
        .overlay(RoundedRectangle(cornerRadius: 8).stroke(Theme.border))
        .clipShape(RoundedRectangle(cornerRadius: 8))
    }
}
