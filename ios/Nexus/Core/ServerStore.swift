// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation
import Observation

/// Global app state: the saved accounts (address + email in UserDefaults; token, device
/// token and optional password per account in the Keychain) and which one is active. Each
/// account has its own `ServerContext` (token, renewal, HTTP client), so switching accounts
/// changes what is shown and interrupts nothing.
@Observable
final class ServerStore: SessionAuthority {
    static let shared = ServerStore()

    private static let profilesKey = "nexus.platform.profiles.v2"
    /// Pre-multi-server storage (single profile, fixed Keychain accounts): migrated on first launch.
    private static let legacyProfileKey = "nexus.platform.profile.v1"
    private static let legacyRememberKey = "nexus.platform.rememberPassword.v1"

    typealias Secret = AccountSecret

    static func account(_ kind: Secret, _ id: UUID) -> String { kind.account(id) }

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
    @ObservationIgnored private var contexts: [UUID: ServerContext] = [:]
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
        // Items saved by older builds are visible to the app only: move them
        // to the group the share extension can read.
        if defaults === UserDefaults.standard { Keychain.shareExisting() }
        defer { mirror() }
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
        mirror()
    }

    /// Test stores (their own defaults) never touch the shared copy.
    private func mirror() {
        guard defaults === UserDefaults.standard else { return }
        SharedAccounts(profiles: profiles, active: activeID).save()
    }

    /// With no stored token, renews from the device token or asks for login.
    private func resume(_ id: UUID) {
        guard context(id)?.currentToken == nil else { return }
        if Keychain.getString(account: Self.account(.device, id)) != nil {
            // Paired: the JWT regenerates itself from the device token.
            Task { _ = await self.context(id)?.renewSession(rejected: nil) }
        } else {
            expiredIDs.insert(id)
        }
    }

    /// The account's own session and client; nil for an unknown account.
    func context(_ id: UUID) -> ServerContext? {
        guard let profile = profiles.first(where: { $0.id == id }) else { return nil }
        lock.lock(); defer { lock.unlock() }
        if let c = contexts[id], c.profile == profile { return c }
        let c = ServerContext(profile: profile, store: self, auth: auth,
                              appVersion: Self.appVersion, protocolClasses: urlProtocols)
        contexts[id] = c
        return c
    }

    private func dropContext(_ id: UUID) {
        lock.lock(); contexts[id] = nil; lock.unlock()
    }

    /// Device paired by QR / Entra ID (has a device token) — active account.
    var isPaired: Bool { activeID.map { Keychain.getString(account: Self.account(.device, $0)) != nil } ?? false }

    private static var appVersion: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? ""
    }

    // MARK: SessionAuthority (the active account)

    var currentToken: String? { activeID.flatMap { context($0)?.currentToken } }

    func renewSession(rejected: String?) async -> Bool {
        guard let id = activeID, let c = context(id) else { return false }
        return await c.renewSession(rejected: rejected)
    }

    func sessionRejected() {
        activeID.flatMap { context($0) }?.sessionRejected()
    }

    // MARK: Called by the contexts

    func tokenChanged() { bumpVersion() }

    private func bumpVersion() {
        if Thread.isMainThread { sessionVersion += 1 } else { DispatchQueue.main.async { self.sessionVersion += 1 } }
    }

    // Renewals of several accounts report here from any thread: `lock` guards the set.
    func deviceRevoked(_ id: UUID) {
        lock.lock(); revokedIDs.insert(id); lock.unlock()
    }

    private func isRevoked(_ id: UUID) -> Bool {
        lock.lock(); defer { lock.unlock() }
        return revokedIDs.contains(id)
    }

    private func forgetRevocation(_ id: UUID) {
        lock.lock(); revokedIDs.remove(id); lock.unlock()
    }

    /// The server refused the account's session and renewal was not possible.
    func rejected(_ context: ServerContext) {
        let id = context.id
        // The server could not be asked (network, 5xx, rate limit): keep the secrets.
        guard !context.renewalWasUnavailable else { return }
        // Paired and just couldn't renew right now (no network...): doesn't drop the session.
        // Only revocation by the server sends the user to sign in again.
        if Keychain.getString(account: Self.account(.device, id)) != nil {
            guard isRevoked(id) else { return }
            Keychain.delete(account: Self.account(.device, id))
        }
        if context.currentToken != nil { context.setToken(nil) }
        Keychain.delete(account: Self.account(.password, id))
        Task { @MainActor in
            guard self.expiredIDs.insert(id).inserted else { return }
            if self.activeID == id { self.activeStatus = nil }
            self.bumpVersion()
        }
    }

    // MARK: Cliente

    var client: NexusClient? {
        _ = sessionVersion  // registers the dependency for observation
        guard let id = activeID, let c = context(id), c.currentToken != nil else { return nil }
        return c.client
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
        forgetRevocation(id)
        expiredIDs.remove(id)
        // Token BEFORE the profile: the `profile` change is what re-renders the UI,
        // and `client` only exists with a token.
        Keychain.set(token, account: Self.account(.token, id))
        if let i = profiles.firstIndex(where: { $0.id == id }) { profiles[i] = next } else { profiles.append(next) }
        context(id)?.setToken(token)
        activeID = id
        activeStatus = nil
        lastError = nil
        persist()
        bumpVersion()
        // Not awaited: an unreachable server must not hold up the screen.
        Task { await registerPushIfPossible() }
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
        activeStatus = nil
        lastError = nil
        persist()
        resume(id)
        bumpVersion()
        // Not unregistered from the previous server: pushes from every saved server keep arriving.
        // Not awaited: an unreachable server must not hold up the screen.
        Task { await registerPushIfPossible() }
    }

    /// Revokes the session on the server (best effort) and erases the account's secrets.
    /// Without `id`, the active one. Another saved account becomes active, if any.
    @MainActor
    func signOut(_ id: UUID? = nil) async {
        guard let target = id ?? activeID, let gone = profiles.first(where: { $0.id == target }) else { return }
        let isActive = target == activeID
        // With the removed account's own client: it may not be the active one.
        if let apns = apnsToken, let context = context(target), context.currentToken != nil {
            await context.client.unregisterApns(token: apns)
        }
        let token = context(target)?.currentToken
        if let token { await auth.logout(server: gone.serverURL, token: token) }
        if let device = Keychain.getString(account: Self.account(.device, target)) {
            await auth.unpair(server: gone.serverURL, deviceToken: device)
        }
        for kind in Secret.allCases { Keychain.delete(account: Self.account(kind, target)) }
        forgetRevocation(target)
        expiredIDs.remove(target)
        profiles.removeAll { $0.id == target }
        dropContext(target)
        guard isActive else { persist(); bumpVersion(); return }
        activeID = profiles.first?.id
        activeStatus = nil
        languages.setAccount(nil)
        persist()
        if let next = activeID { resume(next) }
        bumpVersion()
        // Not awaited: an unreachable server must not hold up the screen.
        Task { await registerPushIfPossible() }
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

    /// Every signed-in account registers: a turn can need attention on any of them.
    @MainActor
    func registerPushIfPossible() async {
        guard let token = apnsToken else { return }
        await withTaskGroup(of: Void.self) { group in
            for profile in profiles {
                guard let context = context(profile.id), context.currentToken != nil else { continue }
                let client = context.client
                group.addTask { _ = try? await client.registerApns(token: token, serverRef: profile.id.uuidString) }
            }
        }
    }
}
