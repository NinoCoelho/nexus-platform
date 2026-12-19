// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation

/// Normalization of the address typed on the "Connect to server" screen.
/// Rules: HTTPS required; HTTP only for (a) localhost/127.0.0.1/::1, and only in
/// Debug builds, and (b) the tailnet (`*.ts.net` and IPs 100.64.0.0/10), in any build:
/// Tailscale traffic is already end-to-end encrypted (WireGuard). The Info.plist
/// ATS opens the same exceptions — the two layers must agree. Path, query and fragment are discarded:
/// the app always talks to `<origin>/api/...` and `<origin>/auth/...`.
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

    /// MagicDNS name (`machine.tailnet.ts.net`) or Tailscale CGNAT IP (100.64.0.0/10).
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
            // No scheme: HTTPS, except loopback in Debug (shortcut for local tests).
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
