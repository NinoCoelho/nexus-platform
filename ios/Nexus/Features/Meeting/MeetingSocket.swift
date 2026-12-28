// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation

/// The socket of one meeting (a protocol so tests can stand in for the gateway).
protocol MeetingSocket: AnyObject {
    /// Audio: dropped when the network is too far behind (live beats complete).
    func send(audio: Data)
    func send(text: String)
    func receive() async throws -> String
    var closeCode: Int { get }
    func close()
}

final class WebSocketMeetingSocket: MeetingSocket {
    private let session: URLSession
    private let task: URLSessionWebSocketTask
    private let lock = NSLock()
    private var pending = 0
    private var pinger: Task<Void, Never>?
    private static let maxPending = 300  // ~30 s of audio

    init(request: URLRequest) {
        let config = URLSessionConfiguration.default
        // The server is silent for minutes while it writes the report.
        config.timeoutIntervalForRequest = 1_000
        config.timeoutIntervalForResource = 7 * 3600
        session = URLSession(configuration: config)
        var req = request
        if let url = req.url, var parts = URLComponents(url: url, resolvingAgainstBaseURL: false) {
            parts.scheme = parts.scheme == "http" ? "ws" : "wss"
            req.url = parts.url
        }
        task = session.webSocketTask(with: req)
        task.maximumMessageSize = 4 * 1024 * 1024
        task.resume()
        pinger = Task { [task] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(20))
                task.sendPing { _ in }
            }
        }
    }

    func send(audio: Data) {
        lock.lock()
        let full = pending >= Self.maxPending
        if !full { pending += 1 }
        lock.unlock()
        guard !full else { return }
        task.send(.data(audio)) { [weak self] _ in
            guard let self else { return }
            self.lock.lock(); self.pending -= 1; self.lock.unlock()
        }
    }

    func send(text: String) { task.send(.string(text)) { _ in } }

    func receive() async throws -> String {
        while true {
            if case .string(let text) = try await task.receive() { return text }
        }
    }

    var closeCode: Int { task.closeCode.rawValue }

    func close() {
        pinger?.cancel()
        task.cancel(with: .normalClosure, reason: nil)
        session.finishTasksAndInvalidate()
    }
}
