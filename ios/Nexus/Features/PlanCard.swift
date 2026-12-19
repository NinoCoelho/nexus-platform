// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

/// Resultado da ferramenta `plan` (mesmo contrato do cartão web: PlanCard.tsx).
struct PlanResult: Equatable {
    struct Step: Equatable { var id: String; var text: String; var status: String; var note: String? }
    struct Phase: Equatable { var name: String; var gateUser: Bool; var exitCheck: String; var steps: [Step] }
    var path: String
    var title: String
    var status: String
    var currentPhase: Int
    var phases: [Phase]

    /// nil se o texto não for o JSON de um plano válido.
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

/// Cartão do plano: fases/passos + Executar (aprova e dispara um turno
/// `mode=execute`) e Cancelar enquanto o plano é rascunho.
struct PlanCard: View {
    let plan: PlanResult
    /// Só o plano mais recente tem ações.
    let interactive: Bool
    /// Turno do agente em andamento: o primeiro passo aberto ganha um spinner.
    var working: Bool = false
    let onApprove: (String) async throws -> Void
    let onCancel: (String) async throws -> Void
    /// Retoma um plano parado (approved/executing) com um novo turno execute.
    var onResume: ((String) async throws -> Void)? = nil

    @State private var busy = false
    @State private var approved = false
    @State private var cancelled = false
    @State private var err: String?

    private var status: String { cancelled ? "abandoned" : plan.status }
    private var stoppable: Bool { plan.status == "approved" || plan.status == "executing" }
    private var canResume: Bool { interactive && stoppable && !cancelled && onResume != nil && !plan.path.isEmpty }

    /// Passo em execução: o primeiro aberto da fase atual (senão de qualquer fase).
    private var activeStepId: String? {
        guard working, stoppable, !cancelled else { return nil }
        func firstOpen(_ ph: PlanResult.Phase) -> String? { ph.steps.first { $0.status == "open" }?.id }
        if plan.currentPhase >= 1, plan.currentPhase <= plan.phases.count,
           let id = firstOpen(plan.phases[plan.currentPhase - 1]) { return id }
        return plan.phases.lazy.compactMap(firstOpen).first
    }

    private var statusLabel: String {
        switch status {
        case "draft": return L10n.tr("Rascunho")
        case "approved": return L10n.tr("Aprovado")
        case "executing": return L10n.tr("Em execução")
        case "done": return L10n.tr("Concluído")
        case "abandoned": return L10n.tr("Abandonado")
        default: return status
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text(plan.title).font(.subheadline.weight(.semibold))
                Spacer(minLength: 8)
                Text(statusLabel).font(.caption2.weight(.medium))
                    .padding(.horizontal, 8).padding(.vertical, 3)
                    .background(Theme.accent.opacity(0.15), in: Capsule())
                    .foregroundStyle(Theme.accent)
            }
            let p = plan.progress
            Text(L10n.tr("\(p.done)/\(p.total) passos")).font(.caption).foregroundStyle(Theme.subtleText)
            ForEach(Array(plan.phases.enumerated()), id: \.offset) { i, ph in
                DisclosureGroup(isExpanded: .constant(plan.status == "draft" || i + 1 == plan.currentPhase)) {
                    VStack(alignment: .leading, spacing: 4) {
                        ForEach(ph.steps, id: \.id) { s in
                            HStack(alignment: .top, spacing: 6) {
                                if s.id == activeStepId {
                                    ProgressView().controlSize(.mini)
                                        .frame(width: 14, height: 14)
                                } else {
                                    Image(systemName: icon(s.status)).font(.caption)
                                        .foregroundStyle(s.status == "failed" ? Theme.danger : Theme.accent)
                                }
                                VStack(alignment: .leading, spacing: 1) {
                                    Text(s.text).font(.footnote)
                                    if let n = s.note { Text(n).font(.caption2).foregroundStyle(Theme.subtleText) }
                                }
                            }
                        }
                        if !ph.exitCheck.isEmpty {
                            Text(ph.exitCheck).font(.caption2).foregroundStyle(Theme.subtleText)
                        }
                    }
                    .padding(.top, 4)
                } label: {
                    Text("\(i + 1). \(ph.name)").font(.footnote.weight(i + 1 == plan.currentPhase ? .semibold : .regular))
                }
                .disabled(true)
                .tint(Theme.subtleText)
            }
            if interactive, status == "draft", !plan.path.isEmpty {
                HStack(spacing: 8) {
                    Button { run(approve: true) } label: {
                        Text(L10n.tr("Executar")).font(.footnote.weight(.semibold))
                            .padding(.horizontal, 14).padding(.vertical, 7)
                            .background(Theme.accent, in: Capsule()).foregroundStyle(Theme.onPrimary)
                    }
                    Button { run(approve: false) } label: {
                        Text(L10n.tr("Cancelar")).font(.footnote).foregroundStyle(Theme.subtleText)
                            .padding(.horizontal, 10).padding(.vertical, 7)
                    }
                    if busy { ProgressView().controlSize(.small) }
                }
                .buttonStyle(.plain)
                .disabled(busy || approved || cancelled)
            }
            if canResume {
                HStack(spacing: 8) {
                    Button { run(resume: true) } label: {
                        Label(L10n.tr("Retomar"), systemImage: "arrow.clockwise").font(.footnote.weight(.semibold))
                            .padding(.horizontal, 14).padding(.vertical, 7)
                            .background(Theme.accent, in: Capsule()).foregroundStyle(Theme.onPrimary)
                    }
                    if busy { ProgressView().controlSize(.small) }
                }
                .buttonStyle(.plain)
                .disabled(busy || working)
            }
            if let err { Text(err).font(.caption).foregroundStyle(Theme.danger) }
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Theme.panel, in: RoundedRectangle(cornerRadius: 14))
        .overlay(RoundedRectangle(cornerRadius: 14).stroke(Theme.border, lineWidth: 1))
    }

    private func icon(_ s: String) -> String {
        switch s {
        case "done": return "checkmark.circle.fill"
        case "failed": return "xmark.circle.fill"
        case "skipped": return "minus.circle"
        default: return "circle"
        }
    }

    private func run(approve: Bool = false, resume: Bool = false) {
        busy = true; err = nil
        Task {
            do {
                if resume { try await onResume?(plan.path) }
                else if approve { try await onApprove(plan.path); approved = true }
                else { try await onCancel(plan.path); cancelled = true }
            } catch { err = error.localizedDescription }
            busy = false
        }
    }
}
