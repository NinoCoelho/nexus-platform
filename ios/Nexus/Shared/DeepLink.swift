// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation

/// "Open this chat": from a notification or a tap on the Live Activity.
struct DeepLink: Equatable {
    static let scheme = "nexusplatform"

    var server: UUID?
    var session: String
    var bot: String?

    init(server: UUID?, session: String, bot: String?) {
        self.server = server
        self.session = session
        self.bot = bot.flatMap { $0.isEmpty ? nil : $0 }
    }

    /// A push payload.
    init?(userInfo: [AnyHashable: Any]) {
        guard let session = userInfo["session_id"] as? String, !session.isEmpty else { return nil }
        self.init(server: (userInfo["server_ref"] as? String).flatMap(UUID.init(uuidString:)),
                  session: session, bot: userInfo["bot_id"] as? String)
    }

    init?(url: URL) {
        guard url.scheme == Self.scheme, url.host == "chat",
              let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems else { return nil }
        let value = { (name: String) in items.first { $0.name == name }?.value }
        guard let session = value("session"), !session.isEmpty else { return nil }
        self.init(server: value("server").flatMap(UUID.init(uuidString:)), session: session, bot: value("bot"))
    }

    var url: URL {
        var parts = URLComponents()
        parts.scheme = Self.scheme
        parts.host = "chat"
        parts.queryItems = [URLQueryItem(name: "session", value: session)]
        if let server { parts.queryItems?.append(URLQueryItem(name: "server", value: server.uuidString)) }
        if let bot { parts.queryItems?.append(URLQueryItem(name: "bot", value: bot)) }
        return parts.url!
    }
}
