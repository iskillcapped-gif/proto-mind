import CryptoKit
import Darwin
import Foundation

struct AutomationError: Error, LocalizedError {
    let code: String
    init(_ code: String) { self.code = code }
    var errorDescription: String? { AutomationCopy.error(code) }
}

/// No schedules or source credentials in chat history, settings, exports or backups.
/// AES-GCM protects a per-device book, with a separate, non-synchronising Keychain key.
/// The credentials are never part of any job or editor value.
final class AutomationStore {
    private struct Book: Codable {
        let version: Int
        var jobs: [JSONValue]
        var secrets: [String: String]
    }

    static func keys(_ directory: URL) -> HistoryKeySource {
        .keychain(directory, service: "local.proto-mind.automations.v1", label: "Proto-Mind · Automations")
    }

    private let directory: URL
    private let file: URL
    private let keys: HistoryKeySource
    private let label = Data("Proto-Mind automations v1".utf8)
    private let limit = 128 * 1024 * 1024
    private var book = Book(version: 1, jobs: [], secrets: [:])
    private var current: Data?
    private var lease: Int32 = -1
    private(set) var loaded = false
    var jobs: [JSONValue] { book.jobs }

    init(_ directory: URL, keys: HistoryKeySource? = nil) {
        self.directory = directory
        self.file = directory.appendingPathComponent("automations.bin")
        self.keys = keys ?? Self.keys(directory)
    }

    deinit { close() }
    func close() {
        if lease >= 0 { Darwin.close(lease); lease = -1 }
        loaded = false
        book = Book(version: 1, jobs: [], secrets: [:])
        current = nil
    }

    // A second instance must not recover a still-live receipt, even if the clock strikes
    // between reading a source and saving the result. Never unlink a cooperative lock.
    private func takeLease() throws {
        let url = directory.appendingPathComponent(".automations.lock")
        if lease == -1 {
            let fd = Darwin.open(url.path, O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK, 0o600)
            guard fd >= 0 else { throw AutomationError("storage") }
            guard flock(fd, LOCK_EX | LOCK_NB) == 0 else { Darwin.close(fd); throw AutomationError("other") }
            lease = fd
        }
        var held = stat(), live = stat()
        guard fstat(lease, &held) == 0, (held.st_mode & S_IFMT) == S_IFREG, lstat(url.path, &live) == 0,
              held.st_ino == live.st_ino, held.st_dev == live.st_dev else { throw AutomationError("storage") }
    }

    func load() throws {
        close()
        try ChatHistoryFiles.withLock(in: directory, write: false) {
            guard let data = try ChatHistoryFiles.read(file, limit: limit) else { return }
            try takeLease()
            let key = try SymmetricKey(data: keys.load(false))
            let decoded = try AES.GCM.open(AES.GCM.SealedBox(combined: data), using: key, authenticating: label)
            let snapshot = try JSONDecoder().decode(Book.self, from: decoded)
            guard snapshot.version == 1, snapshot.jobs.count <= 48,
                  Set(snapshot.jobs.map { $0["id"].text }).count == snapshot.jobs.count,
                  snapshot.jobs.allSatisfy({ item in
                      item["version"].integer == 1 && UUID(uuidString: item["id"].text) != nil
                      && UUID(uuidString: item["revision"].text) != nil && !item["spec"].isNull
                  }) else { throw AutomationError("storage") }
            book = snapshot
            current = data
        }
        loaded = true
    }

    private static func slot(_ job: JSONValue) -> String? {
        let spec = job["spec"]
        guard spec["source"].text == "mail" else { return nil }
        let fields = [job["id"].text, spec["host"].text, spec["target"].text]
        return ChatHistoryFormat.hash(Data(fields.joined(separator: "\0").utf8))
    }

    func password(for job: JSONValue) -> String? {
        guard let slot = Self.slot(job), book.jobs.contains(job) else { return nil }
        return book.secrets[slot]
    }

    func replace(_ prior: JSONValue?, with record: JSONValue?, password: String = "") throws {
        guard loaded, let id = (prior ?? record)?["id"].text, UUID(uuidString: id) != nil,
              record == nil || id == record?["id"].text,
              book.jobs.first(where: { $0["id"].text == id }) == prior else { throw AutomationError("stale") }
        var copy = book
        let slot = record.flatMap(Self.slot)
        if let previous = prior.flatMap(Self.slot), previous != slot { copy.secrets[previous] = nil }
        if let slot {
            guard password.utf8.count <= 4096, !password.contains("\0") else { throw AutomationError("password") }
            if !password.isEmpty { copy.secrets[slot] = password }
            guard copy.secrets[slot] != nil else { throw AutomationError("password") }
        }
        if let index = copy.jobs.firstIndex(where: { $0["id"].text == id }) {
            if let record { copy.jobs[index] = record } else { copy.jobs.remove(at: index) }
        } else if let record { copy.jobs.append(record) }
        guard copy.jobs.count <= 48 else { throw AutomationError("capacity") }
        try ChatHistoryFiles.withLock(in: directory, write: true) {
            try takeLease()
            guard try ChatHistoryFiles.read(file, limit: limit) == current else { throw AutomationError("storage") }
            let key = try SymmetricKey(data: keys.load(current == nil))
            let bytes = try JSONEncoder().encode(copy)
            guard let sealed = try AES.GCM.seal(bytes, using: key, authenticating: label).combined,
                  sealed.count < limit else { throw AutomationError("storage") }
            try ChatHistoryFiles.write(sealed, to: file, replace: true)
            guard try ChatHistoryFiles.read(file, limit: limit) == sealed else { throw AutomationError("storage") }
            current = sealed
            book = copy
        }
    }
}
