import AVFoundation
import CoreGraphics
import CryptoKit

extension NativeChecks {
    /// Synthetic fixtures. No screen, microphone, account or personal state.
    static func showMeMovie(_ url: URL, frames: Int = 20, fps: Int32 = 10) async throws {
        let writer = try AVAssetWriter(outputURL: url, fileType: .mov)
        let input = AVAssetWriterInput(mediaType: .video, outputSettings: [
            AVVideoCodecKey: AVVideoCodecType.h264, AVVideoWidthKey: 160, AVVideoHeightKey: 96
        ])
        let adaptor = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: input, sourcePixelBufferAttributes: [
            kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA
        ])
        writer.add(input)
        guard writer.startWriting() else { throw ShowMeClip.invalid }
        writer.startSession(atSourceTime: .zero)
        for frame in 0..<frames {
            let deadline = ContinuousClock.now.advanced(by: .seconds(3))
            while !input.isReadyForMoreMediaData {
                guard ContinuousClock.now < deadline else { throw ShowMeClip.invalid }
                try await Task.sleep(for: .milliseconds(10))
            }
            var buffer: CVPixelBuffer?
            CVPixelBufferCreate(nil, 160, 96, kCVPixelFormatType_32BGRA, nil, &buffer)
            guard let buffer else { throw ShowMeClip.invalid }
            CVPixelBufferLockBaseAddress(buffer, [])
            memset(CVPixelBufferGetBaseAddress(buffer), Int32(25 + 9 * frame), CVPixelBufferGetBytesPerRow(buffer) * 96)
            CVPixelBufferUnlockBaseAddress(buffer, [])
            guard adaptor.append(buffer, withPresentationTime: CMTime(value: Int64(frame), timescale: fps)) else { throw ShowMeClip.invalid }
        }
        input.markAsFinished()
        await writer.finishWriting()
        guard writer.status == .completed else { throw ShowMeClip.invalid }
    }

    @MainActor static func showMeChecks(root: URL) async throws {
        let state = root.appendingPathComponent("showme")
        let dir = try ShowMeClip.newFolder(state)
        let file = dir.appendingPathComponent("source.wav")
        do {
            let format = AVAudioFormat(standardFormatWithSampleRate: 44100, channels: 2)!
            let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 44100)!
            buffer.frameLength = buffer.frameCapacity
            for i in 0..<44100 {
                for channel in 0...1 { buffer.floatChannelData![channel][i] = Float(sin(Double(i) * 0.1)) * 0.25 }
            }
            let out = try AVAudioFile(forWriting: file, settings: format.settings)
            try out.write(from: buffer)
        }
        let audio = try await ShowMeClip.inspect(file)
        let selection = ShowMeSelection(clip: audio, start: 150, end: 850, sound: true)
        let wav = try await selection.wave()
        try check(!audio.video && audio.audio && wav?.count == 22_444 && Set(wav!.dropFirst(44)).count > 10, "Show Me downmixes exactly the selected sound interval")
        let movieURL = root.appendingPathComponent("movie.mov")
        try await showMeMovie(movieURL)
        let movie = try await ShowMeClip.copy(movieURL, to: dir)
        let slice = ShowMeSelection(clip: movie, start: 250, end: 1470, sound: false)
        let sampled = try await ShowMeSelection(clip: movie, start: 0, end: movie.duration, sound: false).frames(coverEnd: true)
        try check(sampled.first?.ms == 0 && sampled.last?.ms == 1900,
                  "Ordinary video attachments include the last displayed state")
        let id = UUID()
        let packet = try await ShowMePacket.prepare(slice, state: state, conversation: id, repair: true, replay: true)
        let bytes = try Data(contentsOf: packet.file)
        let metadata = try JSONDecoder().decode(JSONValue.self, from: bytes)
        try check(packet.times.count >= 5 && packet.times.allSatisfy { (250..<1470).contains($0) } &&
                  Set(packet.times).count == packet.times.count && metadata["audio"].isNull, "Show Me video has distinct in-range timestamps and no invented audio")
        try check(metadata["conversation"].text == id.uuidString.lowercased() && metadata["replay"].flag && metadata["mode"].text == "full_access"
                  && !packet.ref.pretty.contains(root.path) && !packet.ref.pretty.contains("jpeg")
                  && packet.ref["sha256"].text == SHA256.hash(data: bytes).map { String(format: "%02x", $0) }.joined(), "Show Me pins exact packet bytes and target without a path in the bridge reference")
        packet.remove()
        try check(!FileManager.default.fileExists(atPath: packet.file.path) && FileManager.default.fileExists(atPath: movieURL.path), "Show Me deletes only its own packet")
        let detail = try await slice.detail(at: 700)
        try check(detail.ms >= 250 && detail.ms < 1470 && detail.jpeg.starts(with: [255,216]), "Show Me detail frames are bounded JPEGs")
        do { _ = try await slice.detail(at: 1470); try check(false, "Out of range frame") } catch NativeError.message { try check(true, "Show Me cannot sample past the trim") }
        let empty = ShowMeSelection(clip: audio, start: 0, end: 10, sound: false)
        try check((try? empty.validate()) == nil, "An audio-only request cannot send an empty clip")
        try check((try? ShowMeLink.validated("http://example.org/source.mp4")) == nil &&
                  (try? ShowMeLink.validated("file:///private/a")) == nil &&
                  (try? ShowMeLink.validated("https://user:secret@example.org/movie.mov")) == nil &&
                  ShowMeLink.isWebPlayer(try ShowMeLink.validated("https://youtu.be/test")) &&
                  !ShowMeLink.isWebPlayer(try ShowMeLink.validated("https://notyoutube.com/video")), "Media links stay on HTTPS with exact player hosts and no embedded credentials")
        let checkout = root.appendingPathComponent("checkout")
        try check(ShowMeRecording.eligible(executable: checkout.appendingPathComponent("Demo.app/Contents/MacOS/Demo"), checkout: checkout) &&
                  !ShowMeRecording.eligible(executable: root.appendingPathComponent("checkout-other/Demo"), checkout: checkout),
                  "A window from a similarly named sibling cannot become replay evidence")
        let review = ShowMeReview(id: UUID(uuidString: dir.lastPathComponent)!, taskID: id, source: root.path, checkout: checkout.path,
                                  base: String(repeating: "c", count: 40), filename: "source.wav", start: 0, end: 700, created: Date())
        try review.save(state)
        try check(ShowMeReview.recent(state) == [review], "Private Show Me comparison reopens from its own profile")
        let malformed = ShowMeReview(id: review.id, taskID: id, source: root.path, checkout: checkout.path,
                                     base: review.base, filename: "source.wav", start: -2, end: Int.max, created: Date())
        try malformed.save(state)
        try check(ShowMeReview.recent(state).isEmpty, "An invalid saved interval is ignored without seeking")
        if let python = LaunchConfiguration.argument("--python") { try await showMeIntegration(root: root, movie: movieURL, python: python) }
        try Data([1]).write(to: movie.url)
        try check((try? slice.validate()) == nil, "The selected clip is revalidated before encoding")
    }
}

extension NativeChecks {
    @MainActor static func showMeIntegration(root: URL, movie: URL, python: String) async throws {
        let directory = root.appendingPathComponent("clip-bridge")
        let project = root.appendingPathComponent("clip-project")
        let state = root.appendingPathComponent("clip-state")
        let module = directory.appendingPathComponent("proto_mind")
        try FileManager.default.createDirectory(at: module, withIntermediateDirectories: true)
        try Data().write(to: module.appendingPathComponent("main.py"))
        let wrapper = directory.appendingPathComponent("fixture")
        let here = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
        let fixture = here.appendingPathComponent("ShowMeBridgeFixture.py")
        func quote(_ value: String) -> String { "'" + value.replacingOccurrences(of: "'", with: "'\\''") + "'" }
        try Data("#!/bin/sh\nexec \(quote(python)) -B \(quote(fixture.path)) \"$@\"\n".utf8).write(to: wrapper)
        try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: wrapper.path)
        let suite = UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        let app = AppModel(configuration: LaunchConfiguration(projectRoot: directory, python: wrapper, stateDirectory: state), uiDefaults: defaults)
        defer { app.shutdown(); defaults.removePersistentDomain(forName: suite) }
        var chat = Conversation()
        chat.provider = "codex"; chat.model = "fixture-model"; chat.autoSkillsEnabled = false
        chat.workspacePath = project.path; chat.draft = "Keep the draft"
        app.conversations = [chat]; app.selectedID = chat.id; app.cloudConsent = true; app.restoreComposer()
        let studio = app.showMe
        func settle() async throws {
            let deadline = ContinuousClock.now.advanced(by: .seconds(25))
            while studio.busy && ContinuousClock.now < deadline { try await Task.sleep(for: .milliseconds(75)) }
            if let issue = studio.issue { throw NativeError.message("Show Me fixture \(issue) \(studio.taskAnswer?.text ?? "")") }
            try check(!studio.busy, "Show Me fixture reached a terminal state")
        }
        try FileManager.default.createDirectory(at: state, withIntermediateDirectories: true)
        let old = state.appendingPathComponent("simulate-old-bridge")
        try Data().write(to: old)
        app.conversations[0].model = "other"
        studio.newClip()
        studio.load(movie)
        try await settle()
        studio.modelID = chat.model
        studio.send()
        for _ in 0..<200 where studio.busy { try await Task.sleep(for: .milliseconds(50)) }
        try check(studio.issue != nil && studio.step == .preview && app.conversations.map(\.id) == [chat.id]
                  && app.provisionalPanelConversations.isEmpty && !app.anyTaskRunning && app.composer == "Keep the draft",
                  "A failed bridge preflight leaves no empty Show Me chat, active task or lost draft")
        try FileManager.default.removeItem(at: old)
        app.conversations[0].model = chat.model
        let record = CommandLine.arguments.contains("--show-me-replay")
        if record {
            guard ShowMeRecording.supported, CGPreflightScreenCaptureAccess() else {
                throw NativeError.message("The opt-in replay test requires existing capture access.")
            }
            try Data().write(to: state.appendingPathComponent("capture-fixture-only"))
        }
        for repair in [false, true] {
            studio.newClip()
            studio.load(movie)
            try await settle()
            studio.repair = repair; studio.allowed = repair
            if repair {
                try Data("edit before recording\n".utf8).write(to: project.appendingPathComponent("show-me.txt"))
                studio.listLocalEdits()
                try await settle()
                try check(studio.localPaths == ["show-me.txt"] && studio.selectedFiles.isEmpty,
                          "Only eligible local edits appear, with no selection by default")
                studio.selectedFiles = ["show-me.txt"]
                studio.replay = record
            }
            studio.modelID = chat.model
            studio.send()
            try await settle()
            try check(studio.step == .result && studio.taskAnswer?.role == "assistant" && !app.anyTaskRunning,
                      "Native and Python agree on the Show Me completion, repair \(repair)")
            try check(app.selectedID == chat.id && app.composer == "Keep the draft" && app.agentGrants.isEmpty,
                      "Show Me preserves the selected conversation and its draft, transient grants end with the turn")
        }
        let file = project.appendingPathComponent("show-me.txt")
        guard let review = studio.review, let oldID = studio.taskAnswer?.id, review.responseID == oldID,
              let index = app.conversations.firstIndex(where: { $0.id == review.taskID }) else { throw ShowMeClip.invalid }
        app.conversations[index].messages.append(ChatMessage(role: "assistant", text: "A later reply"))
        try check(FileManager.default.fileExists(atPath: state.appendingPathComponent("frame-verified").path),
                  "The model can request a detail frame through the turn-bound Native tool channel")
        let comparison = review.directory(state).appendingPathComponent("after.mp4")
        if record {
            studio.openRecent(review)
            try await settle()
            guard let replay = studio.after else { throw NativeError.message("Missing replay from the fixture app") }
            let frames = try await ShowMeSelection(clip: replay, start: 0, end: replay.duration, sound: false).frames()
            try check(replay.video && replay.duration > 500 && !replay.audio && frames.count > 1 &&
                      frames.first?.jpeg != frames.last?.jpeg && review.replayHash != nil,
                      "A real moving test window returns a silent, verifiable replay after reopening")
            try FileManager.default.removeItem(at: comparison)
        }
        try FileManager.default.copyItem(at: movie, to: comparison)
        studio.openRecent(review)
        try await settle()
        try check(studio.taskAnswer?.id == oldID && studio.after == nil && studio.taskID == review.taskID,
                  "A later reply and an unverified video never replace the original review evidence")
        try check(studio.diff["patch"].text.contains("-edit before recording") && review.localSources?["show-me.txt"] != nil,
                  "Reopened comparison uses the explicitly selected local baseline")
        try check(studio.diff["ready"].flag && studio.taskID != chat.id && (try String(contentsOf: file, encoding: .utf8)) == "edit before recording\n",
                  "A finished Show Me repair awaits review, without editing the source project")
        studio.apply()
        try await settle()
        try check(studio.review?.applied == true && (try String(contentsOf: file, encoding: .utf8)) == "repaired\n", "Native applies the reviewed patch to the test project")
        studio.forget()
        try check(ShowMeReview.recent(state).isEmpty && FileManager.default.fileExists(atPath: movie.path),
                  "Forgetting a comparison preserves the original video")

        // Exercise real AVFoundation encoding, the drop handler, normal submit and the
        // Python bridge. Only the network transport is replaced with a local fixture.
        app.select(chat.id)
        let long = root.appendingPathComponent("recording.mov")
        try await showMeMovie(long, frames: 184, fps: 1)
        await app.previewDroppedAttachments([long, movie])
        try check(app.selected?.pendingVideos.isEmpty == true && app.attachmentDropPreview?.videos.count == 2,
                  "A video preview alone never edits the draft")
        app.attachmentDropPreview = nil
        let other = app.conversations.first { $0.id != chat.id && !$0.archived } ?? Conversation()
        if !app.conversations.contains(where: { $0.id == other.id }) { app.conversations.append(other) }
        app.importChatVideos([movie], for: chat, in: app.presentations)
        try check(app.checkingAttachments(chat.id) && !app.checkingAttachments(other.id)
                  && app.canNavigateConversations && !app.canReceiveAttachments(for: chat.id),
                  "A video import keeps other chats usable")
        app.videoImports[chat.id]?.cancel()
        for _ in 0..<200 where app.loadingDroppedAttachments { try await Task.sleep(for: .milliseconds(25)) }
        try check(!app.loadingDroppedAttachments && app.selected?.pendingVideos.isEmpty == true,
                  "Stopping a video import leaves the original draft untouched")
        app.select(other.id)
        try check(app.receiveAttachmentDrop([long, movie], conversationID: chat.id), "A movie drop targets its own chat")
        for _ in 0..<200 where app.loadingDroppedAttachments { try await Task.sleep(for: .milliseconds(50)) }
        try check(app.selectedID == other.id && app.selected?.pendingVideos.isEmpty == true,
                  "Background import leaves the active chat untouched")
        app.select(chat.id)
        let videos = app.selected?.pendingVideos ?? []
        guard videos.count == 2 else { throw NativeError.message(app.error ?? "Missing ordinary video attachments") }
        try check(videos[0].intervals.count == 2 && ChatVideo.requests(videos) == 2 && app.composer == "Keep the draft",
                  "Long videos are split automatically and short companions can share the final group")
        let copy = try JSONDecoder().decode(Conversation.self, from: JSONEncoder().encode(app.selected!))
        try check(copy.pendingVideos == videos && ChatVideoPosters.shared.get(videos[0].sha256) != nil,
                  "Draft order survives history decoding and the local poster is available")
        app.editVideo(videos[1], in: chat.id, remove: true)
        try check(app.selected?.pendingVideos == [videos[0]], "A single video can be removed")
        let corrupt = root.appendingPathComponent("changed.mov")
        try FileManager.default.copyItem(at: movie, to: corrupt)
        let beforeChange = try await ChatVideo.read(corrupt)
        try Data([0,1,2]).write(to: corrupt)
        let rejected = try? await beforeChange.open()
        try check(rejected == nil, "A changed source cannot be silently reattached")
        try check(app.receiveAttachmentDrop([movie], conversationID: chat.id), "Append another video")
        for _ in 0..<200 where app.loadingDroppedAttachments { try await Task.sleep(for: .milliseconds(50)) }
        app.setComposer("Compare the clips")
        await app.submit()
        guard let result = app.selected?.messages.last, result.role == "assistant" else {
            throw NativeError.message("Missing video result \(app.error ?? app.selected?.messages.last?.text ?? "no report")")
        }
        try check(app.selected?.pendingVideos.isEmpty == true && app.selected?.messages.dropLast().last?.videoContext == videos
                  && !app.anyTaskRunning && app.executions[chat.id]?.videoPhase == nil,
                  "The regular chat gets one final answer and ordered, playable video metadata")
        let remaining = try FileManager.default.contentsOfDirectory(atPath: state.appendingPathComponent("ShowMePackets").path)
        try check(remaining.isEmpty, "Sent video packet files have been removed")
    }
}
