// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation

/// Rotas de vault "ricas" (kanban, calendário, data-table, dashboard). Mesmo
/// contrato do web (`web/src/components/*/api.ts`).
extension NexusClient {
    private struct Ignored: Decodable { init(from decoder: Decoder) throws {} }
    private struct Empty: Encodable {}

    /// Chamadas cuja resposta não interessa (204 vazio ou JSON qualquer).
    private func fire(_ path: String, method: String, body: Encodable? = nil, query: [String: String] = [:]) async throws {
        _ = try await run(request(path, method: method, body: body, query: query))
    }

    private func sendDecoded<T: Decodable>(_ path: String, method: String, body: Encodable? = nil, query: [String: String]) async throws -> T {
        let data = try await run(request(path, method: method, body: body, query: query))
        do { return try JSONDecoder().decode(T.self, from: data) }
        catch { throw APIError.decode("\(T.self): \(String(describing: error).prefix(300))") }
    }

    // MARK: Notas

    /// PUT /vault/file — cria ou sobrescreve uma nota (mesmo contrato do web).
    func vaultWriteFile(path: String, content: String) async throws {
        try await fire("vault/file", method: "PUT", body: ["path": path, "content": content])
    }

    // MARK: Kanban

    func kanbanBoards() async throws -> [VaultAppSummary] {
        struct R: Decodable { var boards: [VaultAppSummary]? }
        let r: R = try await get("vault/kanban/boards")
        return r.boards ?? []
    }

    func kanbanBoard(path: String) async throws -> KanbanBoard { try await get("vault/kanban", query: ["path": path]) }

    func kanbanAddCard(path: String, lane: String, title: String, body: String? = nil) async throws {
        var b: [String: AnyJSON] = ["lane": .string(lane), "title": .string(title)]
        if let body, !body.isEmpty { b["body"] = .string(body) }
        try await fire("vault/kanban/cards", method: "POST", body: b, query: ["path": path])
    }

    func kanbanPatchCard(path: String, id: String, patch: [String: AnyJSON]) async throws {
        try await fire("vault/kanban/cards/\(id)", method: "PATCH", body: patch, query: ["path": path])
    }

    /// Retry manual de um card falhado: mode = "continue" (mesma sessão) | "restart" (do zero).
    func kanbanRetryCard(path: String, id: String, mode: String) async throws {
        try await fire("vault/kanban/cards/\(id)/retry", method: "POST", query: ["path": path, "mode": mode])
    }

    func kanbanDeleteCard(path: String, id: String) async throws {
        try await fire("vault/kanban/cards/\(id)", method: "DELETE", query: ["path": path])
    }

    // MARK: Calendar

    func calendars() async throws -> [CalendarSummary] {
        struct R: Decodable { var calendars: [CalendarSummary]? }
        let r: R = try await get("vault/calendar/list")
        return r.calendars ?? []
    }

    func calendarEvents(from: String, to: String) async throws -> [CalendarEvent] {
        struct R: Decodable { var events: [CalendarEvent]? }
        let r: R = try await get("vault/calendar/events", query: ["from": from, "to": to])
        return r.events ?? []
    }

    func calendarAddEvent(path: String, body: [String: AnyJSON]) async throws {
        try await fire("vault/calendar/events", method: "POST", body: body, query: ["path": path])
    }

    func calendarPatchEvent(path: String, id: String, patch: [String: AnyJSON]) async throws {
        try await fire("vault/calendar/events/\(id)", method: "PATCH", body: patch, query: ["path": path])
    }

    func calendarDeleteEvent(path: String, id: String) async throws {
        try await fire("vault/calendar/events/\(id)", method: "DELETE", query: ["path": path])
    }

    // MARK: Data table

    func databases() async throws -> [DatabaseSummary] {
        struct R: Decodable { var databases: [DatabaseSummary]? }
        let r: R = try await get("vault/datatable/databases")
        return r.databases ?? []
    }

    func databaseTables(folder: String) async throws -> [DatabaseTableSummary] {
        struct R: Decodable { var tables: [DatabaseTableSummary]? }
        let r: R = try await get("vault/datatable/list", query: ["folder": folder])
        return r.tables ?? []
    }

    func dataTable(path: String) async throws -> DataTable { try await get("vault/datatable", query: ["path": path]) }

    func dataTableAddRow(path: String, row: VaultRow) async throws {
        try await fire("vault/datatable/rows", method: "POST", body: ["row": AnyJSON.object(row)], query: ["path": path])
    }

    func dataTableUpdateRow(path: String, rowId: String, row: VaultRow) async throws {
        try await fire("vault/datatable/rows/\(rowId)", method: "PATCH", body: ["row": AnyJSON.object(row)], query: ["path": path])
    }

    func dataTableDeleteRow(path: String, rowId: String) async throws {
        try await fire("vault/datatable/rows/\(rowId)", method: "DELETE", query: ["path": path])
    }

    // MARK: Dashboard

    func dashboard(folder: String) async throws -> DashboardInfo { try await get("vault/dashboard", query: ["folder": folder]) }

    func executeWidget(folder: String, id: String) async throws -> WidgetResult {
        let r: ExecuteWidgetResponse = try await sendDecoded("vault/dashboard/widgets/\(id)/execute", method: "POST",
                                                             body: ["folder": folder], query: [:])
        return r.result
    }
}
