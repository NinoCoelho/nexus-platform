// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

/// Tabelas de um banco (pasta com data-tables).
struct DatabaseTablesView: View {
    let folder: String
    var title: String = ""
    @Environment(ServerStore.self) private var servers
    @State private var tables: [DatabaseTableSummary] = []
    @State private var error: String?
    @State private var loading = true

    var body: some View {
        List {
            if let error { ErrorBanner(message: error) }
            ForEach(tables) { t in
                NavigationLink { DataTableView(path: t.path) } label: {
                    VStack(alignment: .leading, spacing: 2) {
                        Label(t.title, systemImage: "tablecells")
                        Text("\(t.row_count ?? 0) linhas · \(t.field_count ?? 0) campos")
                            .font(.caption).foregroundStyle(Theme.subtleText)
                    }
                }
            }
            if !loading && tables.isEmpty && error == nil { Text("Vazio").foregroundStyle(Theme.subtleText) }
        }
        .scrollContentBackground(.hidden).background(Theme.background)
        .navigationTitle(title.isEmpty ? (folder as NSString).lastPathComponent : title)
        .navigationBarTitleDisplayMode(.inline)
        .task {
            guard let c = servers.client else { return }
            do { tables = try await c.databaseTables(folder: folder) } catch { self.error = error.localizedDescription }
            loading = false
        }
    }
}

/// Data-table como lista de cartões: busca, visões salvas (ordenação), detalhe e edição.
struct DataTableView: View {
    let path: String
    @Environment(ServerStore.self) private var servers
    @State private var table: DataTable?
    @State private var error: String?
    @State private var search = ""
    @State private var viewName = ""
    @State private var editing: RowEditorTarget?

    private var rows: [VaultRow] {
        guard let table else { return [] }
        var list = table.rows
        let q = search.trimmingCharacters(in: .whitespaces).lowercased()
        if !q.isEmpty {
            list = list.filter { row in row.values.contains { $0.display.lowercased().contains(q) } }
        }
        if let v = table.views?.first(where: { $0.name == viewName }), let s = v.sort {
            list.sort { a, b in
                let x = a[s.field] ?? .null, y = b[s.field] ?? .null
                let asc: Bool
                if let dx = x.doubleValue, let dy = y.doubleValue { asc = dx < dy }
                else { asc = x.display.localizedStandardCompare(y.display) == .orderedAscending }
                return s.dir == "desc" ? !asc : asc
            }
        }
        return list
    }

    var body: some View {
        Group {
            if let table {
                List {
                    if let error { ErrorBanner(message: error) }
                    ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                        Button { editing = .init(row: row) } label: { RowCard(row: row, table: table) }
                            .buttonStyle(.plain)
                            .listRowBackground(Theme.panel)
                    }
                    if rows.isEmpty { Text("Nenhuma linha").foregroundStyle(Theme.subtleText) }
                }
                .scrollContentBackground(.hidden)
                .searchable(text: $search, prompt: "Buscar")
            } else if let error {
                ErrorBanner(message: error).padding()
            } else { ProgressView() }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Theme.background)
        .navigationTitle(table?.schema.title ?? (path as NSString).lastPathComponent)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            if let views = table?.views, !views.isEmpty {
                ToolbarItem(placement: .secondaryAction) {
                    Picker("Visão", selection: $viewName) {
                        Text("Todas").tag("")
                        ForEach(views, id: \.name) { Text($0.name).tag($0.name) }
                    }
                }
            }
            ToolbarItem(placement: .primaryAction) {
                Button { editing = .init(row: nil) } label: { Image(systemName: "plus") }.disabled(table == nil)
            }
        }
        .task { await load() }
        .refreshable { await load() }
        .sheet(item: $editing) { target in
            if let table { RowEditor(path: path, table: table, row: target.row) { await load() } }
        }
    }

    private func load() async {
        guard let c = servers.client else { return }
        do { table = try await c.dataTable(path: path); error = nil } catch { self.error = error.localizedDescription }
    }
}

struct RowEditorTarget: Identifiable {
    let id = UUID()
    let row: VaultRow?
}

private struct RowCard: View {
    let row: VaultRow
    let table: DataTable

    var body: some View {
        let titleName = table.titleField
        let others = table.schema.fields.filter { $0.name != titleName && !(row[$0.name]?.display.isEmpty ?? true) }.prefix(3)
        VStack(alignment: .leading, spacing: 4) {
            Text(titleName.flatMap { row[$0]?.display }.flatMap { $0.isEmpty ? nil : $0 } ?? "—")
                .font(Theme.reading(17, weight: .semibold)).foregroundStyle(Theme.ink)
            ForEach(Array(others), id: \.name) { f in
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Text(f.title).font(.caption).foregroundStyle(Theme.subtleText)
                    if f.kindOrText == "select" || f.kindOrText == "multiselect" {
                        FlowLayout(spacing: 4) { ForEach(row[f.name]?.stringArray ?? [], id: \.self) { Badge(text: $0) } }
                    } else {
                        Text(row[f.name]?.display ?? "").font(.subheadline).foregroundStyle(Theme.inkSecondary).lineLimit(1)
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .contentShape(Rectangle())
    }
}

/// Detalhe/edição de uma linha. Campos calculados (formula/rollup) são só leitura.
private struct RowEditor: View {
    let path: String
    let table: DataTable
    let row: VaultRow?
    let onSaved: () async -> Void
    @Environment(ServerStore.self) private var servers
    @Environment(\.dismiss) private var dismiss
    @State private var draft: VaultRow = [:]
    @State private var error: String?
    @State private var confirmDelete = false

    var body: some View {
        NavigationStack {
            Form {
                if let error { Section { ErrorBanner(message: error) } }
                ForEach(table.schema.fields) { f in
                    Section(f.title + (f.required == true ? " *" : "")) { editor(f) }
                }
                if row != nil {
                    Section { Button("Excluir linha", role: .destructive) { confirmDelete = true } }
                }
            }
            .navigationTitle(row == nil ? "Nova linha" : "Linha")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancelar") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) { Button("Salvar") { Task { await save() } } }
            }
            .confirmationDialog("Excluir esta linha?", isPresented: $confirmDelete, titleVisibility: .visible) {
                Button("Excluir", role: .destructive) { Task { await remove() } }
            }
            .onAppear { draft = row ?? [:] }
        }
    }

    private func text(_ f: DTField) -> Binding<String> {
        Binding(get: { draft[f.name]?.display ?? "" }, set: { draft[f.name] = .string($0) })
    }

    @ViewBuilder private func editor(_ f: DTField) -> some View {
        switch f.kindOrText {
        case _ where f.readOnly:
            Text(draft[f.name]?.display ?? "—").foregroundStyle(Theme.subtleText)
        case "boolean":
            Toggle(f.title, isOn: Binding(get: { draft[f.name]?.boolValue ?? false }, set: { draft[f.name] = .bool($0) }))
        case "number":
            TextField(f.title, text: Binding(
                get: { draft[f.name]?.display ?? "" },
                set: { draft[f.name] = Double($0.replacingOccurrences(of: ",", with: ".")).map(AnyJSON.number) ?? (($0.isEmpty) ? .null : .string($0)) }
            )).keyboardType(.decimalPad)
        case "select":
            Picker(f.title, selection: text(f)) {
                Text("—").tag("")
                ForEach(f.choices ?? [], id: \.self) { Text($0).tag($0) }
            }
        case "multiselect":
            ForEach(f.choices ?? [], id: \.self) { c in
                let on = draft[f.name]?.stringArray.contains(c) ?? false
                Button {
                    var cur = draft[f.name]?.stringArray ?? []
                    if on { cur.removeAll { $0 == c } } else { cur.append(c) }
                    draft[f.name] = .array(cur.map(AnyJSON.string))
                } label: {
                    HStack { Text(c).foregroundStyle(Theme.ink); Spacer(); if on { Image(systemName: "checkmark").foregroundStyle(Theme.accent) } }
                }
            }
        case "date":
            DatePicker(f.title, selection: Binding(
                get: { draft[f.name].flatMap { DateParsing.date($0.display) } ?? Date() },
                set: { draft[f.name] = .string(DateParsing.dayString($0)) }), displayedComponents: .date)
        case "textarea":
            TextField(f.title, text: text(f), axis: .vertical).lineLimit(3...10)
        default:
            TextField(f.title, text: text(f))
        }
    }

    private func save() async {
        guard let c = servers.client else { return }
        var out = draft
        for f in table.schema.fields where f.readOnly { out[f.name] = nil }
        out["_id"] = nil
        do {
            if let id = row?["_id"]?.display, !id.isEmpty {
                try await c.dataTableUpdateRow(path: path, rowId: id, row: out)
            } else {
                try await c.dataTableAddRow(path: path, row: out)
            }
            await onSaved(); dismiss()
        } catch { self.error = error.localizedDescription }
    }

    private func remove() async {
        guard let c = servers.client, let id = row?["_id"]?.display else { return }
        do { try await c.dataTableDeleteRow(path: path, rowId: id); await onSaved(); dismiss() }
        catch { self.error = error.localizedDescription }
    }
}

// MARK: - CSV (somente leitura)

struct CSVView: View {
    let path: String
    @Environment(ServerStore.self) private var servers
    @State private var rows: [[String]] = []
    @State private var error: String?
    @State private var loading = true

    var body: some View {
        Group {
            if let error { ErrorBanner(message: error).padding() }
            else if loading { ProgressView() }
            else {
                ScrollView([.horizontal, .vertical]) {
                    Grid(alignment: .leading, horizontalSpacing: 0, verticalSpacing: 0) {
                        ForEach(Array(rows.prefix(500).enumerated()), id: \.offset) { i, r in
                            GridRow {
                                ForEach(Array(r.enumerated()), id: \.offset) { _, cell in
                                    Text(cell).font(i == 0 ? .footnote.weight(.semibold) : .footnote)
                                        .lineLimit(2).frame(width: 140, alignment: .leading).padding(8)
                                        .background(i == 0 ? Theme.panel : (i % 2 == 0 ? Theme.panel.opacity(0.5) : .clear))
                                }
                            }
                        }
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Theme.background)
        .navigationTitle((path as NSString).lastPathComponent)
        .navigationBarTitleDisplayMode(.inline)
        .task {
            guard let c = servers.client else { return }
            do {
                let data = try await c.vaultRawData(path: path)
                rows = CSVParser.parse(String(decoding: data, as: UTF8.self), tab: path.lowercased().hasSuffix(".tsv"))
            } catch { self.error = error.localizedDescription }
            loading = false
        }
    }
}

enum CSVParser {
    static func parse(_ s: String, tab: Bool = false) -> [[String]] {
        let sep: Character = tab ? "\t" : ","
        var rows: [[String]] = [], row: [String] = [], field = "", quoted = false
        var it = s.makeIterator()
        var pending: Character? = nil
        while let ch = pending ?? it.next() {
            pending = nil
            if quoted {
                if ch == "\"" {
                    if let n = it.next() { if n == "\"" { field.append("\"") } else { quoted = false; pending = n } }
                    else { quoted = false }
                } else { field.append(ch) }
            } else if ch == "\"" { quoted = true }
            else if ch == sep { row.append(field); field = "" }
            else if ch == "\n" || ch == "\r\n" { row.append(field); field = ""; rows.append(row); row = [] }
            else if ch != "\r" { field.append(ch) }
        }
        if !field.isEmpty || !row.isEmpty { row.append(field); rows.append(row) }
        return rows
    }
}
