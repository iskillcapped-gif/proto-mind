import AppKit

extension NativeChecks {
    /// A local, synthetic answer exercises both sides of the *actual* helper
    /// pipes, RTP and control channel. Only SDP is passed to the test peer.
    @MainActor static func liveDuplexCheck(configuration: LaunchConfiguration, start: JSONValue, frame: Data) async throws {
        let server = Process(), input = Pipe(), output = Pipe()
        server.executableURL = configuration.python
        server.arguments = ["-I", "-B", "-u", configuration.codeRoot.appendingPathComponent("scripts/test_live_peer.py").path,
                            "--answer"]
        server.environment = ["PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8"]
        server.standardInput = input
        server.standardOutput = output
        try server.run()
        defer { if server.isRunning { server.terminate() } }
        var offers = 0, messages: [JSONValue] = [], events: [JSONValue] = [], error = ""
        let peer = LiveVoiceRTC(exchange: { request in
            offers += 1
            let packet = try JSONDecoder().decode(JSONValue.self, from: request.httpBody!)
            try input.fileHandleForWriting.write(contentsOf: JSONEncoder().encode(packet["transport"]))
            try input.fileHandleForWriting.close()
            let answer = try await Task.detached {
                var bytes = Data()
                while bytes.last != 10 {
                    let chunk = output.fileHandleForReading.availableData
                    guard !chunk.isEmpty, bytes.count + chunk.count < 256_000 else { throw URLError(.badServerResponse) }
                    bytes.append(chunk)
                }
                return bytes
            }.value
            return (answer, 201)
        })
        defer { peer.abort() }
        peer.onEvent = { messages.append($0) }
        peer.onVideo = { events.append($0) }
        peer.onFailure = { error = $0 }
        peer.open(key: "test-only", start: start, configuration: configuration)
        try await awaitVoiceCondition { !error.isEmpty || messages.first?["type"].text == "session.started" }
        try check(error.isEmpty && events.contains { $0["op"].text == "video" && $0["available"].flag },
                  "The local peer negotiated a video-capable Swift call before sharing")
        let token = UUID()
        let samples = (0..<480).map { Int16($0 % 20 < 10 ? 7200 : -7200) }
        let audio = samples.withUnsafeBytes { Data($0).base64EncodedString() }
        peer.authorize(token)
        for index in 0..<50 {
            peer.send(.object(["type": .string("session.input_audio.append"), "audio": .string(audio)]))
            if index % 5 == 0 { peer.frame(frame, token: token) }
            try await Task.sleep(for: .milliseconds(20))
        }
        try check(events.contains { $0["op"].text == "sharing" && $0["id"].text == token.uuidString } &&
                  messages.contains { $0["type"].text == "session.output_audio.delta" && !$0["delta"].text.isEmpty } &&
                  messages.contains { $0["type"].text == "session.output_transcript.delta" && $0["delta"].text == "320x180" },
                  "Swift received Opus audio and the other peer decoded the exact H.264 crop")
        peer.authorize(nil)
        peer.frame(frame, token: token)
        peer.send(.object(["type": .string("session.close")]))
        try await awaitVoiceCondition { messages.last?["type"].text == "session.closed" || !error.isEmpty }
        let stats = messages.last?["usage"] ?? .null
        try check(offers == 1 && stats["mic"].integer > 0 && stats["images"].integer > 0 &&
                  stats["visible"].integer == 1 && stats["hidden"].integer == 1,
                  "One session, both media directions and an explicit final usage receipt")
    }
}
