import AVFoundation
import Foundation

/// The public samples are links from the GPT Live launch and training pages.
/// No API key, cookies, recording or workspace data accompany these requests.
enum PublicVoiceSamples {
    static func load(from root: URL) -> [String: URL] {
        let file = root.appendingPathComponent("proto_mind/voice_samples.json")
        guard let data = try? Data(contentsOf: file),
              let items = try? JSONDecoder().decode([String: URL].self, from: data) else { return [:] }
        return items.filter { name, url in
            guard LiveSpeaker(rawValue: name) != nil, url.scheme == "https",
                  url.user == nil, url.password == nil, url.port == nil, url.query == nil, url.fragment == nil else { return false }
            switch url.host {
            case "assets.ctfassets.net":
                return url.path.hasPrefix("/kftzwdyauwt9/") && url.lastPathComponent.contains("-" + name + "-") && url.pathExtension == "wav"
            case "developers.openai.com":
                return url.path == "/audio/training/gpt-live/customization/\(name)-preview.mp3"
            default: return false
            }
        }
    }
}

/// A one-phrase Live request, isolated from the conversation transport. The
/// server receives clocked digital silence, never a hardware audio input.
struct VoiceSampleRequest {
    let voice: LiveSpeaker
    let language: String
    var key: String { voice.rawValue + "/" + language }

    init(_ voice: LiveSpeaker, locale: Locale) {
        self.voice = voice
        let code = locale.language.languageCode?.identifier
        language = code == "uk" ? "uk" : code == "ru" ? "ru" : "en"
    }

    var start: JSONValue {
        let greeting: String
        switch language {
        case "uk": greeting = "Привіт! Я на зв’язку. З чого почнемо?"
        case "ru": greeting = "Привет! Я на связи. С чего начнём?"
        default: greeting = "Hi, I'm here. Where should we start?"
        }
        let prompt = "Begin speaking immediately. Read this once, exactly as written, without an introduction. Then stay silent. <say>\(greeting)</say>"
        return .object(["type": .string("session.start"), "event_id": .string(UUID().uuidString),
            "session": .object([
                "model": .string(LiveVoiceProtocol.model), "store": .bool(false),
                "input": .array([.object(["type": .string("message"), "role": .string("developer"),
                    "content": .array([.object(["type": .string("input_text"), "text": .string(prompt)])])])]),
                "audio": .object(["format": .object(["type": .string("audio/pcm"), "rate": .number(24_000)]),
                                  "output": .object(["voice": .string(voice.rawValue)])])
            ])])
    }

    static let silence: JSONValue = .object(["type": .string("session.input_audio.append"),
                                             "audio": .string(Data(count: 2400).base64EncodedString())])
}

/// Mono signed 16-bit PCM at 24 kHz. Keep a maximum of five seconds in RAM.
struct VoiceSampleBuffer {
    private var pcm = Data()
    private var lastSound = 0
    private(set) var audible = false
    private(set) var full = false

    mutating func push(_ bytes: Data) throws {
        guard !bytes.isEmpty, bytes.count % 2 == 0 else { throw NativeError.message("PCM") }
        let active = LiveVoiceSignal.level(bytes) > 0.1
        guard audible || active else { return }
        audible = true
        pcm.append(bytes.prefix(max(0, 240_000 - pcm.count)))
        if active { lastSound = pcm.count }
        full = pcm.count >= 240_000 || pcm.count - lastSound >= 26_400
    }

    func wave() -> Data? {
        guard audible, lastSound >= 4800 else { return nil }
        var data = Data()
        func field<T: FixedWidthInteger>(_ value: T) {
            withUnsafeBytes(of: value.littleEndian) { data.append(contentsOf: $0) }
        }
        data.append(contentsOf: "RIFF".utf8)
        field(UInt32(pcm.count + 36))
        data.append(contentsOf: "WAVEfmt ".utf8)
        field(UInt32(16)); field(UInt16(1)); field(UInt16(1))
        field(UInt32(24_000)); field(UInt32(48_000)); field(UInt16(2)); field(UInt16(16))
        data.append(contentsOf: "data".utf8)
        field(UInt32(pcm.count))
        data.append(pcm)
        return data
    }
}

@MainActor
final class LiveVoicePreview: ObservableObject {
    @Published private(set) var current: String?
    @Published private(set) var loading = false
    @Published private(set) var issue: String?
    private var catalog: [String: URL]?
    private var clips: [String: Data] = [:]
    private var player: AVAudioPlayer?
    private var operation: Task<Void, Never>?
    private var token = UUID()
    private var transport: LiveVoiceTransport?
    private var fragment = VoiceSampleBuffer()
    private var ready = false
    private var lastPacket: ContinuousClock.Instant?

    enum Source { case sample, replay, api }

    func source(for request: VoiceSampleRequest, app: AppModel) -> Source {
        if catalog == nil { catalog = PublicVoiceSamples.load(from: app.serviceClient.configuration.codeRoot) }
        if clips[request.key] != nil { return .replay }
        return catalog?[request.voice.rawValue] == nil ? .api : .sample
    }

    /// A public sample failure must never fall through into a billable call.
    func play(_ request: VoiceSampleRequest, app: AppModel, confirmed: Bool = false) {
        let same = current == request.voice.rawValue
        app.responseReader.stop()
        stop()
        guard !same, !app.liveVoice.inCall, !app.dictation.active, !app.showMe.capturingAudio else { return }
        let source = source(for: request, app: app)
        if source == .api {
            guard confirmed else { return }
            guard app.cloudConsent, app.liveVoice.hasKey else {
                issue = L10n.pick("Для примера через API добавьте ключ и разрешите обработку в OpenAI.",
                                  "For an API preview, add your key and allow OpenAI processing.")
                return
            }
        }
        let id = token
        current = request.voice.rawValue
        loading = true
        if let clip = clips[request.key] { playData(clip); return }
        if let url = catalog?[request.voice.rawValue] {
            operation = Task { [weak self] in
                let config = URLSessionConfiguration.ephemeral
                config.httpCookieStorage = nil; config.urlCache = nil; config.urlCredentialStorage = nil
                config.timeoutIntervalForResource = 12
                let client = URLSession(configuration: config)
                defer { client.invalidateAndCancel() }
                do {
                    let (data, response) = try await client.data(from: url)
                    guard !Task.isCancelled, let self, self.token == id else { return }
                    guard (response as? HTTPURLResponse)?.statusCode == 200, response.url == url,
                          data.count < 1_000_000, response.mimeType?.hasPrefix("audio/") == true else {
                        self.failed()
                        return
                    }
                    self.playData(data)
                } catch { if self?.token == id { self?.failed() } }
            }
            return
        }
        guard let key = try? app.liveVoice.keychain.read(), !key.isEmpty else { failed(); return }
        let wire = LiveVoiceTransport()
        transport = wire
        wire.onFailure = { [weak self] _ in if self?.token == id { self?.failed() } }
        wire.onEvent = { [weak self] event in
            guard let self, self.token == id else { return }
            switch event["type"].text {
            case "session.started": self.ready = true
            case "session.output_audio.delta":
                guard self.ready, let bytes = Data(base64Encoded: event["delta"].text) else { self.failed(); return }
                do { try self.fragment.push(bytes) } catch { self.failed(); return }
                self.lastPacket = .now
                if self.fragment.full { self.finishSample(request) }
            case "session.closed": self.finishSample(request)
            case "error": self.failed()
            default: break
            }
        }
        wire.connect(key: key, start: request.start)
        operation = Task { [weak self, weak app] in
            let limit = ContinuousClock.now.advanced(by: .seconds(10))
            while !Task.isCancelled {
                do { try await Task.sleep(for: .milliseconds(50)) } catch { return }
                guard let self, self.token == id else { return }
                guard let app, app.cloudConsent, !app.liveVoice.inCall, !app.dictation.active, !app.showMe.capturingAudio else {
                    self.stop()
                    return
                }
                if .now >= limit || (self.fragment.audible && self.lastPacket.map { $0.duration(to: .now) > .milliseconds(850) } == true) {
                    self.finishSample(request)
                    return
                }
                if self.ready { wire.send(VoiceSampleRequest.silence) }
            }
        }
    }

    private func endRequest() {
        operation?.cancel(); operation = nil
        if let wire = transport {
            transport = nil
            wire.onEvent = { [weak wire] event in
                if event["type"].text == "session.closed" { wire?.abort() }
            }
            wire.onFailure = nil
            if ready {
                wire.close()
                Task {
                    try? await Task.sleep(for: .seconds(1))
                    wire.abort()
                }
            } else { wire.abort() }
        }
        fragment = VoiceSampleBuffer()
        lastPacket = nil
        ready = false
    }

    private func finishSample(_ request: VoiceSampleRequest) {
        guard let wave = fragment.wave() else { failed(); return }
        clips[request.key] = wave
        playData(wave)
    }

    private func playData(_ data: Data) {
        endRequest()
        guard let audio = try? AVAudioPlayer(data: data), (0.1...15).contains(audio.duration), audio.play() else {
            failed()
            return
        }
        player = audio
        loading = false
        let id = token
        operation = Task { [weak self] in
            while audio.isPlaying {
                do { try await Task.sleep(for: .milliseconds(90)) } catch { return }
            }
            if self?.token == id { self?.stop() }
        }
    }

    private func failed() {
        stop()
        issue = L10n.pick("Пример не воспроизведён. Автоматического повтора не было.",
                          "Could not play the sample. No automatic retry was made.")
    }

    func stop() {
        token = UUID()
        endRequest()
        player?.stop(); player = nil
        issue = nil
        loading = false
        current = nil
    }
}
