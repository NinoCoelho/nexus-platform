// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI

/// First use / revoked session / "add server": connect the device. There is no password on the phone:
/// access comes from a QR generated on the web (after the user confirms their password there)
/// or, when the server has it, from Entra ID (Microsoft) sign-in.
struct LoginView: View {
    @Environment(ServerStore.self) private var servers
    @Environment(\.dismiss) private var dismiss
    /// Presented over a working session to add another server (shows Cancel, closes on success).
    var adding = false

    @State private var serverText = ""
    @State private var checking = false
    @State private var entra: AuthClient.OidcStatus?
    @State private var entraServer: URL?

    @State private var scanning = false
    @State private var busy = false
    @State private var error: String?
    @State private var cameraDenied = false

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                Spacer(minLength: 56)
                Image("LaunchMark")
                    .resizable().scaledToFit()
                    .frame(width: 44, height: 44)
                    .padding(.bottom, 20)
                    .accessibilityHidden(true)
                Text(adding ? "Adicionar\nservidor" : "Conectar o\naparelho")
                    .font(Theme.display(38))
                    .foregroundStyle(Theme.ink)
                    .padding(.bottom, 10)
                Text("No computador, abra o Nexus em Configurações › Dispositivos › Conectar iPhone e confirme sua senha. Depois leia o QR que aparecer.")
                    .font(Theme.reading(17))
                    .foregroundStyle(Theme.inkSecondary)
                    .padding(.bottom, 32)

                if servers.sessionExpired {
                    notice("Este aparelho foi desconectado. Leia um novo QR para continuar.")
                        .padding(.bottom, 20)
                }

                if let error {
                    Text(error)
                        .font(.footnote)
                        .foregroundStyle(Theme.danger)
                        .padding(.bottom, 14)
                        .accessibilityIdentifier("login-error")
                }
                if cameraDenied {
                    Button("Abrir Ajustes") {
                        if let url = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(url) }
                    }
                    .font(.footnote.weight(.semibold))
                    .padding(.bottom, 14)
                }

                Button {
                    Task { await startScan() }
                } label: {
                    HStack(spacing: 8) {
                        if busy { ProgressView().tint(Theme.onPrimary) } else { Image(systemName: "qrcode.viewfinder") }
                        Text(busy ? L10n.tr("Conectando…") : L10n.tr("Escanear QR"))
                    }
                    .font(.body.weight(.semibold))
                    .frame(maxWidth: .infinity, minHeight: 50)
                    .foregroundStyle(Theme.onPrimary)
                    .background(Theme.ink.opacity(busy ? 0.35 : 1), in: RoundedRectangle(cornerRadius: 10))
                }
                .disabled(busy)
                .accessibilityIdentifier("scan-qr")

                Text("Não há senha neste app: o acesso vem do QR e pode ser revogado a qualquer momento no computador.")
                    .font(.footnote)
                    .foregroundStyle(Theme.subtleText)
                    .padding(.top, 16)

                entraSection
                savedServersSection

                if adding {
                    Button("Cancelar") { dismiss() }
                        .font(.body.weight(.semibold))
                        .frame(maxWidth: .infinity)
                        .padding(.top, 24)
                }
                Spacer(minLength: 32)
            }
            .padding(.horizontal, 28)
        }
        .background(Theme.background.ignoresSafeArea())
        .fullScreenCover(isPresented: $scanning) { scanner }
        .onAppear {
            debugAutoConnect()
            // Reconnecting a known server: the address is already known, so check Entra right away.
            if !adding, servers.sessionExpired, let url = servers.profile?.serverURL {
                serverText = url.absoluteString
                Task { await checkServer() }
            }
        }
    }

    // MARK: - Entra ID

    private var entraSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("ou entre com a Microsoft")
                .font(.footnote.weight(.semibold))
                .foregroundStyle(Theme.subtleText)
                .padding(.top, 28)
            HStack(spacing: 8) {
                TextField("Endereço do servidor", text: $serverText)
                    .textContentType(.URL)
                    .keyboardType(.URL)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .submitLabel(.go)
                    .onSubmit { Task { await checkServer() } }
                    .onChange(of: serverText) { _, _ in entra = nil; entraServer = nil }
                    .padding(12)
                    .background(Theme.panel, in: RoundedRectangle(cornerRadius: 10))
                    .accessibilityIdentifier("server-address")
                Button {
                    Task { await checkServer() }
                } label: {
                    if checking { ProgressView() } else { Image(systemName: "arrow.right.circle.fill").font(.title2) }
                }
                .tint(Theme.accent)
                .disabled(checking || serverText.trimmingCharacters(in: .whitespaces).isEmpty)
                .accessibilityLabel(Text("Verificar servidor"))
            }
            if let entra, let entraServer {
                if entra.enabled {
                    Button {
                        Task { await signInWithEntra(entraServer) }
                    } label: {
                        HStack(spacing: 8) {
                            Image(systemName: "person.badge.key")
                            Text(entra.label.isEmpty ? L10n.tr("Entrar com Microsoft") : L10n.tr("Entrar com \(entra.label)"))
                        }
                        .font(.body.weight(.semibold))
                        .frame(maxWidth: .infinity, minHeight: 50)
                        .foregroundStyle(Theme.ink)
                        .overlay(RoundedRectangle(cornerRadius: 10).stroke(Theme.ink.opacity(0.5)))
                    }
                    .disabled(busy)
                    .accessibilityIdentifier("entra-login")
                } else {
                    Text("Este servidor não tem login Microsoft ativo. Use o QR.")
                        .font(.footnote)
                        .foregroundStyle(Theme.subtleText)
                }
            }
        }
    }

    /// Other saved servers: lets the user leave a server whose session expired.
    @ViewBuilder
    private var savedServersSection: some View {
        let others = servers.profiles.filter { $0.id != servers.activeID }
        if !adding, !others.isEmpty {
            VStack(alignment: .leading, spacing: 8) {
                Text("Servidores salvos")
                    .font(.footnote.weight(.semibold))
                    .foregroundStyle(Theme.subtleText)
                    .padding(.top, 28)
                ForEach(others) { p in
                    Button {
                        Task { await servers.switchTo(p.id) }
                    } label: {
                        HStack {
                            VStack(alignment: .leading) {
                                Text(p.name).font(.body.weight(.semibold))
                                Text(p.email).font(.footnote).foregroundStyle(Theme.subtleText)
                            }
                            Spacer()
                            Image(systemName: "chevron.right").foregroundStyle(Theme.subtleText)
                        }
                        .padding(12)
                        .background(Theme.panel, in: RoundedRectangle(cornerRadius: 10))
                    }
                    .buttonStyle(.plain)
                }
            }
        }
    }

    // MARK: - Pieces

    private var scanner: some View {
        ZStack(alignment: .top) {
            QRScannerView { text in
                scanning = false
                Task { await connect(text) }
            }
            .ignoresSafeArea()
            VStack(spacing: 6) {
                Text("Aponte para o QR")
                    .font(.headline)
                Text("Ele aparece no computador, depois de você confirmar a senha.")
                    .font(.footnote)
            }
            .foregroundStyle(.white)
            .multilineTextAlignment(.center)
            .padding(.horizontal, 24).padding(.vertical, 14)
            .background(.black.opacity(0.55), in: RoundedRectangle(cornerRadius: 12))
            .padding(.top, 60)
            VStack {
                Spacer()
                Button("Cancelar") { scanning = false }
                    .font(.body.weight(.semibold))
                    .foregroundStyle(.white)
                    .padding(.horizontal, 28).padding(.vertical, 12)
                    .background(.black.opacity(0.55), in: Capsule())
                    .padding(.bottom, 40)
            }
        }
        .background(Color.black.ignoresSafeArea())
    }

    private func notice(_ text: LocalizedStringKey) -> some View {
        Text(text)
            .font(.subheadline)
            .foregroundStyle(Theme.attention)
            .padding(12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Theme.attentionBackground, in: RoundedRectangle(cornerRadius: 8))
    }

    // MARK: - Actions

    private func startScan() async {
        error = nil
        cameraDenied = false
        switch await CameraAccess.request() {
        case .granted: scanning = true
        case .denied:
            cameraDenied = true
            error = L10n.tr("O Nexus precisa da câmera para ler o QR. Permita o acesso em Ajustes.")
        case .unsupported:
            error = L10n.tr("Este aparelho não consegue ler QR pela câmera.")
        }
    }

    private func checkServer() async {
        error = nil
        entra = nil
        checking = true
        defer { checking = false }
        do {
            let url = try ServerURL.normalize(serverText)
            guard let status = await servers.entraStatus(server: url) else {
                error = AuthError.unreachable("—").localizedDescription
                return
            }
            entraServer = url
            entra = status
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func signInWithEntra(_ url: URL) async {
        busy = true
        error = nil
        defer { busy = false }
        do {
            let code = try await OidcLogin.authenticate(server: url)
            try await servers.signInWithEntra(server: url, code: code, deviceName: UIDevice.current.name)
            if adding { dismiss() }
        } catch AuthError.oidcCancelled {
            // the user closed the sheet: nothing to report
        } catch {
            self.error = error.localizedDescription
        }
    }

    private func connect(_ text: String) async {
        busy = true
        error = nil
        defer { busy = false }
        do {
            try await servers.pair(scanned: text, deviceName: UIDevice.current.name)
            if adding { dismiss() }
        } catch {
            self.error = error.localizedDescription
        }
    }

    /// Debug only (the simulator has no camera): environment variables, never stored or printed.
    private func debugAutoConnect() {
        #if DEBUG
        let env = ProcessInfo.processInfo.environment
        if let link = env["NEXUS_DEBUG_PAIR_LINK"] {
            Task { await connect(link) }
        } else if let s = env["NEXUS_DEBUG_SERVER"], let e = env["NEXUS_DEBUG_EMAIL"], let p = env["NEXUS_DEBUG_PASSWORD"] {
            Task { try? await servers.signIn(server: s, email: e, password: p, remember: false) }
        }
        #endif
    }
}
