// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

/// Top-level navigation. Without a session -> "Connect to server"; with a session, the
/// main surfaces. Notification taps route here.
struct RootView: View {
    @Environment(ServerStore.self) private var servers
    @State private var selectedTab: Tab = .bots
    @State private var openSessionId: String?
    @State private var vaultNote: VaultNoteRef?
    @State private var meeting = MeetingSession()
    @Environment(\.scenePhase) private var scenePhase

    enum Tab: Hashable {
        case bots, browser, apps, dashboards, vault, brain
    }

    private var showsBrowser: Bool {
        servers.activeStatus?.features?.browserRemoteControl == true
    }

    var body: some View {
        Group {
            if servers.client != nil {
                @Bindable var meeting = meeting
                VStack(spacing: 0) {
                MeetingBanner()
                TabView(selection: $selectedTab) {
                    BotsView(openSessionId: $openSessionId)
                        .tabItem { Label("Conversas", systemImage: "bubble.left.and.text.bubble.right") }
                        .tag(Tab.bots)
                    if showsBrowser {
                        BrowserView()
                            .tabItem { Label("Navegador", systemImage: "safari") }
                            .tag(Tab.browser)
                    }
                    AppsView()
                        .tabItem { Label("Apps", systemImage: "square.grid.2x2") }
                        .tag(Tab.apps)
                    DashboardsView()
                        .tabItem { Label("Dashboards", systemImage: "chart.bar.xaxis") }
                        .tag(Tab.dashboards)
                    VaultView()
                        .tabItem { Label("Cofre", systemImage: "books.vertical") }
                        .tag(Tab.vault)
                    BrainView()
                        .tabItem { Label("Cérebro", systemImage: "brain") }
                        .tag(Tab.brain)
                }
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
        .onChange(of: scenePhase) { _, phase in
            if phase == .active { meeting.resumeIfNeeded() }
        }
        .onChange(of: servers.client == nil) { _, signedOut in
            if signedOut { meeting.presented = false; meeting.reset() }
        }
        .onChange(of: servers.activeID) { _, _ in
            meeting.presented = false
            meeting.reset()
            selectedTab = .bots
            openSessionId = nil
            vaultNote = nil
        }
        .onReceive(NotificationCenter.default.publisher(for: .openSession)) { note in
            if let sid = note.userInfo?["session_id"] as? String {
                openSessionId = sid
                selectedTab = .bots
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
                DispatchQueue.main.asyncAfter(deadline: .now() + 2.5) { openSessionId = sid }
            }
            #endif
        }
        .task(id: servers.sessionVersion) {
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
