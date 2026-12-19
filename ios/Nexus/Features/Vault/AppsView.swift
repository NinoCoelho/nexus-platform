// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

/// "Apps" tab: direct access to calendar, boards and databases, without going
/// through the vault tree.
struct AppsView: View {
    enum Section: String, CaseIterable, Identifiable {
        case calendar, boards, databases, dashboards
        var id: String { rawValue }
        var title: LocalizedStringKey {
            switch self {
            case .calendar: return "Agenda"
            case .boards: return "Quadros"
            case .databases: return "Bancos"
            case .dashboards: return "Painéis"
            }
        }
    }

    @Environment(ServerStore.self) private var servers
    @State private var section: Section = .calendar
    @State private var apps = VaultApps()
    @State private var loaded = false

    init() {
        #if DEBUG
        // Debug only: NEXUS_DEBUG_APPS_SECTION=calendar|boards|databases|dashboards
        if let raw = ProcessInfo.processInfo.environment["NEXUS_DEBUG_APPS_SECTION"], let s = Section(rawValue: raw) {
            _section = State(initialValue: s)
        }
        #endif
    }

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                Picker("Apps", selection: $section) {
                    ForEach(Section.allCases) { Text($0.title).tag($0) }
                }
                .pickerStyle(.segmented)
                .padding(.horizontal, 16).padding(.vertical, 8)

                switch section {
                case .calendar: CalendarView()
                case .boards: boardList
                case .databases: databaseList
                case .dashboards: dashboardList
                }
            }
            .background(Theme.background)
            .navigationBarTitleDisplayMode(.inline)
            .task(id: servers.sessionVersion) {
                guard let c = servers.client else { return }
                apps = await VaultApps.load(c)
                loaded = true
            }
        }
    }

    private var boardList: some View {
        List {
            ForEach(apps.boards) { b in
                NavigationLink { KanbanView(path: b.path) } label: { Label(b.title, systemImage: "rectangle.split.3x1") }
            }
            if loaded && apps.boards.isEmpty { Text("Nenhum quadro").foregroundStyle(Theme.subtleText) }
        }
        .scrollContentBackground(.hidden)
        .refreshable { if let c = servers.client { apps = await VaultApps.load(c) } }
        .navigationTitle("Quadros")
    }

    private var dashboardList: some View {
        List {
            ForEach(apps.dashboards, id: \.folder) { d in
                NavigationLink { DashboardView(folder: d.folder) } label: {
                    VStack(alignment: .leading, spacing: 2) {
                        Label(d.title, systemImage: "chart.bar.xaxis")
                        Text("\(d.widgets.count) widgets").font(.caption).foregroundStyle(Theme.subtleText)
                    }
                }
            }
            if loaded && apps.dashboards.isEmpty { Text("Nenhum painel").foregroundStyle(Theme.subtleText) }
        }
        .scrollContentBackground(.hidden)
        .refreshable { if let c = servers.client { apps = await VaultApps.load(c) } }
        .navigationTitle("Painéis")
    }

    private var databaseList: some View {
        List {
            ForEach(apps.databases) { d in
                NavigationLink { DatabaseTablesView(folder: d.folder, title: d.title) } label: {
                    VStack(alignment: .leading, spacing: 2) {
                        Label(d.title, systemImage: "cylinder.split.1x2")
                        if let n = d.table_count { Text("\(n) tabelas").font(.caption).foregroundStyle(Theme.subtleText) }
                    }
                }
            }
            if loaded && apps.databases.isEmpty { Text("Nenhum banco de dados").foregroundStyle(Theme.subtleText) }
        }
        .scrollContentBackground(.hidden)
        .refreshable { if let c = servers.client { apps = await VaultApps.load(c) } }
        .navigationTitle("Bancos")
    }
}
