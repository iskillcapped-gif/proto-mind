import Foundation

extension NativeChecks {
    @MainActor static func historyProtection(root: URL) throws {
        let folder = root.appendingPathComponent("chat-privacy")
        var secret: Data? = nil
        let key = HistoryKeySource(load: { create in
            if let secret { return secret }
            if !create { throw HistoryProtection.unavailable }
            let value = Data(repeating: 91, count: 32)
            secret = value
            return value
        }, remove: { secret = nil })
        let original = ChatStore(directory: folder, historyKey: key)
        _ = try original.load()
        var one = Conversation(), two = Conversation()
        one.draft = "Private text from a draft"
        one.messages = [ChatMessage(role: "user", text: "Private test request")]
        two.messages = [ChatMessage(role: "assistant", text: "Private test reply")]
        var archive = ChatArchive(conversations: [one, two], selectedID: one.id)
        try original.save(archive)
        archive.conversations[1].draft = "Private newer draft"
        try original.save(archive)
        let stale = ChatStore(directory: folder, historyKey: key)
        _ = try stale.load()
        let lock = folder.appendingPathComponent(".history.lock")
        let inode = try FileManager.default.attributesOfItem(atPath: lock.path)[.systemFileNumber] as? NSNumber
        var interrupted = false
        do { try original.setProtection(true) { throw NativeError.message("simulated power loss") } }
        catch { interrupted = original.writeBlocked }
        try check(interrupted && secret != nil, "A partial migration blocks the old writer")
        let stored = ChatStore(directory: folder, historyKey: key)
        var refused = false
        do { _ = try stored.load() } catch { refused = true }
        try check(refused, "A plain read never completes a partial migration")
        try stored.resumeProtectionIfNeeded()
        try check(try stored.load().conversations == archive.conversations && stored.protection.active,
                  "Explicit recovery reopens both drafts and messages after an interrupted migration")
        refused = false
        do { try stale.save(archive) } catch { refused = true }
        try check(refused, "An older writer cannot turn off encryption")
        archive.conversations[0].draft = "Private text after encryption"
        let readback = try stored.saveAndReadBack(archive)
        let proof = try stored.protectedReadback(one.id)
        try check(proof?["sealed_sha256"].text.count == 64 && readback.archive.conversations == archive.conversations,
                  "The locked turn verifier receives evidence for the selected object")
        let files = try [stored.objectsDirectory, stored.backupsDirectory].flatMap {
            try FileManager.default.contentsOfDirectory(at: $0, includingPropertiesForKeys: nil)
        }
        for file in files {
            let data = try Data(contentsOf: file)
            try check(data.starts(with: HistoryProtection.prefix) && data.range(of: Data("Private".utf8)) == nil,
                      "Encrypted history contains no readable body or checkpoint")
        }
        try check(try stored.previewBackup(at: stored.backups().first!.url).archive.conversations.count == 2,
                  "Encrypted checkpoint preview still resolves both conversations")
        let external = root.appendingPathComponent("portable-text")
        try stored.exportBackup(archive, to: external)
        try check(try ChatStore(directory: external).load().conversations == archive.conversations,
                  "An intentional text export is portable")
        let internalCopy = root.appendingPathComponent("private-window")
        try stored.exportBackup(archive, to: internalCopy, privateCopy: true)
        let window = ChatStore(directory: internalCopy, historyKey: key)
        try check(try window.load().conversations == archive.conversations && window.protection.active,
                  "Recovery copies of the current window keep the device protection")
        let originalKey = secret
        for wrong in [nil, Data(repeating: 15, count: 32)] as [Data?] {
            secret = wrong
            let wrongReader = ChatStore(directory: folder, historyKey: key)
            refused = false
            do { _ = try wrongReader.load() } catch { refused = wrongReader.writeBlocked }
            try check(refused, "A missing or different key cannot reset the chat store")
        }
        secret = originalKey
        let manifest = try ChatHistoryFormat.manifest(Data(contentsOf: stored.url))
        let file = stored.objectsDirectory.appendingPathComponent(manifest.conversations[0].sha256 + ".json")
        let disk = try Data(contentsOf: file)
        var altered = disk
        altered[altered.count - 1] ^= 1
        try altered.write(to: file)
        refused = false
        do { _ = try ChatStore(directory: folder, historyKey: key).load() } catch { refused = true }
        try check(refused, "Tampered ciphertext is rejected")
        try disk.write(to: file)
        try stored.setProtection(false)
        let plain = ChatStore(directory: folder, historyKey: key)
        try check(try plain.load().conversations == archive.conversations && !plain.protection.active,
                  "Turning history protection off preserves all conversations")
        try check(try FileManager.default.attributesOfItem(atPath: lock.path)[.systemFileNumber] as? NSNumber == inode,
                  "Conversion never replaces the history lock")
    }
}
