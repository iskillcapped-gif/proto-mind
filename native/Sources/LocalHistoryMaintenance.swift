import Foundation

extension ChatStore {
    /// The caller is AppModel, after the user has reviewed the exact set of chats and writers
    /// have drained. Old checkpoints keep unrelated chats, never a binding to the removed login.
    func forget(_ login: LocalLogin, expected: Set<UUID>, deleteChats: Bool, projects: [URL],
                beforePublish: (() throws -> Void)? = nil) throws {
        guard !writeBlocked else { throw ChatHistoryFormat.invalid() }
        try ChatHistoryFiles.withLock(in: directory, write: true) {
            guard let current = try checkBaseline() else { throw LocalDataFailure.changed }
            let original = try decode(current, objects: objectsDirectory)
            guard Set(original.conversations.filter(login.owns).map(\.id)) == expected else { throw LocalDataFailure.changed }
            let removing = deleteChats ? expected : []
            let revised = login.revise(original, deleting: removing)
            let (manifest, objects) = try prepare(revised)
            var discard = login.locations.map { directory.appendingPathComponent($0) }
            if !removing.isEmpty { discard += try LocalProfileFiles.logs(in: directory, deleting: removing) }
            var rewritten: Set<String> = []
            for snapshot in try backups() {
                let file = snapshot.url
                guard let bytes = try readBody(file, limit: ChatHistoryFormat.legacyLimit) else { throw ChatHistoryFormat.invalid() }
                let previous = try decode(bytes, objects: objectsDirectory)
                let changed = login.revise(previous, deleting: removing)
                guard changed.conversations != previous.conversations else { continue }
                let prefix = try ownedCheckpoint(file, data: bytes)
                if !changed.conversations.isEmpty {
                    let (snapshotData, snapshotObjects) = try prepare(changed)
                    try installObjects(snapshotObjects)
                    let name = prefix + ChatHistoryFormat.hash(snapshotData) + ".json"
                    let target = backupsDirectory.appendingPathComponent(name)
                    let existed = FileManager.default.fileExists(atPath: target.path)
                    try protection.write(snapshotData, to: target)
                    guard try readBody(target, limit: ChatHistoryFormat.legacyLimit) == snapshotData else { throw ChatHistoryFormat.invalid() }
                    if !existed { try FileManager.default.setAttributes([.modificationDate: snapshot.date], ofItemAtPath: target.path) }
                    rewritten.insert(name)
                }
                discard.append(file)
            }
            try installObjects(objects)
            let verified = try decode(manifest, objects: objectsDirectory)
            guard verified.conversations == revised.conversations else { throw ChatHistoryFormat.invalid() }
            _ = try checkBaseline()
            try LocalProfileFiles.stage(discard.filter { !rewritten.contains($0.lastPathComponent) },
                                        in: directory, projects: projects) {
                try beforePublish?()
                try commit(manifest)
            }
            // Never revive old credentials if a subsequent readback/compaction reports a problem.
            guard try ChatHistoryFiles.read(url) == manifest else { throw ChatHistoryFormat.invalid() }
            try adopt(manifest, archive: verified)
            try compactSnapshots()
        }
    }

    private func ownedCheckpoint(_ file: URL, data: Data) throws -> String {
        let suffix = ChatHistoryFormat.hash(data) + ".json"
        guard let prefix = ["snapshot-", "recovery-", "legacy-"].first(where: { file.lastPathComponent == $0 + suffix }) else {
            throw LocalDataFailure.invalid
        }
        return prefix
    }

    func clearCheckpoints(expected: Set<String>) throws {
        guard !writeBlocked else { throw ChatHistoryFormat.invalid() }
        try ChatHistoryFiles.withLock(in: directory, write: true) {
            guard let current = try checkBaseline() else { throw LocalDataFailure.changed }
            _ = try decode(current, objects: objectsDirectory)
            let files = try backups().map(\.url)
            guard Set(files.map(\.path)) == expected else { throw LocalDataFailure.changed }
            for file in files {
                guard let data = try readBody(file, limit: ChatHistoryFormat.legacyLimit) else { throw ChatHistoryFormat.invalid() }
                _ = try ownedCheckpoint(file, data: data)
            }
            try LocalProfileFiles.stage(files, in: directory, projects: []) {}
            try compactSnapshots()
        }
    }
}
