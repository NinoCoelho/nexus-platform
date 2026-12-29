// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation

/// One account's session: its token, its renewal and its HTTP client. Requests
/// started for this account keep using it after the user switches accounts.
final class ServerContext: SessionAuthority {
    let profile: ServerProfile
    var id: UUID { profile.id }

    private weak var store: ServerStore?
    private let auth: AuthClient
    private let appVersion: String
    private let protocolClasses: [AnyClass]?
    private let lock = NSLock()
    private var tokenCache: String?
    private var renewTask: Task<Bool, Never>?
    private var unavailable = false
    private var cachedClient: NexusClient?

    init(profile: ServerProfile, store: ServerStore, auth: AuthClient, appVersion: String,
         protocolClasses: [AnyClass]?) {
        self.profile = profile
        self.store = store
        self.auth = auth
        self.appVersion = appVersion
        self.protocolClasses = protocolClasses
        tokenCache = Keychain.getString(account: ServerStore.account(.token, profile.id))
    }

    var client: NexusClient {
        lock.lock(); defer { lock.unlock() }
        if let cachedClient { return cachedClient }
        let c = NexusClient(profile: profile, authority: self, protocolClasses: protocolClasses)
        cachedClient = c
        return c
    }

    var currentToken: String? {
        lock.lock(); defer { lock.unlock() }
        return tokenCache
    }

    func setToken(_ token: String?) {
        let account = ServerStore.account(.token, id)
        if let token { Keychain.set(token, account: account) } else { Keychain.delete(account: account) }
        lock.lock(); tokenCache = token; lock.unlock()
        store?.tokenChanged()
    }

    func renewSession(rejected: String?) async -> Bool {
        if let rejected, let now = currentToken, now != rejected { return true }
        return await renewal()?.value ?? false
    }

    /// One renewal at a time, shared by concurrent callers.
    private func renewal() -> Task<Bool, Never>? {
        lock.lock(); defer { lock.unlock() }
        if let renewTask { return renewTask }
        let device = Keychain.getString(account: ServerStore.account(.device, id))
        let password = Keychain.getString(account: ServerStore.account(.password, id))
        guard device != nil || password != nil else { return nil }
        unavailable = false
        let task = Task<Bool, Never> { [weak self, auth, profile, appVersion] in
            defer { self?.clearRenewal() }
            do {
                if let device {
                    let token = try await auth.renew(server: profile.serverURL, deviceToken: device, version: appVersion)
                    self?.setToken(token)
                } else if let password {
                    let result = try await auth.login(server: profile.serverURL, email: profile.email, password: password)
                    self?.setToken(result.token)
                }
                return true
            } catch AuthError.invalidCredentials {
                return false
            } catch AuthError.deviceRevoked {
                self?.store?.deviceRevoked(profile.id)
                return false
            } catch {
                // Network, 5xx, rate limit: nothing was refused, so nothing is dropped.
                self?.renewalUnavailable(true)
                return false
            }
        }
        renewTask = task
        return task
    }

    /// The last renewal could not be answered (as opposed to being refused).
    var renewalWasUnavailable: Bool {
        lock.lock(); defer { lock.unlock() }
        return unavailable
    }

    private func renewalUnavailable(_ value: Bool) {
        lock.lock(); unavailable = value; lock.unlock()
    }

    private func clearRenewal() {
        lock.lock(); renewTask = nil; lock.unlock()
    }

    func sessionRejected() {
        store?.rejected(self)
    }
}
