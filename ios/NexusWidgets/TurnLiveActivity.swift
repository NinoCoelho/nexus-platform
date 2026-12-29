// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import ActivityKit
import SwiftUI
import WidgetKit

@main
struct NexusWidgets: WidgetBundle {
    var body: some Widget { TurnLiveActivity() }
}

struct TurnLiveActivity: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: TurnActivityAttributes.self) { context in
            VStack(alignment: .leading, spacing: 6) {
                HStack {
                    StatusIcon(status: context.state.status)
                    Text(context.attributes.title.isEmpty ? "Nexus" : context.attributes.title)
                        .font(.headline)
                        .lineLimit(1)
                    Spacer()
                    Elapsed(context: context)
                }
                StatusLine(state: context.state, stale: context.isStale)
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            }
            .padding()
            .widgetURL(context.attributes.link.url)
        } dynamicIsland: { context in
            DynamicIsland {
                DynamicIslandExpandedRegion(.leading) { StatusIcon(status: context.state.status) }
                DynamicIslandExpandedRegion(.trailing) { Elapsed(context: context) }
                DynamicIslandExpandedRegion(.center) {
                    Text(context.attributes.title.isEmpty ? "Nexus" : context.attributes.title).lineLimit(1)
                }
                DynamicIslandExpandedRegion(.bottom) {
                    StatusLine(state: context.state, stale: context.isStale).font(.subheadline)
                }
            } compactLeading: {
                StatusIcon(status: context.state.status)
            } compactTrailing: {
                Elapsed(context: context).frame(maxWidth: 48)
            } minimal: {
                StatusIcon(status: context.state.status)
            }
            .widgetURL(context.attributes.link.url)
        }
    }
}

private struct StatusIcon: View {
    let status: String

    var body: some View {
        switch status {
        case "needsInput": Image(systemName: "hand.raised.fill").foregroundStyle(.orange)
        case "finished": Image(systemName: "checkmark.circle.fill").foregroundStyle(.green)
        case "failed": Image(systemName: "xmark.octagon.fill").foregroundStyle(.red)
        case "cancelled": Image(systemName: "stop.circle.fill").foregroundStyle(.secondary)
        default: Image(systemName: "sparkles").foregroundStyle(.teal)
        }
    }
}

private struct StatusLine: View {
    let state: TurnActivityAttributes.ContentState
    let stale: Bool

    var body: some View {
        switch state.status {
        case "needsInput": Text("Aguardando sua resposta")
        case "finished": Text("Concluído")
        case "failed": Text("Falhou")
        case "cancelled": Text("Interrompido")
        default:
            if stale {
                Text("Abra o app para atualizar")
            } else if state.tool.isEmpty {
                Text("Trabalhando…")
            } else {
                Text("Usando \(state.tool)")
            }
        }
    }
}

private struct Elapsed: View {
    let context: ActivityViewContext<TurnActivityAttributes>

    var body: some View {
        if context.state.status == "running" || context.state.status == "needsInput" {
            Text(context.attributes.startedAt, style: .timer)
                .monospacedDigit()
                .multilineTextAlignment(.trailing)
                .font(.caption)
        }
    }
}
