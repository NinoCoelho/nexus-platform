// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation

// What the app and the share extension have in common: the App Group, the saved
// accounts and who holds each account's session.

enum AppGroup {
    /// Also the Keychain access group the two processes share.
    static let id = "group.br.com.opex.nexus-platform"
}

/// Whoever holds the session token and knows how to renew it. `NexusClient` asks
/// on every request (the token changes after a renewal) and, on receiving a
/// 401, asks for a renewal before giving up.
protocol SessionAuthority: AnyObject {
    var currentToken: String? { get }
    /// Tries to obtain a new token (silent re-login, if the user opted to
    /// store the password). `rejected` is the token that just got a 401 —
    /// if it has already changed, another call renewed it and retrying is enough.
    func renewSession(rejected: String?) async -> Bool
    /// The session could not be renewed: ask for login again.
    func sessionRejected()
}

/// Kinds of per-account secret. The Keychain account is `"<kind>.<profile id>"`.
enum AccountSecret: String, CaseIterable {
    case token = "session-token"
    /// The app's only persistent secret when paired by QR / Entra ID (revocable on the server).
    case device = "device-token"
    case password = "session-password"

    func account(_ id: UUID) -> String { "\(rawValue).\(id.uuidString)" }
}

/// The account list, copied to the App Group for the share extension. The app's
/// own defaults stay the source of truth. Secrets are never written here.
struct SharedAccounts: Codable, Equatable {
    var profiles: [ServerProfile]
    var active: UUID?

    private static let key = "nexus.platform.sharedAccounts.v1"

    static func load(from defaults: UserDefaults? = UserDefaults(suiteName: AppGroup.id)) -> SharedAccounts {
        defaults?.data(forKey: key).flatMap { try? JSONDecoder().decode(SharedAccounts.self, from: $0) }
            ?? SharedAccounts(profiles: [], active: nil)
    }

    func save(to defaults: UserDefaults? = UserDefaults(suiteName: AppGroup.id)) {
        defaults?.set(try? JSONEncoder().encode(self), forKey: Self.key)
    }
}

/// The extension's session: reads the app's secrets and renews like the app does,
/// but never deletes anything — signing out is the app's decision.
final class SharedSession: SessionAuthority {
    private let profile: ServerProfile
    private let auth: AuthClient

    init(profile: ServerProfile, auth: AuthClient = AuthClient()) {
        self.profile = profile
        self.auth = auth
    }

    var currentToken: String? { Keychain.getString(account: AccountSecret.token.account(profile.id)) }

    func renewSession(rejected: String?) async -> Bool {
        if let rejected, let now = currentToken, now != rejected { return true }
        let token: String?
        if let device = Keychain.getString(account: AccountSecret.device.account(profile.id)) {
            token = try? await auth.renew(server: profile.serverURL, deviceToken: device, version: "share")
        } else if let password = Keychain.getString(account: AccountSecret.password.account(profile.id)) {
            token = try? await auth.login(server: profile.serverURL, email: profile.email, password: password).token
        } else {
            token = nil
        }
        guard let token else { return false }
        Keychain.set(token, account: AccountSecret.token.account(profile.id))
        return true
    }

    func sessionRejected() {}
}
