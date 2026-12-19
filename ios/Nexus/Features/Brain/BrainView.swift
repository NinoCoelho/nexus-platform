// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

/// Cérebro: janela da memória do agente — o que ele aprendeu, lembra e sabe.
/// iPhone: abas Hoje / Memórias / Conhecimento em pilha. iPad: o Conhecimento
/// vira mestre-detalhe (lista | grafo + detalhes) e o resto usa colunas largas.
struct BrainView: View {
    enum Section: String, CaseIterable, Identifiable {
        case today, memories, knowledge
        var id: String { rawValue }
        var title: LocalizedStringKey {
            switch self {
            case .today: return "Hoje"
            case .memories: return "Memórias"
            case .knowledge: return "Conhecimento"
            }
        }
    }

    @State private var section: Section = .today

    init() {
        #if DEBUG
        // Só Debug: NEXUS_DEBUG_BRAIN_SECTION=today|memories|knowledge
        if let raw = ProcessInfo.processInfo.environment["NEXUS_DEBUG_BRAIN_SECTION"], let v = Section(rawValue: raw) {
            _section = State(initialValue: v)
        }
        #endif
    }

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                Picker("Cérebro", selection: $section) {
                    ForEach(Section.allCases) { Text($0.title).tag($0) }
                }
                .pickerStyle(.segmented)
                .padding(.horizontal, 16).padding(.vertical, 8)
                Group {
                    switch section {
                    case .today: BrainTodayView(onGoKnowledge: { section = .knowledge })
                    case .memories: BrainMemoriesView()
                    case .knowledge: KnowledgeView()
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
            .background(Theme.background)
            .navigationTitle("Cérebro")
            .navigationBarTitleDisplayMode(.inline)
        }
    }
}

/// Abre uma nota do cofre (leitor em sheet, o mesmo dos links `vault://`).
func openInVault(_ path: String) {
    NotificationCenter.default.post(name: .openVaultNote, object: nil, userInfo: ["path": path])
}

// MARK: - Hoje

struct BrainTodayView: View {
    var onGoKnowledge: () -> Void
    @Environment(ServerStore.self) private var servers
    @State private var overview: BrainOverview?
    @State private var recent: [BrainNote] = []
    @State private var error: String?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                if let error { ErrorBanner(message: error) }
                hero
                if !recent.isEmpty {
                    Text("Aprendido recentemente").font(.headline)
                    // Colunas adaptativas: 1 no iPhone, 2–3 no iPad.
                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 320), spacing: 12, alignment: .top)], spacing: 12) {
                        ForEach(recent) { MemoryCard(note: $0) }
                    }
                }
            }
            .padding(16)
            .frame(maxWidth: 1100)
            .frame(maxWidth: .infinity)
        }
        .refreshable { await load() }
        .task { await load() }
    }

    private var hero: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let ov = overview {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 140), spacing: 10)], spacing: 10) {
                    stat(ov.newThisWeek, "Novas na semana")
                    stat(ov.memories, "Memórias")
                    stat(ov.insights, "Insights")
                    if ov.graph?.enabled == true {
                        Button(action: onGoKnowledge) { stat(ov.graph?.entities, "Entidades", link: true) }.buttonStyle(.plain)
                    }
                }
                if let top = ov.graph?.top, !top.isEmpty {
                    Text(L10n.tr("Mais conectadas") + ": " + top.map(\.name).joined(separator: " · "))
                        .font(.footnote).foregroundStyle(Theme.subtleText)
                }
            } else if error == nil {
                ProgressView().frame(maxWidth: .infinity)
            }
        }
    }

    private func stat(_ n: Int?, _ label: LocalizedStringKey, link: Bool = false) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text("\(n ?? 0)").font(Theme.display(28)).foregroundStyle(link ? Theme.accent : Theme.ink)
            Text(label).font(.caption).foregroundStyle(Theme.subtleText)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(12)
        .background(Theme.panel, in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.border))
    }

    private func load() async {
        guard let c = servers.client else { return }
        do {
            async let o = c.brainOverview()
            async let f = c.brainFeed(limit: 12)
            overview = try await o
            recent = try await f
            error = nil
        } catch { self.error = error.localizedDescription }
    }
}

struct MemoryCard: View {
    let note: BrainNote
    var body: some View {
        Button { if let p = note.sourcePath { openInVault(p) } } label: {
            VStack(alignment: .leading, spacing: 6) {
                HStack(spacing: 6) {
                    Image(systemName: note.kind == "insight" ? "lightbulb" : "brain").font(.caption).foregroundStyle(Theme.accent)
                    Text(note.title ?? note.key).font(.subheadline.weight(.semibold)).lineLimit(2)
                    Spacer(minLength: 0)
                    if note.pinned == true { Image(systemName: "pin.fill").font(.caption).foregroundStyle(Theme.accent) }
                }
                if let p = note.preview, !p.isEmpty {
                    Text(p).font(.footnote).foregroundStyle(Theme.inkSecondary).lineLimit(4).multilineTextAlignment(.leading)
                }
                if let tags = note.tags, !tags.isEmpty {
                    Text(tags.prefix(4).map { "#\($0)" }.joined(separator: " ")).font(.caption2).foregroundStyle(Theme.subtleText)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(12)
            .background(Theme.panel, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.border))
        }
        .buttonStyle(.plain)
    }
}

// MARK: - Memórias

struct BrainMemoriesView: View {
    @Environment(ServerStore.self) private var servers
    @State private var notes: [BrainNote] = []
    @State private var search = ""
    @State private var error: String?
    @State private var loading = true
    @State private var forgetting: BrainNote?

    private var filtered: [BrainNote] {
        let q = search.trimmingCharacters(in: .whitespaces)
        guard !q.isEmpty else { return notes }
        return notes.filter { [$0.title, $0.preview, $0.tags?.joined(separator: " ")].compactMap { $0 }.joined(separator: " ")
            .range(of: q, options: [.caseInsensitive, .diacriticInsensitive]) != nil }
    }

    var body: some View {
        List {
            if let error { ErrorBanner(message: error) }
            if loading && notes.isEmpty { ProgressView() }
            ForEach(filtered) { note in
                Button { if let p = note.sourcePath { openInVault(p) } } label: {
                    VStack(alignment: .leading, spacing: 3) {
                        HStack(spacing: 6) {
                            if note.pinned == true { Image(systemName: "pin.fill").font(.caption2).foregroundStyle(Theme.accent) }
                            Text(note.title ?? note.key).font(.body.weight(.medium)).lineLimit(1)
                        }
                        if let p = note.preview { Text(p).font(.footnote).foregroundStyle(Theme.subtleText).lineLimit(2) }
                    }
                }
                .buttonStyle(.plain)
                .swipeActions(edge: .leading) {
                    Button { Task { await pin(note) } } label: {
                        Label(note.pinned == true ? "Desafixar" : "Fixar", systemImage: note.pinned == true ? "pin.slash" : "pin")
                    }.tint(Theme.accent)
                }
                .swipeActions(edge: .trailing) {
                    Button(role: .destructive) { forgetting = note } label: { Label("Esquecer", systemImage: "trash") }
                }
            }
        }
        .listStyle(.plain)
        .scrollContentBackground(.hidden)
        .searchable(text: $search, prompt: "Buscar memórias")
        .refreshable { await load() }
        .task { await load() }
        .confirmationDialog("Esquecer esta memória?", isPresented: Binding(get: { forgetting != nil }, set: { if !$0 { forgetting = nil } }),
                            titleVisibility: .visible) {
            Button("Esquecer", role: .destructive) { if let n = forgetting { Task { await forget(n) } } }
        } message: { Text("Ela sai do prompt e da busca, mas pode ser recuperada no cofre.") }
    }

    private func load() async {
        guard let c = servers.client else { return }
        do { notes = try await c.brainFeed(limit: 200, kind: "memory"); error = nil } catch { self.error = error.localizedDescription }
        loading = false
    }

    private func pin(_ n: BrainNote) async {
        guard let c = servers.client else { return }
        do { try await c.brainPin(key: n.key, pinned: n.pinned != true); await load() } catch { self.error = error.localizedDescription }
    }

    private func forget(_ n: BrainNote) async {
        guard let c = servers.client else { return }
        do { try await c.brainForget(key: n.key); notes.removeAll { $0.key == n.key } } catch { self.error = error.localizedDescription }
    }
}
