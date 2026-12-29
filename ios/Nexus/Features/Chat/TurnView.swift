// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

/// One bubble per turn: reasoning, tool timeline, answer, plan, then what the
/// agent is doing right now (or the message actions once it is done).
struct TurnView: View {
    let turn: Turn
    let model: ChatSessionModel
    let options: ChatOptions
    let client: NexusClient?
    let highlight: String?
    let latestPlan: Bool
    let onSelect: (String) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.s) {
            if let bot = turn.bot { Badge(text: "@\(bot.handle ?? bot.name ?? "bot")") }
            if !turn.reasoning.isEmpty { ReasoningView(text: turn.reasoning, live: turn.isLive && turn.text.isEmpty) }
            if !turn.tools.isEmpty || !turn.subagents.isEmpty { ToolTimeline(turn: turn) }
            if !turn.text.isEmpty {
                MarkdownText(markdown: turn.text, highlight: highlight)
                    .contextMenu {
                        Button { MarkdownClipboard.copy(turn.text) } label: {
                            Label("Copiar", systemImage: "doc.on.doc")
                        }
                        Button { onSelect(turn.text) } label: {
                            Label("Selecionar texto", systemImage: "character.cursor.ibeam")
                        }
                    }
            }
            if let plan = turn.plan {
                PlanCard(
                    plan: plan,
                    interactive: latestPlan && !model.running,
                    working: latestPlan && model.running,
                    onApprove: { path in try await model.approvePlan(path, resume: false, options: options.turn(mode: "execute")) },
                    onCancel: { path in try await model.cancelPlan(path) },
                    onResume: { path in try await model.approvePlan(path, resume: true, options: options.turn(mode: "execute")) }
                )
            }
            if turn.isLive && model.running {
                TurnStatusLine(status: model.state.status, tier: turn.tier)
            } else if !turn.text.isEmpty {
                TurnActions(turn: turn, model: model, client: client, onSelect: onSelect)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

/// What the running turn is doing.
struct TurnStatusLine: View {
    let status: TurnStatus?
    var tier: String? = nil

    private var label: (icon: String, text: String) {
        switch status {
        case .thinking: return ("brain", L10n.tr("Pensando…"))
        case .tool(let name): return ("wrench.and.screwdriver", L10n.tr("Usando \(name)…"))
        case .writing: return ("pencil.line", L10n.tr("Escrevendo…"))
        case .reconnecting: return ("arrow.clockwise", L10n.tr("reconectando…"))
        case .retrying: return ("arrow.clockwise", L10n.tr("Tentando novamente…"))
        case .waiting, nil: return ("ellipsis", L10n.tr("Aguardando resposta…"))
        }
    }

    var body: some View {
        HStack(spacing: Theme.Space.s) {
            Image(systemName: label.icon)
                .symbolEffect(.pulse, options: .repeating)
            Text(label.text).lineLimit(1)
            if let tier, !tier.isEmpty {
                Text(verbatim: "· \(tier)")
            }
        }
        .font(.footnote)
        .foregroundStyle(Theme.accent)
        .frame(maxWidth: .infinity, alignment: .leading)
        .contentTransition(.opacity)
        .animation(.easeInOut(duration: 0.2), value: status)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.updatesFrequently)
    }
}

private struct ReasoningView: View {
    let text: String
    let live: Bool
    @State private var expanded = false

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.xs) {
            Button {
                withAnimation(.snappy) { expanded.toggle() }
            } label: {
                HStack(spacing: Theme.Space.s) {
                    Image(systemName: "brain")
                    Text("Raciocínio")
                    Image(systemName: "chevron.right")
                        .font(.caption2)
                        .rotationEffect(.degrees(expanded ? 90 : 0))
                }
                .font(.footnote.weight(.medium))
                .frame(minHeight: Theme.Size.compactTarget)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityValue(expanded ? L10n.tr("Aberto") : L10n.tr("Fechado"))
            if expanded || live {
                // Collapsed while live: only the newest lines.
                Text(verbatim: expanded ? text : String(text.suffix(220)))
                    .font(.footnote.italic())
                    .lineLimit(expanded ? nil : 3)
                    .truncationMode(.head)
                    .padding(.leading, Theme.Space.m)
                    .overlay(alignment: .leading) { Rectangle().fill(Theme.border).frame(width: 2) }
            }
        }
        .foregroundStyle(Theme.subtleText)
    }
}

/// The calls of a turn, newest last.
private struct ToolTimeline: View {
    let turn: Turn
    @State private var showAll = false

    /// How many stay visible without expanding.
    private var visible: Int { turn.isLive ? 4 : 0 }
    private var hidden: Int {
        let extra = turn.tools.count - visible
        return showAll || (turn.tools.count <= 1) ? 0 : max(extra, 0)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if turn.tools.count > max(visible, 1) {
                Button {
                    withAnimation(.snappy) { showAll.toggle() }
                } label: {
                    HStack(spacing: Theme.Space.s) {
                        Image(systemName: showAll ? "chevron.down" : "chevron.right").font(.caption2)
                        Text("\(turn.tools.count) ferramentas")
                        if turn.tools.contains(where: { $0.state == .failed }) {
                            Image(systemName: "exclamationmark.triangle").foregroundStyle(Theme.danger)
                        }
                    }
                    .font(.footnote.weight(.medium))
                    .foregroundStyle(Theme.subtleText)
                    .frame(minHeight: Theme.Size.compactTarget)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
            ForEach(turn.tools.dropFirst(hidden)) { ToolRow(call: $0) }
            ForEach(turn.subagents) { SubagentRow(run: $0) }
        }
        .padding(.horizontal, turn.tools.isEmpty && turn.subagents.isEmpty ? 0 : 10)
        .background(Theme.panel, in: RoundedRectangle(cornerRadius: Theme.Radius.card))
        .overlay(RoundedRectangle(cornerRadius: Theme.Radius.card).stroke(Theme.border, lineWidth: 1))
    }
}

private struct ToolRow: View {
    let call: ToolCall
    @State private var expanded = false

    /// The argument that says what the call is about.
    private var summary: String? {
        guard let args = call.args, !args.isEmpty, args != "{}" else { return nil }
        if let object = try? JSONSerialization.jsonObject(with: Data(args.utf8)) as? [String: Any] {
            for key in ["path", "query", "command", "url", "title", "name", "op", "action"] {
                if let value = object[key] as? String, !value.isEmpty { return value }
            }
        }
        return args
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.xs) {
            Button {
                withAnimation(.snappy) { expanded.toggle() }
            } label: {
                HStack(spacing: Theme.Space.s) {
                    ToolStateIcon(state: call.state)
                    Text(verbatim: call.name)
                        .font(.footnote.weight(.medium))
                        .foregroundStyle(Theme.ink)
                        .lineLimit(1)
                    if let summary {
                        Text(verbatim: summary)
                            .font(.caption.monospaced())
                            .foregroundStyle(Theme.subtleText)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    }
                    Spacer(minLength: Theme.Space.xs)
                    if let duration = call.duration, duration >= 0.1 {
                        Text(Duration.seconds(duration).formatted(.units(allowed: [.minutes, .seconds], width: .narrow, fractionalPart: .show(length: duration < 10 ? 1 : 0))))
                            .font(.caption2.monospacedDigit())
                            .foregroundStyle(Theme.subtleText)
                    }
                }
                .frame(minHeight: Theme.Size.compactTarget)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityElement(children: .combine)
            .accessibilityHint("Mostra argumentos e resultado")
            if call.state == .running, !call.progress.isEmpty {
                ToolOutput(text: String(call.progress.suffix(400)), lines: 4)
            }
            if expanded {
                if let args = call.args, !args.isEmpty { ToolOutput(text: String(args.prefix(2000)), lines: nil) }
                if let result = call.result, !result.isEmpty { ToolOutput(text: String(result.prefix(4000)), lines: nil) }
            }
        }
    }
}

private struct ToolStateIcon: View {
    let state: ToolCall.State

    var body: some View {
        Group {
            switch state {
            case .running:
                ProgressView().controlSize(.mini).accessibilityLabel("Em execução")
            case .done:
                Image(systemName: "checkmark.circle.fill").foregroundStyle(Theme.zoneOk).accessibilityLabel("Concluído")
            case .failed:
                Image(systemName: "xmark.circle.fill").foregroundStyle(Theme.danger).accessibilityLabel("Falhou")
            }
        }
        .font(.footnote)
        .frame(width: 18)
    }
}

private struct ToolOutput: View {
    let text: String
    let lines: Int?

    var body: some View {
        Text(verbatim: text)
            .font(.caption2.monospaced())
            .foregroundStyle(Theme.inkSecondary)
            .lineLimit(lines)
            .textSelection(.enabled)
            .padding(Theme.Space.s)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Theme.background, in: RoundedRectangle(cornerRadius: Theme.Radius.small))
            .padding(.bottom, Theme.Space.xs)
    }
}

private struct SubagentRow: View {
    let run: SubagentRun
    @State private var expanded = false

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.xs) {
            Button {
                withAnimation(.snappy) { expanded.toggle() }
            } label: {
                HStack(spacing: Theme.Space.s) {
                    ToolStateIcon(state: run.error != nil ? .failed : run.done ? .done : .running)
                    Image(systemName: "person.2").font(.caption)
                    Text(verbatim: run.name).font(.footnote.weight(.medium)).lineLimit(1)
                    Spacer(minLength: Theme.Space.xs)
                    if run.total > 1 {
                        Text(verbatim: "\(run.index + 1)/\(run.total)")
                            .font(.caption2.monospacedDigit()).foregroundStyle(Theme.subtleText)
                    }
                }
                .frame(minHeight: Theme.Size.compactTarget)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            if expanded, let text = run.error ?? (run.text.isEmpty ? nil : run.text) {
                ToolOutput(text: String(text.suffix(2000)), lines: nil)
            }
        }
    }
}

/// Copy plus a menu with everything else.
private struct TurnActions: View {
    let turn: Turn
    let model: ChatSessionModel
    let client: NexusClient?
    let onSelect: (String) -> Void

    @State private var copied = false
    @State private var sharing = false
    @ObservedObject private var tts = TTSSpeaker.shared

    private var canFeedback: Bool { model.sessionID != nil && turn.seq != nil }

    var body: some View {
        HStack(spacing: 0) {
            Button {
                MarkdownClipboard.copy(turn.text)
                copied = true
                Task {
                    try? await Task.sleep(for: .seconds(1.2))
                    copied = false
                }
            } label: {
                icon(copied ? "checkmark" : "doc.on.doc")
            }
            .accessibilityLabel(copied ? L10n.tr("Copiado") : L10n.tr("Copiar mensagem"))
            Menu {
                if canFeedback, let seq = turn.seq {
                    ControlGroup {
                        Button {
                            model.setFeedback(seq: seq, value: turn.feedback == "up" ? nil : "up")
                        } label: {
                            Label("Boa resposta", systemImage: turn.feedback == "up" ? "hand.thumbsup.fill" : "hand.thumbsup")
                        }
                        Button {
                            model.setFeedback(seq: seq, value: turn.feedback == "down" ? nil : "down")
                        } label: {
                            Label("Resposta ruim", systemImage: turn.feedback == "down" ? "hand.thumbsdown.fill" : "hand.thumbsdown")
                        }
                        Button {
                            model.setPin(seq: seq, pinned: !turn.pinned)
                        } label: {
                            Label(turn.pinned ? L10n.tr("Desafixar mensagem") : L10n.tr("Fixar mensagem"),
                                  systemImage: turn.pinned ? "pin.fill" : "pin")
                        }
                    }
                }
                if !tts.unavailable {
                    Button {
                        tts.toggle(key: turn.id, text: turn.text, client: client)
                    } label: {
                        Label(tts.speakingKey == turn.id ? L10n.tr("Parar a leitura") : L10n.tr("Ouvir a mensagem"),
                              systemImage: tts.speakingKey == turn.id ? "stop.circle" : "speaker.wave.2")
                    }
                }
                Button { onSelect(turn.text) } label: {
                    Label("Selecionar texto", systemImage: "character.cursor.ibeam")
                }
                Button { sharing = true } label: { Label("Compartilhar", systemImage: "square.and.arrow.up") }
            } label: {
                icon("ellipsis")
            }
            .accessibilityLabel("Mais ações")
            if tts.speakingKey == turn.id {
                Button { tts.toggle(key: turn.id, text: turn.text, client: client) } label: { icon("stop.circle.fill") }
                    .accessibilityLabel("Parar a leitura")
            }
            if turn.pinned { Image(systemName: "pin.fill").font(.caption).foregroundStyle(Theme.accent) }
            if turn.feedback == "up" { Image(systemName: "hand.thumbsup.fill").font(.caption).foregroundStyle(Theme.accent) }
            if turn.feedback == "down" { Image(systemName: "hand.thumbsdown.fill").font(.caption).foregroundStyle(Theme.accent) }
        }
        .buttonStyle(.plain)
        .foregroundStyle(Theme.subtleText)
        .padding(.leading, -12)
        .sensoryFeedback(.success, trigger: copied) { _, new in new }
        .sheet(isPresented: $sharing) { ActivityShareSheet(items: [turn.text]) }
    }

    private func icon(_ name: String) -> some View {
        Image(systemName: name)
            .font(.subheadline)
            .frame(width: Theme.Size.target, height: Theme.Size.compactTarget)
            .contentShape(Rectangle())
    }
}
