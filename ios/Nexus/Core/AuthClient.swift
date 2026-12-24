// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation

/// Result of `POST /auth/login` on the gateway.
struct LoginResult: Equatable {
    var token: String
    var expiresAt: Date?
    var email: String
    var role: String?
}

enum AuthError: LocalizedError, Equatable {
    case invalidCredentials
    case rateLimited
    case unreachable(String)
    case server(Int)
    case malformed
    /// The server revoked this device (or the QR was already used / expired).
    case deviceRevoked
    case pairingInvalid
    /// Entra ID login: the user closed the browser sheet.
    case oidcCancelled
    /// Entra ID login refused/failed (stable code from the gateway: `idp_denied`, `disabled`, …).
    case oidcFailed(String)

    var errorDescription: String? {
        switch self {
        case .invalidCredentials: return L10n.tr("E-mail ou senha incorretos.")
        case .rateLimited: return L10n.tr("Muitas tentativas. Aguarde um instante e tente de novo.")
        case .unreachable(let d): return L10n.tr("Não foi possível alcançar o servidor. Verifique o endereço e a conexão. (\(d))")
        case .server(let c): return L10n.tr("O servidor respondeu com erro (\(c)).")
        case .malformed: return L10n.tr("Resposta inesperada do servidor. O endereço aponta para um Nexus Platform?")
        case .deviceRevoked: return L10n.tr("Este aparelho foi desconectado. Leia um novo QR para continuar.")
        case .pairingInvalid: return L10n.tr("QR inválido ou expirado. Gere outro no computador e leia de novo.")
        case .oidcCancelled: return L10n.tr("Login cancelado.")
        case .oidcFailed(let code):
            switch code {
            case "idp_denied": return L10n.tr("A Microsoft recusou o login.")
            case "disabled": return L10n.tr("Esta conta está desativada.")
            case "not_enabled": return L10n.tr("Este servidor não tem login Microsoft ativo.")
            default: return L10n.tr("Não foi possível entrar com a Microsoft (\(code)). Tente de novo.")
            }
        }
    }
}

/// Talks to the gateway's `/auth/*` routes (outside `/api`).
struct AuthClient {
    var session: URLSession

    init(session: URLSession? = nil) {
        if let session { self.session = session } else {
            let cfg = URLSessionConfiguration.ephemeral
            cfg.timeoutIntervalForRequest = 15
            cfg.waitsForConnectivity = false
            self.session = URLSession(configuration: cfg)
        }
    }

    private struct Body: Encodable { var email: String; var password: String }
    private struct Reply: Decodable {
        var token: String
        var expires_at: String?
        var user: User?
        struct User: Decodable { var email: String?; var role: String? }
    }

    func login(server: URL, email: String, password: String) async throws -> LoginResult {
        var req = URLRequest(url: server.appendingPathComponent("auth/login"))
        req.setValue("ios", forHTTPHeaderField: "X-Nexus-Client")
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.setValue("application/json", forHTTPHeaderField: "Accept")
        req.httpBody = try? JSONEncoder().encode(Body(email: email, password: password))
        let (data, response): (Data, URLResponse)
        do {
            (data, response) = try await session.data(for: req)
        } catch let e as URLError {
            throw AuthError.unreachable("\(e.code.rawValue)")
        }
        guard let http = response as? HTTPURLResponse else { throw AuthError.malformed }
        switch http.statusCode {
        case 200...299: break
        case 401, 403: throw AuthError.invalidCredentials
        case 429: throw AuthError.rateLimited
        default: throw AuthError.server(http.statusCode)
        }
        guard let reply = try? JSONDecoder().decode(Reply.self, from: data), !reply.token.isEmpty else {
            throw AuthError.malformed
        }
        return LoginResult(
            token: reply.token,
            expiresAt: reply.expires_at.flatMap(Self.parseDate),
            email: reply.user?.email ?? email,
            role: reply.user?.role
        )
    }

    // MARK: QR pairing (`/mobile/*`, no password on the device)

    struct PairResult: Equatable {
        var deviceToken: String
        var token: String
        var expiresAt: Date?
        var email: String
        var role: String?
    }

    private struct PairBody: Encodable { var code: String; var name: String; var client_version: String }
    private struct PairReply: Decodable {
        var device_token: String
        var token: String
        var expires_at: String?
        var user: Reply.User?
    }
    private struct DeviceBody: Encodable { var device_token: String; var client_version: String }

    private func postJSON<B: Encodable>(_ server: URL, _ path: String, _ body: B) async throws -> (Data, Int) {
        var req = URLRequest(url: server.appendingPathComponent(path))
        req.httpMethod = "POST"
        req.setValue("ios", forHTTPHeaderField: "X-Nexus-Client")
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.setValue("application/json", forHTTPHeaderField: "Accept")
        req.httpBody = try? JSONEncoder().encode(body)
        do {
            let (data, response) = try await session.data(for: req)
            guard let http = response as? HTTPURLResponse else { throw AuthError.malformed }
            return (data, http.statusCode)
        } catch let e as URLError {
            throw AuthError.unreachable("\(e.code.rawValue)")
        }
    }

    /// `POST /mobile/pair`: exchanges the QR code for a device token + short-lived JWT.
    func pair(server: URL, code: String, name: String, version: String) async throws -> PairResult {
        let (data, status) = try await postJSON(server, "mobile/pair", PairBody(code: code, name: name, client_version: version))
        switch status {
        case 200...299: break
        case 400: throw AuthError.pairingInvalid
        case 429: throw AuthError.rateLimited
        default: throw AuthError.server(status)
        }
        guard let r = try? JSONDecoder().decode(PairReply.self, from: data), !r.device_token.isEmpty, !r.token.isEmpty else {
            throw AuthError.malformed
        }
        return PairResult(
            deviceToken: r.device_token, token: r.token,
            expiresAt: r.expires_at.flatMap(Self.parseDate),
            email: r.user?.email ?? "", role: r.user?.role
        )
    }

    /// `POST /mobile/device-token`: silent JWT renewal. 401 = device revoked.
    func renew(server: URL, deviceToken: String, version: String) async throws -> String {
        let (data, status) = try await postJSON(server, "mobile/device-token", DeviceBody(device_token: deviceToken, client_version: version))
        switch status {
        case 200...299: break
        case 401, 403: throw AuthError.deviceRevoked
        default: throw AuthError.server(status)
        }
        guard let r = try? JSONDecoder().decode(Reply.self, from: data), !r.token.isEmpty else { throw AuthError.malformed }
        return r.token
    }

    /// Best effort: "Sign out" revokes this device on the server.
    func unpair(server: URL, deviceToken: String) async {
        _ = try? await postJSON(server, "mobile/unpair", DeviceBody(device_token: deviceToken, client_version: ""))
    }

    // MARK: Entra ID (OIDC)

    struct OidcStatus: Equatable { var enabled: Bool; var label: String }
    private struct OidcStatusReply: Decodable { var enabled: Bool; var label: String? }
    private struct OidcExchangeBody: Encodable { var code: String; var name: String; var client_version: String }

    /// `GET /auth/oidc/status`: whether the server offers "Sign in with Microsoft".
    func oidcStatus(server: URL) async throws -> OidcStatus {
        var req = URLRequest(url: server.appendingPathComponent("auth/oidc/status"))
        req.setValue("ios", forHTTPHeaderField: "X-Nexus-Client")
        req.setValue("application/json", forHTTPHeaderField: "Accept")
        let (data, response): (Data, URLResponse)
        do { (data, response) = try await session.data(for: req) } catch let e as URLError {
            throw AuthError.unreachable("\(e.code.rawValue)")
        }
        guard let http = response as? HTTPURLResponse else { throw AuthError.malformed }
        // A gateway older than this feature answers 404: "not available", not an error.
        if http.statusCode == 404 { return OidcStatus(enabled: false, label: "") }
        guard (200...299).contains(http.statusCode) else { throw AuthError.server(http.statusCode) }
        guard let r = try? JSONDecoder().decode(OidcStatusReply.self, from: data) else { throw AuthError.malformed }
        return OidcStatus(enabled: r.enabled, label: r.label ?? "")
    }

    /// `POST /auth/oidc/mobile-exchange`: handoff code → device token + short-lived JWT.
    func oidcExchange(server: URL, code: String, name: String, version: String) async throws -> PairResult {
        let (data, status) = try await postJSON(server, "auth/oidc/mobile-exchange",
                                                OidcExchangeBody(code: code, name: name, client_version: version))
        switch status {
        case 200...299: break
        case 401: throw AuthError.oidcFailed("handoff")
        case 403: throw AuthError.oidcFailed("disabled")
        case 429: throw AuthError.rateLimited
        default: throw AuthError.server(status)
        }
        guard let r = try? JSONDecoder().decode(PairReply.self, from: data), !r.device_token.isEmpty, !r.token.isEmpty else {
            throw AuthError.malformed
        }
        return PairResult(deviceToken: r.device_token, token: r.token,
                          expiresAt: r.expires_at.flatMap(Self.parseDate),
                          email: r.user?.email ?? "", role: r.user?.role)
    }

    private struct MeReply: Decodable { var language: String? }

    /// `GET /auth/me`: account language (`pt`|`en`|`es`; nil = follow the device).
    func accountLanguage(server: URL, token: String) async throws -> String? {
        var req = URLRequest(url: server.appendingPathComponent("auth/me"))
        req.setValue("ios", forHTTPHeaderField: "X-Nexus-Client")
        req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        req.setValue("application/json", forHTTPHeaderField: "Accept")
        let (data, response): (Data, URLResponse)
        do {
            (data, response) = try await session.data(for: req)
        } catch let e as URLError {
            throw AuthError.unreachable("\(e.code.rawValue)")
        }
        guard let http = response as? HTTPURLResponse else { throw AuthError.malformed }
        guard (200...299).contains(http.statusCode) else { throw AuthError.server(http.statusCode) }
        guard let reply = try? JSONDecoder().decode(MeReply.self, from: data) else { throw AuthError.malformed }
        return reply.language
    }

    /// Best effort: revokes the session on the server. A network failure does not block the local logout.
    func logout(server: URL, token: String) async {
        var req = URLRequest(url: server.appendingPathComponent("auth/logout"))
        req.httpMethod = "POST"
        req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        _ = try? await session.data(for: req)
    }

    static func parseDate(_ s: String) -> Date? {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let d = f.date(from: s) { return d }
        f.formatOptions = [.withInternetDateTime]
        if let d = f.date(from: s) { return d }
        // Python isoformat without timezone ("2026-12-15T10:00:00.123456") — assume UTC.
        let g = DateFormatter()
        g.locale = Locale(identifier: "en_US_POSIX")
        g.timeZone = TimeZone(identifier: "UTC")
        for fmt in ["yyyy-MM-dd'T'HH:mm:ss.SSSSSS", "yyyy-MM-dd'T'HH:mm:ss"] {
            g.dateFormat = fmt
            if let d = g.date(from: s) { return d }
        }
        return nil
    }
}
