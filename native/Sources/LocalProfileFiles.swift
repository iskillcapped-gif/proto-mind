import Foundation

/// The non-secret scope of a sign-in. The main sign-in has its own persistent slot.
enum LocalLogin: Equatable, Identifiable {
    case codex(UUID?), claude

    var id: String {
        switch self {
        case .codex(let key): return "codex-" + (key?.uuidString ?? "main")
        case .claude: return "claude"
        }
    }

    var locations: [String] {
        switch self {
        case .codex(.none):
            return ["codex-profile", "codex-user-home", "codex_threads.json", "codex-reset-attempts.json"]
        case .codex(.some(let key)):
            let name = key.uuidString.lowercased()
            let prefix = "codex-accounts/" + name + "/"
            return [prefix + "codex-profile", prefix + "codex-user-home", prefix + "codex-reset-attempts.json",
                    "codex_account_threads/" + name + "/codex_threads.json"]
        case .claude: return ["claude-profile", "claude_sessions"]
        }
    }

    func owns(_ chat: Conversation) -> Bool {
        switch self {
        case .codex(let key): return chat.provider == "codex" && chat.codexAccountID == key
        case .claude: return chat.provider == "claude"
        }
    }

    func revise(_ archive: ChatArchive, deleting ids: Set<UUID>) -> ChatArchive {
        let kept = archive.conversations.compactMap { original -> Conversation? in
            if ids.contains(original.id) { return nil }
            var chat = original
            // A chat that has since moved to a different provider must keep working there.
            if case .codex(.some(let key)) = self, chat.codexAccountID == key {
                chat.codexAccountID = nil
                chat.codexSessionResetPending = true
            }
            guard owns(original) else { return chat }
            chat.provider = "detached"
            chat.model = ""; chat.reasoningEffort = ""; chat.codexAccountID = nil
            chat.codexSessionResetPending = true
            chat.apiConnectionID = nil; chat.acpConnectionID = nil; chat.apiWorkspaceToolsEnabled = false; chat.apiWorkspaceGeneration = nil
            chat.workspaceContinuation = nil; chat.workspaceQuestions = []; chat.workspaceParentID = nil
            chat.draftContinuation = nil; chat.sessionGoal = nil; chat.nextTasks = []; chat.pendingBranch = nil
            return chat
        }
        let selected = archive.selectedID.flatMap { id in kept.contains(where: { $0.id == id }) ? id : nil }
        return ChatArchive(conversations: kept, selectedID: selected ?? kept.first?.id)
    }
}

enum LocalDataFailure {
    static var changed: NativeError {
        .message(L10n.pick("Состав данных изменился. Откройте предварительный просмотр заново.",
                           "The data has changed. Open the preview again."))
    }
    static var invalid: NativeError {
        .message(L10n.pick("Проверьте папку данных ПМ. Ссылки, проекты и неизвестные форматы защищены от очистки.",
                           "Check the PM data folder. Links, projects and unknown formats are protected from removal."))
    }
}

enum LocalProfileFiles {
    /// Never follow a symlink on an app-owned path. Files outside the profile are not candidates.
    static func validate(_ file: URL, in root: URL, projects: [URL] = []) throws -> Bool {
        let base = root.standardizedFileURL
        let target = file.standardizedFileURL
        guard target.path.hasPrefix(base.path + "/") else { throw LocalDataFailure.invalid }
        var cursor = base
        try ChatHistoryFiles.directory(base, create: false)
        for part in target.pathComponents.dropFirst(base.pathComponents.count) {
            cursor.appendPathComponent(part)
            var info = stat()
            guard lstat(cursor.path, &info) == 0 else {
                if errno == ENOENT { return false }
                throw LocalDataFailure.invalid
            }
            let type = info.st_mode & S_IFMT
            guard type == S_IFDIR || (cursor.path == target.path && type == S_IFREG) else {
                throw LocalDataFailure.invalid
            }
        }
        let path = target.resolvingSymlinksInPath().path
        guard !projects.map({ $0.resolvingSymlinksInPath().path }).contains(where: { $0 == path || $0.hasPrefix(path + "/") }),
              !FileManager.default.fileExists(atPath: target.appendingPathComponent(".git").path) else {
            throw LocalDataFailure.invalid
        }
        return true
    }

    static func logs(in root: URL, deleting ids: Set<UUID>? = nil) throws -> [URL] {
        let folder = root.appendingPathComponent("work_sessions")
        guard try validate(folder, in: root) else { return [] }
        return try FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil).filter { file in
            guard file.pathExtension == "json", let identifier = UUID(uuidString: file.deletingPathExtension().lastPathComponent),
                  let data = try ChatHistoryFiles.read(file, limit: 256 * 1024),
                  let item = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  item["schema"] as? String == "proto_mind.native_work_session.v1",
                  UUID(uuidString: item["id"] as? String ?? "") == identifier,
                  let chat = UUID(uuidString: item["conversation_id"] as? String ?? "") else { return false }
            if let ids { return ids.contains(chat) }
            return item["status"] as? String == "completed"
        }
    }

    /// Keep the credential directories intact until the new manifest is on disk.
    static func stage(_ files: [URL], in root: URL, projects: [URL],
                      committing body: () throws -> Void) throws {
        let manager = FileManager.default
        let folder = root.appendingPathComponent(".pm-removing-" + UUID().uuidString, isDirectory: true)
        let targets = try files.filter { try validate($0, in: root, projects: projects) }
        if targets.isEmpty { return try body() }
        try manager.createDirectory(at: folder, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        var moved: [(URL, URL)] = []
        do {
            for file in targets {
                let temporary = folder.appendingPathComponent(UUID().uuidString)
                guard try validate(file, in: root, projects: projects), rename(file.path, temporary.path) == 0 else {
                    throw LocalDataFailure.changed
                }
                moved.append((file, temporary))
            }
            try body()
        } catch {
            for (original, temporary) in moved.reversed() {
                guard !manager.fileExists(atPath: original.path), rename(temporary.path, original.path) == 0 else {
                    throw NativeError.message(L10n.pick("Очистка прервана. Для восстановления оставлена папка ", "Cleanup was interrupted. Recovery folder retained at ") + folder.path)
                }
            }
            try manager.removeItem(at: folder)
            throw error
        }
        try manager.removeItem(at: folder)
    }
}
