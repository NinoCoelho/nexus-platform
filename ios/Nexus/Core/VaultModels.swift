// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation

/// JSON dinâmico: linhas de data-table, patches e resultados de widgets não têm
/// schema fixo no servidor, então carregamos o valor cru e o formatamos na UI.
enum AnyJSON: Codable, Hashable {
    case null
    case bool(Bool)
    case number(Double)
    case string(String)
    case array([AnyJSON])
    case object([String: AnyJSON])

    init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if c.decodeNil() { self = .null }
        else if let b = try? c.decode(Bool.self) { self = .bool(b) }
        else if let d = try? c.decode(Double.self) { self = .number(d) }
        else if let s = try? c.decode(String.self) { self = .string(s) }
        else if let a = try? c.decode([AnyJSON].self) { self = .array(a) }
        else if let o = try? c.decode([String: AnyJSON].self) { self = .object(o) }
        else { self = .null }
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.singleValueContainer()
        switch self {
        case .null: try c.encodeNil()
        case .bool(let b): try c.encode(b)
        case .number(let d): try c.encode(d)
        case .string(let s): try c.encode(s)
        case .array(let a): try c.encode(a)
        case .object(let o): try c.encode(o)
        }
    }

    var isNull: Bool { if case .null = self { return true }; return false }

    var doubleValue: Double? {
        switch self {
        case .number(let d): return d
        case .string(let s): return Double(s.trimmingCharacters(in: .whitespaces))
        case .bool(let b): return b ? 1 : 0
        default: return nil
        }
    }

    var boolValue: Bool {
        switch self {
        case .bool(let b): return b
        case .number(let d): return d != 0
        case .string(let s): return ["true", "1", "yes", "sim"].contains(s.lowercased())
        default: return false
        }
    }

    var stringArray: [String] {
        switch self {
        case .array(let a): return a.map(\.display)
        case .string(let s): return s.isEmpty ? [] : s.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }
        case .null: return []
        default: return [display]
        }
    }

    /// Texto legível (inteiros sem ".0", listas separadas por vírgula).
    var display: String {
        switch self {
        case .null: return ""
        case .bool(let b): return b ? "✓" : "—"
        case .number(let d):
            return d == d.rounded() && abs(d) < 1e15 ? String(Int(d)) : String(d)
        case .string(let s): return s
        case .array(let a): return a.map(\.display).joined(separator: ", ")
        case .object: return ""
        }
    }
}

typealias VaultRow = [String: AnyJSON]

// MARK: - Kanban

struct KanbanCard: Codable, Identifiable, Hashable {
    var id: String
    var title: String
    var body: String?
    var session_id: String?
    var status: String?       // running | done | failed
    var retries: Int?         // tentativas automáticas de "continuar" já gastas
    var error: String?        // iteration_limit | exception | incomplete | cancelled
    var due: String?
    var priority: String?     // low | med | high | urgent
    var labels: [String]?
    var assignees: [String]?
}

struct KanbanLane: Codable, Identifiable, Hashable {
    var id: String
    var title: String
    var cards: [KanbanCard]
    var wip_limit: Int?
    var color: String?

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        title = (try? c.decode(String.self, forKey: .title)) ?? id
        cards = (try? c.decode([KanbanCard].self, forKey: .cards)) ?? []
        wip_limit = try? c.decode(Int.self, forKey: .wip_limit)
        color = try? c.decode(String.self, forKey: .color)
    }
}

struct KanbanBoard: Codable, Hashable {
    var path: String
    var title: String
    var lanes: [KanbanLane]
}

struct VaultAppSummary: Codable, Identifiable, Hashable {
    var path: String
    var title: String
    var id: String { path }
}

// MARK: - Calendar

struct CalendarSummary: Codable, Identifiable, Hashable {
    var path: String
    var title: String
    var color: String?
    var timezone: String?
    var event_count: Int?
    var id: String { path }
}

struct CalendarEvent: Codable, Identifiable, Hashable {
    var id: String
    var title: String
    var start: String          // ISO UTC ("...Z") ou "YYYY-MM-DD" (dia inteiro)
    var end: String?
    var body: String?
    var status: String?
    var rrule: String?
    var all_day: Bool?
    var remind_before_min: Int?
    var occurrence_start: String?
    var path: String?
    var calendar_title: String?

    /// Identidade única por ocorrência (eventos recorrentes repetem o `id`).
    var occurrenceKey: String { "\(path ?? "")#\(id)#\(occurrence_start ?? start)" }
}

// MARK: - Data table

struct DTField: Codable, Hashable, Identifiable {
    var name: String
    var label: String?
    var kind: String?
    var choices: [String]?
    var required: Bool?
    var id: String { name }
    var title: String { (label?.isEmpty == false) ? label! : name }
    var kindOrText: String { kind ?? "text" }
    /// formula/rollup são calculados no servidor — só leitura.
    var readOnly: Bool { kind == "formula" || kind == "rollup" }
}

struct DTView: Codable, Hashable {
    var name: String
    var filter: String?
    var sort: Sort?
    var hidden: [String]?
    struct Sort: Codable, Hashable { var field: String; var dir: String }
}

struct DataTable: Codable {
    struct Schema: Codable {
        var title: String?
        var fields: [DTField]
        var table: Table?
        struct Table: Codable { var primary_key: String? }
    }
    var path: String
    var schema: Schema
    var rows: [VaultRow]
    var views: [DTView]?

    /// Campo usado como título do cartão: PK, senão o 1º texto, senão o 1º campo.
    var titleField: String? {
        if let pk = schema.table?.primary_key, schema.fields.contains(where: { $0.name == pk }) { return pk }
        return (schema.fields.first { $0.kindOrText == "text" } ?? schema.fields.first)?.name
    }
}

struct DatabaseSummary: Codable, Identifiable, Hashable {
    var folder: String
    var title: String
    var table_count: Int?
    var id: String { folder }
}

struct DatabaseTableSummary: Codable, Identifiable, Hashable {
    var path: String
    var title: String
    var row_count: Int?
    var field_count: Int?
    var id: String { path }
}

// MARK: - Dashboard

struct DashboardWidget: Codable, Identifiable, Hashable {
    var id: String
    var title: String
    var viz_type: String      // bar | line | area | pie | donut | table | kpi
    var viz_config: VizConfig?
    var size: String?
    struct VizConfig: Codable, Hashable {
        var x_field: String?
        var y_field: String?
        var y_fields: [String]?
        var label_field: String?
        var number_format: String?
    }
}

struct DashboardInfo: Codable, Equatable {
    var folder: String
    var title: String
    var widgets: [DashboardWidget]
    var exists: Bool?
}

struct WidgetResult: Codable {
    struct Column: Codable, Hashable { var name: String; var type: String? }
    var columns: [Column]
    var rows: [VaultRow]
    var error: String?
}
struct ExecuteWidgetResponse: Codable { var result: WidgetResult }
