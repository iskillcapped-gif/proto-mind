import AppKit

extension NativeChecks {
    /// Reply notifications, continuing after a usage limit, and unused new chats.
    @MainActor static func workflowConveniences(root: URL) throws {
        try check(ReplyNotifications.preview("## Итог\n\nНашёл **три** места: [ссылка](https://example.com) и `код`.") == "Итог"
                  && ReplyNotifications.preview("```swift\nlet a = 1\n```\n- Первый *пункт*") == "Первый пункт"
                  && ReplyNotifications.preview(String(repeating: "а", count: 300)).count == 160,
                  "A notification shows the reply's first line as plain text, at most 160 characters")

        let now = Date(timeIntervalSince1970: 2_000_000_000)
        func window(_ id: String, remaining: Double, resetIn hours: Double) throws -> ClaudeQuotaWindow {
            let decoder = JSONDecoder(); decoder.keyDecodingStrategy = .convertFromSnakeCase
            let json = #"{"id":"\#(id)","title":"","window_minutes":\#(id == "five_hour" ? 300 : 10080),"used_percent":\#(100 - remaining),"remaining_percent":\#(remaining),"resets_at":\#(now.timeIntervalSince1970 + hours * 3600)}"#
            return try decoder.decode(ClaudeQuotaWindow.self, from: Data(json.utf8))
        }
        let fiveHourOut = try [window("five_hour", remaining: 0, resetIn: 2), window("seven_day", remaining: 40, resetIn: 30)]
        let bothOut = try [window("five_hour", remaining: 0, resetIn: 2), window("seven_day", remaining: 0, resetIn: 30)]
        let available = try [window("five_hour", remaining: 12, resetIn: 2), window("seven_day", remaining: 40, resetIn: 30)]
        try check(AppModel.limitReset(fiveHourOut, now: now) == now.addingTimeInterval(2 * 3600)
                  && AppModel.limitReset(bothOut, now: now) == now.addingTimeInterval(30 * 3600)
                  && AppModel.limitReset(available, now: now) == nil,
                  "Continuing waits for the latest exhausted window, or not at all when the limit is open")

        let suite = "pm-workflow-" + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        let app = AppModel(configuration: LaunchConfiguration(projectRoot: root, python: root, stateDirectory: root.appendingPathComponent("workflow-state")),
                           uiDefaults: defaults)
        defer { app.shutdown(); defaults.removePersistentDomain(forName: suite) }
        let start = app.conversations.count
        app.newConversation()
        let fresh = app.selectedID!
        let afterFirst = app.conversations.count
        app.newConversation(); app.newConversation()
        try check(afterFirst <= start + 1 && app.conversations.count == afterFirst && app.selectedID == fresh,
                  "⌘N on an unused new chat keeps it instead of adding more")
        app.setAutoProjectRecallEnabled(false)
        app.newConversation()
        try check(app.selectedID != fresh && app.selected?.autoProjectRecallEnabled == true,
                  "An unused chat with a changed setting is left as it is, and ⌘N opens a fresh one")
        app.select(fresh)
        app.setAutoProjectRecallEnabled(true)
        app.composer = "Есть вопрос"
        app.newConversation()
        let next = app.selectedID!
        try check(next != fresh && app.visibleConversations.contains { $0.id == fresh } && app.visibleConversations.contains { $0.id == next },
                  "A chat with a draft stays listed, and the open new chat is listed")
        app.select(fresh)
        try check(!app.visibleConversations.contains { $0.id == next } && app.conversations.contains { $0.id == next },
                  "An unused new chat leaves the list once another chat is open, and is kept")

        if let index = app.conversations.firstIndex(where: { $0.id == fresh }) {
            app.conversations[index].provider = "claude"
            app.conversations[index].messages.append(ChatMessage(role: "user", text: "Сделай задачу"))
            app.conversations[index].messages.append(ChatMessage(role: "report", text: AppModel.claudeLimitPrefixes[0] + ". После обновления…", isError: true))
        }
        let interruption = app.limitInterruption(in: fresh)
        try check(interruption != nil, "A Claude usage-limit error at the end of a chat offers to continue")
        app.limitContinuations.schedule(fresh, at: now.addingTimeInterval(365 * 86400 * 30), after: interruption!.id, app: app)
        try check(app.limitContinuations.scheduled[fresh] != nil, "Continuing after the reset is scheduled only on request")
        app.setModel("sonnet")
        try check(app.limitContinuations.scheduled[fresh] == nil && app.limitContinuations.needsConfirmation.contains(fresh),
                  "Switching the scheduled Claude model disarms the continuation and requires a new decision")
        app.limitContinuations.schedule(fresh, at: now.addingTimeInterval(3600), after: interruption!.id, app: app)
        try check(!app.limitContinuations.needsConfirmation.contains(fresh), "A new schedule explicitly confirms the changed route")
        app.limitContinuations.cancel(fresh)
        try check(app.limitContinuations.scheduled[fresh] == nil, "A scheduled continuation can be cancelled")
        if let index = app.conversations.firstIndex(where: { $0.id == fresh }) {
            app.conversations[index].messages.append(ChatMessage(role: "user", text: "Продолжай"))
        }
        try check(app.limitInterruption(in: fresh) == nil, "Once the chat moved on, the limit error no longer offers to continue")

        let announced = ChatMessage(role: "report", text: AppModel.claudeLimitPrefixes[0], isError: true, limitResetsAt: now.addingTimeInterval(3600))
        try check(app.limitReset(after: announced, now: now) == now.addingTimeInterval(3600)
                  && app.limitReset(after: announced, now: now.addingTimeInterval(7200)) == nil,
                  "Continuing waits for the renewal Claude Code announced with the error, and not once it has passed")
        let stored = try JSONDecoder().decode(ChatMessage.self, from: JSONEncoder().encode(announced))
        let older = try JSONDecoder().decode(ChatMessage.self, from: Data(#"{"id":"\#(UUID().uuidString)","role":"report","text":"x","raw":"","evidence":null,"notices":[],"createdAt":0,"isError":true}"#.utf8))
        try check(stored.limitResetsAt == announced.limitResetsAt && older.limitResetsAt == nil,
                  "The announced renewal is saved with the error; earlier errors load without it")
    }

    /// The bridge's usage-limit error keeps the renewal time, so the chat can offer to continue then.
    @MainActor static func limitRenewalFromBridge(python: URL, root: URL) async throws {
        let code = root.appendingPathComponent("limit-bridge/code"), package = code.appendingPathComponent("proto_mind")
        try FileManager.default.createDirectory(at: package, withIntermediateDirectories: true)
        try Data().write(to: package.appendingPathComponent("__init__.py"))
        try Data().write(to: package.appendingPathComponent("main.py"))
        try Data("""
        import json, sys
        from pathlib import Path
        for line in sys.stdin:
            request = json.loads(line)
            reply = {"id": request["id"], "result": {}}
            if request["method"] == "process":
                params = request.get("params", {})
                if "workspace_root" in params:
                    Path(__file__).with_name("sent.json").write_text(json.dumps(params["workspace_root"]))
                reply = {"id": request["id"], "error": {"message": "Claude: достигнут лимит.", "resets_at": 2000000000}}
            print(json.dumps(reply), flush=True)
        """.utf8).write(to: package.appendingPathComponent("native_bridge.py"))
        let bridge = BridgeClient(configuration: LaunchConfiguration(projectRoot: root.appendingPathComponent("limit-bridge/core"), python: python,
                                                                    stateDirectory: root.appendingPathComponent("limit-bridge/state"), sourceRoot: code))
        defer { bridge.shutdown() }
        do {
            _ = try await bridge.request("process")
            try check(false, "A usage-limit reply must fail the request")
        } catch let error as ClaudeLimitError {
            try check(error.resetsAt == Date(timeIntervalSince1970: 2_000_000_000)
                      && AppModel.claudeLimitPrefixes.contains(where: error.localizedDescription.hasPrefix),
                      "A usage-limit error from the bridge keeps its text and the announced renewal")
        }

        // Suspend a real scheduling attempt at its quota read; substitute only local quota metadata and the stdio worker.
        var waiting: CheckedContinuation<JSONValue, Never>?
        let account = ClaudeAccountModel { _ in await withCheckedContinuation { waiting = $0 } }
        let app = AppModel(configuration: bridge.configuration, claudeAccount: account)
        defer { waiting?.resume(returning: .null); app.shutdown() }
        let id = app.selectedID!, index = app.conversations.firstIndex { $0.id == id }!
        let a = root.appendingPathComponent("mock-project-A").path, b = root.appendingPathComponent("mock-project-B").path
        let limit = ChatMessage(role: "report", text: AppModel.claudeLimitPrefixes[0], isError: true, limitOrigin: ClaudeLimitOrigin(workspace: a))
        app.cloudConsent = true; app.conversations[index].provider = "claude"
        app.setConversationWorkspace(a, at: index); app.conversations[index].messages = [limit]
        let sent = package.appendingPathComponent("sent.json")
        func waitFor(_ ready: () -> Bool) async throws {
            for _ in 0..<400 {
                if ready() { return }
                try await Task.sleep(for: .milliseconds(10))
            }
            throw NativeError.message("Timed out in the synthetic continuation check")
        }
        app.limitContinuations.schedule(id, at: .now, after: limit.id, app: app)
        try await waitFor { waiting != nil }
        app.setConversationWorkspace(b, at: index); app.setConversationWorkspace(a, at: index)
        waiting?.resume(returning: .null); waiting = nil
        try await waitFor { !account.refreshing }
        try check(!FileManager.default.fileExists(atPath: sent.path) && app.conversations[index].messages == [limit],
                  "Changing A to B and back during the quota read invalidates the original send")
        app.limitContinuations.schedule(id, at: .now, after: limit.id, app: app, attempt: LimitContinuations.attempts)
        try await waitFor { waiting != nil }
        var other = Conversation(); other.workspacePath = b; other.provider = "mock"; other.draft = "unsent in B"
        app.conversations.append(other); app.select(other.id)
        waiting?.resume(returning: .null); waiting = nil
        try await waitFor { FileManager.default.fileExists(atPath: sent.path) && !app.isRunning(id) }
        try check(try JSONDecoder().decode(String.self, from: Data(contentsOf: sent)) == a
                  && app.selectedID == other.id && app.composer == "unsent in B",
                  "A newly authorized continuation reaches the bridge in A while the operator is writing in B")
    }
}
