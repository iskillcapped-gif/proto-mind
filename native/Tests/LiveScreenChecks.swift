import AppKit
import ScreenCaptureKit
import SwiftUI

@MainActor private final class MockScreen: LiveScreenFeed {
    var onSelect: (@MainActor (Bool) -> Void)?
    var onCancel: (@MainActor (Bool) -> Void)?
    var onFrame: (@MainActor (CGImage) -> Void)?
    var presentations = 0
    var stops = 0
    func present(excluding windows: [Int]) { presentations += 1 }
    func stop() { stops += 1 }
}

extension NativeChecks {
    @MainActor static func liveScreenChecks(root: URL, python: URL) async throws {
        let start = LiveVoiceProtocol.start(context: "test", voice: .quartz, commandModel: .sol)
        let offer = "v=0\r\nm=audio 9 RTP\r\nm=video 9 RTP\r\na=rtpmap:99 H264/90000\r\nm=application 9 DTLS\r\n"
        let request = try LiveSDP.request(key: "fixture-key", start: start, offer: offer)
        let payload = try JSONDecoder().decode(JSONValue.self, from: request.httpBody!)
        try check(request.url == LiveSDP.endpoint && request.httpMethod == "POST" &&
                  request.value(forHTTPHeaderField: "Authorization") == "Bearer fixture-key" &&
                  !payload.pretty.contains("fixture-key") && payload["type"].isNull &&
                  payload["session"]["model"].text == "gpt-live-1.2" &&
                  payload["session"]["audio"]["format"].isNull && payload["session"]["store"] == .bool(false) &&
                  payload["session"]["audio"]["output"]["voice"].text == "quartz" &&
                  payload["session"]["delegation"] == start["session"]["delegation"] &&
                  payload["transport"]["sdp"].text == offer && payload["transport"]["type"].text == "webrtc",
                  "Live 1.2 SDP POST keeps speaker and delegation, omits PCM and session.start")
        try check((try? LiveSDP.request(key: "fake", start: start, offer: "v=0")) == nil,
                  "Do not bill a session for an incomplete offer")
        let answer = try JSONEncoder().encode(JSONValue.object([
            "session": .object(["id": .string("opaque_123")]), "transport": payload["transport"]]))
        let parsed = try LiveSDP.answer(answer, status: 201)
        try check(parsed.id == "opaque_123" && parsed.sdp == offer &&
                  (try? LiveSDP.answer(answer, status: 302)) == nil, "Only accept a complete created Live session")
        let box = LiveCrop.fitted(CGSize(width: 640, height: 360), in: CGSize(width: 320, height: 300))
        let selection = LiveCrop.selection(CGPoint(x: 240, y: 195), CGPoint(x: 80, y: 105), in: box)
        try check(selection == CGRect(x: 0.25, y: 0.25, width: 0.5, height: 0.5) &&
                  LiveCrop.selection(.zero, .init(x: 220, y: 32), in: box) == nil,
                  "Preview crop ignores letterboxing and handles reverse drags")
        let canvas = CGContext(data: nil, width: 640, height: 360, bitsPerComponent: 8, bytesPerRow: 0,
                               space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)!
        canvas.setFillColor(NSColor(srgbRed: 0.1, green: 0.14, blue: 0.22, alpha: 1).cgColor)
        canvas.fill(CGRect(x: 0, y: 0, width: 640, height: 360))
        canvas.setFillColor(NSColor.systemMint.cgColor)
        for i in 1...9 { canvas.fill(CGRect(x: 132 + i*33, y: 116, width: 20, height: 14 * (i % 4 + 1) + i * 9)) }
        let image = canvas.makeImage()!
        let share = LiveScreenShare(), fake = MockScreen()
        var authorized: [UUID?] = [], sent: [Data] = []
        share.allowed = { true }
        share.authorize = { authorized.append($0) }
        share.transmit = { bytes, _ in sent.append(bytes) }
        share.choose(excluding: [], input: fake)
        try check(fake.presentations == 0, "No picker before the peer has negotiated video")
        share.feedback(.object(["op": .string("video"), "available": .bool(true)]))
        share.choose(excluding: [], input: fake)
        fake.onSelect?(true)
        fake.onFrame?(image)
        share.crop = selection
        try check(share.stage == .preview && authorized.isEmpty && sent.isEmpty,
                  "Preview and selection alone never send screen pixels")
        func render(_ name: String) async throws {
            if let location = LaunchConfiguration.argument("--screen-gallery") {
                let output = URL(fileURLWithPath: location)
                try FileManager.default.createDirectory(at: output, withIntermediateDirectories: true)
                let view = LiveScreenCard(screen: share).foregroundStyle(.white).padding(.horizontal, 12)
                    .background(Color(red: 0.04, green: 0.07, blue: 0.12))
                try await galleryRender(view, size: .init(width: 365, height: 257), dark: true,
                                        to: output.appendingPathComponent(name + ".png"), prepare: { _ in })
            }
        }
        try await render("preview")
        share.confirm()
        try await awaitVoiceCondition { !sent.isEmpty }
        let token = share.token!
        let decoded = NSBitmapImageRep(data: sent[0])
        try check(authorized == [token] && decoded?.pixelsWide == 320 && decoded?.pixelsHigh == 180 &&
                  share.stage == .starting, "Only the approved region is encoded, before first RTP acknowledgement")
        let ack = JSONValue.object(["op": .string("sharing"), "id": .string(token.uuidString)])
        share.feedback(ack)
        share.folded()
        try check(share.stage == .live && share.sharing, "The collapsed call keeps an acknowledged share available for Stop")
        try await render("sharing")
        fake.onFrame?(image)
        share.end()
        fake.onFrame?(image)
        share.feedback(ack)
        try await Task.sleep(for: .milliseconds(50))
        try check(share.stage == .off && share.preview.frame == nil && share.crop == nil &&
                  authorized == [token, nil] && sent.count == 1 && fake.stops == 1,
                  "Stop drops queued JPEG, stale callbacks, consent, crop and preview")
        let next = MockScreen()
        share.choose(excluding: [], input: next)
        fake.onFrame?(image)
        try check(share.stage == .choosing, "An old picker cannot start a new share")
        next.onFrame?(image)
        share.folded()
        try check(share.stage == .off && next.stops == 1 && sent.count == 1, "Folding during preview cancels capture")
        share.reset()
        let code = URL(fileURLWithPath: FileManager.default.currentDirectoryPath)
        if CommandLine.arguments.contains("--live-peer-check") {
            var offers = 0
            var error = ""
            let rtc = LiveVoiceRTC(exchange: { request in
                offers += 1
                let body = try JSONDecoder().decode(JSONValue.self, from: request.httpBody!)
                guard body["transport"]["sdp"].text.contains("H264/90000") else { throw URLError(.badURL) }
                return (Data(), 403)
            })
            rtc.onFailure = { error = $0 }
            rtc.open(key: "test-only", start: start, configuration: LaunchConfiguration(
                projectRoot: code, python: python, stateDirectory: root))
            try await awaitVoiceCondition { !error.isEmpty }
            try check(offers == 1 && error.contains("403") && !error.contains("test-only"),
                      "Real Swift peer offers Opus/H264 once and stops on a simulated HTTP refusal")
            rtc.abort()
            try await liveDuplexCheck(configuration: LaunchConfiguration(
                projectRoot: code, python: python, stateDirectory: root), start: start, frame: sent[0])
        }
        if #available(macOS 14.4, *), CommandLine.arguments.contains("--live-window-check") {
            try await liveWindowCheck()
        }
    }

    /// Exercise the actual capture callback using a synthetic window owned by
    /// this test process. Never request desktop permission or choose a fallback.
    @available(macOS 14.4, *)
    @MainActor private static func liveWindowCheck() async throws {
        let window = NSPanel(contentRect: .init(x: 8, y: 8, width: 240, height: 135),
                             styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.hidesOnDeactivate = false
        window.level = .floating
        window.backgroundColor = NSColor(srgbRed: 0.02, green: 0.9, blue: 0.42, alpha: 1)
        window.hasShadow = false
        window.orderFrontRegardless()
        defer { window.close() }
        try await Task.sleep(for: .milliseconds(270))
        let list = try await SCShareableContent.currentProcess
        guard let own = list.windows.first(where: { Int($0.windowID) == window.windowNumber &&
            $0.owningApplication?.processID == ProcessInfo.processInfo.processIdentifier }) else {
            throw NativeError.message("The process-owned test window was unavailable")
        }
        let filter = SCContentFilter(desktopIndependentWindow: own)
        guard let config = LiveScreenSource.configuration(filter) else {
            throw NativeError.message("Cannot configure fixture")
        }
        config.showsCursor = false
        let source = LiveScreenSource()
        var green = false, blue = false, lost = false
        source.onCancel = { _ in lost = true }
        source.onFrame = { image in
            let pixel = NSBitmapImageRep(cgImage: image).colorAt(x: image.width/2, y: image.height/2)?.usingColorSpace(.sRGB)
            // Displays can have different ICC profiles. Check the dominant color.
            if let pixel, pixel.greenComponent > max(pixel.redComponent, pixel.blueComponent) + 0.25 { green = true }
            if let pixel, pixel.blueComponent > max(pixel.greenComponent, pixel.redComponent) + 0.25 { blue = true }
        }
        let stream = SCStream(filter: filter, configuration: config, delegate: source)
        try stream.addStreamOutput(source, type: .screen, sampleHandlerQueue: .init(label: "pm.test.screen"))
        try await stream.startCapture()
        defer { stream.stopCapture { _ in } }
        try await awaitVoiceCondition { green || lost }
        window.backgroundColor = NSColor(srgbRed: 0.04, green: 0.12, blue: 0.9, alpha: 1)
        window.display()
        try await awaitVoiceCondition { blue || lost }
        try check(!lost && green && blue && !config.capturesAudio,
                  "ScreenCaptureKit captures two changing colors of our own window without system audio")
    }
}
