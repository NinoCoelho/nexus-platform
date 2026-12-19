// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation
import Observation

/// Quem detém o token de sessão e sabe renová-lo. O `NexusClient` pergunta
/// a cada requisição (o token muda depois de uma renovação) e, ao receber
/// 401, pede uma renovação antes de desistir.
protocol SessionAuthority: AnyObject {
    var currentToken: String? { get }
    /// Tenta obter um token novo (relogin silencioso, se o usuário optou por
    /// guardar a senha). `rejected` é o token que acabou de levar 401 —
    /// se já mudou, outra chamada renovou e basta repetir.
    func renewSession(rejected: String?) async -> Bool
    /// A sessão não pôde ser renovada: pedir login de novo.
    func sessionRejected()
}

/// Estado global do app: a conta conectada (endereço + e-mail em
/// UserDefaults, token e senha opcional no Keychain) e o cliente HTTP.
@Observable
final class ServerStore: SessionAuthority {
    static let shared = ServerStore()

    private static let profileKey = "nexus.platform.profile.v1"
    private static let rememberKey = "nexus.platform.rememberPassword.v1"
    private static let tokenAccount = "session-token"
    private static let passwordAccount = "session-password"
    /// Único segredo persistente do app pareado por QR (revogável no servidor).
    private static let deviceAccount = "device-token"

    private(set) var profile: ServerProfile?
    /// Handshake `/api/status` do servidor ativo.
    var activeStatus: StatusInfo?
    var lastError: String?
    /// A sessão caiu (401 sem renovação possível): a tela de login aparece
    /// com o aviso e o endereço/e-mail já preenchidos.
    private(set) var sessionExpired = false
    private(set) var rememberPassword: Bool
    /// Muda a cada troca de token: faz a UI reavaliar `client` (o token em si fica fora da observação).
    private(set) var sessionVersion = 0

    /// Token do APNs recebido do sistema (registrado no servidor após o login).
    @ObservationIgnored var apnsToken: String?

    @ObservationIgnored private let defaults: UserDefaults
    @ObservationIgnored private let auth: AuthClient
    /// Idioma resolvido (conta › aparelho › inglês); atualizado por `refreshLanguage()`.
    @ObservationIgnored let languages: LanguageStore
    @ObservationIgnored private let lock = NSLock()
    @ObservationIgnored private var tokenCache: String?
    @ObservationIgnored private var cachedClient: NexusClient?
    @ObservationIgnored private var renewTask: Task<Bool, Never>?
    @ObservationIgnored private let urlProtocols: [AnyClass]?
    /// O servidor disse que este aparelho foi revogado (401 na renovação).
    @ObservationIgnored private var deviceRevoked = false

    /// Compat: as telas leem `servers.active`.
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
            // Perfil sem token (Keychain limpo): só o login resolve.
            if tokenCache == nil {
                if Keychain.getString(account: Self.deviceAccount) != nil {
                    // Pareado por QR: o JWT se refaz sozinho a partir do token de dispositivo.
                    Task { _ = await self.renewSession(rejected: nil) }
                } else {
                    sessionExpired = true
                }
            }
        }
    }

    /// Aparelho pareado por QR (tem token de dispositivo).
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
                return false  // sem rede etc.: o token de dispositivo continua valendo
            }
        }
        renewTask = task
        let ok = await task.value
        renewTask = nil
        return ok
    }

    func sessionRejected() {
        guard profile != nil, !sessionExpired else { return }
        // Pareado e só não deu para renovar agora (sem rede...): não derruba a sessão.
        // Só a revogação pelo servidor manda ler outro QR.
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
        _ = sessionVersion  // registra a dependência para a observação
        guard let profile, currentToken != nil else { return nil }
        if let cachedClient, cachedClient.profile == profile { return cachedClient }
        let c = NexusClient(profile: profile, authority: self, protocolClasses: urlProtocols)
        cachedClient = c
        return c
    }

    // MARK: Login / logout

    /// Valida o endereço, autentica em `/auth/login` e guarda a sessão.
    @MainActor
    func signIn(server input: String, email: String, password: String, remember: Bool) async throws {
        let url = try ServerURL.normalize(input)
        let cleanEmail = email.trimmingCharacters(in: .whitespacesAndNewlines)
        let result = try await auth.login(server: url, email: cleanEmail, password: password)
        let previous = profile
        var next = ServerProfile(serverURL: url, email: result.email)
        if let previous, previous.serverURL == url, previous.email == next.email { next.id = previous.id }
        // Token ANTES do perfil: a mudança de `profile` é o que re-renderiza a UI,
        // e `client` só existe com token.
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

    /// Lê o QR de pareamento (já com endereço + código), troca por token de dispositivo e entra.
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

    /// Revoga a sessão no servidor (melhor esforço) e apaga tudo que é segredo.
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

    /// Lê o idioma da conta em `/auth/me` e o aplica. Falha de rede mantém o
    /// último idioma conhecido (guardado no aparelho).
    func refreshLanguage() async {
        guard let profile, let token = currentToken else { return }
        // `do/catch` (e não `try?`): "sem idioma na conta" (nil) é resposta válida
        // e significa seguir o aparelho; só a falha mantém o idioma atual.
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
