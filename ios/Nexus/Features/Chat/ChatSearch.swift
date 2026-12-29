// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

/// Local search over the loaded transcript.
@MainActor @Observable
final class ChatSearch {
    var active = false
    var text = ""
    private(set) var matches: [String] = []   // item ids, oldest → newest
    private(set) var cursor = 0
    /// Bumped whenever the transcript should scroll to `current`.
    private(set) var jump = 0

    var query: String { text.trimmingCharacters(in: .whitespacesAndNewlines) }
    var highlight: String? { active && !query.isEmpty ? query : nil }
    var current: String? { matches.indices.contains(cursor) ? matches[cursor] : nil }

    func open() { active = true }

    func close() {
        active = false
        text = ""
        matches = []
        cursor = 0
    }

    func update(_ items: [TranscriptItem]) {
        guard !query.isEmpty else { matches = []; cursor = 0; return }
        matches = items.filter {
            $0.text.range(of: query, options: [.caseInsensitive, .diacriticInsensitive]) != nil
        }.map(\.id)
        cursor = max(matches.count - 1, 0)
        jump += 1
    }

    func step(_ direction: Int) {
        guard !matches.isEmpty else { return }
        cursor = (cursor + direction + matches.count) % matches.count
        jump += 1
    }
}

struct ChatSearchBar: View {
    @Bindable var search: ChatSearch
    let items: [TranscriptItem]
    @FocusState private var focused: Bool

    var body: some View {
        HStack(spacing: Theme.Space.s) {
            Image(systemName: "magnifyingglass").foregroundStyle(Theme.subtleText)
            TextField("Buscar na conversa", text: $search.text)
                .focused($focused)
                .autocorrectionDisabled()
                .textInputAutocapitalization(.never)
                .submitLabel(.search)
                .onSubmit { search.step(+1) }
            if !search.query.isEmpty {
                Text(search.matches.isEmpty ? L10n.tr("Nada encontrado") : "\(search.cursor + 1)/\(search.matches.count)")
                    .font(.caption.monospacedDigit())
                    .foregroundStyle(Theme.subtleText)
                    .fixedSize()
            }
            button("chevron.up", "Resultado anterior") { search.step(-1) }
                .disabled(search.matches.isEmpty)
            button("chevron.down", "Próximo resultado") { search.step(+1) }
                .disabled(search.matches.isEmpty)
            button("xmark", "Fechar a busca") { search.close() }
                .keyboardShortcut(.cancelAction)
        }
        .padding(.leading, Theme.Space.m)
        .glassEffect(.regular, in: Capsule())
        .padding(.horizontal, Theme.Space.m)
        .onAppear { focused = true }
        .onChange(of: search.text) { _, _ in search.update(items) }
        .onChange(of: items.count) { _, _ in search.update(items) }
    }

    private func button(_ icon: String, _ label: LocalizedStringKey, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: icon)
                .frame(width: Theme.Size.compactTarget, height: Theme.Size.target)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(label)
    }
}
