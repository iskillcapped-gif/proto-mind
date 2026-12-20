import AppKit
import Combine
import Foundation

struct AutomationEdit: Identifiable {
    let id = UUID()
    let prior: JSONValue?
    let preset: JSONValue
    var origin: Conversation?
}

/// One owner per private profile, independent of all chat/metadata transports.
/// Persist the claim, then the preflight, then the final result. A lost response
/// or interrupted model call always leads to a paused job, never automatic replay.
@MainActor
final class AutomationCenter: ObservableObject {
    @Published private(set) var jobs: [JSONValue] = []
    @Published private(set) var active = ""
    @Published private(set) var busy = false
    @Published private(set) var blocked = ""
    @Published var editor: AutomationEdit?
    @Published var history = ""
    @Published var problem = ""
    // Calendar-only metadata is independent of a running check. Never send a prompt or credentials.
    var preview: (BridgeClient, JSONValue) async throws -> JSONValue = { service, rule in
        let result = try await service.request("automation", ["op": .string("preview"), "schedule": rule])
        guard result["next"].integer > 0 else { throw AutomationError(result["error"].text) }
        return result["next"]
    }
    private let vault: AutomationStore
    private weak var app: AppModel?
    private let config: LaunchConfiguration
    private var client: BridgeClient?
    private var parsing = Set<UUID>()
    private var closed = false
    private var timer: Task<Void, Never>?
    private var zone = ""
    private var stopping = false

    init(_ configuration: LaunchConfiguration, vault: AutomationStore? = nil) {
        config = configuration
        self.vault = vault ?? AutomationStore(configuration.stateDirectory)
    }

    var unread: Int { jobs.filter { $0["unread"].flag }.count }
    var enabled: Int { jobs.filter { $0["enabled"].flag }.count }
    func job(_ id: String) -> JSONValue? { jobs.first { $0["id"].text == id } }
    private var timeSignature: String { TimeZone.current.identifier + "/" + String(TimeZone.current.secondsFromGMT()) }

    func start(_ app: AppModel) async {
        self.app = app
        guard !config.isGuest else { blocked = "guest"; return }
        guard !closed, !busy else { return }
        problem = ""
        do {
            try vault.load()
            blocked = ""
            jobs = vault.jobs
            for job in jobs where !job["pending"].isNull {
                try await change(job, op: "recover")
            }
            await tick()
            arm()
        } catch { block(error) }
    }

    func shutdown() {
        closed = true
        timer?.cancel()
        timer = nil
        client?.shutdown()
        client = nil
        vault.close()
    }

    private func block(_ error: Error) {
        guard !closed else { return }
        blocked = (error as? AutomationError)?.code ?? "storage"
        timer?.cancel()
        timer = nil
    }

    private func arm() {
        guard !closed, blocked.isEmpty, timer == nil, enabled > 0 else { return }
        timer = Task { [weak self] in
            while !Task.isCancelled {
                do { try await Task.sleep(for: .seconds(15)) } catch { break }
                guard let self else { break }
                guard self.enabled > 0 else { self.timer = nil; break }
                await self.tick()
            }
        }
    }

    private func commit(_ prior: JSONValue?, _ next: JSONValue?, password: String = "") throws {
        guard !closed, blocked.isEmpty, vault.loaded else { throw AutomationError("storage") }
        do {
            try vault.replace(prior, with: next, password: password)
            jobs = vault.jobs
            arm()
        } catch let error as AutomationError where ["password", "capacity", "stale"].contains(error.code) {
            throw error
        } catch {
            block(error)
            throw AutomationError(blocked)
        }
    }

    private func begin(_ spec: JSONValue) throws -> BridgeClient {
        guard !closed, !busy, let app, app.localRestart == nil, !app.privateBackupRestartRequired, !app.operationBusy, vault.loaded,
              blocked.isEmpty else { throw AutomationError("busy") }
        let bridge = BridgeClient(configuration: config, codexAccountID: UUID(uuidString: spec["account"].text))
        busy = true
        client = bridge
        return bridge
    }

    private func finish(_ bridge: BridgeClient) {
        bridge.shutdown()
        guard bridge === client else { return }
        active = ""
        busy = false
        client = nil
        stopping = false
    }

    private func connection(_ spec: JSONValue, for bridge: BridgeClient) async throws -> [String: JSONValue] {
        guard let app, !closed, bridge === client, !stopping else { throw AutomationError("storage") }
        var values: [String: JSONValue] = ["consent": .bool(app.cloudConsent)]
        if spec["provider"].text == "api" {
            guard app.cloudConsent else { throw AutomationError("consent") }
            guard let item = try? await app.apiConnections.parameters(for: UUID(uuidString: spec["connection"].text))
            else { throw AutomationError("api") }
            guard !closed, !stopping, bridge === client, app === self.app, !Task.isCancelled else { throw AutomationError("stop") }
            guard app.cloudConsent else { throw AutomationError("consent") }
            values["api"] = item
        }
        if spec["provider"].text == "codex", !spec["account"].text.isEmpty {
            guard let id = UUID(uuidString: spec["account"].text),
                  app.codexAccounts.items.contains(where: { $0.accountID == id }) else { throw AutomationError("account") }
        }
        return values
    }

    private func request(_ bridge: BridgeClient, _ op: String, _ fields: [String: JSONValue]) async throws -> JSONValue {
        var params = fields
        params["op"] = .string(op)
        let reply: JSONValue
        do { reply = try await bridge.request("automation", params) }
        catch { throw AutomationError("connection") }
        guard !closed, bridge === client else { throw AutomationError("stale") }
        if !reply["error"].isNull { throw AutomationError(reply["error"].text) }
        return reply
    }

    func save(_ edit: AutomationEdit, spec: JSONValue, password: String) async throws {
        let bridge = try begin(spec)
        defer { finish(bridge) }
        var data = try await connection(spec, for: bridge)
        guard edit.id == editor?.id else { throw AutomationError("stale") }
        data["spec"] = spec
        data["job"] = edit.prior ?? .null
        let result = try await request(bridge, "save", data)
        guard !result["job"].isNull, edit.id == editor?.id else { throw AutomationError("stale") }
        let verify = try await connection(spec, for: bridge)
        guard edit.id == editor?.id else { throw AutomationError("stale") }
        guard data["consent"] == verify["consent"], data["api"] == verify["api"] else { throw AutomationError("consent") }
        try commit(edit.prior, result["job"], password: password)
        if let origin = edit.origin, let app, app.conversations.first(where: { $0.id == origin.id }) == origin {
            app.setConversationDraft("", id: origin.id)
        }
        editor = nil
        history = ""
        problem = ""
    }

    private func apply(_ result: JSONValue, replacing prior: JSONValue) throws -> JSONValue {
        let item = result["job"]
        guard !item.isNull else { throw AutomationError("invalid") }
        try commit(prior, item)
        if result["signal"].flag { app?.replyNotifications.automationArrived(item["id"].text) }
        return item
    }

    func change(_ prior: JSONValue, op: String) async throws {
        let bridge = try begin(.null)
        defer { finish(bridge) }
        if op == "delete" {
            try commit(prior, nil)
            history = ""
        } else {
            let result = try await request(bridge, op, ["job": prior])
            _ = try apply(result, replacing: prior)
        }
    }

    func control(_ prior: JSONValue, op: String) async {
        problem = ""
        do {
            if op == "stop", active == prior["id"].text, let bridge = client {
                guard !stopping else { return }
                stopping = true
                bridge.shutdown()
                return
            }
            try await change(prior, op: op)
        } catch { problem = error.localizedDescription }
    }

    func tick() async {
        guard !closed, !busy, blocked.isEmpty, let app, app.localRestart == nil, !app.privateBackupRestartRequired, !app.operationBusy,
              enabled > 0, !config.isGuest else { return }
        if timeSignature != zone {
            do {
                let now = timeSignature
                let bridge = try begin(.null)
                defer { finish(bridge) }
                let signature = try await request(bridge, "clock", [:])["location"].text
                for j in jobs where j["enabled"].flag && j["location"].text != signature {
                    let result = try await request(bridge, "travel", ["job": j])
                    _ = try apply(result, replacing: j)
                }
                zone = now
            } catch { block(error); return }
        }
        let now = Int(Date().timeIntervalSince1970)
        if let due = jobs.filter({ $0["enabled"].flag && $0["pending"].isNull && (1...now).contains($0["next"].integer) })
            .min(by: { $0["next"].integer < $1["next"].integer }) {
            await run(due, manual: false)
        }
    }

    func run(_ initial: JSONValue, manual: Bool = true) async {
        guard !busy, job(initial["id"].text) == initial, initial["pending"].isNull else { return }
        var current = initial
        let spec = initial["spec"]
        problem = ""
        do {
            let bridge = try begin(spec)
            defer { finish(bridge) }
            active = initial["id"].text
            do {
                for op in ["begin", "probe", "execute"] {
                    var fields: [String: JSONValue] = ["job": current, "manual": .bool(manual)]
                    if op == "probe" {
                        fields["consent"] = .bool(app?.cloudConsent == true)
                        if let password = vault.password(for: current) { fields["password"] = .string(password) }
                    }
                    if op == "execute" { fields.merge(try await connection(spec, for: bridge)) { _, new in new } }
                    let result = try await request(bridge, op, fields)
                    guard !stopping else { throw AutomationError("stop") }
                    current = try apply(result, replacing: current)
                    if current["pending"].isNull { break }
                }
            } catch {
                guard !closed, blocked.isEmpty else { return }
                let stopped = stopping
                finish(bridge)
                if !current["pending"].isNull {
                    do { try await change(current, op: stopped ? "stop" : "recover") }
                    catch { block(error) }
                } else if stopped && current["enabled"].flag {
                    try await change(current, op: "pause")
                } else if (error as? AutomationError)?.code != "early" && !manual {
                    block(error)
                }
                if !stopped { problem = error.localizedDescription }
            }
            if blocked.isEmpty && !closed && !Task.isCancelled {
                Task { [weak self] in await self?.tick() }
            }
        } catch { problem = error.localizedDescription }
    }
}

extension AutomationCenter {
    static func mightSchedule(_ text: String) -> Bool {
        guard text.count <= 4000 else { return false }
        return text.range(of: #"(?i)(/auto|/расписание|напомни|запланир|создай автоматизац|кажд|часа|через|будням|рабочие дни|будние дни|выходным|по утрам|по вечерам|ежедн|ежечас|ежене|раз в |сегодня|завтра|понедель|вторник|сред(?:у|ам|ы|а)|четверг|пятниц|суббот|воскресень|20\d\d-\d\d-\d\d|\b(schedule|automation|remind|every|each|after |in half (?:an )?hour|hourly|daily|weekly|tomorrow|today|weekdays?|weekends?|monday|tuesday|wednesday|thursday|friday|saturday|sunday|in [^ ]+ (?:days?|mins?|minutes?|hrs?|hours?)))"#, options: .regularExpression) != nil
    }

    func dismiss() { editor = nil; history = ""; problem = "" }

    /// If an ordinary request looked like a schedule, send just the original composer
    /// draft through its normal conversation. Never copy settings or passwords from the form.
    func sendOriginal(_ edit: AutomationEdit) async {
        guard let app, let origin = edit.origin, editor?.id == edit.id, !closed,
              !busy, !app.operationBusy, !app.isRunning(origin.id), !origin.archived,
              !origin.draft.trimmingCharacters(in: .whitespacesAndNewlines).hasPrefix("/"),
              app.conversations.first(where: { $0.id == origin.id }) == origin else {
            problem = L10n.pick("Чат изменился. Проверьте черновик перед отправкой.", "The chat changed. Check the draft before sending.")
            return
        }
        dismiss()
        app.showAutomations = false
        await app.submit(conversationID: origin.id, detectSchedule: false)
    }

    func propose(_ text: String, in conversation: Conversation?, app: AppModel, surface: WorkspacePresentations,
                 voice: Bool = false, force: Bool = false, authorized: () -> Bool = { true }) async -> Bool {
        guard force || Self.mightSchedule(text) else { return false }
        let key = conversation?.id ?? UUID()
        guard parsing.insert(key).inserted else { return true }
        defer { parsing.remove(key) }
        let parser = BridgeClient(configuration: config)
        defer { parser.shutdown() }
        do {
            let response = try await parser.request("automation", ["op": .string("parse"), "text": .string(text)])
            guard !closed, !Task.isCancelled, authorized() else { return false }
            if let conversation, !voice {
                guard app.conversations.first(where: { $0.id == key }) == conversation, !app.isRunning(key) else { return true }
            }
            guard case let .object(draft) = response["draft"] else { throw AutomationError("connection") }
            guard !draft.isEmpty || force else { return false }
            var preset = AutomationCopy.selection(conversation ?? app.selected)
            preset.merge(draft) { _, new in new }
            if draft.isEmpty {
                preset["instruction"] = .string(text)
                preset["title"] = .string(String(text.prefix(58)))
            }
            if draft["reminder"]?.flag == true { preset["provider"] = .string("none") }
            guard editor == nil else {
                problem = L10n.pick("Сначала завершите редактирование открытого расписания.", "Finish editing the open schedule first.")
                return true
            }
            if voice { app.desktop.revealWorkspace() }
            app.openAutomations(in: surface)
            editor = AutomationEdit(prior: nil, preset: .object(preset), origin: voice ? nil : conversation)
            return true
        } catch {
            if force || text.hasPrefix("/") {
                app.report(AutomationError("connection"))
                return true
            }
            return false
        }
    }

    func openHistory(_ id: String) {
        guard let current = job(id) else { return }
        history = id
        if current["unread"].flag && !busy {
            Task { [weak self] in await self?.control(current, op: "ack") }
        }
    }
}

extension AppModel {
    func openAutomations(focus: String = "", in target: WorkspacePresentations? = nil) {
        presentations.prepare("automations", in: target ?? presentations.currentDestination)
        if !showAutomations { automations.dismiss() }
        if !focus.isEmpty && automations.editor == nil { automations.openHistory(focus) }
        showAutomations = true
    }
}
