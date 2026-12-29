// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Security
import XCTest
@testable import Nexus

final class ShareTests: XCTestCase {
    private var previousService = ""

    override func setUp() {
        previousService = Keychain.service
        Keychain.service = "br.com.opex.nexus-platform.tests.share"
    }

    override func tearDown() {
        Keychain.delete(account: "a")
        Keychain.service = previousService
    }

    private func group(of account: String) -> String? {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: Keychain.service,
            kSecAttrAccount as String: account,
            kSecReturnAttributes as String: true,
        ]
        var result: AnyObject?
        SecItemCopyMatching(query as CFDictionary, &result)
        return (result as? [String: Any])?[kSecAttrAccessGroup as String] as? String
    }

    func testItemsFromOlderBuildsMoveToTheSharedGroup() {
        Keychain.delete(account: "a")
        // What the previous version wrote: no access group.
        let old: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: Keychain.service,
            kSecAttrAccount as String: "a",
            kSecValueData as String: Data("segredo".utf8),
        ]
        XCTAssertEqual(SecItemAdd(old as CFDictionary, nil), errSecSuccess)
        XCTAssertNotEqual(group(of: "a"), AppGroup.id)

        Keychain.shareExisting()

        XCTAssertEqual(group(of: "a"), AppGroup.id)
        XCTAssertEqual(Keychain.getString(account: "a"), "segredo")
    }

    func testNewItemsAreSharedAndStayUpdatable() {
        Keychain.set("um", account: "a")
        Keychain.set("dois", account: "a")
        XCTAssertEqual(group(of: "a"), AppGroup.id)
        XCTAssertEqual(Keychain.getString(account: "a"), "dois")
    }

    func testSharedAccountsRoundTrip() {
        let suite = UserDefaults(suiteName: "share-tests")!
        defer { suite.removePersistentDomain(forName: "share-tests") }
        XCTAssertTrue(SharedAccounts.load(from: suite).profiles.isEmpty)
        let profile = ServerProfile(serverURL: URL(string: "https://a.example")!, email: "a@b.c")
        let saved = SharedAccounts(profiles: [profile], active: profile.id)
        saved.save(to: suite)
        XCTAssertEqual(SharedAccounts.load(from: suite), saved)
    }

    // MARK: Sending

    private func send(_ reply: StubProtocol.Reply) async throws -> ShareSender.Outcome {
        StubProtocol.reset { _ in reply }
        let profile = ServerProfile(serverURL: URL(string: "https://a.example")!, email: "a@b.c")
        let client = NexusClient(profile: profile, authority: nil, protocolClasses: [StubProtocol.self])
        let bot = Bot(id: "p1", kind: "bot", name: "Ops", handle: "ops", sessionId: "s1")
        return try await ShareSender.send(client: client, bot: bot, note: "veja", texts: ["https://x.example"], files: [])
    }

    func testSendGoesToTheBotsThread() async throws {
        let outcome = try await send(.sse(["event: delta\ndata: {\"text\":\"ok\"}\n\n"]))
        XCTAssertEqual(outcome, .sent)
        XCTAssertEqual(StubProtocol.requests.map { $0.url?.path }, ["/api/chat/stream"])
    }

    func testSendDuringATurnIsQueued() async throws {
        let outcome = try await send(.sse(["event: queued\ndata: {\"qid\":\"q1\",\"session_id\":\"s1\"}\n\n"]))
        XCTAssertEqual(outcome, .queued)
    }

    func testRefusedSendThrows() async {
        do {
            _ = try await send(.json("{}", status: 409))
            XCTFail("a busy bot must not look like success")
        } catch {
            XCTAssertTrue(error is ShareSender.Failure, "\(error)")
        }
    }
}
