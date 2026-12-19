// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import XCTest
@testable import Nexus

final class LocalizationTests: XCTestCase {
    // MARK: Catalogs

    private func catalog(_ name: String) throws -> [String: Any] {
        // .../ios/NexusTests/LocalizationTests.swift -> .../ios/Nexus/<name>.xcstrings
        let url = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("Nexus/\(name).xcstrings")
        let data = try Data(contentsOf: url)
        let json = try JSONSerialization.jsonObject(with: data) as? [String: Any]
        XCTAssertEqual(json?["sourceLanguage"] as? String, "pt-BR")
        return try XCTUnwrap(json?["strings"] as? [String: Any])
    }

    /// Text of a localization: simple stringUnit or the plural variations.
    private func values(_ loc: [String: Any]?) -> [String] {
        guard let loc else { return [] }
        if let unit = loc["stringUnit"] as? [String: Any], let v = unit["value"] as? String { return [v] }
        if let plural = (loc["variations"] as? [String: Any])?["plural"] as? [String: Any] {
            return ["one", "other"].compactMap { ((plural[$0] as? [String: Any])?["stringUnit"] as? [String: Any])?["value"] as? String }
        }
        return []
    }

    private func placeholders(_ s: String) -> [String] {
        let re = try! NSRegularExpression(pattern: "%(?:\\d+\\$)?(?:lld|@|d|f)")
        return re.matches(in: s, range: NSRange(s.startIndex..., in: s)).map { String(s[Range($0.range, in: s)!]) }
    }

    func testEveryKeyHasAllThreeLanguages() throws {
        for name in ["Localizable", "InfoPlist"] {
            let strings = try catalog(name)
            XCTAssertFalse(strings.isEmpty, name)
            for (key, entry) in strings {
                let locs = (entry as? [String: Any])?["localizations"] as? [String: Any]
                for lang in ["pt-BR", "en", "es"] {
                    let v = values(locs?[lang] as? [String: Any])
                    XCTAssertFalse(v.isEmpty, "\(name): '\(key)' sem \(lang)")
                    XCTAssertTrue(v.allSatisfy { !$0.isEmpty }, "\(name): '\(key)' vazio em \(lang)")
                    // Plural: both forms (one/other) present.
                    if (locs?[lang] as? [String: Any])?["variations"] != nil {
                        XCTAssertEqual(v.count, 2, "\(name): '\(key)' plural incompleto em \(lang)")
                    }
                }
            }
        }
    }

    func testPlaceholdersMatchAcrossLanguages() throws {
        let strings = try catalog("Localizable")
        for (key, entry) in strings {
            let locs = (entry as? [String: Any])?["localizations"] as? [String: Any]
            let ref = Set(placeholders(values(locs?["pt-BR"] as? [String: Any]).last ?? ""))
            for lang in ["en", "es"] {
                for v in values(locs?[lang] as? [String: Any]) {
                    // The plural "one" may omit the number; only checks "other"/simple.
                    if v == values(locs?[lang] as? [String: Any]).first, values(locs?[lang] as? [String: Any]).count == 2 { continue }
                    XCTAssertEqual(Set(placeholders(v)), ref, "'\(key)' em \(lang): placeholders diferem")
                }
            }
        }
    }

    // MARK: Resolver (account › device › English)

    func testResolverAccountWins() {
        XCTAssertEqual(AppLanguage.resolve(account: "es", preferred: ["pt-BR"]), "es")
        XCTAssertEqual(AppLanguage.resolve(account: "en", preferred: ["pt-BR"]), "en")
        XCTAssertEqual(AppLanguage.resolve(account: "pt", preferred: ["en-US"]), "pt")
    }

    func testResolverFollowsDeviceWhenAccountIsNil() {
        XCTAssertEqual(AppLanguage.resolve(account: nil, preferred: ["pt-BR"]), "pt")
        XCTAssertEqual(AppLanguage.resolve(account: nil, preferred: ["es-MX"]), "es")
        XCTAssertEqual(AppLanguage.resolve(account: nil, preferred: ["en-GB"]), "en")
        // First of the three supported, skipping unsupported ones.
        XCTAssertEqual(AppLanguage.resolve(account: nil, preferred: ["de-DE", "es-ES", "pt-BR"]), "es")
    }

    func testResolverFallsBackToEnglish() {
        XCTAssertEqual(AppLanguage.resolve(account: nil, preferred: ["de"]), "en")
        XCTAssertEqual(AppLanguage.resolve(account: nil, preferred: ["fr-FR", "ja"]), "en")
        XCTAssertEqual(AppLanguage.resolve(account: nil, preferred: []), "en")
        // Unknown account language is ignored: the device wins.
        XCTAssertEqual(AppLanguage.resolve(account: "de", preferred: ["es"]), "es")
    }

    // MARK: LanguageStore

    func testStoreAppliesAndPersistsAccountLanguage() {
        let name = "nexus.tests.lang.\(UUID().uuidString)"
        let d = UserDefaults(suiteName: name)!
        addTeardownBlock { d.removePersistentDomain(forName: name) }
        let store = LanguageStore(defaults: d, preferred: { ["pt-BR"] })
        XCTAssertEqual(store.code, "pt")
        store.setAccount("es")
        XCTAssertEqual(store.code, "es")
        XCTAssertEqual(store.locale.identifier, "es_419")
        // Relaunch the app: account language restored before any network.
        XCTAssertEqual(LanguageStore(defaults: d, preferred: { ["pt-BR"] }).code, "es")
        store.setAccount(nil)
        XCTAssertEqual(store.code, "pt")
        XCTAssertEqual(LanguageStore(defaults: d, preferred: { ["de"] }).code, "en")
    }

    // MARK: Strings built in code (real bundle)

    func testRuntimeLookupHonorsLanguage() {
        let shared = LanguageStore.shared
        addTeardownBlock { shared.setAccount(nil) }
        shared.setAccount("en")
        XCTAssertEqual(L10n.tr("Cancelar"), "Cancel")
        XCTAssertEqual(L10n.tr("Sem permissão"), "No permission")
        XCTAssertEqual(L10n.tr("Erro do servidor (\(500))"), "Server error (500)")
        XCTAssertEqual(L10n.tr("Contexto: \(42)% usado (\("1k") de \("8k") tokens)"), "Context: 42% used (1k of 8k tokens)")
        XCTAssertEqual(L10n.tr("\(1) mensagens"), "1 message")
        XCTAssertEqual(L10n.tr("\(3) mensagens"), "3 messages")
        shared.setAccount("es")
        XCTAssertEqual(L10n.tr("Sair"), "Cerrar sesión")
        XCTAssertEqual(L10n.tr("\(3) mensagens"), "3 mensajes")
        shared.setAccount("pt")
        XCTAssertEqual(L10n.tr("Sair"), "Sair")
        XCTAssertEqual(L10n.tr("\(2) mensagens"), "2 mensagens")
    }

    func testErrorDescriptionsFollowLanguage() {
        let shared = LanguageStore.shared
        addTeardownBlock { shared.setAccount(nil) }
        shared.setAccount("en")
        XCTAssertEqual(AuthError.invalidCredentials.errorDescription, "Incorrect email or password.")
        XCTAssertEqual(APIError.unauthorized.errorDescription, "Your session expired. Sign in again.")
        shared.setAccount("es")
        XCTAssertEqual(ServerURL.Failure.empty.errorDescription, "Ingresa la dirección del servidor.")
    }

    func testCompactNumbersUseAccountLocale() {
        let shared = LanguageStore.shared
        addTeardownBlock { shared.setAccount(nil) }
        shared.setAccount("pt")
        XCTAssertEqual(ContextCard.compact(1500), "1,5k")
        shared.setAccount("en")
        XCTAssertEqual(ContextCard.compact(1500), "1.5k")
    }

    // MARK: /auth/me

    @MainActor
    func testRefreshLanguageReadsAccountLanguage() async throws {
        let name = "nexus.tests.lang.\(UUID().uuidString)"
        let d = UserDefaults(suiteName: name)!
        addTeardownBlock { d.removePersistentDomain(forName: name); Keychain.delete(account: "session-token") }
        Keychain.service = "br.com.opex.nexus-platform.tests"
        StubProtocol.reset { req in
            switch req.url?.path {
            case "/auth/login": return .json("{\"token\":\"jwt-9\",\"user\":{\"email\":\"a@b.c\"}}")
            case "/auth/me": return .json("{\"id\":\"u\",\"email\":\"a@b.c\",\"language\":\"es\"}")
            default: return .json("{}")
            }
        }
        let cfg = URLSessionConfiguration.ephemeral
        cfg.protocolClasses = [StubProtocol.self]
        let langs = LanguageStore(defaults: d, preferred: { ["pt-BR"] })
        let store = ServerStore(defaults: d, auth: AuthClient(session: URLSession(configuration: cfg)),
                                urlProtocols: [StubProtocol.self], languages: langs)
        try await store.signIn(server: "https://nexus.test", email: "a@b.c", password: "pw", remember: false)
        XCTAssertEqual(langs.code, "pt")
        await store.refreshLanguage()
        XCTAssertEqual(langs.code, "es")
        let me = StubProtocol.requests.last
        XCTAssertEqual(me?.url?.path, "/auth/me")
        XCTAssertEqual(me?.value(forHTTPHeaderField: "Authorization"), "Bearer jwt-9")

        // language null = follow the device
        StubProtocol.reset { _ in .json("{\"language\":null}") }
        await store.refreshLanguage()
        XCTAssertEqual(langs.code, "pt")

        // Network/server failure keeps the last language.
        langs.setAccount("en")
        StubProtocol.reset { _ in .json("{}", status: 500) }
        await store.refreshLanguage()
        XCTAssertEqual(langs.code, "en")

        await store.signOut()
        XCTAssertEqual(langs.code, "pt")
    }
}
