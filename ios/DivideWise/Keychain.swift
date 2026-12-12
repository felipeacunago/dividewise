import Foundation
import Security

/// Stores the Google refresh token, the only credential kept on the device.
enum Keychain {
    private static let query: [String: Any] = [
        kSecClass as String: kSecClassGenericPassword,
        kSecAttrService as String: "dividewise",
        kSecAttrAccount as String: "google-refresh-token",
    ]

    static func load() -> String? {
        var result: CFTypeRef?
        let search = query.merging([kSecReturnData as String: true]) { $1 }
        guard SecItemCopyMatching(search as CFDictionary, &result) == errSecSuccess,
              let data = result as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }

    static func save(_ token: String) throws {
        delete()
        let item = query.merging([
            kSecValueData as String: Data(token.utf8),
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
        ]) { $1 }
        let status = SecItemAdd(item as CFDictionary, nil)
        guard status == errSecSuccess else {
            throw AppError(message: "No se pudo guardar la sesión en el iPhone (Keychain \(status)).")
        }
    }

    static func delete() {
        SecItemDelete(query as CFDictionary)
    }
}
