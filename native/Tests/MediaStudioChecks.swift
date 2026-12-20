import AppKit
import SwiftUI
import os
import WebKit

extension NativeChecks {
    @MainActor
    static func studioChecks(fixture: URL, python: URL, root: URL) async throws {
        let fence = String(repeating: "\u{60}", count: 3)
        let example = "Intro\n" + fence + "pm-media\n" + """
        {"ratio":"9:16","items":[{"kind":"video","prompt":"Blue light trails over water at night. <b>Northstar</b>","duration":6},{"kind":"speech","prompt":"Bring your ideas to life."}]}
        """ + "\n" + fence
        let draft = StudioScript.find(example)
        try check(draft?.count == 2 && draft?.rest == "Intro" &&
                  StudioScript.find(example.replacingOccurrences(of: "prompt", with: "asset")) == nil,
                  "Studio offers plain assistant plans and keeps non-plan replies intact")
        try check(StudioRoute.suno.url(link: "https://suno.com/song/track")?.path == "/song/track" &&
                  StudioRoute.suno.url(link: "https://other.example/song/track")?.absoluteString == StudioRoute.suno.site,
                  "Studio links stay at known services")
        _ = NSApplication.shared
        let state = root.appendingPathComponent("studio-profile")
        let config = LaunchConfiguration(projectRoot: fixture, python: python, stateDirectory: state)
        let defaultsName = "test.studio." + UUID().uuidString
        let defaults = UserDefaults(suiteName: defaultsName)!
        defer { defaults.removePersistentDomain(forName: defaultsName) }
        let app = AppModel(configuration: config, uiDefaults: defaults)
        defer { app.shutdown() }
        await app.start()
        guard let id = app.selectedID else { throw NativeError.message("Missing test chat") }
        let studio = app.studio
        let screen = StudioPageModel(model: app, chat: id, page: "edit", assistant: example, destination: app.presentations)
        let owner = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 790, height: 696),
                             styleMask: .borderless, backing: .buffered, defer: false)
        owner.isReleasedWhenClosed = false
        var dismissed = false
        let container = NSHostingView(rootView: StudioPage(screen: screen)
            .environment(\.workspaceInline, true).environment(\.workspaceDismiss, { dismissed = true })
            .environment(\.colorScheme, .dark))
        owner.contentView = container
        container.frame = NSRect(x: 0, y: 0, width: 790, height: 696)
        container.layoutSubtreeIfNeeded()
        defer { screen.end(); owner.contentView = nil; owner.orderOut(nil) }
        for _ in 0..<200 where studio.drafts[id] == nil && screen.error == nil {
            try await Task.sleep(for: .milliseconds(50))
        }
        guard let web = screen.web, studio.drafts[id]?["items"].items.count == 2 else {
            throw NativeError.message("Studio did not open in WebKit. " + (screen.error ?? "Check the local bridge"))
        }
        func js(_ source: String) async throws -> Any? {
            try await web.callAsyncJavaScript(source, arguments: [:], in: nil, contentWorld: .page)
        }
        let controls = try await js("""
            return loaded && draft.ratio === '9:16' && document.querySelectorAll('textarea').length===2
                && document.querySelector('textarea').value.includes('<b>Northstar</b>') &&
                !document.querySelector('.card script') && !db.credential && linked.length === 0
                && Object.keys(db.routes).length===5;
            """)
        try check(!web.configuration.websiteDataStore.isPersistent && controls as? Bool == true,
                  "WebKit displays validated scene text with four services and no keys")
        let captures = LaunchConfiguration.argument("--studio-capture")
        if let captures {
            _ = try await js("draft.items[0].prompt = 'Blue light trails over water. A glowing cube rises above the waves.'; paint()")
            for (page, width) in [("edit", 790), ("accounts", 790), ("edit", 360), ("director", 360)] {
                owner.setContentSize(NSSize(width: CGFloat(width), height: 696))
                container.layoutSubtreeIfNeeded()
                _ = try await js("go('\(page)');")
                try await Task.sleep(for: .milliseconds(150))
                let fits = try await js("return main.clientWidth >= main.scrollWidth && innerWidth <= " + String(width))
                try check(fits as? Bool == true, "Studio fits within the host width")
                let image = try await web.takeSnapshot(configuration: nil)
                if let data = image.tiffRepresentation, let rep = NSBitmapImageRep(data: data),
                   let png = rep.representation(using: .png, properties: [:]) {
                    try png.write(to: URL(fileURLWithPath: captures).appendingPathComponent("\(page)-\(width).png"))
                }
            }
            _ = try await js("go('edit');")
        }
        _ = try await js("action('review',{plan:draft});")
        for _ in 0..<100 where screen.prompt == nil && screen.error == nil { try await Task.sleep(for: .milliseconds(50)) }
        guard case .quote(let quote) = screen.prompt else {
            throw NativeError.message("Missing Studio review. " + (screen.error ?? ""))
        }
        try check(quote["routes"].items.map(\.text) == ["eleven", "google"] &&
                  !studio.busy && !FileManager.default.fileExists(atPath: state.appendingPathComponent("studio-v1").path),
                  "Real Swift quote is read-only until approved")
        screen.prompt = nil
        screen.push("cancel")
        let blocked = OSAllocatedUnfairLock(initialState: false)
        let release = DispatchSemaphore(value: 0)
        let preference = "proto-mind.studio.v1." + ChatHistoryFormat.hash(Data(state.standardizedFileURL.path.utf8))
        defaults.set(["eleven"], forKey: preference)
        let delayed = MediaStudio(configuration: config, defaults: defaults, readKey: { _ in
            guard !Thread.isMainThread else { throw NativeError.message("Blocking Studio credential read") }
            blocked.withLock { $0 = true }
            guard release.wait(timeout: .now() + 10) == .success else { throw CancellationError() }
            return "fixture-only"
        })
        defer { delayed.shutdown(); release.signal() }
        // Not a valid quote. A regression can only trigger local validation, never a real order.
        let pending = Task { @MainActor in
            try await delayed.run(id, quote: .object(["routes": .array([.string("eleven")])]))
        }
        for _ in 0..<100 where !blocked.withLock({ $0 }) { try await Task.sleep(for: .milliseconds(20)) }
        try check(blocked.withLock { $0 } && delayed.busy, "Studio can stop while waiting for the vault")
        delayed.stop(id)
        release.signal()
        try await pending.value
        try check(!delayed.busy && delayed.results[id]?["status"].text == "stopped"
                  && !FileManager.default.fileExists(atPath: state.appendingPathComponent("studio-v1").path),
                  "A late key cannot restart a cancelled Studio order")
        if let source = LaunchConfiguration.argument("--studio-media") {
            let sound = try await studio.rpc("import", chat: id, ["path": .string(source)])
            let clip = JSONValue.object(["kind": .string("music"), "asset": sound["id"]])
            let plan = JSONValue.object(["items": .array([clip]), "ratio": .string("16:9")])
            let local = try await studio.rpc("quote", chat: id, ["plan": plan])
            try check(local["routes"].items.isEmpty, "Local Studio editing needs no external service")
            try await studio.run(id, quote: local)
            guard let result = studio.results[id], result["status"].text == "ready" else {
                throw NativeError.message("Studio mix did not finish")
            }
            let asset = try await studio.resolve(id, asset: result["output"].text)
            let bytes = try Data(contentsOf: asset.url)
            try check(bytes.count > 50 && asset.url.pathExtension == "m4a", "Mac Studio can open a completed local mix")
        }
        let check = try await js("go('accounts'); return document.querySelectorAll('.info .card').length")
        try Self.check(check as? Int == 5, "All five sign-in routes render in the four-service catalog")
        app.setConversationDraft("preserve me", id: id)
        _ = try await js("post('brief',{text:'Do not replace a draft'});")
        for _ in 0..<50 where screen.error == nil { try await Task.sleep(for: .milliseconds(30)) }
        try Self.check(screen.error != nil && app.composer == "preserve me", "AI Studio never overwrites a draft")
        app.setConversationDraft("", id: id)
        _ = try await js("post('brief',{text:'Trailer'});")
        for _ in 0..<50 where !app.composer.hasSuffix("Trailer") { try await Task.sleep(for: .milliseconds(30)) }
        try Self.check(app.composer.hasPrefix("🎬 ") && app.composer.hasSuffix("Trailer") && dismissed && !app.isRunning(id),
                       "Native Studio puts a visible brief in the owning chat without sending")
    }
}
