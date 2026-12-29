// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation

struct ToolCall: Equatable, Identifiable {
    enum State: Equatable { case running, done, failed }
    var id: String
    var name: String
    var args: String?
    var result: String?
    var state: State = .running
    var startedAt: Date?
    var endedAt: Date?
    /// Live output tail (`tool_progress`).
    var progress: String = ""
    var progressSeq: Int = -1

    var duration: TimeInterval? {
        guard let startedAt, let endedAt else { return nil }
        return endedAt.timeIntervalSince(startedAt)
    }

    /// The engine returns tool errors as text or JSON.
    static func looksFailed(_ result: String) -> Bool {
        let head = result.drop { $0.isWhitespace }
        if head.lowercased().hasPrefix("error") || head.lowercased().hasPrefix("erro:") { return true }
        guard head.hasPrefix("{"),
              let o = try? JSONSerialization.jsonObject(with: Data(head.utf8)) as? [String: Any] else { return false }
        return o["ok"] as? Bool == false || !((o["error"] as? String) ?? "").isEmpty
    }
}

struct SubagentRun: Equatable, Identifiable {
    var id: String
    var name: String
    var index: Int
    var total: Int
    var done = false
    var error: String?
    var text = ""
}

/// Everything the agent did for one user message: one bubble.
struct Turn: Equatable, Identifiable {
    var id: String
    /// Seq of the answer in the server history (feedback/pin); nil while live.
    var seq: Int?
    var createdAt: String?
    var bot: BotAttribution?
    var reasoning = ""
    var tools: [ToolCall] = []
    var subagents: [SubagentRun] = []
    var text = ""
    var plan: PlanResult?
    var feedback: String?
    var pinned = false
    var tier: String?
    var domain: String?
    var isLive = false
    /// Text resuming after a tool starts a new paragraph.
    var gapBeforeText = false

    var isEmpty: Bool {
        text.isEmpty && reasoning.isEmpty && tools.isEmpty && subagents.isEmpty && plan == nil
    }

    /// The answer as a history message, for views that take one.
    var message: ChatMessage {
        ChatMessage(seq: seq ?? -1, role: "assistant", content: .text(text), createdAt: createdAt,
                    feedback: feedback, pinned: pinned, bot: bot)
    }
}

enum TranscriptItem: Equatable, Identifiable {
    case user(id: String, message: ChatMessage)
    case turn(Turn)

    var id: String {
        switch self {
        case .user(let id, _): return id
        case .turn(let t): return t.id
        }
    }

    var text: String {
        switch self {
        case .user(_, let m): return m.content.displayText
        case .turn(let t): return t.text
        }
    }

    var createdAt: String? {
        switch self {
        case .user(_, let m): return m.createdAt
        case .turn(let t): return t.createdAt
        }
    }

    var isUser: Bool {
        if case .user = self { return true }
        return false
    }
}

enum TurnStatus: Equatable {
    case waiting
    case thinking
    case tool(String)
    case writing
    case reconnecting(attempt: Int, maxAttempts: Int)
    case retrying
}

struct QueuedMessage: Identifiable, Equatable {
    let id: String
    var text: String
}

struct PausedTurn: Equatable {
    var retryAt: Date
    var reason: String
}

/// The part of a chat that stream events change. `live` holds what the server
/// history does not have yet.
struct ChatState: Equatable {
    var sessionID: String?
    var live: [TranscriptItem] = []
    /// Where the running turn starts in `live` (what a replay rebuilds).
    var turnStart = 0
    var running = false
    var status: TurnStatus?
    var queued: [QueuedMessage] = []
    var error: String?
    var paused: PausedTurn?
    var context: ContextSnapshot?
    var compacted = false
    var injected: Set<String> = []
    /// Ids for live items.
    var serial = 0

    var liveTurn: Turn? {
        if case .turn(let t)? = live.last { return t }
        return nil
    }
}
