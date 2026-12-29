// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

/// Top-level navigation. Without a session -> "Connect to server"; with a session, the
/// main surfaces. Notification taps route here.
struct RootView: View {
    @Environment(ServerStore.self) private var servers
    @State private var selectedTab: AppTab = .bots
    @State private var links = DeepLinkRouter.shared
    @State private var vaultNote: VaultNoteRef?
    @State private var meeting = MeetingSession()
    @State private var chats = ChatStore.shared
    @Environment(\.scenePhase) private var scenePhase

    enum AppTab: Hashable {
        case bots, apps, vault, brain
    }

    var body: some View {
        Group {
            if servers.client != nil {
                @Bindable var meeting = meeting
                VStack(spacing: 0) {
                MeetingBanner()
                TabView(selection: $selectedTab) {
                    Tab("Conversas", systemImage: "bubble.left.and.text.bubble.right", value: AppTab.bots) {
                        BotsView()
                    }
                    Tab("Apps", systemImage: "square.grid.2x2", value: AppTab.apps) { AppsView() }
                    Tab("Cofre", systemImage: "books.vertical", value: AppTab.vault) { VaultView() }
                    Tab("Cérebro", systemImage: "brain", value: AppTab.brain) { BrainView() }
                }
                .tabViewStyle(.sidebarAdaptable)
                .tabBarMinimizeBehavior(.onScrollDown)
                .tint(Theme.accent)
                // Another server = another world: rebuild every tab (chats, vault, sheets) from scratch.
                .id(servers.activeID)
                .sheet(item: $vaultNote) { note in
                    NavigationStack {
                        VaultFileView(path: note.path)
                            .toolbar {
                                ToolbarItem(placement: .confirmationAction) {
                                    Button("Fechar") { vaultNote = nil }
                                }
                            }
                    }
                    .id(note.path)
                }
                }
                .sheet(isPresented: $meeting.presented) { MeetingsView() }
            } else {
                LoginView()
            }
        }
        .environment(meeting)
        .environment(chats)
        .onChange(of: scenePhase) { _, phase in
            if phase == .active {
                meeting.resumeIfNeeded()
                chats.resume()
            }
        }
        .onChange(of: servers.client == nil) { _, signedOut in
            if signedOut { meeting.presented = false; meeting.reset() }
        }
        .onChange(of: servers.activeID) { _, _ in
            meeting.presented = false
            meeting.reset()
            selectedTab = .bots
            vaultNote = nil
        }
        .onOpenURL { url in
            if let link = DeepLink(url: url) { links.pending = link }
        }
        .onChange(of: links.pending, initial: true) { _, link in
            guard let link else { return }
            selectedTab = .bots
            // BotsView shows it once its account is the active one.
            if let server = link.server, server != servers.activeID {
                if servers.profiles.contains(where: { $0.id == server }) {
                    Task { await servers.switchTo(server) }
                } else {
                    links.pending = nil
                }
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: .openVaultNote)) { note in
            if let path = note.userInfo?["path"] as? String {
                vaultNote = VaultNoteRef(path: path)
            }
        }
        .onAppear {
            #if DEBUG
            // Debug only: shortcuts to capture screens in the simulator.
            let env = ProcessInfo.processInfo.environment
            switch env["NEXUS_DEBUG_TAB"] {
            case "vault": selectedTab = .vault
            case "apps": selectedTab = .apps
            case "brain": selectedTab = .brain
            default: break
            }
            if let note = env["NEXUS_DEBUG_VAULT_NOTE"] {
                DispatchQueue.main.asyncAfter(deadline: .now() + 2.5) { vaultNote = VaultNoteRef(path: note) }
            }
            if let sid = env["NEXUS_DEBUG_SESSION"] {
                DispatchQueue.main.asyncAfter(deadline: .now() + 2.5) { links.pending = DeepLink(server: nil, session: sid, bot: nil) }
            }
            #endif
        }
        .onChange(of: servers.profiles.map(\.id)) { _, _ in chats.sync() }
        .task(id: servers.sessionVersion) {
            chats.sync()
            if servers.client != nil {
                await servers.refreshStatus()
                await servers.refreshLanguage()
                await servers.refreshPermissions()
            }
        }
    }
}

struct VaultNoteRef: Identifiable {
    let path: String
    var id: String { path }
}
