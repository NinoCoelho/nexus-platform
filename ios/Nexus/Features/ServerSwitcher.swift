// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

/// Quick switch between saved servers (header of Conversas). The full list, with removal,
/// lives in Settings › Servers.
struct ServerSwitcherMenu: View {
    @Environment(ServerStore.self) private var servers
    @Environment(ChatStore.self) private var chats
    var onAdd: () -> Void
    var onManage: () -> Void

    /// The most urgent thing happening on an account.
    private func status(_ id: UUID) -> String? {
        let all = chats.activity[id]?.values.map { $0 } ?? []
        if all.contains(where: \.needsInput) { return L10n.tr("Aguardando você") }
        if all.contains(where: \.running) { return L10n.tr("Respondendo") }
        if all.contains(where: \.unread) { return L10n.tr("Resposta nova") }
        return nil
    }

    private var elsewhere: Bool {
        servers.profiles.contains { $0.id != servers.activeID && status($0.id) != nil }
    }

    var body: some View {
        Menu {
            ForEach(servers.profiles) { p in
                Button {
                    Task { await servers.switchTo(p.id) }
                } label: {
                    Text(verbatim: "\(p.name) · \(p.email)")
                    if let status = status(p.id) { Text(status) }
                    if p.id == servers.activeID { Image(systemName: "checkmark") }
                }
            }
            Divider()
            Button { onAdd() } label: { Label("Adicionar servidor…", systemImage: "plus") }
            Button { onManage() } label: { Label("Gerenciar servidores", systemImage: "gearshape") }
        } label: {
            HStack(spacing: 4) {
                Text(servers.profile?.name ?? L10n.tr("servidor"))
                    .lineLimit(1)
                    .frame(maxWidth: 130)
                Image(systemName: "chevron.up.chevron.down").font(.caption2)
                if elsewhere {
                    Circle().fill(Theme.attention).frame(width: 7, height: 7)
                }
            }
            .font(.subheadline)
        }
        .accessibilityIdentifier("server-switcher")
        .accessibilityLabel("Conectado a \(servers.profile?.name ?? L10n.tr("servidor"))")
        .accessibilityValue(elsewhere ? L10n.tr("Há novidades em outra conta") : "")
    }
}
