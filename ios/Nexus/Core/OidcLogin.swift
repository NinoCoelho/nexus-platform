// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import AuthenticationServices
import UIKit

/// "Sign in with Microsoft" (Entra ID) through the gateway: the browser sheet opens
/// `<server>/auth/oidc/login?client=ios`, the gateway runs Authorization Code + PKCE
/// with the IdP and finally redirects to `nexusplatform-mobile://oidc?code=…`
/// (single-use handoff code, 60 s). The platform JWT never travels in a URL.
enum OidcLogin {
    static func loginURL(server: URL) -> URL? {
        var c = URLComponents(url: server.appendingPathComponent("auth/oidc/login"), resolvingAgainstBaseURL: false)
        c?.queryItems = [URLQueryItem(name: "client", value: "ios")]
        return c?.url
    }

    /// `nexusplatform-mobile://oidc?code=…|error=…` → handoff code. Anything else is rejected.
    static func parseCallback(_ url: URL) throws -> String {
        guard let c = URLComponents(url: url, resolvingAgainstBaseURL: false),
              c.scheme?.lowercased() == PairingLink.scheme, c.host?.lowercased() == "oidc"
        else { throw AuthError.oidcFailed("callback") }
        let items = c.queryItems ?? []
        if let err = items.first(where: { $0.name == "error" })?.value, !err.isEmpty {
            throw AuthError.oidcFailed(err)
        }
        guard let code = items.first(where: { $0.name == "code" })?.value, !code.isEmpty else {
            throw AuthError.oidcFailed("callback")
        }
        return code
    }

    /// Opens the browser sheet and returns the handoff code.
    @MainActor
    static func authenticate(server: URL) async throws -> String {
        guard let url = loginURL(server: server) else { throw AuthError.malformed }
        let anchor = PresentationAnchor()
        return try await withCheckedThrowingContinuation { cont in
            let session = ASWebAuthenticationSession(url: url, callbackURLScheme: PairingLink.scheme) { callback, error in
                if let error {
                    if (error as? ASWebAuthenticationSessionError)?.code == .canceledLogin {
                        cont.resume(throwing: AuthError.oidcCancelled)
                    } else {
                        cont.resume(throwing: AuthError.oidcFailed("browser"))
                    }
                    return
                }
                guard let callback else { cont.resume(throwing: AuthError.oidcFailed("callback")); return }
                do { cont.resume(returning: try parseCallback(callback)) } catch { cont.resume(throwing: error) }
            }
            session.presentationContextProvider = anchor
            // Shares the Safari session: companies with Entra SSO sign in without retyping.
            session.prefersEphemeralWebBrowserSession = false
            // The session only keeps a weak reference to the provider: keep it alive until the callback.
            objc_setAssociatedObject(session, &Self.anchorKey, anchor, .OBJC_ASSOCIATION_RETAIN)
            if !session.start() { cont.resume(throwing: AuthError.oidcFailed("browser")) }
        }
    }

    nonisolated(unsafe) private static var anchorKey: UInt8 = 0

    private final class PresentationAnchor: NSObject, ASWebAuthenticationPresentationContextProviding {
        func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor {
            let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
            return scenes.flatMap(\.windows).first(where: \.isKeyWindow) ?? ASPresentationAnchor()
        }
    }
}
