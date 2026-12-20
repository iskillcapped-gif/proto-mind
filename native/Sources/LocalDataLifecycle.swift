import AppKit
import Foundation
import Security
import WebKit

/// Restart-only changes. Planning captures identities and complete chat values, never credentials.
struct LocalRestart {
    let login: LocalLogin?
    let deleteChats: Bool
    let affected: Set<UUID>
    let saved: Data
    let projects: [URL]
}

enum LocalDataLifecycle {
    static func resetDefaults(_ settings: UserDefaults, for config: LaunchConfiguration) {
        let directory = config.stateDirectory
        let long = ChatHistoryFormat.hash(Data(directory.standardizedFileURL.path.utf8))
        let mcp = String(ChatHistoryFormat.hash(Data(directory.path.utf8)).prefix(20))
        let scoped = ["proto-mind.codex-accounts." + long.prefix(20), "proto-mind.model-api." + long.prefix(20),
                      "proto-mind.mcp." + mcp]
        let suffix = ".v1." + long
        for key in settings.dictionaryRepresentation().keys
        where key.hasSuffix(suffix) || key.contains(suffix + ".") || scoped.contains(key) {
            settings.removeObject(forKey: key)
        }
        if !config.isGuest { settings.set(true, forKey: "reset." + FirstLaunch.key(for: config)) }
    }

    static func removeKeys(_ profile: URL) throws {
        try LiveVoiceKeychain(stateDirectory: profile).remove()
        try TelegramKeychain(profile: profile).remove()
        let api = String(ChatHistoryFormat.hash(Data(profile.standardizedFileURL.path.utf8)).prefix(20))
        let mcp = String(ChatHistoryFormat.hash(Data(profile.path.utf8)).prefix(20))
        for service in ["local.proto-mind.model-api." + api, "local.proto-mind.studio." + api, "local.proto-mind.mcp." + mcp] {
            let query: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service]
            let status = SecItemDelete(query as CFDictionary)
            guard status == errSecSuccess || status == errSecItemNotFound else {
                throw NativeError.message(L10n.pick("Не удалось удалить ключ из Связки ключей.", "Could not delete a key from Keychain."))
            }
        }
        try HistoryKeySource.keychain(profile).remove()
        try AutomationStore.keys(profile).remove()
        try ExternalAgents.grants(profile).remove()
    }

    static func deleteGuestFolder(_ config: LaunchConfiguration) throws {
        let manager = FileManager.default
        guard let root = config.guestRoot,
              root.deletingLastPathComponent().path == manager.temporaryDirectory.resolvingSymlinksInPath().path,
              root.lastPathComponent.hasPrefix("ProtoMind-Guest-"),
              UUID(uuidString: String(root.lastPathComponent.dropFirst("ProtoMind-Guest-".count))) != nil,
              config.stateDirectory.path == root.appendingPathComponent("native").path,
              config.projectRoot.path == root.appendingPathComponent("core").path else { throw LocalDataFailure.invalid }
        try ChatHistoryFiles.directory(root, create: false)
        guard !manager.fileExists(atPath: root.appendingPathComponent("ProtoMindWorktrees").path) else {
            throw LocalDataFailure.invalid
        }
        try manager.removeItem(at: root)
    }

    static func runHelper(_ config: LaunchConfiguration, reset plan: LocalRestart? = nil) throws {
        let state = config.stateDirectory.standardizedFileURL
        var request: [String: Any] = ["state": state.path, "operation": "claude-logout"]
        if let plan {
            request["operation"] = "reset-local-v1"
            request["confirmation"] = "RESET"
            request["manifest"] = ChatHistoryFormat.hash(plan.saved)
            request["projects"] = plan.projects.map(\.path)
            request["root"] = config.projectRoot.standardizedFileURL.path
        } else if !FileManager.default.fileExists(atPath: state.appendingPathComponent("claude-profile").path) {
            return
        }
        let input = try JSONSerialization.data(withJSONObject: request)
        guard input.count < 8 * 1024 * 1024 else { throw LocalDataFailure.invalid }
        let process = Process(), pipe = Pipe(), errors = Pipe()
        process.executableURL = config.python
        process.arguments = ["-B", "-m", "proto_mind.native_local_profile"]
        process.currentDirectoryURL = config.codeRoot
        var env = ProcessInfo.processInfo.environment.filter {
            ["HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "SHELL", "TMPDIR", "PATH"].contains($0.key)
        }
        env["PYTHONPATH"] = config.codeRoot.path
        env["PYTHONNOUSERSITE"] = "1"
        env["PROTO_MIND_DATA_DIR"] = config.projectRoot.appendingPathComponent("proto_mind/data").path
        process.environment = env
        process.standardInput = pipe; process.standardOutput = FileHandle.nullDevice; process.standardError = errors
        try process.run()
        do { try pipe.fileHandleForWriting.write(contentsOf: input) }
        catch { try? pipe.fileHandleForWriting.close(); process.waitUntilExit(); throw error }
        try pipe.fileHandleForWriting.close()
        let output = errors.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        guard process.terminationStatus == 0 else {
            let message = String(decoding: output.prefix(600), as: UTF8.self)
            throw NativeError.message(L10n.pick("Не удалось завершить очистку. ", "Could not finish cleanup. ") + message)
        }
    }
}

extension AppModel {
    var maintenanceClients: [BridgeClient] {
        [serviceClient] + codexAccounts.items.map(\.client) + executions.values.map(\.client)
    }
    var localDataBusy: Bool {
        globalBusy || studio.busy || showMe.busy || downloads.busy || dictation.active || liveVoice.inCall ||
            privateBackupRestartRequired || privateBackup.pending || privateBackup.working ||
            claudeAuthenticating || claudeAuthenticationTerminal?.running == true ||
            maintenanceClients.contains(where: \.turnOutstanding) ||
            codexAccounts.items.contains { $0.connecting || $0.loginPending || $0.usage.resetting } ||
            loadingDroppedAttachments || !messengers.clearing.isEmpty
    }

    func requireLocalIdle(restarting: Bool = false) throws {
        if localDataBusy || store.writeBlocked || localRestart != nil {
            throw NativeError.message(L10n.pick("Завершите активные задачи, вход, голос и загрузки. Проверьте, что история сохранена.",
                                               "Finish tasks, sign-in, voice and downloads, and check that history is saved."))
        }
        if restarting && allWorkspacePanels.flatMap(\.tabs).contains(where: { tab in
            if case .terminal(let terminal) = tab.content { return terminal.running }
            return false
        }) {
            throw NativeError.message(L10n.pick("Закройте работающие терминалы перед перезапуском.", "Close active terminals before restarting."))
        }
    }

    func startGuestWindow() async throws {
        let options = NSWorkspace.OpenConfiguration()
        options.createsNewApplicationInstance = true
        options.arguments = ["--guest"]
        _ = try await NSWorkspace.shared.openApplication(at: Bundle.main.bundleURL, configuration: options)
    }

    func prepareLocalRestart(login: LocalLogin?, deleting: Bool, chats: Set<UUID>) throws -> LocalRestart {
        try requireLocalIdle(restarting: true)
        guard !serviceClient.configuration.isGuest else { throw LocalDataFailure.invalid }
        let archive = currentHistoryArchive
        guard Set(archive.conversations.filter { login?.owns($0) ?? true }.map(\.id)) == chats else {
            throw LocalDataFailure.changed
        }
        try saveHistory()
        guard let saved = store.baseline else { throw LocalDataFailure.changed }
        let projects = Set(archive.conversations.compactMap(\.workspacePath)).map { URL(fileURLWithPath: $0) }
        if let login {
            for location in login.locations {
                _ = try LocalProfileFiles.validate(store.directory.appendingPathComponent(location), in: store.directory, projects: projects)
            }
        }
        return LocalRestart(login: login, deleteChats: deleting, affected: chats, saved: saved, projects: projects)
    }

    func revokeLocalAccess(_ ids: Set<UUID>) throws {
        for id in ids {
            if mobile.state.allowed.contains(id) { try mobile.allow(id, enabled: false) }
            if telegram.state.allowed.contains(id) { try telegram.allow(id, enabled: false) }
        }
        if rememberedAgentAccess.contains(where: { ids.contains($0.conversationID) }) {
            rememberedAgentAccess.removeAll { ids.contains($0.conversationID) }
            try savePreferences()
        }
    }

    /// Called only after the exit gate accepted. No fork of a guest may touch personal defaults.
    func finishLocalExit(removeKeys: (URL) throws -> Void = LocalDataLifecycle.removeKeys) async throws {
        let config = serviceClient.configuration
        let plan = localRestart
        let clients = maintenanceClients
        shutdown()
        await attachmentLibrary.waitForCopies()
        for _ in 0..<300 {
            if !clients.contains(where: \.bridgeIsRunning) { break }
            try await Task.sleep(nanoseconds: 100_000_000)
        }
        guard !clients.contains(where: \.bridgeIsRunning) else {
            throw NativeError.message(L10n.pick("Службы ещё завершаются. Профиль остался на диске.",
                                               "Services are still shutting down. The profile was retained on disk."))
        }
        if config.isGuest {
            defer { LocalDataLifecycle.resetDefaults(learningDefaults, for: config) }
            var failure: Error?
            do { try await Task.detached { try LocalDataLifecycle.runHelper(config) }.value } catch { failure = error }
            do { try removeKeys(config.stateDirectory) } catch { failure = error }
            try LocalDataLifecycle.deleteGuestFolder(config)
            if let failure { throw failure }
            return
        }
        guard let plan, plan.saved == store.baseline else { throw LocalDataFailure.changed }
        if let login = plan.login {
            try revokeLocalAccess(plan.affected)
            if login == .claude { try await Task.detached { try LocalDataLifecycle.runHelper(config) }.value }
            try await Task.detached {
                let isolated = ChatStore(directory: config.stateDirectory)
                _ = try isolated.load()
                guard isolated.baseline == plan.saved else { throw LocalDataFailure.changed }
                try isolated.forget(login, expected: plan.affected, deleteChats: plan.deleteChats, projects: plan.projects)
            }.value
            if case .codex(let key) = login { codexAccounts.removeLocalLabel(key) }
        } else {
            try await Task.detached { try LocalDataLifecycle.runHelper(config, reset: plan) }.value
            LocalDataLifecycle.resetDefaults(learningDefaults, for: config)
            for service in MessengerService.allCases { await messengers.clear(service, app: self) }
            try removeKeys(config.stateDirectory)
        }
    }

    func reopenAfterMaintenance() async throws {
        guard !serviceClient.configuration.isGuest else { return }
        let options = NSWorkspace.OpenConfiguration()
        options.createsNewApplicationInstance = true
        let config = serviceClient.configuration
        options.arguments = config.isPortable ? ["--profile-root", config.stateDirectory.deletingLastPathComponent().path]
            : ["--state-dir", config.stateDirectory.path, "--project-root", config.projectRoot.path, "--python", config.python.path]
        _ = try await NSWorkspace.shared.openApplication(at: Bundle.main.bundleURL, configuration: options)
    }
}
