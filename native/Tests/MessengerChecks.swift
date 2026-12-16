import AppKit
import WebKit

extension NativeChecks {
    @MainActor
    static func messengerConnections(root: URL) async throws {
        _ = NSApplication.shared
        let profile = root.appendingPathComponent("messenger-ui")
        let telegram = MessengerService.telegram, whatsapp = MessengerService.whatsapp
        try check(telegram.storeID(profile: profile) == telegram.storeID(profile: profile)
                  && telegram.storeID(profile: profile) != whatsapp.storeID(profile: profile)
                  && telegram.storeID(profile: profile) != telegram.storeID(profile: root),
                  "Messenger login stores persist by exact profile and service")
        for value in ["http://web.telegram.org/a/", "https://web.telegram.org.evil.invalid/", "https://user@web.telegram.org/", "https://web.whatsapp.com/"] {
            try check(!telegram.accepts(URL(string: value)!), "Telegram cannot reuse its signed-in browser for an unrelated origin")
        }
        let app = AppModel(configuration: LaunchConfiguration(projectRoot: root, python: root, stateDirectory: profile))
        defer { app.shutdown() }
        let browser = NativeBrowserTab(store: app.messengers.store(telegram), messenger: telegram)
        let second = NativeBrowserTab(store: app.messengers.store(telegram), messenger: telegram)
        let ordinary = NativeBrowserTab()
        let whatsappBrowser = NativeBrowserTab(store: .nonPersistent(), messenger: whatsapp)
        defer { whatsappBrowser.close() }
        let agent = try await whatsappBrowser.webView.evaluateJavaScript("navigator.userAgent") as? String ?? ""
        try check(agent.contains("Version/17.0") && agent.contains("Safari/"),
                  "WhatsApp Web receives the Safari compatibility version missing from stock WKWebView")
        let panel = app.workspacePanels.upper
        panel.open(.browser(browser)); app.desktop.companions.surface(.second).panel.open(.browser(second))
        app.workspacePanels.lower.open(.browser(ordinary))
        try check(browser.webView.configuration.websiteDataStore.isPersistent
                  && !ordinary.webView.configuration.websiteDataStore.isPersistent,
                  "Messenger sign-in persists while ordinary browsing stays ephemeral")
        let url = telegram.url
        browser.webView.frame = NSRect(x: 0, y: 0, width: 800, height: 600)
        browser.webView.loadHTMLString("<html><body><p id='one'>Selected message</p><p>Private neighbour</p></body></html>", baseURL: url)
        try await awaitMessenger { !browser.webView.isLoading && browser.webView.url == url }
        try await Task.sleep(for: .milliseconds(100))
        var rejected = false
        do { _ = try await browser.capturePage() } catch { rejected = true }
        try check(rejected, "Discussing a messenger requires an explicit text selection")
        _ = try await browser.webView.evaluateJavaScript("const r = document.createRange(); r.selectNodeContents(document.getElementById('one')); window.getSelection().addRange(r); true")
        let selected = try await browser.capturePage()
        try check(selected.selection && selected.text == "Selected message" && !selected.text.contains("neighbour"),
                  "Only selected messages enter the bounded untrusted-source snapshot")
        try check(browser.downloads === app.downloads && ordinary.downloads === app.downloads,
                  "Messengers and ordinary tabs use the owning app's download shelf")
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        let file = root.appendingPathComponent("browser-download.md")
        let conflict = root.appendingPathComponent("arrived-during-transfer.md")
        let staged = try BrowserDownloadStage(conflict)
        try Data("partial".utf8).write(to: staged.partial)
        try check(!FileManager.default.fileExists(atPath: conflict.path), "Only a finished download appears in the selected folder")
        try Data("other program".utf8).write(to: conflict)
        var conflictRefused = false
        do { try staged.publish() } catch { conflictRefused = true }
        staged.discard()
        try check(conflictRefused && (try Data(contentsOf: conflict)) == Data("other program".utf8)
                  && !FileManager.default.fileExists(atPath: staged.partial.deletingLastPathComponent().path),
                  "Finishing or cancelling a transfer preserves files created during the download")
        let suite = "temporary-" + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        var chooseCount = 0
        let downloads = BrowserDownloads(directory: profile, defaults: defaults) { _, _, reply in
            chooseCount += 1
            reply(chooseCount == 1 ? file : nil)
        }
        try check(!BrowserDownloads.accepts(URL(string: "blob:https://foreign.invalid/id"), from: url)
                  && !BrowserDownloads.accepts(file, from: url)
                  && BrowserDownloads.accepts(URL(string: "blob:https://web.telegram.org/id"), from: url)
                  && BrowserDownloads.suggested("../../test.md") == "test.md",
                  "Downloads never allow local file links or foreign blob origins")
        browser.downloads = downloads
        let script = """
        (() => {
            const item = document.createElement('a');
            item.href = URL.createObjectURL(new Blob(['# Offline download'], { type: 'text/markdown' }));
            item.download = 'sample.md'; document.body.appendChild(item); item.click(); item.remove();
            return true;
        })()
        """
        _ = try await browser.webView.evaluateJavaScript(script)
        try await awaitMessenger { chooseCount == 1 && !downloads.busy }
        let restored = BrowserDownloads(directory: profile, defaults: defaults)
        try check(restored.rows.first?.file == file && restored.rows.first?.status == .finished
                  && (try String(contentsOf: file, encoding: .utf8)) == "# Offline download",
                  "A real WebKit blob download from a messenger goes to its chosen location")
        var target = Conversation()
        target.draft = "Review this"
        let mainID = app.selectedID
        app.composer = "Keep the main draft"
        app.conversations.append(target)
        try app.useDownload(file, in: target.id)
        let after = try ChatStore(directory: profile).load().conversations.first { $0.id == target.id }
        try check(after?.draft == "Review this\n\n«browser-download.md»\n# Offline download"
                  && after?.messages.isEmpty == true && after?.workspacePath == nil
                  && app.selectedID == mainID && app.composer == "Keep the main draft",
                  "A messenger download appends only to the chosen draft and grants no folder access")
        app.conversations[app.conversations.count - 1].archived = true
        var refused = false
        do { try app.useDownload(file, in: target.id) } catch { refused = true }
        try check(refused, "An archived conversation cannot receive a late download")
        _ = try await browser.webView.evaluateJavaScript(script)
        try await awaitMessenger { chooseCount == 2 && !downloads.busy }
        downloads.clear()
        try check(FileManager.default.fileExists(atPath: file.path)
                  && BrowserDownloads(directory: profile, defaults: defaults).rows.isEmpty,
                  "Declining and clearing history do not delete the saved file")
        await app.messengers.clear(telegram, app: app)
        try check(panel.tabs.isEmpty && app.desktop.companions.surface(.second).panel.tabs.isEmpty
                  && app.workspacePanels.lower.tabs.count == 1 && browser.closed && second.closed && !ordinary.closed,
                  "Resetting one messenger closes its views in all surfaces without closing ordinary tabs")
    }

    @MainActor
    static func awaitMessenger(_ condition: () -> Bool) async throws {
        let deadline = Date().addingTimeInterval(20)
        while !condition(), Date() < deadline { try await Task.sleep(for: .milliseconds(20)) }
        guard condition() else { throw NativeError.message("Messenger fixture did not reach its expected boundary") }
    }
}
