import CryptoKit
import Foundation
import Security

/// What the app hands its home-screen widgets, kept where the widget extension can read it: the
/// server's API address and the Home widgets on offer in the App Group's defaults, and the device's
/// key for that server in the keychain. The extension also keeps the last scene each placed widget
/// drew in the App Group's container. Compiled into both the app and the extension.
enum WidgetStore {
    static let appGroup = "group.studio.beyonders.initiative"
    private static let serverKey = "phone-widgets.server"
    private static let entriesKey = "phone-widgets.entries"
    private static let refusedKey = "phone-widgets.refused"
    private static let offKey = "phone-widgets.off"

    private static var defaults: UserDefaults? { UserDefaults(suiteName: appGroup) }

    /// The server's API address, such as `https://host/api/v1`.
    static var server: String? { defaults?.string(forKey: serverKey) }

    /// The Home widgets on offer, as the JSON list the app handed over.
    static var entries: Data? { defaults?.data(forKey: entriesKey) }

    /// Keeps the server, the Home widgets on offer and whether the server has phone widgets off.
    /// Another server starts the kept scenes afresh.
    static func save(server: String, entries: Data, off: Bool) {
        if server != Self.server { removeScenes() }
        defaults?.set(server, forKey: serverKey)
        defaults?.set(entries, forKey: entriesKey)
        defaults?.set(off, forKey: offKey)
    }

    /// Whether the server has phone widgets off.
    static var off: Bool { defaults?.bool(forKey: offKey) ?? false }

    /// A key is kept and the server has not refused it.
    static var keyed: Bool { key != nil && !refused }

    // An App Group is also a keychain access group its members share, so the extension reads the
    // key the app keeps here with no keychain-sharing entitlement and no team prefix.
    private static var keyItem: [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrAccount as String: "phone-widgets.key",
            kSecAttrAccessGroup as String: appGroup,
        ]
    }

    /// The device's key for the server.
    static var key: String? {
        var query = keyItem
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess,
              let data = result as? Data
        else {
            return nil
        }
        return String(data: data, encoding: .utf8)
    }

    /// Keeps the device's key, on this device only and readable once the phone has been unlocked
    /// after starting, so the widgets refresh while it is locked. Another key starts the kept
    /// scenes afresh.
    static func save(key: String) -> Bool {
        if key == Self.key { return true }
        removeScenes()
        defaults?.removeObject(forKey: refusedKey)
        SecItemDelete(keyItem as CFDictionary)
        var item = keyItem
        item[kSecValueData as String] = Data(key.utf8)
        item[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        return SecItemAdd(item as CFDictionary, nil) == errSecSuccess
    }

    /// Keeps the last scene a placed widget drew with `key`, for when the phone is offline. Kept
    /// under that key, so a scene fetched with one key is never read with another, and only while
    /// the Home widgets are still the `entries` it was asked for under.
    static func keep(scene: Data, as name: String, key: String, entries: Data?) {
        guard key == Self.key, entries == Self.entries, let file = sceneFile(name, key: key) else { return }
        try? FileManager.default.createDirectory(
            at: file.deletingLastPathComponent(),
            withIntermediateDirectories: true
        )
        try? scene.write(to: file, options: .atomic)
        defaults?.removeObject(forKey: refusedKey)
    }

    static func keptScene(_ name: String, key: String) -> Data? {
        sceneFile(name, key: key).flatMap { try? Data(contentsOf: $0) }
    }

    /// The server refused `key`: its kept scenes go, and the widgets ask the person to sign in
    /// until a scene arrives again. True when it had not already been refused.
    @discardableResult
    static func refuse(key: String) -> Bool {
        guard key == Self.key, !refused else { return false }
        removeScenes()
        defaults?.set(true, forKey: refusedKey)
        return true
    }

    /// Whether the server refused the key the widgets hold.
    static var refused: Bool { defaults?.bool(forKey: refusedKey) ?? false }

    /// Forgets the server, the key, the Home widgets and the kept scenes.
    static func clear() {
        defaults?.removeObject(forKey: serverKey)
        defaults?.removeObject(forKey: entriesKey)
        defaults?.removeObject(forKey: refusedKey)
        defaults?.removeObject(forKey: offKey)
        SecItemDelete(keyItem as CFDictionary)
        removeScenes()
    }

    private static var scenes: URL? {
        FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: appGroup)?
            .appendingPathComponent("PhoneWidgetScenes", isDirectory: true)
    }

    private static func sceneFile(_ name: String, key: String) -> URL? {
        let folder = SHA256.hash(data: Data(key.utf8)).map { String(format: "%02x", $0) }.joined()
        return scenes?
            .appendingPathComponent(folder, isDirectory: true)
            .appendingPathComponent(name.addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? name)
    }

    private static func removeScenes() {
        if let directory = scenes { try? FileManager.default.removeItem(at: directory) }
    }
}
