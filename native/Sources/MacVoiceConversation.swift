import AVFoundation
import Foundation

enum VoiceMode: String, CaseIterable {
    case mac, live
    var title: String { self == .mac ? L10n.pick("Голос Mac", "Mac voice") : "GPT Live 1" }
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

/// Capture, submit one normal text turn, speak its answer, then listen again.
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
            connection = chat.apiConnectionID
            fullAccess = app.hasAgentAccessSelection(chat)
            apiTools = chat.apiWorkspaceToolsEnabled
            apiGeneration = chat.apiWorkspaceGeneration
        }
        static func local(_ provider: String) -> Bool { provider == "ollama" || provider == "mock" }
    }

    private let speech: DictationRecognizing
    private let speaker: MacVoiceSpeaking
    private let quietPeriod: Duration
    private weak var app: AppModel?
    private var destination: Destination?
    private var locale = Locale.current
    private var identifier: String?
    private var call = UUID()
    private var capture = UUID()
    private var pauseTimer: Task<Void, Never>?
    private var operation: Task<Void, Never>?
    private var muted = false
    private(set) var phase: Phase = .idle { didSet { changed?() } }
    private(set) var transcript = "" { didSet { changed?() } }
    private(set) var automatic = false
    var changed: (() -> Void)?
    var input: ((Double) -> Void)?
    var caption: ((String, String) -> Void)?
    var failure: ((String) -> Void)?
    var conversationID: UUID? { destination?.id }

    init(speech: DictationRecognizing? = nil, speaker: MacVoiceSpeaking? = nil, quietPeriod: Duration = .milliseconds(1800)) {
        self.speech = speech ?? DictationSpeech()
        self.speaker = speaker ?? MacSpeechOutput()
        self.quietPeriod = quietPeriod
    }

    static func available(in app: AppModel) -> Bool { Destination(app) != nil }

    func begin(_ app: AppModel, mode: VoiceSendMode, identifier: String?) async throws {
        guard let target = Destination(app), !app.operationBusy, !app.privateBackupRestartRequired,
              !app.historyPersistence.blocksSubmission, !app.store.writeBlocked else {
            throw NativeError.message(L10n.pick("Сейчас в этот чат нельзя отправить сообщение.", "This chat cannot receive a message right now."))
        }
        guard !app.isRunning(target.id) else { throw Self.busy }
        stop()
        self.app = app
        destination = target
        locale = app.dictation.language.locale
        self.identifier = identifier
        automatic = mode.sendsAfterPause(fullAccess: target.fullAccess, api: target.provider == "api")
        await listen()
    }

    private static var busy: NativeError {
        .message(L10n.pick("В этом чате уже идёт задача. Дождитесь ответа или выберите другой чат.",
                           "This chat is busy. Wait for the reply or choose another chat."))
    }

    private var current: Bool {
        guard let app, let destination else { return false }
        return !app.privateBackupRestartRequired && !app.operationBusy && destination == Destination(app)
    }

    private func listen() async {
        guard destination != nil else { return }
        guard !muted else { phase = .paused; return }
        guard current else { destinationChanged(); return }
        phase = .starting
        let token = UUID()
        capture = token
        speech.onText = { [weak self] text, final in
            guard let self, self.capture == token else { return }
            self.heard(text, final: final)
        }
        speech.onLevel = { [weak self] level in
            guard let self, self.capture == token, self.phase == .listening else { return }
            self.input?(level)
        }
        speech.onFailure = { [weak self] message in
            guard let self, self.capture == token else { return }
            if !self.transcript.isEmpty {
                self.caption?(L10n.pick("Не отправлено", "Not sent"), self.transcript)
            }
            self.fail(message)
        }
        do {
            try await speech.start(locale: locale)
            guard capture == token, phase == .starting else { return }
            guard current else { destinationChanged(); return }
            phase = .listening
        } catch { if capture == token { fail(error.localizedDescription) } }
    }

    private func heard(_ raw: String, final: Bool) {
        guard [.listening, .finishing, .starting].contains(phase) else { return }
        guard current else { destinationChanged(); return }
        let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        let revised = !text.isEmpty && transcript != text
        if revised { transcript = text }
        if final {
            finalize(send: phase == .finishing || automatic)
        } else if automatic && revised && phase != .finishing {
            pauseTimer?.cancel()
            let token = capture
            pauseTimer = Task { [weak self, quietPeriod] in
                do { try await Task.sleep(for: quietPeriod) } catch { return }
                guard let self, self.capture == token else { return }
                self.send()
            }
        }
    }

    func send() {
        guard !muted, !transcript.isEmpty else { return }
        if phase == .review { finalize(send: true); return }
        guard phase == .listening else { return }
        phase = .finishing
        input?(0)
        pauseTimer?.cancel()
        let token = capture
        pauseTimer = Task { [weak self] in
            do { try await Task.sleep(for: .seconds(2)) } catch { return }
            guard let self, self.capture == token else { return }
            // An unconfirmed partial is visible for manual review, never retried.
            self.finalize(send: false)
        }
        speech.finish()
    }

    private func finalize(send: Bool) {
        endCapture()
        guard !transcript.isEmpty else {
            fail(L10n.pick("Не расслышал. Начните разговор ещё раз.", "I did not hear anything. Start the conversation again."))
            return
        }
        guard send else { phase = .review; return }
        guard let app, let destination, current else { destinationChanged(); return }
        guard !app.isRunning(destination.id) else { fail(Self.busy.localizedDescription); return }
        let text = transcript, token = call
        transcript = ""
        phase = .waiting
        caption?(L10n.text("Вы"), text)
        operation = Task { [weak self, weak app] in
            guard let self, let app, self.call == token, self.phase == .waiting else { return }
            do {
                _ = try await app.sendExternalTaskMessage(text, id: destination.id, macVoice: true, authorized: { [weak self] in
                    guard let self else { return false }
                    return self.call == token && self.phase == .waiting && self.current
                }, finished: { [weak self] result in
                    guard let self, self.call == token, self.phase == .waiting else { return }
                    self.received(result)
                })
            } catch {
                if self.call == token { self.fail(error.localizedDescription) }
            }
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
        caption?("Proto-Mind", answer)
        phase = .speaking
        let token = call
        do {
            try speaker.speak(Self.speechText(answer), locale: locale, identifier: identifier) { [weak self] in
                guard let self, self.call == token, self.phase == .speaking else { return }
                self.resume()
            }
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
        speaker.stop()
        resume()
    }

    func discard() {
        guard phase == .review || phase == .listening else { return }
        endCapture()
        transcript = ""
        resume()
    }

    private func resume() {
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
        if value && [.listening, .finishing, .review, .starting].contains(phase) {
            endCapture()
            transcript = ""
            phase = .paused
        } else if !value && phase == .paused { resume() }
    }

    private func endCapture() {
        capture = UUID()
        pauseTimer?.cancel()
        pauseTimer = nil
        speech.cancel()
        input?(0)
    }

    func stop() {
        call = UUID()
        operation?.cancel()
        operation = nil
        destination = nil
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
