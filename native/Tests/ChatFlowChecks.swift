import AppKit
import SwiftUI

extension NativeChecks {
    @MainActor static func galleryTaskFlow(app: AppModel, root: URL, file: (String) -> URL) async throws {
        var chat = Conversation()
        chat.workspacePath = root.path
        chat.provider = "codex"; chat.model = "gpt-6.2-sol"; chat.reasoningEffort = "low"
        let link = CodexTurnLink(runID: UUID(), accountID: nil, workspace: chat.workspacePath, mode: "chat")
        let usage: JSONValue = .object(["used": .number(108000), "window": .number(475000), "remaining": .number(79)])
        chat.messages = [
            ChatMessage(role: "user", text: "Проверь доступность навигации", codexLink: link),
            ChatMessage(role: "assistant", text: "Проверка пройдена.", codexLink: link, codexUsage: usage)
        ]
        chat.sessionGoal = ChatGoal(link: link, objective: "Проверить навигацию с клавиатуры во всех трёх окнах", budget: 180000, spent: 82412, seconds: 421)
        let caps: Set<String> = ["history","branch","goal","switch","terminals","ask","compact","review"]
        let state = app.execution(for: chat.id)
        app.conversations.append(chat)
        let original = L10n.language
        defer {
            state.clearTurn()
            app.conversations.removeAll { $0.id == chat.id }
            app.executions[chat.id] = nil
            L10n.language = original
        }
        for language in [InterfaceLanguage.russian, .english] {
            L10n.language = language
            try await galleryRender(TaskFlowView(app: app, id: chat.id, close: {}, previewCapabilities: caps),
                                    size: NSSize(width: 530, height: 620), dark: language == .russian,
                                    to: file("task-flow-idle-\(language.rawValue)"))
        }
        L10n.language = .russian
        state.running = true
        state.updateTarget = "example"
        state.flow.begin(link)
        state.flow.context = usage
        state.flow.capabilities = caps
        state.flow.models = ["gpt-6.2-sol", "gpt-6.3-astra"].compactMap { name in
            CodexModelOption(.object(["id": .string(name), "reasoning_efforts": .array([
                .object(["id": .string("high")]), .object(["id": .string("low")])
            ])]))
        }
        state.flow.applied = "6.3 Astra · Высокое"
        state.flow.terminals = .object(["rows": .array([.object(["command": .string("swift")])]), "processes":.array([.object([
            "command": .string("swift"), "cpu": .number(24.5), "pid": .number(122), "rss_kb": .number(218600)
        ])])])
        try await galleryRender(TaskFlowView(app: app, id: chat.id, close: {}, previewCapabilities: caps),
                                size: NSSize(width: 530, height: 620), dark: true, to: file("task-flow-active"))
        chat.nextTasks = [NextTask(text: "Проверь все три размера боковых окон"),
                          NextTask(text: "Подготовь сводку результатов и список изменённых файлов")]
        chat.draft = "Проверь ещё смену языка"
        let index = app.conversations.firstIndex { $0.id == chat.id }!
        app.conversations[index] = chat
        try await galleryRender(TaskFlowStrip(app: app, chat: chat, show: .constant(false)).padding(8),
                                size: NSSize(width: 360, height: 55), dark: true, to: file("task-flow-strip"))
        state.flow.approval = .object(["challenge": .string(UUID().uuidString), "details": .string("swift test --filter KeyboardNavigation"), "reason": .string("Нужен доступ к локальному кэшу сборки Swift.")])
        state.flow.capabilities = []
        try await galleryRender(TaskFlowView(app: app, id: chat.id, close: {}, previewCapabilities: caps),
                                size: NSSize(width: 530, height: 620), dark: true, to: file("task-flow-approval"))
    }
}

extension NativeChecks {
    @MainActor static func chatFlowChecks(fixture: URL, python: URL, root: URL) async throws {
        let suite = "pm-task-flow-" + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        let directory = root.appendingPathComponent("task-flow")
        let project = root.appendingPathComponent("flow-project").standardizedFileURL.resolvingSymlinksInPath()
        try FileManager.default.createDirectory(at: project, withIntermediateDirectories: true)
        let configuration = LaunchConfiguration(projectRoot: fixture, python: python, stateDirectory: directory)
        let app = AppModel(configuration: configuration, uiDefaults: defaults)
        defer { app.shutdown(); defaults.removePersistentDomain(forName: suite) }
        let id = app.selectedID!, index = app.conversations.firstIndex { $0.id == id }!
        app.conversations[index].provider = "mock"
        app.conversations[index].model = ""
        let state = app.execution(for: id)
        state.running = true
        state.flow.begin(nil)
        app.setComposer("check the readme")
        app.queueNext(id)
        app.setComposer("draft the note")
        app.queueNext(id)
        try check(app.composer.isEmpty && app.conversations[index].nextTasks.map(\.text) == ["check the readme", "draft the note"], "Next queues independently from steering")
        app.setComposer("keep my new draft")
        let reordered = app.updateQueue(id) { $0.reverse(); $0[0].text = "prepare the report" }
        let saved = try JSONDecoder().decode(Conversation.self, from: JSONEncoder().encode(app.conversations[index]))
        try check(reordered && saved.nextTasks.map(\.text) == ["prepare the report", "check the readme"]
                  && ChatFlow().lease == nil, "Saved items keep edits and order but never authorize automatic dispatch after restart")
        state.clearTurn()
        app.conversations[index].model = "different"
        await app.runNextTask(state)
        try check(state.flow.lease == nil && app.conversations[index].nextTasks.count == 2 &&
                  app.conversations[index].messages.isEmpty, "Selection change pauses queued work without consuming it")
        app.conversations[index].model = ""
        app.resumeNextTasks(id)
        for _ in 0..<300 {
            if !state.running && state.flow.lease == nil { break }
            try await Task.sleep(for: .milliseconds(40))
        }
        let responses = app.conversations[index].messages
        try check(responses.map(\.role) == ["user", "assistant", "user", "assistant"]
                  && responses.filter { $0.role == "user" }.map(\.text) == saved.nextTasks.map(\.text),
                  "Both saved jobs ran once in order via the real bridge. \(responses.last?.text.prefix(150) ?? "") \(state.flow.summary)")
        try check(app.composer == "keep my new draft" && app.conversations[index].nextTasks.isEmpty, "Queued work leaves the live draft alone")
        state.running = true
        app.setComposer("keep this pending")
        app.queueNext(id)
        app.pauseNextTasks(id)
        state.clearTurn()
        await app.runNextTask(state)
        try check(app.conversations[index].nextTasks.count == 1 && app.conversations[index].messages.count == 4, "Paused work stays pending")
        _ = app.updateQueue(id) { $0 = [] }

        let link = CodexTurnLink(runID: UUID(), accountID: nil, workspace: project.path, mode: "project")
        let proof = String(repeating: "a", count: 64)
        var chat = Conversation()
        chat.workspacePath = project.path
        chat.provider = "codex"
        chat.messages = [ChatMessage(role: "user", text: "find me", codexLink: link), ChatMessage(role: "report", text: "interrupted", isError: true)]
        try check(chat.missingCodexAnswer?.text == "find me", "Only the exact originating message is eligible for recovery")
        chat.codexAccountID = UUID()
        try check(chat.missingCodexAnswer == nil, "Different subscription cannot recover this message")
        chat.codexAccountID = nil
        chat.messages.append(ChatMessage(role: "assistant", text: "restored", codexLink: link, recovered: true))
        chat.sessionGoal = ChatGoal(link: link, objective: "Check the new screens", budget: 12000, spent: 771)
        let recovered = try JSONDecoder().decode(Conversation.self, from: JSONEncoder().encode(chat))
        try check(recovered.missingCodexAnswer == nil && recovered.latestCodexMessage("project")?.recovered == true
                  && recovered.latestCodexMessage("chat") == nil && recovered.sessionGoal?.spent == 771, "Recovery is idempotent and scoped to access mode")
        chat.sessionGoal?.spent = 12000
        try check(!app.exhaustedGoal(chat), "A budget reached in project mode does not block a chat-only queue")
        try check(!NextTask.valid("  /reset") && NextTask.valid("Explain /reset"), "Only regular messages go into Up next")
        state.running = true
        state.requestID = "flow-turn"
        state.flow.begin(link)
        func emit(_ name: String, _ data: [String:JSONValue], request: String = "flow-turn", target: UUID? = nil) {
            var event = data
            event["event"] = .string(name)
            event["request_id"] = .string(request)
            event["conversation_id"] = .string((target ?? id).uuidString)
            app.receiveExecutionEvent(.object(event), state: state)
        }
        let binding: [String:JSONValue] = ["capabilities":.array([.string("switch")]), "account_ref":.string(proof),
                                            "run_id":.string(link.runID.uuidString), "mode":.string(link.mode)]
        emit("codex_controls", binding, request:"old")
        emit("codex_controls", binding, target:UUID())
        try check(state.flow.capabilities.isEmpty, "No event crosses a task or conversation")
        emit("codex_controls", binding)
        emit("codex_context", ["usage":.object(["used":.number(50000)])])
        emit("codex_approval", ["challenge":.string(UUID().uuidString)])
        try check(state.flow.capabilities.contains("switch") && state.flow.accountProof == proof && state.flow.approval != nil
                  && state.flow.context?["used"].integer == 50000, "Turn-bound controls, context and approval arrive on one execution")
        let separate = UUID()
        state.flow.questionID = separate
        state.flow.questionLink = link
        state.flow.questionOwner = proof
        state.clearTurn()
        try check(state.flow.acceptsQuestion(separate, in: chat) && !state.flow.acceptsQuestion(UUID(), in: chat),
                  "A separate answer can finish after the main task, for the exact question only")
        var different = chat
        different.codexAccountID = UUID()
        try check(!state.flow.acceptsQuestion(separate, in: different), "Late answer cannot cross into another account")
        state.flow.begin(link)
        state.flow.receive(.object(["event":.string("codex_controls"), "run_id":.string(link.runID.uuidString),
                                    "mode":.string(link.mode), "account_ref":.string(String(repeating:"f", count:64))]))
        try check(state.flow.questionID == nil, "Re-authentication drops a late answer from the old account")
        state.clearTurn()
        emit("codex_approval", ["challenge":.string(UUID().uuidString)])
        try check(state.flow.approval == nil && state.flow.capabilities.isEmpty && state.flow.activeLink == nil,
                  "Late approval cannot arm a finished turn")

        app.conversations[index].workspacePath = project.path
        let url = project.appendingPathComponent("guide.md")
        try Data("First line\n".utf8).write(to: url, options: .atomic)
        let first = try await app.serviceClient.request("workspace_read", ["workspace_root": .string(project.path), "path": .string("guide.md")])
        let panel = app.workspacePanels.upper
        let file = WorkspaceTextPreview(conversationID: id, root: project.path, value: first)
        let tab = panel.open(.text(file))
        app.conversations[index].pendingFiles = [first]
        let watcher = PreviewRefresh()
        defer { watcher.stop() }
        watcher.watch(file, panel: panel, app: app)
        try Data("New line\n".utf8).write(to: url, options: .atomic)
        for _ in 0..<100 {
            if watcher.comparison != nil { break }
            try await Task.sleep(for: .milliseconds(40))
        }
        try check(panel.selectedID == tab && watcher.comparison?["patch"].text.contains("+New line") == true
                  && watcher.changedAttachment && app.conversations[index].pendingFiles == [first],
                  "Atomic save refreshes only the active preview, with a diff and no attachment replacement. \(watcher.warning)")
        try check(!panel.replaceCurrentPreview(file, with: first), "A delayed file update cannot overwrite a newer version")
        print("Native chat flow checks passed")
    }
}

extension NativeChecks {
    /// Optional end-to-end test, with an installed Codex and a loopback HTTP model.
    /// The temporary bridge uses a blank home, never the operator's subscription.
    @MainActor static func nativeCodexFlow(fixture: URL, service: URL, python: URL, root: URL) async throws {
        let project = root.appendingPathComponent("controls-app")
        let stateRoot = root.appendingPathComponent("controls-state")
        let folder = root.appendingPathComponent("controls-work")
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let work = folder.resolvingSymlinksInPath().standardizedFileURL
        try FileManager.default.copyItem(at: fixture, to: project)
        try FileManager.default.copyItem(at: service, to: project.appendingPathComponent("proto_mind/flow_fixture.py"))
        let bridge = project.appendingPathComponent("proto_mind/native_bridge.py")
        var code = try String(contentsOf: bridge, encoding: .utf8)
        code = code.replacingOccurrences(of: "class NativeBackend:", with: "from proto_mind.flow_fixture import FixtureSubscription\n\nclass NativeBackend:")
            .replacingOccurrences(of: "subscription_factory=CodexSubscription", with: "subscription_factory=FixtureSubscription")
        try check(code.contains("subscription_factory=FixtureSubscription"), "CLI test model installed in the disposable bridge")
        try code.write(to: bridge, atomically: true, encoding: .utf8)
        let suite = "pm-installed-cli-" + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        let app = AppModel(configuration: .init(projectRoot: project, python: python, stateDirectory: stateRoot), uiDefaults: defaults)
        defer { app.shutdown(); defaults.removePersistentDomain(forName: suite) }
        let id = app.selectedID!, index = app.conversations.firstIndex { $0.id == id }!
        await app.bindWorkspace(work.path)
        try check(app.conversations[index].workspacePath != nil, "Workspace selected through the normal project picker")
        app.conversations[index].provider = "codex"
        app.conversations[index].model = "gpt-6.2-sol"
        app.conversations[index].reasoningEffort = "low"
        app.cloudConsent = true
        let state = app.execution(for: id)
        await app.enableProjectAccess(id)
        try check(app.accessMode(app.conversations[index]) == "project" && app.agentGrants[id] == nil,
                  "Project access is granted without any full-access capability. \(app.error ?? state.status)")
        let mobile = try app.mobileTranscript(app.conversations[index], before: nil).chat
        try check(mobile.accessMode == "project" && !mobile.fullAccess && mobile.accessLabel == R("Правки проекта", "Project edits"),
                  "The paired device distinguishes project edits from chat and full desktop access")
        let send = Task { @MainActor in await app.submit("Verify the new setting") }
        for _ in 0..<400 {
            if FileManager.default.fileExists(atPath: root.appendingPathComponent("ready").path) && state.updateTarget != nil { break }
            if !state.running && app.messages.count > 1 { break }
            try await Task.sleep(for: .milliseconds(30))
        }
        try check(state.flow.capabilities.contains("switch") && state.flow.models.contains(where: { $0.id == "gpt-6.3-astra" })
                  && state.updateTarget != nil, "Active CLI turn exposes the live catalog. \(app.messages.last?.text.prefix(180) ?? "") \(state.status)")
        await app.codexLive(id, action: "switch", fields: ["model":.string("gpt-6.3-astra"), "effort":.string("high")])
        try check(state.flow.applied.lowercased().contains("astra") && app.selected?.model == "gpt-6.2-sol",
                  "Temporary CLI model acknowledged without changing the saved choice. \(state.flow.summary)")
        await app.codexLive(id, action: "ask", fields: ["text":.string("What is next?")])
        try check(state.flow.separateAnswer == "Reply 2" && app.messages.count == 1,
                  "Separate question uses the active turn without adding a conversation message. \(state.flow.summary)")
        await app.codexLive(id, action: "terminals")
        try check(state.flow.terminals != nil, "Terminal list responds during a live task")
        app.setComposer("Check one more thing")
        app.queueNext(id)
        app.setComposer("unsent")
        try Data().write(to: root.appendingPathComponent("proceed"))
        await send.value
        for _ in 0..<400 {
            if !state.running && state.flow.lease == nil { break }
            try await Task.sleep(for: .milliseconds(30))
        }
        let file = try String(contentsOf: work.appendingPathComponent("probe.txt"), encoding: .utf8)
        try check(file == "expected" && app.messages.count == 4 && app.messages.last?.text == "Reply 4" && app.composer == "unsent",
                  "Codex project edits, normal reply and next task survive the full Native path. \(app.messages.last?.text.prefix(220) ?? "") \(state.flow.summary)")
        let first = app.messages[1], last = app.messages[3]
        try check(first.text == "Reply 3" && last.codexUsage?["used"].integer == 12014 && app.accessMode(app.selected!) == "project",
                  "Only the two real answers and their own usage were saved")
        try check(first.codexApplied?.lowercased().contains("astra") == true && last.codexApplied == nil,
                  "Only the original turn records the CLI acknowledgement")
        guard let earlier = first.codexLink, let link = last.codexLink else { throw NativeError.message("Missing links") }
        // Simulate losing the UI reply after the provider saved it.
        app.conversations[index].messages.removeLast()
        await app.codexAction(id, action: "recover", link: link)
        try check(app.messages.last?.recovered == true && app.messages.last?.text == last.text && app.messages.last?.codexUsage == last.codexUsage, "Restore exact missed CLI reply. \(state.flow.summary)")
        await app.codexAction(id, action: "goal_set", link: link, fields: ["budget":.number(20000), "objective":.string("Inspect all windows")])
        try check(app.selected?.sessionGoal?.objective == "Inspect all windows", "Explicit goal confirmed. \(state.flow.summary)")
        await app.codexAction(id, action: "goal_clear", link: link)
        try check(app.selected?.sessionGoal == nil, "Goal removed, no unsolicited request")
        await app.codexAction(id, action: "branch", link: earlier)
        guard let branch = app.conversations.first(where: { $0.pendingBranch?.link == earlier }) else {
            throw NativeError.message("Missing branch. \(state.flow.summary)")
        }
        try check(app.provisionalPanelConversations.contains(branch.id) && app.messages.count == 4,
                  "A branch is provisional and leaves original messages untouched")
        await app.enableProjectAccess(branch.id)
        await app.submit(conversationID: branch.id, supplied: "Consider another solution")
        let forked = app.conversations.first { $0.id == branch.id }!
        try check(forked.pendingBranch == nil && forked.messages.last?.role == "assistant" && app.messages.count == 4 && app.selectedID == id,
                  "Separate bridge forks the selected turn, preserving the original. \(forked.messages.last?.text.prefix(200) ?? "")")
        await app.codexAction(id, action: "compact", link: link)
        try check(state.flow.compacted == link.runID && app.messages.count == 4, "Explicit compaction completed without an extra chat turn. \(state.flow.summary)")
        await app.codexAction(id, action: "goal_set", link: link, fields: ["budget":.number(2000), "objective":.string("Inspect all windows")])
        await app.submit("Check navigation")
        try check(app.selected?.sessionGoal?.exhausted == true && app.selected?.sessionGoal?.paused == true && app.messages.count == 6,
                  "Bound goal pauses at the soft budget with no extra turns. \(app.messages.last?.text.prefix(130) ?? "")")
        await app.codexAction(id, action: "goal_clear", link: link)
        print("Installed CLI loopback and native app flow passed")
    }
}
