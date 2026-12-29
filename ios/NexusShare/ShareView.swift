// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

struct ShareView: View {
    @State var model: ShareModel

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    if model.accounts.profiles.count > 1 {
                        Picker("Conta", selection: $model.account) {
                            ForEach(model.accounts.profiles) { profile in
                                Text(verbatim: "\(profile.name) · \(profile.email)").tag(Optional(profile.id))
                            }
                        }
                    }
                    if model.loading {
                        ProgressView()
                    } else {
                        Picker("Bot", selection: $model.bot) {
                            ForEach(model.bots) { bot in
                                Text(verbatim: bot.name).tag(Optional(bot.id))
                            }
                        }
                    }
                    TextField("Adicionar uma nota", text: $model.note, axis: .vertical)
                        .lineLimit(2...6)
                }
                if !model.files.isEmpty || !model.texts.isEmpty {
                    Section("Conteúdo") {
                        ForEach(model.files) { file in
                            Label { Text(verbatim: file.name) } icon: {
                                if let image = file.thumbnail {
                                    Image(uiImage: image).resizable().scaledToFill()
                                        .frame(width: 32, height: 32).clipShape(.rect(cornerRadius: 6))
                                } else {
                                    Image(systemName: file.icon)
                                }
                            }
                        }
                        ForEach(model.texts, id: \.self) { Text(verbatim: $0).lineLimit(4) }
                    }
                }
                if model.queued {
                    Text("Mensagem na fila: o bot vai tratá-la depois do turno atual.")
                }
                if let error = model.error {
                    Text(verbatim: error).foregroundStyle(.red)
                }
            }
            .navigationTitle("Enviar ao Nexus")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                if model.queued {
                    ToolbarItem(placement: .confirmationAction) {
                        Button("OK") { model.close() }
                    }
                } else {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("Cancelar") { model.close() }
                    }
                    ToolbarItem(placement: .confirmationAction) {
                        if model.sending {
                            ProgressView()
                        } else {
                            Button("Enviar") { Task { await model.send() } }.disabled(!model.canSend)
                        }
                    }
                }
            }
        }
        .task { await model.start() }
    }
}
