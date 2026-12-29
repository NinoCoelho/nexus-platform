// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI
import UIKit

// MARK: - Text selection sheet

/// The full raw text of a message in a non-editable, selectable text view:
/// native selection handles + system copy for picking part of the text,
/// "Copiar tudo" in the header for the whole thing.
struct TextSelectionSheet: View {
    let text: String

    @Environment(\.dismiss) private var dismiss
    @State private var copiedAll = false

    var body: some View {
        NavigationStack {
            SelectableTextView(text: text)
                .padding(.horizontal, 12)
                .navigationTitle("Selecionar texto")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .topBarLeading) {
                        Button("Concluir") { dismiss() }
                    }
                    ToolbarItem(placement: .topBarTrailing) {
                        Button {
                            MarkdownClipboard.copy(text)
                            UINotificationFeedbackGenerator().notificationOccurred(.success)
                            copiedAll = true
                            Task {
                                try? await Task.sleep(for: .seconds(1.2))
                                copiedAll = false
                            }
                        } label: {
                            Label(
                                copiedAll ? L10n.tr("Copiado") : L10n.tr("Copiar tudo"),
                                systemImage: copiedAll ? "checkmark" : "doc.on.doc"
                            )
                        }
                        .accessibilityLabel("Copiar a mensagem inteira")
                    }
                }
        }
        .presentationDetents([.medium, .large])
    }
}

/// UITextView wrapped for selection-only display: `isEditable = false`
/// keeps it read-only while `isSelectable = true` gives native selection
/// handles and the system copy callout.
struct SelectableTextView: UIViewRepresentable {
    let text: String

    func makeUIView(context: Context) -> UITextView {
        let tv = UITextView()
        tv.text = text
        tv.font = .systemFont(ofSize: 16)
        tv.isEditable = false
        tv.isSelectable = true
        tv.backgroundColor = .clear
        return tv
    }

    func updateUIView(_ uiView: UITextView, context: Context) {
        if uiView.text != text { uiView.text = text }
    }
}
