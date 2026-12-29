// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import XCTest
@testable import Nexus

private final class FakeAuthority: SessionAuthority {
    var token: String? = "tok-1"
    var renewTo: String?
    var rejected = 0
    var renewCalls = 0
    var currentToken: String? { token }
    func renewSession(rejected: String?) async -> Bool {
        renewCalls += 1
        guard let renewTo else { return false }
        token = renewTo
        return true
    }
    func sessionRejected() { rejected += 1 }
}

final class ClientTests: XCTestCase {
    private let profile = ServerProfile(serverURL: URL(string: "https://nexus.test")!, email: "a@b.c")

    private func makeClient(_ auth: FakeAuthority) -> NexusClient {
        NexusClient(profile: profile, authority: auth, protocolClasses: [StubProtocol.self])
    }

    func testRoutesGoToApiPrefixWithBearer() async throws {
        StubProtocol.reset { _ in .json("[]") }
        let auth = FakeAuthority()
        _ = try await makeClient(auth).bots()
        let req = try XCTUnwrap(StubProtocol.requests.first)
        XCTAssertEqual(req.url?.absoluteString, "https://nexus.test/api/bots")
        XCTAssertEqual(req.value(forHTTPHeaderField: "Authorization"), "Bearer tok-1")
    }

    func testVaultWriteFileSendsPutWithPathAndContent() async throws {
        StubProtocol.reset { _ in .json("{\"ok\":true}") }
        try await makeClient(FakeAuthority()).vaultWriteFile(path: "Notas/a b.md", content: "# Olá\n\ntexto")
        let req = try XCTUnwrap(StubProtocol.requests.first)
        XCTAssertEqual(req.httpMethod, "PUT")
        XCTAssertEqual(req.url?.absoluteString, "https://nexus.test/api/vault/file")
        // URLProtocol delivers the body as a stream.
        let stream = try XCTUnwrap(req.httpBodyStream); stream.open(); defer { stream.close() }
        var data = Data(); var buf = [UInt8](repeating: 0, count: 1024)
        while stream.hasBytesAvailable { let n = stream.read(&buf, maxLength: buf.count); if n <= 0 { break }; data.append(buf, count: n) }
        let body = try JSONDecoder().decode([String: String].self, from: data)
        XCTAssertEqual(body, ["path": "Notas/a b.md", "content": "# Olá\n\ntexto"])
    }

    func test401RenewsAndRetriesOnce() async throws {
        StubProtocol.reset { req in
            req.value(forHTTPHeaderField: "Authorization") == "Bearer tok-2" ? .json("[]") : .json("{}", status: 401)
        }
        let auth = FakeAuthority(); auth.renewTo = "tok-2"
        _ = try await makeClient(auth).bots()
        XCTAssertEqual(StubProtocol.requests.count, 2)
        XCTAssertEqual(auth.renewCalls, 1)
        XCTAssertEqual(auth.rejected, 0)
    }

    func test401WithoutRenewalRejectsSession() async {
        StubProtocol.reset { _ in .json("{}", status: 401) }
        let auth = FakeAuthority()
        do { _ = try await makeClient(auth).bots(); XCTFail("deveria falhar") }
        catch { XCTAssertEqual(error as? APIError, .unauthorized) }
        XCTAssertEqual(auth.rejected, 1)
        XCTAssertEqual(StubProtocol.requests.count, 1)
    }

    func test401AfterRenewalStillFailsWithoutLooping() async {
        StubProtocol.reset { _ in .json("{}", status: 401) }
        let auth = FakeAuthority(); auth.renewTo = "tok-2"
        do { _ = try await makeClient(auth).bots(); XCTFail() } catch { XCTAssertEqual(error as? APIError, .unauthorized) }
        // Only this route: the stub is global and an earlier test's background call may land here.
        XCTAssertEqual(StubProtocol.requests.filter { $0.url?.path == "/api/bots" }.count, 2)
        XCTAssertEqual(auth.rejected, 1)
    }

    func testChatStreamIgnoresPingsAndBadFrames() async throws {
        StubProtocol.reset { _ in
            .sse([": ping\n\nevent: thinking\ndata: {\"text\":\"hm\"}\n\n", ": ping\n\nevent: delta\ndata: {quebrado\n\nevent: delta\ndata: {\"text\":\"ola\"}\n\n",
                  "event: done\ndata: {\"session_id\":\"s1\",\"reply\":\"ola\"}\n\n"])
        }
        let auth = FakeAuthority()
        var got: [ChatStreamEvent] = []
        for try await ev in makeClient(auth).chatStream(sessionId: "s1", message: "oi") { got.append(ev) }
        XCTAssertEqual(got.count, 4)
        XCTAssertEqual(got.first, .thinking("hm"))
        XCTAssertEqual(got[2], .delta("ola"))
        let req = try XCTUnwrap(StubProtocol.requests.first)
        XCTAssertEqual(req.url?.path, "/api/chat/stream")
        XCTAssertEqual(req.value(forHTTPHeaderField: "Accept"), "text/event-stream")
    }

    func testStreamRenewsOn401BeforeFirstEvent() async throws {
        StubProtocol.reset { req in
            req.value(forHTTPHeaderField: "Authorization") == "Bearer tok-2"
                ? .sse(["event: delta\ndata: {\"text\":\"ok\"}\n\n"]) : .json("{}", status: 401)
        }
        let auth = FakeAuthority(); auth.renewTo = "tok-2"
        var got: [ChatStreamEvent] = []
        for try await ev in makeClient(auth).chatStream(sessionId: nil, message: "x") { got.append(ev) }
        XCTAssertEqual(got, [.delta("ok")])
    }

    func testRegisterPushPostsToGatewayRoute() async throws {
        StubProtocol.reset { _ in .json("{\"ok\":true,\"deliverable\":false}") }
        let r = try await makeClient(FakeAuthority()).registerApns(token: "ab12")
        XCTAssertEqual(r.ok, true)
        let req = try XCTUnwrap(StubProtocol.requests.first)
        XCTAssertEqual(req.url?.path, "/api/devices/push")
        XCTAssertEqual(req.httpMethod, "POST")
    }
}
