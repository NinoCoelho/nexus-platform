// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import XCTest
@testable import Nexus

final class TurnReducerTests: XCTestCase {
    /// Frames written by the server's own serializer (core/tests/test_ios_contract.py).
    private func fixture() throws -> [ChatStreamEvent] {
        let url = try XCTUnwrap(Bundle(for: Self.self).url(forResource: "turn-stream", withExtension: "sse"))
        let parser = SSEParser()
        return try String(contentsOf: url, encoding: .utf8).components(separatedBy: "\n")
            .compactMap { parser.feed($0) }
            .map { ChatStreamEvent.decode(event: $0.event, data: $0.data) }
    }

    private func user(_ text: String) -> ChatMessage {
        ChatMessage(seq: -1, role: "user", content: .text(text))
    }

    private func turns(_ s: ChatState) -> [Turn] {
        s.live.compactMap { if case .turn(let t) = $0 { return t } else { return nil } }
    }

    func testEveryServerFrameIsUnderstood() throws {
        let events = try fixture()
        XCTAssertEqual(events.count, 16)
        XCTAssertFalse(events.contains { if case .unknown = $0 { return true } else { return false } })
        XCTAssertTrue(events.contains(.delta("Olá ")))
        XCTAssertTrue(events.contains(.thinking("pensando")))
    }

    func testFixtureBuildsTwoChainedTurns() throws {
        var s = ChatState()
        TurnReducer.begin(&s, user: user("oi"))
        for event in try fixture() {
            TurnReducer.reduce(&s, event)
            if case .done = event { XCTAssertTrue(s.running, "done must not end the turn") }
        }
        XCTAssertFalse(s.running)
        XCTAssertTrue(s.queued.isEmpty)
        XCTAssertEqual(s.sessionID, "s1")
        XCTAssertEqual(s.error, "falhou")
        XCTAssertEqual(s.live.map(\.text), ["oi", "Olá ", "depois", "mundo"])
        let first = try XCTUnwrap(turns(s).first)
        XCTAssertEqual(first.bot?.name, "Ops")
        XCTAssertEqual(first.reasoning, "pensando")
        XCTAssertEqual(first.tools.map(\.name), ["vault_read"])
        XCTAssertEqual(first.tools.first?.state, .done)
        XCTAssertEqual(first.tools.first?.args, "{\"path\":\"a.md\"}")
        XCTAssertEqual(first.tools.first?.result, "ok")
    }

    func testReplayRebuildsInsteadOfAppending() throws {
        var s = ChatState()
        TurnReducer.begin(&s, user: user("oi"))
        let events = try fixture()
        for event in events.prefix(6) { TurnReducer.reduce(&s, event) }
        TurnReducer.resetForReplay(&s)
        XCTAssertEqual(s.live.map(\.text), ["oi"])
        for event in events { TurnReducer.reduce(&s, event) }
        XCTAssertEqual(s.live.map(\.text), ["oi", "Olá ", "depois", "mundo"])
        XCTAssertEqual(turns(s).first?.tools.count, 1)
    }

    func testTextAfterAToolStartsAParagraphAndProgressIsDeduplicated() {
        var s = ChatState()
        TurnReducer.reduce(&s, .delta("antes"))
        TurnReducer.reduce(&s, .tool(ToolEvent(name: "terminal", callId: "c", args: nil, result: nil)))
        TurnReducer.reduce(&s, .toolProgress(name: "terminal", seq: 1, text: "a"))
        TurnReducer.reduce(&s, .toolProgress(name: "terminal", seq: 1, text: "a"))
        XCTAssertEqual(s.liveTurn?.tools.first?.progress, "a")
        TurnReducer.reduce(&s, .tool(ToolEvent(name: "terminal", callId: "c", args: nil, result: "{\"ok\":false}")))
        XCTAssertEqual(s.liveTurn?.tools.first?.state, .failed)
        TurnReducer.reduce(&s, .delta("depois"))
        XCTAssertEqual(s.liveTurn?.text, "antes\n\ndepois")
    }

    func testHistoryGroupsOneBubblePerTurn() {
        let rows = [
            user("pergunta"),
            ChatMessage(seq: 1, role: "assistant", content: .text(""),
                        toolCalls: [ToolCallInfo(id: "a", name: "vault_read", arguments: "{}")]),
            ChatMessage(seq: 2, role: "tool", content: .text("conteúdo"), toolCallId: "a"),
            ChatMessage(seq: 3, role: "assistant", content: .text("resposta")),
        ]
        let items = History.items(rows)
        XCTAssertEqual(items.count, 2)
        guard case .turn(let t) = items[1] else { return XCTFail("no turn") }
        XCTAssertEqual(t.text, "resposta")
        XCTAssertEqual(t.seq, 3)
        XCTAssertEqual(t.tools.first?.result, "conteúdo")
    }

    func testMergeCutsWhatTheHistoryAlreadyHas() {
        let history: [TranscriptItem] = [
            .user(id: "u0", message: user("oi")), .turn(Turn(id: "t1", text: "primeira")),
            .user(id: "u2", message: user("depois")),
        ]
        let live: [TranscriptItem] = [
            .turn(Turn(id: "live-1", text: "primeira")),
            .user(id: "live-2", message: user("depois")), .turn(Turn(id: "live-3", text: "segunda")),
        ]
        XCTAssertEqual(History.merge(history, live, mayOverlap: true).map(\.text),
                       ["oi", "primeira", "depois", "segunda"])
        XCTAssertEqual(History.merge(history, [live[1]], mayOverlap: true).map(\.text),
                       ["oi", "primeira", "depois"])
        XCTAssertEqual(History.merge(history, live, mayOverlap: false).count, 6)
    }
}
