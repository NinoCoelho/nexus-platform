// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation

/// Contents of the pairing QR generated on the web: `nexusplatform-mobile://pair?server=<url>&code=<code>`.
/// The person never sees or types any of this — the app only reads it.
struct PairingLink: Equatable {
    static let scheme = "nexusplatform-mobile"

    var server: URL
    var code: String

    enum Failure: LocalizedError, Equatable {
        case notNexus
        var errorDescription: String? { L10n.tr("Este QR não é do Nexus. Gere um novo em Configurações › Dispositivos, no computador.") }
    }

    /// Text read from the QR → normalized address (HTTPS) + code. Any other QR is rejected.
    static func parse(_ text: String, allowLoopbackHTTP: Bool = ServerURL.defaultAllowsLoopbackHTTP) throws -> PairingLink {
        guard let comps = URLComponents(string: text.trimmingCharacters(in: .whitespacesAndNewlines)),
              comps.scheme?.lowercased() == scheme, comps.host?.lowercased() == "pair",
              let server = comps.queryItems?.first(where: { $0.name == "server" })?.value,
              let code = comps.queryItems?.first(where: { $0.name == "code" })?.value,
              !code.isEmpty
        else { throw Failure.notNexus }
        // The address goes through the same rules as the old login (HTTPS required).
        let url = try ServerURL.normalize(server, allowLoopbackHTTP: allowLoopbackHTTP)
        return PairingLink(server: url, code: code)
    }
}
