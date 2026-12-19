// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import XCTest
@testable import Nexus

final class StoreTests: XCTestCase {
    override func setUp() {
        Keychain.service = "br.com.opex.nexus-platform.tests"
        Keychain.delete(account: "session-token")
        Keychain.delete(account: "session-password")
    }

    private func isolatedDefaults() -> UserDefaults {
        let name = "nexus.tests.\(UUID().uuidString)"
        let d = UserDefaults(suiteName: name)!
        addTeardownBlock { d.removePersistentDomain(forName: name) }
        return d
    }

    private func authClient() -> AuthClient {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.protocolClasses = [StubProtocol.self]
        return AuthClient(session: URLSession(configuration: cfg))
    }

    func testKeychainRoundTrip() {
        XCTAssertTrue(Keychain.set("segredo", account: "t"), "Keychain unavailable on this test target")
        XCTAssertEqual(Keychain.getString(account: "t"), "segredo")
        XCTAssertTrue(Keychain.set("novo", account: "t"))
        XCTAssertEqual(Keychain.getString(account: "t"), "novo")
        Keychain.delete(account: "t")
        XCTAssertNil(Keychain.getString(account: "t"))
    }

    @MainActor
    func testSignInStoresTokenInKeychainAndSignOutWipesIt() async throws {
        StubProtocol.reset { req in
            if req.url?.path == "/auth/login" {
                return .json("{\"token\":\"jwt-123\",\"expires_at\":\"2099-01-01T00:00:00.123456+00:00\",\"user\":{\"email\":\"a@b.c\",\"role\":\"user\"}}")
            }
            return .json("{\"ok\":\"true\"}")
        }
        let defaults = isolatedDefaults()
        let store = ServerStore(defaults: defaults, auth: authClient(), urlProtocols: [StubProtocol.self])
        try await store.signIn(server: "https://nexus.test/qualquer", email: " a@b.c ", password: "pw", remember: false)

        XCTAssertEqual(store.currentToken, "jwt-123")
        XCTAssertEqual(Keychain.getString(account: "session-token"), "jwt-123")
        XCTAssertNil(Keychain.getString(account: "session-password"))
        XCTAssertEqual(store.profile?.serverURL.absoluteString, "https://nexus.test")
        XCTAssertNotNil(store.client)
        // The token does not go to UserDefaults.
        let blob = defaults.dictionaryRepresentation().description
        XCTAssertFalse(blob.contains("jwt-123"))

        // Relaunch the app: profile + token restored.
        let again = ServerStore(defaults: defaults, auth: authClient(), urlProtocols: [StubProtocol.self])
        XCTAssertEqual(again.currentToken, "jwt-123")
        XCTAssertNotNil(again.client)

        await store.signOut()
        XCTAssertNil(store.currentToken)
        XCTAssertNil(Keychain.getString(account: "session-token"))
        XCTAssertNil(store.client)
        XCTAssertNil(store.profile)
        let logout = StubProtocol.requests.last
        XCTAssertEqual(logout?.url?.path, "/auth/logout")
        XCTAssertEqual(logout?.value(forHTTPHeaderField: "Authorization"), "Bearer jwt-123")
    }

    @MainActor
    func testBadCredentialsAreReportedAndNothingIsStored() async {
        StubProtocol.reset { _ in .json("{\"detail\":\"invalid credentials\"}", status: 401) }
        let store = ServerStore(defaults: isolatedDefaults(), auth: authClient(), urlProtocols: [StubProtocol.self])
        do {
            try await store.signIn(server: "https://nexus.test", email: "a@b.c", password: "x", remember: true)
            XCTFail("deveria falhar")
        } catch { XCTAssertEqual(error as? AuthError, .invalidCredentials) }
        XCTAssertNil(store.currentToken)
        XCTAssertNil(Keychain.getString(account: "session-token"))
        XCTAssertNil(Keychain.getString(account: "session-password"))
    }

    @MainActor
    func testSilentRenewalWithRememberedPassword() async throws {
        var logins = 0
        StubProtocol.reset { req in
            if req.url?.path == "/auth/login" { logins += 1; return .json("{\"token\":\"jwt-\(logins)\",\"user\":{\"email\":\"a@b.c\"}}") }
            return req.value(forHTTPHeaderField: "Authorization") == "Bearer jwt-2" ? .json("[]") : .json("{}", status: 401)
        }
        let store = ServerStore(defaults: isolatedDefaults(), auth: authClient(), urlProtocols: [StubProtocol.self])
        try await store.signIn(server: "https://nexus.test", email: "a@b.c", password: "pw", remember: true)
        XCTAssertEqual(Keychain.getString(account: "session-password"), "pw")
        let bots = try await store.client!.bots()   // 401 -> relogin -> repete
        XCTAssertTrue(bots.isEmpty)
        XCTAssertEqual(store.currentToken, "jwt-2")
        XCTAssertEqual(logins, 2)
    }

    func testDateParsing() {
        XCTAssertNotNil(AuthClient.parseDate("2026-12-15T10:00:00.123456+00:00"))
        XCTAssertNotNil(AuthClient.parseDate("2026-12-15T10:00:00+00:00"))
        XCTAssertNotNil(AuthClient.parseDate("2026-12-15T10:00:00.123456"))
    }
}
