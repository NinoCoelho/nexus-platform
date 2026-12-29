// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import XCTest
@testable import Nexus

@MainActor
final class ChatStoreTests: XCTestCase {
    private var servers: ServerStore!
    private var chats: ChatStore!
    private var models: [ChatSessionModel] = []

    override func setUp() async throws {
        Keychain.service = "br.com.opex.nexus-platform.tests"
    }

    override func tearDown() async throws {
        models.forEach { $0.shutdown() }
        models = []
    }

    // MARK: - Fixtures

    private static func frame(_ event: String, _ data: String) -> String { "event: \(event)\ndata: \(data)\n\n" }
    private static func delta(_ text: String) -> String { frame("delta", "{\"text\":\"\(text)\"}") }
    private static let settled = frame("turn_settled", "{\"session_id\":\"s1\"}")
    private static let history = """
    {"id":"s1","title":"t","messages":[{"seq":0,"role":"user","content":"oi"},\
    {"seq":1,"role":"assistant","content":"Olá mundo"}]}
    """

    private static func stream(_ chunks: [String], delay: TimeInterval = 0) -> StubProtocol.Reply {
        var reply = StubProtocol.Reply.sse(chunks)
        reply.headers["X-Session-Id"] = "s1"
        reply.chunkDelay = delay
        return reply
    }

    /// Pairs two accounts and serves the chat routes; `chat` answers POST /chat/stream.
    private func setUpServers(
        running: @escaping () -> Bool = { false },
        chat: @escaping (URLRequest) -> StubProtocol.Reply
    ) async throws -> (a: UUID, b: UUID) {
        StubProtocol.reset { req in
            let path = req.url?.path ?? ""
            let host = req.url?.host ?? "x"
            if path == "/mobile/pair" {
                return .json("{\"device_token\":\"dev-\(host)\",\"token\":\"jwt-\(host)\",\"user\":{\"email\":\"\(host)@b.c\"}}")
            }
            if path == "/api/chat/stream" { return chat(req) }
            if path == "/api/vault/upload" { return Self.stream([""], delay: 1) }
            if path == "/api/chat/s1/turn/active" { return .json("{\"running\":\(running())}") }
            if path == "/api/chat/s1/turn/stream" {
                return Self.stream([Self.delta("Olá "), Self.delta("mundo"), Self.settled])
            }
            if path == "/api/sessions/s1" { return .json(Self.history) }
            if path.hasSuffix("/events") { return .sse([]) }
            return .json("{}", status: 404)
        }
        let name = "nexus.tests.\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: name)!
        addTeardownBlock { defaults.removePersistentDomain(forName: name) }
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [StubProtocol.self]
        servers = ServerStore(defaults: defaults, auth: AuthClient(session: URLSession(configuration: config)),
                              urlProtocols: [StubProtocol.self])
        chats = ChatStore(servers: servers)
        try await servers.pair(scanned: "nexusplatform-mobile://pair?server=https%3A%2F%2Fa.test&code=ABCD-EFGH", deviceName: "x")
        let a = try XCTUnwrap(servers.activeID)
        try await servers.pair(scanned: "nexusplatform-mobile://pair?server=https%3A%2F%2Fb.test&code=ABCD-EFGH", deviceName: "x")
        let b = try XCTUnwrap(servers.activeID)
        await servers.switchTo(a)
        return (a, b)
    }

    private func model(_ server: UUID, session: String? = nil) -> ChatSessionModel {
        let m = chats.model(server: server, sessionID: session, projectID: "main")
        m.backoffUnit = 0.01
        models.append(m)
        return m
    }

    private func wait(_ what: String, _ condition: () -> Bool) async throws {
        for _ in 0..<300 {
            if condition() { return }
            try await Task.sleep(for: .milliseconds(10))
        }
        XCTFail("timed out: \(what)")
    }

    // MARK: -

    func testLeavingTheChatAndSwitchingAccountsKeepsTheTurn() async throws {
        let ids = try await setUpServers { _ in
            Self.stream([Self.delta("Olá "), Self.delta("mundo"), Self.settled], delay: 0.15)
        }
        let m = model(ids.a)
        m.appear()
        m.send("oi", options: TurnOptions())
        try await wait("first text") { m.items.last?.text == "Olá " }
        XCTAssertEqual(m.sessionID, "s1", "id comes from the header, before the turn ends")
        m.disappear()
        await servers.switchTo(ids.b)
        XCTAssertTrue(m.running)
        XCTAssertEqual(chats.activity[ids.a]?["s1"]?.running, true)
        try await wait("settled") { !m.running && m.items.last?.text == "Olá mundo" }
        XCTAssertEqual(chats.activity[ids.a]?["s1"], SessionActivity(running: false, needsInput: false, unread: true))
        XCTAssertFalse(StubProtocol.requests.contains { $0.url?.host == "b.test" && $0.url?.path.hasPrefix("/api/chat") == true })
        XCTAssertFalse(StubProtocol.requests.contains { $0.url?.path.hasSuffix("/cancel") == true })
        XCTAssertTrue(chats.model(server: ids.a, sessionID: "s1", projectID: nil) === m)
        XCTAssertTrue(chats.model(server: ids.a, sessionID: nil, projectID: "main") === m)
    }

    func testFollowerSeesTheTurnStartAndEnd() async throws {
        let ids = try await setUpServers { _ in
            Self.stream([Self.delta("Olá "), Self.settled], delay: 0.05)
        }
        let follower = RecordingFollower()
        chats.follower = follower
        let m = model(ids.a)
        m.send("oi", options: TurnOptions())
        try await wait("ended") { follower.ends == ["s1"] && !m.running }
        XCTAssertEqual(follower.updates.first?.session, "s1")
        XCTAssertEqual(follower.updates.first?.server, ids.a)
    }

    func testDroppedStreamReattachesAndDoesNotDuplicateText() async throws {
        var calls = 0
        let ids = try await setUpServers(running: { calls += 1; return calls == 1 }) { _ in
            Self.stream([Self.delta("Olá ")])
        }
        let m = model(ids.a)
        m.send("oi", options: TurnOptions())
        try await wait("settled") { !m.running }
        XCTAssertTrue(StubProtocol.requests.contains { $0.url?.path == "/api/chat/s1/turn/stream" })
        XCTAssertEqual(m.items.map(\.text), ["oi", "Olá mundo"])
        XCTAssertNil(m.error)
    }

    func testSendingWhileRunningQueuesWithoutTouchingTheStream() async throws {
        let ids = try await setUpServers { req in
            if let body = req.bodyText, body.contains("segunda") {
                return Self.stream([Self.frame("queued", "{\"qid\":\"q1\",\"session_id\":\"s1\"}")])
            }
            return Self.stream([Self.delta("Olá "), Self.delta("mundo"), Self.settled], delay: 0.3)
        }
        let m = model(ids.a)
        m.send("oi", options: TurnOptions())
        try await wait("first text") { m.items.last?.text == "Olá " }
        m.send("segunda", options: TurnOptions())
        try await wait("chip") { m.state.queued.map(\.text) == ["segunda"] }
        XCTAssertTrue(m.running)
        try await wait("settled") { !m.running }
    }

    func testStopWhileUploadingGivesTheMessageBack() async throws {
        let ids = try await setUpServers { _ in Self.stream([Self.settled]) }
        let m = model(ids.a, session: "s1")
        let file = StagedAttachment(name: "a.txt", mimeType: "text/plain", data: Data("x".utf8))
        m.send("veja", attachments: [file], options: TurnOptions())
        try await wait("uploading") { m.uploading }
        m.stop()
        XCTAssertFalse(m.running)
        XCTAssertFalse(m.uploading)
        XCTAssertEqual(m.draft?.text, "veja")
        XCTAssertEqual(m.draft?.staged.map(\.name), ["a.txt"])
        XCTAssertFalse(m.items.contains { $0.text == "veja" })
    }

    func testRefusedSendPutsTheTextBack() async throws {
        let ids = try await setUpServers { _ in .json("{\"detail\":\"turn_active\"}", status: 409) }
        let m = model(ids.a, session: "s1")
        m.send("oi", options: TurnOptions())
        try await wait("draft") { m.draft?.text == "oi" }
        XCTAssertFalse(m.running)
        XCTAssertNotNil(m.error)
    }
}

private extension URLRequest {
    /// URLProtocol receives the body as a stream.
    var bodyText: String? {
        if let httpBody { return String(decoding: httpBody, as: UTF8.self) }
        guard let stream = httpBodyStream else { return nil }
        stream.open()
        defer { stream.close() }
        var data = Data()
        var buffer = [UInt8](repeating: 0, count: 4096)
        while stream.hasBytesAvailable {
            let n = stream.read(&buffer, maxLength: buffer.count)
            if n <= 0 { break }
            data.append(buffer, count: n)
        }
        return String(decoding: data, as: UTF8.self)
    }
}

private final class RecordingFollower: TurnFollower {
    var updates: [TurnSnapshot] = []
    var ends: [String] = []
    func update(_ turn: TurnSnapshot) { updates.append(turn) }
    func ended(server: UUID, session: String, failed: Bool) { ends.append(session) }
    func reconcile(server: UUID, running: Set<String>) {}
}
