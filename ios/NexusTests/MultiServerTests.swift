// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import XCTest
@testable import Nexus

final class MultiServerTests: XCTestCase {
    override func setUp() { Keychain.service = "br.com.opex.nexus-platform.tests" }

    private func defaults() -> UserDefaults {
        let name = "nexus.tests.\(UUID().uuidString)"
        let d = UserDefaults(suiteName: name)!
        addTeardownBlock { d.removePersistentDomain(forName: name) }
        return d
    }

    private func auth() -> AuthClient {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.protocolClasses = [StubProtocol.self]
        return AuthClient(session: URLSession(configuration: cfg))
    }

    private func qr(_ host: String) -> String {
        "nexusplatform-mobile://pair?server=https%3A%2F%2F\(host)&code=ABCD-EFGH"
    }

    private func pairStub() {
        StubProtocol.reset { req in
            guard req.url?.path == "/mobile/pair" else { return .json("{}") }
            let host = req.url?.host ?? "x"
            return .json("{\"device_token\":\"dev-\(host)\",\"token\":\"jwt-\(host)\",\"user\":{\"email\":\"\(host)@b.c\"}}")
        }
    }

    @MainActor
    func testTwoServersCoexistAndSwitch() async throws {
        pairStub()
        let store = ServerStore(defaults: defaults(), auth: auth(), urlProtocols: [StubProtocol.self])
        try await store.pair(scanned: qr("a.test"), deviceName: "x")
        let a = try XCTUnwrap(store.profile?.id)
        try await store.pair(scanned: qr("b.test"), deviceName: "x")
        let b = try XCTUnwrap(store.profile?.id)
        XCTAssertNotEqual(a, b)
        XCTAssertEqual(store.profiles.count, 2)
        XCTAssertEqual(store.currentToken, "jwt-b.test")

        await store.switchTo(a)
        XCTAssertEqual(store.activeID, a)
        XCTAssertEqual(store.currentToken, "jwt-a.test")
        XCTAssertEqual(store.client?.profile.serverURL.host, "a.test")
        // The other account's secrets stay untouched.
        XCTAssertEqual(Keychain.getString(account: ServerStore.account(.device, b)), "dev-b.test")
    }

    @MainActor
    func testPairingTheSameAccountAgainUpdatesInsteadOfDuplicating() async throws {
        pairStub()
        let store = ServerStore(defaults: defaults(), auth: auth(), urlProtocols: [StubProtocol.self])
        try await store.pair(scanned: qr("a.test"), deviceName: "x")
        try await store.pair(scanned: qr("a.test"), deviceName: "x")
        XCTAssertEqual(store.profiles.count, 1)
    }

    @MainActor
    func testSignOutRemovesOnlyTheActiveAccountAndActivatesAnother() async throws {
        pairStub()
        let d = defaults()
        let store = ServerStore(defaults: d, auth: auth(), urlProtocols: [StubProtocol.self])
        try await store.pair(scanned: qr("a.test"), deviceName: "x")
        let a = try XCTUnwrap(store.profile?.id)
        try await store.pair(scanned: qr("b.test"), deviceName: "x")
        await store.signOut()
        XCTAssertEqual(store.profiles.map(\.id), [a])
        XCTAssertEqual(store.activeID, a)
        XCTAssertEqual(store.currentToken, "jwt-a.test")
        // Persisted: a relaunch sees the same single account.
        let again = ServerStore(defaults: d, auth: auth(), urlProtocols: [StubProtocol.self])
        XCTAssertEqual(again.profiles.map(\.id), [a])
    }

    @MainActor
    func testLegacySingleProfileIsMigratedWithItsSecrets() throws {
        let d = defaults()
        let old = ServerProfile(serverURL: URL(string: "https://old.test")!, email: "a@b.c")
        d.set(try JSONEncoder().encode(old), forKey: "nexus.platform.profile.v1")
        Keychain.set("jwt-old", account: "session-token")
        Keychain.set("dev-old", account: "device-token")
        let store = ServerStore(defaults: d, auth: auth(), urlProtocols: [StubProtocol.self])
        XCTAssertEqual(store.profiles, [old])
        XCTAssertEqual(store.activeID, old.id)
        XCTAssertEqual(store.currentToken, "jwt-old")
        XCTAssertEqual(Keychain.getString(account: ServerStore.account(.device, old.id)), "dev-old")
        XCTAssertNil(Keychain.getString(account: "session-token"))
        XCTAssertNil(Keychain.getString(account: "device-token"))
        XCTAssertNil(d.data(forKey: "nexus.platform.profile.v1"))
    }

    // MARK: Entra ID

    func testOidcCallbackParsing() throws {
        XCTAssertEqual(try OidcLogin.parseCallback(URL(string: "nexusplatform-mobile://oidc?code=abc")!), "abc")
        XCTAssertThrowsError(try OidcLogin.parseCallback(URL(string: "nexusplatform-mobile://oidc?error=idp_denied")!)) {
            XCTAssertEqual($0 as? AuthError, .oidcFailed("idp_denied"))
        }
        XCTAssertThrowsError(try OidcLogin.parseCallback(URL(string: "nexusplatform-mobile://oidc")!))
        XCTAssertThrowsError(try OidcLogin.parseCallback(URL(string: "evil://oidc?code=abc")!))
        XCTAssertEqual(OidcLogin.loginURL(server: URL(string: "https://n.test")!)?.absoluteString,
                       "https://n.test/auth/oidc/login?client=ios")
    }

    func testOidcStatusEnabledDisabledAndOldGateway() async throws {
        StubProtocol.reset { req in
            switch req.url?.host {
            case "on.test": return .json("{\"enabled\":true,\"label\":\"Microsoft\"}")
            case "off.test": return .json("{\"enabled\":false,\"label\":\"\"}")
            default: return .json("{}", status: 404)
            }
        }
        let c = auth()
        let on = try await c.oidcStatus(server: URL(string: "https://on.test")!)
        XCTAssertEqual(on, .init(enabled: true, label: "Microsoft"))
        let off = try await c.oidcStatus(server: URL(string: "https://off.test")!)
        XCTAssertFalse(off.enabled)
        let old = try await c.oidcStatus(server: URL(string: "https://old.test")!)
        XCTAssertFalse(old.enabled)
    }

    @MainActor
    func testEntraSignInStoresADeviceToken() async throws {
        StubProtocol.reset { req in
            req.url?.path == "/auth/oidc/mobile-exchange"
                ? .json("{\"device_token\":\"dev-1\",\"token\":\"jwt-1\",\"user\":{\"email\":\"ana@corp.test\"}}")
                : .json("{}")
        }
        let store = ServerStore(defaults: defaults(), auth: auth(), urlProtocols: [StubProtocol.self])
        try await store.signInWithEntra(server: URL(string: "https://corp.test")!, code: "handoff", deviceName: "iPhone")
        XCTAssertTrue(store.isSignedIn)
        XCTAssertTrue(store.isPaired)
        XCTAssertEqual(store.profile?.email, "ana@corp.test")
        let sent = StubProtocol.requests.first { $0.url?.path == "/auth/oidc/mobile-exchange" }
        XCTAssertEqual(sent?.httpMethod, "POST")
    }

    @MainActor
    func testEntraExchangeWithUsedCodeFails() async {
        StubProtocol.reset { _ in .json("{\"detail\":\"x\"}", status: 401) }
        let store = ServerStore(defaults: defaults(), auth: auth(), urlProtocols: [StubProtocol.self])
        do {
            try await store.signInWithEntra(server: URL(string: "https://corp.test")!, code: "x", deviceName: "i")
            XCTFail("deveria falhar")
        } catch { XCTAssertEqual(error as? AuthError, .oidcFailed("handoff")) }
        XCTAssertTrue(store.profiles.isEmpty)
    }
}
