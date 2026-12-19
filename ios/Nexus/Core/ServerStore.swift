// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation
import Observation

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

/// Global app state: the connected account (address + email in
/// UserDefaults, token and optional password in the Keychain) and the HTTP client.
@Observable
final class ServerStore: SessionAuthority {
    static let shared = ServerStore()

    private static let profileKey = "nexus.platform.profile.v1"
    private static let rememberKey = "nexus.platform.rememberPassword.v1"
    private static let tokenAccount = "session-token"
    private static let passwordAccount = "session-password"
    /// The app's only persistent secret when paired by QR (revocable on the server).
    private static let deviceAccount = "device-token"

    private(set) var profile: ServerProfile?
    /// `/api/status` handshake of the active server.
    var activeStatus: StatusInfo?
    var lastError: String?
    /// The session dropped (401 with no renewal possible): the login screen appears
    /// with the notice and the address/email already filled in.
    private(set) var sessionExpired = false
    private(set) var rememberPassword: Bool
    /// Changes on every token change: makes the UI re-evaluate `client` (the token itself stays out of observation).
    private(set) var sessionVersion = 0

    /// APNs token received from the system (registered on the server after login).
    @ObservationIgnored var apnsToken: String?

    @ObservationIgnored private let defaults: UserDefaults
    @ObservationIgnored private let auth: AuthClient
    /// Resolved language (account › device › English); updated by `refreshLanguage()`.
    @ObservationIgnored let languages: LanguageStore
    @ObservationIgnored private let lock = NSLock()
    @ObservationIgnored private var tokenCache: String?
    @ObservationIgnored private var cachedClient: NexusClient?
    @ObservationIgnored private var renewTask: Task<Bool, Never>?
    @ObservationIgnored private let urlProtocols: [AnyClass]?
    /// The server said this device was revoked (401 on renewal).
    @ObservationIgnored private var deviceRevoked = false

    /// Compat: screens read `servers.active`.
    var active: ServerProfile? { profile }
    var isSignedIn: Bool { profile != nil && currentToken != nil }

    init(defaults: UserDefaults = .standard, auth: AuthClient = AuthClient(), urlProtocols: [AnyClass]? = nil, languages: LanguageStore = .shared) {
        self.defaults = defaults
        self.languages = languages
        self.auth = auth
        self.urlProtocols = urlProtocols
        self.rememberPassword = defaults.bool(forKey: Self.rememberKey)
        if let data = defaults.data(forKey: Self.profileKey),
           let stored = try? JSONDecoder().decode(ServerProfile.self, from: data) {
            profile = stored
            tokenCache = Keychain.getString(account: Self.tokenAccount)
            // Profile without a token (Keychain cleared): only login resolves it.
            if tokenCache == nil {
                if Keychain.getString(account: Self.deviceAccount) != nil {
                    // Paired by QR: the JWT regenerates itself from the device token.
                    Task { _ = await self.renewSession(rejected: nil) }
                } else {
                    sessionExpired = true
                }
            }
        }
    }

    /// Device paired by QR (has a device token).
    var isPaired: Bool { Keychain.getString(account: Self.deviceAccount) != nil }

    private static var appVersion: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? ""
    }

    // MARK: SessionAuthority

    var currentToken: String? {
        lock.lock(); defer { lock.unlock() }
        return tokenCache
    }

    private func setToken(_ token: String?) {
        lock.lock(); tokenCache = token; lock.unlock()
        if Thread.isMainThread { sessionVersion += 1 } else { DispatchQueue.main.async { self.sessionVersion += 1 } }
        if let token { Keychain.set(token, account: Self.tokenAccount) } else { Keychain.delete(account: Self.tokenAccount) }
    }

    func renewSession(rejected: String?) async -> Bool {
        if let rejected, let now = currentToken, now != rejected { return true }
        if let task = renewTask { return await task.value }
        guard let profile else { return false }
        let device = Keychain.getString(account: Self.deviceAccount)
        let password = rememberPassword ? Keychain.getString(account: Self.passwordAccount) : nil
        guard device != nil || password != nil else { return false }
        let task = Task<Bool, Never> { [auth] in
            do {
                if let device {
                    let token = try await auth.renew(server: profile.serverURL, deviceToken: device, version: Self.appVersion)
                    self.setToken(token)
                } else if let password {
                    let result = try await auth.login(server: profile.serverURL, email: profile.email, password: password)
                    self.setToken(result.token)
                }
                return true
            } catch AuthError.deviceRevoked {
                self.deviceRevoked = true
                return false
            } catch {
                return false  // no network etc.: the device token remains valid
            }
        }
        renewTask = task
        let ok = await task.value
        renewTask = nil
        return ok
    }

    func sessionRejected() {
        guard profile != nil, !sessionExpired else { return }
        // Paired and just couldn't renew right now (no network...): doesn't drop the session.
        // Only revocation by the server sends the user to read another QR.
        if isPaired {
            guard deviceRevoked else { return }
            Keychain.delete(account: Self.deviceAccount)
        }
        setToken(nil)
        Keychain.delete(account: Self.passwordAccount)
        Task { @MainActor in
            self.sessionExpired = true
            self.activeStatus = nil
            self.cachedClient = nil
        }
    }

    // MARK: Cliente

    var client: NexusClient? {
        _ = sessionVersion  // registers the dependency for observation
        guard let profile, currentToken != nil else { return nil }
        if let cachedClient, cachedClient.profile == profile { return cachedClient }
        let c = NexusClient(profile: profile, authority: self, protocolClasses: urlProtocols)
        cachedClient = c
        return c
    }

    // MARK: Login / logout

    /// Validates the address, authenticates at `/auth/login` and stores the session.
    @MainActor
    func signIn(server input: String, email: String, password: String, remember: Bool) async throws {
        let url = try ServerURL.normalize(input)
        let cleanEmail = email.trimmingCharacters(in: .whitespacesAndNewlines)
        let result = try await auth.login(server: url, email: cleanEmail, password: password)
        let previous = profile
        var next = ServerProfile(serverURL: url, email: result.email)
        if let previous, previous.serverURL == url, previous.email == next.email { next.id = previous.id }
        // Token BEFORE the profile: the `profile` change is what re-renders the UI,
        // and `client` only exists with a token.
        setToken(result.token)
        cachedClient = nil
        profile = next
        rememberPassword = remember
        defaults.set(remember, forKey: Self.rememberKey)
        if remember { Keychain.set(password, account: Self.passwordAccount) } else { Keychain.delete(account: Self.passwordAccount) }
        defaults.set(try? JSONEncoder().encode(next), forKey: Self.profileKey)
        sessionExpired = false
        lastError = nil
        activeStatus = nil
        await registerPushIfPossible()
    }

    /// Reads the pairing QR (already with address + code), exchanges it for a device token and signs in.
    @MainActor
    func pair(scanned text: String, deviceName: String) async throws {
        let link = try PairingLink.parse(text)
        let result = try await auth.pair(server: link.server, code: link.code, name: deviceName, version: Self.appVersion)
        Keychain.set(result.deviceToken, account: Self.deviceAccount)
        deviceRevoked = false
        let previous = profile
        var next = ServerProfile(serverURL: link.server, email: result.email)
        if let previous, previous.serverURL == link.server, previous.email == next.email { next.id = previous.id }
        setToken(result.token)
        cachedClient = nil
        profile = next
        rememberPassword = false
        defaults.set(false, forKey: Self.rememberKey)
        Keychain.delete(account: Self.passwordAccount)
        defaults.set(try? JSONEncoder().encode(next), forKey: Self.profileKey)
        sessionExpired = false
        lastError = nil
        activeStatus = nil
        await registerPushIfPossible()
    }

    /// Revokes the session on the server (best effort) and erases everything secret.
    @MainActor
    func signOut() async {
        if let apns = apnsToken, let client { await client.unregisterApns(token: apns) }
        if let profile, let token = currentToken {
            await auth.logout(server: profile.serverURL, token: token)
        }
        if let profile, let device = Keychain.getString(account: Self.deviceAccount) {
            await auth.unpair(server: profile.serverURL, deviceToken: device)
        }
        Keychain.delete(account: Self.deviceAccount)
        deviceRevoked = false
        setToken(nil)
        Keychain.delete(account: Self.passwordAccount)
        defaults.removeObject(forKey: Self.profileKey)
        profile = nil
        cachedClient = nil
        activeStatus = nil
        sessionExpired = false
        rememberPassword = false
        defaults.set(false, forKey: Self.rememberKey)
        languages.setAccount(nil)
    }

    // MARK: Status / push

    @discardableResult
    func refreshStatus() async -> StatusInfo? {
        guard let client else { return nil }
        do {
            let info = try await client.status()
            lastError = nil
            activeStatus = info
            return info
        } catch {
            lastError = error.localizedDescription
            return nil
        }
    }

    /// Reads the account language from `/auth/me` and applies it. A network failure keeps the
    /// last known language (stored on the device).
    func refreshLanguage() async {
        guard let profile, let token = currentToken else { return }
        // `do/catch` (and not `try?`): "no language on the account" (nil) is a valid response
        // and means follow the device; only a failure keeps the current language.
        do {
            let language = try await auth.accountLanguage(server: profile.serverURL, token: token)
            await MainActor.run { languages.setAccount(language) }
        } catch {}
    }

    func registerPushIfPossible() async {
        guard let token = apnsToken, let client else { return }
        _ = try? await client.registerApns(token: token)
    }
}
