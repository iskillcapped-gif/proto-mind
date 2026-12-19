import Foundation
import Darwin

/// Only the app performs this exchange. The media process receives the answer
/// SDP but not the API credential, HTTP headers or keychain access.
enum LiveSDP {
    static let endpoint = URL(string: "https://api.openai.com/v1/live/sessions")!

    static func request(key: String, start: JSONValue, offer: String) throws -> URLRequest {
        // SDP uses CRLF, a single Swift grapheme. Match whole media lines.
        let lines = offer.split(whereSeparator: \.isNewline)
        guard !key.isEmpty, key.utf8.allSatisfy({ (33...126).contains($0) }), offer.utf8.count <= 65_536,
              lines.first == "v=0", lines.contains(where: { $0.hasPrefix("m=audio ") }),
              lines.contains(where: { $0.hasPrefix("m=video ") }), offer.contains("H264/90000"),
              lines.contains(where: { $0.hasPrefix("m=application ") }),
              case var .object(session) = start["session"],
              session["model"] == .string(LiveVoiceProtocol.model), session["store"] == .bool(false),
              case var .object(audio)? = session["audio"] else { throw URLError(.badURL) }
        audio["format"] = nil
        session["audio"] = .object(audio)
        let body = JSONValue.object(["session": .object(session),
                                     "transport": .object(["type": .string("webrtc"), "sdp": .string(offer)])])
        var request = URLRequest(url: endpoint, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 25)
        request.httpMethod = "POST"
        request.setValue("Bearer " + key, forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder().encode(body)
        return request
    }

    static func answer(_ data: Data, status: Int) throws -> (id: String, sdp: String) {
        guard data.count <= 256_000, status == 201 else { throw URLError(.badServerResponse) }
        let result = try JSONDecoder().decode(JSONValue.self, from: data)
        let id = result["session"]["id"].text, answer = result["transport"]["sdp"].text
        let lines = answer.split(whereSeparator: \.isNewline)
        guard !id.isEmpty, result["transport"]["type"].text == "webrtc", lines.first == "v=0",
              lines.contains(where: { $0.hasPrefix("m=audio ") }),
              lines.contains(where: { $0.hasPrefix("m=application ") }) else {
            throw URLError(.cannotParseResponse)
        }
        return (id, answer)
    }
}

private final class LiveNoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

/// The queue bounds microphone latency. A pending image is discarded on
/// revocation, even if it was waiting for the previous pipe write.
private final class LiveMediaWriter: @unchecked Sendable {
    private let queue = DispatchQueue(label: "pm.live.rtc.send", qos: .userInitiated)
    private let lock = NSLock()
    private var active = true
    private var screen: UUID?
    private var audioEpoch = 0
    private let handle: FileHandle
    init(_ handle: FileHandle) {
        self.handle = handle
        _ = fcntl(handle.fileDescriptor, F_SETNOSIGPIPE, 1)
    }
    func allow(_ token: UUID?) {
        lock.withLock { screen = token }
    }
    func dropAudio() {
        lock.withLock { audioEpoch &+= 1 }
    }
    func send(_ data: Data, image: UUID?, audio: Bool, done: @escaping @Sendable (Bool) -> Void) {
        let epoch = lock.withLock { audioEpoch }
        queue.async { [self] in
            guard lock.withLock({ active && (!audio || epoch == audioEpoch) && (image == nil || screen == image) }) else {
                return done(true)
            }
            do { try handle.write(contentsOf: data); done(true) }
            catch { done(false) }
        }
    }
    func stop() {
        lock.withLock { active = false; screen = nil }
        queue.async { [self] in try? handle.close() }
    }
}

@MainActor
final class LiveVoiceRTC {
    var onEvent: ((JSONValue) -> Void)?
    var onVideo: ((JSONValue) -> Void)?
    var onFailure: ((String) -> Void)?
    typealias Exchange = (URLRequest) async throws -> (Data, Int)
    private let exchange: Exchange
    private var process: Process?
    private var sink: LiveMediaWriter?
    private var handshake: Task<Void, Never>?
    private var setup: (String, JSONValue)?
    private var expected: String?
    private var pending = 0
    private var imagePending = false
    private var running = false
    private var token: UUID?
    private var done = false

    init(exchange: Exchange? = nil) {
        self.exchange = exchange ?? { request in
            let config = URLSessionConfiguration.ephemeral
            config.urlCache = nil
            config.httpCookieStorage = nil
            config.urlCredentialStorage = nil
            config.timeoutIntervalForResource = 30
            let session = URLSession(configuration: config, delegate: LiveNoRedirect(), delegateQueue: nil)
            defer { session.invalidateAndCancel() }
            let (data, response) = try await session.data(for: request)
            return (data, (response as? HTTPURLResponse)?.statusCode ?? 0)
        }
    }

    func open(key: String, start: JSONValue, configuration: LaunchConfiguration) {
        guard process == nil, !done else { return }
        let peer = Process(), input = Pipe(), output = Pipe()
        peer.executableURL = configuration.python
        peer.arguments = ["-I", "-B", "-u", configuration.codeRoot.appendingPathComponent("proto_mind/live_rtc.py").path]
        peer.currentDirectoryURL = configuration.codeRoot
        peer.environment = ["PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8"]
        peer.standardInput = input
        peer.standardOutput = output
        peer.standardError = FileHandle.nullDevice
        setup = (key, start)
        do {
            try peer.run()
            process = peer
            sink = LiveMediaWriter(input.fileHandleForWriting)
        } catch { failed(); return }
        let handle = output.fileHandleForReading
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            var buffer = Data()
            defer {
                try? handle.close()
                DispatchQueue.main.async { [weak self] in self?.failed() }
            }
            do {
                // FileHandle.read(upToCount:) can wait for a full 64 KB or EOF on
                // Darwin. The peer sends one short offer then waits for our answer.
                var bytes = [UInt8](repeating: 0, count: 65_536)
                while true {
                    let size = bytes.withUnsafeMutableBytes {
                        Darwin.read(handle.fileDescriptor, $0.baseAddress, $0.count)
                    }
                    if size < 0 && errno == EINTR { continue }
                    guard size > 0 else { return }
                    buffer.append(bytes, count: size)
                    while let index = buffer.firstIndex(of: 10) {
                        guard index - buffer.startIndex < 2_300_000 else { return }
                        let packet = try JSONDecoder().decode(JSONValue.self, from: buffer[..<index])
                        buffer.removeSubrange(...index)
                        DispatchQueue.main.async { [weak self] in self?.receive(packet) }
                    }
                    if buffer.count > 2_300_000 { return }
                }
            } catch { return }
        }
    }

    private func receive(_ message: JSONValue) {
        guard !done else { return }
        switch message["op"].text {
        case "offer":
            guard let (key, start) = setup else { failed(); return }
            setup = nil
            let offer = message["sdp"].text
            handshake = Task { [weak self, exchange] in
                var status = 0
                do {
                    let request = try LiveSDP.request(key: key, start: start, offer: offer)
                    let result = try await exchange(request)
                    status = result.1
                    let answer = try LiveSDP.answer(result.0, status: status)
                    guard let self, !self.done, !Task.isCancelled else { return }
                    self.expected = answer.id
                    self.write(["op": .string("answer"), "sdp": .string(answer.sdp)])
                } catch {
                    guard !Task.isCancelled else { return }
                    self?.failed(status: status)
                }
            }
        case "video", "sharing", "unavailable": onVideo?(message)
        case "audio":
            guard running else { return }
            onEvent?(.object(["type": .string("session.output_audio.delta"), "delta": message["data"]]))
        case "event":
            let event = message["event"]
            if event["type"].text == "session.started" {
                guard !running, let expected, expected == event["session"]["id"].text else { failed(); return }
                running = true
            }
            if event["type"].text == "session.closed" { running = false }
            onEvent?(event)
        default: failed()
        }
    }

    func send(_ event: JSONValue) {
        guard !done, running else { return }
        switch event["type"].text {
        case "session.input_audio.append":
            write(["op": .string("mic"), "data": event["audio"]], audio: true)
        case "session.input_audio.mute", "session.input_audio.unmute":
            sink?.dropAudio()
            write(["op": .string("mute"), "value": .bool(event["type"].text.hasSuffix(".mute"))])
        case "session.start": break
        default:
            if event["type"].text == "session.close" {
                sink?.dropAudio()
                sink?.allow(nil)
                running = false
            }
            write(["op": .string("signal"), "event": event])
        }
    }

    func authorize(_ id: UUID?) {
        token = id
        sink?.allow(id)
        guard running else { return }
        if let id { write(["op": .string("start"), "id": .string(id.uuidString)]) }
        else { write(["op": .string("stop")]) }
    }

    func frame(_ data: Data, token: UUID) {
        guard running, self.token == token, !imagePending, pending < 64_000, data.count <= 1_500_000 else { return }
        imagePending = true
        write(["op": .string("frame"), "id": .string(token.uuidString),
               "data": .string(data.base64EncodedString())], image: token)
    }

    private func write(_ args: [String: JSONValue], image: UUID? = nil, audio: Bool = false) {
        guard !done, let sink else { return }
        let encoder = JSONEncoder()
        encoder.outputFormatting = .withoutEscapingSlashes
        guard var data = try? encoder.encode(JSONValue.object(args)), pending + data.count < 2_300_000 else {
            failed(); return
        }
        data.append(10)
        let count = data.count
        pending += count
        sink.send(data, image: image, audio: audio) { [weak self] ok in
            DispatchQueue.main.async { [weak self] in
                guard let self, !self.done else { return }
                self.pending -= count
                if image != nil { self.imagePending = false }
                if !ok { self.failed() }
            }
        }
    }

    func abort() {
        guard !done else { return }
        done = true
        setup = nil; handshake?.cancel(); handshake = nil
        sink?.stop(); sink = nil
        if let process, process.isRunning { process.terminate() }
        process = nil
    }

    private func failed(status: Int = 0) {
        guard !done else { return }
        let text: String
        if status > 0 && status != 201 {
            text = L10n.pick("GPT Live отклонил подключение (HTTP \(status)). Проверьте ключ, баланс и модель команд. Повтора не было.",
                             "GPT Live rejected the call (HTTP \(status)). Check your key, balance and command model. No retry was made.")
        } else {
            text = L10n.pick("Связь WebRTC прервалась. Для следующего звонка можно выбрать «Только звук» в настройках голоса. Повтора не было.",
                             "WebRTC disconnected. You can select Audio only in Voice settings for the next call. No retry was made.")
        }
        abort()
        onFailure?(text)
    }
}
