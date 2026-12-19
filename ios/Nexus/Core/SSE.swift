// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation

/// Um frame SSE já interpretado.
struct SSEEvent: Equatable {
    /// Campo `event:` — nil em streams só com `data:` (visão do navegador).
    var event: String?
    /// Linhas `data:` unidas por "\n".
    var data: String
}

enum SSEError: Error {
    case badResponse(status: Int, body: String)
    case invalidUTF8
}

/// Parser SSE incremental: recebe linhas (sem o terminador) e devolve eventos
/// completos. Regras do gateway/worker:
/// - linhas que começam com ":" são comentários (`: ping` a cada ~15 s) e
///   NUNCA viram dado — tratá-las como dado quebrava o turno de chat;
/// - `data: KEEPALIVE` é ignorado;
/// - linhas JSON "nuas" (sem `data:`; caminhos de overflow/limite) viram evento
///   sem nome, como o cliente web faz;
/// - qualquer outra linha desconhecida é descartada sem erro.
final class SSEParser {
    private var dataLines: [String] = []
    private var eventName: String?

    func feed(_ rawLine: String) -> SSEEvent? {
        var line = rawLine
        if line.hasSuffix("\r") { line.removeLast() }

        if line.isEmpty {
            // Fronteira de frame.
            defer { dataLines = []; eventName = nil }
            return makeEvent()
        }
        if line.hasPrefix(":") { return nil } // comentário / keepalive
        if line.hasPrefix("event:") {
            eventName = String(line.dropFirst(6)).trimmingCharacters(in: .whitespaces)
        } else if line.hasPrefix("data:") {
            var payload = String(line.dropFirst(5))
            if payload.hasPrefix(" ") { payload.removeFirst() }
            dataLines.append(payload)
        } else if line.hasPrefix("{"), dataLines.isEmpty, eventName == nil {
            return SSEEvent(event: nil, data: line)
        }
        // id:, retry: e lixo: ignorados.
        return nil
    }

    /// Descarrega um frame parcial (o servidor fechou no meio de um frame).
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

/// Divide um fluxo de bytes em linhas preservando as VAZIAS (que delimitam
/// frames). `URLSession.AsyncBytes.lines` descarta linhas vazias, por isso
/// o app faz a divisão por conta própria.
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

    /// Resto sem `\n` final.
    mutating func finish() -> String? {
        guard !buffer.isEmpty else { return nil }
        defer { buffer.removeAll() }
        return String(decoding: buffer, as: UTF8.self)
    }
}

extension SSEParser {
    /// Alimenta o parser com bytes crus; devolve os eventos completados.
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
    /// Stream de eventos SSE. Termina quando o servidor fecha a conexão
    /// (normal em SSE) — quem chama decide se reconecta. Status != 2xx vira
    /// `SSEError.badResponse` (o 401 é tratado pelo `NexusClient`).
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
