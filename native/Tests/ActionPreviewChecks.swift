import AppKit
import SwiftUI
import WebKit

extension NativeChecks {
    @MainActor static func actionPreviewChecks(fixture: URL, python: URL, root: URL) async throws {
        let suite = "pm-preview-" + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        let configuration = LaunchConfiguration(projectRoot: fixture, python: python, stateDirectory: root.appendingPathComponent("preview"))
        let app = AppModel(configuration: configuration, uiDefaults: defaults)
        defer { app.shutdown(); defaults.removePersistentDomain(forName: suite) }
        app.cloudConsent = true
        let id = app.selectedID!, index = app.conversations.firstIndex { $0.id == id }!
        app.conversations[index].provider = "codex"
        app.conversations[index].messages = [ChatMessage(role: "user", text: "Проверь, что фильтр показывает только готовые задачи."),
                                             ChatMessage(role: "assistant", text: "Открыл доску проекта. Проверяю фильтр «Готово».")]
        let state = app.execution(for: id)
        state.running = true; state.requestID = "watch"; state.workspaceToolsAllowed = true
        state.startedAt = Date()
        state.workspaceToolBinding = app.workspaceToolBinding(app.conversations[index])
        app.agentGrants[id] = AgentAccessGrant(token: "fixture", workspace: nil)
        app.rememberedAgentAccess = [RememberedAgentAccess(conversationID: id, workspace: nil)]

        let browser = NativeBrowserTab()
        let panel = app.workspacePanels.upper
        let chatTab = panel.open(.conversation(id))
        let browserTab = panel.open(.browser(browser), activate: false)!
        try check(panel.selectedID == chatTab, "Background tab leaves its source chat and focus intact")
        browser.webView.frame = CGRect(x: 0, y: 0, width: 960, height: 600)
        let url = URL(string: "https://northstar.invalid/work?token=PRIVATE")!
        browser.webView.loadHTMLString("""
        <meta charset="utf-8"><style>
        body {margin:0; background:#101e2d; color:white; font:24px -apple-system}
        header {padding:24px 40px; color:#76edd5; font-weight:600; border-bottom:1px solid #345}
        main {padding:26px 40px} h1 {margin:0; font-size:41px} article {background:#213448;
        border-radius:20px; padding:30px 36px; margin-top:20px}
        button {position:absolute; top:108px; left:680px; width:200px; height:64px; border-radius:32px;
        border:0; background:#6deacf; color:#10253a; font:600 24px -apple-system}
        </style><header>✧　NORTHSTAR　 /　 Studio</header>
        <main><h1>Доска проекта</h1><br>
        <button onclick="document.getElementById('todo').remove()">Готово</button>
        <article>✓　Прототип первого экрана</article><article>✓　Адаптивная вёрстка</article>
        <article id="todo">○　Ждёт проверки</article></main>
        """, baseURL: url)
        for _ in 0..<200 where browser.webView.isLoading || browser.currentURL != url {
            try await Task.sleep(for: .milliseconds(40))
        }
        let target: JSONValue = .string(browser.id.uuidString)
        let snapshot = try await app.executeWorkspaceTool("pm_browser_inspect", args: .object(["browser_id": target]), state: state, request: "watch")
        try check(snapshot["text"].text.contains("Ждёт проверки"), "A real WebKit test page is inspectable")
        let action: JSONValue = .object(["browser_id": target, "action": .string("click"), "element_id": .string("1"),
                                         "snapshot_id": snapshot["snapshot_id"], "text": .string("")])
        let result = try await app.executeWorkspaceTool("pm_browser_action", args: action, state: state, request: "watch")
        try check(result["ok"].flag && result["previewTarget"].isNull && result["image_url"].isNull,
                  "Click metadata and viewer frames stay out of the model's result")
        let observed = try await app.executeWorkspaceTool("pm_browser_inspect", args: .object(["browser_id": target]), state: state, request: "watch")
        try check(!observed["text"].text.contains("Ждёт проверки"), "An immediate follow-up observes the changed page")
        for _ in 0..<100 where state.preview.item?.waiting == true {
            try await Task.sleep(for: .milliseconds(40))
        }
        guard let item = state.preview.item, let marker = item.marker, let frame = item.frame else {
            throw NativeError.message("Missing real WebKit action preview")
        }
        try check(item.title == "northstar.invalid" && item.action == .click && item.source == .browser(browser.id),
                  "Browser preview only labels the host, never the path, query, or form values")
        try check(abs(marker.x - 780 / 960.0) < 0.001 && abs(marker.y - 140 / 600.0) < 0.001,
                  "Browser dot is centered on the control, normalized to the viewport")
        try check(frame.image.width > 300 && frame.image.height > 200, "Offscreen WebKit returned a usable preview")
        try check(item.browserHit != nil, "Follow-up inspection preserves a recent click in the same viewport")
        let rect = ActionPreviewImage.fitted(image: CGSize(width: 600, height: 300), in: CGSize(width: 400, height: 400))
        try check(rect == CGRect(x: 0, y: 100, width: 400, height: 200), "Cursor geometry accounts for letterboxing")
        for room in [CGSize(width: 826, height: 500), CGSize(width: 304, height: 366)] {
            let landscape = CGSize(width: 1200, height: 750)
            let small = ActionPreviewLayout(available: room, image: landscape, expanded: false, folded: false)
            let large = ActionPreviewLayout(available: room, image: landscape, expanded: true, folded: false)
            let pill = ActionPreviewLayout(available: room, image: landscape, expanded: true, folded: true)
            try check(small.width < room.width && small.height < room.height / 2 && large.width > small.width &&
                      large.width <= room.width && large.height <= room.height && pill.pictureHeight == 0 && pill.height == 34,
                      "Floating preview stays compact and zoom is bounded by the transcript")
            let corner = small.position(CGPoint(x: 1, y: 0), drag: CGSize(width: -4000, height: 4000))
            try check(corner == CGPoint(x: 0, y: 1) && small.travel.width + small.width == room.width &&
                      small.travel.height + small.height == room.height, "Preview title drag clamps inside each chat")
        }
        if let output = LaunchConfiguration.argument("--workspace-ui-directory") {
            let dir = URL(fileURLWithPath: output)
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try await galleryRender(ChatView(model: app), size: CGSize(width: 850, height: 720), dark: true, to: dir.appendingPathComponent("watch.png"))
            try await galleryRender(ChatView(model: app, conversationID: id, panel: panel), size: CGSize(width: 328, height: 560), dark: false, to: dir.appendingPathComponent("watch-side.png"))
        }
        app.workspacePanels.toggleExpansion(.lower)
        app.revealAgentBrowser(browser.id)
        try check(panel.selectedID == browserTab && app.workspacePanels.expanded == nil && panel.visible,
                  "Reveal opens the exact observed page, even behind another expanded panel")
        let bounds = browser.webView.bounds
        let revision = browser.navigationRevision
        // Exercise PM's actual browser-action path in a nonactivating test
        // window. The fixture never opens a site or sends system input.
        app.duck.attachWalk()
        app.duck.setWalking(true)
        guard let walker = app.duck.walk else { throw NativeError.message("No desktop companion") }
        let matching = ActionPreview.BrowserHit(action: .click, marker: marker, revision: revision,
                                                urlHash: url.hashValue, bounds: bounds)
        app.watchPage(browser, action: .click, state: state, request: "watch", target: matching)
        try check(walker.trail.focus == nil, "Detached browser tabs cannot supply a desktop click")
        let area = NSScreen.screens.first!.visibleFrame
        let stage = NSPanel(contentRect: CGRect(x:area.minX+10,y:area.minY+10,width:bounds.width,height:bounds.height),
                            styleMask:[.nonactivatingPanel,.borderless],backing:.buffered,defer:false)
        stage.isReleasedWhenClosed = false
        stage.ignoresMouseEvents = true
        stage.hidesOnDeactivate = false
        stage.alphaValue = 0
        stage.contentView = browser.webView
        stage.orderBack(nil)
        defer { stage.contentView = nil; stage.orderOut(nil) }
        let fresh = try await app.executeWorkspaceTool("pm_browser_inspect", args: .object(["browser_id": target]), state: state, request: "watch")
        let next: JSONValue = .object(["browser_id":target, "action":.string("click"), "element_id":.string("1"),
                                       "snapshot_id":fresh["snapshot_id"], "text":.string("")])
        _ = try await browser.webView.evaluateJavaScript("document.querySelector('button').onclick=()=>{document.title='Observed'};true")
        _ = try await app.executeWorkspaceTool("pm_browser_action", args: next, state: state, request: "watch")
        let expected = stage.convertPoint(toScreen: CGPoint(x:780,y:460))
        try check(walker.trail.focus?.request == "watch" && walker.trail.focus.map {
            DuckTrail.distance($0.point, expected) < 2
        } == true, "A real WebKit agent click guides Duck to its control, including the flipped Y origin")
        walker.release("watch")
        app.watchPage(browser, action: .click, state: state, request: "stale", target: matching)
        try check(walker.trail.focus == nil, "Stale calls cannot move Duck")
        stage.contentView = nil
        stage.orderOut(nil)
        app.duck.setWalking(false)
        for hit in [
            ActionPreview.BrowserHit(action: .click, marker: marker, revision: revision - 1, urlHash: url.hashValue, bounds: bounds),
            ActionPreview.BrowserHit(action: .click, marker: marker, revision: revision, urlHash: nil, bounds: bounds),
            ActionPreview.BrowserHit(action: .click, marker: marker, revision: revision, urlHash: url.hashValue, bounds: .zero)
        ] {
            _ = state.preview.page(browser, action: .click, target: hit)
            try check(state.preview.item?.browserHit == nil, "Navigation, address changes and resize invalidate the target")
        }
        app.watchPage(browser, action: .inspect, state: state, request: "watch")
        panel.close(browserTab)
        try await Task.sleep(for: .milliseconds(150))
        try check(state.preview.item == nil, "Closing a tab destroys its picture")
        let messenger = NativeBrowserTab(store: .nonPersistent(), messenger: .telegram)
        app.watchPage(messenger, action: .inspect, state: state, request: "watch")
        try check(state.preview.item == nil, "An inspection of a messenger selection cannot start page capture")
        messenger.close()

        let (image, width, height) = try ComputerUseController.encode(frame.image)
        let jpeg = image.base64EncodedString()
        var packet: [String: JSONValue] = ["event": .string("computer_preview"), "phase": .string("done"),
            "request_id": .string("stale"), "conversation_id": .string(id.uuidString), "action": .string("get_app_state"),
            "app": .string("Preview"), "frame": .string(jpeg)]
        app.receiveExecutionEvent(.object(packet), state: state)
        try check(state.preview.item == nil, "Late frames cannot enter the next task")
        packet["request_id"] = .string("watch"); packet["conversation_id"] = .string(UUID().uuidString)
        app.receiveExecutionEvent(.object(packet), state: state)
        try check(state.preview.item == nil, "A different conversation cannot supply a frame")
        packet["conversation_id"] = .string(id.uuidString)
        app.receiveExecutionEvent(.object(packet), state: state)
        let encodedFrame = packet
        packet["frame"] = nil; packet["action"] = .string("click"); packet["phase"] = .string("start")
        packet["x"] = .number(Double(width) / 2); packet["y"] = .number(Double(height) / 4)
        app.receiveExecutionEvent(.object(packet), state: state)
        for _ in 0..<100 where state.preview.item?.frame == nil { try await Task.sleep(for: .milliseconds(10)) }
        try check(state.preview.item?.action == .click && state.preview.item?.marker == CGPoint(x: 0.5, y: 0.25),
                  "A click before decoding finishes uses the unscaled screenshot")
        try check(state.agentItems.isEmpty && state.agentReceipt.isNull && state.workLog.isNull &&
                  !String(decoding: try JSONEncoder().encode(app.conversations), as: UTF8.self).contains(jpeg),
                  "No preview data enters work logs or the conversation archive")
        packet["app"] = .string("Other")
        app.receiveExecutionEvent(.object(packet), state: state)
        try check(state.preview.item?.frame == nil && state.preview.item?.marker == nil, "Switching apps cannot reuse another app's pixels")
        let capture = ComputerCapture(originX: 100, originY: 120, pointsPerPixel: 2, width: 800, height: 400, pid: 55, app: "Fixture")
        let zoom: JSONValue = .object(["image_url": .string("data:image/jpeg;base64," + jpeg), "region": .array([.number(100), .number(50), .number(300), .number(150)])])
        state.preview.computerCapture(zoom, mapping: capture, zoom: true)
        for _ in 0..<100 where state.preview.item?.frame == nil { try await Task.sleep(for: .milliseconds(10)) }
        state.preview.step(.init(action: "click"), at: try capture.point(150, 100), mapping: capture)
        try check(state.preview.item?.marker == CGPoint(x: 0.25, y: 0.5), "Claude zoom and Retina offsets map to the correct location")
        state.preview.step(.init(action: "type"), at: nil, mapping: capture)
        try check(state.preview.item?.marker == nil && state.preview.item?.action == .type, "Keyboard actions do not fake a click")
        let old = state.preview.item!.id
        app.receiveExecutionEvent(.object(encodedFrame), state: state)
        app.stopWorkspaceTools(for: state)
        state.preview.show(frame, for: old)
        app.receiveExecutionEvent(.object(packet), state: state)
        try await Task.sleep(for: .milliseconds(100))
        try check(state.preview.item == nil, "Stop discards pixels and rejects late callbacks before the provider answers")
        state.workspaceToolsAllowed = true
        app.receiveExecutionEvent(.object(encodedFrame), state: state)
        try check(state.preview.item != nil, "An authorized preview can start again")
        app.discardAgentGrants(for: id, forgetSelection: false)
        app.receiveExecutionEvent(.object(encodedFrame), state: state)
        try await Task.sleep(for: .milliseconds(100))
        try check(state.preview.item == nil, "Revoking access during decoding removes the preview and rejects new frames")
        state.clearTurn()
    }
}
