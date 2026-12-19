// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation

/// Normalização do endereço digitado na tela "Conectar ao servidor".
/// Regras: HTTPS obrigatório; HTTP só para (a) localhost/127.0.0.1/::1, e só em
/// builds Debug, e (b) a tailnet (`*.ts.net` e IPs 100.64.0.0/10), em qualquer build:
/// o tráfego da Tailscale já é criptografado de ponta a ponta (WireGuard). O ATS dos
/// Info.plist abre as mesmas exceções — as duas camadas precisam concordar. Caminho, query e fragmento são descartados:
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
            case .insecure: return L10n.tr("O servidor precisa usar HTTPS. HTTP só é aceito dentro da sua rede Tailscale (*.ts.net) e, em builds de desenvolvimento, para localhost.")
            }
        }
    }

    static let loopbackHosts: Set<String> = ["localhost", "127.0.0.1", "::1"]

    /// Nome MagicDNS (`máquina.tailnet.ts.net`) ou IP de CGNAT da Tailscale (100.64.0.0/10).
    static func isTailnetHost(_ host: String) -> Bool {
        if host == "ts.net" || host.hasSuffix(".ts.net") { return true }
        let o = host.split(separator: ".").compactMap { Int($0) }
        return o.count == 4 && host.split(separator: ".").count == 4
            && o[0] == 100 && (64...127).contains(o[1]) && o.allSatisfy { (0...255).contains($0) }
    }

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
            let loopbackOK = allowLoopbackHTTP && loopbackHosts.contains(host)
            guard loopbackOK || isTailnetHost(host) else { throw Failure.insecure }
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
