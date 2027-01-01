import Foundation
import Security

/// **The Astria API key, in the iPhone's Keychain** — nowhere else: not in the code, not in a settings file,
/// not in a log, not in a backup that leaves the device (`…ThisDeviceOnly`). It is typed in once, in Videoza's
/// Settings. Photo Browser's key can't be read from here (it keeps its own, in its own settings, and the two
/// apps share only a folder) — and isn't copied through that folder, which is no place for a secret.
///
/// "After first unlock" rather than "when unlocked": a finished upload can wake the app while the phone is
/// locked, and the request that follows it needs the key.
nonisolated enum VZAIKeychain {
    private static let service = (Bundle.main.bundleIdentifier ?? "Videoza") + ".astria"
    private static let account = "api-key"

    private static var query: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service, kSecAttrAccount as String: account]
    }

    static var key: String {
        var q = query
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: AnyObject?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let data = out as? Data else { return "" }
        return String(data: data, encoding: .utf8) ?? ""
    }

    static var hasKey: Bool { !key.isEmpty }

    /// Stores `key` (trimmed); an empty one removes it. False when the Keychain refused.
    @discardableResult static func set(_ key: String) -> Bool {
        let trimmed = key.trimmingCharacters(in: .whitespacesAndNewlines)
        SecItemDelete(query as CFDictionary)
        guard !trimmed.isEmpty else { return true }
        var q = query
        q[kSecValueData as String] = Data(trimmed.utf8)
        q[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        return SecItemAdd(q as CFDictionary, nil) == errSecSuccess
    }
}
