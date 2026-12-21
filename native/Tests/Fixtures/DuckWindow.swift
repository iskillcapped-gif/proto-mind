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
        // A real WebKit canvas must alternate feet even when the mood,
        // gaze and voice level stay unchanged between steps.
        if !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion {
            var step = DuckStride(stride: .pi/2, pace: 1, flight: 0, face: 1)
            driver.stride = { step }
            let feet = """
            (()=>{const a=document.querySelector('canvas'),w=a.width,h=a.height,
            p=a.getContext('2d').getImageData(0,0,w,h).data;
            let l=0,r=0;
            for(let y=Math.floor(.82*h);y<h;y++)for(let x=0;x<w;x++){
              const i=(y*w+x)*4;
              if(p[i+3]>150&&p[i]>175&&p[i+1]<168&&p[i+2]<70){
                if(x<w/2)l=Math.max(l,y);else r=Math.max(r,y)
              }
            }return (l-r)/h})()
            """
            func separation() async throws -> Double {
                try await Task.sleep(for: .milliseconds(480))
                return (try await web.evaluateJavaScript(feet) as? Double) ?? 0
            }
            let left = try await separation()
            try await check(true, "step-left")
            step.stride = .pi * 1.5
            let right = try await separation()
            try await check(true, "step-right")
            guard left < -0.023 && right > 0.023 else {
                throw Failure(message: "Waddle contacts did not alternate: \(left), \(right)")
            }
            step.flight = 1
            try await Task.sleep(for: .milliseconds(470))
            try await check(true, "flight")
            driver.stride = nil
        }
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
