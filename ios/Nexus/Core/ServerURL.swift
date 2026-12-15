import Foundation

/// Normalização do endereço digitado na tela "Conectar ao servidor".
/// Regras: HTTPS obrigatório; HTTP só para localhost/127.0.0.1/::1 e só em
/// builds Debug (o ATS do Info-Debug.plist abre a mesma exceção — as duas
/// camadas precisam concordar). Caminho, query e fragmento são descartados:
/// o app sempre fala com `<origem>/api/...` e `<origem>/auth/...`.
enum ServerURL {
    enum Failure: LocalizedError, Equatable {
        case empty
        case invalid
        case insecure

        var errorDescription: String? {
            switch self {
            case .empty: return L10n.tr("Informe o endereço do servidor.")
            case .invalid: return L10n.tr("Endereço inválido. Exemplo: https://nexus.suaempresa.com.br")
            case .insecure: return L10n.tr("O servidor precisa usar HTTPS. HTTP só é aceito para localhost em builds de desenvolvimento.")
            }
        }
    }

    static let loopbackHosts: Set<String> = ["localhost", "127.0.0.1", "::1"]

    #if DEBUG
    static let defaultAllowsLoopbackHTTP = true
    #else
    static let defaultAllowsLoopbackHTTP = false
    #endif

    static func normalize(_ input: String, allowLoopbackHTTP: Bool = defaultAllowsLoopbackHTTP) throws -> URL {
        let trimmed = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { throw Failure.empty }
        var text = trimmed
        if !text.contains("://") {
            // Sem esquema: HTTPS, exceto loopback em Debug (atalho para testes locais).
            let bareHost = text.split(separator: "/").first.map(String.init) ?? text
            let hostOnly = bareHost.split(separator: ":").first.map(String.init) ?? bareHost
            text = (allowLoopbackHTTP && loopbackHosts.contains(hostOnly.lowercased()) ? "http://" : "https://") + text
        }
        guard var parts = URLComponents(string: text),
              let scheme = parts.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              let host = parts.host?.lowercased(), !host.isEmpty,
              parts.user == nil, parts.password == nil
        else { throw Failure.invalid }
        if scheme == "http" {
            guard allowLoopbackHTTP, loopbackHosts.contains(host) else { throw Failure.insecure }
        }
        parts.scheme = scheme
        parts.host = host
        parts.path = ""
        parts.query = nil
        parts.fragment = nil
        guard let url = parts.url else { throw Failure.invalid }
        return url
    }
}
