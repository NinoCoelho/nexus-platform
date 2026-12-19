// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

/// Editor de nota (markdown/texto): edita o arquivo inteiro, frontmatter incluído.
/// Cancelar com alterações pede confirmação; salvar grava via PUT /vault/file.
struct NoteEditorView: View {
    let path: String
    let original: String
    let onSaved: (String) -> Void
    @Environment(ServerStore.self) private var servers
    @Environment(\.dismiss) private var dismiss
    @State private var draft = ""
    @State private var saving = false
    @State private var error: String?
    @State private var confirmDiscard = false
    @FocusState private var focused: Bool

    private var dirty: Bool { draft != original }

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                if let error { ErrorBanner(message: error).padding(.horizontal).padding(.top, 8) }
                TextEditor(text: $draft)
                    .font(.system(.body, design: .monospaced))
                    .scrollContentBackground(.hidden)
                    .focused($focused)
                    .autocorrectionDisabled()
                    .textInputAutocapitalization(.sentences)
                    .padding(.horizontal, 12)
            }
            .background(Theme.background)
            .navigationTitle((path as NSString).lastPathComponent)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancelar") { dirty ? (confirmDiscard = true) : dismiss() }
                }
                ToolbarItem(placement: .confirmationAction) {
                    if saving { ProgressView() }
                    else { Button("Salvar") { Task { await save() } }.disabled(!dirty) }
                }
            }
            .confirmationDialog("Descartar as alterações?", isPresented: $confirmDiscard, titleVisibility: .visible) {
                Button("Descartar", role: .destructive) { dismiss() }
            }
            .onAppear { draft = original; focused = true }
        }
        .interactiveDismissDisabled(dirty)
    }

    private func save() async {
        guard let c = servers.client else { return }
        saving = true; defer { saving = false }
        do {
            try await c.vaultWriteFile(path: path, content: draft)
            UINotificationFeedbackGenerator().notificationOccurred(.success)
            onSaved(draft)
            dismiss()
        } catch { self.error = error.localizedDescription }
    }
}
