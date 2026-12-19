// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation
import Observation

/// Regra de idioma do app: idioma da CONTA (`GET /auth/me` -> `language`)
/// > idioma do aparelho (primeiro de pt/en/es nas preferências) > inglês.
/// Mesma regra do web (`web/src/i18n`).
enum AppLanguage {
    static let supported = ["pt", "en", "es"]
    static let fallback = "en"

    /// "pt-BR", "es_MX", "en-US" -> "pt" | "es" | "en"; qualquer outro -> nil.
    static func short(_ identifier: String) -> String? {
        let head = identifier.lowercased().split(whereSeparator: { $0 == "-" || $0 == "_" }).first
        guard let head, supported.contains(String(head)) else { return nil }
        return String(head)
    }

    /// conta (pode ser nil = seguir o aparelho) › aparelho › inglês.
    static func resolve(account: String?, preferred: [String]) -> String {
        if let account, let code = short(account) { return code }
        for id in preferred {
            if let code = short(id) { return code }
        }
        return fallback
    }

    /// Nome da pasta `.lproj` no bundle (o catálogo tem pt-BR, en, es).
    static func lproj(_ code: String) -> String { code == "pt" ? "pt-BR" : code }

    /// Locale usado em datas, números e moeda.
    static func locale(_ code: String) -> Locale {
        switch code {
        case "pt": return Locale(identifier: "pt_BR")
        case "es": return Locale(identifier: "es_419")
        default: return Locale(identifier: "en_US")
        }
    }
}

/// Guarda o idioma resolvido. `ServerStore` atualiza a conta depois de
/// `/auth/me`; a raiz aplica `.environment(\.locale, languages.locale)`.
/// Strings montadas em código passam por `L10n.tr`, que lê daqui.
@Observable
final class LanguageStore {
    static let shared = LanguageStore()

    private static let accountKey = "nexus.platform.accountLanguage.v1"

    /// "pt" | "en" | "es" — já resolvido.
    private(set) var code: String
    /// Idioma da conta; nil = seguir o aparelho.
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

    /// Bundle da língua resolvida (para strings montadas em código).
    var bundle: Bundle {
        let main = Bundle(for: LanguageStore.self)
        guard let path = main.path(forResource: AppLanguage.lproj(code), ofType: "lproj"),
              let b = Bundle(path: path) else { return main }
        return b
    }

    /// Atualiza o idioma da conta (nil = seguir o aparelho) e persiste.
    func setAccount(_ language: String?) {
        let clean = language.flatMap(AppLanguage.short)
        account = clean
        if let clean { defaults.set(clean, forKey: Self.accountKey) } else { defaults.removeObject(forKey: Self.accountKey) }
        refresh()
    }

    /// Reavalia depois de mudar o idioma do aparelho.
    func refresh() {
        let next = AppLanguage.resolve(account: account, preferred: preferred())
        if next != code { code = next }
    }
}

/// Strings montadas em código (erros, rótulos acessíveis, valores
/// condicionais) — mesmo catálogo e mesmo idioma dos literais do SwiftUI.
enum L10n {
    static func tr(_ value: String.LocalizationValue) -> String {
        let store = LanguageStore.shared
        return String(localized: value, bundle: store.bundle, locale: store.locale)
    }
}
