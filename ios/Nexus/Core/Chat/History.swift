// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation

enum History {
    /// Server rows (`include_tools=1`) → one item per user message and one
    /// turn per answer, in the same shape the live stream builds.
    static func items(_ rows: [ChatMessage]) -> [TranscriptItem] {
        var results: [String: String] = [:]
        // Only the latest result of each plan becomes a card.
        var planRow: [String: Int] = [:]
        for row in rows where row.role == "tool" {
            if let id = row.toolCallId { results[id] = row.content.displayText }
            if let plan = PlanResult.parse(row.content.displayText) { planRow[plan.path] = row.seq }
        }

        var out: [TranscriptItem] = []
        var turn: Turn?
        func flush() {
            if let t = turn, !t.isEmpty { out.append(.turn(t)) }
            turn = nil
        }
        for row in rows {
            switch row.role {
            case "user":
                flush()
                out.append(.user(id: "u\(row.seq)", message: row))
            case "assistant":
                // Team chats: another bot speaking is another bubble.
                if let t = turn, let bot = row.bot, let current = t.bot, bot != current { flush() }
                var t = turn ?? Turn(id: "t\(row.seq)")
                for (i, call) in (row.toolCalls ?? []).enumerated() {
                    let id = call.id ?? "t\(row.seq)-\(i)"
                    let result = results[id]
                    t.tools.append(ToolCall(
                        id: id, name: call.name ?? "tool", args: call.arguments, result: result,
                        state: result.map(ToolCall.looksFailed) == true ? .failed : .done))
                }
                let text = row.content.displayText
                if !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    t.text += t.text.isEmpty ? text : "\n\n" + text
                    t.seq = row.seq
                    t.feedback = row.feedback
                    t.pinned = row.pinned ?? false
                }
                if t.seq == nil { t.seq = row.seq }
                t.createdAt = row.createdAt ?? t.createdAt
                t.bot = row.bot ?? t.bot
                turn = t
            case "tool":
                if let plan = PlanResult.parse(row.content.displayText), planRow[plan.path] == row.seq {
                    var t = turn ?? Turn(id: "t\(row.seq)", createdAt: row.createdAt)
                    t.plan = plan
                    turn = t
                }
            default:
                break
            }
        }
        flush()
        return out
    }

    /// History followed by the live items. When the history may already hold
    /// part of the running turn (reloaded or replayed), cut the repeated tail.
    static func merge(_ history: [TranscriptItem], _ live: [TranscriptItem], mayOverlap: Bool) -> [TranscriptItem] {
        guard mayOverlap,
              let at = live.firstIndex(where: { !$0.text.isEmpty }) else { return history + live }
        let anchor = live[at]
        let from = max(0, history.count - 6)
        let match = history.indices.reversed().first { i in
            guard i >= from, history[i].isUser == anchor.isUser else { return false }
            let text = history[i].text
            if anchor.isUser {
                // An older identical message is followed by its own answer.
                return text == anchor.text && (i == history.count - 1 || live.count > at + 1
                    && history[i + 1].text.hasPrefix(live[at + 1].text))
            }
            return text == anchor.text || (anchor.text.count >= 20 && text.hasPrefix(anchor.text))
        }
        guard var cut = match else { return history + live }
        // Items before the anchor in `live` (a message without text) are already there too.
        cut = max(0, cut - at)
        return Array(history[..<cut]) + live
    }
}
