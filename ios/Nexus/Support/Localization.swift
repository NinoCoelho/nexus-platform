// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation
import Observation

/// App language rule: the ACCOUNT language (`GET /auth/me` -> `language`)
/// > device language (first of pt/en/es in the preferences) > English.
/// Same rule as the web (`web/src/i18n`).
enum AppLanguage {
    static let supported = ["pt", "en", "es"]
    static let fallback = "en"

    /// "pt-BR", "es_MX", "en-US" -> "pt" | "es" | "en"; qualquer outro -> nil.
    static func short(_ identifier: String) -> String? {
        let head = identifier.lowercased().split(whereSeparator: { $0 == "-" || $0 == "_" }).first
        guard let head, supported.contains(String(head)) else { return nil }
        return String(head)
    }

    /// account (may be nil = follow the device) › device › English.
    static func resolve(account: String?, preferred: [String]) -> String {
        if let account, let code = short(account) { return code }
        for id in preferred {
            if let code = short(id) { return code }
        }
        return fallback
    }

    /// Name of the `.lproj` folder in the bundle (the catalog has pt-BR, en, es).
    static func lproj(_ code: String) -> String { code == "pt" ? "pt-BR" : code }

    /// Locale used for dates, numbers and currency.
    static func locale(_ code: String) -> Locale {
        switch code {
        case "pt": return Locale(identifier: "pt_BR")
        case "es": return Locale(identifier: "es_419")
        default: return Locale(identifier: "en_US")
        }
    }
}

/// Holds the resolved language. `ServerStore` updates the account after
/// `/auth/me`; the root applies `.environment(\.locale, languages.locale)`.
/// Strings built in code go through `L10n.tr`, which reads from here.
@Observable
final class LanguageStore {
    static let shared = LanguageStore()

    private static let accountKey = "nexus.platform.accountLanguage.v1"

    /// "pt" | "en" | "es" — already resolved.
    private(set) var code: String
    /// Account language; nil = follow the device.
    private(set) var account: String?

    @ObservationIgnored private let defaults: UserDefaults
    @ObservationIgnored private let preferred: () -> [String]

    init(defaults: UserDefaults = .standard, preferred: @escaping () -> [String] = { Locale.preferredLanguages }) {
        self.defaults = defaults
        self.preferred = preferred
        let stored = defaults.string(forKey: Self.accountKey)
        self.account = stored
        self.code = AppLanguage.resolve(account: stored, preferred: preferred())
    }

    var locale: Locale { AppLanguage.locale(code) }

    /// Bundle of the resolved language (for strings built in code).
    var bundle: Bundle {
        let main = Bundle(for: LanguageStore.self)
        guard let path = main.path(forResource: AppLanguage.lproj(code), ofType: "lproj"),
              let b = Bundle(path: path) else { return main }
        return b
    }

    /// Updates the account language (nil = follow the device) and persists it.
    func setAccount(_ language: String?) {
        let clean = language.flatMap(AppLanguage.short)
        account = clean
        if let clean { defaults.set(clean, forKey: Self.accountKey) } else { defaults.removeObject(forKey: Self.accountKey) }
        refresh()
    }

    /// Re-evaluates after the device language changes.
    func refresh() {
        let next = AppLanguage.resolve(account: account, preferred: preferred())
        if next != code { code = next }
    }
}

/// Strings built in code (errors, accessible labels, conditional
/// values) — same catalog and same language as the SwiftUI literals.
enum L10n {
    static func tr(_ value: String.LocalizationValue) -> String {
        let store = LanguageStore.shared
        return String(localized: value, bundle: store.bundle, locale: store.locale)
    }
}
