// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

/// Quadro kanban: colunas roláveis com snap, cartões com prioridade/etiquetas/prazo,
/// mover por arrastar ou menu, editar e criar cartões.
struct KanbanView: View {
    let path: String
    @Environment(ServerStore.self) private var servers
    @State private var board: KanbanBoard?
    @State private var error: String?
    @State private var editing: KanbanCard?
    @State private var newCardLane: KanbanLane?

    var body: some View {
        Group {
            if let board {
                ScrollView {
                  ScrollView(.horizontal) {
                    LazyHStack(alignment: .top, spacing: 12) {
                        ForEach(board.lanes) { lane in
                            LaneColumn(lane: lane, board: board,
                                       onOpen: { editing = $0 },
                                       onAdd: { newCardLane = lane },
                                       onMove: { card, to in Task { await move(card, to: to) } },
                                       onRetry: { card, mode in Task { await retry(card, mode: mode) } })
                                .containerRelativeFrame(.horizontal) { w, _ in min(w * 0.82, 340) }
                        }
                    }
                    .scrollTargetLayout()
                    .padding(.horizontal, 16)
                    .padding(.vertical, 8)
                }
                .scrollTargetBehavior(.viewAligned)
                }
            } else if let error {
                ErrorBanner(message: error).padding()
            } else {
                ProgressView()
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        .background(Theme.background)
        .navigationTitle(board?.title ?? (path as NSString).lastPathComponent)
        .navigationBarTitleDisplayMode(.inline)
        .task { await load() }
        .refreshable { await load() }
        .sheet(item: $editing) { card in
            CardSheet(path: path, card: card) { await load() }
        }
        .sheet(item: $newCardLane) { lane in
            NewCardSheet(path: path, lane: lane) { await load() }
        }
    }

    private func retry(_ cardId: String, mode: String) async {
        guard let client = servers.client else { return }
        do {
            try await client.kanbanRetryCard(path: path, id: cardId, mode: mode)
            await load()
        } catch { self.error = error.localizedDescription }
    }

    private func load() async {
        guard let client = servers.client else { return }
        do { board = try await client.kanbanBoard(path: path); error = nil }
        catch { self.error = error.localizedDescription }
    }

    private func move(_ cardId: String, to laneId: String) async {
        guard let client = servers.client, let board else { return }
        guard let from = board.lanes.first(where: { $0.cards.contains { $0.id == cardId } }), from.id != laneId else { return }
        UIImpactFeedbackGenerator(style: .light).impactOccurred()
        do {
            try await client.kanbanPatchCard(path: path, id: cardId, patch: ["lane": .string(laneId)])
            await load()
        } catch { self.error = error.localizedDescription }
    }
}

private struct LaneColumn: View {
    let lane: KanbanLane
    let board: KanbanBoard
    let onOpen: (KanbanCard) -> Void
    let onAdd: () -> Void
    let onMove: (String, String) -> Void
    let onRetry: (String, String) -> Void
    @State private var targeted = false

    private var overWip: Bool { lane.wip_limit.map { lane.cards.count > $0 } ?? false }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                Circle().fill(Theme.token(lane.color)).frame(width: 8, height: 8)
                Text(lane.title).font(.headline)
                Text(lane.wip_limit.map { "\(lane.cards.count)/\($0)" } ?? "\(lane.cards.count)")
                    .font(.caption.monospacedDigit())
                    .foregroundStyle(overWip ? Theme.danger : Theme.subtleText)
                Spacer()
                Button(action: onAdd) { Image(systemName: "plus") }
                    .accessibilityLabel(Text("Novo cartão"))
            }
            VStack(spacing: 8) {
                ForEach(lane.cards) { card in
                    CardRow(card: card, onRetry: { mode in onRetry(card.id, mode) })
                        .onTapGesture { onOpen(card) }
                        .draggable(card.id)
                        .contextMenu {
                            Menu("Mover para…") {
                                ForEach(board.lanes.filter { $0.id != lane.id }) { other in
                                    Button(other.title) { onMove(card.id, other.id) }
                                }
                            }
                        }
                }
                if lane.cards.isEmpty {
                    Text("Sem cartões").font(.footnote).foregroundStyle(Theme.subtleText)
                        .frame(maxWidth: .infinity, minHeight: 60)
                }
            }
        }
        .padding(12)
        .frame(minHeight: 280, alignment: .top)
        .background(RoundedRectangle(cornerRadius: 14).fill(targeted ? Theme.selected : Theme.panel))
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Theme.border))
        .dropDestination(for: String.self) { ids, _ in
            guard let id = ids.first else { return false }
            onMove(id, lane.id)
            return true
        } isTargeted: { targeted = $0 }
    }
}

private struct CardRow: View {
    let card: KanbanCard
    var onRetry: (String) -> Void = { _ in }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .top, spacing: 6) {
                if let p = card.priority, !p.isEmpty {
                    Circle().fill(Self.priorityColor(p)).frame(width: 8, height: 8).padding(.top, 6)
                }
                Text(card.title).font(Theme.reading(16)).foregroundStyle(Theme.ink)
                    .frame(maxWidth: .infinity, alignment: .leading)
                statusIcon
            }
            if let body = card.body, !body.isEmpty {
                Text(body).font(.footnote).foregroundStyle(Theme.subtleText).lineLimit(2)
            }
            let labels = card.labels ?? []
            if !labels.isEmpty || card.due != nil {
                FlowLayout(spacing: 4) {
                    ForEach(labels, id: \.self) { Badge(text: $0) }
                    if let due = card.due, !due.isEmpty {
                        Label(due, systemImage: "calendar")
                            .font(.caption2).foregroundStyle(Self.isOverdue(due) ? Theme.danger : Theme.subtleText)
                    }
                }
            }
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 10).fill(Theme.elevated))
        .overlay(RoundedRectangle(cornerRadius: 10).stroke(Theme.border))
        .contentShape(Rectangle())
    }

    @ViewBuilder private var statusIcon: some View {
        switch card.status {
        case "running":
            HStack(spacing: 4) {
                if let k = card.retries, k > 0 {
                    Text("tentativa \(k)").font(.caption2).foregroundStyle(Theme.subtleText)
                }
                ProgressView().controlSize(.small)
            }
        case "done": Image(systemName: "checkmark.circle.fill").foregroundStyle(Theme.zoneOk)
        case "failed":
            // Falhou depois dos retries automáticos: o ícone abre o retry manual.
            Menu {
                if let why = Self.errorText(card.error) { Text(why) }
                if card.session_id != nil {
                    Button { onRetry("continue") } label: { Label("Continuar de onde parou", systemImage: "arrow.clockwise") }
                }
                Button { onRetry("restart") } label: { Label("Recomeçar do zero", systemImage: "arrow.counterclockwise") }
            } label: {
                Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(Theme.danger)
                    .frame(minWidth: 28, minHeight: 28)
            }
            .accessibilityLabel(Text("Falhou — opções de retry"))
        default: EmptyView()
        }
    }

    static func errorText(_ e: String?) -> String? {
        switch e {
        case "iteration_limit": return "Esgotou o limite de iterações."
        case "exception": return "Erro interno durante a execução."
        case "incomplete": return "A execução terminou sem concluir."
        case "cancelled": return "Parado manualmente."
        default: return nil
        }
    }

    static func priorityColor(_ p: String) -> Color {
        switch p {
        case "urgent": return Theme.danger
        case "high": return Theme.attention
        case "med": return Theme.zoneWarn
        default: return Theme.subtleText
        }
    }

    static func isOverdue(_ due: String) -> Bool {
        guard let d = DateParsing.date(due) else { return false }
        return d < Calendar.current.startOfDay(for: Date())
    }
}

private struct CardSheet: View {
    let path: String
    let card: KanbanCard
    let onSaved: () async -> Void
    @Environment(ServerStore.self) private var servers
    @Environment(\.dismiss) private var dismiss
    @State private var title = ""
    @State private var bodyText = ""
    @State private var priority = ""
    @State private var hasDue = false
    @State private var due = Date()
    @State private var labels = ""
    @State private var error: String?
    @State private var confirmDelete = false

    var body: some View {
        NavigationStack {
            Form {
                if let error { Section { ErrorBanner(message: error) } }
                Section { TextField("Título", text: $title) }
                Section("Descrição") { TextField("Descrição", text: $bodyText, axis: .vertical).lineLimit(3...10) }
                Section {
                    Picker("Prioridade", selection: $priority) {
                        Text("Nenhuma").tag("")
                        Text("Baixa").tag("low"); Text("Média").tag("med")
                        Text("Alta").tag("high"); Text("Urgente").tag("urgent")
                    }
                    Toggle("Prazo", isOn: $hasDue)
                    if hasDue { DatePicker("Data", selection: $due, displayedComponents: .date) }
                    TextField("Etiquetas (vírgula)", text: $labels).textInputAutocapitalization(.never)
                }
                Section { Button("Excluir cartão", role: .destructive) { confirmDelete = true } }
            }
            .navigationTitle("Cartão")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancelar") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) { Button("Salvar") { Task { await save() } }.disabled(title.trimmingCharacters(in: .whitespaces).isEmpty) }
            }
            .confirmationDialog("Excluir este cartão?", isPresented: $confirmDelete, titleVisibility: .visible) {
                Button("Excluir", role: .destructive) { Task { await remove() } }
            }
            .onAppear {
                title = card.title; bodyText = card.body ?? ""; priority = card.priority ?? ""
                labels = (card.labels ?? []).joined(separator: ", ")
                if let d = card.due.flatMap(DateParsing.date) { hasDue = true; due = d }
            }
        }
        .presentationDetents([.medium, .large])
    }

    private func save() async {
        guard let client = servers.client else { return }
        let tags = labels.split(separator: ",").map { AnyJSON.string($0.trimmingCharacters(in: .whitespaces)) }.filter { $0 != .string("") }
        let patch: [String: AnyJSON] = [
            "title": .string(title), "body": .string(bodyText),
            "priority": priority.isEmpty ? .null : .string(priority),
            "due": hasDue ? .string(DateParsing.dayString(due)) : .null,
            "labels": .array(tags),
        ]
        do { try await client.kanbanPatchCard(path: path, id: card.id, patch: patch); await onSaved(); dismiss() }
        catch { self.error = error.localizedDescription }
    }

    private func remove() async {
        guard let client = servers.client else { return }
        do { try await client.kanbanDeleteCard(path: path, id: card.id); await onSaved(); dismiss() }
        catch { self.error = error.localizedDescription }
    }
}

private struct NewCardSheet: View {
    let path: String
    let lane: KanbanLane
    let onSaved: () async -> Void
    @Environment(ServerStore.self) private var servers
    @Environment(\.dismiss) private var dismiss
    @State private var title = ""
    @State private var bodyText = ""
    @State private var error: String?

    var body: some View {
        NavigationStack {
            Form {
                if let error { Section { ErrorBanner(message: error) } }
                Section(lane.title) {
                    TextField("Título", text: $title)
                    TextField("Descrição", text: $bodyText, axis: .vertical).lineLimit(2...6)
                }
            }
            .navigationTitle("Novo cartão")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancelar") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Adicionar") { Task { await add() } }.disabled(title.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
        }
        .presentationDetents([.medium])
    }

    private func add() async {
        guard let client = servers.client else { return }
        do { try await client.kanbanAddCard(path: path, lane: lane.id, title: title, body: bodyText); await onSaved(); dismiss() }
        catch { self.error = error.localizedDescription }
    }
}

/// Datas "YYYY-MM-DD" / ISO do vault.
enum DateParsing {
    private static let dayFmt: DateFormatter = {
        let f = DateFormatter(); f.dateFormat = "yyyy-MM-dd"; f.locale = Locale(identifier: "en_US_POSIX"); return f
    }()
    static func date(_ s: String) -> Date? {
        if let d = dayFmt.date(from: String(s.prefix(10))), s.count <= 10 { return d }
        let iso = ISO8601DateFormatter()
        iso.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let d = iso.date(from: s) { return d }
        iso.formatOptions = [.withInternetDateTime]
        if let d = iso.date(from: s) { return d }
        return dayFmt.date(from: String(s.prefix(10)))
    }
    static func dayString(_ d: Date) -> String { dayFmt.string(from: d) }
    static func isoString(_ d: Date) -> String {
        let iso = ISO8601DateFormatter(); iso.formatOptions = [.withInternetDateTime]; return iso.string(from: d)
    }
}
