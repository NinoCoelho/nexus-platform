// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import AVFoundation
import XCTest
@testable import Nexus

private final class FakeAudio: MeetingAudioSource {
    var onPCM: ((Data) -> Void)?
    var stopped = false
    func requestPermission() async -> Bool { true }
    func start(onPCM: @escaping (Data) -> Void, onPaused: @escaping (Bool) -> Void) throws { self.onPCM = onPCM }
    func resume() {}
    func stop() { stopped = true; onPCM = nil }
}

private final class FakeSocket: MeetingSocket {
    var texts: [String] = []
    var audio: [Data] = []
    var closeCode = 0
    private let (stream, feed) = AsyncThrowingStream.makeStream(of: String.self)
    private lazy var iterator = stream.makeAsyncIterator()
    func server(_ json: String) { feed.yield(json) }
    func drop(_ code: Int) { closeCode = code; feed.finish(throwing: URLError(.networkConnectionLost)) }
    func send(audio: Data) { self.audio.append(audio) }
    func send(text: String) { texts.append(text) }
    func receive() async throws -> String {
        guard let next = try await iterator.next() else { throw URLError(.cancelled) }
        return next
    }
    func close() { feed.finish() }
}

@MainActor
final class MeetingTests: XCTestCase {
    private func wait(_ condition: () -> Bool) async {
        for _ in 0..<200 where !condition() { try? await Task.sleep(for: .milliseconds(10)) }
        XCTAssertTrue(condition())
    }

    private func started() async -> (MeetingSession, FakeAudio, FakeSocket) {
        let audio = FakeAudio(), socket = FakeSocket()
        let session = MeetingSession(audio: audio)
        await session.start(title: " Weekly ", language: "auto") { socket }
        return (session, audio, socket)
    }

    func testFramesCarryTheMicChannelAndStayUnderTheRelayLimit() {
        let frames = MeetingWire.frames(Data(repeating: 7, count: MeetingWire.maxPCMBytes + 2))
        XCTAssertEqual(frames.map(\.count), [MeetingWire.maxPCMBytes + 1, 3])
        XCTAssertEqual(frames.map(\.first), [0, 0])
    }

    func testEncoderResamplesToPCM16At16k() throws {
        let format = try XCTUnwrap(AVAudioFormat(standardFormatWithSampleRate: 48_000, channels: 1))
        let encoder = try XCTUnwrap(PCMEncoder(from: format))
        var bytes = 0
        for _ in 0..<10 {
            let buffer = try XCTUnwrap(AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 4_800))
            buffer.frameLength = 4_800
            bytes += encoder.encode(buffer).count
        }
        XCTAssertEqual(Double(bytes), 32_000, accuracy: 1_000)  // 1 s of 16 kHz PCM16
    }

    func testWholeMeeting() async {
        let (session, audio, socket) = await started()
        XCTAssertTrue(socket.texts[0].contains("\"type\":\"start\""))
        XCTAssertTrue(socket.texts[0].contains("\"title\":\"Weekly\""))
        XCTAssertNil(audio.onPCM, "no audio before ready")
        socket.server(#"{"type":"ready","meeting_id":"m1","folder":"meetings/m1"}"#)
        await wait { session.phase == .live }
        XCTAssertTrue(socket.texts.last!.contains("insights"))
        audio.onPCM?(Data([1, 2]))
        XCTAssertEqual(socket.audio, [Data([0, 1, 2])])
        socket.server(#"{"type":"transcript","speaker":"Eu","text":"oi","at":1.5}"#)
        socket.server(#"{"type":"insights","items":[{"kind":"risk","title":"A","body":"b"}]}"#)
        await wait { session.lines.count == 1 && session.cards.count == 1 }
        session.stop()
        XCTAssertTrue(audio.stopped)
        XCTAssertEqual(session.phase, .finishing)
        XCTAssertTrue(socket.texts.last!.contains("stop"))
        socket.server(#"{"type":"report_pending"}"#)
        socket.server(#"{"type":"report","path":"meetings/m1/note.md"}"#)
        socket.server(#"{"type":"end","meeting_id":"m1","lines":3}"#)
        await wait { session.phase == .done }
        XCTAssertTrue(session.reportReady)
        XCTAssertNil(session.message)
    }

    func testRefusalAndDrop() async {
        let (refused, _, first) = await started()
        first.drop(4429)
        await wait { refused.phase == .idle }
        XCTAssertEqual(refused.message, MeetingSession.refusal(4429))

        let (dropped, audio, socket) = await started()
        socket.server(#"{"type":"ready","meeting_id":"m2"}"#)
        await wait { dropped.phase == .live }
        socket.drop(1006)
        await wait { dropped.phase == .done }
        XCTAssertTrue(audio.stopped)
        XCTAssertNotNil(dropped.message)
    }

    func testVoicePermissionFromConfig() throws {
        func decode(_ json: String) throws -> HostConfig { try JSONDecoder().decode(HostConfig.self, from: Data(json.utf8)) }
        XCTAssertFalse(try decode(#"{"host":{"features":{"can_voice":false}}}"#).allows("can_voice"))
        XCTAssertTrue(try decode(#"{}"#).allows("can_voice"))
    }
}
