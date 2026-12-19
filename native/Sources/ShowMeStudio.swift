import AppKit
import AVKit
import SwiftUI
import UniformTypeIdentifiers

@MainActor
final class ShowMeStudio: NSObject, ObservableObject, NSWindowDelegate {
    enum Step { case choose, preparing, recording, preview, running, result }
    weak var app: AppModel?
    private var panel: NSPanel?
    private var studioFrame: NSRect?
    private var recording: ShowMeRecording?
    private var operation: Task<Void, Never>?
    private var origin: ShowMeOrigin?
    // A file provider may finish after closing the studio or re-opening the same chat.
    private var selectionID = UUID()
    private var state: URL { app!.serviceClient.configuration.stateDirectory }
    private var sessionDirectory: URL?
    @Published private(set) var step = Step.choose
    @Published private(set) var status = ""
    @Published private(set) var issue: String?
    @Published private(set) var clip: ShowMeClip?
    @Published private(set) var after: ShowMeClip?
    @Published private(set) var review: ShowMeReview?
    @Published private(set) var diff: JSONValue = .null
    @Published private(set) var recent: [ShowMeReview] = []
    @Published private(set) var taskID: UUID?
    @Published private var responseID: UUID?
    @Published private(set) var working = false
    @Published private(set) var started = Date()
    @Published var link = ""
    @Published var question = ""
    @Published var start = 0
    @Published var end = 0
    @Published var sound = true
    @Published var mic = false
    @Published var repair = false {
        didSet {
            if !repair { allowed = false; replay = false; localFiles = .null; selectedFiles.removeAll() }
        }
    }
    @Published private(set) var localFiles: JSONValue = .null
    @Published var selectedFiles: Set<String> = []
    var localPaths: [String] { localFiles["files"].items.map { $0["path"].text } }
    @Published var allowed = false
    @Published var replay = false
    @Published var modelID = "gpt-6.3-astra"
    @Published var display: CGDirectDisplayID = 0
    let beforePlayer = AVPlayer()
    let afterPlayer = AVPlayer()
    var selection: ShowMeSelection? { clip.map { ShowMeSelection(clip: $0, start: start, end: end, sound: sound) } }
    var source: Conversation? { app?.conversations.first { $0.id == origin?.id } }
    var account: CodexAccountConnection? { app?.codexAccounts.connection(origin?.account) }
    var options: [CodexModelOption] {
        guard let clip else { return [] }
        return account?.models.compactMap {
            let inputs = $0["input_modalities"].items
            guard !sound || inputs.contains(.string("audio")), !clip.video || inputs.contains(.string("image")) else { return nil }
            return CodexModelOption($0)
        } ?? []
    }
    var task: Conversation? { app?.conversations.first { $0.id == taskID } }
    var taskAnswer: ChatMessage? { task?.messages.first { $0.id == responseID && ($0.role == "assistant" || $0.isError) } }
    var directory: URL? { review?.directory(state) }
    var targetSeparate: Bool { repair || origin?.provider != "codex" || modelID != origin?.model || origin.map { app?.isRunning($0.id) == true } == true }
    var capturingAudio: Bool { recording != nil }
    var busy: Bool { step == .preparing || step == .running || step == .recording || working }

    init(app: AppModel) { self.app = app }

    func open(_ conversation: UUID?, file: URL? = nil) {
        guard let app, let chat = app.conversations.first(where: { $0.id == conversation }) else { return }
        if panel == nil {
            let window = NSPanel(contentRect: NSRect(x: 0, y: 0, width: 698, height: 676),
                                 styleMask: [.titled, .closable, .resizable], backing: .buffered, defer: false)
            window.title = "Show Me  ·  Proto-Mind"
            window.isFloatingPanel = true
            window.hidesOnDeactivate = false
            window.level = .floating
            window.collectionBehavior = DesktopWindowPolicy.floating
            window.isReleasedWhenClosed = false
            window.delegate = self
            window.contentMinSize = NSSize(width: 490, height: 395)
            window.contentView = NSHostingView(rootView: ShowMeStudioView(studio: self, app: app))
            window.center()
            panel = window
        }
        if !busy && (file != nil || step == .choose || origin?.id != chat.id && step != .result) {
            reset(chat)
            if let file { load(file) }
        } else if !busy && step == .result && origin?.id != chat.id && taskID != chat.id {
            reset(chat)
        }
        NSApp.activate(ignoringOtherApps: true)
        panel?.makeKeyAndOrderFront(nil)
    }

    private func reset(_ chat: Conversation) {
        guard !busy else { return }
        discardPreview()
        origin = ShowMeOrigin(chat)
        taskID = nil; responseID = nil; review = nil; diff = .null; after = nil; status = ""; question = ""; link = ""
        issue = nil; step = .choose; mic = false; repair = false; allowed = false; replay = false
        display = ShowMeRecording.displayID(panel?.screen ?? NSScreen.main) ?? CGMainDisplayID()
        recent = ShowMeReview.recent(state)
    }

    func newClip() {
        guard let chat = source ?? app?.selected else { return }
        reset(chat)
    }

    private func discardPreview() {
        selectionID = UUID()
        beforePlayer.pause(); afterPlayer.pause()
        beforePlayer.replaceCurrentItem(with: nil); afterPlayer.replaceCurrentItem(with: nil)
        if let folder = sessionDirectory, review == nil { try? FileManager.default.removeItem(at: folder) }
        sessionDirectory = nil; clip = nil; after = nil
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        if step == .recording { stopRecording(); return false }
        if step == .preparing { cancel(); return false }
        beforePlayer.pause(); afterPlayer.pause()
        if !busy && step != .result { newClip() }
        sender.orderOut(nil)
        return false
    }
    func shutdown() {
        if step == .preparing { operation?.cancel() }
        if let recording { Task { _ = try? await recording.stop() } }
        if !busy { discardPreview() }
        panel?.orderOut(nil); panel?.contentView = nil; panel = nil
    }

    func chooseFile() {
        guard let panel, !busy, step == .choose else { return }
        let ticket = selectionID
        let picker = NSOpenPanel()
        picker.allowedContentTypes = [.movie, .video, .audio] + ShowMeClip.extensions.compactMap { UTType(filenameExtension: $0) }
        picker.allowsMultipleSelection = false; picker.canChooseDirectories = false
        picker.beginSheetModal(for: panel) { [weak self] result in
            guard let self, self.selectionID == ticket, result == .OK, let file = picker.url else { return }
            self.load(file)
        }
    }

    func load(_ file: URL? = nil) {
        guard !busy, step == .choose else { return }
        selectionID = UUID()
        issue = nil; step = .preparing
        status = file == nil ? L10n.pick("Загружаю запись", "Downloading clip") : L10n.pick("Открываю файл", "Opening file")
        let address = link
        if let file, ShowMeClip.container(for: file.pathExtension) != nil {
            status = L10n.pick("Готовлю запись на Mac. Конвертация может занять несколько минут.", "Preparing media on your Mac. Conversion may take a few minutes.")
        }
        operation = Task {
            do {
                let folder = try ShowMeClip.newFolder(state)
                sessionDirectory = folder
                let clip: ShowMeClip
                if let file { clip = try await ShowMeClip.copy(file, to: folder) }
                else { clip = try await ShowMeLink.load(address, in: folder) }
                try Task.checkCancellation()
                link = ""
                preview(clip)
            } catch { failed(error) }
        }
    }
    func drop(_ provider: NSItemProvider) {
        guard !busy, step == .choose else { return }
        let ticket = selectionID
        Task {
            do {
                let url = try await NativeAttachmentDrop.loadURL(provider)
                guard selectionID == ticket, step == .choose else { return }
                load(url)
            } catch { if selectionID == ticket { issue = error.localizedDescription } }
        }
    }
    private func failed(_ error: Error) {
        if !Task.isCancelled && !(error is CancellationError) { issue = error.localizedDescription }
        if review != nil { step = .result }
        else if clip != nil { step = .preview }
        else { discardPreview(); step = .choose }
    }
    private func preview(_ data: ShowMeClip) {
        clip = data; sound = data.audio
        start = 0; end = min(data.duration, ShowMeClip.maxInterval)
        beforePlayer.replaceCurrentItem(with: AVPlayerItem(asset: ShowMeClip.asset(data.url)))
        beforePlayer.isMuted = !sound
        seek(start)
        step = .preview
        chooseModel()
    }
    func chooseModel() {
        let models = options
        if let current = source, current.provider == "codex", models.contains(where: { $0.id == current.model }) {
            modelID = current.model
        } else {
            modelID = models.first(where: { $0.id == "gpt-6.3-astra" })?.id ?? models.first?.id ?? "gpt-6.3-astra"
        }
    }

    func selectInterval(start newStart: Int? = nil, end newEnd: Int? = nil) {
        guard let clip else { return }
        if let newStart {
            start = min(max(0, newStart), clip.duration - 1)
            if start >= end || end - start > ShowMeClip.maxInterval {
                end = min(clip.duration, start + ShowMeClip.maxInterval)
            }
        }
        if let newEnd {
            end = min(max(1, newEnd), clip.duration)
            if end <= start || end - start > ShowMeClip.maxInterval {
                start = max(0, end - ShowMeClip.maxInterval)
            }
        }
        seek(newStart != nil ? start : max(start, end - 120))
    }
    func seek(_ time: Int) {
        beforePlayer.pause()
        beforePlayer.currentItem?.forwardPlaybackEndTime = CMTime(value: Int64(end), timescale: 1000)
        beforePlayer.seek(to: CMTime(value: Int64(time), timescale: 1000), toleranceBefore: .zero, toleranceAfter: .zero)
    }
    func play() {
        seek(start)
        afterPlayer.pause()
        afterPlayer.seek(to: .zero, toleranceBefore: .zero, toleranceAfter: .zero)
        let time = CMClockGetTime(CMClockGetHostTimeClock()) + CMTime(value: 150, timescale: 1000)
        beforePlayer.setRate(1, time: CMTime(value: Int64(start), timescale: 1000), atHostTime: time)
        if after != nil { afterPlayer.setRate(1, time: .zero, atHostTime: time) }
    }

    private func compact(_ on: Bool) {
        guard let panel else { return }
        if on {
            studioFrame = panel.frame
            panel.contentMinSize = NSSize(width: 290, height: 58)
            panel.setContentSize(NSSize(width: 330, height: 62))
            if let screen = NSScreen.screens.first(where: { ShowMeRecording.displayID($0) == display }) {
                panel.setFrameTopLeftPoint(NSPoint(x: screen.visibleFrame.maxX - 354, y: screen.visibleFrame.maxY - 24))
            }
        } else if let studioFrame {
            panel.setFrame(studioFrame, display: true)
            panel.contentMinSize = NSSize(width: 490, height: 395)
            self.studioFrame = nil
        }
    }

    func record() {
        guard !busy, let panel else { return }
        app?.responseReader.stop()
        issue = nil; step = .preparing
        status = L10n.pick("Подготовка записи экрана", "Preparing screen recording")
        let handle = ShowMeRecording()
        recording = handle
        let microphone = mic, screen = display
        operation = Task { [self, handle] in
            do {
                let folder = try ShowMeClip.newFolder(state)
                sessionDirectory = folder
                compact(true)
                handle.onFinish = { [weak self, weak handle] result in
                    guard let self, let handle, self.recording === handle else { return }
                    self.recording = nil; self.compact(false)
                    self.step = .preparing; self.status = L10n.pick("Открываю запись", "Opening capture")
                    self.operation = Task {
                        do {
                            let clip = try await ShowMeClip.inspect(result.get())
                            try Task.checkCancellation()
                            self.preview(clip)
                            if microphone && !clip.audio {
                                self.issue = L10n.pick("Запись не содержит звуковой дорожки. Проверьте микрофон.", "No audio track was captured. Check the microphone.")
                            }
                        } catch { self.failed(error) }
                    }
                }
                try await handle.recordDisplay(id: screen, excluding: panel.windowNumber,
                                                file: folder.appendingPathComponent("source.mp4"), microphone: microphone)
                guard recording === handle else { return }
                started = Date(); step = .recording
            } catch {
                guard recording === handle else { return }
                recording = nil; compact(false); failed(error)
            }
        }
    }

    func stopRecording() {
        guard let recording else { return }
        Task { _ = try? await recording.stop() }
    }
    func cancel() {
        if step == .preparing { operation?.cancel() }
        if step == .running, let taskID { Task { await app?.stop(conversationID: taskID) } }
    }
}

extension ShowMeStudio {
    /// Reading the list is local and does not depend on cloud consent.
    func listLocalEdits() {
        guard let app, step == .preview, !busy, repair, let workspace = origin?.workspace else { return }
        issue = nil; localFiles = .null; selectedFiles.removeAll()
        status = L10n.pick("Проверяю файлы проекта", "Checking project files")
        step = .preparing
        operation = Task {
            do {
                let catalog = try await app.serviceClient.request("show_me_sources", ["workspace_root": .string(workspace)])
                try Task.checkCancellation()
                localFiles = catalog
                step = .preview
            } catch { failed(error) }
        }
    }

    func send() {
        guard step == .preview, let app, let selection, let origin, !repair || allowed && origin.workspace != nil else { return }
        issue = nil
        let repair = self.repair, replay = self.replay && repair, id = targetSeparate ? UUID() : origin.id
        let question = question.trimmingCharacters(in: .whitespacesAndNewlines)
        let model = modelID, profile = state
        let localBase = localFiles["base"].text
        var local: [String: String] = [:]
        if repair {
            for entry in localFiles["files"].items where selectedFiles.contains(entry["path"].text) {
                local[entry["path"].text] = entry["stamp"].text
            }
            guard local.count == selectedFiles.count else {
                issue = L10n.pick("Список файлов изменился. Обновите его.", "The file list changed. Refresh it.")
                return
            }
        }
        let account = self.account?.account["email"].text
        beforePlayer.pause()
        step = .preparing
        status = L10n.pick("Готовлю фрагмент", "Preparing selection")
        operation = Task {
            do {
                let source = try app.showMeOrigin(origin)
                guard question.utf8.count <= 22_000 else {
                    throw NativeError.message(L10n.pick("Сократите описание задачи.", "Shorten the request."))
                }
                let packet = try await ShowMePacket.prepare(selection, state: profile, conversation: id, repair: repair, replay: replay)
                defer { packet.remove() }
                let turn = ShowMeTurn(selection: selection, packet: packet, repair: repair, replay: replay)
                try Task.checkCancellation()
                let client = app.codexAccounts.connection(source.codexAccountID).client
                let options = try await client.request("models")["models"].items
                try Task.checkCancellation()
                guard let supported = options.first(where: { $0["id"].text == model })?["input_modalities"].items,
                      !selection.sound || supported.contains(.string("audio")),
                      !selection.clip.video || supported.contains(.string("image")) else {
                    throw NativeError.message(L10n.pick("Аккаунт не подтвердил поддержку этого формата. Проверьте вход, выберите Astra или отключите звук в видео.",
                                                         "The account didn't confirm support for this input. Check sign-in, choose Astra or mute the video."))
                }
                _ = try app.showMeOrigin(origin)
                var destination = source.workspacePath
                if repair, let root = destination {
                    status = L10n.pick("Создаю отдельную копию Git", "Creating a separate Git checkout")
                    let originalHash = try await selection.clip.digest()
                    try Task.checkCancellation()
                    var fields: [String: JSONValue] = ["workspace_root": .string(root)]
                    if !local.isEmpty {
                        fields["base_commit"] = .string(localBase)
                        fields["local_sources"] = .object(local.mapValues(JSONValue.string))
                    }
                    let copy = try await app.serviceClient.request(local.isEmpty ? "workspace_worktree" : "show_me_worktree", fields)
                    guard local.isEmpty || copy["local_file_count"].integer == local.count else {
                        throw NativeError.message(L10n.pick("Файлы в копии не подтверждены. Задача не запущена.", "Could not verify the selected files. Task was not started."))
                    }
                    guard copy["path"].text.hasPrefix("/"), !copy["base_commit"].text.isEmpty,
                          let uuid = UUID(uuidString: selection.clip.url.deletingLastPathComponent().lastPathComponent) else { throw ShowMeClip.invalid }
                    let item = ShowMeReview(id: uuid, taskID: id, source: copy["source_project"].text, checkout: copy["path"].text,
                                            base: copy["base_commit"].text, filename: selection.clip.url.lastPathComponent,
                                            start: selection.start, end: selection.end, created: Date(),
                                            localSources: local.isEmpty ? nil : local, originalHash: originalHash)
                    review = item; destination = item.checkout
                    try item.save(profile)
                }
                try Task.checkCancellation()
                guard self.account?.account["email"].text == account else {
                    throw NativeError.message(L10n.pick("Аккаунт изменился. Запись не отправлена.", "The account changed. No media was sent."))
                }
                taskID = id
                try await app.runShowMe(turn, question: question, origin: origin, targetID: id, model: model, path: destination) {
                    self.step = .running
                    self.status = L10n.pick("В работе", "Working")
                }
                await turn.finish()
                responseID = turn.responseID ?? turn.errorID
                if turn.responseID == nil || !turn.saved {
                    issue = L10n.pick("Завершение задачи не подтверждено. Проверьте чат перед повтором.",
                                      "Completion wasn't confirmed. Check the conversation before retrying.")
                }
                if var item = review {
                    item.responseID = responseID
                    item.learningRunID = app.conversations.first(where: { $0.id == item.taskID })?
                        .messages.first(where: { $0.id == responseID })?.turnReference?["run_id"].text
                    item.replayHash = turn.replayHash
                    item.completed = turn.responseID != nil && turn.saved
                    review = item
                    try item.save(profile)
                    await loadReview(item)
                } else {
                    step = .result
                }
            } catch { failed(error) }
        }
    }

    func openTask() {
        guard let app, let id = taskID, task != nil else { return }
        beforePlayer.pause(); afterPlayer.pause()
        if app.desktop.enabled { app.desktop.expand() }
        app.select(id)
        panel?.orderOut(nil)
    }

    func openRecent(_ item: ShowMeReview) {
        guard !busy else { return }
        discardPreview()
        working = true
        issue = nil; link = ""; allowed = false
        operation = Task { await loadReview(item) }
    }

    private func loadReview(_ item: ShowMeReview) async {
        working = true; step = .result; review = item; taskID = item.taskID; responseID = item.responseID; diff = .null
        defer { working = false }
        let location = item.directory(state)
        guard location.resolvingSymlinksInPath().path == location.path else { issue = ShowMeClip.invalid.localizedDescription; return }
        let original = location.appendingPathComponent(item.filename)
        if clip == nil { clip = try? await ShowMeClip.inspect(original) }
        guard let clip, clip.url.path == original.path, let fingerprint = item.originalHash,
              item.start >= 0, item.end > item.start, item.end <= clip.duration, item.end - item.start <= ShowMeClip.maxInterval,
              (try? await clip.digest()) == fingerprint else {
            self.clip = nil
            beforePlayer.replaceCurrentItem(with: nil)
            issue = L10n.pick("Не удалось проверить исходную запись. Откройте рабочую копию для ручной проверки.",
                              "Could not verify the original recording. Inspect the checkout manually.")
            return
        }
        beforePlayer.replaceCurrentItem(with: AVPlayerItem(asset: ShowMeClip.asset(clip.url)))
        beforePlayer.isMuted = true
        start = item.start; end = item.end
        seek(start)
        if let hash = item.replayHash, let data = try? await ShowMeClip.inspect(location.appendingPathComponent("after.mp4")),
           data.video, (try? await data.digest()) == hash {
            after = data; afterPlayer.replaceCurrentItem(with: AVPlayerItem(asset: ShowMeClip.asset(data.url)))
            afterPlayer.isMuted = true
        }
        recent = ShowMeReview.recent(state)
        guard !item.applied, let app else { return }
        do { diff = try await app.serviceClient.request("show_me_preview", item.params) }
        catch { issue = error.localizedDescription }
    }

    func apply() {
        guard let app, !busy, !app.operationBusy, var item = review, item.completed, !item.applied, diff["ready"].flag,
              !diff["patch"].text.isEmpty, !app.isRunning(item.taskID), !app.privateBackupRestartRequired,
              !app.conversations.contains(where: { ($0.workspacePath == item.source || $0.workspacePath == item.checkout) && app.isRunning($0.id) }) else {
            issue = L10n.pick("Проверьте изменения и дождитесь завершения задач проекта.", "Review the changes and wait for active project tasks to finish.")
            return
        }
        var params = item.params
        params["reviewed_digest"] = diff["digest"]
        if let runID = item.learningRunID {
            params["learning_run"] = .object(["run_id": .string(runID), "conversation_id": .string(item.taskID.uuidString)])
        }
        let account = app.conversations.first(where: { $0.id == item.taskID })?.codexAccountID
        let client = app.codexAccounts.connection(account).client
        working = true; issue = nil
        operation = Task {
            defer { working = false }
            do {
                let result = try await client.request("show_me_apply", params)
                guard result["applied"].flag, result["digest"] == diff["digest"] else { throw ShowMeClip.invalid }
                item.applied = true; review = item; diff = .null
                if result["learning"]["state"].text == "review", let response = item.responseID {
                    app.setLearningOffer(true, chat: item.taskID, message: response)
                }
                if result["learning"]["state"].text == "unavailable" {
                    issue = L10n.pick("Изменения перенесены. Проверьте память проекта.", "Changes applied. Check the project memory.")
                }
                try item.save(state)
                recent = ShowMeReview.recent(state)
            } catch {
                diff = .null
                issue = error.localizedDescription + " " + L10n.pick("Проверьте исходную папку перед повтором.", "Inspect the source folder before retrying.")
            }
        }
    }

    func forget() {
        guard !busy, let item = review, let app, !app.isRunning(item.taskID) else { return }
        do {
            let directory = item.directory(state)
            guard directory.path == directory.resolvingSymlinksInPath().path else { throw ShowMeClip.invalid }
            discardPreview()
            // Only PM's media cache and review metadata. No original, task
            // history or worktree is deleted by this action.
            try FileManager.default.removeItem(at: directory)
            newClip()
        } catch { issue = error.localizedDescription }
    }
}
