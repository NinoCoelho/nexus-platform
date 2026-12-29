// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import XCTest
@testable import Nexus

final class SSETests: XCTestCase {
    private func parse(_ raw: String) -> [SSEEvent] {
        let p = SSEParser()
        var out: [SSEEvent] = []
        for line in raw.components(separatedBy: "\n") { if let e = p.feed(line) { out.append(e) } }
        if let e = p.flush() { out.append(e) }
        return out
    }

    func testPingCommentsAreIgnored() {
        let evs = parse(": ping\n\nevent: delta\ndata: \"oi\"\n\n: ping\n\n")
        XCTAssertEqual(evs, [SSEEvent(event: "delta", data: "\"oi\"")])
    }

    func testCommentInsideFrameDoesNotBecomeData() {
        let evs = parse("event: delta\n: ping\ndata: \"a\"\n\n")
        XCTAssertEqual(evs, [SSEEvent(event: "delta", data: "\"a\"")])
    }

    func testKeepaliveDataIsDropped() {
        XCTAssertTrue(parse("data: KEEPALIVE\n\n").isEmpty)
    }

    func testCRLFAndMultilineData() {
        let evs = parse("event: x\r\ndata: a\r\ndata: b\r\n\r\n")
        XCTAssertEqual(evs, [SSEEvent(event: "x", data: "a\nb")])
    }

    func testBareJSONGuardLine() {
        let evs = parse("{\"error\":\"context_overflow\"}\n\n")
        XCTAssertEqual(evs.first?.data, "{\"error\":\"context_overflow\"}")
        XCTAssertNil(evs.first?.event)
    }

    func testGarbageLinesAreSkipped() {
        let evs = parse("id: 7\nretry: 100\nlixo sem prefixo\n\nevent: done\ndata: {}\n\n")
        XCTAssertEqual(evs, [SSEEvent(event: "done", data: "{}")])
    }

    func testFlushEmitsTrailingPartialFrame() {
        XCTAssertEqual(parse("event: delta\ndata: \"fim\"").count, 1)
    }

    func testLineSplitterKeepsEmptyLines() {
        var s = SSELineSplitter()
        var lines: [String] = []
        for b in Array("a\n\nb\r\n".utf8) { if let l = s.feed(b) { lines.append(l) } }
        XCTAssertEqual(lines, ["a", "", "b\r"])
    }

    func testByteStreamEndToEndWithPingsAndInvalidFrames() async throws {
        let raw = ": ping\n\nevent: thinking\ndata: {\"text\":\"pensando\"}\n\n: ping\n\nevent: delta\ndata: {nao e json\n\nevent: delta\ndata: {\"text\":\"ola\"}\n\nevent: done\ndata: {\"session_id\":\"s1\",\"reply\":\"ola\"}\n\n"
        let bytes = AsyncStream<UInt8> { c in raw.utf8.forEach { c.yield($0) }; c.finish() }
        var events: [ChatStreamEvent] = []
        for try await ev in SSEParser.events(from: bytes) {
            events.append(ChatStreamEvent.decode(event: ev.event, data: ev.data))
        }
        XCTAssertEqual(events.count, 4)
        XCTAssertEqual(events[0], .thinking("pensando"))
        XCTAssertEqual(events[1], .delta(""))          // invalid frame doesn't drop the turn
        XCTAssertEqual(events[2], .delta("ola"))
        if case .done(let d) = events[3] { XCTAssertEqual(d.sessionId, "s1") } else { XCTFail("sem done") }
    }

    func testThinkingAndDeltaAreSeparateEvents() {
        XCTAssertEqual(ChatStreamEvent.decode(event: "thinking", data: "{\"text\":\"x\"}"), .thinking("x"))
        XCTAssertEqual(ChatStreamEvent.decode(event: "delta", data: "{\"text\":\"x\"}"), .delta("x"))
    }

    func testContextEvent() {
        let ev = ChatStreamEvent.decode(event: "context", data: "{\"estimated_context_tokens\":64000,\"context_window_tokens\":128000,\"pct\":50}")
        guard case .context(let snap) = ev else { return XCTFail("not a context event") }
        XCTAssertEqual(snap.used, 64000)
        XCTAssertEqual(snap.level, .ok)
        XCTAssertEqual(ContextSnapshot(used: 90, window: 100).level, .hot)
    }

    func testVaultLinks() {
        XCTAssertEqual(VaultLink.path(from: URL(string: "vault://Financeiro/Fechamento%20novembro.md")!), "Financeiro/Fechamento novembro.md")
        XCTAssertNil(VaultLink.path(from: URL(string: "https://x.com")!))
        let enc = VaultLink.encodingDestinations(in: "veja [nota](vault://Jurídico/Contrato A.md) ok")
        XCTAssertFalse(enc.contains("A.md)") && enc.contains("Contrato A"))
        let url = try! XCTUnwrap(URL(string: "vault://" + "J%C3%B3"))
        XCTAssertEqual(VaultLink.path(from: url), "Jó")
    }
}
