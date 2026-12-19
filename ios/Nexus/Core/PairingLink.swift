// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation

/// Conteúdo do QR de pareamento gerado na web: `nexusplatform-mobile://pair?server=<url>&code=<código>`.
/// A pessoa nunca vê nem digita nada disso — o app só lê.
struct PairingLink: Equatable {
    static let scheme = "nexusplatform-mobile"

    var server: URL
    var code: String

    enum Failure: LocalizedError, Equatable {
        case notNexus
        var errorDescription: String? { L10n.tr("Este QR não é do Nexus. Gere um novo em Configurações › Dispositivos, no computador.") }
    }

    /// Texto lido do QR → endereço normalizado (HTTPS) + código. Qualquer outro QR é recusado.
    static func parse(_ text: String, allowLoopbackHTTP: Bool = ServerURL.defaultAllowsLoopbackHTTP) throws -> PairingLink {
        guard let comps = URLComponents(string: text.trimmingCharacters(in: .whitespacesAndNewlines)),
              comps.scheme?.lowercased() == scheme, comps.host?.lowercased() == "pair",
              let server = comps.queryItems?.first(where: { $0.name == "server" })?.value,
              let code = comps.queryItems?.first(where: { $0.name == "code" })?.value,
              !code.isEmpty
        else { throw Failure.notNexus }
        // O endereço passa pelas mesmas regras do login antigo (HTTPS obrigatório).
        let url = try ServerURL.normalize(server, allowLoopbackHTTP: allowLoopbackHTTP)
        return PairingLink(server: url, code: code)
    }
}
