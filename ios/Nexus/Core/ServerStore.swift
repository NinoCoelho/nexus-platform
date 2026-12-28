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

/// Global app state: the saved accounts (address + email in UserDefaults; token, device
/// token and optional password per account in the Keychain), which one is active, and the
/// HTTP client of the active one.
@Observable
final class ServerStore: SessionAuthority {
    static let shared = ServerStore()

    private static let profilesKey = "nexus.platform.profiles.v2"
    /// Pre-multi-server storage (single profile, fixed Keychain accounts): migrated on first launch.
    private static let legacyProfileKey = "nexus.platform.profile.v1"
    private static let legacyRememberKey = "nexus.platform.rememberPassword.v1"

    /// Kinds of per-account secret. The Keychain account is `"<kind>.<profile id>"`.
    enum Secret: String, CaseIterable {
        case token = "session-token"
        /// The app's only persistent secret when paired by QR / Entra ID (revocable on the server).
        case device = "device-token"
        case password = "session-password"
    }

    static func account(_ kind: Secret, _ id: UUID) -> String { "\(kind.rawValue).\(id.uuidString)" }

    private struct Persisted: Codable { var profiles: [ServerProfile]; var active: UUID? }

    /// Every saved account, in the order they were added.
    private(set) var profiles: [ServerProfile] = []
    private(set) var activeID: UUID?
    /// `/api/status` handshake of the active server.
    var activeStatus: StatusInfo?
    var lastError: String?
    /// Accounts whose session dropped (401 with no renewal possible). For the active one the
    /// login screen appears with the notice and the address already filled in.
    private var expiredIDs: Set<UUID> = []
    /// Changes on every token/account change: makes the UI re-evaluate `client` (the token itself stays out of observation).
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
    @ObservationIgnored private var renewID: UUID?
    @ObservationIgnored private let urlProtocols: [AnyClass]?
    /// Accounts whose device the server revoked (401 on renewal).
    @ObservationIgnored private var revokedIDs: Set<UUID> = []

    /// The active account. Compat: screens read `servers.profile` / `servers.active`.
    var profile: ServerProfile? { profiles.first { $0.id == activeID } }
    var active: ServerProfile? { profile }
    var sessionExpired: Bool { activeID.map(expiredIDs.contains) ?? false }
    var isSignedIn: Bool { profile != nil && currentToken != nil }
    /// The password is stored (silent re-login) for the active account.
    var rememberPassword: Bool { activeID.map { Keychain.getString(account: Self.account(.password, $0)) != nil } ?? false }

    init(defaults: UserDefaults = .standard, auth: AuthClient = AuthClient(), urlProtocols: [AnyClass]? = nil, languages: LanguageStore = .shared) {
        self.defaults = defaults
        self.languages = languages
        self.auth = auth
        self.urlProtocols = urlProtocols
        if let data = defaults.data(forKey: Self.profilesKey),
           let saved = try? JSONDecoder().decode(Persisted.self, from: data) {
            profiles = saved.profiles
            activeID = profiles.contains { $0.id == saved.active } ? saved.active : profiles.first?.id
        } else if let data = defaults.data(forKey: Self.legacyProfileKey),
                  let old = try? JSONDecoder().decode(ServerProfile.self, from: data) {
            migrateLegacy(old)
        }
        if let id = activeID { resume(id) }
    }

    /// Single profile (v1) → list of one. Secrets move from the fixed accounts to the per-account ones.
    private func migrateLegacy(_ old: ServerProfile) {
        for kind in Secret.allCases {
            if let v = Keychain.getString(account: kind.rawValue) {
                Keychain.set(v, account: Self.account(kind, old.id))
                Keychain.delete(account: kind.rawValue)
            }
        }
        // The old global "remember password" flag only matters if the password was stored: now implied by it.
        defaults.removeObject(forKey: Self.legacyRememberKey)
        profiles = [old]
        activeID = old.id
        persist()
        defaults.removeObject(forKey: Self.legacyProfileKey)
    }

    private func persist() {
        defaults.set(try? JSONEncoder().encode(Persisted(profiles: profiles, active: activeID)), forKey: Self.profilesKey)
    }

    /// Loads the active account's token; with none, renews from the device token or asks for login.
    private func resume(_ id: UUID) {
        lock.lock(); tokenCache = Keychain.getString(account: Self.account(.token, id)); lock.unlock()
        if currentToken == nil {
            if Keychain.getString(account: Self.account(.device, id)) != nil {
                // Paired: the JWT regenerates itself from the device token.
                Task { _ = await self.renewSession(rejected: nil) }
            } else {
                expiredIDs.insert(id)
            }
        }
    }

    /// Device paired by QR / Entra ID (has a device token) — active account.
    var isPaired: Bool { activeID.map { Keychain.getString(account: Self.account(.device, $0)) != nil } ?? false }

    private static var appVersion: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? ""
    }

    // MARK: SessionAuthority

    var currentToken: String? {
        lock.lock(); defer { lock.unlock() }
        return tokenCache
    }

    /// Stores `token` for account `id`. Only the active account touches the in-memory cache / UI.
    private func setToken(_ token: String?, for id: UUID) {
        let acct = Self.account(.token, id)
        if let token { Keychain.set(token, account: acct) } else { Keychain.delete(account: acct) }
        guard id == activeID else { return }
        lock.lock(); tokenCache = token; lock.unlock()
        bumpVersion()
    }

    private func bumpVersion() {
        if Thread.isMainThread { sessionVersion += 1 } else { DispatchQueue.main.async { self.sessionVersion += 1 } }
    }

    func renewSession(rejected: String?) async -> Bool {
        if let rejected, let now = currentToken, now != rejected { return true }
        guard let profile else { return false }
        let id = profile.id
        if let task = renewTask, renewID == id { return await task.value }
        let device = Keychain.getString(account: Self.account(.device, id))
        let password = Keychain.getString(account: Self.account(.password, id))
        guard device != nil || password != nil else { return false }
        let task = Task<Bool, Never> { [auth] in
            do {
                if let device {
                    let token = try await auth.renew(server: profile.serverURL, deviceToken: device, version: Self.appVersion)
                    self.setToken(token, for: id)
                } else if let password {
                    let result = try await auth.login(server: profile.serverURL, email: profile.email, password: password)
                    self.setToken(result.token, for: id)
                }
                return true
            } catch AuthError.deviceRevoked {
                self.revokedIDs.insert(id)
                return false
            } catch {
                return false  // no network etc.: the device token remains valid
            }
        }
        renewTask = task
        renewID = id
        let ok = await task.value
        if renewID == id { renewTask = nil; renewID = nil }
        return ok
    }

    func sessionRejected() {
        guard let id = activeID, !expiredIDs.contains(id) else { return }
        // Paired and just couldn't renew right now (no network...): doesn't drop the session.
        // Only revocation by the server sends the user to sign in again.
        if isPaired {
            guard revokedIDs.contains(id) else { return }
            Keychain.delete(account: Self.account(.device, id))
        }
        setToken(nil, for: id)
        Keychain.delete(account: Self.account(.password, id))
        Task { @MainActor in
            guard self.activeID == id else { return }
            self.expiredIDs.insert(id)
            self.activeStatus = nil
            self.cachedClient = nil
            self.bumpVersion()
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

    /// Saves (or updates) the account and makes it the active one. Same address + e-mail reuses the entry.
    @MainActor
    private func adopt(server: URL, email: String, token: String, device: String?, password: String?) async {
        var next = ServerProfile(serverURL: server, email: email)
        if let same = profiles.first(where: { $0.serverURL == server && $0.email.lowercased() == email.lowercased() }) {
            next.id = same.id
        }
        let id = next.id
        if let device { Keychain.set(device, account: Self.account(.device, id)) }
        if let password { Keychain.set(password, account: Self.account(.password, id)) } else {
            Keychain.delete(account: Self.account(.password, id))
        }
        revokedIDs.remove(id)
        expiredIDs.remove(id)
        // Token BEFORE the profile: the `profile` change is what re-renders the UI,
        // and `client` only exists with a token.
        Keychain.set(token, account: Self.account(.token, id))
        lock.lock(); tokenCache = token; lock.unlock()
        if let i = profiles.firstIndex(where: { $0.id == id }) { profiles[i] = next } else { profiles.append(next) }
        activeID = id
        cachedClient = nil
        activeStatus = nil
        lastError = nil
        persist()
        bumpVersion()
        await registerPushIfPossible()
    }

    /// Validates the address, authenticates at `/auth/login` and stores the session.
    @MainActor
    func signIn(server input: String, email: String, password: String, remember: Bool) async throws {
        let url = try ServerURL.normalize(input)
        let cleanEmail = email.trimmingCharacters(in: .whitespacesAndNewlines)
        let result = try await auth.login(server: url, email: cleanEmail, password: password)
        await adopt(server: url, email: result.email, token: result.token, device: nil, password: remember ? password : nil)
    }

    /// Reads the pairing QR (already with address + code), exchanges it for a device token and signs in.
    @MainActor
    func pair(scanned text: String, deviceName: String) async throws {
        let link = try PairingLink.parse(text)
        let result = try await auth.pair(server: link.server, code: link.code, name: deviceName, version: Self.appVersion)
        await adopt(server: link.server, email: result.email, token: result.token, device: result.deviceToken, password: nil)
    }

    /// Whether `server` offers Entra ID login (`nil` when it cannot be reached).
    func entraStatus(server: URL) async -> AuthClient.OidcStatus? {
        try? await auth.oidcStatus(server: server)
    }

    /// Entra ID: exchanges the handoff code the browser returned for a device token and signs in.
    @MainActor
    func signInWithEntra(server: URL, code: String, deviceName: String) async throws {
        let result = try await auth.oidcExchange(server: server, code: code, name: deviceName, version: Self.appVersion)
        await adopt(server: server, email: result.email, token: result.token, device: result.deviceToken, password: nil)
    }

    /// Makes another saved account the active one.
    @MainActor
    func switchTo(_ id: UUID) async {
        guard id != activeID, profiles.contains(where: { $0.id == id }) else { return }
        activeID = id
        cachedClient = nil
        activeStatus = nil
        lastError = nil
        persist()
        resume(id)
        bumpVersion()
        // Not unregistered from the previous server: pushes from every saved server keep arriving.
        await registerPushIfPossible()
    }

    /// Revokes the session on the server (best effort) and erases the account's secrets.
    /// Without `id`, the active one. Another saved account becomes active, if any.
    @MainActor
    func signOut(_ id: UUID? = nil) async {
        guard let target = id ?? activeID, let gone = profiles.first(where: { $0.id == target }) else { return }
        let isActive = target == activeID
        if isActive, let apns = apnsToken, let client { await client.unregisterApns(token: apns) }
        let token = isActive ? currentToken : Keychain.getString(account: Self.account(.token, target))
        if let token { await auth.logout(server: gone.serverURL, token: token) }
        if let device = Keychain.getString(account: Self.account(.device, target)) {
            await auth.unpair(server: gone.serverURL, deviceToken: device)
        }
        for kind in Secret.allCases { Keychain.delete(account: Self.account(kind, target)) }
        revokedIDs.remove(target)
        expiredIDs.remove(target)
        profiles.removeAll { $0.id == target }
        guard isActive else { persist(); bumpVersion(); return }
        lock.lock(); tokenCache = nil; lock.unlock()
        activeID = profiles.first?.id
        cachedClient = nil
        activeStatus = nil
        languages.setAccount(nil)
        persist()
        if let next = activeID { resume(next) }
        bumpVersion()
        await registerPushIfPossible()
    }

    // MARK: Status / push

    /// The account whose group has `can_voice` (another account = unknown until asked).
    private(set) var voiceAllowedID: UUID?
    var canVoice: Bool { activeID != nil && voiceAllowedID == activeID }

    /// Reads the group permissions from `GET /config`. A network failure keeps the last answer.
    @MainActor
    func refreshPermissions() async {
        guard let client, let id = activeID, let config = try? await client.hostConfig(), id == activeID else { return }
        voiceAllowedID = config.allows("can_voice") ? id : nil
    }

    @discardableResult
    func refreshStatus() async -> StatusInfo? {
        guard let client, let id = activeID else { return nil }
        do {
            let info = try await client.status()
            guard id == activeID else { return nil }  // switched servers meanwhile
            lastError = nil
            activeStatus = info
            return info
        } catch {
            if id == activeID { lastError = error.localizedDescription }
            return nil
        }
    }

    /// Reads the account language from `/auth/me` and applies it. A network failure keeps the
    /// last known language (stored on the device).
    func refreshLanguage() async {
        guard let profile, let token = currentToken else { return }
        let id = profile.id
        // `do/catch` (and not `try?`): "no language on the account" (nil) is a valid response
        // and means follow the device; only a failure keeps the current language.
        do {
            let language = try await auth.accountLanguage(server: profile.serverURL, token: token)
            await MainActor.run { if id == activeID { languages.setAccount(language) } }
        } catch {}
    }

    func registerPushIfPossible() async {
        guard let token = apnsToken, let client else { return }
        _ = try? await client.registerApns(token: token)
    }
}
