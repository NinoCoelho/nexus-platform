// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import ActivityKit
import Foundation

/// The Live Activity of one running turn. Compiled into the app and the widget extension.
struct TurnActivityAttributes: ActivityAttributes {
    /// Must match the gateway's `content-state` (push_turns.py).
    struct ContentState: Codable, Hashable {
        /// running | needsInput | finished | failed | cancelled
        var status: String
        var tool: String
    }

    var sessionID: String
    /// The app's id for the account, echoed by the gateway in pushes.
    var serverRef: String
    var botID: String
    var title: String
    var startedAt: Date

    var link: DeepLink {
        DeepLink(server: UUID(uuidString: serverRef), session: sessionID, bot: botID)
    }
}
