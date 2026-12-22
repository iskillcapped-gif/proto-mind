import Foundation

/// Approximate logical sizes. Never follow Finder aliases or account-controlled symlinks,
/// materialize missing stores, visit the user's project or ask a provider for account data.
struct LocalDataCatalog {
    var history: Int64 = 0
    var checkpoints: Int64 = 0
    var attachments: Int64 = 0
    var studio: Int64 = 0
    var copies: Int64 = 0
    var logs: Int64 = 0
    var memory: Int64 = 0
    var accounts: [String: Int64] = [:]
    var extraAccounts: [UUID] = []
    var limited = false

    var total: Int64 {
        history + checkpoints + attachments + copies + logs + memory + studio + accounts.values.reduce(0, +)
    }

    static func scan(_ config: LaunchConfiguration, studioOnly: Bool = false) -> Self {
        var result = Self()
        let state = config.stateDirectory
        let manager = FileManager.default
        var remaining = 250_000
        func size(_ url: URL, depth: Int = 0) -> Int64 {
            if remaining <= 0 || depth > 96 || Task.isCancelled { result.limited = true; return 0 }
            remaining -= 1
            var info = stat()
            guard lstat(url.path, &info) == 0 else {
                if errno != ENOENT { result.limited = true }
                return 0
            }
            if info.st_mode & S_IFMT == S_IFREG { return max(info.st_size, 0) }
            guard info.st_mode & S_IFMT == S_IFDIR else { return 0 }
            guard let children = try? manager.contentsOfDirectory(at: url, includingPropertiesForKeys: nil) else {
                result.limited = true; return 0
            }
            var count: Int64 = 0
            for child in children {
                if remaining <= 0 || Task.isCancelled { result.limited = true; break }
                count += size(child, depth: depth + 1)
            }
            return count
        }
        func total(_ names: [String]) -> Int64 {
            names.reduce(0) { sum, part in
                let path = state.appendingPathComponent(part)
                if part.contains("/"), (try? LocalProfileFiles.validate(path, in: state)) != true { return sum }
                return sum + size(path)
            }
        }
        result.studio = total(["studio-v1", "studio-defaults.json"])
        if studioOnly { return result }
        result.history = total(["chat_objects", "conversations.json", ".history-protection"])
        result.checkpoints = total(["history_backups"])
        result.attachments = total(["attachment_library"])
        result.copies = total(["private_backups"])
        result.logs = total(["work_sessions"])
        result.memory = total(["project_memory", "learning_history", "project_learning", "session_spine_store",
                               "session_spine_identity", "session_spine_intents"])
        let data = config.projectRoot.appendingPathComponent("proto_mind/data")
        if (try? LocalProfileFiles.validate(data, in: config.projectRoot)) == true {
            // Only PM files in the developer tree belong in the estimate.
            for name in ["working_memory.json", "persistent_memory.json", "reflection_journal.jsonl", "goals.jsonl",
                         "tasks.jsonl", "experiments.jsonl", "skills.jsonl", "world_model.jsonl", "identity.json",
                         "context_injection.json", "context_injection_audit.jsonl", "consolidation_queue.jsonl", "action_queue.jsonl"] {
                result.memory += size(data.appendingPathComponent(name))
            }
        }
        var ids = Set<UUID>()
        for folder in ["codex-accounts", "codex_account_threads"] {
            let path = state.appendingPathComponent(folder)
            if (try? LocalProfileFiles.validate(path, in: state)) == true,
               let names = try? manager.contentsOfDirectory(atPath: path.path) {
                ids.formUnion(names.compactMap(UUID.init(uuidString:)))
            }
        }
        result.extraAccounts = ids.filter { id in
            LocalLogin.codex(id).locations.contains { path in
                (try? LocalProfileFiles.validate(state.appendingPathComponent(path), in: state)) == true
            }
        }.sorted { $0.uuidString < $1.uuidString }
        for login in [LocalLogin.codex(nil), .claude] + result.extraAccounts.map({ .codex($0) }) {
            result.accounts[login.id] = total(login.locations)
        }
        return result
    }

    static func recoveryCopies(_ state: URL) throws -> [URL] {
        let directory = state.appendingPathComponent("private_backups")
        guard try LocalProfileFiles.validate(directory, in: state) else { return [] }
        return try FileManager.default.contentsOfDirectory(at: directory, includingPropertiesForKeys: nil).filter { url in
            let name = url.lastPathComponent
            guard try LocalProfileFiles.validate(url, in: state) else { return false }
            if name.hasPrefix("window-"), url.pathExtension == "protomind-history",
               UUID(uuidString: String(url.deletingPathExtension().lastPathComponent.dropFirst(7))) != nil {
                return FileManager.default.fileExists(atPath: url.appendingPathComponent("conversations.json").path)
            }
            if name.hasPrefix("restore-"), UUID(uuidString: String(name.dropFirst(8))) != nil,
               let bytes = try ChatHistoryFiles.read(url.appendingPathComponent("receipt.json"), limit: 16_384),
               let value = try? JSONDecoder().decode(JSONValue.self, from: bytes) {
                return value["completed"].flag && value["id"].text == String(name.dropFirst(8))
            }
            return false
        }
    }
}

enum LocalAction: Equatable, Identifiable {
    case login(LocalLogin, String), checkpoints, attachments, copies, logs, web, reset, protect(Bool), guest
    var id: String {
        switch self {
        case .login(let account, _): return account.id
        case .checkpoints: return "checkpoints"
        case .attachments: return "attachments"
        case .copies: return "copies"
        case .logs: return "logs"
        case .web: return "web"
        case .reset: return "reset"
        case .protect(let enabled): return enabled ? "encrypt" : "decrypt"
        case .guest: return "guest"
        }
    }
    var restart: Bool {
        switch self { case .login, .reset: return true; default: return false }
    }
    var login: LocalLogin? { if case .login(let account, _) = self { return account }; return nil }
    var destructive: Bool {
        switch self { case .guest, .protect: return false; default: return true }
    }
}

extension Conversation {
    var listedInDataReview: Bool { !isUntouched || archived || !nextTasks.isEmpty }
}

struct LocalImpact: Equatable {
    var chats = Set<UUID>()
    var listed = 0
    var messages = 0
    var queued = 0
    var grants = 0
    var files = Set<String>()
    var names = [String]()
    var sites = 0
    var studioBytes: Int64 = 0
    var studioEstimateLimited = false
    var previewID: Data?

    @MainActor
    static func preview(_ action: LocalAction, app: AppModel) async throws -> Self {
        let config = app.serviceClient.configuration
        let root = config.stateDirectory
        var impact = Self()
        switch action {
        case .reset, .login, .protect:
            if action == .reset {
                let usage = await Task.detached { LocalDataCatalog.scan(config, studioOnly: true) }.value
                impact.studioBytes = usage.studio
                impact.studioEstimateLimited = usage.limited
            }
            let affected = app.currentHistoryArchive.conversations.filter { action.login?.owns($0) ?? true }
            impact.previewID = app.store.baseline
            impact.chats = Set(affected.map(\.id))
            impact.messages = affected.reduce(0) { $0 + $1.messages.count }
            impact.queued = affected.reduce(0) { $0 + $1.nextTasks.count }
            let visible = affected.filter(\.listedInDataReview)
            impact.listed = visible.count
            impact.names = visible.prefix(5).map(\.displayTitle)
            impact.grants = app.rememberedAgentAccess.filter { impact.chats.contains($0.conversationID) }.count
        case .attachments:
            await app.attachmentLibrary.waitForCopies()
            await app.attachmentLibrary.reload()
            impact.files = Set(app.attachmentLibrary.entries.map(\.sha256))
        case .web:
            for panel in app.allWorkspacePanels {
                for tab in panel.tabs {
                    if case .browser = tab.content { impact.files.insert(tab.id.uuidString) }
                }
            }
            impact.sites = app.browserSites.recent.count
        case .checkpoints:
            impact.files = Set(try app.store.backups().map(\.id))
        case .copies, .logs:
            impact.files = try await Task.detached {
                let items = try action == .copies ? LocalDataCatalog.recoveryCopies(root) : LocalProfileFiles.logs(in: root)
                return Set(items.map(\.path))
            }.value
        case .guest: break
        }
        return impact
    }
}
