// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import UIKit

/// Copia markdown para a área de transferência em dois formatos de uma vez:
/// texto puro (markdown original) e texto formatado (HTML + RTF). Apps de
/// texto formatado (Notas, Mail, Pages) colam formatado; campos de texto
/// puro e editores de código colam o markdown.
enum MarkdownClipboard {
    static func copy(_ markdown: String) {
        var item: [String: Any] = ["public.utf8-plain-text": markdown]
        let html = html(from: markdown)
        if !html.isEmpty, let data = html.data(using: .utf8) {
            item["public.html"] = data
            if let attr = try? NSAttributedString(
                data: data,
                options: [.documentType: NSAttributedString.DocumentType.html,
                          .characterEncoding: String.Encoding.utf8.rawValue],
                documentAttributes: nil),
               let rtf = try? attr.data(
                from: NSRange(location: 0, length: attr.length),
                documentAttributes: [.documentType: NSAttributedString.DocumentType.rtf]) {
                item["public.rtf"] = rtf
            }
        }
        UIPasteboard.general.setItems([item])
    }

    static func html(from markdown: String) -> String {
        MarkdownText(markdown: markdown).parse(markdown).map(blockHTML).joined(separator: "\n")
    }

    private static func blockHTML(_ block: MarkdownText.Block) -> String {
        switch block {
        case .paragraph(let t): return "<p>\(inline(t))</p>"
        case .heading(let level, let t):
            let l = min(max(level, 1), 6)
            return "<h\(l)>\(inline(t))</h\(l)>"
        case .code(_, let body): return "<pre><code>\(escape(body))</code></pre>"
        case .bullet(let items): return "<ul>" + items.map { "<li>\(inline($0))</li>" }.joined() + "</ul>"
        case .ordered(let items): return "<ol>" + items.map { "<li>\(inline($0))</li>" }.joined() + "</ol>"
        case .quote(let t): return "<blockquote>\(inline(t))</blockquote>"
        case .divider: return "<hr>"
        case .table(let header, let rows):
            let head = "<tr>" + header.map { "<th>\(inline($0))</th>" }.joined() + "</tr>"
            let body = rows.map { "<tr>" + $0.map { "<td>\(inline($0))</td>" }.joined() + "</tr>" }.joined()
            return "<table border=\"1\" cellspacing=\"0\" cellpadding=\"4\">\(head)\(body)</table>"
        }
    }

    private static func escape(_ s: String) -> String {
        s.replacingOccurrences(of: "&", with: "&amp;")
            .replacingOccurrences(of: "<", with: "&lt;")
            .replacingOccurrences(of: ">", with: "&gt;")
    }

    /// Markdown inline (negrito, itálico, código, riscado, link) → HTML.
    private static func inline(_ text: String) -> String {
        guard let attr = try? AttributedString(
            markdown: text,
            options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace)) else { return escape(text) }
        var out = ""
        for run in attr.runs {
            var s = escape(String(attr[run.range].characters)).replacingOccurrences(of: "\n", with: "<br>")
            if let i = run.inlinePresentationIntent {
                if i.contains(.code) { s = "<code>\(s)</code>" }
                if i.contains(.stronglyEmphasized) { s = "<strong>\(s)</strong>" }
                if i.contains(.emphasized) { s = "<em>\(s)</em>" }
                if i.contains(.strikethrough) { s = "<del>\(s)</del>" }
            }
            if let link = run.link { s = "<a href=\"\(escape(link.absoluteString))\">\(s)</a>" }
            out += s
        }
        return out
    }
}
