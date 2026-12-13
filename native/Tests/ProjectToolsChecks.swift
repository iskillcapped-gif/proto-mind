import AppKit
import Foundation

@MainActor private final class ReaderFixture: MacVoiceSpeaking {
    var text: [String] = []
    var completions: [() -> Void] = []
    var stops = 0
    var fail = false
    func speak(_ text: String, locale: Locale, identifier: String?, finished: @escaping () -> Void) throws {
        if fail { throw NativeError.message("Speech unavailable") }
        self.text.append(text)
        completions.append(finished)
    }
    func stop() { stops += 1 }
}

extension NativeChecks {
    @MainActor static func projectTools(root: URL) async throws {
        let suite = "pm-project-tools-" + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        let state = root.appendingPathComponent("project-tools")
        let app = AppModel(configuration: LaunchConfiguration(projectRoot: root, python: root, stateDirectory: state),
                           uiDefaults: defaults)
        defer { app.shutdown(); defaults.removePersistentDomain(forName: suite) }
        var a = Conversation(), b = Conversation(), other = Conversation()
        a.workspacePath = root.appendingPathComponent("a").path
        b.workspacePath = root.appendingPathComponent("b").path
        other.workspacePath = a.workspacePath
        app.conversations = [a, b, other]
        app.selectedID = a.id
        let store = app.bookmarks, scope = ProjectBookmarks.Scope(a)
        let page = URL(string: "https://DOCS.example.org/read?token=private#part")!
        try check(store.save(page, title: "Справка", in: scope) && scope == ProjectBookmarks.Scope(other)
                  && store.entries(scope).first?.url.absoluteString == "https://docs.example.org/read"
                  && store.entries(ProjectBookmarks.Scope(b)).isEmpty,
                  "Bookmarks belong to the project and retain paths without private query data")
        try check(ProjectBookmarks.Scope(Conversation()) != ProjectBookmarks.Scope(Conversation())
                  && ProjectBookmarks(directory: root, defaults: defaults).entries(scope).isEmpty,
                  "Different profiles and folderless chats have separate bookmark sets")
        try check(ProjectBookmarks.address(URL(string: "https://guest:pw@example.org")) == nil
                  && ProjectBookmarks.address(URL(string: "file:///tmp/a.txt")) == nil
                  && ProjectBookmarks.address(URL(string: "https://www.youtube.com/watch?v=ABCxyZ-1234&si=test"))?.query == "v=ABCxyZ-1234",
                  "Bookmarks reject non-web addresses and credentials, but retain a YouTube video ID")
        let rows = BrowserSuggestion.options(for: "справ", recent: [], bookmarks: store.entries(scope))
        try check(rows.first?.kind == .bookmark && rows.first?.url.path == "/read",
                  "The address field finds a bookmark by its title")
        let reloaded = ProjectBookmarks(directory: state, defaults: defaults)
        try check(reloaded.save(page, title: "Updated", in: scope) && store.entries(scope).map(\.title) == ["Updated"]
                  && store.remove(reloaded.entries(scope)[0], in: scope) && reloaded.entries(scope).isEmpty,
                  "Bookmark renaming, de-duplication and removal survive reloading")
        let panels = app.workspacePanels
        panels.upper.openBrowser(nil, bookmarkChat: b.id)
        guard case .browser(let tab) = panels.upper.selected?.content else { throw NativeError.message("Missing browser") }
        let tabID = panels.upper.selectedID
        try check(tab.bookmarkChatID == b.id, "A side-chat browser keeps the originating project independently of the main selection")
        let placements: [DesktopCompanionWindows.Placement] = [
            .init(visible: true, docked: false, expanded: false, width: 354,
                  compact: NSRect(x: 100, y: 205, width: 380, height: 364), large: nil),
            .init(visible: false, docked: true, expanded: false, width: 365, compact: nil, large: nil)
        ]
        panels.show(.lower)
        panels.horizontalFraction = 0.43
        panels.verticalFraction = 0.62
        app.desktop.companions.applyPlacements(placements, fraction: 0.64)
        app.selectedID = b.id
        panels.setLowerEnabled(false)
        panels.upper.visible = false
        panels.horizontalFraction = 0.72
        app.desktop.companions.setTopFraction(0.31)
        app.selectedID = other.id
        try check(panels.horizontalFraction == 0.43 && panels.verticalFraction == 0.62 && panels.lowerEnabled
                  && panels.lower.visible && panels.active == .lower && app.desktop.companions.topFraction == 0.64
                  && app.desktop.companions.placements == placements,
                  "Entering another chat of the first project restores internal and detached window geometry")
        try check(panels.upper.selectedID == tabID && panels.upper.tabs.count == 1 && !tab.closed && tab.currentURL == nil,
                  "Automatic positioning keeps live tabs in place and never navigates the browser")
        panels.horizontalFraction = 0.58
        app.selectedID = a.id
        try check(panels.horizontalFraction == 0.58, "Switching between chats in the same project never reapplies an older position")
        app.selectedID = b.id
        try check(panels.horizontalFraction == 0.72 && !panels.lowerEnabled && !panels.upper.visible
                  && app.desktop.companions.topFraction == 0.31, "Second project remembers hidden panels without closing them")
        app.projectWindows.setEnabled(false, app: app)
        app.selectedID = a.id
        let isolated = ProjectWindowMemory(directory: state, defaults: defaults)
        try check(!isolated.enabled && panels.horizontalFraction == 0.72 && isolated.record(a.workspacePath!)?.width == 0.58,
                  "Turning off automatic project windows preserves saved positions and persists across launches")
        app.projectWindows.setEnabled(true, app: app)
        panels.horizontalFraction = 0.41
        try await Task.sleep(for: .milliseconds(800))
        try check(isolated.record(a.workspacePath!)?.width == 0.41, "A short pause after resizing saves the active project's new width")
        app.setConversationWorkspace(b.workspacePath, at: 0)
        try check(panels.horizontalFraction == 0.72 && app.selectedID == a.id, "Changing a chat folder restores its destination layout")
        try check(ProjectWindowMemory.visibleFrame(NSRect(x: 0, y: 0, width: -1, height: 180)) == nil,
                  "Unusable saved geometry is ignored")

        let output = ReaderFixture()
        let reader = ResponseReader(output: output)
        let first = ResponseReader.Target(chat: a.id, message: UUID())
        let next = ResponseReader.Target(chat: b.id, message: first.message)
        let long = String(repeating: "Разговор о проекте. ", count: 350) + "Готово."
        reader.toggle(first, text: long, app: app)
        let delayed = output.completions.first
        var n = 0
        while n < output.completions.count && n < 20 { output.completions[n](); n += 1 }
        try check(output.text.count > 2 && output.text.allSatisfy { $0.count <= 1200 }
                  && output.text.joined() == long && reader.current == nil, "Read aloud speaks every part without truncating a long answer")
        reader.toggle(first, text: "**One** [link](https://example.org) ~~~ignored~~~", app: app)
        try check(output.text.last?.contains("link") == true && output.text.last?.contains("https") == false
                  && output.text.last?.contains("ignored") == false, "The reader skips link targets and fenced code")
        let interrupted = output.completions.last
        reader.toggle(next, text: "Two", app: app)
        delayed?(); interrupted?()
        try check(reader.current == next && output.text.last == "Two", "Stale speech completions cannot stop the new chat's reply")
        reader.toggle(next, text: "Two", app: app)
        try check(reader.current == nil && output.stops >= 2, "A second press stops playback")
        output.fail = true
        reader.toggle(first, text: "Test", app: app)
        try check(reader.current == nil && reader.issue != nil && app.conversations.allSatisfy { $0.messages.isEmpty },
                  "Speech failure is recoverable and reading never adds a chat message")
        try fileComparisons()
        try projectWindowFrames(root: root, defaults: defaults)
    }

    @MainActor private static func projectWindowFrames(root: URL, defaults: UserDefaults) throws {
        let state = root.appendingPathComponent("project-geometry")
        let config = LaunchConfiguration(projectRoot: root, python: root, stateDirectory: state)
        var first = Conversation(), second = Conversation()
        first.workspacePath = root.appendingPathComponent("window-a").path
        second.workspacePath = root.appendingPathComponent("window-b").path
        let screen = NSScreen.main!.visibleFrame
        func launch() -> (AppModel, NSWindow) {
            let desktop = DesktopPresentation(stateDirectory: state, defaults: defaults, presentsWindows: false, pointerLocation: nil)
            let app = AppModel(configuration: config, uiDefaults: defaults, desktop: desktop)
            app.conversations = [first, second]
            app.selectedID = first.id
            let window = NSWindow(contentRect: NSRect(x: 100, y: 50, width: 960, height: 630),
                                  styleMask: [.titled, .resizable, .closable], backing: .buffered, defer: false)
            window.isReleasedWhenClosed = false
            desktop.attach(window: window, app: app)
            return (app, window)
        }
        func setFrame(_ window: NSWindow, _ offset: CGFloat) -> NSRect {
            let frame = NSRect(x: screen.minX + offset, y: screen.minY + 8,
                               width: min(screen.width - offset, 950 + offset), height: min(screen.height - 8, 650))
            window.setFrame(frame, display: false)
            return window.frame
        }
        let (app, window) = launch()
        let classicA = setFrame(window, 10)
        app.selectedID = second.id
        let classicB = setFrame(window, 52)
        app.selectedID = first.id
        try check(window.frame == classicA && classicA != classicB, "Changing projects restores the original AppKit parent rectangle")
        app.desktop.enable(animated: false)
        let floatingA = setFrame(window, 32)
        app.selectedID = second.id
        let floatingB = setFrame(window, 74)
        app.selectedID = first.id
        try check(window.frame == floatingA && floatingA != floatingB,
                  "Cube workspaces restore their own frames, separate from the classic window")
        app.desktop.restoreWindow()
        try check(window.frame == classicA, "Returning from the cube restores this project's regular position")
        app.selectedID = second.id
        try check(window.frame == classicB, "Another project's classic position survives a switch made inside the cube")
        app.selectedID = first.id
        app.shutdown()
        window.close()
        let (reopened, freshWindow) = launch()
        defer { reopened.shutdown(); freshWindow.close() }
        try check(freshWindow.frame == classicA, "Attaching a fresh window restores project geometry across launches")
        reopened.selectedID = second.id
        reopened.desktop.enable(animated: false)
        try check(freshWindow.frame == floatingB, "After a restart the cube still uses the second project's floating position")
    }
}
