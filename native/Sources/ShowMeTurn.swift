import Foundation

/// Small, private review descriptor. Never put the local media, signed URL,
/// access grant, or patch contents in conversation records or preferences.
struct ShowMeReview: Codable, Identifiable, Equatable {
    let id: UUID
    let taskID: UUID
    let source: String
    let checkout: String
    let base: String
    let filename: String
    let start, end: Int
    let created: Date
    var localSources: [String: String]?
    var originalHash: String?
    var responseID: UUID?
    var learningRunID: String?
    var replayHash: String?
    var completed = false
    var applied = false

    var params: [String: JSONValue] {
        var fields: [String: JSONValue] = ["workspace_root": .string(checkout), "source_project": .string(source), "base_commit": .string(base)]
        if let localSources { fields["local_sources"] = .object(localSources.mapValues(JSONValue.string)) }
        return fields
    }
    func directory(_ state: URL) -> URL {
        state.resolvingSymlinksInPath().appendingPathComponent("ShowMeClips").appendingPathComponent(id.uuidString.lowercased())
    }
    func save(_ state: URL) throws {
        let folder = directory(state)
        guard folder.resolvingSymlinksInPath().path == folder.path else { throw ShowMeClip.invalid }
        try JSONEncoder().encode(self).write(to: folder.appendingPathComponent("review.json"), options: .atomic)
    }
    static func recent(_ state: URL) -> [Self] {
        let root = state.resolvingSymlinksInPath().appendingPathComponent("ShowMeClips")
        guard root.resolvingSymlinksInPath().path == root.path,
              let folders = try? FileManager.default.contentsOfDirectory(at: root, includingPropertiesForKeys: nil) else { return [] }
        return folders.compactMap { entry -> Self? in
            // Directory enumeration may use /private/var even when the state
            // root uses /var. Rebuild under that root, then reject symlinks.
            let folder = root.appendingPathComponent(entry.lastPathComponent)
            let url = folder.appendingPathComponent("review.json")
            guard UUID(uuidString: folder.lastPathComponent) != nil,
                  url.resolvingSymlinksInPath().path == url.path,
                  let stamp = try? ShowMeClip.stamp(url), stamp.0 < 262_144,
                  let data = try? Data(contentsOf: url), let item = try? JSONDecoder().decode(Self.self, from: data),
                  item.start >= 0, item.end > item.start, item.end - item.start <= ShowMeClip.maxInterval,
                  item.directory(state).path == folder.path, item.filename == URL(fileURLWithPath: item.filename).lastPathComponent,
                  ShowMeClip.isMedia(URL(fileURLWithPath: item.filename)) else { return nil }
            return item
        }.sorted { $0.created > $1.created }
    }
}

@MainActor
final class ShowMeTurn {
    let selection: ShowMeSelection
    let packet: ShowMePacket
    let repair: Bool
    let replay: Bool
    var responseID: UUID?
    var errorID: UUID?
    private(set) var replayHash: String?
    var saved = false
    private var testRecording: ShowMeRecording?
    private var recordingStarted = false
    private var acceptingTools = true
    private var detailCount = 0
    var replayFile: URL { selection.clip.url.deletingLastPathComponent().appendingPathComponent("after.mp4") }

    init(selection: ShowMeSelection, packet: ShowMePacket, repair: Bool, replay: Bool) {
        self.selection = selection
        self.packet = packet
        self.repair = repair
        self.replay = repair && replay
    }

    func prompt(_ question: String) -> String {
        let request = question.trimmingCharacters(in: .whitespacesAndNewlines)
        let mode = repair ? L10n.pick("Исправить в копии", "Fix in a copy") : L10n.pick("Разобрать", "Analyze")
        var parts = ["Show Me", mode, ShowMeClip.time(selection.start) + " – " + ShowMeClip.time(selection.end)]
        if !packet.times.isEmpty { parts.append(L10n.pick("кадров \(packet.times.count)", "\(packet.times.count) frames")) }
        if packet.audio { parts.append(L10n.pick("звук", "audio")) }
        let fallback = repair
            ? L10n.pick("Найди причину показанной проблемы, воспроизведи, исправь и проверь в отдельной копии. Покажи, что удалось подтвердить.",
                        "Reproduce, fix and test the demonstrated issue in the separate checkout. Report what you verified.")
            : L10n.pick("Разбери запись по времени. Отметь важные моменты и то, что требует уточнения.",
                        "Analyze the clip with timestamps. Highlight important details and uncertainties.")
        return parts.joined(separator: " · ") + "\n\n" + (request.isEmpty ? fallback : request)
    }

    func tool(_ name: String, args: JSONValue, workspace: String) async throws -> JSONValue {
        guard repair && acceptingTools else { throw CancellationError() }
        if name == "pm_clip_frame" {
            guard detailCount < 36, case .number = args["ms"] else { throw NativeError.message("Choose a timestamp in this clip. Up to 36 detail frames.") }
            detailCount += 1
            let frame = try await selection.detail(at: args["ms"].integer)
            guard acceptingTools else { throw CancellationError() }
            return .object(["timestamp_ms": .number(Double(frame.ms)), "image_url": .string("data:image/jpeg;base64," + frame.jpeg.base64EncodedString())])
        }
        guard name == "pm_record_replay", replay else { throw NativeError.message("Test window recording wasn't enabled.") }
        let root = URL(fileURLWithPath: workspace)
        switch args["action"].text {
        case "list":
            let windows = try await ShowMeRecording.windows(in: root)
            guard acceptingTools else { throw CancellationError() }
            return .array(windows.prefix(32).map { window in
                .object(["window_id": .number(Double(window.windowID)), "app": .string(window.owningApplication?.applicationName ?? ""),
                         "width": .number(Double(window.frame.width)), "height": .number(Double(window.frame.height))])
            })
        case "start":
            guard !recordingStarted, args["window_id"].integer > 0 else { throw NativeError.message("One test recording per turn. Select a listed window.") }
            let recorder = ShowMeRecording()
            recordingStarted = true
            testRecording = recorder
            do {
                try await recorder.recordTestWindow(id: args["window_id"].integer, in: root, file: replayFile)
                guard acceptingTools else { _ = try? await recorder.stop(); throw CancellationError() }
                return .object(["recording": .bool(true), "time_limit_seconds": .number(30)])
            } catch {
                testRecording = nil
                recordingStarted = FileManager.default.fileExists(atPath: replayFile.path)
                throw error
            }
        case "stop":
            guard let recorder = testRecording else { throw NativeError.message("No test recording started.") }
            let clip = try await ShowMeClip.inspect(recorder.stop())
            guard acceptingTools && clip.video else { throw ShowMeClip.invalid }
            return .object(["recorded": .bool(true), "duration_ms": .number(Double(clip.duration)), "verified_fix": .bool(false)])
        default: throw ShowMeClip.invalid
        }
    }

    func closeTools() {
        acceptingTools = false
        if let recorder = testRecording { Task { _ = try? await recorder.stop() } }
    }
    func finish() async {
        acceptingTools = false
        if let recorder = testRecording, let file = try? await recorder.stop(), file == replayFile,
           let recording = try? await ShowMeClip.inspect(file), recording.video {
            replayHash = try? await recording.digest()
        }
        packet.remove()
    }
}

struct ShowMeOrigin: Equatable {
    let id: UUID
    let provider, model, effort: String
    let account: UUID?
    let workspace: String?
    init(_ item: Conversation) {
        id = item.id; provider = item.provider; model = item.model; effort = item.reasoningEffort
        account = item.codexAccountID; workspace = item.workspacePath
    }
}

extension AppModel {
    func showMeOrigin(_ origin: ShowMeOrigin) throws -> Conversation {
        guard !operationBusy, !historyPersistence.blocksSubmission, !store.writeBlocked, !privateBackupRestartRequired,
              let source = conversations.first(where: { $0.id == origin.id && !$0.archived }),
              ShowMeOrigin(source) == origin else {
            throw NativeError.message(L10n.pick("Чат, проект или аккаунт изменился. Откройте Show Me снова.", "The chat, project or account changed. Reopen Show Me."))
        }
        guard cloudConsent else {
            throw NativeError.message(L10n.pick("Для передачи записи включите облачную обработку в настройках.", "Enable cloud processing in Settings to send a clip."))
        }
        return source
    }

    func runShowMe(_ turn: ShowMeTurn, question: String, origin: ShowMeOrigin, targetID: UUID,
                   model: String, path: String?, didStart: () -> Void) async throws {
        let source = try showMeOrigin(origin)
        let text = turn.prompt(question)
        guard text.utf8.count < 24_000, !isRunning(targetID) else {
            throw NativeError.message(L10n.pick("Сократите вопрос или дождитесь окончания задачи.", "Shorten the request or wait for the active task."))
        }
        guard !turn.repair || (path != nil && path != source.workspacePath && targetID != source.id) else { throw ShowMeClip.invalid }
        if targetID != source.id {
            var chat = Conversation()
            chat.id = targetID; chat.provider = "codex"; chat.model = model
            chat.autoSkillsEnabled = source.autoSkillsEnabled
            chat.autoProjectRecallEnabled = source.autoProjectRecallEnabled
            chat.memorySuggestionsEnabled = source.memorySuggestionsEnabled
            chat.codexAccountID = source.codexAccountID; chat.workspacePath = path
            if source.provider == "codex" && model == source.model { chat.reasoningEffort = source.reasoningEffort }
            chat.title = "Show Me · " + String((question.isEmpty ? (turn.repair ? L10n.pick("Исправление", "Repair") : L10n.pick("Разбор записи", "Clip review")) : question).prefix(70))
            // The bridge needs a conversation for account binding before Send.
            // Keep it out of the sidebar and history until the first message.
            provisionalPanelConversations.insert(targetID)
            conversations.insert(chat, at: 0)
        }
        defer {
            if targetID != source.id { finishPanelDraft(targetID) }
        }
        guard let target = conversations.first(where: { $0.id == targetID }),
              target.provider == "codex", target.codexAccountID == source.codexAccountID,
              target.workspacePath == path, target.model == model else { throw ShowMeClip.invalid }
        let identity = ShowMeOrigin(target)
        let state = execution(for: targetID)
        let launch = state.beginPreparation()
        var granted = false
        defer {
            if granted && state.preparationID == launch { discardAgentGrants(for: targetID, forgetSelection: false) }
            state.finishPreparation(launch)
        }
        func validate() throws {
            try Task.checkCancellation()
            guard executions[targetID] === state, state.preparationID == launch else { throw CancellationError() }
            _ = try showMeOrigin(identity)
        }
        try await prepareConversationAccount(state)
        try validate()
        let capability = try await state.client.request("show_me_capabilities")
        try validate()
        guard capability["version"].integer == 1 else { throw ShowMeClip.invalid }
        if turn.repair, let path {
            let access = try await state.client.request("agent_access", [
                "conversation_id": .string(targetID.uuidString), "mode": .string("full_access"),
                "cloud_consent": .bool(true), "confirmation": .string("ALLOW FULL MAC ACCESS"), "workspace_root": .string(path)])
            do {
                try validate()
                guard access["mode"].text == "full_access", access["workspace_root"].text == path, !access["token"].text.isEmpty else { throw ShowMeClip.invalid }
            } catch {
                _ = try? await state.client.request("agent_access", ["conversation_id": .string(targetID.uuidString), "mode": .string("chat")])
                throw error
            }
            agentGrants[targetID] = AgentAccessGrant(token: access["token"].text, workspace: path, bridgeGeneration: state.client.connectionGeneration)
            granted = true
        }
        state.showMeTurn = turn
        didStart()
        await perform(text, execution: state, confirmed: false, operatorInput: false, useDraft: false, showMe: turn)
        if state.showMeTurn === turn {
            state.showMeTurn = nil
            if granted { discardAgentGrants(for: targetID, forgetSelection: false) }
        }
    }
}
