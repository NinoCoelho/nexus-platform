// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

/// The user's message: plain text, or text plus attachments.
struct UserBubble: View {
    let message: ChatMessage
    var highlight: String? = nil
    var client: NexusClient? = nil
    /// Staged bytes for optimistic parts, so they render before the upload ends.
    var localData: [String: Data] = [:]
    let onSelect: (String) -> Void

    @State private var sharing = false

    private var shape: UnevenRoundedRectangle {
        UnevenRoundedRectangle(topLeadingRadius: Theme.Radius.bubble, bottomLeadingRadius: Theme.Radius.bubble,
                               bottomTrailingRadius: Theme.Radius.small, topTrailingRadius: Theme.Radius.bubble)
    }

    var body: some View {
        content
            .padding(Theme.Space.m)
            .background(Theme.bubbleUser, in: shape)
            .contentShape(.contextMenuPreview, shape)
            .contextMenu {
                Button {
                    MarkdownClipboard.copy(message.content.displayText)
                } label: { Label("Copiar", systemImage: "doc.on.doc") }
                Button { onSelect(message.content.displayText) } label: {
                    Label("Selecionar texto", systemImage: "character.cursor.ibeam")
                }
                Button { sharing = true } label: { Label("Compartilhar", systemImage: "square.and.arrow.up") }
            }
            .padding(.leading, 40)
            .frame(maxWidth: .infinity, alignment: .trailing)
            .sheet(isPresented: $sharing) { ActivityShareSheet(items: [message.content.displayText]) }
    }

    @ViewBuilder
    private var content: some View {
        if case .parts(let parts) = message.content, parts.contains(where: { $0.renderKind != "text" }) {
            VStack(alignment: .trailing, spacing: 10) {
                ForEach(Array(parts.enumerated()), id: \.offset) { _, part in
                    surface(part)
                }
            }
        } else {
            text(message.content.displayText)
        }
    }

    private func text(_ raw: String) -> Text {
        guard let highlight else { return Text(raw) }
        return Text(MarkdownText.applyingHighlight(highlight, to: AttributedString(raw)))
    }

    @ViewBuilder
    private func surface(_ part: ContentPart) -> some View {
        let staged = part.vaultPath.flatMap { localData[$0] }
        switch part.renderKind {
        case "text": text(part.text ?? "")
        case "image": ImagePartView(part: part, client: client, localData: staged)
        case "audio": AudioPartView(part: part, client: client, localData: staged)
        case "document": DocumentPartView(part: part, client: client, localData: staged)
        default:
            Text(part.text ?? "📎 \(part.vaultPath ?? part.kind)")
                .font(.callout)
                .foregroundStyle(Theme.subtleText)
        }
    }
}
