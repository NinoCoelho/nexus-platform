// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation
import Observation

protocol MeetingAudioSource: AnyObject {
    func requestPermission() async -> Bool
    /// `onPCM` runs on the audio thread; `onPaused` on the main thread.
    func start(onPCM: @escaping (Data) -> Void, onPaused: @escaping (Bool) -> Void) throws
    func resume()
    func stop()
}

/// The meeting being recorded. Owned by `RootView`, so closing the meeting sheet keeps it going.
@MainActor
@Observable
final class MeetingSession {
    enum Phase: Equatable { case idle, connecting, live, finishing, done }

    private(set) var phase = Phase.idle
    private(set) var lines: [MeetingLine] = []
    /// Newest first.
    private(set) var cards: [MeetingCard] = []
    private(set) var topic = ""
    private(set) var paused = false
    private(set) var startedAt: Date?
    private(set) var meetingID: String?
    private(set) var writingReport = false
    private(set) var reportReady = false
    /// Error or notice for the user.
    private(set) var message: String?
    private(set) var permissionDenied = false
    /// The meetings sheet is on screen.
    var presented = false

    var isRecording: Bool { phase == .connecting || phase == .live }
    var isBusy: Bool { isRecording || phase == .finishing }

    @ObservationIgnored private let audio: MeetingAudioSource
    @ObservationIgnored private var socket: MeetingSocket?
    @ObservationIgnored private var reader: Task<Void, Never>?
    @ObservationIgnored private var watchdog: Task<Void, Never>?
    @ObservationIgnored private let readyTimeout: Duration
    /// The server gives up on the report at 930 s.
    @ObservationIgnored private let reportTimeout: Duration

    init(audio: MeetingAudioSource = MeetingRecorder(), readyTimeout: Duration = .seconds(60), reportTimeout: Duration = .seconds(1_000)) {
        self.audio = audio
        self.readyTimeout = readyTimeout
        self.reportTimeout = reportTimeout
    }

    func start(client: NexusClient, title: String, language: String) async {
        await start(title: title, language: language) {
            // Any REST call renews an expired JWT; the socket itself cannot retry a 401.
            _ = try await client.hostConfig()
            return WebSocketMeetingSocket(request: client.request("meeting/ws"))
        }
    }

    func start(title: String, language: String, connect: () async throws -> MeetingSocket) async {
        guard !isBusy else { return }
        reset()
        phase = .connecting
        guard await audio.requestPermission() else {
            permissionDenied = true
            return fail(L10n.tr("Permita o acesso ao microfone nos Ajustes do iPhone."))
        }
        do {
            let socket = try await connect()
            guard phase == .connecting else { return socket.close() }  // cancelled meanwhile
            self.socket = socket
            socket.send(text: MeetingWire.json([
                "type": "start", "sample_rate": MeetingWire.sampleRate,
                "title": String(title.trimmingCharacters(in: .whitespacesAndNewlines).prefix(120)),
                "language": language,
            ]))
            read(socket)
            expire(after: readyTimeout) { $0.fail(L10n.tr("O servidor não respondeu.")) }
        } catch {
            fail(error.localizedDescription)
        }
    }

    /// Ends the recording and waits for the report on the same socket.
    func stop() {
        if phase == .connecting { return reset() }
        guard phase == .live else { return }
        audio.stop()
        paused = false
        phase = .finishing
        socket?.send(text: MeetingWire.json(["type": "stop"]))
        expire(after: reportTimeout) { $0.finish(L10n.tr("O relatório continua sendo gerado no servidor. Veja a lista de reuniões mais tarde.")) }
    }

    /// Back to the foreground: take the microphone again if an interruption did not give it back.
    func resumeIfNeeded() {
        if phase == .live { audio.resume() }
    }

    /// Server switch, sign-out or "new meeting": ends whatever is running and clears the screen.
    func reset() {
        if phase == .live { socket?.send(text: MeetingWire.json(["type": "stop"])) }
        close()
        phase = .idle
        lines = []; cards = []; topic = ""; paused = false; startedAt = nil
        meetingID = nil; writingReport = false; reportReady = false; message = nil; permissionDenied = false
    }

    // MARK: Events

    private func read(_ socket: MeetingSocket) {
        reader = Task { [weak self] in
            do {
                while !Task.isCancelled {
                    let text = try await socket.receive()
                    guard let self, self.socket === socket else { return }
                    self.handle(text)
                }
            } catch {
                guard let self, self.socket === socket else { return }
                self.disconnected(code: socket.closeCode)
            }
        }
    }

    func handle(_ text: String) {
        guard let ev = try? JSONDecoder().decode(MeetingEvent.self, from: Data(text.utf8)) else { return }
        switch ev.type {
        case "ready": ready(ev.meetingID)
        case "transcript":
            lines.append(MeetingLine(id: lines.count, speaker: ev.speaker ?? "", text: ev.text ?? "", at: ev.at ?? 0))
        case "topic": topic = ev.topic ?? ""
        case "insights":
            let new = (ev.items ?? []).compactMap { c in
                c.title.map { MeetingCard(kind: c.kind ?? "suggestion", title: $0, body: c.body ?? "") }
            }
            cards = new + cards.filter { old in !new.contains { $0.id == old.id } }
        case "report_pending": writingReport = true
        case "report": writingReport = false; reportReady = true
        case "report_error":
            writingReport = false
            message = L10n.tr("Não foi possível gerar o relatório. A transcrição foi salva.")
        case "error":
            switch ev.text {
            case "stt": message = L10n.tr("Um trecho não pôde ser transcrito.")
            case "transcript_unavailable": message = L10n.tr("Não foi possível criar a transcrição no cofre.")
            case "worker unavailable": message = L10n.tr("Seu assistente está indisponível. Tente de novo.")
            default: message = ev.text
            }
        case "end":
            meetingID = ev.meetingID ?? meetingID
            finish(message ?? (reportReady ? nil : L10n.tr("Reunião curta demais para um relatório. A transcrição foi salva.")))
        default: break
        }
    }

    private func ready(_ id: String?) {
        guard phase == .connecting, let socket else { return }
        watchdog?.cancel()
        meetingID = id
        do {
            try audio.start(
                onPCM: { [weak socket] pcm in MeetingWire.frames(pcm).forEach { socket?.send(audio: $0) } },
                onPaused: { [weak self] value in MainActor.assumeIsolated { self?.paused = value } }
            )
        } catch {
            return fail(L10n.tr("O microfone não está disponível agora."))
        }
        phase = .live
        startedAt = Date()
        // Insight cards are off until asked for.
        socket.send(text: MeetingWire.json(["type": "insights", "enabled": true]))
    }

    /// The protocol has no resume: a dropped socket ends the meeting (the server files what it got).
    private func disconnected(code: Int) {
        switch phase {
        case .connecting: fail(message ?? Self.refusal(code))
        case .live: finish(L10n.tr("A conexão caiu e a gravação parou. O que foi captado está salvo nas reuniões."))
        case .finishing: finish(L10n.tr("O relatório continua sendo gerado no servidor. Veja a lista de reuniões mais tarde."))
        case .idle, .done: break
        }
    }

    static func refusal(_ code: Int) -> String {
        switch code {
        case 4401: return L10n.tr("O servidor recusou o acesso. Verifique se o app iOS está liberado para o seu grupo.")
        case 4403: return L10n.tr("Reuniões não estão habilitadas para o seu grupo (permissão can_voice). Peça ao administrador.")
        case 4429: return L10n.tr("Já existe uma reunião sendo gravada na sua conta.")
        case 1013: return L10n.tr("Seu assistente está indisponível. Tente de novo.")
        default: return L10n.tr("Não foi possível iniciar a reunião.")
        }
    }

    private func expire(after: Duration, _ action: @escaping (MeetingSession) -> Void) {
        watchdog?.cancel()
        watchdog = Task { [weak self] in
            try? await Task.sleep(for: after)
            if !Task.isCancelled, let self { action(self) }
        }
    }

    private func close() {
        audio.stop()
        watchdog?.cancel()
        reader?.cancel()
        socket?.close()
        watchdog = nil; reader = nil; socket = nil
    }

    private func fail(_ text: String) {
        close()
        phase = .idle
        message = text
    }

    private func finish(_ text: String?) {
        close()
        phase = .done
        paused = false
        writingReport = false
        message = text
    }
}
