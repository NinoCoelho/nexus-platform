// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

/// Quick switch between saved servers (header of Conversas). The full list, with removal,
/// lives in Settings › Servers.
struct ServerSwitcherMenu: View {
    @Environment(ServerStore.self) private var servers
    var onAdd: () -> Void
    var onManage: () -> Void

    var body: some View {
        Menu {
            ForEach(servers.profiles) { p in
                Button {
                    Task { await servers.switchTo(p.id) }
                } label: {
                    if p.id == servers.activeID {
                        Label("\(p.name) · \(p.email)", systemImage: "checkmark")
                    } else {
                        Text("\(p.name) · \(p.email)")
                    }
                }
            }
            Divider()
            Button { onAdd() } label: { Label("Adicionar servidor…", systemImage: "plus") }
            Button { onManage() } label: { Label("Gerenciar servidores", systemImage: "gearshape") }
        } label: {
            HStack(spacing: 4) {
                Text("Conectado a \(servers.profile?.name ?? L10n.tr("servidor"))")
                    .lineLimit(1)
                Image(systemName: "chevron.up.chevron.down").font(.caption2)
            }
            .font(.subheadline)
            .foregroundStyle(Theme.subtleText)
        }
        .accessibilityIdentifier("server-switcher")
    }
}
