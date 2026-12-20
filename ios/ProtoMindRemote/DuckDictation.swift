import Foundation
import AVFoundation
import Speech

/// Deliberate local voice notes only. Permissions are requested on microphone
/// tap. No fallback to server recognition or sending a draft automatically.
@MainActor
final class DuckDictation: ObservableObject {
    @Published private(set) var listening = false
    @Published private(set) var preparing = false
    @Published private(set) var finishing = false
    @Published private(set) var warning: String?
    private let engine = AVAudioEngine()
    private var speech: SFSpeechRecognizer?
    private var request: SFSpeechAudioBufferRecognitionRequest?
    private var task: SFSpeechRecognitionTask?
    private var guardTimer: Task<Void, Never>?
    private var interruption: NSObjectProtocol?
    private var token = UUID()
    private var tapped = false
    private var previousSession: (AVAudioSession.Category, AVAudioSession.Mode, AVAudioSession.CategoryOptions)?
    private(set) var level: Double = 0
    private var lastLevel: TimeInterval = 0

    var active: Bool { preparing || listening || finishing }
    init() {
        interruption = NotificationCenter.default.addObserver(forName: AVAudioSession.interruptionNotification,
            object: nil, queue: .main) { [weak self] _ in
            Task { @MainActor in self?.stop() }
        }
    }
    deinit { if let interruption { NotificationCenter.default.removeObserver(interruption) } }

    func stop() {
        token = UUID()
        guardTimer?.cancel(); guardTimer = nil
        if tapped { engine.inputNode.removeTap(onBus: 0); tapped = false }
        if engine.isRunning { engine.stop() }
        request?.endAudio(); task?.cancel()
        task = nil; request = nil; speech = nil
        if let previousSession {
            let session = AVAudioSession.sharedInstance()
            try? session.setActive(false, options: .notifyOthersOnDeactivation)
            try? session.setCategory(previousSession.0, mode: previousSession.1, options: previousSession.2)
            self.previousSession = nil
        }
        level = 0; listening = false; preparing = false; finishing = false
    }

    func finish() {
        guard listening else { stop(); return }
        if tapped { engine.inputNode.removeTap(onBus: 0); tapped = false }
        if engine.isRunning { engine.stop() }
        listening = false; finishing = true; level = 0
        request?.endAudio()
        let generation = token
        guardTimer?.cancel()
        guardTimer = Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(1600))
            if !Task.isCancelled && self?.token == generation { self?.stop() }
        }
    }

    private nonisolated static func receive(_ request: SFSpeechAudioBufferRecognitionRequest,
                                            _ meter: @escaping @Sendable (Double) -> Void) -> AVAudioNodeTapBlock {
        { buffer, _ in
            request.append(buffer)
            guard let pcm = buffer.floatChannelData?[0] else { return }
            var peak: Float = 0
            for i in stride(from: 0, to: Int(buffer.frameLength), by: 12) { peak = max(peak, abs(pcm[i])) }
            meter(min(1, Double(peak)*3))
        }
    }

    func start(russian: Bool, changed: @escaping @MainActor (String) -> Void) async {
        guard !active else { return }
        warning = nil
        let generation = UUID()
        token = generation; preparing = true
        defer { if token == generation { preparing = false } }
        let locale = Locale(identifier: russian ? "ru-RU" : "en-US")
        guard let recognizer = SFSpeechRecognizer(locale: locale), recognizer.supportsOnDeviceRecognition else {
            warning = R("На устройстве нет локального распознавания для этого языка. Используйте клавиатуру и её диктовку.",
                        "Local recognition for this language is unavailable. Type or use keyboard dictation.")
            return
        }
        let allowed = await AVAudioApplication.requestRecordPermission()
        guard token == generation else { return }
        guard allowed else {
            warning = R("Разрешите микрофон для PM Remote в настройках устройства.", "Allow the microphone for PM Remote in device settings.")
            return
        }
        let permission: SFSpeechRecognizerAuthorizationStatus = await withCheckedContinuation { resume in
            SFSpeechRecognizer.requestAuthorization { result in resume.resume(returning: result) }
        }
        guard token == generation else { return }
        guard permission == .authorized, recognizer.isAvailable else {
            warning = R("Локальная диктовка недоступна. Проверьте разрешение на распознавание речи или используйте клавиатуру.",
                        "Check Speech Recognition permission or use the keyboard.")
            return
        }
        do {
            let session = AVAudioSession.sharedInstance()
            previousSession = (session.category, session.mode, session.categoryOptions)
            try session.setCategory(.record, mode: .measurement)
            try session.setActive(true)
            let node = engine.inputNode
            let format = node.outputFormat(forBus: 0)
            guard format.channelCount > 0, format.sampleRate > 0 else { throw MobileClientError.disconnected }
            let input = SFSpeechAudioBufferRecognitionRequest()
            input.shouldReportPartialResults = true
            input.requiresOnDeviceRecognition = true
            request = input; speech = recognizer
            task = recognizer.recognitionTask(with: input) { [weak self] result, error in
                let text = result?.bestTranscription.formattedString
                let final = result?.isFinal == true
                let failed = error != nil
                Task { @MainActor in
                    guard let self, self.token == generation else { return }
                    if let text, !text.isEmpty { changed(text) }
                    if final || failed {
                        self.stop()
                        if failed && text == nil {
                            self.warning = R("Не удалось разобрать фразу. Черновик остался у вас.",
                                             "Could not transcribe the phrase. Your draft has not been sent.")
                        }
                    }
                }
            }
            node.installTap(onBus: 0, bufferSize: 2048, format: format, block: Self.receive(input) { [weak self] value in
                Task { @MainActor in
                    guard let self, self.token == generation else { return }
                    let stamp = ProcessInfo.processInfo.systemUptime
                    if stamp - self.lastLevel > 0.038 { self.level = value; self.lastLevel = stamp }
                }
            })
            tapped = true
            engine.prepare(); try engine.start()
            listening = true
            guardTimer = Task { [weak self] in
                try? await Task.sleep(for: .seconds(50))
                if !Task.isCancelled && self?.token == generation { self?.finish() }
            }
        } catch {
            stop()
            warning = R("Микрофон недоступен. Введите сообщение.", "Microphone unavailable. Type your message.")
        }
    }
}
