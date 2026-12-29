// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

/// ask_user prompts (confirm / choice / text / form) as a system sheet.
struct ApprovalSheet: View {
    let request: PendingRequest
    var error: String?
    var onAnswer: (String) -> Void
    var onCancel: () -> Void

    @Environment(\.dismiss) private var dismiss
    @State private var textAnswer = ""

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: Theme.Space.l) {
                    Text(request.prompt)
                        .font(.body)
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    if let error { ErrorBanner(message: error) }
                    answer
                    Button("Dispensar", role: .destructive, action: onCancel)
                        .frame(maxWidth: .infinity, minHeight: Theme.Size.target)
                }
                .padding(Theme.Space.l)
            }
            .navigationTitle("Precisa de você")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                // Closing keeps the prompt open: the banner above the composer brings it back.
                ToolbarItem(placement: .cancellationAction) { Button("Depois") { dismiss() } }
            }
        }
        .presentationDetents([.medium, .large])
    }

    @ViewBuilder
    private var answer: some View {
        switch request.kind {
        case "confirm":
            HStack(spacing: Theme.Space.m) {
                Button { onAnswer("no") } label: { wide(L10n.tr("Não")) }
                    .buttonStyle(.glass)
                Button { onAnswer("yes") } label: { wide(L10n.tr("Sim")) }
                    .buttonStyle(.glassProminent)
                    .tint(Theme.accent)
            }
        case "choice":
            VStack(spacing: Theme.Space.s) {
                ForEach(request.choices ?? [], id: \.self) { choice in
                    Button { onAnswer(choice) } label: { wide(choice) }
                        .buttonStyle(.glass)
                }
            }
        case "form":
            FormFields(request: request) { values in
                if let data = try? JSONSerialization.data(withJSONObject: values),
                   let json = String(data: data, encoding: .utf8) {
                    onAnswer(json)
                }
            }
        default: // "text" and anything unknown
            TextField("Digite sua resposta…", text: $textAnswer, axis: .vertical)
                .lineLimit(2...6)
                .padding(Theme.Space.m)
                .background(Theme.panel, in: RoundedRectangle(cornerRadius: Theme.Radius.card))
            Button { onAnswer(textAnswer) } label: { wide(L10n.tr("Enviar")) }
                .buttonStyle(.glassProminent)
                .tint(Theme.accent)
                .disabled(textAnswer.isEmpty)
        }
    }

    private func wide(_ title: String) -> some View {
        Text(title).frame(maxWidth: .infinity, minHeight: 32)
    }
}

/// Shown after the sheet is swiped away.
struct ApprovalBanner: View {
    let prompt: String
    let open: () -> Void

    var body: some View {
        Button(action: open) {
            HStack(spacing: Theme.Space.s) {
                Image(systemName: "hand.raised.fill").foregroundStyle(Theme.attention)
                Text(prompt).font(.footnote).lineLimit(2).multilineTextAlignment(.leading)
                Spacer(minLength: Theme.Space.s)
                Text("Responder").font(.footnote.weight(.semibold)).foregroundStyle(Theme.accent)
            }
            .padding(Theme.Space.m)
            .frame(minHeight: Theme.Size.target)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .glassEffect(.regular.interactive(), in: RoundedRectangle(cornerRadius: Theme.Radius.card))
        .padding(.horizontal, Theme.Space.m)
    }
}

struct FormFields: View {
    let request: PendingRequest
    let onSubmit: ([String: Any]) -> Void

    @State private var values: [String: String] = [:]

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let title = request.form?.title {
                Text(title).font(.subheadline.weight(.semibold))
            }
            ForEach(request.form?.fields ?? []) { field in
                VStack(alignment: .leading, spacing: 3) {
                    Text(field.label ?? field.name)
                        .font(.caption.weight(.medium))
                    fieldEditor(field)
                }
            }
            Button("Enviar") {
                var out: [String: Any] = [:]
                for field in request.form?.fields ?? [] {
                    let raw = values[field.name] ?? field.choices?.first ?? field.default ?? ""
                    out[field.name] = coerce(raw, field)
                }
                onSubmit(out)
            }
            .buttonStyle(.borderedProminent)
        }
        .onAppear {
            for field in request.form?.fields ?? [] {
                values[field.name] = field.choices?.first ?? field.default ?? ""
            }
        }
    }

    @ViewBuilder
    private func fieldEditor(_ field: FormField) -> some View {
        switch field.kind {
        case "select":
            Picker("", selection: Binding(
                get: { values[field.name] ?? "" },
                set: { values[field.name] = $0 }
            )) {
                ForEach(field.choices ?? [], id: \.self) { Text($0).tag($0) }
            }
            .pickerStyle(.menu)
        case "boolean":
            Toggle("", isOn: Binding(
                get: { (values[field.name] ?? "false") == "true" },
                set: { values[field.name] = $0 ? "true" : "false" }
            ))
            .labelsHidden()
        case "textarea":
            TextField(field.placeholder ?? "", text: Binding(
                get: { values[field.name] ?? "" },
                set: { values[field.name] = $0 }
            ), axis: .vertical)
            .lineLimit(3...6)
        default:
            SecureFieldOrPlain(placeholder: field.placeholder ?? "", text: Binding(
                get: { values[field.name] ?? "" },
                set: { values[field.name] = $0 }
            ), secret: field.secret == true)
            .autocorrectionDisabled()
            .textInputAutocapitalization(.never)
        }
    }

    private func coerce(_ raw: String, _ field: FormField) -> Any {
        switch field.kind {
        case "number": return Double(raw) ?? 0
        case "boolean": return raw == "true"
        default: return raw
        }
    }
}

struct SecureFieldOrPlain: View {
    let placeholder: String
    @Binding var text: String
    let secret: Bool

    var body: some View {
        if secret {
            SecureField(placeholder, text: $text)
        } else {
            TextField(placeholder, text: $text)
        }
    }
}
