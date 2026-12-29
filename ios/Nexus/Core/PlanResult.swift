// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation

/// Result of the `plan` tool (same contract as the web card: PlanCard.tsx).
struct PlanResult: Equatable {
    struct Step: Equatable { var id: String; var text: String; var status: String; var note: String? }
    struct Phase: Equatable { var name: String; var gateUser: Bool; var exitCheck: String; var steps: [Step] }
    var path: String
    var title: String
    var status: String
    var currentPhase: Int
    var phases: [Phase]

    /// nil if the text is not the JSON of a valid plan.
    static func parse(_ raw: String) -> PlanResult? {
        guard let data = raw.data(using: .utf8),
              let o = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              o["ok"] as? Bool == true, let p = o["plan"] as? [String: Any],
              let title = p["title"] as? String, let status = p["status"] as? String,
              let rawPhases = p["phases"] as? [[String: Any]] else { return nil }
        let phases = rawPhases.map { ph in
            Phase(
                name: ph["name"] as? String ?? "",
                gateUser: (ph["gate"] as? String) != "auto",
                exitCheck: ph["exit_check"] as? String ?? "",
                steps: (ph["steps"] as? [[String: Any]] ?? []).map { s in
                    let st = s["status"] as? String ?? "open"
                    return Step(
                        id: s["id"] as? String ?? "", text: s["text"] as? String ?? "",
                        status: ["open", "done", "skipped", "failed"].contains(st) ? st : "open",
                        note: (s["note"] as? String).flatMap { $0.isEmpty ? nil : $0 })
                })
        }
        return PlanResult(path: o["path"] as? String ?? "", title: title, status: status,
                          currentPhase: (p["current_phase"] as? Int) ?? 1, phases: phases)
    }

    var progress: (done: Int, total: Int) {
        let all = phases.flatMap(\.steps)
        return (all.filter { $0.status == "done" || $0.status == "skipped" }.count, all.count)
    }
}
