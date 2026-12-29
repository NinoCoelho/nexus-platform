// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation

/// In-process "fake server": intercepts URLSession requests and responds with whatever
/// the test programs. Supports streaming bodies (SSE) by sending the chunks in sequence.
final class StubProtocol: URLProtocol {
    struct Reply {
        var status = 200
        var headers: [String: String] = ["Content-Type": "application/json"]
        var chunks: [Data] = []
        /// Pause before each chunk, to keep a stream open during a test.
        var chunkDelay: TimeInterval = 0
        static func json(_ s: String, status: Int = 200) -> Reply { Reply(status: status, chunks: [Data(s.utf8)]) }
        static func sse(_ chunks: [String]) -> Reply {
            Reply(headers: ["Content-Type": "text/event-stream"], chunks: chunks.map { Data($0.utf8) })
        }
    }

    nonisolated(unsafe) static var handler: ((URLRequest) -> Reply)?
    nonisolated(unsafe) static var seen: [URLRequest] = []
    private static let lock = NSLock()

    static func reset(_ h: @escaping (URLRequest) -> Reply) {
        lock.lock(); handler = h; seen = []; lock.unlock()
    }

    static var requests: [URLRequest] { lock.lock(); defer { lock.unlock() }; return seen }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        Self.lock.lock(); Self.seen.append(request); let h = Self.handler; Self.lock.unlock()
        let reply = h?(request) ?? Reply(status: 500)
        let resp = HTTPURLResponse(url: request.url!, statusCode: reply.status, httpVersion: "HTTP/1.1", headerFields: reply.headers)!
        client?.urlProtocol(self, didReceive: resp, cacheStoragePolicy: .notAllowed)
        let deliver = { [self] in
            for c in reply.chunks {
                if reply.chunkDelay > 0 { Thread.sleep(forTimeInterval: reply.chunkDelay) }
                client?.urlProtocol(self, didLoad: c)
            }
            client?.urlProtocolDidFinishLoading(self)
        }
        if reply.chunkDelay > 0 { DispatchQueue.global().async(execute: deliver) } else { deliver() }
    }

    override func stopLoading() {}
}
