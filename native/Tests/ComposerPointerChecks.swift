import AppKit
import SwiftUI

extension NativeChecks {
    /// Only the explicit --composer-pointer-window check may move a real pointer.
    @MainActor static func composerPointerWindow(root: URL) async throws {
        guard CGPreflightPostEventAccess(), let screen = NSScreen.screens.first else {
            throw NativeError.message("This interactive check needs a Mac desktop and permission to move the pointer.")
        }
        let suite = "pm-pointer-" + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        let app = AppModel(configuration: LaunchConfiguration(projectRoot: root, python: root, stateDirectory: root.appendingPathComponent("state")),
                           uiDefaults: defaults)
        defer { app.shutdown(); defaults.removePersistentDomain(forName: suite) }
        var chat = Conversation()
        chat.provider = "codex"
        chat.messages = [ChatMessage(role: "user", text: "Check the toolbar"),
                         ChatMessage(role: "assistant", text: "A reply with a [link](https://example.com).")]
        app.conversations = [chat]
        app.selectedID = chat.id
        app.cloudConsent = true
        let previous = NSWorkspace.shared.frontmostApplication
        let initial = NSEvent.mouseLocation
        var last = initial
        func unchanged() -> Bool {
            let now = NSEvent.mouseLocation
            return NSEvent.pressedMouseButtons == 0 && abs(now.x - last.x) < 2 && abs(now.y - last.y) < 2
        }
        func displayPoint(_ point: NSPoint) -> CGPoint { CGPoint(x: point.x, y: screen.frame.maxY - point.y) }
        let application = NSApplication.shared
        application.setActivationPolicy(.accessory)
        defer {
            if last != initial && unchanged() { CGWarpMouseCursorPosition(displayPoint(initial)) }
            if application.isActive { previous?.activate() }
        }
        var failure: Error?
        Task { @MainActor in
            do {
                try await composerCursorChecks(app) { window, point in
                    let target = window.convertPoint(toScreen: point)
                    guard unchanged(), window.isKeyWindow, application.isActive,
                          NSWindow.windowNumber(at: target, belowWindowWithWindowNumber: 0) == window.windowNumber,
                          let event = CGEvent(mouseEventSource: nil, mouseType: .mouseMoved, mouseCursorPosition: displayPoint(target), mouseButton: .left)
                    else { throw NativeError.message("Pointer moved or fixture lost focus. Stopping the interactive check.") }
                    event.post(tap: .cghidEventTap)
                    last = target
                    try await Task.sleep(for: .milliseconds(50))
                    guard unchanged() else { throw NativeError.message("Pointer did not reach the fixture.") }
                }
            } catch { failure = error }
            application.stop(nil)
            if let wake = NSEvent.otherEvent(with: .applicationDefined, location: .zero, modifierFlags: [], timestamp: 0,
                                             windowNumber: 0, context: nil, subtype: 0, data1: 0, data2: 0) { application.postEvent(wake, atStart: false) }
        }
        application.run()
        if let failure { throw failure }
    }

    /// Check hit testing offscreen in normal runs. With a pointer, exercise the macOS event
    /// sequence including the last few points above the toolbar, not cursorUpdate in isolation.
    @MainActor static func composerCursorChecks(_ app: AppModel, move: ((NSWindow, NSPoint) async throws -> Void)? = nil) async throws {
        func editor(in view: NSView) -> NativeComposer.Editor? {
            if let text = view as? NativeComposer.Editor { return text }
            for child in view.subviews { if let text = editor(in: child) { return text } }
            return nil
        }
        for compact in [false, true] {
            let size = NSSize(width: compact ? 340 : 1080, height: 600)
            let window = NSWindow(contentRect: NSRect(origin: .zero, size: size), styleMask: [.titled, .fullSizeContentView],
                                  backing: .buffered, defer: false)
            window.isReleasedWhenClosed = false
            defer { window.orderOut(nil); window.contentView = nil; window.close() }
            let workspace = Group {
                if compact { ChatView(model: app, conversationID: app.selectedID, panel: app.workspacePanel) }
                else { FloatingWorkspaceView(app: app, desktop: app.desktop) }
            }.environment(\.desktopGlass, true).font(NativeTheme.interfaceFont).buttonStyle(.nativeHover)
            let host = NSHostingView(rootView: workspace)
            window.contentView = host
            if move != nil {
                window.level = .floating
                window.center()
                NSApp.activate(ignoringOtherApps: true)
                window.makeKeyAndOrderFront(nil)
            }
            host.layoutSubtreeIfNeeded()
            try await Task.sleep(for: .milliseconds(move == nil ? 90 : 420))
            guard let text = editor(in: host), let scroll = text.enclosingScrollView else { throw NativeError.message("Missing composer") }
            let field = scroll.convert(scroll.bounds, to: nil)
            let row = field.minY - 20, bottom = row - (compact ? 40 : 0)
            let buttons: [(String, CGFloat, CGFloat)] = [
                ("Access", field.minX + (compact ? 134 : 165), row), ("Add", field.minX + 26, row),
                ("Options", field.minX + 62, row), ("Flow", field.minX + 98, row),
                ("Model", field.maxX - 137, bottom), ("Dictation", field.maxX - 70, bottom), ("Send", field.maxX - 28, bottom)
            ]
            for (name, x, y) in buttons {
                let button = NSPoint(x: x, y: y), input = NSPoint(x: x, y: field.minY + 44)
                func hit(_ p: NSPoint) -> NSView? { host.hitTest(host.superview?.convert(p, from: nil) ?? p) }
                try check(hit(input) === text && hit(button) != nil && hit(button)?.isDescendant(of: scroll) == false,
                          "\(name) sits outside the editor hit area at \(Int(size.width)) pt")
                guard let move else { continue }
                try await move(window, input)
                try check(NSCursor.current == .iBeam, "Text cursor before moving to \(name)")
                for offset in [10, 3, 1, -2, -8] { try await move(window, NSPoint(x: x, y: field.minY + CGFloat(offset))) }
                try await move(window, button)
                try check(NSCursor.current == .arrow, "Arrow over \(name) at \(Int(size.width)) pt")
            }
        }
    }
}
