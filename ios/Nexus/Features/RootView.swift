import SwiftUI

/// Navegação de topo. Sem sessão -> "Conectar ao servidor"; com sessão, as
/// superfícies principais. Toques em notificação roteiam para cá.
struct RootView: View {
    @Environment(ServerStore.self) private var servers
    @State private var selectedTab: Tab = .bots
    @State private var openSessionId: String?
    @State private var vaultNote: VaultNoteRef?

    enum Tab: Hashable {
        case bots, browser, apps, dashboards, vault, brain, settings
    }

    private var showsBrowser: Bool {
        servers.activeStatus?.features?.browserRemoteControl == true
    }

    var body: some View {
        Group {
            if servers.client != nil {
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
                    SettingsView()
                        .tabItem { Label("Ajustes", systemImage: "gearshape") }
                        .tag(Tab.settings)
                }
                .tint(Theme.accent)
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
            } else {
                LoginView()
            }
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
            // Só Debug: atalhos para capturar telas no simulador.
            let env = ProcessInfo.processInfo.environment
            switch env["NEXUS_DEBUG_TAB"] {
            case "vault": selectedTab = .vault
            case "apps": selectedTab = .apps
            case "brain": selectedTab = .brain
            case "settings": selectedTab = .settings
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
            }
        }
    }
}

struct VaultNoteRef: Identifiable {
    let path: String
    var id: String { path }
}
