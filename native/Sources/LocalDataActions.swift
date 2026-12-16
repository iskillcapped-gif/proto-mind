import AppKit
import WebKit

extension AppModel {
    func performLocal(_ action: LocalAction, impact: LocalImpact, deleteChats: Bool = false, confirmation: String = "") async throws {
        if action == .guest {
            guard !serviceClient.configuration.isGuest else { throw LocalDataFailure.invalid }
            return try await startGuestWindow()
        }
        if action == .reset && confirmation != "RESET" { throw LocalDataFailure.invalid }
        try requireLocalIdle(restarting: action.restart)
        guard try await LocalImpact.preview(action, app: self) == impact else { throw LocalDataFailure.changed }
        try requireLocalIdle(restarting: action.restart)
        if action.restart {
            localRestart = try prepareLocalRestart(login: action.login, deleting: deleteChats, chats: impact.chats)
            NSApp.terminate(nil)
            return
        }
        operationBusy = true
        defer { operationBusy = false }
        let root = serviceClient.configuration.stateDirectory
        let projects = conversations.compactMap(\.workspacePath).map { URL(fileURLWithPath: $0) }
        switch action {
        case .web:
            for panel in allWorkspacePanels {
                for tab in panel.tabs where impact.files.contains(tab.id.uuidString) {
                    if case .browser = tab.content { panel.close(tab.id) }
                }
            }
            browserSites.clear()
            for service in MessengerService.allCases { await messengers.clear(service, app: self) }
        case .attachments:
            for entry in attachmentLibrary.entries where impact.files.contains(entry.sha256) {
                try attachmentLibrary.remove(entry)
            }
            await attachmentLibrary.reload()
        case .logs, .copies:
            try await Task.detached {
                try ChatHistoryFiles.withLock(in: root, write: true) {
                    let files = try action == .copies ? LocalDataCatalog.recoveryCopies(root) : LocalProfileFiles.logs(in: root)
                    guard Set(files.map(\.path)) == impact.files else { throw LocalDataFailure.changed }
                    try LocalProfileFiles.stage(files, in: root, projects: projects) {}
                }
            }.value
            if action == .logs { workSessionsRequest = UUID(); invalidateSessionSpinePilot() }
        case .checkpoints, .protect:
            try saveHistory()
            let baseline = store.baseline, vault = store.protection.vault
            do {
                try await Task.detached(priority: .userInitiated) {
                    let isolated = ChatStore(directory: root, historyKey: vault)
                    _ = try isolated.load()
                    guard isolated.baseline == baseline else { throw LocalDataFailure.changed }
                    if case .protect(let enabled) = action {
                        try isolated.setProtection(enabled)
                    } else {
                        try isolated.clearCheckpoints(expected: impact.files)
                    }
                }.value
                if case .protect = action {
                    try ChatHistoryFiles.withLock(in: root, write: false) {
                        try store.protection.load()
                        guard try store.checkBaseline() == baseline else { throw LocalDataFailure.changed }
                        store.objectStamps = [:]
                        store.snapshotReferences = [:]
                    }
                }
                refreshHistoryBackups()
                objectWillChange.send()
            } catch {
                if FileManager.default.fileExists(atPath: store.protection.conversion.path) {
                    store.blockForIncompleteMigration()
                    report(HistoryProtection.pending)
                }
                throw error
            }
        case .guest, .reset, .login: throw LocalDataFailure.invalid
        }
    }
}
