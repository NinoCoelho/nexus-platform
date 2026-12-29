// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

/// One chat: transcript, composer and the prompts waiting on the user.
struct ChatScreen: View {
    let bot: Bot?
    let model: ChatSessionModel

    @Environment(ServerStore.self) private var servers
    @State private var options = ChatOptions()
    @State private var search = ChatSearch()
    @State private var showContextCard = false
    @State private var showClearConfirm = false
    @State private var showUndoConfirm = false
    @State private var showBrowser = false
    @State private var selection: SelectedText?
    /// Prompt the user swiped away: it stays reachable from the banner.
    @State private var hiddenRequest: String?
    @State private var finished = 0

    private var client: NexusClient? { servers.context(model.serverID)?.client }
    private var title: String {
        model.title.isEmpty ? (bot?.name ?? L10n.tr("Conversa")) : model.title
    }
    private var canUndo: Bool {
        !model.running && !model.items.isEmpty && model.sessionID != nil && model.pending == nil
    }
    private var showsBrowser: Bool { servers.activeStatus?.features?.browserRemoteControl == true }

    var body: some View {
        ChatTranscript(model: model, options: options, search: search, client: client,
                       onSelect: { selection = SelectedText(text: $0) })
            .safeAreaBar(edge: .top) {
                if search.active {
                    ChatSearchBar(search: search, items: model.items)
                }
            }
            .safeAreaBar(edge: .bottom) {
                VStack(spacing: Theme.Space.s) {
                    if let paused = model.state.paused {
                        PausedBanner(paused: paused, busy: model.running) {
                            Task { await model.resumePaused() }
                        }
                    }
                    if let request = model.pending, request.id == hiddenRequest {
                        ApprovalBanner(prompt: request.prompt) { hiddenRequest = nil }
                    }
                    ChatComposer(model: model, options: options, client: client)
                }
            }
            .background(Theme.background)
            .overlay(alignment: .top) {
                if let error = model.error {
                    ErrorBanner(message: error) { model.report(nil) }
                        .padding(.horizontal, Theme.Space.m)
                        .padding(.top, Theme.Space.xs)
                        .transition(.move(edge: .top).combined(with: .opacity))
                }
            }
            .animation(.easeInOut(duration: 0.25), value: model.error)
            // Menu items only answer shortcuts while the menu is open.
            .background {
                Group {
                    Button("Buscar na conversa") { search.open() }.keyboardShortcut("f")
                    Button("Limpar contexto") { showClearConfirm = true }.keyboardShortcut("n")
                        .disabled(model.running || model.sessionID == nil)
                }
                .opacity(0)
                .accessibilityHidden(true)
            }
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { toolbar }
            .onAppear { model.appear() }
            .onDisappear { model.disappear() }
            .task { await options.load(serverID: model.serverID, client: client) }
            .onChange(of: model.running) { was, now in
                if was && !now { finished += 1 }
            }
            .sensoryFeedback(.success, trigger: finished)
            .sensoryFeedback(.warning, trigger: model.pending?.id) { _, new in new != nil }
            .sheet(item: pendingSheet) { request in
                ApprovalSheet(request: request, error: model.error) { answer in
                    Task { await model.respond(answer) }
                } onCancel: {
                    Task { await model.cancelPrompt() }
                }
            }
            .sheet(item: $selection) { TextSelectionSheet(text: $0.text) }
            .sheet(isPresented: $showBrowser) {
                BrowserView().presentationDragIndicator(.visible)
            }
            .confirmationDialog("Limpar o contexto?", isPresented: $showClearConfirm, titleVisibility: .visible) {
                Button("Limpar contexto", role: .destructive) {
                    Task { await model.clearContext() }
                }
                Button("Cancelar", role: .cancel) {}
            } message: {
                Text("Esta conversa vai para o arquivo (restaurável no espaço do bot) e um contexto novo começa. O bot guarda um resumo na memória e ainda consegue recuperar detalhes quando precisar.")
            }
            .confirmationDialog("Desfazer o último turno?", isPresented: $showUndoConfirm, titleVisibility: .visible) {
                Button("Desfazer", role: .destructive) {
                    Task { await model.undoLastTurn() }
                }
                Button("Cancelar", role: .cancel) {}
            } message: {
                Text("A última resposta e a sua mensagem serão removidas. Seu texto volta para o campo de digitação, para editar e reenviar.")
            }
    }

    private var pendingSheet: Binding<PendingRequest?> {
        Binding(
            get: { model.pending.flatMap { $0.id == hiddenRequest ? nil : $0 } },
            set: { if $0 == nil { hiddenRequest = model.pending?.id } }
        )
    }

    @ToolbarContentBuilder
    private var toolbar: some ToolbarContent {
        if model.sessionID != nil || model.state.context != nil {
            ToolbarItem(placement: .topBarTrailing) {
                Button { showContextCard = true } label: {
                    ContextRing(snapshot: model.state.context)
                }
                .popover(isPresented: $showContextCard) {
                    ContextCard(snapshot: model.state.context)
                        .presentationCompactAdaptation(.popover)
                }
            }
        }
        ToolbarItem(placement: .topBarTrailing) {
            Menu {
                Button { search.open() } label: {
                    Label("Buscar na conversa", systemImage: "magnifyingglass")
                }
                if let bot {
                    NavigationLink(value: BotsView.BotHistory(bot: bot)) {
                        Label("Todas as conversas", systemImage: "clock.arrow.circlepath")
                    }
                }
                if showsBrowser {
                    Button { showBrowser = true } label: { Label("Navegador", systemImage: "safari") }
                }
                if canUndo {
                    Button { showUndoConfirm = true } label: {
                        Label("Desfazer último turno", systemImage: "arrow.uturn.backward")
                    }
                }
                if model.sessionID != nil {
                    Divider()
                    Button(role: .destructive) { showClearConfirm = true } label: {
                        Label("Limpar contexto", systemImage: "eraser")
                    }
                    .disabled(model.running)
                }
            } label: {
                Image(systemName: "ellipsis")
            }
            .accessibilityLabel("Mais ações")
        }
    }
}

struct SelectedText: Identifiable {
    let id = UUID()
    let text: String
}

private struct PausedBanner: View {
    let paused: PausedTurn
    let busy: Bool
    let resume: () -> Void

    var body: some View {
        HStack {
            Label("Turno pausado pelo limite do provedor.", systemImage: "pause.circle")
                .font(.footnote)
            Spacer()
            Button("Retomar", action: resume)
                .buttonStyle(.glassProminent)
                .disabled(busy)
        }
        .padding(Theme.Space.m)
        .glassEffect(.regular, in: RoundedRectangle(cornerRadius: Theme.Radius.card))
        .padding(.horizontal, Theme.Space.m)
    }
}
