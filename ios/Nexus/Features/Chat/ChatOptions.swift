// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

/// What the next turn is sent with: model, reasoning and Plan mode (same
/// choices as the web chat), persisted per account.
@MainActor @Observable
final class ChatOptions {
    var models: [String] = []
    /// Catalog strategies (economy/balanced/…); "automatic" = model nil.
    var strategies: [String] = []
    /// Models whose catalog advertises no reasoning levels.
    var noReasoning: Set<String> = []
    private(set) var mode = "auto"
    private(set) var reasoning = "auto"
    /// nil → server default (the "model" key is omitted, never "auto").
    private(set) var model: String?
    private(set) var planModel: String?
    private(set) var executeModel: String?
    @ObservationIgnored private var serverID: UUID?

    static let reasoningLevels: [(id: String, label: String)] = [
        ("auto", "Auto"), ("off", "Desligado"), ("low", "Baixo"),
        ("medium", "Médio"), ("high", "Alto"), ("max", "Máximo"),
    ]
    private static let strategyLabels = [
        "economy": "Econômico", "balanced": "Balanceado",
        "performance": "Desempenho", "local": "Somente local",
    ]

    static func tr(_ s: String) -> String { L10n.tr(String.LocalizationValue(stringLiteral: s)) }

    func label(for value: String?) -> String {
        guard let value else { return L10n.tr("Auto") }
        if value.hasPrefix("strategy:") {
            let id = String(value.dropFirst("strategy:".count))
            return Self.tr(Self.strategyLabels[id] ?? id)
        }
        return value
    }

    /// Web picker order: Auto, strategies, models.
    var choices: [String?] {
        [nil] + strategies.filter { $0 != "automatic" }.map { "strategy:\($0)" } + models
    }

    var allowsReasoning: Bool { model.map { !noReasoning.contains($0) } ?? true }
    var planning: Bool { mode == "plan" }

    /// Short description of what differs from the defaults (nil = all Auto).
    var summary: String? {
        var parts: [String] = []
        if planning { parts.append(L10n.tr("Plano")) }
        else if let model { parts.append(label(for: model)) }
        if reasoning != "auto", let level = Self.reasoningLevels.first(where: { $0.id == reasoning }) {
            parts.append(Self.tr(level.label))
        }
        return parts.isEmpty ? nil : parts.joined(separator: " · ")
    }

    func turn(mode requested: String? = nil) -> TurnOptions {
        let mode = requested ?? self.mode
        let chosen = mode == "plan" ? planModel : mode == "execute" ? executeModel : model
        return TurnOptions(model: chosen, mode: mode, reasoning: reasoning == "auto" ? nil : reasoning)
    }

    func setPlanning(_ on: Bool, sessionID: String?, client: NexusClient?) {
        mode = on ? "plan" : "auto"
        UserDefaults.standard.set(mode, forKey: "chat.mode")
        if let sessionID, let client {
            let mode = mode
            Task { await client.setSessionMode(sessionId: sessionID, mode: mode) }
        }
    }

    func setReasoning(_ value: String) {
        reasoning = value
        UserDefaults.standard.set(value, forKey: "chat.reasoning")
    }

    func setModel(_ value: String?) { model = value; store("", value) }
    func setPlanModel(_ value: String?) { planModel = value; store("plan", value) }
    func setExecuteModel(_ value: String?) { executeModel = value; store("execute", value) }

    private func key(_ slot: String) -> String? {
        serverID.map { "chat.model.\($0.uuidString)" + (slot.isEmpty ? "" : ".\(slot)") }
    }
    private func stored(_ slot: String) -> String? {
        key(slot).flatMap { UserDefaults.standard.string(forKey: $0) }
    }
    private func store(_ slot: String, _ value: String?) {
        guard let key = key(slot) else { return }
        if let value { UserDefaults.standard.set(value, forKey: key) }
        else { UserDefaults.standard.removeObject(forKey: key) }
    }

    /// Best-effort: a routing failure only hides the picker.
    func load(serverID: UUID, client: NexusClient?) async {
        self.serverID = serverID
        mode = UserDefaults.standard.string(forKey: "chat.mode") == "plan" ? "plan" : "auto"
        reasoning = UserDefaults.standard.string(forKey: "chat.reasoning") ?? "auto"
        guard let client, let catalog = try? await client.modelCatalog() else { return }
        let items = catalog.models ?? []
        models = items.map(\.name).filter { !$0.isEmpty }
        let broken = Set(catalog.unconfigured ?? [])
        strategies = (catalog.strategies ?? []).filter { !broken.contains($0) }
        noReasoning = Set(items.filter { $0.reasoningLevels?.isEmpty == true }.map(\.name))
        func offered(_ v: String) -> Bool {
            models.contains(v)
                || (v.hasPrefix("strategy:") && strategies.contains(String(v.dropFirst("strategy:".count))))
        }
        if let v = stored(""), offered(v) { model = v }
        planModel = stored("plan").flatMap { offered($0) ? $0 : nil } ?? items.first { $0.defaultPlan == true }?.name
        executeModel = stored("execute").flatMap { offered($0) ? $0 : nil } ?? items.first { $0.defaultExecute == true }?.name
    }
}

/// One button holding every option of the next turn.
struct ChatOptionsMenu: View {
    let options: ChatOptions
    let sessionID: String?
    let client: NexusClient?
    @State private var showMatrix = false

    var body: some View {
        Menu {
            Toggle(isOn: Binding(
                get: { options.planning },
                set: { options.setPlanning($0, sessionID: sessionID, client: client) }
            )) { Label("Modo plano", systemImage: "list.bullet.clipboard") }
            if options.planning {
                Button { showMatrix = true } label: {
                    Label("Modelos do plano e da execução", systemImage: "square.grid.2x2")
                }
            } else if options.choices.count > 1 {
                Picker(selection: Binding(get: { options.model }, set: { options.setModel($0) })) {
                    ForEach(options.choices, id: \.self) { Text(options.label(for: $0)).tag($0) }
                } label: {
                    Label("Modelo", systemImage: "cpu")
                }
                .pickerStyle(.menu)
            }
            if options.allowsReasoning {
                Picker(selection: Binding(get: { options.reasoning }, set: { options.setReasoning($0) })) {
                    ForEach(ChatOptions.reasoningLevels, id: \.id) { Text(ChatOptions.tr($0.label)).tag($0.id) }
                } label: {
                    Label("Raciocínio", systemImage: "brain")
                }
                .pickerStyle(.menu)
            }
        } label: {
            Image(systemName: "slider.horizontal.3")
                .foregroundStyle(options.summary == nil ? Theme.subtleText : Theme.accent)
                .frame(width: Theme.Size.target, height: Theme.Size.target)
                .contentShape(Rectangle())
        }
        .accessibilityLabel("Opções da resposta")
        .accessibilityValue(options.summary ?? L10n.tr("Auto"))
        .sheet(isPresented: $showMatrix) { PlanModelsSheet(options: options) }
    }
}

/// Plan mode: which model writes the plan and which executes it.
private struct PlanModelsSheet: View {
    let options: ChatOptions
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            Form {
                Picker("Plano", selection: Binding(get: { options.planModel }, set: { options.setPlanModel($0) })) {
                    ForEach(options.choices, id: \.self) { Text(options.label(for: $0)).tag($0) }
                }
                Picker("Execução", selection: Binding(get: { options.executeModel }, set: { options.setExecuteModel($0) })) {
                    ForEach(options.choices, id: \.self) { Text(options.label(for: $0)).tag($0) }
                }
            }
            .navigationTitle("Modelos")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) { Button("Concluir") { dismiss() } }
            }
        }
        .presentationDetents([.medium])
    }
}
