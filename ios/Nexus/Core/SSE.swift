// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation

/// An already-parsed SSE frame.
struct SSEEvent: Equatable {
    /// `event:` field — nil in streams with only `data:` (browser view).
    var event: String?
    /// `data:` lines joined by "\n".
    var data: String
}

enum SSEError: Error {
    case badResponse(status: Int, body: String)
    case invalidUTF8
}

/// Incremental SSE parser: receives lines (without the terminator) and returns complete
/// events. Gateway/worker rules:
/// - lines starting with ":" are comments (`: ping` every ~15 s) and
///   NEVER become data — treating them as data broke the chat turn;
/// - `data: KEEPALIVE` is ignored;
/// - "bare" JSON lines (without `data:`; overflow/limit paths) become an unnamed
///   event, as the web client does;
/// - any other unknown line is discarded without error.
final class SSEParser {
    private var dataLines: [String] = []
    private var eventName: String?

    func feed(_ rawLine: String) -> SSEEvent? {
        var line = rawLine
        if line.hasSuffix("\r") { line.removeLast() }

        if line.isEmpty {
            // Frame boundary.
            defer { dataLines = []; eventName = nil }
            return makeEvent()
        }
        if line.hasPrefix(":") { return nil } // comment / keepalive
        if line.hasPrefix("event:") {
            eventName = String(line.dropFirst(6)).trimmingCharacters(in: .whitespaces)
        } else if line.hasPrefix("data:") {
            var payload = String(line.dropFirst(5))
            if payload.hasPrefix(" ") { payload.removeFirst() }
            dataLines.append(payload)
        } else if line.hasPrefix("{"), dataLines.isEmpty, eventName == nil {
            return SSEEvent(event: nil, data: line)
        }
        // id:, retry: and junk: ignored.
        return nil
    }

    /// Flushes a partial frame (the server closed mid-frame).
    func flush() -> SSEEvent? {
        defer { dataLines = []; eventName = nil }
        return makeEvent()
    }

    private func makeEvent() -> SSEEvent? {
        guard !dataLines.isEmpty else { return nil }
        let data = dataLines.joined(separator: "\n")
        if data.trimmingCharacters(in: .whitespaces) == "KEEPALIVE" { return nil }
        return SSEEvent(event: eventName, data: data)
    }
}

/// Splits a byte stream into lines preserving the EMPTY ones (which delimit
/// frames). `URLSession.AsyncBytes.lines` drops empty lines, so
/// the app does the splitting itself.
struct SSELineSplitter {
    private var buffer: [UInt8] = []

    mutating func feed(_ byte: UInt8) -> String? {
        if byte == 0x0A {
            defer { buffer.removeAll(keepingCapacity: true) }
            return String(decoding: buffer, as: UTF8.self)
        }
        buffer.append(byte)
        return nil
    }

    /// Remainder without a trailing `\n`.
    mutating func finish() -> String? {
        guard !buffer.isEmpty else { return nil }
        defer { buffer.removeAll() }
        return String(decoding: buffer, as: UTF8.self)
    }
}

extension SSEParser {
    /// Feeds the parser raw bytes; returns the completed events.
    static func events<S: AsyncSequence>(from bytes: S) -> AsyncThrowingStream<SSEEvent, Error> where S.Element == UInt8 {
        AsyncThrowingStream { continuation in
            let task = Task {
                var splitter = SSELineSplitter()
                let parser = SSEParser()
                do {
                    for try await byte in bytes {
                        if Task.isCancelled { break }
                        if let line = splitter.feed(byte), let ev = parser.feed(line) {
                            continuation.yield(ev)
                        }
                    }
                    if let rest = splitter.finish(), let ev = parser.feed(rest) { continuation.yield(ev) }
                    if let ev = parser.flush() { continuation.yield(ev) }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }
}

extension URLSession {
    /// SSE event stream. Ends when the server closes the connection
    /// (normal for SSE) — the caller decides whether to reconnect. Status != 2xx becomes
    /// `SSEError.badResponse` (the 401 is handled by `NexusClient`).
    func sseEvents(for request: URLRequest) -> AsyncThrowingStream<SSEEvent, Error> {
        AsyncThrowingStream { continuation in
            let task = Task {
                let (bytes, response): (URLSession.AsyncBytes, URLResponse)
                do {
                    (bytes, response) = try await self.bytes(for: request)
                } catch {
                    continuation.finish(throwing: error)
                    return
                }
                if let http = response as? HTTPURLResponse, !(200...299).contains(http.statusCode) {
                    var body = Data()
                    do {
                        for try await b in bytes {
                            body.append(b)
                            if body.count >= 500 { break }
                        }
                    } catch {}
                    continuation.finish(throwing: SSEError.badResponse(
                        status: http.statusCode, body: String(decoding: body, as: UTF8.self)))
                    return
                }
                if let id = (response as? HTTPURLResponse)?.value(forHTTPHeaderField: "X-Session-Id") {
                    continuation.yield(SSEEvent(event: ChatStreamEvent.sessionHeaderEvent, data: id))
                }
                do {
                    for try await ev in SSEParser.events(from: bytes) {
                        if Task.isCancelled { break }
                        continuation.yield(ev)
                    }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }
}
