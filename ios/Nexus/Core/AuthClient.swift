import Foundation

/// Resultado de `POST /auth/login` no gateway.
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

    var errorDescription: String? {
        switch self {
        case .invalidCredentials: return L10n.tr("E-mail ou senha incorretos.")
        case .rateLimited: return L10n.tr("Muitas tentativas. Aguarde um instante e tente de novo.")
        case .unreachable(let d): return L10n.tr("Não foi possível alcançar o servidor. Verifique o endereço e a conexão. (\(d))")
        case .server(let c): return L10n.tr("O servidor respondeu com erro (\(c)).")
        case .malformed: return L10n.tr("Resposta inesperada do servidor. O endereço aponta para um Nexus Platform?")
        }
    }
}

/// Fala com as rotas `/auth/*` do gateway (fora de `/api`).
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

    private struct MeReply: Decodable { var language: String? }

    /// `GET /auth/me`: idioma da conta (`pt`|`en`|`es`; nil = seguir o aparelho).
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

    /// Melhor esforço: revoga a sessão no servidor. Falha de rede não impede o logout local.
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
        // Python isoformat sem fuso ("2026-12-15T10:00:00.123456") — assume UTC.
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
