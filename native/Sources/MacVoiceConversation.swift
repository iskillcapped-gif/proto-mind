import AVFoundation
import Foundation

enum VoiceMode: String, CaseIterable {
    case mac, live
    var title: String { self == .mac ? L10n.pick("Голос Mac", "Mac voice") : "GPT Live 1.2" }
}

enum VoiceSendMode: String, CaseIterable {
    case standard, manual, automatic
    var title: String {
        switch self {
        case .standard: return L10n.pick("По типу чата", "By chat type")
        case .manual: return L10n.pick("Только по кнопке", "Button only")
        case .automatic: return L10n.pick("После паузы во всех чатах", "After a pause in all chats")
        }
    }
    func sendsAfterPause(fullAccess: Bool, api: Bool) -> Bool {
        self == .automatic || (self == .standard && !fullAccess && !api)
    }
}

@MainActor
protocol MacVoiceSpeaking: AnyObject {
    func speak(_ text: String, locale: Locale, identifier: String?, finished: @escaping () -> Void) throws
    func stop()
}

@MainActor
final class MacSpeechOutput: NSObject, MacVoiceSpeaking, AVSpeechSynthesizerDelegate {
    private lazy var synthesizer: AVSpeechSynthesizer = {
        let speech = AVSpeechSynthesizer()
        speech.delegate = self
        return speech
    }()
    private var playing: AVSpeechUtterance?
    private var completion: (() -> Void)?
    var onWord: ((Int) -> Void)?

    static func voices(for locale: Locale) -> [AVSpeechSynthesisVoice] {
        let code = locale.language.languageCode
        return AVSpeechSynthesisVoice.speechVoices().filter {
            Locale(identifier: $0.language).language.languageCode == code
        }.sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
    }

    static func utterance(_ text: String, locale: Locale, identifier: String?) throws -> AVSpeechUtterance {
        let language = locale.identifier(.bcp47)
        let selected = identifier.flatMap { AVSpeechSynthesisVoice(identifier: $0) }
        let voice = selected.flatMap { Locale(identifier: $0.language).language.languageCode == locale.language.languageCode ? $0 : nil }
            ?? AVSpeechSynthesisVoice(language: language) ?? voices(for: locale).first
        guard let voice else {
            throw NativeError.message(L10n.pick("Установите голос для этого языка в настройках macOS.",
                                               "Install a voice for this language in macOS settings."))
        }
        let utterance = AVSpeechUtterance(string: text)
        utterance.voice = voice
        utterance.rate = AVSpeechUtteranceDefaultSpeechRate
        return utterance
    }

    func speak(_ text: String, locale: Locale, identifier: String?, finished: @escaping () -> Void) throws {
        stop()
        let next = try Self.utterance(text, locale: locale, identifier: identifier)
        playing = next
        completion = finished
        synthesizer.speak(next)
    }

    func stop() {
        guard playing != nil else { return }
        playing = nil
        completion = nil
        synthesizer.stopSpeaking(at: .immediate)
    }

    nonisolated func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer,
                                      willSpeakRangeOfSpeechString range: NSRange, utterance: AVSpeechUtterance) {
        let id = ObjectIdentifier(utterance)
        Task { @MainActor [weak self] in
            guard let self, let current = self.playing, ObjectIdentifier(current) == id else { return }
            self.onWord?(range.length)
        }
    }

    nonisolated func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didFinish utterance: AVSpeechUtterance) {
        let id = ObjectIdentifier(utterance)
        Task { @MainActor [weak self] in
            guard let self, let current = self.playing, ObjectIdentifier(current) == id else { return }
            let finished = self.completion
            self.playing = nil
            self.completion = nil
            finished?()
        }
    }
}

/// Only an entire, explicit command may interrupt a task. In particular "stop"
/// by itself belongs to speech playback, and quoted instructions stay chat text.
enum SpokenTaskCommand {
    case status, stop
    static func parse(_ phrase: String) -> Self? {
        let words = phrase.lowercased().split { !$0.isLetter && !$0.isNumber }.joined(separator: " ")
        switch words {
        case "статус задачи", "какой статус задачи", "как там задача", "что с задачей",
             "статус завдання", "який статус завдання", "як там завдання",
             "task status", "check task status", "what is the task status", "how is the task going":
            return .status
        case "останови задачу", "останови текущую задачу", "отмени задачу", "останови выполнение задачи",
             "зупини завдання", "зупини поточне завдання", "скасуй завдання",
             "stop the task", "stop task", "stop the current task", "cancel the task", "cancel task":
            return .stop
        default: return nil
        }
    }
}

/// Capture, submit one normal text turn, speak its answer and optionally
/// listen during playback so the first words of an interruption survive.
/// Only the transcript reaches the chat. Speech callbacks from a previous
/// utterance or call are discarded even when a device finishes stopping late.
@MainActor
final class MacVoiceConversation {
    enum Phase { case idle, starting, listening, finishing, review, waiting, speaking, paused }
    private struct Destination: Equatable {
        let id: UUID
        let root: String?
        let provider, model, effort: String
        let account, connection: UUID?
        let fullAccess: Bool
        let apiTools: Bool
        let apiGeneration: String?

        @MainActor init?(_ app: AppModel) {
            guard let chat = app.selected, !chat.archived,
                  app.cloudConsent || Self.local(chat.provider) else { return nil }
            id = chat.id
            root = chat.workspacePath
            provider = chat.provider
            model = chat.model
            effort = chat.reasoningEffort
            account = chat.codexAccountID
            connection = chat.provider == "acp" ? chat.acpConnectionID : chat.apiConnectionID
            fullAccess = app.hasAgentAccessSelection(chat)
            apiTools = chat.apiWorkspaceToolsEnabled
            apiGeneration = chat.apiWorkspaceGeneration
        }
        static func local(_ provider: String) -> Bool { provider == "ollama" || provider == "mock" }
    }

    private let speech: DictationRecognizing
    private let replyGate = PlaybackInputGate()
    private let speaker: MacVoiceSpeaking
    private let quietPeriod: Duration
    private weak var app: AppModel?
    private var destination: Destination?
    private var locale = Locale.current
    private var identifier: String?
    private var call = UUID()
    private var capture = UUID()
    private var playback = UUID()
    private var interruptEnabled = false
    private var spokenReply = ""
    private var echo: PlaybackTranscript?
    private var interruptedBySpeech = false
    private var explicitSend = false
    private var playbackPulse: Task<Void, Never>?
    private var monitoring: Task<Void, Never>? { didSet { changed?() } }
    private var monitorRenewedAt: ContinuousClock.Instant?
    private var settleWord: Task<Void, Never>?
    private var pauseTimer: Task<Void, Never>?
    private var operation: Task<Void, Never>?
    private var replyTicket: UUID?
    private var pendingReply: JSONValue?
    // An utterance belongs to the run visible at its first recognized word.
    // Never turn a late correction into a new (possibly paid) request.
    private enum Target: Equatable { case idle, busy(String?) }
    private var target: Target?
    private var currentTarget: Target {
        guard let id = destination?.id, let state = app?.executions[id], state.running else { return .idle }
        return .busy(state.activeRunID)
    }
    var working: Bool { currentTarget != .idle }
    private var muted = false
    private(set) var monitoringReply = false { didSet { if oldValue != monitoringReply { changed?() } } }
    var armingMicrophone: Bool { phase == .speaking && monitoring != nil && !monitoringReply }
    private(set) var phase: Phase = .idle { didSet { changed?() } }
    private(set) var transcript = "" { didSet { changed?() } }
    private(set) var automatic = false
    var changed: (() -> Void)?
    var input: ((Double) -> Void)?
    var output: ((Double) -> Void)?
    var caption: ((String, String) -> Void)?
    var failure: ((String) -> Void)?
    var conversationID: UUID? { destination?.id }

    init(speech: DictationRecognizing? = nil, speaker: MacVoiceSpeaking? = nil, quietPeriod: Duration = .milliseconds(1800)) {
        self.speech = speech ?? DictationSpeech(replyGate: replyGate)
        self.speaker = speaker ?? MacSpeechOutput()
        self.quietPeriod = quietPeriod
        (self.speaker as? MacSpeechOutput)?.onWord = { [weak self] length in
            guard let self, self.phase == .speaking else { return }
            self.playbackPulse?.cancel()
            self.output?(min(1, 0.25 + Double(length) * 0.08))
            self.playbackPulse = Task { [weak self] in
                do { try await Task.sleep(for: .milliseconds(240)) } catch { return }
                self?.output?(0)
            }
        }
    }

    static func available(in app: AppModel) -> Bool { Destination(app) != nil }

    func begin(_ app: AppModel, mode: VoiceSendMode, identifier: String?, allowsInterruption: Bool = true) async throws {
        guard let target = Destination(app), !app.operationBusy, !app.privateBackupRestartRequired,
              !app.historyPersistence.blocksSubmission, !app.store.writeBlocked else {
            throw NativeError.message(L10n.pick("Сейчас в этот чат нельзя отправить сообщение.", "This chat cannot receive a message right now."))
        }
        stop()
        self.app = app
        destination = target
        locale = app.dictation.language.locale
        self.identifier = identifier
        interruptEnabled = allowsInterruption
        automatic = mode.sendsAfterPause(fullAccess: target.fullAccess, api: target.provider == "api")
        await listen()
    }

    private var current: Bool {
        guard let app, let destination else { return false }
        return !app.privateBackupRestartRequired && !app.operationBusy && destination == Destination(app)
    }

    private func monitorReply() {
        guard interruptEnabled, !muted, phase == .speaking, monitoring == nil else { return }
        let token = playback
        monitoring = Task { [weak self] in
            guard let self, !Task.isCancelled, self.playback == token, self.phase == .speaking else { return }
            await self.listen(overReply: true)
        }
    }

    /// An Apple recognition task can finish before the synthesizer does. A
    /// successful, echo-only final closes that task, not the whole conversation.
    private func renewReplyMonitor() {
        endCapture()
        // Don't loop when a device immediately closes successive captures.
        let now = ContinuousClock.now
        if let monitorRenewedAt, now - monitorRenewedAt < .seconds(2) { return }
        monitorRenewedAt = now
        monitorReply()
    }

    private func listen(overReply: Bool = false) async {
        guard destination != nil else { return }
        guard !muted else { phase = .paused; return }
        guard current else { destinationChanged(); return }
        if overReply {
            replyGate.beginPlayback()
            echo = PlaybackTranscript(reply: spokenReply, locale: locale)
        } else { phase = .starting }
        let token = UUID()
        capture = token
        speech.onText = { [weak self] text, final in
            guard let self, self.capture == token else { return }
            self.heard(text, final: final)
        }
        speech.onLevel = { [weak self] level in
            guard let self, self.capture == token, self.phase == .listening || self.monitoringReply else { return }
            self.input?(level)
        }
        speech.onFailure = { [weak self] message in
            guard let self, self.capture == token else { return }
            // A failed optional second capture must not cut off a valid reply.
            if self.phase == .speaking { self.endCapture(); return }
            if !self.transcript.isEmpty {
                self.caption?(L10n.pick("Не отправлено", "Not sent"), self.transcript)
            }
            self.fail(message)
        }
        do {
            try await speech.start(locale: locale)
            guard capture == token else { return }
            guard current else { destinationChanged(); return }
            if overReply && phase == .speaking { monitoringReply = true }
            else if phase == .starting { phase = .listening }
        } catch {
            guard capture == token else { return }
            if phase == .speaking { endCapture() } else { fail(error.localizedDescription) }
        }
    }

    private func heard(_ raw: String, final: Bool, settled: Bool = false) {
        guard !muted, [.listening, .finishing, .starting, .speaking].contains(phase) else { return }
        guard current else { destinationChanged(); return }
        settleWord?.cancel()
        settleWord = nil
        var text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if echo != nil {
            guard let user = echo?.userText(text, final: final, settled: settled) else {
                if echo?.tentative == true && !final {
                    let token = capture
                    settleWord = Task { [weak self] in
                        do { try await Task.sleep(for: .milliseconds(380)) } catch { return }
                        guard let self, self.capture == token else { return }
                        self.heard(raw, final: false, settled: true)
                    }
                    return
                }
                if phase == .speaking {
                    if final { renewReplyMonitor() }
                } else {
                    // Recognition may retract a partial as playback. Never
                    // let a pause timer send the old, retracted words.
                    transcript = ""
                    if phase != .finishing { pauseTimer?.cancel() }
                    if final { endCapture(); resume() }
                }
                return
            }
            text = user
            if phase == .speaking {
                // A recognizer can deliver the first partial while its start()
                // is still awaiting the first audio buffer.
                monitoringReply = true
                interruptedBySpeech = true
                finishReply(interrupted: true)
            }
        }
        let revised = !text.isEmpty && transcript != text
        if revised {
            if transcript.isEmpty { target = currentTarget }
            transcript = text
        }
        if final {
            finalize(send: phase == .finishing || automatic)
        } else if revised && phase != .finishing {
            pauseTimer?.cancel()
            let localStop = interruptedBySpeech && PlaybackTranscript.onlyStopsPlayback(text)
            guard automatic || localStop else { return }
            let token = capture
            pauseTimer = Task { [weak self, quietPeriod] in
                do { try await Task.sleep(for: quietPeriod) } catch { return }
                guard let self, self.capture == token else { return }
                if localStop { self.discard() } else { self.send(afterPause: true) }
            }
        }
    }

    func send() { send(afterPause: false) }

    private func send(afterPause: Bool) {
        guard !muted, !transcript.isEmpty else { return }
        if phase == .review { finalize(send: true); return }
        guard phase == .listening else { return }
        explicitSend = !afterPause
        phase = .finishing
        input?(0)
        pauseTimer?.cancel()
        let token = capture
        pauseTimer = Task { [weak self] in
            do { try await Task.sleep(for: .seconds(2)) } catch { return }
            guard let self, self.capture == token else { return }
            // An unconfirmed partial is visible for manual review, never retried.
            if self.transcript.isEmpty { self.endCapture(); self.resume() }
            else { self.finalize(send: false) }
        }
        speech.finish()
    }

    private func finalize(send: Bool) {
        let onlyStop = interruptedBySpeech && PlaybackTranscript.onlyStopsPlayback(transcript)
        let reviewNumber = interruptedBySpeech && !explicitSend && echo?.needsReview(transcript) == true
        endCapture()
        if onlyStop {
            transcript = ""
            resume()
            return
        }
        guard !transcript.isEmpty else {
            fail(L10n.pick("Не расслышал. Начните разговор ещё раз.", "I did not hear anything. Start the conversation again."))
            return
        }
        guard send && !reviewNumber else { phase = .review; return }
        guard let app, let destination, current else { destinationChanged(); return }
        let text = transcript, token = call
        let original = target
        target = nil
        transcript = ""
        phase = .waiting
        caption?(L10n.text("Вы"), text)
        let command = SpokenTaskCommand.parse(text)
        if command == .status {
            let status = (try? app.liveVoiceTaskStatus(destination.id))?["status"].text
            switch status {
            case "running": say(localized("Задача выполняется.", "Завдання виконується.", "The task is running."))
            case "idle": say(localized("Активных задач в этом чате нет.", "У цьому чаті немає активних завдань.", "No task is running in this chat."))
            case "response_received": say(localized("Ответ уже в чате.", "Відповідь уже в чаті.", "The reply is in the chat."))
            default: say(localized("Проверьте результат в чате.", "Перевірте результат у чаті.", "Check the result in the chat."))
            }
            return
        }
        guard original == currentTarget else {
            say(localized("Задача сменилась. Реплика не отправлена.", "Завдання змінилося. Репліку не надіслано.", "The task changed. Your message wasn't sent."))
            return
        }
        if command == .stop {
            guard case let .busy(run?) = original, let state = app.executions[destination.id] else {
                say(localized("Сейчас нечего останавливать.", "Зараз немає що зупиняти.", "There is no active task to stop."))
                return
            }
            operation = Task { [weak self, weak app] in
                guard let self, let app, self.call == token, self.current, state.activeRunID == run else {
                    if self?.call == token { self?.resume() }
                    return
                }
                self.replyTicket = nil
                do {
                    _ = try await app.requestStop(state, run: run)
                    guard self.call == token else { return }
                    self.say(self.localized("Запросил остановку задачи.", "Надіслано запит на зупинку завдання.", "Cancellation requested."))
                } catch {
                    guard self.call == token else { return }
                    self.say(self.localized("Проверьте остановку в чате.", "Перевірте зупинку в чаті.", "Check the cancellation in the chat."))
                }
            }
            return
        }
        if working {
            guard let state = app.executions[destination.id], !text.hasPrefix("/"),
                  state.updateTarget != nil,
                  (try? app.enqueueVoiceTaskUpdate(text, execution: state))?["status"].text == "queued" else {
                say(localized("Задача пока не принимает уточнения. Реплика не отправлена.",
                              "Завдання поки не приймає уточнень. Репліку не надіслано.",
                              "This task can't take a correction right now. Your message wasn't sent."))
                return
            }
            say(localized("Уточнение в очереди.", "Уточнення в черзі.", "Correction queued."))
            return
        }
        let ticket = UUID()
        replyTicket = ticket
        operation = Task { [weak self, weak app] in
            guard let self, let app, self.call == token, self.phase == .waiting else { return }
            do {
                if await app.automations.propose(text, in: app.conversations.first(where: { $0.id == destination.id }),
                                                app: app, surface: app.presentations.currentDestination, voice: true,
                                                authorized: { self.call == token && self.replyTicket == ticket && self.current }) {
                    guard self.call == token, self.replyTicket == ticket, self.current else { return }
                    self.replyTicket = nil
                    self.say(self.localized("Проверьте расписание в ПМ. Для запуска сохраните и включите его.",
                                            "Перевірте розклад у ПМ. Для запуску збережіть і ввімкніть його.",
                                            "Review the schedule in PM. Save and enable it to start."))
                    return
                }
                _ = try await app.sendExternalTaskMessage(text, id: destination.id, macVoice: true, authorized: { [weak self] in
                    guard let self else { return false }
                    return self.call == token && self.replyTicket == ticket && self.current
                }, finished: { [weak self] result in
                    guard let self, self.call == token, self.replyTicket == ticket else { return }
                    self.replyTicket = nil
                    if !self.transcript.isEmpty || self.phase == .speaking || self.phase == .finishing {
                        self.pendingReply = result
                        return
                    }
                    self.received(result)
                })
                // Short turns need no extra capture. Longer turns stay steerable.
                do { try await Task.sleep(for: .milliseconds(650)) } catch { return }
                guard self.call == token, self.replyTicket == ticket, self.phase == .waiting else { return }
                await self.listen()
            } catch {
                if self.call == token { self.fail(error.localizedDescription) }
            }
        }
    }

    private func localized(_ ru: String, _ uk: String, _ en: String) -> String {
        switch locale.language.languageCode?.identifier {
        case "ru": return ru
        case "uk": return uk
        default: return en
        }
    }

    private func received(_ result: JSONValue) {
        guard current else { destinationChanged(); return }
        let answer = result["answer"].text
        guard result["status"].text == "response_received", !answer.isEmpty else {
            fail(L10n.pick("Проверьте задачу в чате. Повторно ничего не отправлено.",
                           "Check the task in the chat. Nothing was resubmitted."))
            return
        }
        say(answer)
    }

    private func say(_ answer: String) {
        endCapture()
        caption?("Proto-Mind", answer)
        spokenReply = Self.speechText(answer)
        playback = UUID()
        phase = .speaking
        let token = playback
        do {
            try speaker.speak(spokenReply, locale: locale, identifier: identifier) { [weak self] in
                guard let self, self.playback == token, self.phase == .speaking else { return }
                self.finishReply(interrupted: false)
            }
            monitorReply()
        } catch { fail(error.localizedDescription) }
    }

    static func readingText(_ answer: String) -> String {
        let code = L10n.pick("Код в чате.", "See the code in the chat.")
        let clean = answer.replacingOccurrences(of: #"(?s)(\x60{3}|~~~).*?(?:\1|\z)"#, with: code, options: .regularExpression)
            .replacingOccurrences(of: #"!?\[([^\[\]\n]+)\]\([^\)\n]*\)"#, with: "$1", options: .regularExpression)
            .replacingOccurrences(of: #"https?://[^\s]+"#, with: "", options: .regularExpression)
            .replacingOccurrences(of: #"(?m)^[#>|\s-]+|[*_\x60|]"#, with: " ", options: .regularExpression)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if clean.isEmpty { return L10n.pick("Ответ в чате.", "See the reply in the chat.") }
        return clean
    }

    static func speechText(_ answer: String) -> String {
        let clean = readingText(answer)
        guard clean.count > 2000 else { return clean }
        let prefix = clean.prefix(2000)
        return String(prefix.prefix(upTo: prefix.lastIndex(where: \.isWhitespace) ?? prefix.endIndex))
            + L10n.pick("… Продолжение в чате.", "… Read the rest in the chat.")
    }

    func skip() {
        guard phase == .speaking else { return }
        settleWord?.cancel()
        settleWord = nil
        finishReply(interrupted: true)
    }

    private func finishReply(interrupted: Bool) {
        replyGate.endPlayback()
        clearPlayback()
        if interrupted { speaker.stop() }
        if !interrupted, pendingReply != nil { resume(); return }
        if monitoringReply && !muted {
            echo?.finished()
            monitoringReply = false
            phase = .listening
        } else {
            endCapture()
            resume()
        }
    }

    private func clearPlayback() {
        playback = UUID()
        monitorRenewedAt = nil
        spokenReply = ""
        playbackPulse?.cancel()
        playbackPulse = nil
        output?(0)
    }

    func discard() {
        guard phase == .review || phase == .listening else { return }
        endCapture()
        transcript = ""
        resume()
    }

    private func resume() {
        if let pendingReply {
            self.pendingReply = nil
            received(pendingReply)
            return
        }
        guard !muted else { phase = .paused; return }
        phase = .starting
        let token = call
        operation = Task { [weak self] in
            do { try await Task.sleep(for: .milliseconds(320)) } catch { return }
            guard let self, self.call == token, self.phase == .starting else { return }
            await self.listen()
        }
    }

    func setMuted(_ value: Bool) {
        muted = value
        if phase == .speaking {
            if value { endCapture() } else { monitorReply() }
        } else if value && [.listening, .finishing, .review, .starting].contains(phase) {
            endCapture()
            transcript = ""
            phase = .paused
        } else if !value && phase == .paused { resume() }
    }

    private func endCapture() {
        capture = UUID()
        replyGate.endPlayback()
        settleWord?.cancel()
        settleWord = nil
        monitoring?.cancel()
        monitoring = nil
        monitoringReply = false
        echo = nil
        interruptedBySpeech = false
        explicitSend = false
        pauseTimer?.cancel()
        pauseTimer = nil
        speech.cancel()
        input?(0)
    }

    func stop() {
        call = UUID()
        replyGate.reset()
        operation?.cancel()
        operation = nil
        target = nil
        replyTicket = nil
        pendingReply = nil
        destination = nil
        clearPlayback()
        endCapture()
        speaker.stop()
        transcript = ""
        muted = false
        phase = .idle
    }

    private func destinationChanged() {
        fail(L10n.pick("Чат или настройки модели изменились. Начните разговор заново.",
                       "The chat or model settings changed. Start the conversation again."))
    }
    private func fail(_ message: String) {
        stop()
        failure?(message)
    }
}
