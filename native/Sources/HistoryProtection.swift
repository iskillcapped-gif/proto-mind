import CryptoKit
import Foundation
import Security

/// A per-profile secret. Never include the key in history, backups, defaults or bridge parameters.
struct HistoryKeySource {
    let load: (_ create: Bool) throws -> Data
    let remove: () throws -> Void

    static func keychain(_ directory: URL, service: String = "local.proto-mind.chat-history.v1",
                         label: String = "Proto-Mind · Chat history") -> Self {
        let account = ChatHistoryFormat.hash(Data(directory.standardizedFileURL.path.utf8))
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account
        ]
        return Self(load: { create in
            var lookup = query
            lookup[kSecReturnData as String] = true
            var result: CFTypeRef?
            let status = SecItemCopyMatching(lookup as CFDictionary, &result)
            if status == errSecSuccess, let data = result as? Data, data.count == 32 { return data }
            guard status == errSecItemNotFound, create else { throw HistoryProtection.unavailable }
            let secret = SymmetricKey(size: .bits256).withUnsafeBytes { Data($0) }
            var add = query
            add[kSecValueData as String] = secret
            add[kSecAttrLabel as String] = label
            add[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
            guard SecItemAdd(add as CFDictionary, nil) == errSecSuccess else { throw HistoryProtection.unavailable }
            return secret
        }, remove: {
            let status = SecItemDelete(query as CFDictionary)
            guard status == errSecSuccess || status == errSecItemNotFound else { throw HistoryProtection.unavailable }
        })
    }
}

/// Only the v6 index (IDs, sizes and hashes) is shared in clear with the local history verifier.
/// Conversation bodies, drafts and local checkpoints are authenticated individually.
final class HistoryProtection {
    static let prefix = Data("PMCHAT1\n".utf8)
    static var unavailable: NativeError {
        .message(L10n.pick("Ключ истории недоступен. Разблокируйте Связку ключей исходного профиля. История не перезаписана.",
                           "History key unavailable. Unlock the original profile’s Keychain. History was not overwritten."))
    }
    static var pending: NativeError {
        .message(L10n.pick("Изменение защиты истории прервано. Проверьте свободное место и Связку ключей, затем перезапустите ПМ.",
                           "History conversion is incomplete. Check disk space and Keychain access, then restart PM."))
    }
    let marker: URL
    let conversion: URL
    let vault: HistoryKeySource
    private var token: Data?
    private var key: SymmetricKey?
    var active: Bool { token != nil }

    init(directory: URL, vault: HistoryKeySource) {
        marker = directory.appendingPathComponent(".history-protection")
        conversion = directory.appendingPathComponent(".history-conversion")
        self.vault = vault
    }

    private func readKey(create: Bool = false) throws -> SymmetricKey {
        let data = try vault.load(create)
        guard data.count == 32 else { throw Self.unavailable }
        return SymmetricKey(data: data)
    }

    private static func seal(_ bytes: Data, label: String, key: SymmetricKey) throws -> Data {
        guard let body = try AES.GCM.seal(bytes, using: key, authenticating: Data(label.utf8)).combined else {
            throw Self.unavailable
        }
        return prefix + body
    }

    private static func open(_ bytes: Data, label: String, key: SymmetricKey) throws -> Data {
        guard bytes.starts(with: prefix) else { throw ChatHistoryFormat.invalid() }
        let box = try AES.GCM.SealedBox(combined: bytes.dropFirst(prefix.count))
        return try AES.GCM.open(box, using: key, authenticating: Data(label.utf8))
    }

    func load() throws {
        guard try ChatHistoryFiles.read(conversion, limit: 2048) == nil else { throw Self.pending }
        let stored = try ChatHistoryFiles.read(marker, limit: 1024)
        if let stored {
            let secret = try readKey()
            guard try Self.open(stored, label: "PM history", key: secret) == Data("enabled".utf8) else { throw Self.unavailable }
            key = secret
        } else { key = nil }
        token = stored
    }

    func check() throws {
        guard try ChatHistoryFiles.read(conversion, limit: 2048) == nil else { throw Self.pending }
        guard try ChatHistoryFiles.read(marker, limit: 1024) == token else {
            throw NativeError.message(L10n.pick("Режим защиты изменён другим окном. Перезапустите ПМ.",
                                               "History protection changed in another window. Restart PM."))
        }
    }

    func read(_ url: URL, limit: Int, local: Bool) throws -> Data? {
        guard let bytes = try ChatHistoryFiles.read(url, limit: limit + 64) else { return nil }
        let plain: Data
        if bytes.starts(with: Self.prefix) {
            guard !local || active else { throw Self.unavailable }
            plain = try Self.open(bytes, label: url.lastPathComponent, key: key ?? readKey())
        } else {
            guard !local || !active else { throw ChatHistoryFormat.invalid() }
            plain = bytes
        }
        guard plain.count < limit else { throw ChatHistoryFormat.invalid() }
        return plain
    }

    func write(_ data: Data, to url: URL) throws {
        guard let key else { try ChatHistoryFiles.write(data, to: url, replace: false); return }
        // A fresh nonce is necessary. Deduplicate by verified plaintext, never by comparing ciphertext.
        if let current = try read(url, limit: ChatHistoryFormat.legacyLimit, local: true) {
            guard data == current else { throw ChatHistoryFormat.invalid() }
            return
        }
        try ChatHistoryFiles.write(Self.seal(data, label: url.lastPathComponent, key: key), to: url, replace: false)
    }

    func replicate(into other: HistoryProtection) throws {
        guard let token else { return }
        try ChatHistoryFiles.write(token, to: other.marker, replace: false)
        try other.load()
    }

    // The durable authenticated intent precedes the first replacement. A crash at any step can be
    // resumed using that same key under .history.lock. Readers refuse a partial conversion.
    func begin(enable: Bool, files: [URL]) throws {
        try check()
        guard enable != active else { return }
        let secret = try readKey(create: enable)
        if let token { _ = try Self.open(token, label: "PM history", key: secret) }
        for file in files {
            guard try read(file, limit: ChatHistoryFormat.legacyLimit, local: true) != nil else { throw ChatHistoryFormat.invalid() }
        }
        let wrapped = try Self.seal(Data([enable ? 1 : 0]), label: "PM change", key: secret)
        try ChatHistoryFiles.write(wrapped, to: conversion, replace: false)
    }

    func finish(files: [URL], afterWrite: (() throws -> Void)? = nil) throws {
        guard let intent = try ChatHistoryFiles.read(conversion, limit: 2048) else { return }
        let secret = try readKey()
        let direction = try Self.open(intent, label: "PM change", key: secret)
        guard direction == Data([0]) || direction == Data([1]) else { throw Self.pending }
        let enable = direction == Data([1])
        for file in files {
            let label = file.lastPathComponent
            let stamp = try ChatHistoryFiles.stamp(file)
            let date = try file.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate
            guard let data = try ChatHistoryFiles.read(file, limit: ChatHistoryFormat.legacyLimit + 64) else { throw Self.pending }
            let sealed = data.starts(with: Self.prefix)
            let plain = try sealed ? Self.open(data, label: label, key: secret) : data
            guard sealed != enable else { continue }
            let changed = try enable ? Self.seal(plain, label: label, key: secret) : plain
            guard try ChatHistoryFiles.stamp(file) == stamp else { throw Self.pending }
            try ChatHistoryFiles.write(changed, to: file, replace: true)
            if let date { try FileManager.default.setAttributes([.modificationDate: date], ofItemAtPath: file.path) }
            guard let disk = try ChatHistoryFiles.read(file, limit: ChatHistoryFormat.legacyLimit + 64),
                  try (enable ? Self.open(disk, label: label, key: secret) : disk) == plain else { throw Self.pending }
            try afterWrite?()
        }
        if enable {
            let token = try Self.seal(Data("enabled".utf8), label: "PM history", key: secret)
            try ChatHistoryFiles.write(token, to: marker, replace: true)
            guard try ChatHistoryFiles.read(marker, limit: 1024) == token else { throw Self.pending }
        } else if try ChatHistoryFiles.read(marker, limit: 1024) != nil {
            try FileManager.default.removeItem(at: marker)
        }
        // Keep the original device key so older encrypted private backups can still be restored.
        try ChatHistoryFiles.syncDirectory(marker.deletingLastPathComponent())
        try FileManager.default.removeItem(at: conversion)
        try ChatHistoryFiles.syncDirectory(marker.deletingLastPathComponent())
        try load()
    }
}

extension ChatStore {
    private func conversionFiles() throws -> [URL] {
        var files: [URL] = []
        for folder in [objectsDirectory, backupsDirectory] where FileManager.default.fileExists(atPath: folder.path) {
            try ChatHistoryFiles.directory(folder, create: false)
            for item in try FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil) {
                let stem = item.deletingPathExtension().lastPathComponent
                let hash = stem.split(separator: "-").last ?? ""
                guard item.pathExtension == "json", hash.count == 64, hash.allSatisfy({ "0123456789abcdef".contains($0) }),
                      (folder == objectsDirectory ? stem == hash : ["snapshot-", "legacy-", "recovery-"].contains(where: stem.hasPrefix)) else {
                    if item.lastPathComponent == ".DS_Store" { continue }
                    throw ChatHistoryFormat.invalid()
                }
                files.append(item)
            }
        }
        return files
    }

    func setProtection(_ enable: Bool, afterWrite: (() throws -> Void)? = nil) throws {
        guard !writeBlocked, protection.active != enable else { throw ChatHistoryFormat.invalid() }
        try ChatHistoryFiles.withLock(in: directory, write: true) {
            guard let data = try checkBaseline(), try ChatHistoryFormat.isManifest(data) else { throw ChatHistoryFormat.invalid() }
            let archive = try decode(data, objects: objectsDirectory)
            let files = try conversionFiles()
            try protection.begin(enable: enable, files: files)
            do {
                try protection.finish(files: files, afterWrite: afterWrite)
                snapshotReferences.removeAll()
                try adopt(data, archive: archive)
            } catch { blockForIncompleteMigration(); throw error }
        }
    }

    func resumeProtectionIfNeeded() throws {
        guard try ChatHistoryFiles.read(protection.conversion, limit: 2048) != nil else { return }
        try ChatHistoryFiles.withLock(in: directory, write: true) {
            try protection.finish(files: conversionFiles())
        }
    }

    func readBody(_ file: URL, limit: Int = ChatHistoryFormat.fileLimit) throws -> Data? {
        let parent = file.deletingLastPathComponent().standardizedFileURL.path
        return try protection.read(file, limit: limit, local: parent == objectsDirectory.standardizedFileURL.path
                                   || parent == backupsDirectory.standardizedFileURL.path)
    }
}

extension ChatStore {
    /// Only for the operator-initiated, local exact-turn verifier. The provider route
    /// doesn't receive this field. The verifier compares the envelope with disk and
    /// the decrypted bytes with the v6 hash, lineage, length and selected message IDs.
    func protectedReadback(_ id: UUID) throws -> JSONValue? {
        guard protection.active else { return nil }
        return try ChatHistoryFiles.withLock(in: directory, write: false) {
            guard let manifest = try checkBaseline(),
                  let entry = try ChatHistoryFormat.manifest(manifest).conversations.first(where: { $0.id == id })
            else { throw ChatHistoryFormat.invalid() }
            let path = objectsDirectory.appendingPathComponent(entry.sha256 + ".json")
            let stamp = try ChatHistoryFiles.stamp(path)
            guard let plain = try readBody(path), let sealed = try ChatHistoryFiles.read(path, limit: ChatHistoryFormat.fileLimit + 64),
                  try ChatHistoryFiles.stamp(path) == stamp else { throw ChatHistoryFormat.invalid() }
            _ = try ChatHistoryFormat.conversation(plain, entry: entry)
            return .object(["sealed_sha256": .string(ChatHistoryFormat.hash(sealed)),
                            "plaintext": .string(plain.base64EncodedString())])
        }
    }
}
