import AppKit
import WebKit

/// All coordinates in the planner are global AppKit points. Only the panel
/// origin changes. The cube, input cursor and workspace layout stay untouched.
struct DuckTrail {
    static let size = CGSize(width: 106, height: 112)

    struct Screen {
        let frame: CGRect
        let usable: CGRect
        var inset: CGRect {
            let dx = min(usable.width / 2, DuckTrail.size.width / 2 + 7)
            let dy = min(usable.height / 2, DuckTrail.size.height / 2 + 6)
            return CGRect(x: usable.minX + dx, y: usable.minY + dy,
                          width: max(0, usable.width - dx * 2), height: max(0, usable.height - dy * 2))
        }
        func fit(_ p: CGPoint) -> CGPoint {
            let r = inset
            return CGPoint(x: min(r.maxX, max(r.minX, p.x)), y: min(r.maxY, max(r.minY, p.y)))
        }
    }

    struct Focus {
        let request: String
        let point: CGPoint
        let until: Double
    }

    private struct Leg {
        let start: CGPoint
        let end: CGPoint
        let time: Double
        let duration: Double
        let phase: Double
        let turns: Double
        let height: Double
        let flight: Double
        let face: Double
        let skate: Bool
    }

    private(set) var center: CGPoint?
    private(set) var focus: Focus?
    private(set) var stride = DuckStride()
    private var leg: Leg?
    private var lastScreen: CGRect?
    private var nextWalk = 0.0
    private var exploring = false
    private var following = false
    private var goHome = false
    private var nextRide = true
    private var landings = 0
    private var restUntil = 0.0
    private(set) var arrival: DuckGesture?
    private static let interludes: [DuckGesture] = [.wave, .tracks, .bubble, .tail, .ruffle, .dance, .heart, .firefly]
    var moving: Bool { leg != nil }
    var destination: CGPoint? { leg?.end ?? center }

    static func distance(_ a: CGPoint, _ b: CGPoint) -> Double { hypot(a.x-b.x, a.y-b.y) }
    private static func footprint(_ point: CGPoint) -> CGRect {
        CGRect(x: point.x - size.width/2, y: point.y - size.height/2, width: size.width, height: size.height)
    }

    /// Prefer the near side, below the action, without covering the control,
    /// Stop, the core buttons, or the user's pointer. Try all four edges.
    static func beside(_ point: CGPoint, on screen: Screen, from: CGPoint?,
                       avoiding obstacles: [CGRect], pointer: CGPoint) -> CGPoint {
        let offsets: [(Double, Double)] = [
            (-106,-34), (106,-34), (-106,40), (106,40), (0,-112), (0,112),
            (-95,-99), (95,-99), (-95,99), (95,99),
            (-139,0), (139,0), (0,-133), (0,133)
        ]
        var result = screen.fit(point)
        var best = Double.infinity
        func consider(_ candidate: CGPoint, bias: Double) {
            let p = screen.fit(candidate)
            let area = footprint(p).insetBy(dx: -8, dy: -8)
            let gap = distance(p, point)
            var score = bias + abs(gap - 110)
            if let from { score += distance(from,p) * 0.12 }
            if gap < 92 || area.contains(point) { score += 50_000 }
            if obstacles.contains(where: { $0.intersects(area) }) { score += 5_000 }
            if area.contains(pointer) { score += 1_000 }
            if score < best { best = score; result = p }
        }
        for (i, offset) in offsets.enumerated() {
            consider(CGPoint(x: point.x + offset.0, y: point.y + offset.1), bias: Double(i) * 3)
        }
        if best >= 1000 {
            // At screen corners every nearby candidate can clamp inside
            // the cube. Try the edges just beyond its clearance as well.
            let r = screen.inset
            var xs = [point.x, point.x-106, point.x+106, r.minX, r.maxX]
            var ys = [point.y, point.y-112, point.y+112, r.minY, r.maxY]
            for o in obstacles {
                xs += [o.minX-size.width/2-14, o.maxX+size.width/2+14]
                ys += [o.minY-size.height/2-14, o.maxY+size.height/2+14]
            }
            for x in xs { for y in ys { consider(CGPoint(x:x, y:y), bias: 50) } }
        }
        return result
    }

    mutating func attend(_ p: CGPoint, request: String, time: Double) {
        guard !request.isEmpty, p.x.isFinite, p.y.isFinite else { return }
        focus = Focus(request: request, point: p, until: time + 4.2)
    }
    mutating func stop(request: String) {
        guard focus?.request == request else { return }
        focus = nil
    }
    mutating func recall(time: Double) {
        focus = nil; goHome = true; nextWalk = time + 25
    }

    private mutating func move(to p: CGPoint, time: Double, quick: Bool, reduced: Bool) {
        guard let start = center else { center = p; return }
        let d = Self.distance(start,p)
        if reduced || d < 1.5 {
            center = p; leg = nil; stride = DuckStride(); return
        }
        if let leg, Self.distance(leg.end,p) < 2 { return }
        let duration = quick ? min(1.02, 0.22 + d/1150) : min(4.8, 0.38 + d/152)
        // Only long, level strolls can use the board. A work target always
        // uses the normal direct path and preempts any little performance.
        let level = !quick && d >= 280 && abs(p.y-start.y) < 5
        let skate = level && nextRide
        if level { nextRide.toggle() }
        let airborne = min(1, max(0, (d/duration-215)/290))
        let arc = min(82, d * 0.11) * airborne
        leg = Leg(start: start, end: p, time: time, duration: duration, phase: stride.stride,
                  turns: min(d/72, duration*2.25), height: arc, flight: airborne,
                  face: (p.x-start.x)/d, skate: skate)
    }

    private mutating func advance(_ time: Double, reduced: Bool, on screen: Screen) {
        guard let leg else { return }
        let t = min(1, max(0, (time-leg.time)/leg.duration))
        if t >= 1 || reduced {
            center = screen.fit(leg.end); self.leg = nil; stride = DuckStride(); return
        }
        // Short acceleration and landing ramps keep foot speed even mid-walk.
        let edge = 0.16
        let ramp = min(t, 1-t)
        let progress = ramp < edge ? ramp*ramp/(2*edge) : ramp-edge/2
        let u = t <= 0.5 ? progress/(1-edge) : 1-progress/(1-edge)
        let pace = min(1, ramp/edge)
        center = screen.fit(CGPoint(x: leg.start.x+(leg.end.x-leg.start.x)*u,
                                    y: leg.start.y+(leg.end.y-leg.start.y)*u+leg.height*4*u*(1-u)))
        stride = DuckStride(stride: leg.phase+u*leg.turns*2*Double.pi,
                            pace: pace, flight: leg.flight*pace, face: leg.face, ride: leg.skate ? pace : 0)
    }

    /// No itinerary or delayed clicks. A newer action replaces the old target.
    /// A visit to a separate display starts at that display's nearest safe edge.
    mutating func update(time: Double, screens: [Screen], core: CGRect?, pointer: CGPoint,
                         idle: Bool, resting: Bool, wander: Bool, reduced: Bool, performing: Bool = false,
                         roll: () -> Double = { Double.random(in: 0..<1) }) {
        if let focus, time >= focus.until || resting || !screens.contains(where: { $0.frame.contains(focus.point) }) {
            self.focus = nil
        }
        let anchor = core.map { CGPoint(x: $0.midX, y: $0.midY) }
        let homeScreen = anchor.flatMap { a in screens.first { $0.frame.contains(a) } } ?? screens.first
        let targetScreen = focus.flatMap { f in screens.first { $0.frame.contains(f.point) } }
        guard let screen = targetScreen ?? homeScreen else { self = DuckTrail(); return }
        let r = screen.inset
        let avoid = core.map { [$0] } ?? []
        let home: CGPoint
        if let anchor, screen.frame.contains(anchor) {
            home = Self.beside(anchor, on: screen, from: nil, avoiding: avoid, pointer: anchor)
        } else { home = CGPoint(x: r.maxX, y: r.minY) }
        let changed = lastScreen != screen.usable
        if changed {
            lastScreen = screen.usable
            center = center.map(screen.fit) ?? home
            nextWalk = time + 1.5
            leg = nil; stride = DuckStride(); exploring = false
        }
        let onStroll = exploring && moving
        advance(time, reduced: reduced, on: screen)
        guard let point = center else { return }
        let free = idle && wander && !reduced && !resting && !performing && focus == nil && !goHome
        if !free || changed || time >= restUntil { arrival = nil }
        if onStroll && !moving && free {
            if landings % 2 == 0 {
                arrival = Self.interludes[(landings / 2) % Self.interludes.count]
                restUntil = time + DuckRhythm.duration
            }
            landings += 1
        }
        if resting {
            leg = nil; stride = DuckStride(); goHome = false
            nextWalk = time+8; return
        }
        if let focus {
            // Once she has a good view of a cluster of controls, let her
            // simply turn her head. Tiny corrections shouldn't cause a zigzag.
            if let spot = destination {
                let distance = Self.distance(spot,focus.point)
                if following && !changed && (94...158).contains(distance)
                    && !avoid.contains(where: { $0.intersects(Self.footprint(spot)) }) { return }
            }
            let target = Self.beside(focus.point, on: screen, from: point, avoiding: avoid, pointer: pointer)
            move(to: target,time: time,quick: true,reduced: reduced)
            exploring = false; following = true; goHome = false
            return
        }
        let allowed = idle && wander && !reduced
        if performing && allowed && !goHome && !following &&
            !avoid.contains(where: { $0.intersects(Self.footprint(point)) }) {
            leg = nil; stride = DuckStride()
            nextWalk = max(nextWalk, time+5)
            return
        }
        if following || goHome || (exploring && !allowed) || changed ||
            (!exploring && Self.distance(destination ?? point,home) > 2) ||
            avoid.contains(where: { $0.intersects(Self.footprint(destination ?? point)) }) {
            arrival = nil
            move(to: home, time: time, quick: true, reduced: reduced)
            if following || exploring { nextWalk = time + 12 }
            following = false; exploring = false; goHome = false
        }
        if !allowed { nextWalk = max(nextWalk, time+5); return }
        guard time >= nextWalk, leg == nil, arrival == nil else { return }
        nextWalk = time + 19 + 20*roll()
        // Stay on the perimeter, never set up camp in the middle of a document.
        let edgeY = r.minY
        let nearestEdge = point.x < r.midX ? r.minX : r.maxX
        for _ in 0..<6 {
            let distance = 160 + 380*roll()
            let direction = roll() < 0.5 ? -1.0 : 1.0
            var next = screen.fit(CGPoint(x: point.x + direction*distance, y: edgeY))
            if point.y > edgeY + 126 {
                next = screen.fit(CGPoint(x: nearestEdge, y: max(edgeY,point.y-distance)))
            }
            guard Self.distance(point,next) > 98, Self.distance(pointer,next) > 125,
                  !avoid.contains(where: { $0.intersects(Self.footprint(next)) }) else { continue }
            exploring = true
            move(to: next, time: time, quick: abs(point.y-next.y) > 130, reduced: false)
            break
        }
    }
}

/// An inert illustration. Even WebKit's own subviews can never take the
/// responder chain or receive a click intended for the work underneath.
@MainActor
final class DuckWalkPanel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
    init() {
        super.init(contentRect: CGRect(origin: .zero, size: DuckTrail.size),
                   styleMask: [.nonactivatingPanel, .borderless], backing: .buffered, defer: false)
        animationBehavior = .none
        isReleasedWhenClosed = false
        isRestorable = false
        isExcludedFromWindowsMenu = true
        hidesOnDeactivate = false
        ignoresMouseEvents = true
        acceptsMouseMovedEvents = false
        becomesKeyOnlyIfNeeded = true
        isOpaque = false
        hasShadow = false
        backgroundColor = .clear
        // The workspace brings the core to the front on each hover. If Duck
        // shares that level, she can fall behind the workspace and the
        // accessibility client can select her inert window instead of the core.
        // Keep one level above the workspace, below modal panels and menus.
        level = NSWindow.Level(rawValue: NSWindow.Level.floating.rawValue + 1)
        collectionBehavior = DesktopWindowPolicy.floating.union(.ignoresCycle)
        setAccessibilityElement(false)
    }
}

@MainActor
final class DuckWalk {
    private weak var duck: DesktopDuck?
    let panel = DuckWalkPanel()
    private let driver = DuckWebDriver()
    private var timer: Timer?
    private var idle = true
    private var performing = false
    private var reduced = false
    private(set) var trail = DuckTrail()
    private var time: Double { ProcessInfo.processInfo.systemUptime }

    init(_ duck: DesktopDuck) {
        self.duck = duck
        let surface = driver.make(compact: true)
        surface.setAccessibilityElement(false)
        panel.contentView = surface
        driver.stride = { [weak self] in self?.trail.stride ?? DuckStride() }
        tick()
    }

    func stop() {
        timer?.invalidate(); timer = nil
        driver.stop()
        panel.orderOut(nil)
        panel.contentView = nil
        duck = nil
        trail = DuckTrail()
    }
    deinit { timer?.invalidate() }

    func attend(_ point: CGPoint, request: String) {
        guard point.x.isFinite, point.y.isFinite,
              NSScreen.screens.contains(where: { $0.frame.contains(point) }) else { return }
        trail.attend(point, request: request, time: time)
        tick()
    }
    func release(_ request: String) {
        trail.stop(request: request)
    }
    func recall() {
        trail.recall(time: time)
        tick()
    }
    private func pose() -> DuckFrame {
        guard let duck else { return DuckFrame() }
        var frame = duck.sample()
        idle = frame.mood == .idle && frame.jobs == 0
        performing = frame.gesture != nil
        if idle && !performing && trail.focus == nil && !trail.moving {
            frame.gesture = trail.arrival
        }
        if let p = trail.center {
            let aim = trail.focus?.point ?? (trail.moving ? trail.destination : nil) ?? NSEvent.mouseLocation
            let span = trail.focus == nil ? 168.0 : 96.0
            frame.x = tanh((aim.x-p.x)/span)
            frame.y = tanh((p.y+10-aim.y)/span)
        }
        return frame
    }
    private func pace(_ interval: Double) {
        guard timer?.timeInterval != interval else { return }
        timer?.invalidate()
        let next = Timer(timeInterval: interval, repeats: true) { [weak self] timer in
            MainActor.assumeIsolated {
                guard let self else { timer.invalidate(); return }
                self.tick()
            }
        }
        next.tolerance = interval * 0.12
        RunLoop.main.add(next, forMode: .common)
        timer = next
    }
    private func tick() {
        guard let duck, let app = duck.app, duck.canTravel else { return }
        guard !NSApp.isHidden else { pace(0.18); return }
        let core = app.desktop.corePanel.flatMap { $0.isVisible ? $0.frame : nil }
        let screens = NSScreen.screens.map { DuckTrail.Screen(frame: $0.frame, usable: $0.visibleFrame) }
        reduced = NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
        let pointer = NSEvent.mouseLocation
        trail.update(time: time, screens: screens, core: core, pointer: pointer,
                     idle: idle && !app.liveVoice.inCall, resting: duck.resting,
                     wander: duck.wander, reduced: reduced, performing: performing)
        guard let p = trail.center else { panel.orderOut(nil); pace(0.18); return }
        let origin = CGPoint(x: (p.x-DuckTrail.size.width/2).rounded(), y: (p.y-DuckTrail.size.height/2).rounded())
        if panel.frame.origin != origin { panel.setFrameOrigin(origin) }
        if !panel.isVisible { panel.orderFrontRegardless() }
        // Don't obscure a human pointing at a control under Duck.
        let passingCore = core?.intersects(panel.frame) == true
        let alpha: CGFloat = passingCore || panel.frame.insetBy(dx: -3, dy: -3).contains(pointer) ? 0.22 : 1
        if panel.alphaValue != alpha { panel.alphaValue = alpha }
        driver.update(russian: L10n.language.rawValue == "ru", reduced: reduced,
                      sample: { [weak self] in self?.pose() ?? DuckFrame() },
                      onFailure: { [weak duck] in duck?.setWalking(false) })
        pace(trail.moving ? 1/60.0 : duck.resting ? 0.24 : 0.10)
    }
}

/// Only consumes positions from PM's existing, turn-authorized tool previews.
/// No extra screenshot, accessibility lookup or global input hook.
extension DuckWalk {
    static func appKit(_ quartz: CGPoint) -> CGPoint {
        CGPoint(x: quartz.x, y: CGDisplayBounds(CGMainDisplayID()).height - quartz.y)
    }
    static func point(in view: NSView, marker: CGPoint) -> CGPoint? {
        guard (0...1).contains(marker.x), (0...1).contains(marker.y),
              let window = view.window, window.isVisible, window.isOnActiveSpace,
              !window.isMiniaturized, !view.isHiddenOrHasHiddenAncestor,
              !view.bounds.isEmpty else { return nil }
        let local = CGPoint(x: view.bounds.minX + marker.x*view.bounds.width,
                            y: view.bounds.minY + (view.isFlipped ? marker.y : 1-marker.y)*view.bounds.height)
        guard view.visibleRect.contains(local) else { return nil }
        return window.convertPoint(toScreen: view.convert(local, to: nil))
    }

    /// CUA click pixels are relative to its previous screenshot. A point
    /// without a matching viewport is not a global desktop coordinate.
    static func target(windows: [CGRect], pixels: CGRect?, marker: CGPoint?) -> CGPoint? {
        guard let first = windows.first else { return nil }
        if let pixels, let marker, (0...1).contains(marker.x), (0...1).contains(marker.y),
           pixels.width > 0, pixels.height > 0 {
            let matches = windows.filter { r in
                // The signed helper may send a downsampled or Retina image.
                let ratio = pixels.width * r.height / (pixels.height * r.width)
                return ratio.isFinite && abs(1-ratio) < 0.008
            }
            if matches.count == 1, let window = matches.first {
                return CGPoint(x: window.minX + marker.x*window.width, y: window.minY + marker.y*window.height)
            }
        }
        // Keyboard and accessibility actions have no screen point. Watch
        // from the outer edge of the foremost matching window.
        return CGPoint(x: first.maxX - 18, y: first.maxY - 28)
    }

    func codex(_ item: ActionPreview.Item, request: String) {
        guard case .codex(let name) = item.source, !item.failed,
              item.action != .inspect, item.action != .wait else { return }
        let windows = ComputerUseController.duckWindows(for: name)
        guard let point = Self.target(windows: windows, pixels: item.frame?.pixels, marker: item.marker) else { return }
        attend(Self.appKit(point), request: request)
    }
    func computer(_ point: CGPoint?, mapping: ComputerCapture?, request: String) {
        if let point { attend(Self.appKit(point), request: request) }
        else if let mapping, mapping.pid != nil {
            let edge = CGPoint(x: mapping.originX + Double(mapping.width)*mapping.pointsPerPixel - 18,
                               y: mapping.originY + Double(mapping.height)*mapping.pointsPerPixel - 28)
            attend(Self.appKit(edge), request: request)
        }
    }
}
