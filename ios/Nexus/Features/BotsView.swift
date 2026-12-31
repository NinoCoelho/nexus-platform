// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

/// Bots roster (coordinator first, like the web sidebar).
///
/// **One thread per bot.** Tapping a bot opens its single endless thread,
/// named by `bot.sessionId` (`projects.main_session_id`) and resolved
/// server-side by `SessionStore.main_session_for_bot`. The persona/archive
/// screen is one long-press away.
struct BotsView: View {
    @Environment(MeetingSession.self) private var meeting
    @Environment(ServerStore.self) private var servers
    @Environment(ChatStore.self) private var chats
    @State private var links = DeepLinkRouter.shared
    @State private var route: ChatRoute?
    @State private var path = NavigationPath()
    @State private var showSettings = false
    @State private var showAddServer = false
    @State private var showBrowser = false
    @State private var query = ""

    @State private var bots: [Bot] = []
    @State private var sessions: [SessionSummary] = []
    @State private var error: String?
    @State private var loaded = false

    /// What the detail column shows. Ids, so a reloaded list keeps the selection.
    enum ChatRoute: Hashable {
        case bot(String)
        case history(String)
        case session(String)
        case linked(session: String, bot: String?)
    }
    struct BotHistory: Hashable { let bot: Bot }

    private var shownBots: [Bot] {
        guard !query.isEmpty else { return bots }
        return bots.filter {
            [$0.name, $0.handle, $0.description ?? ""].contains { $0.localizedStandardContains(query) }
        }
    }
    private var shownSessions: [SessionSummary] {
        guard !query.isEmpty else { return [] }
        return sessions.filter { $0.archived != true && $0.title.localizedStandardContains(query) }
    }

    private func activity(_ sessionID: String?) -> SessionActivity? {
        guard let server = servers.activeID, let sessionID else { return nil }
        return chats.activity[server]?[sessionID]
    }

    var body: some View {
        NavigationSplitView {
            // The tab view already has a sidebar button; a second identical one confuses.
            sidebar.toolbar(removing: .sidebarToggle)
        } detail: {
            NavigationStack(path: $path) {
                detail
                    .navigationDestination(for: BotHistory.self) { entry in
                        BotDetailView(bot: entry.bot, sessions: sessions(for: entry.bot))
                    }
                    .navigationDestination(for: SessionSummary.self) { session in
                        ChatView(bot: bot(for: session), sessionId: session.id)
                    }
            }
        }
        .navigationSplitViewStyle(.balanced)
        .onChange(of: route) { _, _ in path = NavigationPath() }
        .onChange(of: links.pending) { _, link in open(link) }
        .onAppear { open(links.pending) }
    }

    private func open(_ link: DeepLink?) {
        guard let link, link.server == nil || link.server == servers.activeID else { return }
        route = .linked(session: link.session, bot: link.bot)
        links.pending = nil
    }

    private var sidebar: some View {
        List(selection: $route) {
            if let error {
                Section { ErrorBanner(message: error) }
            }
            ForEach(shownBots) { bot in
                NavigationLink(value: ChatRoute.bot(bot.id)) {
                    BotRow(bot: bot, activity: activity(threadId(for: bot)))
                }
                .listRowBackground(route == .bot(bot.id) ? Theme.selected : Color.clear)
                .swipeActions(edge: .trailing) {
                    Button("Arquivo", systemImage: "person.text.rectangle") { route = .history(bot.id) }
                        .tint(Theme.accent)
                }
                .swipeActions(edge: .leading) {
                    if activity(threadId(for: bot))?.unread == true {
                        Button("Lida", systemImage: "envelope.open") { markRead(bot) }
                            .tint(Theme.accent)
                    }
                }
                .contextMenu {
                    Button { route = .history(bot.id) } label: {
                        Label("Persona e arquivo", systemImage: "person.text.rectangle")
                    }
                    if activity(threadId(for: bot))?.unread == true {
                        Button { markRead(bot) } label: { Label("Marcar como lida", systemImage: "envelope.open") }
                    }
                }
            }
            if !shownSessions.isEmpty {
                Section("Conversas") {
                    ForEach(shownSessions) { session in
                        NavigationLink(value: ChatRoute.session(session.id)) {
                            SessionRow(session: session, activity: activity(session.id))
                        }
                        .listRowBackground(Color.clear)
                    }
                }
            }
        }
        .listStyle(.plain)
        .scrollContentBackground(.hidden)
        .background(Theme.background)
        .overlay {
            if !loaded && error == nil {
                ProgressView().controlSize(.large)
            } else if !query.isEmpty && shownBots.isEmpty && shownSessions.isEmpty {
                ContentUnavailableView.search(text: query)
            }
        }
        .navigationTitle("Conversas")
        .searchable(text: $query, prompt: Text("Buscar bots e conversas"))
        .refreshable { await load() }
        // Reruns when the list comes back on screen, picking up new threads.
        .task { await load() }
        .toolbar {
            ToolbarItem(placement: .topBarLeading) {
                ServerSwitcherMenu(onAdd: { showAddServer = true }, onManage: { showSettings = true })
            }
            ToolbarItemGroup(placement: .topBarTrailing) {
                if servers.canVoice {
                    Button { meeting.presented = true } label: { Image(systemName: "waveform.badge.mic") }
                        .accessibilityLabel(Text("Reuniões"))
                }
                if servers.activeStatus?.features?.browserRemoteControl == true {
                    Button { showBrowser = true } label: { Image(systemName: "safari") }
                        .accessibilityLabel("Navegador")
                }
                Button { showSettings = true } label: { Image(systemName: "gearshape") }
                    .keyboardShortcut(",")
                    .accessibilityLabel(Text("Ajustes"))
            }
        }
        .sheet(isPresented: $showSettings) { SettingsView() }
        .sheet(isPresented: $showAddServer) { LoginView(adding: true) }
        .sheet(isPresented: $showBrowser) { BrowserView().presentationDragIndicator(.visible) }
    }

    @ViewBuilder
    private var detail: some View {
        switch route {
        case .bot(let id):
            if let bot = bots.first(where: { $0.id == id }) {
                ChatView(bot: bot, sessionId: threadId(for: bot)).id(route)
            }
        case .history(let id):
            if let bot = bots.first(where: { $0.id == id }) {
                BotDetailView(bot: bot, sessions: sessions(for: bot)).id(route)
            }
        case .session(let id):
            if let session = sessions.first(where: { $0.id == id }) {
                ChatView(bot: bot(for: session), sessionId: id).id(route)
            }
        case .linked(let id, let botID):
            ChatView(bot: bots.first(where: { $0.id == botID }) ?? bots.first(where: { $0.isCoordinator }),
                     sessionId: id).id(route)
        case nil:
            ContentUnavailableView("Escolha uma conversa", systemImage: "bubble.left.and.text.bubble.right")
                .background(Theme.background)
        }
    }

    private func markRead(_ bot: Bot) {
        guard let server = servers.activeID, let sid = threadId(for: bot) else { return }
        chats.seen(chats.model(server: server, sessionID: sid, projectID: bot.id))
    }

    private func bot(for session: SessionSummary) -> Bot? {
        if let pid = session.projectId, pid != "main" {
            return bots.first(where: { $0.id == pid })
        }
        return bots.first(where: { $0.isCoordinator }) ?? bots.first(where: { $0.id == "main" })
    }

    /// The bot's one endless thread.
    ///
    /// `bot.sessionId` (`projects.main_session_id`, carried on `GET /bots`) is
    /// authoritative for every bot, the coordinator included — it used to be
    /// consulted only for the coordinator and everyone else got "the newest
    /// session with a matching project_id", which is a guess that happens to
    /// agree most of the time because that is also what
    /// `main_session_for_bot` adopts when the pointer is missing.
    ///
    /// `nil` means the bot has never been opened: `ChatView` then posts
    /// without a session id and with `project_id`, and the store resolves
    /// (and records) the thread on the first turn. Never mint one here — a
    /// client-side id is how the Chrome panel used to give one bot a chat per
    /// browser tab.
    private func threadId(for bot: Bot) -> String? {
        if let sid = bot.sessionId, !sid.isEmpty { return sid }
        // Only the coordinator has a fallback: its master session is a config
        // value and its unprojected chats are still plural.
        guard bot.isCoordinator || bot.id == "main" else { return nil }
        return sessions(for: bot).first?.id
    }

    /// Sessions belonging to a bot — the archive listing, not a chat picker.
    /// The coordinator owns both unprojected chats (project_id NULL) and
    /// chats stamped "main".
    private func sessions(for bot: Bot) -> [SessionSummary] {
        if bot.isCoordinator || bot.id == "main" {
            var seen = Set<String>()
            return sessions.filter { session in
                let owns = session.projectId == nil
                    || session.projectId == "main"
                    || session.id == bot.sessionId
                guard owns, session.archived != true, seen.insert(session.id).inserted else {
                    return false
                }
                return true
            }
        }
        return sessions.filter { $0.projectId == bot.id && $0.archived != true }
    }

    private func load() async {
        guard let client = servers.client else { return }
        do {
            async let b = client.bots()
            async let s = client.sessions(limit: 200)
            bots = try await b
            sessions = try await s
            error = nil
            loaded = true
        } catch {
            self.error = error.localizedDescription
        }
    }
}

struct BotRow: View {
    let bot: Bot
    var activity: SessionActivity?

    var body: some View {
        HStack(alignment: .top, spacing: 14) {
            Text(String(bot.name.prefix(1)).uppercased())
                .font(Theme.reading(21, weight: .semibold))
                .foregroundStyle(bot.isCoordinator ? Theme.onPrimary : Theme.accent)
                .frame(width: 42, height: 42)
                .background(bot.isCoordinator ? AnyShapeStyle(Theme.accent) : AnyShapeStyle(Color.clear), in: Circle())
                .overlay(Circle().stroke(Theme.accent.opacity(bot.isCoordinator ? 0 : 0.55), lineWidth: 1))
            VStack(alignment: .leading, spacing: 3) {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(bot.name)
                        .font(Theme.reading(20, weight: .semibold))
                        .foregroundStyle(Theme.ink)
                    Text(verbatim: "@\(bot.handle)")
                        .font(.caption)
                        .foregroundStyle(Theme.subtleText)
                }
                if let desc = bot.description, !desc.isEmpty {
                    Text(desc)
                        .font(.subheadline)
                        .foregroundStyle(Theme.inkSecondary)
                        .lineLimit(2)
                }
            }
            Spacer(minLength: 0)
            ActivityMarker(activity: activity)
                .frame(maxHeight: 42)
        }
        .padding(.vertical, 6)
    }
}

/// Running, waiting for the user, or finished unseen.
struct ActivityMarker: View {
    let activity: SessionActivity?

    var body: some View {
        if activity?.needsInput == true {
            Image(systemName: "hand.raised.fill")
                .foregroundStyle(Theme.attention)
                .accessibilityLabel("Aguardando você")
        } else if activity?.running == true {
            Image(systemName: "ellipsis")
                .font(.title3.weight(.bold))
                .foregroundStyle(Theme.accent)
                .symbolEffect(.variableColor.iterative, options: .repeating)
                .accessibilityLabel("Respondendo")
        } else if activity?.unread == true {
            Circle()
                .fill(Theme.accent)
                .frame(width: 10, height: 10)
                .accessibilityLabel("Não lida")
        }
    }
}

struct SessionRow: View {
    let session: SessionSummary
    var activity: SessionActivity?
    var current = false

    var body: some View {
        HStack {
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 6) {
                    Text(session.title.isEmpty ? L10n.tr("Sem título") : session.title)
                        .font(.body)
                        .lineLimit(1)
                    if current {
                        Text("atual")
                            .font(.caption2.weight(.semibold))
                            .foregroundStyle(Theme.accent)
                    }
                }
                if let count = session.messageCount {
                    Text("\(count) mensagens")
                        .font(.caption)
                        .foregroundStyle(Theme.subtleText)
                }
            }
            Spacer(minLength: 0)
            ActivityMarker(activity: activity)
        }
    }
}

// MARK: - Bot workspace (persona + archive; reached from chat toolbar or long-press)
//
// This is where a bot's history lives now that the roster row is its
// conversation: the current thread plus any older ones kept around, openable
// read-only and archivable. There is deliberately no "New chat" — a bot has
// one thread, and an affordance that mints a second one is the thing the
// single-thread model removed.

struct BotDetailView: View {
    let bot: Bot
    let sessions: [SessionSummary]

    @Environment(ServerStore.self) private var servers
    @Environment(ChatStore.self) private var chats
    @State private var archived: Set<String> = []
    @State private var archiving: SessionSummary?

    private var visibleSessions: [SessionSummary] {
        sessions.filter { !archived.contains($0.id) }
    }

    var body: some View {
        List {
            if let persona = bot.persona, !persona.isEmpty {
                Section("Persona") {
                    Text(persona)
                        .font(.callout)
                        .foregroundStyle(Theme.subtleText)
                }
            }
            Section("Conversas") {
                if visibleSessions.isEmpty {
                    Text("Nada ainda. Toque no bot para começar a conversa.")
                        .foregroundStyle(Theme.subtleText)
                }
                ForEach(visibleSessions) { session in
                    NavigationLink(value: session) {
                        SessionRow(session: session,
                                   activity: servers.activeID.flatMap { chats.activity[$0]?[session.id] },
                                   current: bot.sessionId == session.id)
                    }
                    .swipeActions {
                        // The current thread is not archivable from here:
                        // nothing would point at the bot afterwards. Swapping
                        // threads is PATCH /bots/{id}/thread, which archives
                        // the outgoing one atomically.
                        if bot.sessionId != session.id {
                            Button("Arquivar", systemImage: "archivebox") {
                                archiving = session
                            }
                            .tint(.orange)
                        }
                    }
                }
            }
        }
        .scrollContentBackground(.hidden)
        .background(Theme.background)
        .navigationTitle(bot.name)
        .navigationBarTitleDisplayMode(.inline)
        .confirmationDialog("Arquivar esta conversa?", isPresented: Binding(get: { archiving != nil }, set: { if !$0 { archiving = nil } }),
                            titleVisibility: .visible, presenting: archiving) { session in
            Button("Arquivar") {
                archived.insert(session.id)
                Task { await archive(session) }
            }
        } message: { session in
            Text("“\(session.title.isEmpty ? L10n.tr("Sem título") : session.title)” sai da lista. Você pode restaurá-la na web, em Sessões.")
        }
    }

    private func archive(_ session: SessionSummary) async {
        guard let client = servers.client else { return }
        try? await client.archiveSession(id: session.id)
    }
}
