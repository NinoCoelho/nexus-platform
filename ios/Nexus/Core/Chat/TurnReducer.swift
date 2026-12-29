// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation

/// Pure: stream event → chat state.
enum TurnReducer {
    static let progressMax = 64 * 1024

    /// A new turn sent from this device.
    static func begin(_ s: inout ChatState, user: ChatMessage) {
        s.serial += 1
        s.turnStart = s.live.count
        s.live.append(.user(id: "live-\(s.serial)", message: user))
        s.injected = []
        s.running = true
        s.status = .waiting
        s.error = nil
        s.paused = nil
    }

    /// Before consuming a replay: drop what it will rebuild, keep the message
    /// we sent (the replay does not carry it).
    static func resetForReplay(_ s: inout ChatState) {
        let start = min(s.turnStart, s.live.count)
        s.live = Array(s.live[..<start]) + s.live[start...].prefix { $0.isUser }
        s.injected = []
        s.running = true
        s.status = .waiting
        s.error = nil
    }

    /// The turn is over: `turn_settled`, or the server says nothing is running.
    static func settle(_ s: inout ChatState, now: Date = Date()) {
        for i in s.live.indices {
            guard case .turn(var t) = s.live[i] else { continue }
            finish(&t, now: now)
            s.live[i] = .turn(t)
        }
        s.live.removeAll { if case .turn(let t) = $0 { return t.isEmpty } else { return false } }
        s.running = false
        s.status = nil
    }

    static func reduce(_ s: inout ChatState, _ event: ChatStreamEvent, now: Date = Date()) {
        switch event {
        case .session(let id):
            s.sessionID = id
        case .delta(let text):
            guard !text.isEmpty else { return }
            withTurn(&s) { t in
                if t.gapBeforeText, !t.text.isEmpty, t.text.last?.isWhitespace != true,
                   text.first?.isWhitespace != true { t.text += "\n\n" }
                t.gapBeforeText = false
                t.text += text
            }
            s.status = .writing
        case .thinking(let text):
            withTurn(&s) { $0.reasoning += text }
            s.status = .thinking
        case .tool(let e):
            apply(e, to: &s, now: now)
        case .toolProgress(let name, let seq, let text):
            guard !text.isEmpty, s.liveTurn != nil else { return }
            withTurn(&s) { t in
                guard let i = t.tools.lastIndex(where: { $0.state == .running && (name == nil || $0.name == name) })
                else { return }
                if let seq {
                    guard seq > t.tools[i].progressSeq else { return }
                    t.tools[i].progressSeq = seq
                }
                let next = t.tools[i].progress + text
                t.tools[i].progress = next.utf8.count > progressMax ? String(next.suffix(progressMax)) : next
            }
        case .done(let done):
            // Not the end: a queued follow-up can chain. `turn_settled` ends it.
            if let sid = done.sessionId, !sid.isEmpty { s.sessionID = sid }
            let reply = done.reply ?? ""
            if !reply.isEmpty || done.plan != nil {
                withTurn(&s) { t in
                    if t.text.isEmpty { t.text = reply }
                    if let plan = done.plan { t.plan = plan }
                }
            }
            s.status = .waiting
        case .error(let e):
            guard e.reason != "cancelled", e.reason != "interrupted" else { return }
            let detail = (e.detail ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            s.error = detail.isEmpty ? L10n.tr("O turno falhou.") : detail
        case .limitReached:
            s.error = L10n.tr("O agente atingiu o limite de passos deste turno. Envie uma mensagem para continuar.")
        case .reconnecting(let attempt, let max, _):
            s.status = .reconnecting(attempt: attempt, maxAttempts: max)
        case .retry:
            s.status = .retrying
        case .paused(let until, let seconds, let reason):
            s.paused = PausedTurn(retryAt: until ?? now.addingTimeInterval(seconds), reason: reason)
        case .queued:
            break  // the sender adds the chip: the ack has no text
        case .userEnqueued(let q):
            guard let qid = q.qid, let text = q.text, !s.injected.contains(qid),
                  !s.queued.contains(where: { $0.id == qid }) else { return }
            s.queued.append(QueuedMessage(id: qid, text: text))
        case .userInjected(let q):
            inject(q, into: &s, now: now)
        case .queueRemoved(let qid):
            s.queued.removeAll { $0.id == qid }
        case .turnSettled:
            settle(&s, now: now)
        case .turnBot(let bot):
            if let bot { withTurn(&s) { $0.bot = bot } }
        case .routingHint(let tier, let domain):
            withTurn(&s) { $0.tier = tier; $0.domain = domain }
        case .compacted:
            s.compacted = true
        case .subagent(let e):
            apply(e, to: &s)
        case .context(let snap):
            s.context = snap
        case .unknown:
            break
        }
    }

    // MARK: -

    private static func withTurn(_ s: inout ChatState, _ body: (inout Turn) -> Void) {
        if var t = s.liveTurn, t.isLive {
            body(&t)
            s.live[s.live.count - 1] = .turn(t)
        } else {
            s.serial += 1
            var t = Turn(id: "live-\(s.serial)", isLive: true)
            body(&t)
            s.live.append(.turn(t))
        }
        s.running = true
    }

    private static func finish(_ t: inout Turn, now: Date) {
        t.isLive = false
        for i in t.tools.indices where t.tools[i].state == .running {
            t.tools[i].state = .done
            t.tools[i].endedAt = now
        }
        for i in t.subagents.indices { t.subagents[i].done = true }
    }

    private static func apply(_ e: ToolEvent, to s: inout ChatState, now: Date) {
        withTurn(&s) { t in
            t.gapBeforeText = true
            guard let result = e.result else {
                t.tools.append(ToolCall(id: e.callId ?? "tool-\(t.tools.count)", name: e.name,
                                        args: e.args, startedAt: now))
                return
            }
            let i = t.tools.lastIndex { c in
                e.callId.map { c.id == $0 } ?? (c.name == e.name && c.state == .running)
            }
            var call = i.map { t.tools[$0] }
                ?? ToolCall(id: e.callId ?? "tool-\(t.tools.count)", name: e.name, args: e.args)
            call.result = result
            call.state = ToolCall.looksFailed(result) ? .failed : .done
            call.endedAt = now
            if let i { t.tools[i] = call } else { t.tools.append(call) }
            if e.name == "plan", let plan = PlanResult.parse(result) { t.plan = plan }
        }
        s.status = e.result == nil ? .tool(e.name) : .thinking
    }

    private static func apply(_ e: SubagentEvent, to s: inout ChatState) {
        guard s.running else { return }
        withTurn(&s) { t in
            switch e {
            case .start(let id, let name, let index, let total):
                if !t.subagents.contains(where: { $0.id == id }) {
                    t.subagents.append(SubagentRun(id: id, name: name, index: index, total: total))
                }
            case .delta(let id, let text):
                if let i = t.subagents.firstIndex(where: { $0.id == id }) {
                    t.subagents[i].text = String((t.subagents[i].text + text).suffix(4000))
                }
            case .done(let id, let error):
                if let i = t.subagents.firstIndex(where: { $0.id == id }) {
                    t.subagents[i].done = true
                    t.subagents[i].error = error
                }
            }
        }
    }

    /// A queued message entered the turn: close the bubble, show the message.
    private static func inject(_ q: QueueEvent, into s: inout ChatState, now: Date) {
        if let qid = q.qid {
            s.queued.removeAll { $0.id == qid }
            guard s.injected.insert(qid).inserted else { return }
        }
        guard let text = q.text, !text.isEmpty else { return }
        if case .user(_, let m)? = s.live.last, m.content.displayText == text { return }
        if var t = s.liveTurn {
            finish(&t, now: now)
            s.live[s.live.count - 1] = .turn(t)
        }
        s.serial += 1
        s.live.append(.user(id: "live-\(s.serial)",
                            message: ChatMessage(seq: -1, role: "user", content: .text(text))))
        s.status = .waiting
    }
}
