// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation

/// Como um arquivo do vault é exibido. Espelha `web/src/components/vault/kind.ts`:
/// extensão + frontmatter (`kanban-plugin:`, `data-table-plugin:`, …).
enum VaultKind: Equatable {
    case kanban, datatable, calendar, dashboard, csv, markdown, text, image, pdf, other

    static func byExtension(_ path: String) -> VaultKind {
        switch (path as NSString).pathExtension.lowercased() {
        case "md", "mdx", "markdown": return .markdown
        case "csv", "tsv": return .csv
        case "txt", "json", "log", "yaml", "yml", "toml": return .text
        case "png", "jpg", "jpeg", "gif", "webp", "heic": return .image
        case "pdf": return .pdf
        default: return .other
        }
    }

    /// Refina markdown para kanban/datatable/calendar/dashboard pelo frontmatter.
    static func detect(path: String, text: String?) -> VaultKind {
        let base = byExtension(path)
        guard base == .markdown, let text, text.hasPrefix("---") else { return base }
        let front = frontmatter(text)
        func has(_ key: String) -> Bool {
            front.split(whereSeparator: \.isNewline).contains { $0.hasPrefix(key + ":") }
        }
        if has("kanban-plugin") { return .kanban }
        if has("data-table-plugin") { return .datatable }
        if has("calendar-plugin") { return .calendar }
        if has("data-dashboard") { return .dashboard }
        return base
    }

    static func frontmatter(_ text: String) -> String {
        let lines = text.components(separatedBy: "\n")
        guard lines.first?.trimmingCharacters(in: .whitespaces) == "---" else { return "" }
        var out: [String] = []
        for line in lines.dropFirst() {
            if line.trimmingCharacters(in: .whitespaces) == "---" { return out.joined(separator: "\n") }
            out.append(line)
        }
        return ""
    }

    var symbol: String {
        switch self {
        case .kanban: return "rectangle.split.3x1"
        case .datatable: return "tablecells"
        case .calendar: return "calendar"
        case .dashboard: return "chart.bar.xaxis"
        case .csv: return "tablecells.badge.ellipsis"
        case .image: return "photo"
        case .pdf: return "doc.richtext"
        case .text: return "doc.plaintext"
        case .markdown, .other: return "doc.text"
        }
    }
}
