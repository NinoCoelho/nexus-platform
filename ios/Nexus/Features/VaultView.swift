// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

/// Read-only vault: folder drill-down, markdown reader, full-text search.
struct VaultView: View {
    @Environment(ServerStore.self) private var servers

    @State private var search = ""
    @State private var results: [VaultSearchResponse.Result] = []
    @State private var searching = false

    var body: some View {
        NavigationStack {
            VaultFolderView(prefix: "")
                .searchable(text: $search, prompt: "Buscar no cofre")
                .onChange(of: search) { _, newValue in
                    let query = newValue.trimmingCharacters(in: .whitespaces)
                    guard query.count >= 2 else {
                        results = []
                        return
                    }
                    Task { await runSearch(query) }
                }
                .overlay(alignment: .top) {
                    if !results.isEmpty {
                        ScrollView {
                            VStack(alignment: .leading, spacing: 8) {
                                ForEach(results) { result in
                                    NavigationLink {
                                        VaultFileView(path: result.path ?? "")
                                    } label: {
                                        VStack(alignment: .leading, spacing: 2) {
                                            Text(result.title ?? result.path ?? "")
                                                .font(.body)
                                                .lineLimit(1)
                                            if let snippet = result.snippet {
                                                Text(snippet)
                                                    .font(.caption)
                                                    .foregroundStyle(Theme.subtleText)
                                                    .lineLimit(2)
                                            }
                                        }
                                    }
                                    .buttonStyle(.plain)
                                }
                            }
                            .padding()
                        }
                        .background(.thinMaterial)
                        .frame(maxHeight: 340)
                        .padding(.horizontal, 8)
                        .padding(.top, 4)
                        .transition(.opacity)
                    }
                }
        }
    }

    private func runSearch(_ query: String) async {
        guard let client = servers.client else { return }
        searching = true
        defer { searching = false }
        if let response = try? await client.vaultSearch(query) {
            results = response.results
        }
    }
}

/// One folder level, built from the flat /vault/tree listing.
struct VaultFolderView: View {
    let prefix: String

    @Environment(ServerStore.self) private var servers
    @State private var entries: [VaultTreeEntry] = []
    @State private var error: String?
    @State private var loading = true
    @State private var apps = VaultApps()
    @State private var showNew = false
    @State private var newName = ""
    @State private var openPath: String?

    private var folders: [VaultTreeEntry] { entries.filter(\.isDirectory).sorted { $0.name < $1.name } }
    private var files: [VaultTreeEntry] { entries.filter { !$0.isDirectory }.sorted { $0.name < $1.name } }

    var body: some View {
        List {
            if let error {
                Section { ErrorBanner(message: error) }
            }
            if prefix.isEmpty && !apps.isEmpty { VaultAppsSection(apps: apps) }
            if !folders.isEmpty {
                Section {
                    ForEach(folders) { folder in
                        NavigationLink {
                            VaultFolderView(prefix: folder.path)
                        } label: {
                            Label(folder.name, systemImage: "folder.fill")
                        }
                    }
                }
            }
            Section {
                if loading && entries.isEmpty {
                    ProgressView()
                } else if files.isEmpty && folders.isEmpty {
                    Text("Vazio")
                        .foregroundStyle(Theme.subtleText)
                }
                ForEach(files) { file in
                    NavigationLink {
                        VaultFileView(path: file.path)
                    } label: {
                        Label(file.name, systemImage: VaultKind.byExtension(file.path).symbol)
                    }
                }
            } header: {
                if !folders.isEmpty { Text("Arquivos") }
            }
        }
        .scrollContentBackground(.hidden)
        .background(Theme.background)
        .navigationTitle(prefix.isEmpty ? L10n.tr("Cofre") : (prefix as NSString).lastPathComponent)
        .navigationBarTitleDisplayMode(prefix.isEmpty ? .large : .inline)
        .toolbar {
            ToolbarItem(placement: .primaryAction) {
                Button { newName = ""; showNew = true } label: { Image(systemName: "plus") }
                    .accessibilityLabel(Text("Nova nota"))
            }
        }
        .alert("Nova nota", isPresented: $showNew) {
            TextField("Nome da nota", text: $newName).textInputAutocapitalization(.sentences)
            Button("Criar") { Task { await createNote() } }
            Button("Cancelar", role: .cancel) {}
        }
        .navigationDestination(item: $openPath) { VaultFileView(path: $0) }
        .task {
            await load()
            if prefix.isEmpty, let c = servers.client { apps = await VaultApps.load(c) }
        }
    }

    /// Creates `<folder>/<name>.md` with a title and opens the note.
    private func createNote() async {
        guard let client = servers.client else { return }
        let name = newName.trimmingCharacters(in: .whitespacesAndNewlines).replacingOccurrences(of: "/", with: "-")
        guard !name.isEmpty else { return }
        let file = name.lowercased().hasSuffix(".md") ? name : name + ".md"
        let path = prefix.isEmpty ? file : prefix + "/" + file
        do {
            // Doesn't overwrite a note that already exists.
            if entries.contains(where: { $0.path == path }) { openPath = path; return }
            try await client.vaultWriteFile(path: path, content: "# \((file as NSString).deletingPathExtension)\n\n")
            await load()
            openPath = path
        } catch { self.error = error.localizedDescription }
    }

    private func load() async {
        guard let client = servers.client else { return }
        do {
            let tree = try await client.vaultTree()
            // Children of this folder only (paths are relative with "/" separators).
            let prefixPath = prefix.isEmpty ? "" : prefix + "/"
            entries = tree.filter { entry in
                guard entry.path.hasPrefix(prefixPath), entry.path != prefix else { return false }
                let rest = String(entry.path.dropFirst(prefixPath.count))
                return !rest.isEmpty
            }
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
        loading = false
    }
}

/// Opens a vault file in the right view (kanban, calendar, database,
/// dashboard, CSV, image, PDF) or as markdown.
struct VaultFileView: View {
    let path: String

    @Environment(ServerStore.self) private var servers
    @State private var content: String?
    /// Raw text of the file (what the editor opens); `content` may be the empty-state notice.
    @State private var rawContent = ""
    @State private var kind: VaultKind?
    @State private var error: String?
    @State private var editing = false
    @State private var shareURL: URL?
    @State private var showShare = false

    var body: some View {
        switch kind {
        case .kanban: KanbanView(path: path)
        case .calendar: CalendarView(onlyPath: path)
        case .datatable: DataTableView(path: path)
        case .dashboard: DashboardView(folder: (path as NSString).deletingLastPathComponent)
        case .csv: CSVView(path: path)
        case .image, .pdf: VaultMediaView(path: path, kind: kind!)
        case .other: VaultDocumentView(path: path)
        default: reader
        }
    }

    private var reader: some View {
        ScrollView {
            if let content {
                MarkdownText(markdown: content)
                    .padding()
            } else if let error {
                ErrorBanner(message: error).padding()
            } else {
                ProgressView().padding(.top, 60)
            }
        }
        .navigationTitle((path as NSString).lastPathComponent)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            if content != nil {
                ToolbarItem(placement: .primaryAction) {
                    Button {
                        MarkdownClipboard.copy(rawContent)
                        UINotificationFeedbackGenerator().notificationOccurred(.success)
                    } label: { Image(systemName: "doc.on.doc") }
                        .accessibilityLabel(Text("Copiar"))
                }
                ToolbarItem(placement: .primaryAction) {
                    Button { editing = true } label: { Image(systemName: "square.and.pencil") }
                        .accessibilityLabel(Text("Editar"))
                }
            }
        }
        .sheet(isPresented: $showShare) {
            ActivityShareSheet(items: [shareURL as Any? ?? rawContent].compactMap { $0 })
        }
        .fullScreenCover(isPresented: $editing) {
            NoteEditorView(path: path, original: rawContent) { content = $0.isEmpty ? L10n.tr("(arquivo vazio)") : $0; rawContent = $0 }
        }
        .task { await load() }
    }

    private func shareFile() {
        shareURL = BlockExport.file(named: (path as NSString).lastPathComponent, rawContent)
        showShare = shareURL != nil
    }

    private func load() async {
        // Media and CSV don't need the text; decides by extension before downloading.
        let byExt = VaultKind.byExtension(path)
        // Binaries (pptx, docx, xlsx, audio, zip…) have no text: go straight to QuickLook.
        if [.csv, .image, .pdf, .other].contains(byExt) { kind = byExt; return }
        guard let client = servers.client else { return }
        do {
            let file = try await client.vaultFile(path: path)
            rawContent = file.content ?? ""
            content = file.content ?? L10n.tr("(arquivo vazio)")
            error = nil
            let detected = VaultKind.detect(path: path, text: file.content)
            if detected != .markdown && detected != .other { kind = detected }
            #if DEBUG
            if ProcessInfo.processInfo.environment["NEXUS_DEBUG_VAULT_EDIT"] != nil { editing = true }
            #endif
        } catch {
            self.error = error.localizedDescription
        }
    }
}

/// Shortcuts at the top of the vault: boards, calendars and databases.
struct VaultApps: Equatable {
    var boards: [VaultAppSummary] = []
    var calendars: [CalendarSummary] = []
    var databases: [DatabaseSummary] = []
    /// Databases that have a panel (widgets) configured.
    var dashboards: [DashboardInfo] = []
    var isEmpty: Bool { boards.isEmpty && calendars.isEmpty && databases.isEmpty }

    static func load(_ c: NexusClient) async -> VaultApps {
        async let b = try? c.kanbanBoards()
        async let cal = try? c.calendars()
        async let d = try? c.databases()
        let dbs = await d ?? []
        let dashboards = await withTaskGroup(of: DashboardInfo?.self) { group in
            for db in dbs { group.addTask { try? await c.dashboard(folder: db.folder) } }
            var out: [DashboardInfo] = []
            for await info in group { if let info, info.exists != false, !info.widgets.isEmpty { out.append(info) } }
            return out.sorted { $0.title.localizedStandardCompare($1.title) == .orderedAscending }
        }
        return VaultApps(boards: await b ?? [], calendars: await cal ?? [], databases: dbs, dashboards: dashboards)
    }
}

struct VaultAppsSection: View {
    let apps: VaultApps

    var body: some View {
        Section {
            if !apps.calendars.isEmpty {
                NavigationLink { CalendarView() } label: { Label("Calendário", systemImage: "calendar") }
            }
            ForEach(apps.boards) { b in
                NavigationLink { KanbanView(path: b.path) } label: { Label(b.title, systemImage: "rectangle.split.3x1") }
            }
            ForEach(apps.databases) { d in
                NavigationLink { DatabaseTablesView(folder: d.folder, title: d.title) } label: {
                    Label(d.title, systemImage: "cylinder.split.1x2")
                }
            }
        } header: { Text("Apps") }
    }
}
