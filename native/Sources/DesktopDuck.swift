import AppKit
import SwiftUI

enum DesktopCharacter: String, CaseIterable {
    case cube, sphere, duck
    var title: String {
        switch self {
        case .cube: return L10n.pick("Куб", "Cube")
        case .sphere: return L10n.pick("Сфера", "Orb")
        case .duck: return L10n.pick("Уточка", "Duck")
        }
    }
}

extension DuckSound {
    var title: String {
        switch self {
        case .silent: return L10n.pick("Тихо", "Silent")
        case .chirp: return L10n.pick("Писк", "Chirps")
        case .voice: return L10n.pick("Голос", "Voice")
        }
    }
}

/// The desktop owns the behavior even while the picture is on a tablet.
/// Sampling is demand-driven. Ordinary cube users have no pointer tracking here.
@MainActor
final class DesktopDuck: ObservableObject {
    weak var app: AppModel?
    private let defaults: UserDefaults
    private let key: String
    private let player = DuckVoice()
    private var behavior = DuckBehavior()
    private var pointer: CGPoint?
    private var nextInputSample: Double = 0
    private var night = false
    private var observers: [NSObjectProtocol] = []
    private var walkAttached = false
    private(set) var walk: DuckWalk?
    private var blocked = false
    private var closed = false
    private var lastVoice: DuckMood?
    private var lastQuestion = false
    private var lastCue: Double = -100
    private var localPet: (point: CGPoint, until: Double)?
    private var transfer: UUID?
    private var bubble: NSPanel?
    private var bubbleTask: Task<Void, Never>?
    @Published private(set) var tablet: String?
    @Published private(set) var style: DesktopCharacter
    @Published private(set) var sound: DuckSound
    @Published private(set) var bedtime: Bool
    @Published private(set) var resting = false
    @Published private(set) var walking: Bool
    @Published private(set) var wander: Bool
    @Published private(set) var holidayHat: Bool
    var present: Bool { style == .duck || tablet != nil || walking }
    var onDesktop: Bool { style == .duck && tablet == nil && !walking }
    private var bubbleAnchor: NSPanel? { walk?.panel ?? (onDesktop ? app?.desktop.corePanel : nil) }
    var canTravel: Bool { !blocked && !closed }
    private var now: Double { ProcessInfo.processInfo.systemUptime }

    init(profile: URL, defaults: UserDefaults) {
        self.defaults = defaults
        key = NativeUIPreference.key("duck", stateDirectory: profile)
        style = DesktopCharacter(rawValue: defaults.string(forKey: key) ?? "") ?? .cube
        sound = DuckSound(rawValue: defaults.string(forKey: key + ".sound") ?? "") ?? .silent
        walking = defaults.bool(forKey: key + ".walking")
        wander = defaults.object(forKey: key + ".wander") as? Bool ?? true
        holidayHat = defaults.object(forKey: key + ".hat") as? Bool ?? DuckRhythm.hatSeason()
        bedtime = defaults.object(forKey: key + ".bedtime") as? Bool ?? true
        let center = NSWorkspace.shared.notificationCenter
        for name in [NSWorkspace.sessionDidResignActiveNotification, NSWorkspace.screensDidSleepNotification,
                     NSWorkspace.sessionDidBecomeActiveNotification, NSWorkspace.screensDidWakeNotification] {
            observers.append(center.addObserver(forName: name, object: nil, queue: .main) { [weak self] note in
                MainActor.assumeIsolated {
                    guard let self else { return }
                    self.blocked = note.name == NSWorkspace.sessionDidResignActiveNotification || note.name == NSWorkspace.screensDidSleepNotification
                    if self.blocked { self.player.stop(); self.clearBubble(); self.returnHome() }
                    else {
                        self.behavior.activity(at: self.now)
                        self.nextInputSample = 0
                        self.pointer = nil
                    }
                    self.syncWalk()
                }
            })
        }
    }
    deinit {
        for token in observers { NSWorkspace.shared.notificationCenter.removeObserver(token) }
    }

    func attachWalk() { walkAttached = true; syncWalk() }

    private func syncWalk() {
        guard walkAttached, walking, canTravel, tablet == nil, app != nil else {
            walk?.stop(); walk = nil
            return
        }
        if walk == nil { walk = DuckWalk(self) }
    }

    func setHolidayHat(_ value: Bool) {
        guard holidayHat != value else { return }
        defaults.set(value, forKey: key + ".hat")
        holidayHat = value
    }

    func setWalking(_ value: Bool) {
        guard walking != value else { return }
        clearBubble()
        defaults.set(value, forKey: key + ".walking")
        walking = value
        if tablet == nil {
            if value { wake(silent: true) }
            else if style != .duck { player.stop() }
        }
        syncWalk()
    }

    func setWander(_ value: Bool) {
        guard value != wander else { return }
        defaults.set(value, forKey: key + ".wander")
        wander = value
    }

    func setStyle(_ value: DesktopCharacter) {
        guard value != style else { return }
        defaults.set(value.rawValue, forKey: key)
        style = value
        if value != .duck && !walking { player.stop(); clearBubble() }
        else { wake(silent: true) }
    }
    func setBedtime(_ value: Bool) {
        defaults.set(value, forKey: key + ".bedtime")
        bedtime = value
    }
    func setSound(_ value: DuckSound) {
        player.stop()
        defaults.set(value.rawValue, forKey: key + ".sound")
        sound = value
    }

    func depart(to name: String, lease: UUID) {
        player.stop(); clearBubble()
        transfer = lease
        tablet = name
        syncWalk()
        behavior.action(.idle, now: now)
        resting = false
    }
    func owns(_ lease: UUID) -> Bool { canTravel && transfer == lease }
    func returnHome(_ lease: UUID? = nil) {
        guard transfer != nil, lease == nil || transfer == lease else { return }
        transfer = nil; tablet = nil; pointer = nil
        wake(silent: true)
        syncWalk()
    }
    func shutdown() {
        closed = true; player.stop(); clearBubble(); returnHome(); syncWalk()
        app = nil
    }

    private func clearBubble() {
        bubbleTask?.cancel(); bubbleTask = nil
        if let bubble {
            bubble.parent?.removeChildWindow(bubble)
            bubble.orderOut(nil)
            self.bubble = nil
        }
    }
    private func nightBubble() {
        guard bubbleAnchor?.isVisible == true else { return }
        bubbleTask = Task { @MainActor [weak self] in
            do { try await Task.sleep(for: .milliseconds(2390)) } catch { return }
            guard let self, self.canTravel, self.resting,
                  let app = self.app, !app.liveVoice.inCall,
                  let core = self.bubbleAnchor, core.isVisible else { return }
            let content = NSHostingView(rootView:
                Text(L10n.pick("Брат… Мы же договорились спать.", "Bro… We agreed to go to bed."))
                    .font(.system(size: 14, weight: .medium)).padding(.horizontal, 15).padding(.vertical, 11)
                    .background(.thickMaterial, in: RoundedRectangle(cornerRadius: 17)))
            let size = content.fittingSize
            let screen = core.screen?.visibleFrame ?? DesktopGeometry.screen(for: core.frame, screens: NSScreen.screens.map(\.visibleFrame))
            var r = CGRect(x: core.frame.midX + (self.walk == nil ? 22 : 0) - size.width/2, y: core.frame.maxY + 5, width: size.width, height: size.height)
            if r.maxY > screen.maxY { r.origin.y = core.frame.minY - size.height - 5 }
            let panel = NSPanel(contentRect: DesktopGeometry.fit(r, within: screen), styleMask: [.nonactivatingPanel, .borderless],
                                backing: .buffered, defer: false)
            panel.isReleasedWhenClosed = false; panel.hidesOnDeactivate = false
            panel.backgroundColor = .clear; panel.isOpaque = false; panel.hasShadow = false
            panel.ignoresMouseEvents = true; panel.level = .floating
            panel.collectionBehavior = DesktopWindowPolicy.floating.union(.ignoresCycle)
            panel.contentView = content
            self.bubble = panel
            core.addChildWindow(panel, ordered: .above)
            panel.orderFrontRegardless()
            do { try await Task.sleep(for: .milliseconds(5840)) } catch { return }
            self.clearBubble()
        }
    }

    func feedback(_ mood: DuckMood, audible: Bool = true) {
        let time = now
        clearBubble()
        behavior.action(mood, now: time)
        resting = behavior.resting
        if mood == .night { nightBubble() }
        if mood == .sleeping || mood == .night { player.stop() }
        guard !closed, !blocked, audible, sound != .silent, tablet == nil, let app,
              !app.liveVoice.inCall, app.responseReader.current == nil, !app.dictation.active, time - lastCue > 0.75 else { return }
        lastCue = time
        player.play(mood, mode: sound, russian: L10n.language.rawValue == "ru")
    }
    func wake(silent: Bool = false) { feedback(.idle, audible: !silent) }
    func play(_ gesture: DuckGesture) {
        guard canTravel, app?.liveVoice.inCall != true else { return }
        clearBubble()
        player.stop()
        behavior.play(gesture, now: now)
        resting = false
    }
    func toggleNap() { resting ? wake() : feedback(.sleeping) }
    func pat() {
        feedback(.happy, audible: sound == .chirp)
        if sound == .voice, tablet == nil, let app, !app.liveVoice.inCall, app.responseReader.current == nil, !app.dictation.active, canTravel {
            player.play(.idle, mode: .voice, russian: L10n.language.rawValue == "ru")
        }
    }
    func look(_ point: CGPoint) { localPet = (point, now+1.4) }
    func finished(id: UUID, success: Bool, cancelled: Bool) {
        guard present, !cancelled, let app else { return }
        let limited = app.limitInterruption(in: id) != nil
        feedback(limited ? .limit : success ? .happy : .error)
    }
    func newProject(hour: Int = Calendar.current.component(.hour, from: Date())) {
        guard present, bedtime, (0...4).contains(hour), app?.liveVoice.inCall != true else { return }
        feedback(.night)
    }

    func sample(seat: DuckSeat? = nil) -> DuckFrame {
        guard canTravel, let app else { return DuckFrame(mood: .sleeping) }
        let time = now
        let p = NSEvent.mouseLocation
        let moved = pointer.map { hypot(p.x-$0.x,p.y-$0.y) > 1.5 } ?? true
        if moved { pointer = p }
        var gaze: (Double,Double) = (0, -0.1)
        if let seat, let screen = NSScreen.screens.first(where: { $0.frame.contains(p) }) ?? NSScreen.main {
            let r = screen.frame
            gaze = seat.gaze((p.x-r.minX)/max(r.width,1), (r.maxY-p.y)/max(r.height,1))
        } else if let touch = localPet, touch.until > time {
            gaze = (touch.point.x,touch.point.y)
        } else if let core = app.desktop.corePanel, core.isVisible {
            let r = core.frame
            gaze = (tanh((p.x-r.midX-22)/170), tanh((r.midY+19-p.y)/158))
        } else if let screen = NSScreen.main {
            gaze = (tanh((p.x-screen.frame.midX)/360), tanh((screen.frame.midY-p.y)/240))
        }
        var live: DuckMood?
        let call = app.liveVoice
        if call.inCall {
            switch call.orbState {
            case .speaking: live = .speaking
            case .muted: live = .muted
            case .listening: live = .listening
            case .review: live = .waiting
            case .error: live = .error
            default: live = .thinking
            }
        }
        let reading = !call.inCall && app.responseReader.current != nil
        if reading { live = .speaking }
        if live != nil && lastVoice == nil { player.stop() }
        lastVoice = live
        let tasks = app.executions.values.filter { $0.running }
        let question = tasks.contains { !$0.currentQuestions.isEmpty || $0.flow.approval != nil || !$0.pendingHomeAssignments.isEmpty }
        if question && !lastQuestion && live == nil && present { feedback(.waiting) }
        lastQuestion = question
        // Ask only for event ages, never keys, delta values, window identities
        // or page contents. A stationary two-finger scroll is real activity.
        var inputIdle: Double?
        var scrollIdle: Double?
        if time >= nextInputSample {
            nextInputSample = time + 0.16
            night = DuckRhythm.isNight(Calendar.current.component(.hour, from: Date()))
            inputIdle = [CGEventType.keyDown, .leftMouseDown, .rightMouseDown, .otherMouseDown]
                .map { CGEventSource.secondsSinceLastEventType(.combinedSessionState, eventType: $0) }
                .filter { $0.isFinite && $0 >= 0 }.min()
            scrollIdle = CGEventSource.secondsSinceLastEventType(.combinedSessionState, eventType: .scrollWheel)
        }
        var frame = behavior.frame(now: time, gaze: gaze, motion: moved, voice: live,
                                   volume: reading ? app.responseReader.duckLevel : live == .speaking ? call.outputLevel : call.inputLevel,
                                   jobs: tasks.count + app.studio.active.count + (app.automations.active.isEmpty ? 0 : 1),
                                   question: question, keyboardIdle: inputIdle, scrollIdle: scrollIdle, night: night)
        if player.audible && live == nil && frame.mood != .night && frame.mood != .sleeping {
            if frame.mood == .idle { frame.mood = .speaking }
            frame.gesture = nil
            frame.level = DuckFrame.unit(player.level)
        }
        if seat == nil && holidayHat { frame.hat = true }
        let asleep = frame.mood == .night || frame.mood == .sleeping
        if resting != asleep { resting = asleep }
        if frame.mood != .night && bubble != nil { clearBubble() }
        return frame
    }
}

struct DuckSettings: View {
    let app: AppModel
    @ObservedObject var duck: DesktopDuck
    @ObservedObject var desktop: DesktopPresentation
    private var ru: Bool { L10n.language.rawValue == "ru" }
    var body: some View {
        Section {
            Picker(L10n.pick("Внешний вид", "Appearance"), selection: Binding(get: { duck.style }, set: duck.setStyle)) {
                ForEach(DesktopCharacter.allCases, id: \.self) { item in Text(item.title).tag(item) }
            }.pickerStyle(.segmented).accessibilityIdentifier("duck.style")
            Toggle(L10n.pick("Отпустить Уточку гулять", "Let Duck roam"),
                   isOn: Binding(get: { duck.walking }, set: duck.setWalking))
                .accessibilityIdentifier("duck.walk")
            if duck.walking {
                Toggle(L10n.pick("Самостоятельные прогулки", "Idle strolls"),
                       isOn: Binding(get: { duck.wander }, set: duck.setWander))
                    .accessibilityIdentifier("duck.wander")
                    .disabled(NSWorkspace.shared.accessibilityDisplayShouldReduceMotion)
                Text(L10n.pick("Уточка подходит к действиям помощника и пропускает клики. Кубик остаётся на месте. Отключите самостоятельные прогулки, если хотите, чтобы между задачами она ждала у кубика.",
                    "Duck follows the assistant’s actions and lets clicks through. The cube stays put. Turn off idle strolls to keep Duck near the cube between tasks."))
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal:false, vertical:true)
                if NSWorkspace.shared.accessibilityDisplayShouldReduceMotion {
                    Text(L10n.pick("В macOS включено уменьшение движения. Уточка появляется рядом с действием без анимации и не гуляет сама.",
                        "Reduce Motion is on. Duck appears beside actions without animation and skips idle strolls."))
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            if duck.style == .duck || duck.walking {
                if let name = duck.tablet {
                    Label(L10n.pick("Уточка сейчас на ", "Duck is visiting ") + name, systemImage: "ipad")
                } else if !duck.walking {
                    DuckSurface(compact: false, russian: ru, sample: { duck.sample() })
                        .frame(maxWidth: .infinity).frame(height: 242)
                        .clipShape(RoundedRectangle(cornerRadius: 16))
                        .contentShape(Rectangle()).onTapGesture { duck.pat() }
                        .accessibilityLabel(L10n.pick("Погладить Уточку", "Pet Duck"))
                }
                PanelWrap(spacing: 8) {
                    if duck.walking && duck.tablet == nil {
                        Button(desktop.enabled ? L10n.pick("К кубику", "Back to cube") : L10n.pick("К краю экрана", "Back to edge")) {
                            duck.wake(silent: true); duck.walk?.recall()
                        }
                    }
                    Button(duck.resting ? L10n.pick("Разбудить", "Wake") : L10n.pick("Спать", "Sleep")) { duck.toggleNap() }
                    Button(L10n.pick("Ещё один проект · 03:00", "One more project · 03:00")) { duck.feedback(.night) }
                        .help(L10n.pick("Показать ночную сценку сейчас. Папка проекта останется прежней.", "Play the night scene now. Keeps the current project folder."))
                    Button(L10n.pick("Погладить", "Pet")) { duck.pat() }
                    Menu {
                        // Settings applies a switch style to toggles. In an AppKit
                        // menu it would become a disabled, checked heading.
                        Button(duck.holidayHat ? L10n.pick("Снять новогоднюю шапку", "Remove holiday hat")
                                               : L10n.pick("Надеть новогоднюю шапку", "Put on holiday hat")) {
                            duck.setHolidayHat(!duck.holidayHat)
                        }
                        Divider()
                        ForEach(DuckGesture.allCases, id: \.self) { gesture in
                            if gesture == .wave || gesture == .bubble { Divider() }
                            Button(gesture.title(russian: ru)) { duck.play(gesture) }
                        }
                    } label: {
                        Label(L10n.pick("Утиные дела", "Duck antics"), systemImage:"sparkles")
                    }.fixedSize().disabled(app.liveVoice.inCall)
                }
                Text(L10n.pick("Через 2 минуты без движения, ввода или прокрутки Уточка займётся своими делами, через 5 начнёт дремать, через 10 уснёт. С полуночи до пяти — вдвое быстрее.",
                               "Duck gets curious after 2 idle minutes, dozes at 5 and sleeps at 10. Scrolling counts as activity. From midnight to 5 AM, these times are halved."))
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal:false,vertical:true)
                Picker(L10n.pick("Реакции на Mac", "Reactions on Mac"), selection: Binding(get: { duck.sound }, set: duck.setSound)) {
                    ForEach(DuckSound.allCases, id: \.self) { opt in Text(opt.title).tag(opt) }
                }.pickerStyle(.segmented)
                Toggle(L10n.pick("При выборе новой папки проекта с 00:00 до 05:00 показывать ночную сценку", "Play the night scene when choosing a new project folder from midnight to 5 AM"), isOn: Binding(get: { duck.bedtime }, set: duck.setBedtime))
                if !desktop.enabled {
                    Button(L10n.pick("Поселить на рабочем столе", "Show Duck on desktop")) { desktop.enable() }
                        .buttonStyle(.borderedProminent)
                }
            }
        } header: { Text(L10n.pick("Персонаж на рабочем столе", "Desktop character")) }
          footer: {
            SettingsFooter(L10n.pick("В режиме кубика Уточка смотрит на курсор. Нажмите микрофон для разговора в текущем чате. Имя и память главного чата сохраняются. Для iPad включите Уточку у нужного устройства в «Подключениях».",
                "In cube mode Duck follows your pointer. Use the mic to talk in the current chat. Your home chat keeps its name and memory. For iPad, enable Duck for that device in Connections."))
          }
    }
}
