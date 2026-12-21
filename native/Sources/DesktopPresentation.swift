import AppKit
import Combine
import CryptoKit
import SwiftUI

/// The cube and its workspace must belong to the same Spaces, including another
/// app's fullscreen Space. Ordering a hover preview never activates Proto-Mind.
enum DesktopWindowPolicy {
    static let floating: NSWindow.CollectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .canJoinAllApplications]
}

/// Window geometry is UI state only. It never participates in dialog or voice ownership.
enum DesktopGeometry {
    static let coreSize = NSSize(width: 136, height: 124)
    static let minimumWorkspace = NSSize(width: 780, height: 520)

    static func sidebarWidth(total: CGFloat) -> CGFloat { min(260, max(220, total * 0.23)) }

    static func fit(_ frame: NSRect, within screen: NSRect) -> NSRect {
        let width = min(max(1, frame.width.isFinite ? frame.width : 800), screen.width)
        let height = min(max(1, frame.height.isFinite ? frame.height : 740), screen.height)
        let x = frame.minX.isFinite ? frame.minX : screen.midX - width / 2
        let y = frame.minY.isFinite ? frame.minY : screen.midY - height / 2
        return NSRect(x: min(max(x, screen.minX), screen.maxX - width),
                      y: min(max(y, screen.minY), screen.maxY - height), width: width, height: height)
    }

    static func screen(for frame: NSRect, screens: [NSRect]) -> NSRect {
        screens.max { left, right in
            func area(_ rect: NSRect) -> CGFloat {
                let overlap = rect.intersection(frame)
                return overlap.isNull ? 0 : overlap.width * overlap.height
            }
            return area(left) < area(right)
        } ?? NSRect(x: 0, y: 0, width: 1280, height: 800)
    }

    static func workspace(beside core: NSRect, size: NSSize, screen: NSRect) -> NSRect {
        let x = core.minX - size.width - 16 >= screen.minX
            ? core.minX - size.width - 16 : core.maxX + 16
        return fit(NSRect(x: x, y: core.midY - size.height / 2, width: size.width, height: size.height), within: screen)
    }
}

/// Only glass backgrounds change; text and controls keep their own contrast.
enum DesktopGlassAppearance {
    static let chatDefault = 0.34
    static let sidebarDefault = 0.25
    static func normalized(_ value: Double, fallback: Double) -> Double {
        value.isFinite ? min(1, max(0, value)) : fallback
    }
}

@MainActor
final class DesktopPresentation: ObservableObject {
    let companions: DesktopCompanionWindows
    @Published private(set) var enabled = false
    @Published private(set) var expanded = false
    @Published private(set) var previewing = false
    @Published private(set) var chatTransparency: Double
    @Published private(set) var sidebarTransparency: Double
    @Published private(set) var coreHovered = false
    @Published private(set) var voiceFolded = false
    private(set) weak var window: NSWindow?
    private(set) var regularWorkspaceVisible = true
    private var regularContentRect: NSRect?
    var regularContentFrame: NSRect? {
        guard !enabled, let rect = regularContentRect, let window else { return nil }
        return window.convertToScreen(rect.intersection(window.contentLayoutRect))
    }
    private(set) var corePanel: NSPanel?
    private(set) var voicePanel: DesktopVoicePanel?
    private weak var app: AppModel?
    private let defaults: UserDefaults
    private let presentsWindows: Bool
    private let preferenceKey: String
    private var observers: [NSObjectProtocol] = []
    private var voiceObservers: [NSObjectProtocol] = []
    private var original: WindowAppearance?
    private var changingWindow = false
    private var transition = UUID()
    // Logical folding happens immediately; the window group stays mounted until
    // its shared fade finishes. Layout must not order companions out early.
    private(set) var hidingWorkspace = false
    private var windowDelegate: DesktopWindowDelegate?
    private var openSettings: () -> Void = {}
    private var workspaceHovered = false
    private var companionHovered = false
    private var coreInteracting = false
    private var hoverSuppressed = false
    private var hoverTask: Task<Void, Never>?
    private var previewPointerTask: Task<Void, Never>?
    private let pointerLocation: (() -> NSPoint)?
    private let reduceMotion: () -> Bool
    private var interactionMonitor: Any?
    private var companionSubscription: AnyCancellable?
    private var languageSubscription: AnyCancellable?

    private struct WindowAppearance {
        let frame: NSRect
        let background: NSColor
        let opaque: Bool
        let level: NSWindow.Level
        let collection: NSWindow.CollectionBehavior
        let minimum: NSSize
        let transparentTitlebar: Bool
        let animationBehavior: NSWindow.AnimationBehavior
    }

    init(stateDirectory: URL, defaults: UserDefaults = .standard, presentsWindows: Bool = true,
         pointerLocation: (() -> NSPoint)? = { NSEvent.mouseLocation },
         reduceMotion: @escaping () -> Bool = { NSWorkspace.shared.accessibilityDisplayShouldReduceMotion }) {
        companions = DesktopCompanionWindows(stateDirectory: stateDirectory, defaults: defaults, presentsWindows: presentsWindows)
        self.defaults = defaults
        self.presentsWindows = presentsWindows
        self.pointerLocation = pointerLocation
        self.reduceMotion = reduceMotion
        let digest = SHA256.hash(data: Data(stateDirectory.standardizedFileURL.path.utf8))
            .map { String(format: "%02x", $0) }.joined()
        preferenceKey = "desktopPresentation.v1." + digest
        chatTransparency = DesktopGlassAppearance.normalized(
            defaults.object(forKey: preferenceKey + ".chatTransparency") as? Double ?? DesktopGlassAppearance.chatDefault,
            fallback: DesktopGlassAppearance.chatDefault)
        sidebarTransparency = DesktopGlassAppearance.normalized(
            defaults.object(forKey: preferenceKey + ".sidebarTransparency") as? Double ?? DesktopGlassAppearance.sidebarDefault,
            fallback: DesktopGlassAppearance.sidebarDefault)
        companionSubscription = companions.objectWillChange.sink { [weak self] in self?.objectWillChange.send() }
        languageSubscription = NotificationCenter.default.publisher(for: .interfaceLanguageChanged).sink { [weak self] _ in
            guard let self else { return }
            self.corePanel?.title = L10n.text("Ядро Proto-Mind")
            self.voicePanel?.title = L10n.text("Голос Proto-Mind")
            for item in self.companions.surfaces { item.window?.title = "Proto-Mind · " + item.id.title }
        }
    }

    func setChatTransparency(_ value: Double) {
        chatTransparency = DesktopGlassAppearance.normalized(value, fallback: DesktopGlassAppearance.chatDefault)
        defaults.set(chatTransparency, forKey: preferenceKey + ".chatTransparency")
    }

    func setSidebarTransparency(_ value: Double) {
        sidebarTransparency = DesktopGlassAppearance.normalized(value, fallback: DesktopGlassAppearance.sidebarDefault)
        defaults.set(sidebarTransparency, forKey: preferenceKey + ".sidebarTransparency")
    }

    var character: DesktopDuck? { app?.duck }
    var voiceForCore: LiveVoiceModel? { app?.liveVoice }
    func showHomeWithDuck() { app?.openHomeChat(); if enabled { expand() } }
    func openVoice() {
        if app?.duck.onDesktop == true { app?.duck.wake(silent: true) }
        app?.presentLiveVoice(openSettings: openSettings)
    }
    func updateCoreHover(_ inside: Bool) {
        guard enabled || voiceFolded else { return }
        guard coreHovered != inside else { return }
        coreHovered = inside
        if !inside { hoverSuppressed = false }
        scheduleHoverTransition()
    }

    func updateWorkspaceHover(_ inside: Bool) {
        guard enabled else { return }
        guard workspaceHovered != inside else { return }
        workspaceHovered = inside
        scheduleHoverTransition()
    }

    func updateCompanionHover(_ inside: Bool) {
        guard companionHovered != inside else { return }
        companionHovered = inside
        scheduleHoverTransition()
    }

    private func scheduleHoverTransition() {
        hoverTask?.cancel(); hoverTask = nil
        guard enabled, !coreInteracting else { return }
        if !expanded, coreHovered, !hoverSuppressed {
            hoverTask = Task { @MainActor [weak self] in
                do { try await Task.sleep(for: .milliseconds(180)) } catch { return }
                guard let self, self.enabled, self.coreHovered, !self.hoverSuppressed,
                      !self.coreInteracting, !self.expanded else { return }
                self.showWorkspace(preview: true, animated: true)
            }
        } else if previewing, pointerLocation != nil {
            trackPreviewPointer()
        } else if previewing, !coreHovered, !workspaceHovered, !companionHovered {
            hoverTask = Task { @MainActor [weak self] in
                // Leave time to cross the gap between the core and its workspace.
                do { try await Task.sleep(for: .milliseconds(320)) } catch { return }
                guard let self, self.previewing, !self.coreHovered, !self.workspaceHovered, !self.companionHovered,
                      !self.coreInteracting else { return }
                self.collapse()
            }
        }
    }

    private func cancelHoverTransition() {
        hoverTask?.cancel(); hoverTask = nil
        previewPointerTask?.cancel(); previewPointerTask = nil
    }

    private func trackPreviewPointer() {
        guard previewing, pointerLocation != nil, previewPointerTask == nil else { return }
        // Child windows can receive an enter without a matching exit when they
        // appear behind the cube or their tracking areas are rebuilt. While peeking,
        // actual pointer geometry is authoritative. No polling runs when pinned/hidden.
        previewPointerTask = Task { @MainActor [weak self] in
            var outsideSince: ContinuousClock.Instant?
            while !Task.isCancelled {
                do { try await Task.sleep(for: .milliseconds(100)) } catch { return }
                guard let self, self.enabled, self.previewing, let point = self.pointerLocation?() else { return }
                let overCore = self.corePanel.map { $0.isVisible && $0.frame.contains(point) } == true
                if self.coreHovered != overCore { self.coreHovered = overCore }
                if !overCore { self.hoverSuppressed = false }
                let inside = [self.corePanel, self.window].compactMap { $0 }.contains {
                    $0.isVisible && $0.frame.contains(point)
                } || self.companions.containsVisibleWindow(at: point)
                if inside || self.coreInteracting { outsideSince = nil }
                else {
                    if outsideSince == nil { outsideSince = .now }
                    if let outsideSince, outsideSince.duration(to: .now) >= .milliseconds(320) {
                        self.collapse()
                        return
                    }
                }
            }
        }
    }

    func handleWorkspaceInteraction(_ event: NSEvent) {
        guard let target = event.window,
              target === window || companions.owns(target) else { return }
        switch event.type {
        case .leftMouseDown, .rightMouseDown, .otherMouseDown, .keyDown:
            // Only intentional input pins a preview; ordering/focus notifications
            // also happen as a side effect of revealing an AppKit child window.
            if previewing { expand(animated: false) }
            else if !enabled && !NSApp.isActive && presentsWindows {
                // The retained panels remain nonactivating for cube previews.
                // Intentional input in normal mode should activate their app.
                NSApp.activate(ignoringOtherApps: true)
                target.makeKeyAndOrderFront(nil)
            }
        default: break
        }
    }

    func beginCoreInteraction() { coreInteracting = true; cancelHoverTransition() }
    func endCoreInteraction() { coreInteracting = false; scheduleHoverTransition() }
    func beginCoreDrag() {
        if previewing { collapse(animated: false) }
        hoverSuppressed = true
    }

    func toggleWorkspace() {
        guard enabled else {
            if voiceFolded { openVoice() }
            return
        }
        if expanded && !previewing { collapse() }
        else { expand() }
    }

    // Folding borrows the cube, including its last position, without changing
    // workspace mode or the lifetime of either voice backend.
    func voiceDidEnd(app: AppModel, failed: Bool) {
        guard voiceFolded else { return }
        releaseVoiceCore()
        if failed { app.showLiveVoice = true }
    }

    private func releaseVoiceCore() {
        guard voiceFolded else { return }
        voiceFolded = false
        if !enabled {
            corePanel?.orderOut(nil)
            coreHovered = false
            hoverSuppressed = false
        }
    }

    func setVoiceVisible(_ visible: Bool, app: AppModel) {
        guard visible else {
            app.liveVoice.screen.folded()
            voicePanel?.orderOut(nil)
            guard app.liveVoice.inCall, app.liveVoice.phase != .closing else { releaseVoiceCore(); return }
            voiceFolded = true
            let core = makeCore(app: app)
            if !enabled { placeCore(core) }
            if presentsWindows { core.orderFrontRegardless() }
            return
        }
        releaseVoiceCore()
        let panel: DesktopVoicePanel
        if let existing = voicePanel { panel = existing }
        else {
            panel = DesktopVoicePanel(contentRect: NSRect(x: 0, y: 0, width: 410, height: 545),
                                      styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView], backing: .buffered, defer: false)
            panel.title = L10n.text("Голос Proto-Mind"); panel.titleVisibility = .hidden; panel.titlebarAppearsTransparent = true
            panel.isReleasedWhenClosed = false; panel.isFloatingPanel = true; panel.hidesOnDeactivate = false
            panel.isOpaque = false; panel.backgroundColor = .clear; panel.hasShadow = true
            panel.level = .floating; panel.collectionBehavior = DesktopWindowPolicy.floating
            panel.minSize = NSSize(width: 350, height: 480)
            panel.onClose = { [weak app] in app?.showLiveVoice = false }
            panel.contentView = NSHostingView(rootView: FloatingVoiceView(app: app, voice: app.liveVoice, desktop: self))
            let screens = NSScreen.screens.map(\.visibleFrame)
            let screen = DesktopGeometry.screen(for: window?.frame ?? .zero, screens: screens)
            let initial = NSRect(x: screen.maxX - 446, y: screen.midY - 272, width: 410, height: 545)
            panel.setFrame(DesktopGeometry.fit(savedFrame("voice") ?? initial, within: screen), display: false)
            for name in [NSWindow.didMoveNotification, NSWindow.didEndLiveResizeNotification] {
                voiceObservers.append(NotificationCenter.default.addObserver(forName: name, object: panel, queue: .main) { [weak self, weak panel] _ in
                    MainActor.assumeIsolated {
                        guard let self, let panel else { return }
                        self.defaults.set(NSStringFromRect(panel.frame), forKey: self.preferenceKey + ".voice")
                    }
                })
            }
            voicePanel = panel
        }
        if presentsWindows { NSApp.activate(ignoringOtherApps: true); panel.makeKeyAndOrderFront(nil) }
    }

    func attach(window: NSWindow, app: AppModel, openSettings: @escaping () -> Void = {}) {
        self.openSettings = openSettings
        guard self.window !== window else { return }
        removeObservers()
        self.window = window; self.app = app
        regularWorkspaceVisible = true
        regularContentRect = nil
        companions.attach(desktop: self, app: app)
        if presentsWindows { app.duck.attachWalk() }
        app.presentations.window = window
        app.presentations.destination = { [weak self] in
            self?.companions.presentationSource(for: NSApp.keyWindow)
        }
        let delegate = DesktopWindowDelegate(desktop: self, previous: window.delegate)
        windowDelegate = delegate; window.delegate = delegate
        for name in [NSWindow.didMoveNotification, NSWindow.didResizeNotification, NSWindow.didEndLiveResizeNotification] {
            observers.append(NotificationCenter.default.addObserver(forName: name, object: window, queue: .main) { [weak self] _ in
                MainActor.assumeIsolated {
                    guard let self, !self.changingWindow else { return }
                    self.companions.parentChanged(resized: name == NSWindow.didResizeNotification)
                    self.saveWorkspaceFrame()
                    if let app = self.app, app.desktop === self { app.projectWindows.changed(app) }
                }
            })
        }
        observers.append(NotificationCenter.default.addObserver(forName: NSApplication.didChangeScreenParametersNotification, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.recoverVisibleFrames() }
        })
        for name in [NSWindow.willMiniaturizeNotification, NSWindow.willCloseNotification,
                     NSWindow.didDeminiaturizeNotification, NSWindow.didBecomeMainNotification] {
            observers.append(NotificationCenter.default.addObserver(forName: name, object: window, queue: .main) { [weak self] _ in
                MainActor.assumeIsolated {
                    guard let self, !self.enabled, !self.changingWindow else { return }
                    self.regularWorkspaceVisible = name == NSWindow.didDeminiaturizeNotification || name == NSWindow.didBecomeMainNotification
                    self.companions.layout()
                }
            })
        }
        // An approval can arrive while the workspace is folded away. Reveal its owner.
        observers.append(NotificationCenter.default.addObserver(forName: NSWindow.willBeginSheetNotification, object: window, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.expand(animated: false) }
        })
        interactionMonitor = NSEvent.addLocalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown, .otherMouseDown, .keyDown]) { [weak self] event in
            self?.handleWorkspaceInteraction(event)
            return event
        }
        if defaults.bool(forKey: preferenceKey + ".enabled") { enable(animated: false, starting: true) }
        else { companions.layout() }
        if app.desktop === self { app.projectWindows.restore(app) }
    }

    func applyProjectWindows(frame: NSRect?, placements: [DesktopCompanionWindows.Placement], fraction: CGFloat) {
        let previous = changingWindow
        changingWindow = true
        defer { changingWindow = previous }
        var home: NSRect?
        if let window, let frame, !window.isMiniaturized, window.attachedSheet == nil,
           !window.styleMask.contains(.fullScreen) {
            home = frame
            if window.frame != frame { window.setFrame(frame, display: false) }
        }
        companions.applyPlacements(placements, fraction: fraction, workspaceFrame: home)
        saveWorkspaceFrame(force: true)
    }

    func toggleMode() { enabled ? restoreWindow() : enable() }

    func enable(animated: Bool = true, starting: Bool = false) {
        guard !enabled, let window, let app, window.attachedSheet == nil else { return }
        if !starting && app.desktop === self { app.projectWindows.save(app) }
        original = WindowAppearance(frame: companions.preferredWorkspaceFrame ?? window.frame, background: window.backgroundColor,
                                    opaque: window.isOpaque, level: window.level, collection: window.collectionBehavior,
                                    minimum: window.minSize, transparentTitlebar: window.titlebarAppearsTransparent,
                                    animationBehavior: window.animationBehavior)
        changingWindow = true
        companions.prepareModeChange()
        enabled = true; expanded = true
        // SwiftUI owns its toolbar/background host. Keep the titled frame alive;
        // removing it while SwiftUI detaches that host raises an AppKit exception.
        window.titlebarAppearsTransparent = true
        for kind in [NSWindow.ButtonType.closeButton, .miniaturizeButton, .zoomButton] {
            window.standardWindowButton(kind)?.isHidden = true
        }
        window.isOpaque = false; window.backgroundColor = .clear; window.hasShadow = true
        window.animationBehavior = .none
        window.level = .floating; window.collectionBehavior = DesktopWindowPolicy.floating
        window.minSize = DesktopGeometry.minimumWorkspace
        let core = makeCore(app: app)
        let screens = NSScreen.screens.map(\.visibleFrame)
        let screen = placeCore(core)
        let savedWorkspace = (app.desktop === self ? app.projectWindows.frame(floating: true) : nil) ?? savedFrame("workspace")
        let size = savedWorkspace?.size ?? NSSize(width: 1080, height: 760)
        let target = savedWorkspace.map { frame in
            let widened = NSRect(origin: frame.origin, size: NSSize(width: max(frame.width, DesktopGeometry.minimumWorkspace.width),
                                                                  height: max(frame.height, DesktopGeometry.minimumWorkspace.height)))
            return DesktopGeometry.fit(widened, within: DesktopGeometry.screen(for: frame, screens: screens))
        }
            ?? DesktopGeometry.workspace(beside: core.frame, size: size, screen: screen)
        window.setFrame(target, display: true)
        if presentsWindows { core.orderFrontRegardless() }
        defaults.set(true, forKey: preferenceKey + ".enabled")
        changingWindow = false
        expand(animated: animated)
    }

    func expand(animated: Bool = true) {
        cancelHoverTransition()
        showWorkspace(preview: false, animated: animated)
    }

    /// Explicit actions reveal the owning workspace in either presentation mode.
    func revealWorkspace() {
        if enabled { expand(animated: false); return }
        guard let window else { return }
        regularWorkspaceVisible = true
        if presentsWindows {
            NSApp.activate(ignoringOtherApps: true)
            if window.isMiniaturized { window.deminiaturize(nil) }
            window.makeKeyAndOrderFront(nil)
        }
        companions.layout()
    }

    func updateRegularContentRect(_ rect: NSRect, in source: NSWindow) {
        guard source === window, !enabled, !rect.isEmpty, rect != regularContentRect else { return }
        regularContentRect = rect
        companions.layout()
    }

    func revealMainContent() {
        companions.collapseDockedExpansion()
        revealWorkspace()
        if presentsWindows { window?.makeKeyAndOrderFront(nil) }
    }

    private func showWorkspace(preview: Bool, animated: Bool) {
        guard enabled, let window else { return }
        guard !preview || !window.isMiniaturized else { return }
        let wasPresented = expanded || hidingWorkspace
        cancelWindowTransition()
        previewing = preview; expanded = true
        let shouldAnimate = animated && !reduceMotion()
        let startAlpha: CGFloat = shouldAnimate ? (wasPresented ? window.alphaValue : 0) : 1
        // Prepare every surface before any fade begins. The zero-duration group
        // also makes nonanimated ordering atomic and cancels old alpha animations.
        NSAnimationContext.runAnimationGroup { context in
            context.duration = 0
            window.animator().alphaValue = startAlpha
            recoverVisibleFrames()
            for companion in companions.workspaceWindows { companion.animator().alphaValue = startAlpha }
            if presentsWindows {
                window.contentView?.layoutSubtreeIfNeeded()
                window.displayIfNeeded()
                if preview {
                    // Hover is visual only: leave the active app and keyboard responder alone.
                    window.orderFrontRegardless()
                } else {
                    NSApp.activate(ignoringOtherApps: true)
                    if window.isMiniaturized { window.deminiaturize(nil) }
                    window.makeKeyAndOrderFront(nil)
                }
                corePanel?.orderFrontRegardless()
            }
        }
        if startAlpha < 1 {
            let group = [window] + companions.workspaceWindows
            NSAnimationContext.runAnimationGroup { context in
                context.duration = 0.18
                for surface in group { surface.animator().alphaValue = 1 }
            }
        }
        if preview { trackPreviewPointer() }
    }

    func collapse(animated: Bool = true) {
        guard enabled, expanded, let window, window.attachedSheet == nil else { return }
        app?.dictation.stop()
        app?.flushDraft()
        guard app?.historyPersistence.failure == nil else { return }
        cancelHoverTransition()
        saveWorkspaceFrame()
        cancelWindowTransition()
        let token = transition
        hidingWorkspace = true
        expanded = false; previewing = false; workspaceHovered = false; companionHovered = false
        let group = [window] + companions.workspaceWindows
        hoverSuppressed = coreHovered
        let finish: @MainActor @Sendable () -> Void = { [weak self, weak window] in
            guard let self, self.transition == token, !self.expanded else { return }
            NSAnimationContext.runAnimationGroup { context in
                context.duration = 0
                self.hidingWorkspace = false
                self.companions.layout()
                window?.orderOut(nil)
                window?.animator().alphaValue = 1
            }
        }
        if animated && !reduceMotion() {
            NSAnimationContext.runAnimationGroup({ context in
                context.duration = 0.16
                for surface in group { surface.animator().alphaValue = 0 }
            }, completionHandler: { Task { @MainActor in finish() } })
        } else { finish() }
    }

    private func cancelWindowTransition() {
        transition = UUID()
        hidingWorkspace = false
        // A direct property assignment does not reliably stop an animator proxy.
        // AppKit supports cancellation by retargeting in a zero-duration context.
        NSAnimationContext.runAnimationGroup { context in
            context.duration = 0
            for surface in [window].compactMap({ $0 }) + companions.surfaces.compactMap(\.window) {
                surface.animator().alphaValue = surface.alphaValue
            }
        }
    }

    func restoreWindow() {
        guard enabled, let window, let original, window.attachedSheet == nil else { return }
        let classicFrame: NSRect
        if let app, app.desktop === self {
            app.projectWindows.save(app)
            classicFrame = app.projectWindows.frame(floating: false) ?? original.frame
        } else { classicFrame = original.frame }
        cancelHoverTransition()
        cancelWindowTransition(); changingWindow = true
        saveWorkspaceFrame(force: true)
        enabled = false; expanded = false; previewing = false
        companions.prepareModeChange()
        regularWorkspaceVisible = true
        coreHovered = false; workspaceHovered = false; companionHovered = false; coreInteracting = false; hoverSuppressed = false
        if !voiceFolded { corePanel?.orderOut(nil) }
        window.alphaValue = 1
        for kind in [NSWindow.ButtonType.closeButton, .miniaturizeButton, .zoomButton] {
            window.standardWindowButton(kind)?.isHidden = false
        }
        window.isOpaque = original.opaque; window.backgroundColor = original.background
        window.titlebarAppearsTransparent = original.transparentTitlebar
        window.animationBehavior = original.animationBehavior
        window.level = original.level; window.collectionBehavior = original.collection
        window.minSize = original.minimum
        let screen = DesktopGeometry.screen(for: classicFrame, screens: NSScreen.screens.map(\.visibleFrame))
        window.setFrame(DesktopGeometry.fit(classicFrame, within: screen), display: true)
        defaults.set(false, forKey: preferenceKey + ".enabled")
        changingWindow = false
        if presentsWindows { NSApp.activate(ignoringOtherApps: true); window.makeKeyAndOrderFront(nil) }
        companions.layout()
        self.original = nil
    }

    func reopen() -> Bool {
        guard enabled else {
            guard let window, !regularWorkspaceVisible || window.isMiniaturized else { return false }
            revealWorkspace(); return true
        }
        expand(); return true
    }

    func coreMoved() {
        guard let corePanel else { return }
        defaults.set(NSStringFromRect(corePanel.frame), forKey: preferenceKey + ".core")
        if enabled, !expanded, let window {
            let screen = DesktopGeometry.screen(for: corePanel.frame, screens: NSScreen.screens.map(\.visibleFrame))
            changingWindow = true
            window.setFrame(DesktopGeometry.workspace(beside: corePanel.frame, size: window.frame.size, screen: screen), display: false)
            defaults.set(NSStringFromRect(window.frame), forKey: preferenceKey + ".workspace")
            changingWindow = false
            companions.parentChanged()
        }
    }

    func shutdown() {
        voiceFolded = false
        cancelWindowTransition()
        cancelHoverTransition()
        companions.shutdown(); companionSubscription = nil
        removeObservers(); corePanel?.orderOut(nil); corePanel?.contentView = nil; corePanel = nil
        voiceObservers.forEach(NotificationCenter.default.removeObserver); voiceObservers.removeAll()
        voicePanel?.orderOut(nil); voicePanel?.contentView = nil; voicePanel = nil
        if window?.delegate === windowDelegate { window?.delegate = windowDelegate?.previous }
        windowDelegate = nil
        window = nil; app = nil; openSettings = {}; coreHovered = false
        previewing = false; workspaceHovered = false; coreInteracting = false; hoverSuppressed = false
    }

    private func removeObservers() {
        observers.forEach(NotificationCenter.default.removeObserver); observers.removeAll()
        if let interactionMonitor { NSEvent.removeMonitor(interactionMonitor) }; interactionMonitor = nil
        cancelHoverTransition()
    }

    private func savedFrame(_ name: String) -> NSRect? {
        guard let value = defaults.string(forKey: preferenceKey + "." + name) else { return nil }
        let frame = NSRectFromString(value)
        guard [frame.minX, frame.minY, frame.width, frame.height].allSatisfy(\.isFinite), frame.width > 0, frame.height > 0 else { return nil }
        return frame
    }

    private func saveWorkspaceFrame(force: Bool = false) {
        guard enabled, expanded, (!changingWindow || force), let window else { return }
        defaults.set(NSStringFromRect(companions.preferredWorkspaceFrame ?? window.frame), forKey: preferenceKey + ".workspace")
    }

    private func recoverVisibleFrames() {
        guard let window else { return }
        changingWindow = true
        let screens = NSScreen.screens.map(\.visibleFrame)
        for surface in [enabled ? window : nil, enabled || voiceFolded ? corePanel : nil, voicePanel].compactMap({ $0 }) {
            let screen = DesktopGeometry.screen(for: surface.frame, screens: screens)
            let target = DesktopGeometry.fit(surface.frame, within: screen)
            if surface.frame != target { surface.setFrame(target, display: true) }
        }
        changingWindow = false
        companions.layout()
    }

    @discardableResult
    private func placeCore(_ core: NSPanel) -> NSRect {
        let saved = savedFrame("core")
        let screen = DesktopGeometry.screen(for: saved ?? window?.frame ?? voicePanel?.frame ?? .zero,
                                            screens: NSScreen.screens.map(\.visibleFrame))
        let origin = saved?.origin ?? NSPoint(x: screen.maxX - 116, y: screen.midY - DesktopGeometry.coreSize.height / 2)
        core.setFrame(DesktopGeometry.fit(NSRect(origin: origin, size: DesktopGeometry.coreSize), within: screen), display: false)
        return screen
    }

    private func makeCore(app: AppModel) -> NSPanel {
        if let corePanel { return corePanel }
        let panel = DesktopCorePanel(contentRect: NSRect(origin: .zero, size: DesktopGeometry.coreSize),
                                     styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        panel.title = L10n.text("Ядро Proto-Mind")
        panel.setAccessibilitySubrole(.floatingWindow)
        panel.isFloatingPanel = true; panel.hidesOnDeactivate = false
        panel.isOpaque = false; panel.backgroundColor = .clear; panel.hasShadow = false
        panel.level = .floating; panel.collectionBehavior = DesktopWindowPolicy.floating.union(.ignoresCycle)
        panel.isReleasedWhenClosed = false
        let host = DesktopCoreHost(rootView: DesktopCoreView(app: app, voice: app.liveVoice, desktop: self))
        host.desktop = self; panel.contentView = host
        corePanel = panel
        return panel
    }
}

/// Preserve SwiftUI's delegate behavior; closing a floating workspace only folds it away.
private final class DesktopWindowDelegate: NSObject, NSWindowDelegate {
    weak var desktop: DesktopPresentation?
    let previous: NSWindowDelegate?
    init(desktop: DesktopPresentation, previous: NSWindowDelegate?) {
        self.desktop = desktop; self.previous = previous
    }
    func windowShouldClose(_ sender: NSWindow) -> Bool {
        if desktop?.enabled == true { desktop?.collapse(); return false }
        return previous?.windowShouldClose?(sender) ?? true
    }
    override func responds(to selector: Selector!) -> Bool {
        super.responds(to: selector) || previous?.responds(to: selector) == true
    }
    override func forwardingTarget(for selector: Selector!) -> Any? { previous }
}

private final class DesktopCorePanel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

final class DesktopCoreHost: NSHostingView<DesktopCoreView> {
    weak var desktop: DesktopPresentation?
    private var hoverArea: NSTrackingArea?
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        if let hoverArea { removeTrackingArea(hoverArea) }
        // The core is nonactivating: hovering must also work while another app is active.
        let area = NSTrackingArea(rect: bounds, options: [.mouseEnteredAndExited, .activeAlways, .inVisibleRect], owner: self, userInfo: nil)
        addTrackingArea(area); hoverArea = area
    }
    override func mouseEntered(with event: NSEvent) { desktop?.updateCoreHover(true) }
    override func mouseExited(with event: NSEvent) { desktop?.updateCoreHover(false) }
}

struct DesktopCoreHandle: NSViewRepresentable {
    let desktop: DesktopPresentation
    func makeNSView(context: Context) -> DesktopCoreDragView { let view = DesktopCoreDragView(); view.desktop = desktop; return view }
    func updateNSView(_ view: DesktopCoreDragView, context: Context) { view.desktop = desktop }
}

/// The cube owns dragging. The buttons below it retain native hit testing and accessibility.
final class DesktopCoreDragView: NSView {
    weak var desktop: DesktopPresentation?
    private var startPoint = NSPoint.zero
    private var startFrame = NSRect.zero
    private var dragged = false
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override func resetCursorRects() { addCursorRect(bounds, cursor: .openHand) }
    override func mouseDown(with event: NSEvent) {
        desktop?.beginCoreInteraction()
        startPoint = DesktopPointer.screenLocation(of: event, in: window)
        startFrame = window?.frame ?? .zero; dragged = false
    }
    override func mouseDragged(with event: NSEvent) {
        let point = DesktopPointer.screenLocation(of: event, in: window)
        let dx = point.x - startPoint.x, dy = point.y - startPoint.y
        guard dragged || hypot(dx, dy) > 4 else { return }
        if !dragged { desktop?.beginCoreDrag() }
        dragged = true
        let proposed = startFrame.offsetBy(dx: dx, dy: dy)
        let screen = NSScreen.screens.first { $0.frame.contains(point) }?.visibleFrame
            ?? DesktopGeometry.screen(for: proposed, screens: NSScreen.screens.map(\.visibleFrame))
        window?.setFrame(DesktopGeometry.fit(proposed, within: screen), display: true)
    }
    override func mouseUp(with event: NSEvent) {
        desktop?.endCoreInteraction()
        if dragged { desktop?.coreMoved() }
        else { pressCore() }
    }
    // VoiceOver and a mouse click must both wake the desktop character.
    // Keep the usual pin/unpin behavior and never pet the Duck on drag.
    private func pressCore() {
        if let duck = desktop?.character {
            if duck.onDesktop { duck.pat() }
            else if duck.walk != nil && duck.resting { duck.wake(silent: true) }
        }
        desktop?.toggleWorkspace()
    }
    override func rightMouseDown(with event: NSEvent) {
        desktop?.beginCoreInteraction()
        defer { desktop?.endCoreInteraction() }
        let menu = NSMenu()
        let toggle = NSMenuItem(title: desktop?.previewing == true ? L10n.text("Оставить открытым") : desktop?.expanded == true ? L10n.text("Свернуть в ядро") : L10n.text("Открыть Proto-Mind"), action: #selector(toggleWorkspace), keyEquivalent: "")
        toggle.target = self; if desktop?.enabled == true { menu.addItem(toggle) }
        if let duck = desktop?.character {
            if !duck.walking {
                let title = duck.style == .duck ? L10n.pick("Вернуть куб", "Use cube") : L10n.pick("Позвать Уточку", "Use Duck")
                let item = NSMenuItem(title: title, action: #selector(toggleDuck), keyEquivalent: "")
                item.target = self; menu.addItem(item)
            }
            let walk = NSMenuItem(title: duck.walking ? L10n.pick("Завершить прогулку", "End Duck’s walk") :
                L10n.pick("Отпустить Уточку гулять", "Let Duck roam"), action: #selector(toggleWalk), keyEquivalent: "")
            walk.target = self; menu.addItem(walk)
            if duck.walking {
                let wander = NSMenuItem(title: L10n.pick("Самостоятельные прогулки", "Idle strolls"),
                                        action: #selector(toggleWander), keyEquivalent: "")
                wander.target = self; wander.state = duck.wander ? .on : .off
                if NSWorkspace.shared.accessibilityDisplayShouldReduceMotion { wander.action = nil }
                menu.addItem(wander)
                if let name = duck.tablet {
                    menu.addItem(withTitle: L10n.pick("Уточка сейчас на ", "Duck is visiting ") + name, action: nil, keyEquivalent: "")
                } else {
                    let call = NSMenuItem(title: L10n.pick("Позвать к кубику", "Call Duck to cube"),
                                          action: #selector(recallDuck), keyEquivalent: "")
                    call.target = self; menu.addItem(call)
                }
            }
            if duck.present {
                for (title, selector) in [(HomeChatCopy.title, #selector(duckHome)),
                    (duck.resting ? L10n.pick("Разбудить", "Wake Duck") : L10n.pick("Уложить спать", "Let Duck sleep"), #selector(duckNap)),
                    (L10n.pick("Ещё один проект · 03:00", "One more project · 03:00"), #selector(duckNight))] {
                    let option = NSMenuItem(title: title, action: selector, keyEquivalent: "")
                    option.target = self; menu.addItem(option)
                }
                let activities = NSMenuItem(title: L10n.pick("Утиные дела", "Duck antics"), action: nil, keyEquivalent: "")
                let choices = NSMenu()
                let hat = NSMenuItem(title: L10n.pick("Новогодняя шапка", "Holiday hat"),
                                     action: #selector(duckHat), keyEquivalent: "")
                hat.state = duck.holidayHat ? .on : .off
                hat.target = self
                choices.addItem(hat)
                choices.addItem(.separator())
                for action in DuckGesture.allCases {
                    if action == .wave || action == .bubble { choices.addItem(.separator()) }
                    let item = NSMenuItem(title: action.title(russian: L10n.language.rawValue == "ru"),
                                          action: #selector(duckPlay(_:)), keyEquivalent: "")
                    item.representedObject = action.rawValue
                    item.target = self
                    choices.addItem(item)
                }
                activities.submenu = choices
                menu.addItem(activities)
            }
        }
        let voice = NSMenuItem(title: L10n.text("Голос Proto-Mind"), action: #selector(openVoice), keyEquivalent: "")
        voice.target = self; menu.addItem(voice)
        if let call = desktop?.voiceForCore, call.mode == .live, call.phase != .closing {
            let sound = NSMenuItem(title: call.replySoundOption, action: #selector(toggleReplySound), keyEquivalent: "")
            sound.target = self
            sound.state = call.repliesMuted ? .on : .off
            menu.addItem(sound)
        }
        for (title, action) in [(L10n.text("Боковое окно 1"), #selector(toggleFirstCompanion)), (L10n.text("Боковое окно 2"), #selector(toggleSecondCompanion))] {
            let item = NSMenuItem(title: title, action: action, keyEquivalent: "")
            item.target = self; menu.addItem(item)
        }
        let restore = NSMenuItem(title: L10n.text("Обычное окно"), action: #selector(restoreWorkspace), keyEquivalent: "")
        restore.target = self; if desktop?.enabled == true { menu.addItem(restore) }
        NSMenu.popUpContextMenu(menu, with: event, for: self)
    }
    @objc private func toggleWorkspace() { desktop?.toggleWorkspace() }
    @objc private func toggleDuck() {
        if let duck = desktop?.character { duck.setStyle(duck.style == .duck ? .cube : .duck) }
    }
    @objc private func toggleWalk() {
        if let duck = desktop?.character { duck.setWalking(!duck.walking) }
    }
    @objc private func toggleWander() {
        if let duck = desktop?.character { duck.setWander(!duck.wander) }
    }
    @objc private func recallDuck() {
        desktop?.character?.wake(silent: true)
        desktop?.character?.walk?.recall()
    }
    @objc private func duckHome() { desktop?.showHomeWithDuck() }
    @objc private func duckNap() { desktop?.character?.toggleNap() }
    @objc private func duckHat() {
        guard let duck = desktop?.character else { return }
        duck.setHolidayHat(!duck.holidayHat)
    }
    @objc private func duckPlay(_ sender: NSMenuItem) {
        guard let name = sender.representedObject as? String, let trick = DuckGesture(rawValue: name) else { return }
        desktop?.character?.play(trick)
    }
    @objc private func duckNight() { desktop?.character?.feedback(.night) }
    @objc private func restoreWorkspace() { desktop?.restoreWindow() }
    @objc private func openVoice() { desktop?.openVoice() }
    @objc private func toggleReplySound() { desktop?.voiceForCore?.toggleReplies() }
    @objc private func toggleFirstCompanion() { desktop?.companions.toggle(.first) }
    @objc private func toggleSecondCompanion() { desktop?.companions.toggle(.second) }
    override func isAccessibilityElement() -> Bool { true }
    override func accessibilityRole() -> NSAccessibility.Role? { .button }
    override func accessibilityLabel() -> String? {
        if desktop?.character?.onDesktop == true { return L10n.pick("Уточка Proto-Mind", "Proto-Mind Duck") }
        return desktop?.voiceFolded == true ? L10n.text("Голос Proto-Mind") : L10n.text("Ядро Proto-Mind")
    }
    override func accessibilityHelp() -> String? { L10n.text("Наведите курсор, чтобы заглянуть в чат и боковую панель. Нажмите, чтобы оставить открытыми, ещё раз — свернуть. Перетащите в удобное место.") }
    override func accessibilityPerformPress() -> Bool { pressCore(); return true }
    override func accessibilityCustomActions() -> [NSAccessibilityCustomAction]? {
        var actions = [NSAccessibilityCustomAction(name: L10n.text("Голос Proto-Mind"), handler: { [weak self] in
            guard let desktop = self?.desktop else { return false }; desktop.openVoice(); return true
        }), NSAccessibilityCustomAction(name: L10n.text("Обычное окно"), handler: { [weak self] in
            guard let desktop = self?.desktop else { return false }; desktop.restoreWindow(); return true
        }), NSAccessibilityCustomAction(name: L10n.text("Боковое окно 1"), handler: { [weak self] in
            guard let desktop = self?.desktop else { return false }; desktop.companions.toggle(.first); return true
        }), NSAccessibilityCustomAction(name: L10n.text("Боковое окно 2"), handler: { [weak self] in
            guard let desktop = self?.desktop else { return false }; desktop.companions.toggle(.second); return true
        })]
        if let duck = desktop?.character, duck.tablet == nil {
            let name = duck.walking ? L10n.pick("Завершить прогулку", "End Duck’s walk") :
                L10n.pick("Отпустить Уточку гулять", "Let Duck roam")
            actions.append(NSAccessibilityCustomAction(name: name, handler: { [weak self] in
                guard let self else { return false }
                self.toggleWalk()
                return true
            }))
            if duck.walking {
                actions.append(NSAccessibilityCustomAction(name: L10n.pick("Позвать к кубику", "Call Duck to cube"), handler: { [weak self] in
                    guard let self else { return false }
                    self.recallDuck()
                    return true
                }))
            }
        }
        return actions
    }
}

struct DesktopWindowAttachment: NSViewRepresentable {
    let app: AppModel
    let openSettings: () -> Void
    func makeNSView(context: Context) -> Attachment {
        let view = Attachment(); view.app = app; view.openSettings = openSettings; return view
    }
    func updateNSView(_ nsView: Attachment, context: Context) { nsView.app = app; nsView.openSettings = openSettings }
    final class Attachment: NSView {
        weak var app: AppModel?
        var openSettings: () -> Void = {}
        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            guard let window, let app else { return }
            DispatchQueue.main.async { [weak window, weak app, openSettings] in
                guard let window, let app else { return }
                app.desktop.attach(window: window, app: app, openSettings: openSettings)
            }
        }
    }
}
