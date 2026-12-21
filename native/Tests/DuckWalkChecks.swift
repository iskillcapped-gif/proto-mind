import AppKit
import WebKit

extension NativeChecks {
    @MainActor static func duckWalkChecks(_ duck: DesktopDuck, state: URL, defaults: UserDefaults) throws {
        typealias Screen = DuckTrail.Screen
        let main = Screen(frame: CGRect(x: 0,y: 0,width: 1440,height: 920),
                          usable: CGRect(x: 0,y: 70,width: 1440,height: 810))
        let external = Screen(frame: CGRect(x: -1280,y: 420,width: 1280,height: 800),
                              usable: CGRect(x: -1240,y: 420,width: 1240,height: 766))
        let core = CGRect(x: 1240,y: 460,width: 136,height: 124)
        let cursor = CGPoint(x: 230, y: 512)
        var skater = DuckTrail()
        func skateTick(_ time: Double, reduced: Bool = false, performing: Bool = false) {
            skater.update(time: time, screens: [main], core: nil, pointer: cursor, idle: true, resting: false,
                          wander: true, reduced: reduced, performing: performing, roll: { 0.4 })
        }
        skateTick(0); skateTick(1.8); skateTick(2.6)
        try check(skater.stride.ride > 0.9 && skater.stride.flight == 0, "Duck rides a board on the long, level stroll")
        skateTick(5)
        try check(!skater.moving && skater.arrival == .wave, "Duck waves after arriving at the screen edge")
        skateTick(5.5, performing:true)
        try check(skater.arrival == nil && !skater.moving, "A selected performance preempts an automatic wave")
        skater.attend(cursor,request:"action",time:5.7)
        skateTick(5.7);skateTick(5.9)
        try check(skater.stride.ride == 0 && skater.arrival == nil && skater.focus != nil, "A task cancels both the board and the performance")
        skateTick(6.1,reduced:true)
        try check(!skater.moving && skater.arrival == nil && skater.stride.ride == 0, "Reduce Motion cancels the whole walk")
        var plan = DuckTrail()
        func tick(_ t: Double, _ idle: Bool = true, wander: Bool = true,
                  asleep: Bool = false, reduced: Bool = false, monitors: [Screen]? = nil) {
            plan.update(time: t, screens: monitors ?? [main, external], core: core, pointer: cursor, idle: idle,
                        resting: asleep, wander: wander, reduced: reduced, roll: { 0.25 })
        }
        tick(0)
        guard let home = plan.center else { throw NativeError.message("Duck has no home position") }
        try check(main.fit(home) == home && !core.insetBy(dx:-53,dy:-56).contains(home),
                  "The walker starts outside the fixed core, menu bar and Dock")
        tick(1.6); tick(1.9)
        try check(plan.moving && plan.center != home && plan.stride.pace > 0, "Waddling starts automatically in explore mode")
        let p = CGPoint(x: 190,y: 390)
        plan.attend(p, request: "voice", time: 1.9)
        tick(1.9,false); tick(2.2,false)
        try check(plan.stride.flight > 0 && plan.stride.face < 0, "A distant action interrupts the idle leg and takes flight")
        tick(3.1,false)
        let first = plan.center!
        try check((92...158).contains(DuckTrail.distance(first,p)) && !plan.moving,
                  "Arriving leaves the actual control clear")
        plan.attend(CGPoint(x: p.x+3,y: p.y), request: "typed", time: 3.2)
        plan.stop(request:"voice")
        tick(3.3,false)
        try check(plan.focus?.request == "typed" && !plan.moving && plan.center == first,
                  "An old task cannot recall a newer task, nearby actions only change gaze")
        plan.attend(CGPoint(x: -712,y: 1050), request: "second", time: 3.4)
        tick(3.41,false)
        try check(external.fit(plan.center!) == plan.center && external.fit(plan.destination!) == plan.destination,
                  "A display above and to the left uses its own visible frame")
        tick(3.45,false,monitors:[main])
        try check(plan.focus == nil && main.fit(plan.center!) == plan.center,
                  "Unplugging a monitor drops its target and recovers the actor")
        tick(6); tick(45,wander:false)
        try check(plan.center == home && !plan.moving, "Follow-only waits beside the cube")
        plan.attend(CGPoint(x: Double.nan, y: 0),request:"bad",time:45)
        try check(plan.focus == nil, "Invalid geometry is ignored")
        plan.attend(p,request:"brief",time: 46)
        tick(46,false,wander:false,reduced:true)
        try check(!plan.moving && plan.stride.pace == 0 && plan.center != home,
                  "Reduced motion preserves task targeting with no animation")
        tick(51,reduced:true)
        try check(plan.focus == nil && !plan.moving && plan.center == home, "Old positions expire")
        tick(91,asleep:true); tick(120,asleep:true)
        try check(!plan.moving && plan.center == home, "Sleeping cannot trigger spontaneous movement")
        tick(150); tick(150.3); plan.recall(time: 150.4); tick(150.4); tick(153)
        try check(!plan.moving && plan.center == home, "Recall interrupts a stroll without changing the cube")
        for r in [main,external] {
            for x in [r.frame.minX+1,r.frame.midX,r.frame.maxX-1] {
                for y in [r.frame.minY+1,r.frame.midY,r.frame.maxY-1] {
                    let aim = CGPoint(x:x,y:y)
                    let spot = DuckTrail.beside(aim,on:r,from:home,avoiding:[core],pointer:aim)
                    try check(r.fit(spot) == spot && DuckTrail.distance(aim,spot)>=92,
                              "Action near a screen boundary remains visible")
                }
            }
        }
        for x in [1.0, 1439.0] {
            for y in [71.0,879.0] {
                let aim = CGPoint(x:x,y:y)
                let cornerCube = CGRect(x:x==1 ? 46 : 1258,y:y==71 ? 70 : 756,width:136,height:124)
                let spot = DuckTrail.beside(aim,on:main,from:home,avoiding:[cornerCube],pointer:aim)
                try check(!cornerCube.insetBy(dx:-53,dy:-56).contains(spot) &&
                          DuckTrail.distance(spot,aim)>=92 && main.fit(spot) == spot,
                          "Corner landing keeps both the cube and the target visible")
            }
        }
        let win = CGRect(x:-600,y:70,width:500,height:300)
        let pixels = CGRect(x:0,y:0,width:1000,height:600)
        let hint = CGPoint(x:0.6,y:0.25)
        try check(DuckWalk.target(windows:[win],pixels:pixels,marker:hint) == CGPoint(x:-300,y:145),
                  "Retina preview coordinates are window-relative")
        let edge = CGPoint(x:win.maxX-18,y:win.maxY-28)
        try check(DuckWalk.target(windows:[win],pixels:pixels,marker:nil) == edge &&
                  DuckWalk.target(windows:[win,win],pixels:pixels,marker:hint) == edge &&
                  DuckWalk.target(windows:[],pixels:pixels,marker:hint) == nil,
                  "No precise click invented for an element index or ambiguous window")
        try check(!duck.walking && duck.wander && duck.walk == nil, "No overlay or timer on a new profile")
        duck.attachWalk()
        duck.setWander(false)
        duck.setWalking(true)
        defer { duck.setWalking(false); duck.setWander(true) }
        guard let walker = duck.walk else { throw NativeError.message("Missing walk panel") }
        let panel = walker.panel
        try check(!duck.onDesktop && duck.present && !panel.canBecomeKey && !panel.canBecomeMain &&
                  panel.ignoresMouseEvents && panel.styleMask.contains(.nonactivatingPanel) &&
                  panel.collectionBehavior.contains(.ignoresCycle) && panel.contentView is WKWebView,
                  "A transparent inert canvas cannot take focus or mouse clicks")
        try check(panel.level.rawValue > NSWindow.Level.floating.rawValue &&
                  panel.level.rawValue < NSWindow.Level.modalPanel.rawValue,
                  "The walking surface stays above the core but below modal panels")
        let saved = DesktopDuck(profile:state, defaults:defaults)
        try check(saved.walking && !saved.wander && saved.style == .cube && saved.walk == nil,
                  "Profile restores choices independently of the core, waits for attachment")
        saved.shutdown()
        if let screen = NSScreen.screens.first {
            let point = CGPoint(x: screen.visibleFrame.midX, y: screen.visibleFrame.midY)
            walker.computer(DuckWalk.appKit(point),mapping:nil,request:"active")
            try check(walker.trail.focus?.point == point, "Quartz and AppKit agree on the on-screen target")
            walker.release("active")
            try check(walker.trail.focus == nil, "Stop clears the live position")
        }
        let lease = UUID()
        duck.depart(to:"Disposable iPad",lease:lease)
        try check(duck.walk == nil && !panel.isVisible && !duck.onDesktop && duck.walking,
                  "The tablet suspends and removes the desktop overlay")
        duck.returnHome(UUID())
        try check(duck.walk == nil, "A different lease cannot duplicate Duck")
        duck.returnHome(lease)
        try check(duck.walk != nil && !duck.onDesktop, "Return restores the previous walking mode")
    }
}
