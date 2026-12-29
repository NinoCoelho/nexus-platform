// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI
import UIKit
import UniformTypeIdentifiers

/// Queue, staged files, the draft and its buttons, floating over the transcript.
struct ChatComposer: View {
    let model: ChatSessionModel
    let options: ChatOptions
    let client: NexusClient?

    @State private var input = ""
    @State private var staged: [StagedAttachment] = []
    @State private var showCamera = false
    @State private var showLibrary = false
    @State private var showFiles = false
    @State private var height: CGFloat = 22
    @State private var focused = false
    @State private var sent = 0
    @StateObject private var recorder = VoiceMemoRecorder()

    private var running: Bool { model.running }
    private var hasContent: Bool {
        !input.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !staged.isEmpty
    }

    var body: some View {
        VStack(alignment: .leading, spacing: Theme.Space.s) {
            if recorder.recording {
                RecordingIndicator(elapsed: recorder.elapsed)
                    .padding(Theme.Space.s)
                    .glassEffect(.regular, in: Capsule())
            }
            if !model.state.queued.isEmpty { queue }
            if !staged.isEmpty { stagedStrip }
            if let summary = options.summary {
                Text(verbatim: summary)
                    .font(.caption.weight(.medium))
                    .foregroundStyle(Theme.accent)
                    .padding(.horizontal, 10).padding(.vertical, Theme.Space.xs)
                    .glassEffect(.regular, in: Capsule())
                    .accessibilityHidden(true)
            }
            GlassEffectContainer(spacing: Theme.Space.s) {
                HStack(alignment: .bottom, spacing: Theme.Space.s) {
                    attachMenu
                    field
                    trailing
                }
            }
        }
        .padding(.horizontal, Theme.Space.m)
        .padding(.bottom, Theme.Space.s)
        .frame(maxWidth: Theme.Size.readingWidth)
        .frame(maxWidth: .infinity)
        .animation(.snappy, value: recorder.recording)
        .sensoryFeedback(.impact(weight: .light), trigger: sent)
        .onChange(of: model.draft) { _, draft in
            guard let draft else { return }
            input = draft.text
            staged = draft.staged
        }
        .sheet(isPresented: $showCamera) {
            CameraPicker { data in stage(name: nil, data: data) } onCancel: {}
                .ignoresSafeArea()
        }
        .sheet(isPresented: $showLibrary) {
            PhotoLibraryPicker { medias in
                for media in medias { stage(name: media.name, data: media.data) }
            } onOversized: { name in
                model.report(L10n.tr("\"\(name)\" é grande demais para anexar (limite ~300 MB)."))
            } onCancel: {}
                .ignoresSafeArea()
        }
        .fileImporter(isPresented: $showFiles, allowedContentTypes: [.item], allowsMultipleSelection: true) {
            importFiles($0)
        }
    }

    private var field: some View {
        HStack(alignment: .bottom, spacing: 0) {
            ComposerTextView(
                text: $input,
                placeholder: recorder.recording ? L10n.tr("Gravando…")
                    : running ? L10n.tr("Enfileirar uma mensagem…") : L10n.tr("Mensagem"),
                disabled: model.pending != nil || recorder.recording,
                onPasteAttachment: { paste(fromMenu: false) },
                onHeightChange: { height = $0 },
                onFocusChange: { focused = $0 }
            )
            // A flexible width is what makes the draft wrap.
            .frame(maxWidth: .infinity, alignment: .leading)
            .frame(height: height)
            .padding(.vertical, 11)
            .padding(.leading, 16)
            ChatOptionsMenu(options: options, sessionID: model.sessionID, client: client)
        }
        .glassEffect(.regular.interactive(), in: RoundedRectangle(cornerRadius: 22))
        .overlay {
            RoundedRectangle(cornerRadius: 22)
                .stroke(Theme.accent.opacity(focused ? 0.45 : 0), lineWidth: 1)
                .allowsHitTesting(false)
        }
        .animation(.snappy, value: height)
    }

    /// Stop while a turn runs, send (or queue) once there is a draft, else the mic.
    @ViewBuilder
    private var trailing: some View {
        if running {
            Button { model.stop() } label: { circle("stop.fill") }
                .buttonStyle(.glass)
                .buttonBorderShape(.circle)
                .tint(Theme.danger)
                .keyboardShortcut(".")
                .accessibilityLabel("Parar")
        }
        if hasContent {
            Button { send() } label: { circle(running ? "text.badge.plus" : "arrow.up") }
                .buttonStyle(.glassProminent)
                .buttonBorderShape(.circle)
                .tint(Theme.accent)
                .keyboardShortcut(.return, modifiers: .command)
                .accessibilityLabel(running ? L10n.tr("Enfileirar mensagem") : L10n.tr("Enviar mensagem"))
        } else if !running {
            VoiceMemoButton(
                recorder: recorder,
                disabled: model.pending != nil || model.uploading,
                onSend: { name, data in
                    stage(name: name, data: data)
                    send()
                }
            )
            .frame(width: 44, height: 44)
            .glassEffect(.regular.interactive(), in: Circle())
        }
    }

    private func circle(_ icon: String) -> some View {
        Image(systemName: icon)
            .font(.body.weight(.semibold))
            .frame(width: 22, height: 30)
    }

    private var attachMenu: some View {
        Menu {
            Button { showCamera = true } label: { Label("Tirar foto", systemImage: "camera") }
            Button { showLibrary = true } label: { Label("Fototeca", systemImage: "photo") }
            Button { paste(fromMenu: true) } label: { Label("Colar", systemImage: "doc.on.clipboard") }
            Button { showFiles = true } label: { Label("Arquivos…", systemImage: "folder") }
        } label: {
            Image(systemName: "plus")
                .font(.body.weight(.semibold))
                .foregroundStyle(Theme.ink)
                .frame(width: 44, height: 44)
                .contentShape(Circle())
        }
        .glassEffect(.regular.interactive(), in: Circle())
        .disabled(model.pending != nil || model.uploading)
        .accessibilityLabel("Anexar")
    }

    private var queue: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 6) {
                ForEach(model.state.queued) { item in
                    HStack(spacing: Theme.Space.xs) {
                        Image(systemName: "clock").font(.caption2)
                        Text(item.text).font(.footnote).lineLimit(1).frame(maxWidth: 200)
                        Button { model.removeQueued(item.id) } label: {
                            Image(systemName: "xmark.circle.fill")
                                .frame(width: Theme.Size.compactTarget, height: Theme.Size.compactTarget)
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("Remover da fila")
                    }
                    .padding(.leading, Theme.Space.m)
                    .glassEffect(.regular, in: Capsule())
                }
            }
        }
    }

    private var stagedStrip: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: Theme.Space.s) {
                if model.uploading {
                    ProgressView()
                    Text("Enviando…").font(.caption).foregroundStyle(Theme.subtleText)
                }
                ForEach(staged) { file in
                    HStack(spacing: Theme.Space.xs) {
                        if let thumbnail = file.thumbnail {
                            Image(uiImage: thumbnail)
                                .resizable()
                                .aspectRatio(contentMode: .fill)
                                .frame(width: 36, height: 36)
                                .clipShape(RoundedRectangle(cornerRadius: Theme.Radius.small))
                        } else {
                            Image(systemName: file.icon).font(.caption)
                        }
                        Text(file.name).font(.caption).lineLimit(1).frame(maxWidth: 90)
                        Button { staged.removeAll { $0.id == file.id } } label: {
                            Image(systemName: "xmark.circle.fill")
                                .foregroundStyle(Theme.subtleText)
                                .frame(width: Theme.Size.compactTarget, height: Theme.Size.compactTarget)
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("Remover anexo")
                    }
                    .padding(.leading, Theme.Space.s)
                    .glassEffect(.regular, in: RoundedRectangle(cornerRadius: Theme.Radius.card))
                }
            }
        }
    }

    private func send() {
        let text = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty || !staged.isEmpty else { return }
        let files = staged
        input = ""
        staged = []
        sent += 1
        model.send(text, attachments: files, options: options.turn())
    }

    private func stage(name: String?, data: Data) {
        staged.append(Staging.attachment(name: name ?? Staging.photoName(), data: data))
    }

    private func paste(fromMenu: Bool) {
        let pasteboard = UIPasteboard.general
        var attached = false
        // A mixed clipboard (image + text) stages the image and keeps the text.
        if let image = pasteboard.image, let data = image.jpegData(compressionQuality: 0.85) {
            stage(name: nil, data: data)
            attached = true
        }
        // Videos / files copied in the Files app land as item providers.
        let providers = pasteboard.itemProviders.filter {
            $0.hasItemConformingToTypeIdentifier(UTType.movie.identifier) ||
            $0.hasItemConformingToTypeIdentifier(UTType.image.identifier)
        }
        if !providers.isEmpty {
            attached = true
            Task {
                let medias = await PasteboardLoader.load(providers)
                for media in medias { stage(name: media.name, data: media.data) }
                if medias.count < providers.count {
                    model.report(L10n.tr("Alguns itens da área de transferência não puderam ser lidos."))
                }
            }
        }
        // The menu always inserts text; a paste gesture only reaches here when
        // an attachment consumed the stock insertion.
        if let text = pasteboard.string, !text.isEmpty, fromMenu || attached {
            input += (input.isEmpty ? "" : " ") + text
            return
        }
        if !attached && fromMenu { model.report(L10n.tr("A área de transferência está vazia.")) }
    }

    private func importFiles(_ result: Result<[URL], Error>) {
        guard case .success(let urls) = result else { return }
        for url in urls {
            let scoped = url.startAccessingSecurityScopedResource()
            defer { if scoped { url.stopAccessingSecurityScopedResource() } }
            if let data = try? Data(contentsOf: url) { stage(name: url.lastPathComponent, data: data) }
        }
    }
}
