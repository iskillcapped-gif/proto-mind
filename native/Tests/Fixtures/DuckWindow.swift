import AppKit
import WebKit

/// The async CLI suite has no AppKit event pump. WebKit reports those pages
/// as hidden and suspends requestAnimationFrame. A dedicated process lets the
/// real compact renderer run without taking focus, audio or desktop input.
@main struct DuckWindow {
    struct Failure: Error { let message: String }

    @MainActor static func main() {
        _ = NSApplication.shared
        NSApp.setActivationPolicy(.accessory)
        Task { @MainActor in
            do {
                try await exercise()
                print("Duck window: eyes closed, then open after click, menu and scroll")
                exit(0)
            } catch {
                print("FAIL: Duck window: \(error)")
                exit(1)
            }
        }
        NSApp.run()
    }

    @MainActor private static func exercise() async throws {
        let capture = CommandLine.arguments.dropFirst().first
        let driver = DuckWebDriver(), web = driver.make(compact: true)
        let window = NSPanel(contentRect: NSRect(x: 12, y: 60, width: 80, height: 78),
                             styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.ignoresMouseEvents = true
        window.hidesOnDeactivate = false
        window.backgroundColor = .clear
        window.isOpaque = false
        window.hasShadow = false
        window.alphaValue = 0
        window.contentView = web
        window.orderBack(nil)
        defer { driver.stop(); window.contentView = nil; window.orderOut(nil) }
        let gaze = (0.15, -0.13)
        var clock = DuckBehavior(now: 0)
        var frame = clock.frame(now: 0, gaze: gaze, motion: false)
        var failed = false
        driver.update(russian: true, reduced: false, sample: { frame }, onFailure: { failed = true })

        // In this region only open pupils have a substantial dark navy area.
        // Test a ratio so both Retina and standard resolution are covered.
        let eyes = """
        (()=>{const a=document.querySelector('canvas');if(!a||!a.width)return -1;
        const w=a.width,h=a.height,px=a.getContext('2d').getImageData(0,0,w,h).data;
        let n=0;for(let y=Math.floor(.28*h);y<.57*h;y++)for(let x=Math.floor(.23*w);x<.77*w;x++){
          const i=(y*w+x)*4;
          if(px[i+3]>245&&px[i]<65&&px[i+1]<95&&px[i+2]<160)n++;
        }return n/(w*h)})()
        """
        func check(_ open: Bool, _ name: String) async throws {
            let deadline = ContinuousClock.now.advanced(by: .seconds(8))
            while !failed, ContinuousClock.now < deadline {
                try await Task.sleep(for: .milliseconds(80))
                guard driver.parked != open,
                      let ratio = try? await web.evaluateJavaScript(eyes) as? Double,
                      ratio >= 0, (ratio > 0.006) == open else { continue }
                if let capture, let tiff = try await web.takeSnapshot(configuration: nil).tiffRepresentation,
                   let png = NSBitmapImageRep(data: tiff)?.representation(using: .png, properties: [:]) {
                    try png.write(to: URL(fileURLWithPath: capture).appendingPathComponent(name + ".png"))
                }
                return
            }
            throw Failure(message: "Unexpected eye pixels during " + name)
        }

        try await check(true, "awake")
        for (i, name) in ["clicked", "menu", "scroll"].enumerated() {
            let now = Double(i+1) * 700
            if name != "scroll" { clock.action(.sleeping, now: now) }
            frame = clock.frame(now: now, gaze: gaze, motion: false)
            try await check(false, "asleep-" + name)
            if name != "scroll" { clock.action(name == "clicked" ? .happy : .idle, now: now + 1) }
            frame = clock.frame(now: now + 1, gaze: gaze, motion: false, scrollIdle: name == "scroll" ? 0.03 : nil)
            try await Task.sleep(for: .milliseconds(950))
            try await check(true, name)
        }
    }
}
