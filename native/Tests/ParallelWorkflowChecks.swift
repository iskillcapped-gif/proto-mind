import AppKit
import Foundation

extension NativeChecks {
    @MainActor static func parallelWorkflowChecks(fixture: URL, python: URL, root: URL) async throws {
        let suite = "pm-parallel-" + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        let profile = root.appendingPathComponent("parallel-workflow-state")
        let app = AppModel(configuration: LaunchConfiguration(projectRoot: fixture, python: python, stateDirectory: profile), uiDefaults: defaults)
        defer { app.shutdown(); defaults.removePersistentDomain(forName: suite) }
        let a = app.selectedID!
        let ai = app.conversations.firstIndex { $0.id == a }!
        let project = root.appendingPathComponent("layout-fixture")
        try FileManager.default.createDirectory(at: project, withIntermediateDirectories: true)
        let file = project.appendingPathComponent("brief.md")
        try Data("Current brief".utf8).write(to: file)
        app.conversations[ai].workspacePath = project.path
        app.conversations[ai].messages = [ChatMessage(role: "user", text: "First"), ChatMessage(role: "assistant", text: "Old answer"),
                                          ChatMessage(role: "user", text: "Interrupted")]
        let voice = try app.liveVoiceTaskStatus(a)
        try check(voice["status"].text == "needs_attention" && voice["answer"].text.isEmpty &&
                  app.mobileChat(app.conversations[ai]).status == "needs_attention", "Interrupted turns never borrow older answers")
        var b = Conversation()
        b.workspacePath = project.path
        b.messages = (0..<28).map { _ in ChatMessage(role: "user", text: String(repeating: "a", count: 9000)) }
        b.messages.append(ChatMessage(role: "assistant", text: "Latest message"))
        app.conversations.append(b)
        let page = try app.mobileTranscript(b, before: nil)
        let older = try app.mobileTranscript(b, before: page.before)
        try check(page.messages.last?.text == "Latest message" && page.before != nil &&
                  (older.messages + page.messages).map(\.id) == b.messages.map(\.id) && !page.messages.contains(where: \.truncated),
                  "The newest phone page fits whole rows and pagination loses no messages")
        let task = app.execution(for: a)
        let first = task.beginPreparation()
        try check(app.mobileChat(app.conversations[ai]).runID == first, "The phone can stop a preparing task by ID")
        await app.stop(conversationID: a)
        let second = task.beginPreparation()
        task.finishPreparation(first)
        try check(task.activeRunID == second, "A cancelled preflight cannot clear a replacement turn")
        await app.openProjectMemory(conversationID: b.id)
        try check(app.projectMemory?.locked == false && app.projectMemory?.error == nil, "Idle chat B can use project memory while A runs")
        app.projectMemory?.close()
        task.finishPreparation(second)
        let panel = app.desktop.companions.surface(.first).panel
        let other = app.desktop.companions.surface(.second).panel
        panel.open(.conversation(b.id))
        await app.openWorkspaceFile(file, from: app.conversations[ai], in: other, requiresSelection: false)
        try check(other.tabs.count == 1, "Layout fixture opens a project document")
        app.desktop.companions.toggle(.first)
        app.desktop.companions.toggle(.second)
        app.desktop.companions.setTopFraction(0.61)
        let inner = app.workspacePanels.upper
        inner.open(.terminal(WorkspaceTerminal(directory: project, conversationID: a)))
        app.projectLayouts.save(app, path: project.path)
        try check(app.projectLayouts.saved(project.path) && !app.projectLayouts.saved(root.path)
                  && ProjectLayouts.origin(URL(string: "https://example.com/a?key=private#fragment")) == "https://example.com",
                  "Layouts are project-specific and do not store private page paths, queries or fragments")
        panel.closeAll(); other.closeAll(); inner.closeAll()
        app.desktop.companions.toggle(.first)
        app.desktop.companions.setTopFraction(0.5)
        app.select(b.id)
        app.setComposer("keep B")
        let restored = ProjectLayouts(directory: profile, defaults: defaults)
        await restored.restore(app, path: project.path)
        try check(app.selectedID == a && panel.sourceConversationID == b.id && other.sourceConversationID == a
                  && app.desktop.companions.surface(.first).visible && app.desktop.companions.topFraction == 0.61
                  && app.conversations.first(where: { $0.id == b.id })?.draft == "keep B",
                  "Restoring from saved preferences reopens both windows, split and main chat without consuming the draft")
        guard case .terminal(let terminal) = inner.selected?.content else { throw NativeError.message("Expected dormant shell tab") }
        try check(!terminal.started && !app.anyTaskRunning, "Layout restoration executes no shell or provider requests")
        await restored.restore(app, path: project.path)
        try check(panel.tabs.count == 1 && other.tabs.count == 1 && inner.tabs.count == 1, "Restoring twice reuses tabs")
        restored.remove(project.path)
        try check(!app.projectLayouts.saved(project.path), "Forgetting a layout deletes its preference")
        let connection = app.execution(for: b.id).client
        _ = try await connection.request("describe", ["text": .string("hello")])
        app.archiveConversation(b.id, archived: true)
        try check(!connection.connected, "Archiving an idle conversation releases its Python connection")
        app.archiveConversation(b.id, archived: false)
        _ = try await connection.request("describe", ["text": .string("hello")])
        try check(connection.connected && app.conversations.contains(where: { $0.id == b.id && $0.draft == "keep B" }), "Unarchiving reconnects with the original draft")
        app.releaseIdleBridges(now: Date().addingTimeInterval(620))
        try check(!connection.connected, "A stale background connection retires on the idle sweep")
        let queue = app.computerUse.queue
        let ticket = ComputerInputQueue.Ticket(conversation: a, request: "a")
        let queued = ComputerInputQueue.Ticket(conversation: b.id, request: "b")
        let last = ComputerInputQueue.Ticket(conversation: a, request: "c")
        try await queue.acquire(ticket)
        let waiting = Task { @MainActor in try await queue.acquire(queued) }
        let next = Task { @MainActor in try await queue.acquire(last) }
        for _ in 0..<100 where queue.waiting.count != 2 { await Task.yield() }
        try check(queue.owner == ticket && queue.waiting == [queued, last], "Only one task can hold the input queue")
        waiting.cancel()
        _ = try? await waiting.value
        queue.release(queued)
        try check(queue.owner == ticket && queue.waiting == [last], "A stopped waiter leaves FIFO without releasing someone else's input")
        queue.release(ticket)
        try await next.value
        try check(queue.owner == last && queue.waiting.isEmpty, "FIFO advances once the owner finishes cleanup")
        queue.release(last)
        let wait = JSONValue.object(["action": .string("wait"), "amount": .number(30)])
        try check((try? ComputerUseController.plan(batch: Array(repeating: wait, count: 16), capture: nil)) == nil,
                  "A 480 second batch cannot start under the 90 second tool deadline")
        let control = app.computerUse
        let owner = ComputerInputQueue.Ticket(conversation: a, request: "in-flight")
        try await control.queue.acquire(owner)
        task.running = true
        task.requestID = owner.request
        task.workspaceToolsAllowed = true
        control.claim(owner) { if !task.workspaceToolsAllowed { throw CancellationError() } }
        let plan = try ComputerUseController.plan(batch: [wait, .object(["action": .string("click")])], capture: nil)
        var dispatched: [String] = []
        let simulated = Task { @MainActor in
            defer { control.finish(owner) }
            _ = await control.runSteps(plan) { step in
                dispatched.append(step.action)
                // Pretend the action itself did not propagate cancellation.
                if step.action == "wait" { try? await Task.sleep(for: .seconds(1)) }
                return .null
            }
        }
        task.inputCalls["simulation"] = simulated
        for _ in 0..<100 where dispatched.isEmpty { await Task.yield() }
        app.stopWorkspaceTools(for: app.execution(for: b.id))
        try check(control.queue.owner == owner, "Ending another chat leaves the input owner intact")
        app.stopWorkspaceTools(for: task)
        await simulated.value
        try check(dispatched == ["wait"] && control.queue.owner == nil && task.inputCalls.isEmpty,
                  "Stopped input checks ownership before the next click even if a step ignores cancellation")
        task.clearTurn()
        let edit: JSONValue = .object(["id": .string("early"), "kind": .string("fileChange"), "status": .string("completed"),
                                       "file_changes": .array([.object(["path": .string("proposal.md"), "additions": .number(2), "deletions": .number(1)])])])
        let summary = CompletedFileChanges.project(.object(["status": .string("completed"), "items_truncated": .bool(true),
            "early_file_changes": .array([edit]), "file_changes_complete": .bool(true), "items": .array([])]))
        try check(summary.files.first?.path == "proposal.md" && summary.additions == 2 && !summary.partial,
                  "The file card includes early Codex edits after the activity window rolls over")
        let unknown = CompletedFileChanges.project(.object(["status": .string("completed"), "items_truncated": .bool(true),
            "items": .array([])]))
        try check(unknown.files.isEmpty && unknown.partial && unknown.additions == nil && unknown.deletions == nil,
                  "An empty truncated log signals missing data instead of zero changes")
        try await stopDuringPreparation(python: python, root: root, defaults: defaults)
    }

    @MainActor static func stopDuringPreparation(python: URL, root: URL, defaults: UserDefaults) async throws {
        let core = root.appendingPathComponent("slow-core")
        let package = core.appendingPathComponent("proto_mind")
        try FileManager.default.createDirectory(at: package, withIntermediateDirectories: true)
        for name in ["__init__.py", "main.py"] { try Data().write(to: package.appendingPathComponent(name)) }
        try Data("""
        import sys, json, time
        from pathlib import Path
        time.sleep(.65)
        for line in sys.stdin:
            msg = json.loads(line)
            if msg['method'] == 'process': Path(__file__).with_name('sent').touch()
            if msg['method'] == 'describe': time.sleep(.25)
            print(json.dumps({'id':msg['id'],'result':{}}), flush=True)
        """.utf8).write(to: package.appendingPathComponent("native_bridge.py"))
        let app = AppModel(configuration: LaunchConfiguration(projectRoot: core, python: python,
            stateDirectory: root.appendingPathComponent("slow-state")), uiDefaults: defaults)
        defer { app.shutdown() }
        app.cloudConsent = true
        let id = app.selectedID!
        let bridge = app.execution(for: id).client
        let large = Task { @MainActor in try await bridge.request("ping", ["payload": .string(String(repeating: "x", count: 300_000))]) }
        for _ in 0..<200 where bridge.idle { await Task.yield() }
        try check(!bridge.idle && bridge.connected, "Large request in flight")
        var ticked = false
        let tick = Task { @MainActor in try await Task.sleep(for: .milliseconds(50)); ticked = !bridge.idle }
        _ = try await large.value
        try await tick.value
        try check(ticked, "Main actor remains responsive while a slow bridge holds a full pipe")
        let start = Task { @MainActor in try await app.sendExternalTaskMessage("Stop during preparation", id: id) }
        for _ in 0..<100 where bridge.idle { await Task.yield() }
        await app.stop(conversationID: id)
        _ = try? await start.value
        try await Task.sleep(for: .milliseconds(60))
        try check(!app.isRunning(id) && app.messages.isEmpty && !FileManager.default.fileExists(atPath: package.appendingPathComponent("sent").path),
                  "Stopping a voice task while describe is pending prevents the process request")
    }
}
