// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation

/// Sends what the share sheet collected into a bot's conversation. A bot has one
/// thread, so that is where it goes; the turn keeps running on the server after
/// the extension closes.
enum ShareSender {
    enum Outcome: Equatable { case sent, queued }

    struct Failure: LocalizedError, Equatable {
        var message: String
        var errorDescription: String? { message }
    }

    private actor Accepted {
        var value = false
        func set() { value = true }
    }

    static func send(client: NexusClient, bot: Bot, note: String, texts: [String],
                     files: [StagedAttachment], patience: Duration = .seconds(8)) async throws -> Outcome {
        let message = ([note] + texts)
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
            .joined(separator: "\n\n")
        guard !message.isEmpty || !files.isEmpty else { throw Failure(message: L10n.tr("Nada para enviar.")) }
        var uploaded: [ChatAttachment] = []
        for file in files {
            let path = try await client.uploadFile(data: file.data, filename: file.name, mimeType: file.mimeType)
            uploaded.append(ChatAttachment(vaultPath: path, mimeType: file.mimeType))
        }
        let sessionID = bot.sessionId.flatMap { $0.isEmpty ? nil : $0 }
        let stream = client.chatStream(sessionId: sessionID, message: message,
                                       attachments: uploaded.isEmpty ? nil : uploaded, projectId: bot.id)
        return try await firstAnswer(of: stream, patience: patience)
    }

    /// Waits for the server to take the turn, not for the reply. The first event
    /// proves it started; a slow model is covered by the accepted-session header.
    private static func firstAnswer(of stream: AsyncThrowingStream<ChatStreamEvent, Error>,
                                    patience: Duration) async throws -> Outcome {
        let accepted = Accepted()
        return try await withThrowingTaskGroup(of: Outcome.self) { group in
            group.addTask {
                do {
                    for try await event in stream {
                        switch event {
                        case .session: await accepted.set()
                        case .queued: return .queued
                        case .error(let error):
                            throw Failure(message: error.detail ?? L10n.tr("O servidor recusou a mensagem."))
                        default: return .sent
                        }
                    }
                } catch SSEError.badResponse(let status, _) where status == 409 {
                    throw Failure(message: L10n.tr("Este bot está ocupado. Tente novamente quando o turno terminar."))
                }
                if await accepted.value { return .sent }
                throw Failure(message: L10n.tr("O servidor não respondeu."))
            }
            group.addTask {
                for _ in 0..<4 {
                    try await Task.sleep(for: patience)
                    if await accepted.value { return .sent }
                }
                throw Failure(message: L10n.tr("O servidor não respondeu."))
            }
            defer { group.cancelAll() }
            guard let outcome = try await group.next() else { throw CancellationError() }
            return outcome
        }
    }
}
