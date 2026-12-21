import Foundation
import SwiftUI

extension NativeChecks {
    @MainActor static func automationChecks(fixture: URL, python: URL, root: URL) async throws {
        try check(!BridgeClient.usesShortDeadline("automation", ["op": .string("execute")]) &&
                  BridgeClient.usesShortDeadline("automation", ["op": .string("preview")]) &&
                  BridgeClient.usesShortDeadline("models", [:]), "Long model checks retain their own receipt deadline")
        let dir = root.appendingPathComponent("automations-state")
        let project = root.appendingPathComponent("automations-project")
        try FileManager.default.createDirectory(at: project, withIntermediateDirectories: true)
        try Data("synthetic metrics\nMarch 37\n".utf8).write(to: project.appendingPathComponent("metrics.txt"))
        let config = LaunchConfiguration(projectRoot: fixture, python: python, stateDirectory: dir)
        let name = "pm-automation-check-" + UUID().uuidString
        let defaults = UserDefaults(suiteName: name)!
        let key = HistoryKeySource(load: { _ in Data(repeating: 34, count: 32) }, remove: {})
        let store = AutomationStore(dir, keys: key)
        let app = AppModel(configuration: config, uiDefaults: defaults, automationVault: store)
        let manager = app.automations
        defer { app.shutdown(); defaults.removePersistentDomain(forName: name) }
        await manager.start(app)
        try check(manager.jobs.isEmpty && manager.blocked.isEmpty && !FileManager.default.fileExists(atPath: dir.appendingPathComponent("automations.bin").path),
                  "Opening a profile without schedules does not create a book")
        let otherConfig = LaunchConfiguration(projectRoot: fixture, python: python,
                                              stateDirectory: root.appendingPathComponent("automatic-draft-only"))
        let other = AppModel(configuration: otherConfig, uiDefaults: defaults)
        defer { other.shutdown() }
        await other.start()
        other.setProvider("mock")
        let draftMessage = "Каждый день проверяй новости"
        other.setComposer(draftMessage); other.flushDraft()
        await other.submit()
        guard let proposed = other.automations.editor else { throw AutomationError("invalid") }
        try check(other.messages.isEmpty && other.composer == draftMessage, "A proposed schedule keeps the original message unsent")
        other.setComposer("Changed while open"); other.flushDraft()
        await other.automations.sendOriginal(proposed)
        try check(other.messages.isEmpty && other.automations.jobs.isEmpty, "Sending from a stale form cannot consume a different draft")
        other.automations.dismiss(); other.showAutomations = false
        other.setComposer(draftMessage); other.flushDraft()
        await other.submit()
        guard let unchanged = other.automations.editor else { throw AutomationError("invalid") }
        await other.automations.sendOriginal(unchanged)
        try check(other.messages.filter { $0.role == "user" }.map(\.text) == [draftMessage] &&
                  other.automations.editor == nil && other.automations.jobs.isEmpty,
                  "Send instead posts only the exact original chat request without looping or booking a check")
        let chat = app.selected!
        let text = "Брат, каждые два часа проверяй новые заказы на Freelancehunt"
        let offer = await manager.propose(text, in: chat, app: app, surface: app.presentations, voice: true)
        try check(offer && manager.editor?.preset["schedule"]["minutes"].integer == 120 &&
                  manager.editor?.preset["source"].text == "freelancehunt" && manager.jobs.isEmpty,
                  "Voice schedule is a local editable draft, never a submitted job")
        manager.dismiss()
        let preset: JSONValue = .object(["source": .string("file"), "target": .string("metrics.txt"),
            "title": .string("Quarterly review"), "instruction": .string("synthetic-check-87342"),
            "schedule": .object(["kind": .string("weekly"), "days": .array([.number(2)]), "at": .string("10:30")]),
            "action": .string("report"), "provider": .string("none"), "project": .string(project.path)])
        let edit = AutomationEdit(prior: nil, preset: preset)
        manager.editor = edit
        let fields = AutomationFields(preset)
        let predicted = try await manager.preview(app.serviceClient, fields.rule)
        try check(predicted.integer > Int(Date().timeIntervalSince1970) && manager.jobs.isEmpty &&
                  !FileManager.default.fileExists(atPath: dir.appendingPathComponent("automations.bin").path),
                  "A calendar preview does not create a schedule or consult a model")
        try await manager.save(edit, spec: fields.spec, password: "")
        try check(manager.jobs.first?["next"] == predicted, "Calendar preview and scheduler agree on weekday, clock and local zone")
        try check(manager.enabled == 1 && manager.jobs.first?["spec"]["schedule"]["at"].text == "10:30",
                  "Mac schedule editor validates and durably enables only on save")
        let original = manager.jobs[0]
        let reader = AutomationStore(dir, keys: key)
        var refused = false
        do { try reader.load() } catch let error as AutomationError { refused = error.code == "other" }
        try check(refused, "An existing scheduler lease excludes another instance")
        await manager.run(original)
        let final = manager.jobs[0], run = final["runs"].items.first ?? .null
        try check(run["state"].text == "success" && !run["charged"].flag && run["text"].text.contains("March 37")
                  && manager.unread == 1 && manager.active.isEmpty, "Mac bridge runs a real file check without cloud or model")
        try check(try String(contentsOfFile: run["file"].text, encoding: .utf8).contains("March 37"),
                  "Automatic Markdown report verified on disk")
        try check(app.selected == chat && !app.anyTaskRunning && app.agentGrants.isEmpty,
                  "Background work leaves all chats and permissions unchanged")
        try app.discussReport(final, run: run)
        let pointer = app.composer
        let home = app.homeChat!
        try check(app.selectedID == home.id && pointer.contains(run["id"].text) && !pointer.contains("March 37")
                  && home.messages.isEmpty && !app.isRunning(home.id),
                  "Discuss prepares only a reference to this result in the named home chat")
        var refusedAgain = false
        do { try app.discussReport(final, run: run) } catch { refusedAgain = true }
        try check(refusedAgain && app.composer == pointer, "An existing draft cannot be replaced by another report")
        app.cloudConsent = true
        let state = app.execution(for: home.id)
        state.running = true; state.requestID = "retrieve"; state.workspaceToolsAllowed = true
        state.homeToolsActive = true; state.homeOnly = true; state.workspaceToolBinding = app.workspaceToolBinding(home)
        let retrieved = try await app.executeWorkspaceTool("pm_run_report", args: .object(["job_id": final["id"], "run_id": run["id"]]),
                                                          state: state, request: "retrieve")
        try check(retrieved["text"] == run["text"] && retrieved["file"].isNull && retrieved["job_id"] == final["id"],
                  "The exact retained report can be read without sharing its local file path")
        let absent = try? await app.executeWorkspaceTool("pm_run_report",
            args: .object(["job_id": final["id"], "run_id": .string(UUID().uuidString)]), state: state, request: "retrieve")
        try check(absent == nil, "A missing report is never silently replaced by a later run")
        state.running = false; state.requestID = nil; app.stopWorkspaceTools(for: state)
        await manager.run(original)
        try check(manager.jobs[0] == final, "Stale run does not dispatch twice")
        await manager.control(final, op: "ack")
        await manager.control(manager.jobs[0], op: "pause")
        try check(manager.unread == 0 && manager.enabled == 0, "Read acknowledgement and pause persist")
        let raw = try Data(contentsOf: dir.appendingPathComponent("automations.bin"))
        try check(raw.range(of: Data("synthetic-check-87342".utf8)) == nil && raw.range(of: Data("March 37".utf8)) == nil,
                  "Private instructions and results are encrypted at rest")
        await manager.control(manager.jobs[0], op: "resume")
        let resumed = manager.jobs[0]
        let client = BridgeClient(configuration: config)
        defer { client.shutdown() }
        let interrupted = try await client.request("automation", ["op": .string("begin"), "manual": .bool(true), "job": resumed])["job"]
        try store.replace(resumed, with: interrupted)
        manager.shutdown()
        let reopened = AutomationCenter(config, vault: reader)
        defer { reopened.shutdown() }
        await reopened.start(app)
        try check(reopened.jobs.count == 1 && reopened.enabled == 0 && reopened.unread == 1 &&
                  reopened.jobs[0]["runs"].items.first?["code"].text == "recover",
                  "Mac restart recovers a pending claim once and pauses it")
        let mailPreset: JSONValue = .object(["source": .string("mail"), "target": .string("fixture@example.org"),
            "title": .string("Mail"), "instruction": .string("Check"), "provider": .string("none")])
        let mail = AutomationEdit(prior: nil, preset: mailPreset)
        reopened.editor = mail
        try await reopened.save(mail, spec: AutomationFields(mailPreset).spec, password: "test-private-password")
        let mailJob = reopened.jobs[1]
        try check(reader.password(for: mailJob) == "test-private-password" && !mailJob.pretty.contains("test-private-password"),
                  "IMAP credential stays out of the schedule and bridge results")
        var changed = AutomationFields(mailPreset)
        changed.host = "imap.example.org"
        let replacement = AutomationEdit(prior: mailJob, preset: changed.spec)
        reopened.editor = replacement
        var changedHost = false
        do { try await reopened.save(replacement, spec: changed.spec, password: "") }
        catch let error as AutomationError { changedHost = error.code == "password" }
        try check(changedHost && reopened.jobs[1] == mailJob, "A new mail server cannot inherit another IMAP password")
        await reopened.control(mailJob, op: "delete")
        try check(reopened.jobs.count == 1 && reader.password(for: mailJob) == nil, "Deleting a schedule drops its credential")

        // Persist a missed interval, as though PM were closed for several hours.
        var monitor = fields
        monitor.kind = "interval"; monitor.minutes = "30"; monitor.action = "read"
        let prepared = try await client.request("automation", ["op": .string("save"), "spec": monitor.spec])
        guard case var .object(missed) = prepared["job"] else { throw AutomationError("invalid") }
        let old = floor(Date().timeIntervalSince1970) - 3 * 3600 - 80
        missed["next"] = .number(old)
        try reader.replace(nil, with: .object(missed))
        reopened.shutdown()
        let resumedCenter = AutomationCenter(config, vault: AutomationStore(dir, keys: key))
        defer { resumedCenter.shutdown() }
        let selected = app.selectedID, draft = app.composer
        await resumedCenter.start(app)
        await resumedCenter.tick()
        let latest = resumedCenter.job(missed["id"]!.text) ?? .null
        try check(latest["runs"].items.count == 1 && latest["runs"].items.first?["manual"].flag == false &&
                  latest["runs"].items.first?["text"].text.contains("March 37") == true &&
                  latest["next"].integer == Int(old) + 7 * 1800 && latest["pending"].isNull,
                  "Mac wakes after six missed intervals, runs one local check and keeps its original time grid")
        try check(app.selectedID == selected && app.composer == draft, "Automatic catch-up never steals a chat or its draft")
    }
}
