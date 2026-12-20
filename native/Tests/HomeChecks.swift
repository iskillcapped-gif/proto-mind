import AppKit
import Foundation
import os
import Security
import SwiftUI

extension NativeChecks {
    @MainActor static func homeChecks(fixture: URL, python: URL, root: URL) async throws {
        let dir = root.appendingPathComponent("test-home")
        let config = LaunchConfiguration(projectRoot: fixture, python: python, stateDirectory: dir)
        let name = "pm-home-" + UUID().uuidString
        let defaults = UserDefaults(suiteName: name)!
        let app = AppModel(configuration: config, uiDefaults: defaults)
        defer { app.shutdown(); defaults.removePersistentDomain(forName: name) }
        app.cloudConsent = true
        let catalog = try await app.externalAgents.catalog(app.serviceClient)
        let agents = Set(catalog.map { $0["agent"].text })
        try check(agents == ["cursor", "hermes", "grok", "antigravity", "copilot", "kimi", "vibe", "opencode", "stdio"]
                  && catalog.allSatisfy { $0["docs"].text.hasPrefix("https://") } && app.externalAgents.items.isEmpty,
                  "Mac reads the same nine agent profiles without connecting or granting access")
        let start = app.selectedID!
        app.conversations[0].workspacePath = fixture.path
        app.setComposer("Keep this private draft")
        app.flushDraft()
        try check(app.homeChat == nil && app.conversations.count == 1, "Home is lazy")
        app.openHomeChat()
        guard let home = app.homeChat else { throw NativeError.message("Failed to prepare home chat") }
        let id = home.id
        try check(app.selectedID == id && app.visibleConversations.allSatisfy { $0.id != id }
                  && home.workspacePath == nil && app.composer.isEmpty
                  && app.conversations.first(where: { $0.id == start })?.draft == "Keep this private draft",
                  "Exactly one independent home chat preserves the originating draft and stays outside project groups")
        app.openHomeChat()
        try check(app.homeChat?.id == id && app.conversations.count == 2, "Reopening does not create a duplicate thread")
        app.archiveConversation(id, archived: true)
        try app.nameHomeChat("  My\nPulse  ")
        try check(app.homeChat?.title == "My Pulse" && app.homeControlsAvailable(home), "The pin can be renamed but never becomes an archived chat")
        app.setComposer("Do not submit this draft")
        let state = app.execution(for: id)
        state.running = true; state.requestID = "active"; state.workspaceToolsAllowed = true
        state.homeToolsActive = true; state.homeOnly = true; state.workspaceToolBinding = app.workspaceToolBinding(home)
        func tool(_ name: String, _ args: [String: JSONValue] = [:]) async throws -> JSONValue {
            try await app.executeWorkspaceTool(name, args: .object(args), state: state, request: "active")
        }
        let overview = try await tool("pm_overview")
        try check(overview["name"].text == "My Pulse" && !overview["full"].flag, "User name and read-only system access reach only home controls")
        var refused = false
        do { _ = try await tool("pm_computer_action") } catch { refused = true }
        try check(refused, "PM controls do not enable desktop input")
        refused = false
        do { _ = try await tool("pm_list_browser_pages") } catch { refused = true }
        try check(refused, "PM-only controls cannot inspect browsing sessions")
        let choices = try await tool("pm_model_routes")
        let route = choices["routes"].items.first { $0["provider"].text == "claude" }!
        let child = try await tool("pm_create_thread", ["route_id": route["route_id"], "title": .string("New review"), "project_path": .string(fixture.path)])
        let key = UUID(uuidString: child["conversation_id"].text)!
        try check(app.homeChildren.count == 1 && app.homeChildren.first?.id == key && app.homeChildren.first?.provider == "claude"
                  && child["access"].text == "chat" && app.composer == "Do not submit this draft" && !app.isRunning(key),
                  "Creating on another model does not submit, inherit permissions or steal the draft")
        refused = false
        do { _ = try await tool("pm_create_thread", ["route_id": .string("stale"), "title": .string("Stale"), "project_path": .null]) } catch { refused = true }
        try check(refused && app.homeChildren.count == 1, "Stale routes do not fall back to a different account")
        let renamed = try await tool("pm_manage_task", ["action": .string("rename"), "conversation_id": child["conversation_id"],
                                                       "title": .string("Review 2"), "run_id": .null])
        try check(renamed["title"].text == "Review 2" && app.homeChildren.first?.title == "Review 2", "Child can be renamed by exact ID")
        refused = false
        do { _ = try await tool("pm_manage_task", ["action": .string("stop"), "conversation_id": child["conversation_id"],
                                                   "title": .null, "run_id": .string("stale")]) } catch { refused = true }
        try check(refused, "A delayed Stop cannot cancel a newer request")
        // A PM-only turn must not silently spend money or launch another app with its own authority.
        app.conversations[app.conversations.firstIndex { $0.id == key }!].provider = "acp"
        let assignment = Task { @MainActor in
            try await tool("pm_send_task_message", ["conversation_id": child["conversation_id"], "text": .string("External job")])
        }
        for _ in 0..<40 where state.pendingHomeAssignments.isEmpty { try await Task.sleep(for: .milliseconds(10)) }
        try check(state.pendingHomeAssignments.first?.text == "External job" && !app.isRunning(key),
                  "An independent external program needs the local operator before a handoff")
        state.pendingHomeAssignments.first?.resolve(false)
        state.pendingHomeAssignments.first?.resolve(true)
        let declined = try? await assignment.value
        try check(declined == nil && state.pendingHomeAssignments.isEmpty && !app.isRunning(key),
                  "A declined request cannot be revived or sent")
        let switched = Task { @MainActor in
            try await tool("pm_send_task_message", ["conversation_id": child["conversation_id"], "text": .string("Other job")])
        }
        for _ in 0..<40 where state.pendingHomeAssignments.isEmpty { try await Task.sleep(for: .milliseconds(10)) }
        app.conversations[app.conversations.firstIndex { $0.id == key }!].provider = "mock"
        state.pendingHomeAssignments.first?.resolve(true)
        let stale = try? await switched.value
        try check(stale == nil && state.pendingHomeAssignments.isEmpty && !app.isRunning(key),
                  "A grant cannot follow a task to a different provider")
        _ = try await tool("pm_show_section", ["section": .string("memory")])
        try check(app.section.libraryCollection == .memory && app.libraryPage != nil && app.libraryError == nil && state.running,
                  "The home coordinator can open the actual read-only library while its own request runs")
        app.section = .chat
        app.conversations[app.conversations.firstIndex { $0.id == key }!].draft = "destination draft"
        app.persist()
        let result = try await tool("pm_send_task_message", ["conversation_id": child["conversation_id"], "text": .string("Explain the next check")])
        for _ in 0..<200 where app.isRunning(key) { try await Task.sleep(for: .milliseconds(50)) }
        let last = try await tool("pm_task_status", ["conversation_id": child["conversation_id"]])
        try check(result["completed"] == .bool(false) && !app.isRunning(key) && !last["answer"].text.isEmpty
                  && app.homeChildren.first?.draft == "destination draft" && app.composer == "Do not submit this draft",
                  "Delegate through the real bridge to a local test child and read the answer without consuming either draft")
        let draft = try await tool("pm_automation", ["action": .string("draft"), "id": .null, "text": .string("Every 30 minutes check mail")])
        try check(draft["draft"].flag && !draft["activated"].flag && app.automations.jobs.isEmpty,
                  "The coordinator offers schedules for review without enabling them")
        app.automations.dismiss(); app.showAutomations = false
        state.running = false; state.requestID = nil; app.stopWorkspaceTools(for: state)
        app.setHomeControls(false)
        try check(app.contextRequestParameters(for: id)?["pm_control"] == nil, "Control is absent from context after opt-out")
        app.flushDraft()
        let restored = AppModel(configuration: config, uiDefaults: defaults)
        defer { restored.shutdown() }
        try check(restored.homeChat?.id == id && restored.homeChat?.title == "My Pulse" && restored.homeChildren.count == 1 && !restored.homeControls,
                  "Home identity, name, assignment links and opt-out survive reopening")
        try externalAgentChecks(configuration: config, defaults: defaults)
        try await apiKeyPreparation(fixture: fixture, python: python, root: root)
        try await homeLoopback(fixture: fixture, python: python, root: root)
    }

    @MainActor static func apiKeyPreparation(fixture: URL, python: URL, root: URL) async throws {
        let dir = root.appendingPathComponent("keychain-wait")
        let suite = "test-api-cancel-" + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        let ready = OSAllocatedUnfairLock(initialState: false)
        let release = DispatchSemaphore(value: 0)
        let config = LaunchConfiguration(projectRoot: fixture, python: python, stateDirectory: dir)
        var connection = ModelAPIConnection()
        connection.name = "Delayed key"; connection.model = "test-only"; connection.endpoint = "http://127.0.0.1:9/v1"
        let preference = ModelAPIConnections(stateDirectory: dir, defaults: defaults).preferenceKey
        defaults.set(try JSONEncoder().encode([connection]), forKey: preference)
        let app = AppModel(configuration: config, uiDefaults: defaults, apiKeyReader: { _ in
            guard !Thread.isMainThread else { throw NativeError.message("Unexpected main-thread read") }
            ready.withLock { $0 = true }
            guard release.wait(timeout: .now() + 10) == .success else { throw CancellationError() }
            return ""
        })
        defer { release.signal(); app.shutdown(); defaults.removePersistentDomain(forName: suite) }
        let id = app.selectedID!
        let state = app.execution(for: id)
        app.cloudConsent = true
        app.selectAPIConnection(connection, conversationID: id)
        app.setComposer("Original unsent draft")
        app.flushDraft()
        func start() async throws -> Task<Void, Never> {
            ready.withLock { $0 = false }
            let task = Task { @MainActor in await app.submit(conversationID: id, detectSchedule: false) }
            for _ in 0..<350 {
                if ready.withLock({ $0 }) { return task }
                try await Task.sleep(for: .milliseconds(20))
            }
            task.cancel()
            throw NativeError.message("Missing off-main API preparation")
        }
        let first = try await start()
        try check(state.waitingForAPIKey && state.activeRunID != nil && state.requestID == nil
                  && ConversationComposerContext(app: app, id: id).showsStop
                  && app.selected?.messages.isEmpty == true && app.composer == "Original unsent draft",
                  "Keychain approval leaves the Mac UI and Stop active before consuming a draft")
        app.newConversation()
        app.setComposer("Another window")
        await app.stop(conversationID: id)
        try check(app.selectedID != id && !state.waitingForAPIKey && !state.running && app.composer == "Another window",
                  "Stop while awaiting the key affects only the originating chat")
        let replacement = state.beginPreparation()
        release.signal()
        await first.value
        try check(state.activeRunID == replacement && state.requestID == nil
                  && app.conversations.first(where: { $0.id == id })?.messages.isEmpty == true,
                  "A late Keychain grant cannot start a cancelled request or finish its replacement")
        state.finishPreparation(replacement)
        app.select(id)
        let second = try await start()
        app.cloudConsent = false
        release.signal()
        await second.value
        try check(!state.running && !state.waitingForAPIKey && state.requestID == nil
                  && app.selected?.messages.isEmpty == true && app.composer == "Original unsent draft",
                  "Revoking cloud consent while awaiting a key preserves the original draft and sends nothing")
        app.cloudConsent = true
        let third = try await start()
        let slot = app.conversations.firstIndex(where: { $0.id == id })!
        app.conversations[slot].apiConnectionID = UUID()
        release.signal()
        await third.value
        try check(!state.running && !state.waitingForAPIKey && state.requestID == nil
                  && app.selected?.messages.isEmpty == true && app.composer == "Original unsent draft",
                  "A stale key cannot follow a chat to another API connection")
        let denied = ModelAPIKeychain.ReadFailure(status: errSecAuthFailed, name: "Fixture")
        let missing = ModelAPIKeychain.ReadFailure(status: errSecItemNotFound, name: "Fixture")
        try check(denied.localizedDescription != missing.localizedDescription && denied.localizedDescription.contains("Fixture"),
                  "Refusing Keychain access is distinct from a missing API key")
    }

    @MainActor static func externalAgentChecks(configuration: LaunchConfiguration, defaults: UserDefaults) throws {
        let keys = HistoryKeySource(load: { _ in Data(repeating: 55, count: 32) }, remove: {})
        let agent = ExternalAgents(configuration: configuration, defaults: defaults, keys: keys)
        let id = UUID()
        let program = JSONValue.object(["digest": .string(String(repeating: "a", count: 64)), "agent": .string("custom")])
        let metadata = JSONValue.object(["models": .array([.object(["id": .string("alpha"), "name": .string("Local")])])])
        try agent.save(id, name: "My CLI", program: program, metadata: metadata)
        let copy = ExternalAgents(configuration: configuration, defaults: defaults, keys: keys)
        let approved = try copy.approved(id)
        try check(approved == program && copy.find(id)?.models.count == 1, "A program approval and exact model list persist locally")
        let pref = NativeUIPreference.key("externalAgents", stateDirectory: configuration.stateDirectory)
        let tamper = (String(data: defaults.data(forKey: pref)!, encoding: .utf8)!).replacingOccurrences(of: "custom", with: "fake")
        defaults.set(Data(tamper.utf8), forKey: pref)
        let changed = ExternalAgents(configuration: configuration, defaults: defaults, keys: keys)
        try check((try? changed.approved(id)) == nil, "An altered external program record has no authority")
        try copy.remove(id)
        try check(copy.items.isEmpty && (try? copy.approved(id)) == nil, "Disconnect removes launch approval")
    }
}

extension NativeChecks {
    /// No personal subscriptions. Two synthetic model routes speak Responses/SSE to real bridges.
    @MainActor static func homeLoopback(fixture: URL, python: URL, root: URL) async throws {
        let dir = root.appendingPathComponent("home-loopback")
        let name = "home-loopback-" + UUID().uuidString
        let defaults = UserDefaults(suiteName: name)!
        let app = AppModel(configuration: LaunchConfiguration(projectRoot: fixture, python: python,
                                                              stateDirectory: dir), uiDefaults: defaults)
        defer { app.shutdown(); defaults.removePersistentDomain(forName: name) }
        let url = root.appendingPathComponent("home-api-url")
        let log = root.appendingPathComponent("home-api-models")
        let server = Process()
        server.executableURL = python
        server.arguments = ["-u", "-c", #"""
import json, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
def step(body):
    rows = [json.loads(item["output"]) for item in body["input"] if item.get("type") == "function_call_output"]
    if body["model"] == "local-worker":
        assert not body.get("tools"), "child received tools"
        return "Independent result 4711"
    tools = {item["name"] for item in body["tools"]}
    assert {"pm_overview", "pm_send_task_message", "pm_create_thread", "pm_browser_open"} <= tools, "missing controls"
    assert not {"pm_computer_action", "pm_screen_capture"} & tools, "unexpected desktop access"
    if not rows: return "pm_overview", {}
    if len(rows) == 1: return "pm_model_routes", {}
    if len(rows) == 2:
        route = next(r for r in rows[1]["routes"] if r["model"] == "local-worker")
        return "pm_create_thread", dict(title="E2E", route_id=route["route_id"], project_path=None)
    target = rows[2]["conversation_id"]
    if len(rows) == 3: return "pm_send_task_message", dict(conversation_id=target, text="Read the brief")
    if len(rows) == 4:
        assert rows[3].get("status") == "preparing" and rows[3].get("completed") is False, str(rows[3])
        return "pm_wait_task", dict(conversation_id=target)
    return "Reviewed " + rows[-1]["answer"]
class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        with open(sys.argv[2], "a") as out: print(data["model"], file=out)
        try: result = step(data)
        except Exception as e: result = str(type(e)) + " " + str(e)
        records, output = [], []
        if isinstance(result, str):
            records.append(dict(type="response.output_text.delta", delta=result))
        else:
            tool, params = result
            output.append(dict(type="function_call", id=tool, call_id="test_" + tool, name=tool, arguments=json.dumps(params)))
        records.append(dict(type="response.completed", response=dict(status="completed", output=output)))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for event in records: self.wfile.write(b"data: " + json.dumps(event).encode() + b"\n\n")
    def log_message(self, *_): pass
srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
Path(sys.argv[1]).write_text(f"http://127.0.0.1:{srv.server_port}/v1")
srv.serve_forever()
"""#, url.path, log.path]
        server.standardOutput = FileHandle.nullDevice
        server.standardError = FileHandle.nullDevice
        try server.run()
        defer { if server.isRunning { server.terminate() } }
        for _ in 0..<150 where !FileManager.default.fileExists(atPath: url.path) {
            try await Task.sleep(for: .milliseconds(20))
        }
        var primary = ModelAPIConnection(), worker = ModelAPIConnection()
        primary.name = "Test controller"; primary.model = "local-home"
        primary.endpoint = try String(contentsOf: url, encoding: .utf8)
        worker.name = "Test worker"; worker.model = "local-worker"; worker.endpoint = primary.endpoint
        try app.apiConnections.save(primary, secret: "")
        defer { try? app.apiConnections.remove(primary) }
        try app.apiConnections.save(worker, secret: "")
        defer { try? app.apiConnections.remove(worker) }
        app.cloudConsent = true
        let other = app.selectedID!
        app.setComposer("Keep the other draft")
        app.flushDraft()
        app.openHomeChat()
        let id = app.homeChat!.id
        app.selectAPIConnection(primary, conversationID: id)
        app.setAPIWorkspaceTools(true, id: id)
        let state = app.execution(for: id)
        app.setComposer("Delegate the review to my second connection, then tell me its answer.")
        let submission = Task { @MainActor in await app.submit(conversationID: id) }
        defer { submission.cancel() }
        for _ in 0..<500 {
            if !state.pendingHomeAssignments.isEmpty || (!app.isRunning(id) && !(app.homeChat?.messages.isEmpty ?? true)) { break }
            try await Task.sleep(for: .milliseconds(40))
        }
        guard let review = state.pendingHomeAssignments.first, let child = app.homeChildren.first else {
            throw NativeError.message("Missing review. Local response " + (app.homeChat?.messages.last?.text ?? "missing"))
        }
        try check(child.apiConnectionID == worker.id && !app.isRunning(child.id) && child.messages.isEmpty
                  && review.text == "Read the brief", "Real API controller waits for review before starting a second model")
        review.resolve(true)
        app.select(other)
        await submission.value
        let result = app.homeChat?.messages.last?.text ?? ""
        let calls = try String(contentsOf: log, encoding: .utf8).split(separator: "\n")
        try check(result == "Reviewed Independent result 4711" && app.homeChildren.first?.messages.last?.text == "Independent result 4711"
                  && app.selectedID == other && app.composer == "Keep the other draft"
                  && calls.filter { $0 == "local-worker" }.count == 1,
                  "Two live loopback bridges return one verified worker reply to the coordinator while another chat is open. " + result)
    }
}
