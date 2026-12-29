// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import XCTest
@testable import Nexus

final class PairingLinkTests: XCTestCase {
    private func link(_ server: String, _ code: String) -> String {
        let s = server.addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? server
        return "nexusplatform-mobile://pair?server=\(s)&code=\(code)"
    }

    func testParsesServerAndCodeFromTheQR() throws {
        let l = try PairingLink.parse(link("https://nino-max.bonito-halosaur.ts.net", "ABCD-EFGH"))
        XCTAssertEqual(l.server.absoluteString, "https://nino-max.bonito-halosaur.ts.net")
        XCTAssertEqual(l.code, "ABCD-EFGH")
    }

    func testRejectsAnyQRThatIsNotNexus() {
        for text in ["https://example.com", "WIFI:S:casa;T:WPA;P:x;;", "nexusplatform://pair?server=https%3A%2F%2Fa.b&code=X",
                     "nexusplatform-mobile://other?server=https%3A%2F%2Fa.b&code=X",
                     "nexusplatform-mobile://pair?code=ABCD-EFGH", "nexusplatform-mobile://pair?server=https%3A%2F%2Fa.b", ""] {
            XCTAssertThrowsError(try PairingLink.parse(text), text) { XCTAssertEqual($0 as? PairingLink.Failure, .notNexus, text) }
        }
    }

    func testServerMustBeHTTPSOutsideLoopback() {
        XCTAssertThrowsError(try PairingLink.parse(link("http://192.168.1.10:18900", "ABCD-EFGH"), allowLoopbackHTTP: false))
        XCTAssertNoThrow(try PairingLink.parse(link("http://127.0.0.1:18900", "ABCD-EFGH"), allowLoopbackHTTP: true))
    }
}

final class PairingStoreTests: XCTestCase {
    override func setUp() {
        Keychain.service = "br.com.opex.nexus-platform.tests"
    }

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

    /// URLSession delivers the body as a stream to the URLProtocol.
    private static func bodyString(_ req: URLRequest) -> String? {
        if let d = req.httpBody { return String(data: d, encoding: .utf8) }
        guard let stream = req.httpBodyStream else { return nil }
        stream.open(); defer { stream.close() }
        var data = Data(); var buf = [UInt8](repeating: 0, count: 1024)
        while stream.hasBytesAvailable {
            let n = stream.read(&buf, maxLength: buf.count)
            if n <= 0 { break }
            data.append(buf, count: n)
        }
        return String(data: data, encoding: .utf8)
    }

    private let qr = "nexusplatform-mobile://pair?server=https%3A%2F%2Fnexus.test&code=ABCD-EFGH"

    private func pairReply() -> StubProtocol.Reply {
        .json("{\"device_id\":\"dev-1\",\"device_token\":\"dev-secret\",\"token\":\"jwt-1\",\"expires_at\":\"2099-01-01T00:00:00+00:00\",\"user\":{\"email\":\"a@b.c\",\"role\":\"user\"}}")
    }

    @MainActor
    func testPairingStoresDeviceTokenAndNoPassword() async throws {
        StubProtocol.reset { req in
            req.url?.path == "/mobile/pair" ? self.pairReply() : .json("{}")
        }
        let store = ServerStore(defaults: defaults(), auth: auth(), urlProtocols: [StubProtocol.self])
        try await store.pair(scanned: qr, deviceName: "iPhone do Nino")

        XCTAssertTrue(store.isSignedIn)
        XCTAssertTrue(store.isPaired)
        XCTAssertEqual(store.currentToken, "jwt-1")
        let id = try XCTUnwrap(store.profile?.id)
        XCTAssertEqual(Keychain.getString(account: ServerStore.account(.device, id)), "dev-secret")
        XCTAssertNil(Keychain.getString(account: ServerStore.account(.password, id)))
        XCTAssertEqual(store.profile?.email, "a@b.c")
        // The code goes in the pairing request body, along with the device name.
        let sent = StubProtocol.requests.first { $0.url?.path == "/mobile/pair" }
        let body = sent.flatMap { Self.bodyString($0) } ?? ""
        XCTAssertTrue(body.contains("ABCD-EFGH") && body.contains("iPhone do Nino"), body)
    }

    @MainActor
    func testUsedOrExpiredQRIsReportedAndNothingIsStored() async {
        StubProtocol.reset { _ in .json("{\"detail\":\"invalid pairing code\",\"code\":\"pair_code_invalid\"}", status: 400) }
        let store = ServerStore(defaults: defaults(), auth: auth(), urlProtocols: [StubProtocol.self])
        do {
            try await store.pair(scanned: qr, deviceName: "x")
            XCTFail("deveria falhar")
        } catch { XCTAssertEqual(error as? AuthError, .pairingInvalid) }
        XCTAssertFalse(store.isPaired)
        XCTAssertNil(store.currentToken)
    }

    @MainActor
    func testSilentRenewalUsesTheDeviceTokenNotAPassword() async throws {
        var renewals = 0
        StubProtocol.reset { req in
            switch req.url?.path {
            case "/mobile/pair": return self.pairReply()
            case "/mobile/device-token": renewals += 1; return .json("{\"token\":\"jwt-2\",\"user\":{\"email\":\"a@b.c\"}}")
            default: return req.value(forHTTPHeaderField: "Authorization") == "Bearer jwt-2" ? .json("[]") : .json("{}", status: 401)
            }
        }
        let store = ServerStore(defaults: defaults(), auth: auth(), urlProtocols: [StubProtocol.self])
        try await store.pair(scanned: qr, deviceName: "x")
        let bots = try await store.client!.bots()   // 401 -> renews via device token -> retries
        XCTAssertTrue(bots.isEmpty)
        XCTAssertEqual(store.currentToken, "jwt-2")
        XCTAssertEqual(renewals, 1)
        XCTAssertFalse(StubProtocol.requests.contains { $0.url?.path == "/auth/login" })
    }

    @MainActor
    func testRevokedDeviceSendsTheUserBackToScan() async throws {
        StubProtocol.reset { req in
            switch req.url?.path {
            case "/mobile/pair": return self.pairReply()
            case "/mobile/device-token": return .json("{\"detail\":\"device revoked\",\"code\":\"device_revoked\"}", status: 401)
            default: return .json("{}", status: 401)
            }
        }
        let store = ServerStore(defaults: defaults(), auth: auth(), urlProtocols: [StubProtocol.self])
        try await store.pair(scanned: qr, deviceName: "x")
        let id = try XCTUnwrap(store.profile?.id)
        _ = try? await store.client!.bots()
        try await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertTrue(store.sessionExpired)
        XCTAssertFalse(store.isPaired)
        XCTAssertNil(Keychain.getString(account: ServerStore.account(.device, id)))
    }

    @MainActor
    func testNetworkFailureOnRenewalKeepsTheDeviceToken() async throws {
        StubProtocol.reset { req in
            switch req.url?.path {
            case "/mobile/pair": return self.pairReply()
            case "/mobile/device-token": return .json("{}", status: 503)
            default: return .json("{}", status: 401)
            }
        }
        let store = ServerStore(defaults: defaults(), auth: auth(), urlProtocols: [StubProtocol.self])
        try await store.pair(scanned: qr, deviceName: "x")
        _ = try? await store.client!.bots()
        try await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertFalse(store.sessionExpired, "a transient failure must not drop the paired device")
        XCTAssertTrue(store.isPaired)
    }

    @MainActor
    func testPasswordRenewalServerErrorKeepsTheCredentials() async throws {
        var logins = 0
        StubProtocol.reset { req in
            guard req.url?.path == "/auth/login" else { return .json("{}", status: 401) }
            logins += 1
            return logins == 1
                ? .json("{\"token\":\"jwt-1\",\"user\":{\"email\":\"a@b.c\"}}")
                : .json("{}", status: 500)
        }
        let store = ServerStore(defaults: defaults(), auth: auth(), urlProtocols: [StubProtocol.self])
        try await store.signIn(server: "https://a.test", email: "a@b.c", password: "pw", remember: true)
        let id = try XCTUnwrap(store.profile?.id)
        _ = try? await store.client!.bots()
        try await Task.sleep(nanoseconds: 100_000_000)
        XCTAssertEqual(logins, 2, "the renewal was attempted")
        XCTAssertFalse(store.sessionExpired)
        XCTAssertEqual(Keychain.getString(account: ServerStore.account(.password, id)), "pw")
        XCTAssertEqual(store.currentToken, "jwt-1")
    }

    @MainActor
    func testSignOutRevokesTheDeviceOnTheServer() async throws {
        StubProtocol.reset { req in req.url?.path == "/mobile/pair" ? self.pairReply() : .json("{\"ok\":true}") }
        let store = ServerStore(defaults: defaults(), auth: auth(), urlProtocols: [StubProtocol.self])
        try await store.pair(scanned: qr, deviceName: "x")
        let id = try XCTUnwrap(store.profile?.id)
        await store.signOut()
        XCTAssertTrue(StubProtocol.requests.contains { $0.url?.path == "/mobile/unpair" })
        XCTAssertNil(Keychain.getString(account: ServerStore.account(.device, id)))
        XCTAssertNil(store.profile)
    }
}
