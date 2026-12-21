import AppKit
import Foundation
import SwiftUI
import WebKit

extension NativeChecks {
    @MainActor
    static func duckChecks(fixture: URL, python: URL, root: URL) async throws {
        _ = NSApplication.shared
        let straight = (0.0, -0.2)
        let stages: [(Double, DuckMood, DuckGesture?)] = [
            (119.99, .idle, nil), (120, .idle, .look), (132, .idle, nil),
            (149, .idle, .glasses), (182, .idle, .stretch), (214, .idle, .shrimp),
            (299.99, .idle, nil), (300, .sleepy, .yawn), (323, .sleepy, .nod),
            (599.99, .sleepy, nil), (600, .sleeping, nil)
        ]
        for night in [false, true] {
            var clock = DuckBehavior(now: 0)
            for (day, expected, gesture) in stages {
                let time = night ? day / 2 : day
                let pose = clock.frame(now: time, gaze: straight, motion: false, keyboardIdle: time,
                                       scrollIdle: time, night: night)
                try check(pose.valid && pose.mood == expected && pose.gesture == gesture && pose.event == 0,
                          "Idle beat at \(time) seconds, night=\(night)")
            }
            for invalid in [-1.0, .nan, .infinity] {
                let pose = clock.frame(now: 620, gaze: straight, motion: false, scrollIdle: invalid)
                try check(pose.mood == .sleeping, "Invalid ages do not wake the character")
            }
            let awake = clock.frame(now: 630, gaze: straight, motion: false, scrollIdle: 0.12, night: night)
            try check(awake.mood == .idle && awake.gesture == nil,
                      "A stationary scroll wakes Duck from automatic sleep")
            var reading = true
            for t in stride(from: 680.0, through: 2800.0, by: 50) {
                let pose = clock.frame(now: t, gaze: straight, motion: false, scrollIdle: 0.08, night: night)
                reading = reading && pose.mood == .idle && pose.gesture == nil
            }
            try check(reading, "Scrolling alone keeps Duck awake for long reading sessions")
        }
        var crossing = DuckBehavior(now: 0)
        _ = crossing.frame(now: 110, gaze: straight, motion: false)
        try check(crossing.frame(now: 111, gaze: straight, motion: false, night: true).gesture == nil &&
                  crossing.frame(now: 115, gaze: straight, motion: false, night: true).gesture == .look &&
                  crossing.frame(now: 355, gaze: straight, motion: false, night: true).mood == .sleeping &&
                  crossing.frame(now: 360, gaze: straight, motion: false).mood == .sleeping,
                  "Crossing midnight and 05:00 never jumps the idle timer")
        var preview = DuckBehavior(now: 0)
        for (i, cue) in DuckGesture.allCases.enumerated() {
            let wire = try DuckFrame(mood: cue.mood, gesture: cue, hat: true).wireData()
            let packet = try JSONSerialization.jsonObject(with: wire) as? [String:Any]
            let received = try DuckFrame.decodeLine(Data("data: ".utf8) + wire)
            try check(received.valid && received.gesture == cue && received.hat == nil && packet?["hat"] == nil &&
                      packet?[cue.classic ? "gesture" : "extraGesture"] as? String == cue.rawValue &&
                      packet?[cue.classic ? "extraGesture" : "gesture"] == nil,
                      "Gesture \(cue) supports a compatible paired stream without sharing local appearance")
            let start = Double(i) * 12
            preview.play(cue, now: start)
            let a = preview.frame(now: start + 1, gaze: straight, motion: true)
            preview.play(cue, now: start + 2)
            let b = preview.frame(now: start + 3, gaze: straight, motion: false)
            let c = preview.frame(now: start + 4, gaze: straight, motion: false, jobs: 1)
            let d = preview.frame(now: start + 5, gaze: straight, motion: false)
            try check(a.valid && a.gesture == cue && b.gesture == cue && a.event != b.event &&
                      c.mood == .working && c.gesture == nil && d.gesture == nil,
                      "Manual \(cue) can repeat and yields to work without replay")
        }
        preview = DuckBehavior(now: 95)
        preview.action(.night, now: 100)
        try check(preview.frame(now: 103, gaze: straight, motion: true).mood == .night &&
                  preview.frame(now: 111, gaze: straight, motion: false).mood == .sleeping &&
                  preview.frame(now: 112, gaze: straight, motion: false, scrollIdle: 0.2).mood == .idle,
                  "The night greeting ends in light sleep and yields to subsequent scrolling")
        var motion = DuckBehavior(now: 0)
        try check(motion.frame(now: 0, gaze: straight, motion: false).mood == .idle &&
                  motion.frame(now: 8, gaze: straight, motion: false).mood == .idle &&
                  motion.frame(now: 17, gaze: straight, motion: false).mood == .idle,
                  "Short pauses keep Duck awake")
        try check(motion.frame(now: 20, gaze: straight, motion: false, keyboardIdle: 0.12).mood == .idle,
                  "Typing alone keeps Duck awake")
        motion.action(.sleeping, now: 20.1)
        try check(motion.frame(now: 22, gaze: straight, motion: true, keyboardIdle: 0.1, scrollIdle: 0.05).mood == .sleeping &&
                  motion.frame(now: 22.1, gaze: straight, motion: true, jobs: 2).mood == .working,
                  "Explicit sleep ignores ordinary mouse jitter and wakes for a new task")
        try check(motion.frame(now: 40, gaze: straight, motion: false, jobs: 2, question: true).mood == .waiting &&
                  motion.frame(now: 43, gaze: straight, motion: false, voice: .speaking, volume: 1.9, jobs: 99).level == 1 &&
                  motion.frame(now: 60, gaze: straight, motion: false, voice: .listening, volume: 0.4).mood == .listening,
                  "Question, voice and listening outrank the idle timer")
        try check(DuckSeat.left.gaze(0,0).0 > 0 && DuckSeat.right.gaze(1,1).0 < 0 &&
                  DuckSeat.below.gaze(0.5,0.2).1 < 0 && DuckSeat.above.gaze(0.5,0.2).1 > 0,
                  "Tablet gaze follows all four desk placements")
        let invalid = Data("data: {\"version\":1,\"x\":2,\"y\":0,\"event\":0,\"mood\":\"working\",\"level\":0,\"jobs\":1}".utf8)
        try check((try? DuckFrame.decodeLine(invalid)) == nil && (try? DuckFrame.decodeLine(Data(repeating: 0, count: 514))) == nil,
                  "Invalid and oversize pose data is rejected")
        let suite = "test.duck." + UUID().uuidString
        let prefs = UserDefaults(suiteName: suite)!
        defer { prefs.removePersistentDomain(forName: suite) }
        let state = root.appendingPathComponent("duck-qa/profile")
        let config = LaunchConfiguration(projectRoot: fixture, python: python, stateDirectory: state)
        let app = AppModel(configuration: config, uiDefaults: prefs)
        let remote = app.mobile
        defer { app.shutdown() }
        await app.start()
        let duck = app.duck
        try check(duck.style == .cube && duck.sound == .silent && !duck.present, "Duck is optional and silent by default")
        try duckWalkChecks(duck, state: state, defaults: prefs)
        try check(!duck.present && duck.walk == nil, "Ending a walk restores the original style")
        app.openHomeChat()
        let home = app.homeChatID
        duck.setStyle(.duck)
        let initialHat = duck.holidayHat
        duck.setHolidayHat(!initialHat)
        let restored = DesktopDuck(profile: state, defaults: prefs)
        try check(restored.holidayHat == !initialHat && (duck.sample().hat == true) == !initialHat &&
                  duck.sample(seat:.below).hat == nil, "Holiday hat is local, removable and persistent across restart")
        duck.setHolidayHat(initialHat)
        try check(duck.onDesktop && restored.style == .duck && restored.sound == .silent, "Desktop character survives relaunch in this profile")
        restored.shutdown()
        app.openHomeChat()
        try check(home != nil && home == app.homeChatID && !app.liveVoice.inCall, "Duck shares the original home chat without activating the microphone")
        for hour in [0, 3, 4, 5, 12, 23] {
            duck.wake(silent: true)
            duck.newProject(hour: hour)
            try check((duck.sample().mood == .night) == (hour < 5),
                      "Night greeting follows the computer's local hour (\(hour))")
        }
        duck.wake(silent: true)
        duck.setBedtime(false)
        duck.newProject(hour: 3)
        try check(duck.sample().mood != .night, "Night scene can be disabled")
        duck.feedback(.night, audible: false)
        try check(duck.sample().mood == .night, "Manual preview still works with night automation off")
        duck.pat()
        try check(duck.sample().mood == .happy, "Petting has a visible response")
        duck.wake(silent: true)
        try await duckCanvas(duck)
        let token = try MobileRemoteStore.secret(), id = UUID()
        try remote.setEndpoint("https://duck.example.ts.net")
        try remote.start(app: app, port: 0)
        try await awaitMessenger { remote.running || remote.error != nil }
        let target = RemoteConnection(endpoint: "http://127.0.0.1:\(remote.port)", deviceID: id, token: token)
        let transport = RemoteTransport()
        transport.allowLoopback = true
        defer { transport.close() }
        try remote.beginPairing()
        let request = MobilePairRequest(code: remote.pairing!.code, deviceID: id, name: "Disposable iPad", token: token)
        _ = try await transport.request(endpoint: target.endpoint, path: "/v1/pair", token: "", body: MobileWire.encoder().encode(request))
        try remote.approve()
        let feed = RemoteDuckStream(target: target, seat: .left, allowLoopback: true)
        var denied = false
        do { try await feed.follow { _ in } }
        catch let e as RemoteHTTPError { denied = e.status == 403 && e.code == "duck_disabled" }
        try check(denied && duck.tablet == nil, "Pairing alone grants no gaze or activity stream")
        try remote.allowDuck(id, enabled: true)
        let info = try await transport.request(endpoint: target.endpoint, path: "/v1/status", token: token, body: nil)
        try check(try MobileWire.decoder().decode(MobileServerInfo.self, from: info).duck == true && remote.state.allowed.isEmpty,
                  "Duck permission is independent of access to conversations")

        if let link = LaunchConfiguration.argument("--duck-tablet-fixture") {
            let file = URL(fileURLWithPath: link)
            guard file.lastPathComponent == "pm-duck-fixture.json", !FileManager.default.fileExists(atPath: link),
                  link.contains("/CoreSimulator/Devices/") && link.contains("/Data/Application/") else {
                throw NativeError.message("Only use the disposable simulator app container")
            }
            try remote.allow(home!, enabled: true)
            try JSONEncoder().encode(target).write(to: file, options: .withoutOverwriting)
            defer { try? FileManager.default.removeItem(at: file) }
            print("SIMULATOR READY"); fflush(stdout)
            for _ in 0..<600 where duck.tablet == nil { try await Task.sleep(for: .milliseconds(100)) }
            try check(duck.tablet != nil && !duck.onDesktop, "Real tablet took over the disposable local desktop")
            duck.feedback(.night, audible: false)
            for _ in 0..<500 where duck.tablet != nil { try await Task.sleep(for: .milliseconds(100)) }
            try check(duck.tablet == nil && duck.onDesktop, "Duck returned when the simulator closed")
            try remote.allow(home!, enabled: false)
        }

        var received: [DuckFrame] = []
        var stopped = false
        let task = Task { @MainActor in
            defer { stopped = true }
            try? await feed.follow { received.append($0) }
        }
        defer { task.cancel() }
        try await awaitMessenger { !received.isEmpty || stopped }
        try check(received.first?.x ?? -1 > 0 && !duck.onDesktop && duck.tablet == "Disposable iPad",
                  "Actual SSE stream uses approved tablet coordinates and frees the desktop slot")
        duck.feedback(.night, audible: false)
        try await awaitMessenger { received.contains(where: { $0.mood == .night }) || stopped }
        try check(received.contains(where: { $0.mood == .night }), "Controller actions travel over the same open socket")
        duck.play(.shrimp)
        try await awaitMessenger { received.contains(where: { $0.gesture == .shrimp }) || stopped }
        try check(received.contains(where: { $0.gesture == .shrimp }), "A preview reaches PM Remote without user input data")
        duck.play(.tail)
        try await awaitMessenger { received.contains(where: { $0.gesture == .tail }) || stopped }
        try check(!stopped && received.contains(where: { $0.gesture == .tail }),
                  "The same paired stream carries the new turn-around gesture")
        for frame in received {
            let data = try JSONEncoder().encode(frame)
            let ordinary: Set<String> = ["version","mood","x","y","event","jobs","level"]
            let expected = frame.gesture == nil ? ordinary : ordinary.union(["gesture"])
            guard let object = try JSONSerialization.jsonObject(with: data) as? [String:Any],
                  Set(object.keys) == expected, data.count + 6 <= 512, frame.valid else {
                throw NativeError.message("Unexpected private metadata in Duck")
            }
        }
        try remote.allowDuck(id, enabled: false)
        try await awaitMessenger { stopped }
        try check(duck.onDesktop && duck.tablet == nil && remote.running, "Revocation returns Duck and keeps normal PM Remote available")
        try remote.allowDuck(id, enabled: true)
        let another = Task { @MainActor in try? await feed.follow { _ in } }
        defer { another.cancel() }
        try await awaitMessenger { duck.tablet != nil }
        another.cancel()
        try await awaitMessenger { duck.tablet == nil }
        try check(duck.onDesktop, "Closing the tablet returns Duck without another command")
        try remote.revoke(id)
        remote.stop()
    }

    @MainActor
    private static func checkDuckWake(_ duck: DesktopDuck, web: DuckWebDriver) async throws {
        guard let app = duck.app else { throw NativeError.message("Missing Duck host") }
        let key = "duck.click." + UUID().uuidString
        let prefs = UserDefaults(suiteName: key)!
        let desktop = DesktopPresentation(stateDirectory: FileManager.default.temporaryDirectory.appendingPathComponent(key),
                                          defaults: prefs, presentsWindows: false, pointerLocation: nil)
        let workspace = NSWindow(contentRect: NSRect(x: 100, y: 100, width: 960, height: 675),
                                 styleMask: [.titled, .closable, .resizable], backing: .buffered, defer: false)
        workspace.isReleasedWhenClosed = false
        defer { desktop.shutdown(); workspace.close(); prefs.removePersistentDomain(forName: key) }
        desktop.attach(window: workspace, app: app)
        desktop.enable(animated: false)
        desktop.collapse(animated: false)
        func button(_ v: NSView) -> DesktopCoreDragView? {
            if let handle = v as? DesktopCoreDragView { return handle }
            return v.subviews.compactMap { button($0) }.first
        }
        desktop.corePanel?.contentView?.layoutSubtreeIfNeeded()
        guard let panel = desktop.corePanel, let handle = panel.contentView.flatMap({ button($0) }) else {
            throw NativeError.message("Missing Duck button")
        }
        func mouse(_ type: NSEvent.EventType) -> NSEvent {
            let center = handle.convert(NSPoint(x: handle.bounds.midX, y: handle.bounds.midY), to: nil)
            return NSEvent.mouseEvent(with: type, location: center, modifierFlags: [], timestamp: 1,
                                     windowNumber: panel.windowNumber, context: nil, eventNumber: 1, clickCount: 1, pressure: 1)!
        }
        handle.mouseDown(with: mouse(.leftMouseDown))
        handle.mouseUp(with: mouse(.leftMouseUp))
        try await awaitMessenger { !web.parked }
        try check(desktop.expanded && !web.parked && duck.sample().mood == .happy,
                  "A single click wakes the parked Duck and opens the workspace")
        duck.feedback(.sleeping, audible: false)
        try await awaitMessenger { web.parked }
        duck.toggleNap()
        try await awaitMessenger { !web.parked }
        try check(!duck.resting && duck.sample().mood == .idle, "Wake menu ends a deliberate nap")
        duck.feedback(.sleeping, audible: false)
        try check(handle.accessibilityPerformPress() && !duck.resting && !desktop.expanded,
                  "An accessible press also wakes Duck and toggles the workspace")
        duck.wake(silent: true)
    }

    @MainActor
    private static func duckCanvas(_ duck: DesktopDuck) async throws {
        let capture = LaunchConfiguration.argument("--duck-capture")
        for compact in [false, true] {
            let web = DuckWebDriver()
            let view = web.make(compact: compact)
            let size = compact ? CGSize(width: 80, height: 78) : CGSize(width: 740, height: 410)
            let owner = NSWindow(contentRect: NSRect(origin: .zero, size: size), styleMask: .borderless, backing: .buffered, defer: false)
            owner.isReleasedWhenClosed = false
            owner.contentView = view
            view.frame = NSRect(origin: .zero, size: size)
            owner.alphaValue = 0
            owner.orderBack(nil)
            var failed = false
            web.update(russian: true, reduced: false, sample: { duck.sample() }, onFailure: { failed = true })
            defer { web.stop(); owner.contentView = nil; owner.orderOut(nil) }
            var ready = false
            for _ in 0..<100 {
                try await Task.sleep(for: .milliseconds(48))
                if let value = try? await view.evaluateJavaScript("!!window.PMDuck && document.querySelector('canvas').width>0") as? Bool, value {
                    ready = true; break
                }
            }
            try check(ready && !failed && !view.configuration.websiteDataStore.isPersistent, "Sandboxed WebKit loads the \(compact ? "compact" : "full") Duck")
            let data = try await view.evaluateJavaScript("""
                (()=>{let a=document.querySelector('canvas'),g=a.getContext('2d');
                   let center=g.getImageData(a.width>>1,a.height>>1,1,1).data;
                   return [g.getImageData(0,0,1,1).data[3],center[3],center[0]]})()
                """) as? [Int] ?? []
            try check(data.count == 3 && data[0] == (compact ? 0 : 255) && data[1] > 240 && data[2] > 100,
                      "Duck has a painted face and correct transparency")
            let image = try await view.takeSnapshot(configuration: nil)
            guard let data = image.tiffRepresentation, let rep = NSBitmapImageRep(data: data),
                  let pixel = rep.colorAt(x: 0, y: 0) else { throw NativeError.message("Missing native Duck snapshot") }
            try check(compact ? pixel.alphaComponent < 0.02 : pixel.alphaComponent > 0.98,
                      "WebKit compositing preserves the actual desktop alpha outside Duck")
            if let capture, let png = rep.representation(using: .png, properties: [:]) {
                try png.write(to: URL(fileURLWithPath: capture).appendingPathComponent(compact ? "duck-mini.png" : "duck-mac.png"))
            }
            if compact {
                duck.feedback(.sleeping, audible: false)
                try await awaitMessenger { web.parked }
                try check(web.parked, "Sleeping compact Duck parks its animation after tucking in")
                // DuckWindow also checks the actual eye pixels in a live AppKit loop.
                try await checkDuckWake(duck, web: web)
            }
        }
    }
}
