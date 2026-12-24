// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI
import UserNotifications
import UIKit

struct SettingsView: View {
    @Environment(ServerStore.self) private var servers
    @State private var pushEnabled = false
    @State private var confirmSignOut = false
    @State private var showAddServer = false
    @State private var removing: ServerProfile?
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            List {
                accountSection
                serversSection
                serverSection
                pushSection
                aboutSection
                Section {
                    Button("Sair desta conta", role: .destructive) { confirmSignOut = true }
                } footer: {
                    Text("Revoga a sessão do servidor ativo e apaga o token e a senha dele neste aparelho. Os outros servidores continuam conectados.")
                }
            }
            .scrollContentBackground(.hidden)
            .background(Theme.background)
            .navigationTitle("Ajustes")
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Fechar") { dismiss() }
                }
            }
            .sheet(isPresented: $showAddServer) { LoginView(adding: true) }
            .confirmationDialog("Remover este servidor?", isPresented: Binding(get: { removing != nil }, set: { if !$0 { removing = nil } }), titleVisibility: .visible, presenting: removing) { p in
                Button("Remover \(p.name)", role: .destructive) { Task { await servers.signOut(p.id) } }
                Button("Cancelar", role: .cancel) {}
            } message: { p in
                Text("\(p.email) sai deste aparelho e a sessão é revogada no servidor.")
            }
            .confirmationDialog("Sair desta conta?", isPresented: $confirmSignOut, titleVisibility: .visible) {
                Button("Sair", role: .destructive) { Task { await servers.signOut() } }
                Button("Cancelar", role: .cancel) {}
            }
        }
    }

    // MARK: - Conta / servidor

    private var accountSection: some View {
        Section("Conta") {
            LabeledContent("E-mail", value: servers.profile?.email ?? "—")
            LabeledContent("Sessão") {
                Text(servers.isPaired || servers.rememberPassword ? L10n.tr("Renovada automaticamente") : L10n.tr("Expira e pede login"))
                    .foregroundStyle(Theme.subtleText)
            }
        }
        .listRowBackground(Theme.panel)
    }

    private var serversSection: some View {
        Section {
            ForEach(servers.profiles) { p in
                Button {
                    Task { await servers.switchTo(p.id) }
                } label: {
                    HStack {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(p.name).foregroundStyle(Theme.ink)
                            Text(p.email).font(.footnote).foregroundStyle(Theme.subtleText)
                        }
                        Spacer()
                        if p.id == servers.activeID {
                            Image(systemName: "checkmark").foregroundStyle(Theme.accent)
                        }
                    }
                }
                .swipeActions {
                    Button("Remover", role: .destructive) { removing = p }
                }
            }
            Button { showAddServer = true } label: { Label("Adicionar servidor…", systemImage: "plus") }
        } header: {
            Text("Servidores")
        } footer: {
            Text("Toque para trocar de servidor. Deslize para remover.")
        }
        .listRowBackground(Theme.panel)
    }

    private var serverSection: some View {
        Section("Servidor") {
            LabeledContent("Endereço", value: servers.profile?.serverURL.absoluteString ?? "—")
            if let status = servers.activeStatus {
                if let version = status.version {
                    LabeledContent("Versão", value: version)
                }
                featureRows(status.features)
            } else {
                if let error = servers.lastError {
                    ErrorBanner(message: error)
                }
                Button("Tentar de novo") {
                    Task { await servers.refreshStatus() }
                }
            }
        }
        .listRowBackground(Theme.panel)
    }

    @ViewBuilder
    private func featureRows(_ features: ServerFeatures?) -> some View {
        if let features {
            LabeledContent("Controle do navegador") {
                Text(features.browserRemoteControl == true ? L10n.tr("Ativo") : L10n.tr("Desligado"))
                    .foregroundStyle(features.browserRemoteControl == true ? Theme.zoneOk : Theme.subtleText)
            }
        }
    }

    // MARK: - Notifications

    private var pushSection: some View {
        Section {
            Toggle("Avisos de perguntas e confirmações", isOn: $pushEnabled)
                .tint(Theme.accent)
                .onChange(of: pushEnabled) { _, enabled in
                    if enabled {
                        Task { await registerForPush() }
                    } else {
                        UserDefaults.standard.set(false, forKey: "nexus.push.enabled")
                    }
                }
        } header: {
            Text("Notificações")
        } footer: {
            Text("Quando o app está fechado, pedidos de confirmação do bot chegam como notificação. O envio depende de o servidor ter o APNs configurado.")
        }
        .listRowBackground(Theme.panel)
        .onAppear {
            pushEnabled = UserDefaults.standard.bool(forKey: "nexus.push.enabled")
        }
    }

    private func registerForPush() async {
        UserDefaults.standard.set(pushEnabled, forKey: "nexus.push.enabled")
        guard pushEnabled else { return }
        let center = UNUserNotificationCenter.current()
        guard let granted = try? await center.requestAuthorization(options: [.alert, .sound, .badge]), granted else {
            pushEnabled = false
            UserDefaults.standard.set(false, forKey: "nexus.push.enabled")
            return
        }
        await MainActor.run {
            UIApplication.shared.registerForRemoteNotifications()
        }
    }

    // MARK: - Sobre

    private var aboutSection: some View {
        Section("Sobre") {
            LabeledContent("Nexus", value: Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "1.0")
            LabeledContent("Build", value: BuildInfo.stamp)
        }
        .listRowBackground(Theme.panel)
    }
}

extension Array {
    subscript(safe index: Int) -> Element? {
        indices.contains(index) ? self[index] : nil
    }
}
