import SwiftUI

/// Aba "Apps": acesso direto a agenda, quadros e bancos de dados, sem passar
/// pela árvore do cofre.
struct AppsView: View {
    enum Section: String, CaseIterable, Identifiable {
        case calendar, boards, databases
        var id: String { rawValue }
        var title: LocalizedStringKey {
            switch self {
            case .calendar: return "Agenda"
            case .boards: return "Quadros"
            case .databases: return "Bancos"
            }
        }
    }

    @Environment(ServerStore.self) private var servers
    @State private var section: Section = .calendar
    @State private var apps = VaultApps()
    @State private var loaded = false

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
