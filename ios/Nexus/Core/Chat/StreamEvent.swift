// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation

struct StreamDone: Equatable {
    var sessionId: String?
    var reply: String?
    var iterations: Int?
    var model: String?
    var plan: PlanResult?
}

struct StreamError: Equatable {
    var detail: String?
    var reason: String?
    var retryable: Bool?
}

struct QueueEvent: Codable, Equatable {
    var qid: String?
    var text: String?
    var sessionId: String?
    var origin: String?

    enum CodingKeys: String, CodingKey {
        case qid, text, origin
        case sessionId = "session_id"
    }
}

/// A `tool` frame. No result = the call started; with one = it ended.
struct ToolEvent: Equatable {
    var name: String
    var callId: String?
    var args: String?
    var result: String?
}

enum SubagentEvent: Equatable {
    case start(id: String, name: String, index: Int, total: Int)
    case delta(id: String, text: String)
    case done(id: String, error: String?)
}

/// One decoded SSE frame, from the turn stream or the session events channel.
/// Payloads are always objects (`delta` is `{"text": …}`, not a bare string).
enum ChatStreamEvent: Equatable {
    /// Not a server frame: the `X-Session-Id` header of POST /chat/stream.
    case session(String)
    case delta(String)
    case thinking(String)
    case tool(ToolEvent)
    case toolProgress(name: String?, seq: Int?, text: String)
    case done(StreamDone)
    case error(StreamError)
    case limitReached(iterations: Int)
    case reconnecting(attempt: Int, maxAttempts: Int, reason: String)
    case retry
    case paused(until: Date?, seconds: Double, reason: String)
    case queued(qid: String)
    case userEnqueued(QueueEvent)
    case userInjected(QueueEvent)
    case queueRemoved(qid: String)
    case turnSettled
    case turnBot(BotAttribution?)
    case routingHint(tier: String?, domain: String?)
    case compacted
    case subagent(SubagentEvent)
    case context(ContextSnapshot)
    case unknown(event: String)

    /// Synthetic SSE event name carrying the session id header.
    static let sessionHeaderEvent = "x-session-id"

    static func decode(event: String?, data: String) -> ChatStreamEvent {
        if event == sessionHeaderEvent { return .session(data) }
        let obj = try? JSONDecoder().decode(JSONValue.self, from: Data(data.utf8))
        // Guard paths (oversize message, overflow) send bare JSON lines with a `type`.
        let name = event ?? obj?["type"]?.stringValue ?? ""
        func string(_ key: String) -> String? { obj?[key]?.stringValue }
        switch name {
        case "delta":
            return .delta(string("text") ?? "")
        case "thinking":
            return .thinking(string("text") ?? "")
        case "tool":
            return .tool(ToolEvent(
                name: string("name") ?? "tool", callId: string("call_id"),
                args: obj?["args"]?.compactText,
                result: obj?["result"]?.compactText ?? obj?["result_preview"]?.compactText))
        case "tool_progress":
            return .toolProgress(name: string("tool"), seq: obj?["seq"]?.intValue, text: string("text") ?? "")
        case "done":
            return .done(StreamDone(
                sessionId: string("session_id"), reply: string("reply"),
                iterations: obj?["iterations"]?.intValue, model: string("model"),
                plan: obj?["plan_result"]?.compactText.flatMap(PlanResult.parse)))
        case "error":
            return .error(StreamError(detail: string("detail"), reason: string("reason"),
                                      retryable: obj?["retryable"]?.boolValue))
        case "limit_reached":
            return .limitReached(iterations: obj?["iterations"]?.intValue ?? 0)
        case "reconnecting":
            return .reconnecting(attempt: obj?["attempt"]?.intValue ?? 1,
                                 maxAttempts: obj?["max_attempts"]?.intValue ?? 1,
                                 reason: string("reason") ?? "")
        case "retry":
            return .retry
        case "paused_for_cooldown":
            let until = string("retry_after").flatMap { ISO8601DateFormatter().date(from: $0) }
            return .paused(until: until, seconds: obj?["estimated_seconds"]?.doubleValue ?? 60,
                           reason: string("reason") ?? "")
        case "queued":
            return .queued(qid: string("qid") ?? "")
        case "user_enqueued":
            return .userEnqueued(decodeQueue(data))
        case "user_injected":
            return .userInjected(decodeQueue(data))
        case "queue_removed":
            return .queueRemoved(qid: string("qid") ?? "")
        case "turn_settled":
            return .turnSettled
        case "turn_bot":
            guard let bot = obj?["bot"] else { return .turnBot(nil) }
            if let name = bot.stringValue { return .turnBot(BotAttribution(id: nil, name: name, handle: name)) }
            guard case .object = bot else { return .turnBot(nil) }
            return .turnBot(BotAttribution(
                id: bot["id"]?.stringValue, name: bot["name"]?.stringValue,
                handle: bot["handle"]?.stringValue ?? bot["slug"]?.stringValue))
        case "routing_hint":
            return .routingHint(tier: string("tier"), domain: string("domain"))
        case "compacted":
            return .compacted
        case "subagent_start":
            return .subagent(.start(id: string("child_session_id") ?? "", name: string("name") ?? "",
                                    index: obj?["index"]?.intValue ?? 0, total: obj?["total"]?.intValue ?? 0))
        case "subagent_delta":
            return .subagent(.delta(id: string("child_session_id") ?? "", text: string("text") ?? ""))
        case "subagent_done":
            return .subagent(.done(id: string("child_session_id") ?? "", error: string("error")))
        case "context":
            if let snap = ContextSnapshot(json: obj) { return .context(snap) }
            return .unknown(event: "context")
        default:
            return .unknown(event: name)
        }
    }

    private static func decodeQueue(_ data: String) -> QueueEvent {
        (try? JSONDecoder().decode(QueueEvent.self, from: Data(data.utf8)))
            ?? QueueEvent(qid: nil, text: nil, sessionId: nil, origin: nil)
    }
}

extension JSONValue {
    /// Strings as they are; anything else as compact JSON. nil for null.
    var compactText: String? {
        switch self {
        case .string(let s): return s
        case .null: return nil
        default:
            return (try? JSONEncoder().encode(self)).map { String(decoding: $0, as: UTF8.self) }
        }
    }
}
