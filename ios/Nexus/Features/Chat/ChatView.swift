// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

/// Finds the chat's model in the app-wide store: the transcript and the streams
/// live there, so leaving the screen or switching accounts interrupts nothing.
struct ChatView: View {
    let bot: Bot?
    /// nil → new chat; the session is created by the first POST /chat/stream.
    let sessionId: String?

    @Environment(ServerStore.self) private var servers
    @Environment(ChatStore.self) private var chats
    @State private var model: ChatSessionModel?

    var body: some View {
        if let model {
            ChatScreen(bot: bot, model: model)
        } else {
            Theme.background.onAppear {
                guard let server = servers.activeID else { return }
                model = chats.model(server: server, sessionID: sessionId, projectID: bot.map(\.id))
            }
        }
    }
}
