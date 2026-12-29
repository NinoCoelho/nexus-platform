// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation
import Observation

struct TurnOptions: Equatable {
    var model: String?
    var mode: String = "auto"
    var reasoning: String?
}

/// A message that could not be sent, to put back in the composer.
struct RestoredDraft: Equatable {
    var id = UUID()
    var text: String
    var staged: [StagedAttachment] = []

    static func == (a: RestoredDraft, b: RestoredDraft) -> Bool { a.id == b.id }
}

/// One chat. Owns its transcript and its streams, independent of any view:
/// the server runs turns detached, so this only has to keep watching them.
@MainActor
@Observable
final class ChatSessionModel {
    let serverID: UUID
    var projectID: String?
    var sessionID: String? { state.sessionID }

    private(set) var state = ChatState()
    private(set) var history: [TranscriptItem] = []
    private(set) var title = ""
    private(set) var pending: PendingRequest? {
        didSet { if pending != oldValue { store?.follow(self) } }
    }
    private(set) var loaded = false
    private(set) var hasOlder = false
    private(set) var uploading = false
    /// The message whose attachments are uploading: Stop gives it back.
    @ObservationIgnored private var unsent: SentMessage?
    /// Bytes of parts in the optimistic bubble, keyed by the part's vaultPath.
    private(set) var localData: [String: Data] = [:]
    private(set) var draft: RestoredDraft?
    /// Network and action errors; turn errors live in `state.error`.
    private var actionError: String?

    var items: [TranscriptItem] { History.merge(history, state.live, mayOverlap: mayOverlap) }
    var running: Bool { state.running }
    var error: String? { actionError ?? state.error }

    /// Test hook: reconnect pauses.
    @ObservationIgnored var backoffUnit: TimeInterval = 1

    @ObservationIgnored private weak var store: ChatStore?
    @ObservationIgnored private var rows: [ChatMessage] = []
    @ObservationIgnored private var mayOverlap = false
    /// Only the stream with this number may change the state.
    @ObservationIgnored private var run = 0
    @ObservationIgnored private var streamTask: Task<Void, Never>?
    @ObservationIgnored private var eventsTask: Task<Void, Never>?
    @ObservationIgnored private var eventsSession: String?
    @ObservationIgnored private var viewers = 0
    @ObservationIgnored private var streamHasFrames = false
    @ObservationIgnored private var answered: Set<String> = []

    init(serverID: UUID, sessionID: String?, projectID: String?, store: ChatStore) {
        self.serverID = serverID
        self.projectID = projectID
        self.store = store
        state.sessionID = sessionID
    }

    private var client: NexusClient? { store?.servers.context(serverID)?.client }
    var visible: Bool { viewers > 0 }

    // MARK: - Lifecycle

    /// A view shows the chat.
    func appear() {
        viewers += 1
        store?.seen(self)
        updateEventsChannel()
        Task { await load() }
    }

    /// The view went away. Streams of a running turn stay.
    func disappear() {
        viewers = max(0, viewers - 1)
        updateEventsChannel()
    }

    /// Foreground or network back: a socket can be dead without having failed yet.
    func resume() {
        eventsTask?.cancel()
        eventsTask = nil
        updateEventsChannel()
        if state.running {
            if sessionID != nil, streamHasFrames { follow(nil) }
        } else if visible {
            Task { await load() }
        }
    }

    func shutdown() {
        run += 1
        streamTask?.cancel()
        eventsTask?.cancel()
        eventsTask = nil
    }

    // MARK: - Loading

    func load() async {
        guard let sid = sessionID, let client else {
            loaded = true
            return
        }
        await reload()
        await recoverPending()
        if let snap = await client.contextSnapshot(sessionId: sid) { state.context = snap }
        if let info = try? await client.pausedTurn(sessionId: sid), info.paused == true {
            state.paused = PausedTurn(retryAt: Date().addingTimeInterval(info.remainingSeconds ?? 0),
                                      reason: info.errorDetail ?? "")
        }
        // A turn started elsewhere is not in the history until it ends.
        await attachIfRunning()
    }

    func reload() async {
        guard let sid = sessionID, let client else { return }
        do {
            let session = try await client.session(sid)
            guard sid == sessionID else { return }
            let first = session.messages.first?.seq ?? 0
            // Keep the older pages already loaded.
            let older = rows.filter { $0.seq < first }
            rows = older + session.messages
            if older.isEmpty { hasOlder = first > 0 }
            history = History.items(rows)
            title = session.title
            actionError = nil
            if state.running {
                mayOverlap = true
            } else {
                state.live = []
                state.turnStart = 0
                mayOverlap = false
                localData = [:]
            }
        } catch APIError.notFound {
            // A thread that has no messages yet.
        } catch {
            actionError = error.localizedDescription
        }
        loaded = true
    }

    func loadOlder() async {
        guard hasOlder, let sid = sessionID, let client, let first = rows.first?.seq else { return }
        guard let page = try? await client.session(sid, beforeSeq: first), sid == sessionID,
              rows.first?.seq == first else { return }
        rows = page.messages + rows
        hasOlder = (page.messages.first?.seq ?? 0) > 0 && !page.messages.isEmpty
        history = History.items(rows)
    }

    // MARK: - Sending

    func send(_ text: String, attachments staged: [StagedAttachment] = [], options: TurnOptions) {
        guard let client else { return }
        actionError = nil
        if state.running {
            // The server queues plain text only.
            guard staged.isEmpty else {
                actionError = L10n.tr("Aguarde o turno terminar para enviar anexos.")
                draft = RestoredDraft(text: text, staged: staged)
                return
            }
            enqueue(text, options: options, client: client)
            return
        }
        let content: MessageContent
        if staged.isEmpty {
            content = .text(text)
        } else {
            var parts = text.isEmpty ? [] : [ContentPart(kind: "text", vaultPath: nil, text: text)]
            parts += staged.map { ContentPart(kind: Staging.contentKind(mime: $0.mimeType), vaultPath: $0.name, text: nil) }
            content = .parts(parts)
            for s in staged { localData[s.name] = s.data }
        }
        TurnReducer.begin(&state, user: ChatMessage(seq: -1, role: "user", content: content))
        run += 1
        let token = run
        streamHasFrames = false
        publish()
        streamTask?.cancel()
        streamTask = Task {
            var uploaded: [ChatAttachment] = []
            if !staged.isEmpty {
                uploading = true
                unsent = SentMessage(text: text, staged: staged)
                // A newer send owns these once `run` has moved on.
                defer { if token == run { uploading = false; unsent = nil } }
                do {
                    for s in staged {
                        let path = try await client.uploadFile(data: s.data, filename: s.name, mimeType: s.mimeType)
                        uploaded.append(ChatAttachment(vaultPath: path, mimeType: s.mimeType))
                        renamePart(s.name, to: path, data: s.data)
                    }
                } catch {
                    guard token == run else { return }
                    abandonSend(text, staged: staged, error: error)
                    return
                }
            }
            guard token == run else { return }
            let stream = client.chatStream(
                sessionId: sessionID, message: text, attachments: uploaded.isEmpty ? nil : uploaded,
                projectId: projectID, model: options.model, mode: options.mode, reasoning: options.reasoning)
            await consume(stream.makeAsyncIterator(), run: token, sent: SentMessage(text: text, staged: staged))
        }
    }

    private func enqueue(_ text: String, options: TurnOptions, client: NexusClient) {
        let stream = client.chatStream(sessionId: sessionID, message: text, projectId: projectID,
                                       model: options.model, mode: options.mode, reasoning: options.reasoning)
        Task {
            var iterator = stream.makeAsyncIterator()
            do {
                while let event = try await iterator.next() {
                    switch event {
                    case .session:
                        continue
                    case .queued(let qid):
                        addQueued(qid: qid, text: text)
                        return
                    default:
                        // The turn had just ended: this request runs a new one.
                        TurnReducer.settle(&state)
                        TurnReducer.begin(&state, user: ChatMessage(seq: -1, role: "user", content: .text(text)))
                        run += 1
                        let token = run
                        streamTask?.cancel()
                        TurnReducer.reduce(&state, event)
                        publish()
                        streamTask = Task {
                            await consume(iterator, run: token, sent: SentMessage(text: text))
                        }
                        return
                    }
                }
            } catch {
                actionError = error.localizedDescription
                draft = RestoredDraft(text: text)
            }
        }
    }

    private func addQueued(qid: String, text: String) {
        guard !state.injected.contains(qid), !state.queued.contains(where: { $0.id == qid }) else { return }
        state.queued.append(QueuedMessage(id: qid, text: text))
    }

    private func renamePart(_ name: String, to path: String, data: Data) {
        localData[path] = data
        localData[name] = nil
        guard case .user(let id, var message)? = state.live.last,
              case .parts(var parts) = message.content,
              let i = parts.firstIndex(where: { $0.vaultPath == name }) else { return }
        parts[i].vaultPath = path
        message.content = .parts(parts)
        state.live[state.live.count - 1] = .user(id: id, message: message)
    }

    private func abandonSend(_ text: String, staged: [StagedAttachment], error: Error?) {
        state.live = Array(state.live.prefix(state.turnStart))
        state.running = false
        state.status = nil
        localData = [:]
        if let error { actionError = error.localizedDescription }
        draft = RestoredDraft(text: text, staged: staged)
        publish()
    }

    // MARK: - Following a turn

    private struct SentMessage {
        var text: String
        var staged: [StagedAttachment] = []
    }

    /// Replaces the current stream. nil = reattach to the running turn.
    private func follow(_ iterator: AsyncThrowingStream<ChatStreamEvent, Error>.Iterator?) {
        run += 1
        let token = run
        streamTask?.cancel()
        streamTask = Task { await consume(iterator, run: token, sent: nil) }
    }

    /// Reads until the turn settles, reattaching with replay whenever the
    /// stream drops while the server still says the turn is running.
    private func consume(
        _ first: AsyncThrowingStream<ChatStreamEvent, Error>.Iterator?,
        run token: Int, sent: SentMessage?
    ) async {
        var iterator = first
        // A reattached stream replays the turn: rebuild, never append.
        var replay = false
        var attempt = 0
        var lost: Error?
        var posted = sent
        while token == run {
            if iterator != nil {
                do {
                    while let event = try await iterator!.next() {
                        guard token == run else { return }
                        if case .session = event {} else {
                            if replay {
                                TurnReducer.resetForReplay(&state)
                                mayOverlap = true
                                replay = false
                            }
                            streamHasFrames = true
                            attempt = 0
                        }
                        if case .queued(let qid) = event, let message = posted {
                            // Another surface had a turn running: ours waits in its queue.
                            state.live = Array(state.live.prefix(state.turnStart))
                            addQueued(qid: qid, text: message.text)
                            posted = nil
                            break
                        }
                        TurnReducer.reduce(&state, event)
                        if case .session = event { publish() }
                        if case .tool = event { store?.follow(self) }
                        if case .turnSettled = event { break }
                    }
                } catch {
                    if let message = posted, !streamHasFrames, isRefusal(error) {
                        guard token == run else { return }
                        abandonSend(message.text, staged: message.staged, error: error)
                        return
                    }
                    if isRefusal(error) { lost = error; break }
                    lost = error
                }
                iterator = nil
            }
            guard token == run, !Task.isCancelled else { return }
            guard state.running, let sid = sessionID, let client else { break }
            if attempt > 0 {
                let pause = min(pow(2, Double(attempt - 1)), 15) * backoffUnit
                try? await Task.sleep(for: .seconds(pause))
                guard token == run, !Task.isCancelled else { return }
                state.status = .reconnecting(attempt: attempt, maxAttempts: 0)
            }
            attempt += 1
            do {
                let active = try await client.activeTurn(sessionId: sid)
                guard token == run else { return }
                if !active { break }
                iterator = client.turnStream(sessionId: sid).makeAsyncIterator()
                replay = true
                lost = nil
            } catch APIError.unauthorized {
                break
            } catch APIError.notFound {
                break
            } catch {
                lost = error  // offline: keep what is on screen and try again
            }
        }
        guard token == run else { return }
        let neverArrived = posted != nil && !streamHasFrames && lost != nil
        TurnReducer.settle(&state)
        publish()
        await reload()
        if neverArrived, let message = posted, token == run,
           history.last(where: \.isUser)?.text != message.text {
            actionError = lost?.localizedDescription
            draft = RestoredDraft(text: message.text, staged: message.staged)
        }
    }

    private func isRefusal(_ error: Error) -> Bool {
        if let e = error as? APIError { return e == .unauthorized }
        if case SSEError.badResponse(let status, _) = error { return (400..<500).contains(status) }
        return false
    }

    private func attachIfRunning() async {
        guard !state.running, let sid = sessionID, let client,
              (try? await client.activeTurn(sessionId: sid)) == true,
              !state.running, sid == sessionID else { return }
        attach()
    }

    private func attach() {
        guard !state.running, let sid = sessionID, let client else { return }
        state.turnStart = state.live.count
        state.running = true
        state.status = .waiting
        state.error = nil
        mayOverlap = true
        streamHasFrames = false
        publish()
        follow(client.turnStream(sessionId: sid).makeAsyncIterator())
    }

    /// Asks the server to stop and keeps reading: it sends the closing events.
    func stop() {
        guard state.running else { return }
        if uploading, let message = unsent {
            // Nothing reached the server: the message goes back to the composer.
            run += 1
            streamTask?.cancel()
            uploading = false
            unsent = nil
            abandonSend(message.text, staged: message.staged, error: nil)
            return
        }
        guard let sid = sessionID, let client else {
            // Nothing to address on the server yet.
            run += 1
            streamTask?.cancel()
            TurnReducer.settle(&state)
            publish()
            return
        }
        let token = run
        Task {
            do { try await client.cancelTurn(sessionId: sid) }
            catch { actionError = error.localizedDescription; return }
            try? await Task.sleep(for: .seconds(8 * backoffUnit))
            guard token == run, state.running else { return }
            follow(nil)
        }
    }

    func removeQueued(_ qid: String) {
        state.queued.removeAll { $0.id == qid }
        guard let sid = sessionID, let client else { return }
        Task { try? await client.removeQueued(sessionId: sid, qid: qid) }
    }

    // MARK: - Session events channel (approvals, queue, live tool output)

    private func updateEventsChannel() {
        let wanted = (visible || state.running) ? sessionID : nil
        if wanted == eventsSession, (eventsTask != nil) == (wanted != nil) { return }
        eventsTask?.cancel()
        eventsTask = nil
        eventsSession = wanted
        guard let sid = wanted, let client else { return }
        eventsTask = Task { [weak self] in
            var reconnected = false
            while !Task.isCancelled {
                let stream = client.sessionEvents(sessionId: sid)
                if reconnected {
                    await self?.recoverPending()
                    await self?.attachIfRunning()
                }
                do {
                    for try await event in stream {
                        if Task.isCancelled { break }
                        await self?.handleSession(event)
                    }
                } catch {
                    // Transient: retry.
                }
                reconnected = true
                let unit = await self?.backoffUnit ?? 1
                try? await Task.sleep(for: .seconds(3 * unit))
            }
        }
    }

    func handleSession(_ sse: SSEEvent) async {
        switch sse.event ?? "" {
        case "user_request", "user_request_auto":
            await recoverPending()
        case "user_request_cancelled", "user_request_answered":
            let data = try? JSONDecoder().decode(JSONValue.self, from: Data(sse.data.utf8))
            let id = data?["request_id"]?.stringValue
            if id == nil || id == pending?.requestId { pending = nil }
            if let sid = sessionID { store?.needsInput(false, server: serverID, session: sid) }
        case "turn_started":
            attach()
        case "turn_settled":
            if !state.running { await reload() }
        case "turn_rolled_back":
            await reload()
        default:
            let event = ChatStreamEvent.decode(event: sse.event, data: sse.data)
            switch event {
            case .userEnqueued, .queueRemoved, .context, .compacted:
                TurnReducer.reduce(&state, event)
            case .userInjected(let q):
                // The turn stream places the message; here only the chip goes.
                state.queued.removeAll { $0.id == q.qid }
            case .toolProgress, .retry, .subagent:
                if state.running { TurnReducer.reduce(&state, event) }
            default:
                break
            }
        }
    }

    // MARK: - Approvals

    func recoverPending() async {
        guard let sid = sessionID, let client else { return }
        var found: PendingRequest?
        if let all = try? await client.pendingNotifications() {
            found = all.first { $0.sessionId == sid }?.request
        }
        if found == nil { found = (try? await client.pendingRequest(sessionId: sid)) ?? nil }
        guard sid == sessionID else { return }
        if let found, !answered.contains(found.requestId) {
            pending = found
            store?.needsInput(true, server: serverID, session: sid)
        } else {
            pending = nil
        }
    }

    func respond(_ answer: String) async {
        guard let sid = sessionID, let client, let request = pending else { return }
        pending = nil
        do {
            try await client.respond(sessionId: sid, requestId: request.requestId, answer: answer)
            answered.insert(request.requestId)
            store?.needsInput(false, server: serverID, session: sid)
            // A parked request resumes as a new detached turn.
            try? await Task.sleep(for: .seconds(0.5 * backoffUnit))
            await attachIfRunning()
        } catch {
            pending = request
            actionError = error.localizedDescription
        }
    }

    func cancelPrompt() async {
        guard let sid = sessionID, let client, let request = pending else { return }
        pending = nil
        do {
            try await client.hitlCancel(sessionId: sid, requestId: request.requestId)
            answered.insert(request.requestId)
            store?.needsInput(false, server: serverID, session: sid)
        } catch {
            pending = request
            actionError = error.localizedDescription
        }
    }

    // MARK: - Actions

    func report(_ message: String?) {
        actionError = message
        if message == nil { state.error = nil }
    }

    func clearContext() async {
        guard let client, let sid = sessionID, !state.running else { return }
        do {
            let out = try await client.clearContext(id: sid)
            guard out.rotated else { return }
            state = ChatState(sessionID: out.sessionId)
            rows = []
            history = []
            pending = nil
            title = ""
            hasOlder = false
            loaded = false
            store?.rekey(self, from: sid)
            updateEventsChannel()
            await load()
        } catch {
            actionError = error.localizedDescription
        }
    }

    func undoLastTurn() async {
        guard let client, let sid = sessionID, !state.running else { return }
        do {
            let out = try await client.rollbackLastMessage(sessionId: sid)
            rows = []
            await reload()
            if let text = out.removedUserContent, !text.isEmpty { draft = RestoredDraft(text: text) }
        } catch {
            actionError = error.localizedDescription
        }
    }

    func setFeedback(seq: Int, value: String?) {
        update(seq: seq) { $0.feedback = value }
        guard let client, let sid = sessionID else { return }
        Task {
            do { try await client.setMessageFeedback(sessionId: sid, seq: seq, value: value) }
            catch { actionError = error.localizedDescription }
        }
    }

    func setPin(seq: Int, pinned: Bool) {
        update(seq: seq) { $0.pinned = pinned }
        guard let client, let sid = sessionID else { return }
        Task {
            do { try await client.setMessagePin(sessionId: sid, seq: seq, pinned: pinned) }
            catch { actionError = error.localizedDescription }
        }
    }

    private func update(seq: Int, _ change: (inout ChatMessage) -> Void) {
        guard let i = rows.firstIndex(where: { $0.seq == seq }) else { return }
        change(&rows[i])
        history = History.items(rows)
    }

    func approvePlan(_ path: String, resume: Bool, options: TurnOptions) async throws {
        guard let client else { return }
        try await client.planAction("approve", path: path)
        var execute = options
        execute.mode = "execute"
        send(resume ? L10n.tr("Retome o plano de onde parou.") : L10n.tr("Execute o plano."), options: execute)
    }

    func cancelPlan(_ path: String) async throws {
        try await client?.planAction("cancel", path: path)
        await reload()
    }

    /// Continues a turn the server paused on a rate limit.
    func resumePaused() async {
        guard let client, let sid = sessionID, !state.running else { return }
        do {
            let paused = try await client.resumePaused(sessionId: sid)
            state.paused = nil
            state.turnStart = state.live.count
            state.running = true
            state.status = .waiting
            streamHasFrames = false
            publish()
            follow(client.chatStream(
                sessionId: sid, message: paused.userMessage ?? "resume", projectId: projectID,
                model: paused.modelId, resume: paused.workingMessages).makeAsyncIterator())
        } catch {
            actionError = error.localizedDescription
        }
    }

    // MARK: -

    /// Tells the store and the events channel that the session or run state changed.
    private func publish() {
        updateEventsChannel()
        store?.changed(self)
    }
}
