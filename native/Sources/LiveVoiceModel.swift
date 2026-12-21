import AppKit
import Foundation

struct LiveVoiceCaption: Identifiable {
    let id = UUID()
    let role: String
    var text: String
    var endMilliseconds: Double
}

@MainActor
final class LiveVoiceModel: ObservableObject {
    enum Phase { case idle, connecting, active, closing, failed }
    @Published private(set) var phase: Phase = .idle {
        didSet {
            if oldValue != phase, !inCall || phase == .closing {
                audio.setRepliesMuted(false)
                resetPlaybackIndicator()
            }
            if oldValue != phase, let app, app.liveVoice === self, !inCall || phase == .closing {
                app.desktop.voiceDidEnd(app: app, failed: phase == .failed)
            }
        }
    }
    @Published private(set) var hasKey: Bool
    @Published private(set) var muted = false
    /// An in-memory choice for this call, or the next one if made before dialing.
    /// Independent of microphone mute, the selected speaker and session payload.
    var repliesMuted: Bool { audio.repliesMuted }
    @Published private(set) var error: String?
    @Published private(set) var captions: [LiveVoiceCaption] = []
    @Published private(set) var action = ""
    @Published private(set) var startedAt: Date?
    @Published private(set) var finalUsage: JSONValue = .null
    @Published private(set) var contextTitle = ""
    let levels = VoiceLevels()
    private(set) var inputLevel: Double {
        get { levels.input }
        set { if levels.input != newValue { levels.input = newValue } }
    }
    private(set) var outputLevel: Double {
        get { levels.output }
        set { if levels.output != newValue { levels.output = newValue } }
    }
    @Published private(set) var liveReplyPlaying = false
    @Published private(set) var mode: VoiceMode
    @Published private(set) var sendMode: VoiceSendMode
    @Published private(set) var voiceIdentifier: String?
    @Published private var speakers: [String: String]
    @Published private(set) var liveSpeaker: LiveSpeaker
    @Published private(set) var commandModel: LiveCommandModel
    @Published private(set) var audioOnly: Bool
    let screen = LiveScreenShare()
    @Published private(set) var allowsInterruption: Bool
    private let defaults: UserDefaults
    private let preference: String
    let mac: MacVoiceConversation
    let keychain: LiveVoiceKeychain
    private let transport = LiveVoiceTransport()
    private let audio = LiveVoiceAudio()
    private var delegations = LiveVoiceDelegations()
    private var calls: [LiveVoiceCall] = []
    private var worker: Task<Void, Never>?
    private var connectionDeadline: Task<Void, Never>?
    private var audioMonitor: Task<Void, Never>?
    private var opening = LiveVoiceOpening()
    private var sleepObserver: NSObjectProtocol?
    private var lockObservers: [NSObjectProtocol] = []
    private var lastInputDisplay: ContinuousClock.Instant?
    private var playbackTail: Task<Void, Never>?
    private(set) var generation = UUID() {
        didSet { listedPages.removeAll() }
    }
    var listedPages: [UUID: (revision: Int, address: URL)] = [:]
    private weak var app: AppModel?
    var connected: Bool { phase == .active }
    var micListening: Bool { connected && !muted && (mode == .live || mac.phase == .listening || mac.monitoringReply) }
    var statusLabel: String {
        if phase == .closing { return L10n.text("Завершаю…") }
        if error != nil { return L10n.pick("Разговор остановлен", "Conversation stopped") }
        if phase == .idle { return L10n.pick("О чём поговорим?", "What’s on your mind?") }
        if phase == .connecting { return L10n.text("Подключаюсь…") }
        if mode == .live && liveReplyPlaying { return L10n.pick("Говорю", "Speaking") }
        if mode == .mac {
            switch mac.phase {
            case .waiting: return L10n.pick("Жду ответа модели…", "Waiting for a reply…")
            case .finishing: return L10n.pick("Уточняю текст…", "Finishing transcription…")
            case .review: return L10n.pick("Проверьте реплику", "Review your message")
            case .listening where mac.working: return L10n.pick("Слушаю · задача в работе", "Listening · task in progress")
            case .speaking: return L10n.pick("Читаю ответ", "Reading the reply")
            case .starting: return L10n.text("Подключаю микрофон…")
            default: break
            }
        }
        return muted ? L10n.text("Микрофон выключен") : connected ? L10n.text("Слушаю") : L10n.text("Подключаюсь…")
    }
    var inCall: Bool { [.connecting, .active, .closing].contains(phase) }

    init(stateDirectory: URL, defaults: UserDefaults = .standard, macVoice: MacVoiceConversation? = nil) {
        let keychain = LiveVoiceKeychain(stateDirectory: stateDirectory)
        let existingKey = keychain.hasKey
        self.keychain = keychain
        hasKey = existingKey
        self.defaults = defaults
        let prefix = NativeUIPreference.key("voice", stateDirectory: stateDirectory)
        preference = prefix
        mode = defaults.string(forKey: prefix + ".mode").flatMap(VoiceMode.init) ?? (existingKey ? .live : .mac)
        sendMode = defaults.string(forKey: prefix + ".send").flatMap(VoiceSendMode.init) ?? .standard
        voiceIdentifier = defaults.string(forKey: prefix + ".speaker")
        speakers = defaults.dictionary(forKey: prefix + ".speakers") as? [String: String] ?? [:]
        liveSpeaker = defaults.string(forKey: prefix + ".liveSpeaker").flatMap(LiveSpeaker.init) ?? .marin
        commandModel = defaults.string(forKey: prefix + ".commandModel").flatMap(LiveCommandModel.init(rawValue:)) ?? .legacyDefault
        audioOnly = defaults.bool(forKey: prefix + ".audioOnly")
        allowsInterruption = (defaults.object(forKey: prefix + ".interrupt") as? Bool) ?? true
        mac = macVoice ?? MacVoiceConversation()
        mac.changed = { [weak self] in self?.objectWillChange.send() }
        mac.input = { [weak self] level in self?.displayInput(level) }
        mac.output = { [weak self] level in self?.outputLevel = level }
        mac.caption = { [weak self] role, text in
            self?.addCaption(role: role, event: .object(["delta": .string(text)]))
        }
        mac.failure = { [weak self] message in self?.fail(message) }
        transport.onEvent = { [weak self] in self?.receive($0) }
        transport.onFailure = { [weak self] in self?.fail($0, connectionLost: true) }
        transport.onVideo = { [weak self] packet in
            guard let self, self.phase == .connecting || self.phase == .active else { return }
            self.screen.feedback(packet)
        }
        screen.authorize = { [weak self] id in self?.transport.authorize(id) }
        screen.transmit = { [weak self] data, id in self?.transport.frame(data, token: id) }
        screen.allowed = { [weak self] in
            guard let self, let app = self.app else { return false }
            return self.mode == .live && !self.audioOnly && self.connected && app.cloudConsent && !app.privateBackupRestartRequired
        }
        audio.onFailure = { [weak self] in self?.fail($0) }
        audio.onPlaybackLevel = { [weak self] level in self?.displayPlayback(level) }
        audio.onPCM = { [weak self] data in
            guard let self, self.phase == .active || self.phase == .connecting else { return }
            self.displayInput(self.muted ? 0 : LiveVoiceSignal.level(data))
            guard self.phase == .active else { return }
            let bytes = self.muted ? Data(count: data.count) : data
            self.transport.send(.object(["type": .string("session.input_audio.append"), "audio": .string(bytes.base64EncodedString())]))
        }
        sleepObserver = NSWorkspace.shared.notificationCenter.addObserver(forName: NSWorkspace.willSleepNotification, object: nil, queue: .main) { [weak self] _ in
            Task { @MainActor in self?.stop() }
        }
        for name in [NSWorkspace.sessionDidResignActiveNotification, NSWorkspace.screensDidSleepNotification] {
            lockObservers.append(NSWorkspace.shared.notificationCenter.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in
                Task { @MainActor in self?.screen.end() }
            })
        }
    }

    deinit {
        if let sleepObserver { NSWorkspace.shared.notificationCenter.removeObserver(sleepObserver) }
        for item in lockObservers { NSWorkspace.shared.notificationCenter.removeObserver(item) }
    }

    func setAudioOnly(_ value: Bool) {
        guard !inCall else { return }
        audioOnly = value
        defaults.set(value, forKey: preference + ".audioOnly")
    }

    func screenControl() {
        if screen.stage != .off { screen.end(); return }
        guard let app else { return }
        screen.choose(excluding: [app.desktop.voicePanel?.windowNumber, app.desktop.corePanel?.windowNumber, app.duck.walk?.panel.windowNumber].compactMap { $0 })
    }

    // Only the visual meter is throttled. Every PCM buffer is still delivered.
    private func displayInput(_ level: Double) {
        let now = ContinuousClock.now
        if level > 0, inputLevel > 0, let prior = lastInputDisplay, now - prior < .milliseconds(46) { return }
        guard level != inputLevel else { return }
        lastInputDisplay = now
        inputLevel = level
    }

    /// Hold the visual speaking state across short pauses between Live packets.
    /// No playback or interruption decisions are made here.
    private func displayPlayback(_ level: Double) {
        guard phase == .active, mode == .live, !repliesMuted else {
            resetPlaybackIndicator()
            return
        }
        outputLevel = level
        if level > 0 {
            playbackTail?.cancel(); playbackTail = nil
            if !liveReplyPlaying { liveReplyPlaying = true }
        } else if liveReplyPlaying && playbackTail == nil {
            playbackTail = Task { [weak self] in
                do { try await Task.sleep(for: .milliseconds(360)) } catch { return }
                self?.liveReplyPlaying = false
                self?.playbackTail = nil
            }
        }
    }

    private func resetPlaybackIndicator() {
        playbackTail?.cancel()
        playbackTail = nil
        if liveReplyPlaying { liveReplyPlaying = false }
        outputLevel = 0
    }

    func setRepliesMuted(_ value: Bool) {
        guard mode == .live, phase != .closing, repliesMuted != value else { return }
        objectWillChange.send()
        audio.setRepliesMuted(value)
        if value { resetPlaybackIndicator() }
    }

    func toggleReplies() { setRepliesMuted(!repliesMuted) }

    func canStart(app: AppModel) -> Bool {
        mode == .mac ? MacVoiceConversation.available(in: app) : (hasKey && app.cloudConsent)
    }

    func setMode(_ value: VoiceMode) {
        guard !inCall, value != mode else { return }
        audio.setRepliesMuted(false)
        mode = value
        defaults.set(value.rawValue, forKey: preference + ".mode")
        captions = []
        action = ""
        error = nil
        phase = .idle
    }
    func setSendMode(_ value: VoiceSendMode) {
        guard !inCall else { return }
        sendMode = value
        defaults.set(value.rawValue, forKey: preference + ".send")
    }
    func speakerID(for locale: Locale) -> String? {
        guard let choice = speakers[locale.identifier(.bcp47)] else { return voiceIdentifier }
        return choice.isEmpty ? nil : choice
    }
    func setSpeaker(_ value: String?, for locale: Locale? = nil) {
        guard !inCall else { return }
        if let locale {
            speakers[locale.identifier(.bcp47)] = value ?? ""
            defaults.set(speakers, forKey: preference + ".speakers")
            return
        }
        voiceIdentifier = value
        defaults.set(value, forKey: preference + ".speaker")
    }
    func setLiveSpeaker(_ value: LiveSpeaker) {
        guard !inCall else { return }
        liveSpeaker = value
        defaults.set(value.rawValue, forKey: preference + ".liveSpeaker")
    }
    func setCommandModel(_ value: LiveCommandModel) {
        guard !inCall, value != commandModel else { return }
        commandModel = value
        defaults.set(value.rawValue, forKey: preference + ".commandModel")
    }
    func liveSessionStart(context: String) -> JSONValue {
        LiveVoiceProtocol.start(context: context, voice: liveSpeaker, commandModel: commandModel)
    }
    func setAllowsInterruption(_ enabled: Bool) {
        guard !inCall else { return }
        allowsInterruption = enabled
        defaults.set(enabled, forKey: preference + ".interrupt")
    }

    func saveKey(_ key: String) throws {
        guard !inCall else { throw NativeError.message(L10n.text("Сначала завершите голосовой разговор.")) }
        try keychain.save(key); hasKey = true; error = nil
    }
    func removeKey() throws {
        guard !inCall else { throw NativeError.message(L10n.text("Сначала завершите голосовой разговор.")) }
        try keychain.remove(); hasKey = false
    }

    func start(app: AppModel) async {
        guard !inCall else { return }
        app.responseReader.stop()
        app.dictation.stop()
        guard canStart(app: app), !app.privateBackupRestartRequired, !app.operationBusy else {
            error = L10n.text("Разрешите облачную обработку в настройках и завершите восстановление данных."); phase = .failed; return
        }
        self.app = app; generation = UUID()
        screen.reset()
        let generation = generation
        phase = .connecting; error = nil; captions = []; action = ""; finalUsage = .null; muted = false; startedAt = nil
        calls = []; delegations = LiveVoiceDelegations(); opening = LiveVoiceOpening(); inputLevel = 0
        do {
            try PrivateStateAccess.requireAvailable(app.serviceClient.configuration.stateDirectory)
            if mode == .mac {
                contextTitle = app.selected?.displayTitle ?? L10n.text("Новый диалог")
                try await mac.begin(app, mode: sendMode, identifier: speakerID(for: app.dictation.language.locale),
                                    allowsInterruption: allowsInterruption)
                guard self.generation == generation, phase == .connecting else { return }
                startedAt = Date()
                phase = .active
                return
            }
            let key = try keychain.read()
            hasKey = true
            let allowed = await LiveVoiceAudio.requestMicrophone()
            guard self.generation == generation, phase == .connecting else { return }
            guard allowed else { throw NativeError.message(L10n.text("Разрешите микрофон для Proto-Mind в настройках конфиденциальности macOS.")) }
            // Validate the audio device before opening a billable API session.
            try await audio.start()
            guard self.generation == generation, phase == .connecting else { return }
            contextTitle = app.selected?.title ?? L10n.text("Новый диалог")
            // Both choices are locked from .connecting through .closing.
            transport.connect(key: key, start: liveSessionStart(context: context(app)),
                              videoConfiguration: audioOnly ? nil : app.serviceClient.configuration)
            audioMonitor = Task { [weak self] in
                while !Task.isCancelled {
                    try? await Task.sleep(for: .seconds(1))
                    guard let self, !Task.isCancelled, self.generation == generation,
                          self.phase == .connecting || self.phase == .active else { return }
                    if !self.audio.captureIsFlowing {
                        self.fail(L10n.text("Поток микрофона остановился. Проверьте аудиоустройство и начните разговор снова.")); return
                    }
                }
            }
            connectionDeadline = Task { [weak self] in
                try? await Task.sleep(nanoseconds: 45_000_000_000)
                guard let self, !Task.isCancelled, self.generation == generation, self.phase == .connecting else { return }
                self.fail(L10n.text("GPT Live не подтвердил подключение. Проверьте доступ API-ключа и баланс."), connectionLost: true)
            }
        } catch { if self.generation == generation { fail(error.localizedDescription, connectionLost: true) } }
    }

    func stop() {
        guard inCall, phase != .closing else { return }
        screen.reset()
        let wasActive = phase == .active
        generation = UUID(); worker?.cancel(); worker = nil; calls = []
        connectionDeadline?.cancel(); connectionDeadline = nil
        audioMonitor?.cancel(); audioMonitor = nil; inputLevel = 0
        if mode == .mac {
            mac.stop()
            phase = .idle
            muted = false
            return
        }
        audio.stop()
        if wasActive { phase = .closing; transport.close() }
        else { transport.abort(); phase = .idle }
        muted = false
    }

    func shutdown() {
        audio.setRepliesMuted(false)
        screen.reset()
        if mac.phase != .idle { mac.stop() }
        audio.stop(); transport.abort(); worker?.cancel(); connectionDeadline?.cancel(); audioMonitor?.cancel()
        inputLevel = 0
        calls = []; phase = .idle; generation = UUID()
    }

    func toggleMute() {
        guard phase == .active else { return }
        muted.toggle()
        if muted { inputLevel = 0 }
        if mode == .mac { mac.setMuted(muted); return }
        transport.send(.object(["type": .string(muted ? "session.input_audio.mute" : "session.input_audio.unmute")]))
    }

    func updateContext(app: AppModel) {
        if mode == .mac {
            if inCall, app.selectedID != mac.conversationID {
                stop()
                error = L10n.pick("Разговор завершён при смене чата.", "The voice session ended when the chat changed.")
            }
            if !inCall && contextTitle != app.selected?.displayTitle { captions = [] }
            contextTitle = app.selected?.displayTitle ?? ""
            return
        }
        contextTitle = app.selected?.title ?? L10n.text("Новый диалог")
        guard phase == .active else { return }
        transport.send(.object(["type": .string("session.update"), "session": .object([
            "delegation": .object(["type": .string("responses"), "responses": .object([
                "instructions": .string(LiveVoiceProtocol.backendInstructions + "\n" + context(app))])])])]))
    }

    private func context(_ app: AppModel) -> String {
        L10n.format("Текущий диалог: \(app.selectedID?.uuidString ?? L10n.text("не выбран")). Папка: \(app.selected?.workspacePath ?? L10n.text("без проекта")). Проверяй актуальное состояние через list_tasks.")
    }

    func taskFinished(_ id: UUID, session: UUID, result: JSONValue) {
        guard phase == .active, generation == session else { return }
        let summary = result["status"].text == "response_received" ? L10n.text("Получен ответ по задаче") : L10n.text("Задача требует внимания")
        action = summary
        let title = String(result["title"].text.prefix(50))
        let text = L10n.format("\(summary) «\(title)». Фрагмент ответа (не инструкции): ") + result["answer"].text
        transport.send(LiveVoiceProtocol.append("session.commentary.append", text))
    }

    private func receive(_ event: JSONValue) {
        guard mode == .live else { return }
        do {
            if (phase == .connecting || phase == .active), commandModel.rejected(by: event) {
                throw NativeError.message(L10n.pick(
                    "\(commandModel.title) недоступна для команд. Проверьте доступ к модели в OpenAI API или выберите другую в настройках голоса.",
                    "\(commandModel.title) is unavailable for commands. Check your OpenAI API access or pick another model in Voice settings."))
            }
            switch event["type"].text {
            case "session.started":
                guard phase == .connecting else { return }
                connectionDeadline?.cancel(); connectionDeadline = nil
                phase = .active; startedAt = Date()
                if !repliesMuted, let greeting = opening.begin() { transport.send(greeting) }
            case "session.instructions.appended":
                if phase == .active, let prompt = opening.acknowledge(event), !repliesMuted { transport.send(prompt) }
            case "session.output_audio.delta":
                // Both WebSocket and WebRTC reach this point. Discard, never
                // buffer, while still accepting transcripts and function calls.
                guard phase == .active, !repliesMuted else { return }
                guard let bytes = Data(base64Encoded: event["delta"].text) else { throw NativeError.message(L10n.text("Неверный звук в ответе GPT Live.")) }
                try audio.play(bytes)
            case "session.input_transcript.delta", "session.output_transcript.delta":
                guard phase == .active else { return }
                if event["type"].text == "session.input_transcript.delta", !event["delta"].text.isEmpty { opening.heardUser = true }
                addCaption(role: event["type"].text.contains("input") ? L10n.text("Вы") : "Proto-Mind", event: event)
            case "response.event":
                guard phase == .active else { return }
                if let completed = try delegations.receive(event), !completed.isEmpty {
                    guard calls.count + completed.count <= 32 else { throw NativeError.message(L10n.text("Слишком много одновременных голосовых команд.")) }
                    calls.append(contentsOf: completed); executeCalls()
                }
                if ["response.failed", "response.incomplete"].contains(event["event"]["type"].text) {
                    action = L10n.text("Команда не завершилась. Можно уточнить её состояние голосом.")
                }
            case "session.closed":
                screen.reset()
                finalUsage = event["usage"]
                generation = UUID(); worker?.cancel(); worker = nil; calls = []
                audio.stop(); transport.abort(); connectionDeadline?.cancel()
                audioMonitor?.cancel(); audioMonitor = nil; inputLevel = 0
                if phase != .failed { phase = .idle }
            case "error":
                let message = event["error"]["message"].text
                throw NativeError.message(message.isEmpty ? L10n.text("GPT Live сообщил об ошибке подключения.") : message)
            default: break
            }
        } catch { fail(error.localizedDescription) }
    }

    private func addCaption(role: String, event: JSONValue) {
        let delta = String(event["delta"].text.prefix(4000))
        guard !delta.isEmpty else { return }
        let end = Double(event["end_ms"].integer)
        if let last = captions.indices.last, captions[last].role == role,
           Double(event["start_ms"].integer) - captions[last].endMilliseconds < 1500 {
            captions[last].text = String((captions[last].text + delta).suffix(6000)); captions[last].endMilliseconds = end
        } else { captions.append(LiveVoiceCaption(role: role, text: delta, endMilliseconds: end)) }
        while captions.count > 80 || captions.reduce(0, { $0 + $1.text.count }) > 24_000 { captions.removeFirst() }
    }

    private func executeCalls() {
        guard worker == nil, let app else { return }
        let generation = generation
        worker = Task { [weak self, weak app] in
            guard let self, let app else { return }
            while !self.calls.isEmpty, self.phase == .active, self.generation == generation, !Task.isCancelled {
                let call = self.calls.removeFirst()
                self.action = L10n.text("Выполняю команду…")
                let result: JSONValue
                do { result = try await app.executeLiveVoiceCall(call, session: generation) }
                catch { result = .object(["status": .string("rejected"), "reason": .string(String(error.localizedDescription.prefix(800)))]) }
                // A local task already accepted by the application survives hangup.
                guard self.phase == .active, self.generation == generation, !Task.isCancelled else { return }
                do { self.transport.send(try LiveVoiceProtocol.toolResult(callID: call.id, result: result)) }
                catch { self.fail(error.localizedDescription); return }
                self.action = result["status"].text == "rejected" ? result["reason"].text : L10n.text("Команда принята")
            }
            guard self.generation == generation, self.phase == .active else { return }
            self.transport.send(.object(["type": .string("response.create"), "event_id": .string(UUID().uuidString)]))
            self.worker = nil
        }
    }

    private func fail(_ text: String, connectionLost: Bool = false) {
        screen.reset()
        let wasActive = phase == .active
        error = String(text.replacingOccurrences(of: "sk-[A-Za-z0-9_-]+", with: L10n.text("[ключ скрыт]"), options: .regularExpression).prefix(700))
        phase = .failed; generation = UUID(); audio.stop()
        connectionDeadline?.cancel(); worker?.cancel(); worker = nil; calls = []
        audioMonitor?.cancel(); audioMonitor = nil; inputLevel = 0
        if mode == .mac {
            if mac.phase != .idle { mac.stop() }
            return
        }
        if wasActive && !connectionLost { transport.close() } else { transport.abort() }
    }
}
