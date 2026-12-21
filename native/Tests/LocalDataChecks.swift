import AppKit
import WebKit

extension NativeChecks {
    @MainActor
    static func localData(root: URL) async throws {
        _ = NSApplication.shared
        let manager = FileManager.default
        let disposable = root.appendingPathComponent("local-review", isDirectory: true)
        let main = disposable.appendingPathComponent("profile", isDirectory: true)
        let config = LaunchConfiguration(projectRoot: disposable.appendingPathComponent("core"),
                                         python: root, stateDirectory: main)
        let label = "local.proto-mind.privacy.tests." + UUID().uuidString
        guard let defaults = UserDefaults(suiteName: label) else { throw LocalDataFailure.invalid }
        defer { defaults.removePersistentDomain(forName: label) }
        func write(_ text: String, _ file: URL) throws {
            try manager.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
            try Data(text.utf8).write(to: file)
        }
        let guest = try config.temporaryGuest()
        let guestRoot = guest.guestRoot!
        defer { try? LocalDataLifecycle.deleteGuestFolder(guest) }
        try check(guest.isPortable && guest.codeRoot == config.projectRoot && guest.projectRoot != config.projectRoot
                  && guest.stateDirectory != main && guest.isGuest, "A guest retains code, never the parent data paths")
        try write("User file", disposable.appendingPathComponent("file.md"))
        try write("Guest chat", guest.stateDirectory.appendingPathComponent("sample"))
        let web = MessengerConnections(profile: guest.stateDirectory, temporary: true)
        try check(!web.store(.telegram).isPersistent && web.store(.telegram) === web.store(.telegram)
                  && web.store(.telegram) !== web.store(.whatsapp), "Guest website data is ephemeral and split by service")
        let personal = NativeUIPreference.key("browserDownloads", stateDirectory: main)
        let transient = NativeUIPreference.key("browserDownloads", stateDirectory: guest.stateDirectory)
        defaults.set("keep", forKey: personal)
        defaults.set("remove", forKey: transient)
        let subkey = NativeUIPreference.key("voice", stateDirectory: guest.stateDirectory) + ".speaker"
        defaults.set("remove", forKey: subkey)
        FirstLaunch.dismiss(guest, defaults: defaults)
        LocalDataLifecycle.resetDefaults(defaults, for: guest)
        try check(defaults.string(forKey: personal) == "keep" && defaults.object(forKey: transient) == nil
                  && defaults.object(forKey: subkey) == nil && FirstLaunch.shouldPresent(guest, defaults: defaults),
                  "Only the guest's scoped preferences are erased")
        var rejected = false
        do { try LocalDataLifecycle.deleteGuestFolder(config) } catch { rejected = true }
        try check(rejected, "Personal profile is not a guest")
        try LocalDataLifecycle.deleteGuestFolder(guest)
        try check(!manager.fileExists(atPath: guestRoot.path) && manager.fileExists(atPath: disposable.appendingPathComponent("file.md").path),
                  "Guest cleanup preserved external user files")
        LocalDataLifecycle.resetDefaults(defaults, for: config)
        try check(FirstLaunch.shouldPresent(config, defaults: defaults), "Reset opens onboarding even in the development app")
        FirstLaunch.dismiss(config, defaults: defaults)
        try check(!FirstLaunch.shouldPresent(config, defaults: defaults), "Onboarding dismisses after reset")

        let localKey = HistoryKeySource(load: { _ in Data(repeating: 34, count: 32) }, remove: {})
        let profile = ChatStore(directory: main, historyKey: localKey)
        let app = AppModel(configuration: config, historyStore: profile, uiDefaults: defaults)
        defer { app.shutdown() }
        let loginA = try app.codexAccounts.create(name: "Private")
        let loginB = try app.codexAccounts.create(name: "Spare")
        let origin = app.conversations[0].id
        app.conversations[0].provider = "codex"
        app.conversations[0].codexAccountID = loginA.accountID
        app.conversations[0].messages = [ChatMessage(role: "user", text: "realistic draft")]
        try app.saveHistory()
        let plan = LocalAction.login(.codex(loginA.accountID), "Private")
        let removal = try await LocalImpact.preview(plan, app: app)
        try check(removal.chats == [origin] && removal.messages == 1, "Profile preview counts the correct account")
        let missingID = UUID()
        let orphan = main.appendingPathComponent("codex-accounts/" + missingID.uuidString.lowercased() + "/codex-profile/auth.json")
        try write("sample", orphan)
        let catalog = LocalDataCatalog.scan(config)
        try check(catalog.extraAccounts == [missingID] && catalog.history > 0 &&
                  catalog.accounts[LocalLogin.codex(missingID).id] == 6, "Disk-only accounts remain visible and sized")
        var draft = Conversation()
        draft.draft = "Keep this draft"
        var archived = Conversation()
        archived.archived = true
        app.conversations.append(contentsOf: [Conversation(), draft, archived])
        let countReview = try await LocalImpact.preview(.reset, app: app)
        try check(countReview.chats.count == 4 && countReview.listed == 3 && countReview.messages == 1,
                  "Cleanup omits untouched windows from totals but includes drafts and archived chats")
        app.conversations.removeLast(3)
        let beforeReset = try await LocalImpact.preview(.reset, app: app)
        var stopped = false
        do { try await app.performLocal(.reset, impact: beforeReset, confirmation: "reset") } catch { stopped = true }
        try check(stopped && app.localRestart == nil, "Only the exact confirmation allows reset")
        app.operationBusy = true
        stopped = false
        do { _ = try app.prepareLocalRestart(login: plan.login, deleting: false, chats: [origin]) } catch { stopped = true }
        app.operationBusy = false
        try check(stopped && app.localRestart == nil, "Do not interrupt an active operation for cleanup")
        try app.mobile.allow(origin, enabled: true)
        try app.telegram.allow(origin, enabled: true)
        app.rememberedAgentAccess = [RememberedAgentAccess(conversationID: origin, workspace: nil)]
        try app.revokeLocalAccess([origin])
        try check(app.rememberedAgentAccess.isEmpty && !app.telegram.state.allowed.contains(origin)
                  && !app.mobile.state.allowed.contains(origin), "Detached chats lose remote sharing and remembered access")
        for enable in [true, false] {
            let protection = try await LocalImpact.preview(.protect(enable), app: app)
            try await app.performLocal(.protect(enable), impact: protection)
            try check(app.store.protection.active == enable, "Data settings adopt verified history mode")
            app.conversations[0].title = enable ? "Protected" : "Returned"
            try app.saveHistory()
            try check(try ChatStore(directory: main, historyKey: localKey).load().conversations.first?.title == app.conversations[0].title,
                      "History remains writable after the setting changes")
        }
        let stale = try await LocalImpact.preview(.checkpoints, app: app)
        app.conversations[0].title = "Updated"
        try app.saveHistory()
        stopped = false
        do { try await app.performLocal(.checkpoints, impact: stale) } catch { stopped = true }
        try check(stopped && !app.operationBusy, "A stale cleanup preview cannot erase newer snapshots")
        let fresh = try await LocalImpact.preview(.checkpoints, app: app)
        try await app.performLocal(.checkpoints, impact: fresh)
        try check(try app.store.backups().isEmpty && app.conversations[0].title == "Updated", "Verified cleanup preserves the active chat")
        app.codexAccounts.removeLocalLabel(loginB.accountID)
        try check(app.codexAccounts.items.count == 2 && app.codexAccounts.items.last === loginA, "Only the selected profile name is dropped")
        var disconnected = app.conversations[0]
        disconnected.provider = "detached"
        stopped = false
        do { try app.requireConversationAccount(disconnected) } catch { stopped = true }
        try check(stopped, "Detached chats cannot send through the fallback login")

        for encrypt in [false, true] {
            let folder = main.appendingPathComponent(encrypt ? "sealed" : "plain")
            let key = HistoryKeySource(load: { _ in Data(repeating: 97, count: 32) }, remove: {})
            let store = ChatStore(directory: folder, historyKey: key)
            _ = try store.load()
            let id = UUID()
            let login = LocalLogin.codex(id)
            let file = folder.appendingPathComponent(login.locations[0] + "/auth.json")
            let work = file.deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("codex-empty-workspace/document.md")
            try write("keep", work)
            let other = folder.appendingPathComponent("codex-profile/auth.json")
            try write("dummy", file); try write("keep", other)
            var one = Conversation(), two = Conversation(), third = Conversation(), fourth = Conversation()
            one.provider = "codex"; one.codexAccountID = id; one.archived = true; one.draft = "draft"
            one.messages = [ChatMessage(role: "user", text: "retained after disconnect")]
            two.provider = "codex"; two.draft = "main chat"
            third.provider = "claude"; third.draft = "will delete"
            fourth.provider = "api"; fourth.codexAccountID = id; fourth.draft = "different login"
            var archive = ChatArchive(conversations: [one, two, third, fourth], selectedID: third.id)
            try store.save(archive)
            archive.conversations[1].draft += "."
            try store.save(archive)
            if encrypt { try store.setProtection(true) }
            let before = store.baseline
            var aborted = false
            do {
                try store.forget(login, expected: [one.id], deleteChats: false, projects: [], beforePublish: {
                    throw CocoaError(.fileWriteOutOfSpace)
                })
            } catch { aborted = true }
            try check(aborted && store.baseline == before && manager.fileExists(atPath: file.path),
                      "Failed publish restores staged credentials and keeps old history")
            var wrong = false
            do { try store.forget(login, expected: [two.id], deleteChats: true, projects: []) } catch { wrong = true }
            try check(wrong && manager.fileExists(atPath: file.path), "Changed profile preview blocks deletion")
            try store.forget(login, expected: [one.id], deleteChats: false, projects: [])
            let after = try store.load()
            try check(manager.fileExists(atPath: work.path), "Kept a user document in a secondary CLI workspace")
            try check(after.conversations[0].provider == "detached" && after.conversations[0].codexAccountID == nil
                      && after.conversations[0].messages == one.messages && after.conversations[0].draft == one.draft,
                      "Archived chats keep content without silent rerouting")
            try check(after.conversations[3].provider == "api" && after.conversations[3].codexAccountID == nil
                      && after.conversations[1] == archive.conversations[1] && !manager.fileExists(atPath: file.path)
                      && manager.fileExists(atPath: other.path), "Removing a secondary account keeps the primary login and unrelated chats")
            let stale = folder.appendingPathComponent("claude-profile/backups/old.json")
            try write("dummy old backup", stale)
            let log = UUID()
            let logFile = folder.appendingPathComponent("work_sessions/\(log.uuidString).json")
            try write(#"{"schema":"proto_mind.native_work_session.v1","id":"\#(log.uuidString)","conversation_id":"\#(third.id.uuidString)","status":"completed"}"#, logFile)
            try store.forget(.claude, expected: [third.id], deleteChats: true, projects: [])
            let final = try store.load()
            try check(!manager.fileExists(atPath: logFile.path) && !manager.fileExists(atPath: stale.path)
                      && !final.conversations.contains(where: { $0.id == third.id }) && final.selectedID != third.id,
                      "Removing Claude with chats clears only bound logs and CLI backups")
            let snapshots = try store.backups()
            try check(!snapshots.isEmpty, "Other chats keep recovery points")
            for old in snapshots {
                let preview = try store.previewBackup(at: old.url)
                try check(!preview.archive.conversations.contains(where: { $0.id == third.id || $0.codexAccountID == id }),
                          "Built-in recovery cannot revive a deleted login or its removed chat")
            }
            try store.clearCheckpoints(expected: Set(snapshots.map(\.id)))
            let readback = ChatStore(directory: folder, historyKey: key)
            try check(try readback.load().conversations == final.conversations && readback.backups().isEmpty
                      && readback.protection.active == encrypt, "Clearing checkpoints preserves current verified history and protection")
        }
    }
}

extension NativeChecks {
    @MainActor
    static func localDataLifecycle(root: URL, fixture: URL, python: URL) async throws {
        let manager = FileManager.default
        let disposable = root.appendingPathComponent("profile-cycle-" + UUID().uuidString)
        let state = disposable.appendingPathComponent("native", isDirectory: true)
        let config = LaunchConfiguration(projectRoot: disposable.appendingPathComponent("core", isDirectory: true),
                                         python: python, stateDirectory: state, sourceRoot: fixture, isPortable: true)
        let name = "local.proto-mind.tests." + UUID().uuidString
        guard let settings = UserDefaults(suiteName: name) else { throw LocalDataFailure.invalid }
        defer { settings.removePersistentDomain(forName: name) }
        let start = AppModel(configuration: config, uiDefaults: settings)
        defer { start.shutdown() }
        let client = start.serviceClient
        _ = try await client.request("bootstrap")
        let added = try start.codexAccounts.create(name: "Remove this one")
        let id = start.conversations[0].id
        start.conversations[0].provider = "codex"
        start.conversations[0].codexAccountID = added.accountID
        start.conversations[0].messages = [ChatMessage(role: "assistant", text: "private fixture")]
        try start.saveHistory()
        let document = disposable.appendingPathComponent("unrelated.txt")
        try Data("keep".utf8).write(to: document)
        try start.mobile.allow(id, enabled: true)
        try start.telegram.allow(id, enabled: true)
        start.localRestart = try start.prepareLocalRestart(login: .codex(added.accountID), deleting: false, chats: [id])
        try await start.finishLocalExit { _ in throw LocalDataFailure.invalid }
        try check(!client.bridgeIsRunning, "Finishing a profile review waits for the live bridge to exit")
        let next = AppModel(configuration: config, uiDefaults: settings)
        defer { next.shutdown() }
        try check(next.codexAccounts.items.count == 1 && next.conversations.first?.provider == "detached"
                  && next.conversations.first?.messages.first?.text == "private fixture", "Reopen shows the retained chat and no resurrected profile")
        try check(next.mobile.state.allowed.isEmpty && next.telegram.state.allowed.isEmpty,
                  "Revoked device access remains revoked after restart")
        _ = try await next.serviceClient.request("bootstrap")
        let guest = try config.temporaryGuest()
        defer { try? LocalDataLifecycle.deleteGuestFolder(guest) }
        let visitor = AppModel(configuration: guest, uiDefaults: settings)
        defer { visitor.shutdown() }
        _ = try await visitor.serviceClient.request("bootstrap")
        try check(visitor.conversations.allSatisfy(\.messages.isEmpty) && !visitor.cloudConsent, "Guest bootstraps an empty core beside the regular profile")
        try visitor.saveHistory()
        var removed = [URL]()
        try await visitor.finishLocalExit { removed.append($0) }
        try check(removed == [guest.stateDirectory] && !manager.fileExists(atPath: guest.guestRoot!.path)
                  && manager.fileExists(atPath: next.store.url.path), "Normal guest exit removed only its generated scope")
        FirstLaunch.dismiss(config, defaults: settings)
        next.localRestart = try next.prepareLocalRestart(login: nil, deleting: true, chats: [id])
        try await next.finishLocalExit { removed.append($0) }
        try check(removed == [guest.stateDirectory, state] && !manager.fileExists(atPath: next.store.url.path)
                  && !manager.fileExists(atPath: next.mobile.store.file.path)
                  && !manager.fileExists(atPath: next.telegram.store.directory.appendingPathComponent("state.json").path)
                  && FirstLaunch.shouldPresent(config, defaults: settings), "Core reset and scoped key cleanup restore onboarding")
        let clean = AppModel(configuration: config, uiDefaults: settings)
        defer { clean.shutdown() }
        _ = try await clean.serviceClient.request("bootstrap")
        try check(try Data(contentsOf: document) == Data("keep".utf8) && clean.conversations.allSatisfy(\.isUntouched)
                  && !clean.cloudConsent, "Reopened clean core has no prior chat and the control file is intact")
        try await shutdownDuringBootstrap(root: root, python: python)
        try await malformedBridgeReply(root: root, python: python)
    }

    @MainActor private static func malformedBridgeReply(root: URL, python: URL) async throws {
        let fixture = root.appendingPathComponent("malformed-bridge")
        let package = fixture.appendingPathComponent("proto_mind")
        try FileManager.default.createDirectory(at: package, withIntermediateDirectories: true)
        for name in ["__init__.py", "main.py"] { try Data().write(to: package.appendingPathComponent(name)) }
        try Data("""
        import sys, json
        from pathlib import Path
        first = json.loads(sys.stdin.readline())
        path = Path("launches")
        with path.open("a") as out: out.write("x")
        if first["method"] == "bad":
            print('{"id":[],"result":{}}', flush=True)
        else:
            print(json.dumps({"id":first["id"],"result":{"ok":True}}),flush=True)
        sys.stdin.read()
        """.utf8).write(to: package.appendingPathComponent("native_bridge.py"))
        let client = BridgeClient(configuration: LaunchConfiguration(projectRoot: fixture.appendingPathComponent("core"),
            python: python, stateDirectory: fixture.appendingPathComponent("state"), sourceRoot: fixture))
        defer { client.shutdown() }
        var refused = false
        do { _ = try await client.request("bad") } catch { refused = true }
        for _ in 0..<400 where client.bridgeIsRunning { try await Task.sleep(for: .milliseconds(10)) }
        let counter = fixture.appendingPathComponent("launches")
        try check(refused && !client.bridgeIsRunning && (try String(contentsOf: counter, encoding: .utf8)) == "x",
                  "Malformed reply retires one private connection without replay")
        let again = try await client.request("fresh")
        try check(again["ok"].flag && (try String(contentsOf: counter, encoding: .utf8)) == "xx",
                  "An explicit request reopens the bridge after a protocol error")
    }

    /// The Python executor may still be flushing a large bootstrap reply after stdin closes.
    @MainActor private static func shutdownDuringBootstrap(root: URL, python: URL) async throws {
        let fixture = root.appendingPathComponent("shutdown-bridge")
        let package = fixture.appendingPathComponent("proto_mind")
        try FileManager.default.createDirectory(at: package, withIntermediateDirectories: true)
        for name in ["__init__.py", "main.py"] { try Data().write(to: package.appendingPathComponent(name)) }
        try Data("""
        import sys, json
        from pathlib import Path
        first = json.loads(sys.stdin.readline())
        Path('ready').touch()
        sys.stdin.read()
        print(json.dumps({'event':'ignored','payload':'x'*1048576}), flush=True)
        print(json.dumps({'id':first['id'],'result':{}}), flush=True)
        Path('finished').touch()
        """.utf8).write(to: package.appendingPathComponent("native_bridge.py"))
        let client = BridgeClient(configuration: LaunchConfiguration(projectRoot: fixture.appendingPathComponent("core"),
            python: python, stateDirectory: fixture.appendingPathComponent("state"), sourceRoot: fixture))
        var events = 0
        client.onEvent = { _ in events += 1 }
        let request = Task { try await client.request("bootstrap") }
        defer { client.shutdown() }
        for _ in 0..<400 {
            if FileManager.default.fileExists(atPath: fixture.appendingPathComponent("ready").path) { break }
            try await Task.sleep(for: .milliseconds(10))
        }
        client.shutdown()
        if case .success = await request.result { try check(false, "An interrupted request cannot succeed") }
        for _ in 0..<400 where client.bridgeIsRunning { try await Task.sleep(for: .milliseconds(10)) }
        try check(!client.bridgeIsRunning && FileManager.default.fileExists(atPath: fixture.appendingPathComponent("finished").path),
                  "Closing during bootstrap drains a final reply larger than the output pipe")
        try check(events == 0 && !client.connected, "A draining bridge cannot publish late events")
    }
}
