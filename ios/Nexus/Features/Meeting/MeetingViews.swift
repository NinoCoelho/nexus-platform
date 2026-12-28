// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

/// Meetings sheet: the filed ones and the entry to record a new one.
struct MeetingsView: View {
    @Environment(ServerStore.self) private var servers
    @Environment(MeetingSession.self) private var session
    @Environment(\.dismiss) private var dismiss

    @State private var meetings: [MeetingSummary] = []
    @State private var error: String?
    @State private var loading = true
    @State private var recording = false
    @State private var askConsent = false

    static let consentKey = "nexus.platform.meetingConsent.v1"

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Button(action: newMeeting) {
                        Label(session.isBusy ? L10n.tr("Voltar à gravação") : L10n.tr("Nova reunião"), systemImage: "record.circle")
                            .font(.headline)
                    }
                    .tint(session.isRecording ? .red : Theme.accent)
                }
                .listRowBackground(Theme.panel)
                Section {
                    if let error {
                        Text(error).foregroundStyle(.red)
                    } else if meetings.isEmpty {
                        if loading { ProgressView() } else { Text("Nenhuma reunião ainda.").foregroundStyle(Theme.subtleText) }
                    }
                    ForEach(meetings) { m in
                        NavigationLink(value: m.id) { row(m) }
                    }
                }
                .listRowBackground(Theme.panel)
            }
            .scrollContentBackground(.hidden)
            .background(Theme.background)
            .navigationTitle("Reuniões")
            .navigationDestination(for: String.self) { MeetingDetailView(id: $0) }
            .navigationDestination(isPresented: $recording) { MeetingLiveView() }
            .toolbar {
                ToolbarItem(placement: .confirmationAction) { Button("Fechar") { dismiss() } }
            }
            .refreshable { await load() }
            // Reloads when a meeting ends.
            .task(id: session.phase == .done) { await load() }
            .onAppear { if session.isBusy { recording = true } }
            .alert("Consentimento para gravar", isPresented: $askConsent) {
                Button("Entendi e concordo") {
                    UserDefaults.standard.set(true, forKey: Self.consentKey)
                    recording = true
                }
                Button("Cancelar", role: .cancel) {}
            } message: {
                Text("Antes de gravar, avise todos os participantes e obtenha o consentimento deles quando a lei exigir. O áudio é enviado ao seu servidor Nexus para transcrição (que pode usar o serviço configurado pelo administrador), e a transcrição e o relatório ficam no seu cofre.")
            }
        }
    }

    private func row(_ m: MeetingSummary) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(m.title).foregroundStyle(Theme.ink)
            Text(verbatim: [m.started.map { String($0.prefix(16)).replacingOccurrences(of: "T", with: " ") },
                            m.durationS.flatMap { $0 > 0 ? "\(max(1, Int($0) / 60)) min" : nil },
                            m.topic].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · "))
                .font(.caption)
                .foregroundStyle(Theme.subtleText)
                .lineLimit(1)
        }
    }

    private func newMeeting() {
        if session.phase == .done { session.reset() }
        if session.isBusy || UserDefaults.standard.bool(forKey: Self.consentKey) { recording = true } else { askConsent = true }
    }

    private func load() async {
        guard let client = servers.client else { return }
        do {
            meetings = try await client.meetings()
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
        loading = false
    }
}

/// Setup, live transcript and insight cards, then the report.
struct MeetingLiveView: View {
    @Environment(ServerStore.self) private var servers
    @Environment(MeetingSession.self) private var session

    @State private var title = ""
    @State private var language = "auto"
    @State private var confirmStop = false

    var body: some View {
        Group {
            if session.phase == .idle { setup } else { live }
        }
        .background(Theme.background)
        .navigationTitle("Reunião")
        .navigationBarTitleDisplayMode(.inline)
    }

    private var setup: some View {
        Form {
            Section {
                TextField("Título (opcional)", text: $title)
                Picker("Idioma da reunião", selection: $language) {
                    Text("Detectar").tag("auto")
                    Text(verbatim: "Português").tag("pt")
                    Text(verbatim: "English").tag("en")
                    Text(verbatim: "Español").tag("es")
                }
            } footer: {
                Text("Avise os participantes de que a reunião será gravada.")
            }
            if let message = session.message {
                Section {
                    Text(message).foregroundStyle(.red)
                    if session.permissionDenied {
                        Button("Abrir os Ajustes") { VoiceMemoButton.openSettings() }
                    }
                }
            }
            Section {
                Button {
                    guard let client = servers.client else { return }
                    Task { await session.start(client: client, title: title, language: language) }
                } label: {
                    Label("Começar a gravar", systemImage: "mic.fill")
                }
                .tint(Theme.accent)
            }
        }
        .scrollContentBackground(.hidden)
    }

    private var live: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 10) {
                    if let message = session.message {
                        Text(message).font(.subheadline).foregroundStyle(Theme.inkSecondary)
                    }
                    if session.phase == .done, let id = session.meetingID {
                        NavigationLink(value: id) {
                            Label(session.reportReady ? L10n.tr("Ver relatório") : L10n.tr("Ver reunião"), systemImage: "doc.text")
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(Theme.accent)
                    }
                    if !session.topic.isEmpty {
                        Text(session.topic).font(Theme.reading(19, weight: .semibold))
                    }
                    ForEach(session.cards) { card in
                        VStack(alignment: .leading, spacing: 4) {
                            Text(card.title).font(.subheadline.weight(.semibold))
                            Text(card.body).font(.subheadline).foregroundStyle(Theme.inkSecondary)
                        }
                        .padding(12)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(Theme.panel, in: RoundedRectangle(cornerRadius: 10))
                    }
                    if !session.lines.isEmpty { Divider() }
                    ForEach(session.lines) { line in
                        HStack(alignment: .firstTextBaseline, spacing: 8) {
                            Text(verbatim: String(format: "%d:%02d", Int(line.at) / 60, Int(line.at) % 60))
                                .font(.caption.monospacedDigit())
                                .foregroundStyle(Theme.subtleText)
                            Text(line.text).textSelection(.enabled)
                        }
                        .id(line.id)
                    }
                }
                .padding()
            }
            .onChange(of: session.lines.count) { _, count in
                if count > 0 { proxy.scrollTo(count - 1, anchor: .bottom) }
            }
        }
        .safeAreaInset(edge: .bottom) { bar }
    }

    @ViewBuilder
    private var bar: some View {
        if session.phase != .done {
            HStack(spacing: 10) {
                switch session.phase {
                case .connecting:
                    ProgressView()
                    Text("Conectando…")
                    Spacer()
                    Button("Cancelar") { session.stop() }
                case .live:
                    if session.paused {
                        Image(systemName: "pause.circle.fill").foregroundStyle(.orange)
                        Text("Pausada")
                    } else {
                        RecordingPulseDot()
                        if let start = session.startedAt { Text(start, style: .timer).monospacedDigit() }
                        RecordingBars()
                    }
                    Spacer()
                    if session.paused { Button("Continuar") { session.resumeIfNeeded() } }
                    Button("Encerrar", role: .destructive) { confirmStop = true }
                        .buttonStyle(.borderedProminent)
                        .tint(.red)
                default:
                    ProgressView()
                    Text(session.writingReport ? L10n.tr("Gerando o relatório (pode levar até 15 minutos)…") : L10n.tr("Finalizando…"))
                        .font(.subheadline)
                    Spacer()
                }
            }
            .padding()
            .background(.bar)
            .confirmationDialog("Encerrar a reunião?", isPresented: $confirmStop, titleVisibility: .visible) {
                Button("Encerrar e gerar relatório", role: .destructive) { session.stop() }
                Button("Cancelar", role: .cancel) {}
            }
        }
    }
}

/// A filed meeting: report, action items and transcript.
struct MeetingDetailView: View {
    let id: String

    @Environment(ServerStore.self) private var servers
    @State private var detail: MeetingDetail?
    @State private var error: String?

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                if let detail {
                    Text(detail.title).font(Theme.reading(24, weight: .semibold))
                    if let note = detail.note, !note.isEmpty {
                        MarkdownText(markdown: note)
                    } else {
                        Text("O relatório ainda não está pronto. Puxe para atualizar.")
                            .foregroundStyle(Theme.subtleText)
                    }
                    if let actions = detail.actions, !actions.isEmpty { MarkdownText(markdown: actions) }
                    if let transcript = detail.transcript, !transcript.isEmpty {
                        DisclosureGroup("Transcrição") {
                            MarkdownText(markdown: transcript).padding(.top, 8)
                        }
                    }
                } else if let error {
                    Text(error).foregroundStyle(.red)
                } else {
                    ProgressView()
                }
            }
            .padding()
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .background(Theme.background)
        .navigationBarTitleDisplayMode(.inline)
        .refreshable { await load() }
        .task { await load() }
    }

    private func load() async {
        guard let client = servers.client else { return }
        do {
            detail = try await client.meeting(id)
            error = nil
        } catch {
            self.error = error.localizedDescription
        }
    }
}

/// Shown over the tabs while a meeting runs with the sheet closed.
struct MeetingBanner: View {
    @Environment(MeetingSession.self) private var session

    var body: some View {
        if session.isBusy {
            Button { session.presented = true } label: {
                HStack(spacing: 8) {
                    if session.isRecording { RecordingPulseDot() } else { ProgressView() }
                    Text(session.isRecording ? L10n.tr("Gravando reunião") : L10n.tr("Finalizando reunião"))
                        .font(.footnote.weight(.semibold))
                    Spacer()
                    Image(systemName: "chevron.up")
                }
                .padding(.horizontal, 16)
                .padding(.vertical, 8)
                .background(Theme.panel)
            }
            .buttonStyle(.plain)
        }
    }
}
