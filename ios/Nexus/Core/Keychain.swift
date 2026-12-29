// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation
import Security

/// Minimal Keychain wrapper (generic password). The session token (and,
/// optionally, the password for silent renewal) lives here — never in
/// UserDefaults. `service` is a variable only so tests can use their own
/// namespace.
enum Keychain {
    nonisolated(unsafe) static var service = "br.com.opex.nexus-platform.session"

    @discardableResult
    static func set(_ data: Data, account: String) -> Bool {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        let attrs: [String: Any] = [kSecValueData as String: data]
        let status = SecItemUpdate(query as CFDictionary, attrs as CFDictionary)
        if status == errSecItemNotFound {
            var add = query
            add[kSecValueData as String] = data
            add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
            add[kSecAttrAccessGroup as String] = AppGroup.id
            var added = SecItemAdd(add as CFDictionary, nil)
            if added == errSecMissingEntitlement {
                // A build signed without the App Group still keeps its own session.
                add[kSecAttrAccessGroup as String] = nil
                added = SecItemAdd(add as CFDictionary, nil)
            }
            return added == errSecSuccess
        }
        return status == errSecSuccess
    }

    @discardableResult
    static func set(_ string: String, account: String) -> Bool {
        set(Data(string.utf8), account: account)
    }

    static func get(account: String) -> Data? {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var result: AnyObject?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        guard status == errSecSuccess else { return nil }
        return result as? Data
    }

    static func getString(account: String) -> String? {
        guard let data = get(account: account) else { return nil }
        return String(data: data, encoding: .utf8)
    }

    /// Moves items saved without a group into the App Group. Reads and updates
    /// name no group, so an item that cannot be moved keeps working in the app.
    static func shareExisting() {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecReturnAttributes as String: true,
            kSecMatchLimit as String: kSecMatchLimitAll,
        ]
        var result: AnyObject?
        guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess,
              let items = result as? [[String: Any]] else { return }
        for item in items {
            guard let account = item[kSecAttrAccount as String] as? String,
                  let group = item[kSecAttrAccessGroup as String] as? String, group != AppGroup.id else { continue }
            let old: [String: Any] = [
                kSecClass as String: kSecClassGenericPassword,
                kSecAttrService as String: service,
                kSecAttrAccount as String: account,
                kSecAttrAccessGroup as String: group,
            ]
            SecItemUpdate(old as CFDictionary, [kSecAttrAccessGroup as String: AppGroup.id] as CFDictionary)
        }
    }

    static func delete(account: String) {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        SecItemDelete(query as CFDictionary)
    }
}
