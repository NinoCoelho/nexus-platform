import SwiftUI

/// Primeiro uso / sessão expirada: "Conectar ao servidor". Endereço +
/// e-mail + senha -> `/auth/login` -> token no Keychain.
struct LoginView: View {
    @Environment(ServerStore.self) private var servers

    @State private var server = ""
    @State private var email = ""
    @State private var password = ""
    @State private var remember = false
    @State private var busy = false
    @State private var error: String?
    @FocusState private var focus: Field?

    private enum Field { case server, email, password }

    private var canSubmit: Bool {
        !busy && !server.trimmingCharacters(in: .whitespaces).isEmpty
            && !email.trimmingCharacters(in: .whitespaces).isEmpty && !password.isEmpty
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                Spacer(minLength: 56)
                Image("LaunchMark")
                    .resizable().scaledToFit()
                    .frame(width: 44, height: 44)
                    .padding(.bottom, 20)
                    .accessibilityHidden(true)
                Text("Conectar ao\nservidor")
                    .font(Theme.display(38))
                    .foregroundStyle(Theme.ink)
                    .padding(.bottom, 10)
                Text("Entre com a conta que você usa no navegador. O endereço é o mesmo do seu Nexus.")
                    .font(Theme.reading(17))
                    .foregroundStyle(Theme.inkSecondary)
                    .padding(.bottom, 32)

                if servers.sessionExpired {
                    notice("Sua sessão expirou. Entre novamente para continuar.")
                        .padding(.bottom, 20)
                }

                VStack(alignment: .leading, spacing: 22) {
                    field("Servidor") {
                        TextField("", text: $server, prompt: Text("https://nexus.suaempresa.com.br").foregroundColor(Theme.subtleText.opacity(0.6)))
                            .textContentType(.URL)
                            .keyboardType(.URL)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                            .focused($focus, equals: .server)
                            .submitLabel(.next)
                            .onSubmit { focus = .email }
                    }
                    field("E-mail") {
                        TextField("", text: $email, prompt: Text("voce@empresa.com.br").foregroundColor(Theme.subtleText.opacity(0.6)))
                            .textContentType(.username)
                            .keyboardType(.emailAddress)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                            .focused($focus, equals: .email)
                            .submitLabel(.next)
                            .onSubmit { focus = .password }
                    }
                    field("Senha") {
                        SecureField("", text: $password, prompt: Text("Sua senha").foregroundColor(Theme.subtleText.opacity(0.6)))
                            .textContentType(.password)
                            .focused($focus, equals: .password)
                            .submitLabel(.go)
                            .onSubmit { Task { await submit() } }
                    }
                }

                Toggle(isOn: $remember) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Manter conectado").font(.subheadline.weight(.medium))
                        Text("Guarda a senha no Keychain deste aparelho para renovar a sessão sozinho quando ela expirar.")
                            .font(.footnote).foregroundStyle(Theme.subtleText)
                    }
                }
                .tint(Theme.accent)
                .padding(.top, 26)

                if let error {
                    Text(error)
                        .font(.footnote)
                        .foregroundStyle(Theme.danger)
                        .padding(.top, 18)
                        .accessibilityIdentifier("login-error")
                }

                Button {
                    Task { await submit() }
                } label: {
                    HStack(spacing: 8) {
                        if busy { ProgressView().tint(Theme.onPrimary) }
                        Text(busy ? L10n.tr("Conectando…") : L10n.tr("Entrar"))
                    }
                    .font(.body.weight(.semibold))
                    .frame(maxWidth: .infinity, minHeight: 50)
                    .foregroundStyle(Theme.onPrimary)
                    .background(Theme.ink.opacity(canSubmit ? 1 : 0.35), in: RoundedRectangle(cornerRadius: 10))
                }
                .disabled(!canSubmit)
                .padding(.top, 28)

                Text("Suas credenciais só vão para o servidor informado.")
                    .font(.footnote)
                    .foregroundStyle(Theme.subtleText)
                    .padding(.top, 16)
                Spacer(minLength: 32)
            }
            .padding(.horizontal, 28)
        }
        .scrollDismissesKeyboard(.interactively)
        .background(Theme.background.ignoresSafeArea())
        .onAppear(perform: prefill)
    }

    // MARK: - Pieces

    private func field<Content: View>(_ label: LocalizedStringKey, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(label).textCase(.uppercase)
                .font(.caption.weight(.semibold))
                .tracking(0.8)
                .foregroundStyle(Theme.subtleText)
            content()
                .font(.body)
                .foregroundStyle(Theme.ink)
                .tint(Theme.accent)
                .padding(.bottom, 8)
                .overlay(alignment: .bottom) { Rectangle().fill(Theme.borderStrong).frame(height: 1) }
        }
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

    private func prefill() {
        if let p = servers.profile {
            if server.isEmpty { server = p.serverURL.absoluteString }
            if email.isEmpty { email = p.email }
            remember = servers.rememberPassword
        }
        #if DEBUG
        // Só Debug: variáveis de ambiente do simulador (nunca gravadas nem impressas).
        let env = ProcessInfo.processInfo.environment
        if let s = env["NEXUS_DEBUG_SERVER"], let e = env["NEXUS_DEBUG_EMAIL"], let p = env["NEXUS_DEBUG_PASSWORD"] {
            server = s; email = e; password = p
            Task { await submit() }
        }
        #endif
    }

    private func submit() async {
        guard canSubmit else { return }
        busy = true
        error = nil
        defer { busy = false }
        do {
            try await servers.signIn(server: server, email: email, password: password, remember: remember)
            password = ""
        } catch {
            self.error = error.localizedDescription
        }
    }
}
