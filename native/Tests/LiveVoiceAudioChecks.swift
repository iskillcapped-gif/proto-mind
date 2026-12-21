import AVFoundation
import Foundation

extension NativeChecks {
    @MainActor
    static func liveVoiceAudioConversion() async throws {
        try await liveReplySilence()
        // Reproduces the Mac's unspecified nine-channel Voice Processing format.
        // Only the microphone channel has a tone; reference channels stay silent.
        for channels: AVAudioChannelCount in [1, 2, 9] {
            let layout = AVAudioChannelLayout(layoutTag: kAudioChannelLayoutTag_DiscreteInOrder | channels)!
            let format = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 48_000, interleaved: false, channelLayout: layout)
            var frames = 0, maximumLevel = 0.0, failure = false
            let capture = try LiveVoiceCapture(input: format, onPCM: { data in
                Task { @MainActor in frames += data.count / 2; maximumLevel = max(maximumLevel, LiveVoiceSignal.level(data)) }
            }, onFailure: { Task { @MainActor in failure = true } })
            for chunk in 0..<4 {
                let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 4800)!
                buffer.frameLength = 4800
                for ch in 0..<Int(channels) {
                    for frame in 0..<4800 {
                        buffer.floatChannelData![ch][frame] = ch == 0 ? Float(sin(Double(chunk * 4800 + frame) * 2 * .pi * 440 / 48_000)) * 0.2 : 0
                    }
                }
                capture.receive(buffer)
                try await Task.sleep(for: .milliseconds(25))
            }
            let deadline = Date().addingTimeInterval(3)
            while frames < 9000, !failure, Date() < deadline { try await Task.sleep(for: .milliseconds(10)) }
            try check(!failure && frames >= 9000 && frames < 10_000 && maximumLevel > 0.6,
                      "PCM microphone tone survives \(channels)-channel to 24 kHz mono conversion")
            capture.stop()
        }
        try check(LiveVoiceSignal.level(Data(count: 4800)) == 0 && LiveVoiceSignal.level(Data([1])) == 0,
                  "Microphone meter distinguishes silence and rejects incomplete PCM samples")
    }

    @MainActor
    private static func liveReplySilence() async throws {
        // This graph has no input tap and renders to memory only. It never
        // contacts a provider or takes over the user's microphone or speaker.
        let engine = AVAudioEngine()
        let format = AVAudioFormat(standardFormatWithSampleRate: 24_000, channels: 1)!
        try engine.enableManualRenderingMode(.offline, format: format, maximumFrameCount: 512)
        let audio = LiveVoiceAudio()
        audio.attachPlayback(to: engine)
        var meter = 0.0
        audio.onPlaybackLevel = { meter = $0 }
        defer { audio.stop() }
        try engine.start()
        let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 512)!
        func sample() throws -> Float {
            guard try engine.renderOffline(512, to: buffer) == .success, buffer.frameLength == 512 else {
                throw NativeError.message("No offline reply frames")
            }
            return buffer.floatChannelData![0][480]
        }
        // Offline rendering can run ahead of the audio node's start callback.
        // Wait only for the expected polarity and fail on any opposite sample.
        func heard(_ sign: Float) async throws -> Bool {
            for _ in 0..<20 {
                try await Task.sleep(for: .milliseconds(4))
                let value = try sample() * sign
                if value < -0.001 { throw NativeError.message("Unexpected Live speech polarity") }
                if value > 0.4 { return true }
            }
            return false
        }
        let positive = Data(repeating: 0x40, count: 24_000)
        let negative = Data(repeating: 0xc0, count: 24_000)
        try audio.play(positive)
        let started = try await heard(1)
        try check(started && meter > 0, "Live speaker starts with audible synthetic frames")
        audio.setRepliesMuted(true)
        try check(engine.isRunning && meter == 0, "Muting a reply clears the Duck meter without stopping the engine")
        for _ in 0..<14 { try audio.play(positive) }
        try check(try abs(sample()) < 0.001 && meter == 0,
                  "A partly played phrase and new muted packets cannot reach the output")
        audio.setRepliesMuted(false)
        try check(try abs(sample()) < 0.001, "Unmuting does not drain a stale reply backlog")
        try audio.play(negative)
        let fresh = try await heard(-1)
        try check(fresh && meter > 0, "Only fresh live audio plays after unmuting")
        audio.setRepliesMuted(true)
        audio.stop()
        try check(audio.repliesMuted, "Rebuilding the audio graph preserves the in-call speaker setting")
    }
}
