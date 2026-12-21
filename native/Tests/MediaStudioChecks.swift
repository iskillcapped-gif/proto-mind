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
        let navigation = try await js("""
            go('home');
            const cards=document.querySelectorAll('.tile');
            if(cards.length!==6)return false;
            document.querySelector('[data-tool=music]').click();
            const song=document.querySelector('textarea');
            song.value="An evening train";song.dispatchEvent(new Event("input",{bubbles:true}));
            if(document.querySelector('[data-field="brief"]')||document.querySelector('.track-rail')||draft.items[0].kind!=='music')return false;
            go('avatar');
            if(draft.items[0].model!=='gwm_avatar'||model.gwm_avatar.avatars.length<2)return false;
            document.querySelector('[data-choice=audio]').click();
            if(!('narration' in draft.items[0])||document.querySelector('textarea'))return false;
            document.querySelector('[data-choice=text]').click();
            go('music');
            if(document.querySelector('textarea').value!=="An evening train")return false;
            go('edit');
            return draft.items.length===2 && draft.ratio==='9:16';
            """)
        try check(navigation as? Bool == true, "The six Studio workspaces keep song, avatar and storyboard edits separate")
        let sideEdits = try await js("""
            go('avatar');
            const first=draft.items[0];
            first.prompt='Hello, from one'; first.voice='clara';
            selectNarration(first,'audio');
            first.narration='local-a';
            const second=blank('avatar','gwm_avatar');
            second.prompt='Hello, from two'; selectNarration(second,'audio');
            selectNarration(first,'text');
            if(first.prompt!=='Hello, from one'||first.voice!=='clara'||'narration' in first)return false;
            selectNarration(first,'audio');
            if(first.narration!=='local-a'||'prompt' in first||'voice' in first)return false;
            delete plans.avatar; go('edit');
            return draft.items.length===2;
            """)
        try check(sideEdits as? Bool == true, "A presenter keeps its own alternate script and recording outside the order")
        studio.sharedChanges.send((UUID(), ["asset": .object(["id": .string("foreign")])]))
        studio.sharedChanges.send((id, ["asset": .object(["id": .string("mine")])]))
        let scoped = try await js("return db.assets.length===1 && db.assets[0].id==='mine' && draft.items.length===2")
        try check(scoped as? Bool == true, "Studio shares local imports only with tabs of the owning conversation")
        _ = try await js("db.assets=[];")
        let captures = LaunchConfiguration.argument("--studio-capture")
        if let captures {
            try FileManager.default.createDirectory(atPath: captures, withIntermediateDirectories: true)
            _ = try await js("""
                draft.items[0].prompt = 'Ночной океан. Голубые полосы света собираются в куб над волнами.';
                draft.items[1].prompt = 'Новая идея начинается с одной искры.';
                Object.assign(plans.music.items[0],{title:'Ночной экспресс',prompt:'Мечтательный синти-поп. Звук колёс задаёт ритм, мягкий женский вокал.'});
                paint()
                """)
            for (page, width) in [("home", 1050), ("home", 760), ("avatar", 930), ("music", 930),
                                  ("effect", 810), ("video", 930), ("speech", 930), ("edit", 790),
                                  ("accounts", 790), ("edit", 360), ("director", 360), ("home", 360),
                                  ("music", 360), ("avatar", 360), ("accounts", 360)] {
                owner.setContentSize(NSSize(width: CGFloat(width), height: 696))
                container.layoutSubtreeIfNeeded()
                _ = try await js("go('\(page)');")
                try await Task.sleep(for: .milliseconds(150))
                let fits = try await js("return main.clientWidth >= main.scrollWidth && innerWidth <= " + String(width)
                    + " && Array.from(document.querySelectorAll('button,select,input,textarea')).every(b=>b.getBoundingClientRect().right<=innerWidth+2)")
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
        try await studioTabChecks(config: config, root: root)
    }

    @MainActor private static func studioTabChecks(config: LaunchConfiguration, root: URL) async throws {
        let suite = "test.studio-tabs." + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        let panelDir = root.appendingPathComponent("standalone-tabs")
        let desktop = DesktopPresentation(stateDirectory: panelDir, defaults: defaults, presentsWindows:false, pointerLocation:nil)
        let app = AppModel(configuration: LaunchConfiguration(projectRoot:config.projectRoot, python:config.python,
                                                              stateDirectory:panelDir),uiDefaults:defaults,desktop:desktop)
        defer { app.shutdown(); defaults.removePersistentDomain(forName:suite) }
        let owner = NSWindow(contentRect:NSRect(x:0,y:0,width:960,height:680),styleMask:.borderless,backing:.buffered,defer:false)
        owner.isReleasedWhenClosed=false
        defer { owner.orderOut(nil) }
        desktop.attach(window:owner,app:app)
        let initial = app.selectedID!
        app.setComposer("Private unsent text")
        let count = app.conversations.count
        let a = desktop.companions.surface(.first), b = desktop.companions.surface(.second)
        let browser = NativeBrowserTab()
        let tab = a.panel.open(.browser(browser))!
        app.openStudioTab(in:a.panel)
        guard let (first,screen) = a.panel.studioTab(for:initial) else { throw NativeError.message("No Studio tab") }
        try check(a.visible && a.expanded && a.panel.selectedID == first && screen.destination === a.presentations &&
                  app.presentations.pages.isEmpty && a.presentations.pages.isEmpty && !browser.closed,
                  "Studio enters the requested real side window, keeping existing tabs and no modal editor")
        a.panel.selectedID = tab
        app.openMediaStudio(initial,in:a.presentations)
        try check(a.panel.tabs.count == 2 && a.panel.selectedID == first && a.panel.studioTab(for:initial)?.1 === screen,
                  "Composer shortcut returns to the same editor without duplicating it")
        app.openStudioTab(in:b.panel)
        try check(b.visible && b.expanded && b.panel.studioTab(for:initial)?.1 !== screen &&
                  app.selectedID == initial && app.composer == "Private unsent text" && app.conversations.count == count,
                  "The second window has its own Studio and preserves the owner and unsent text")
        let inner = app.workspacePanels.upper
        app.openStudioTab(in:inner,owner:initial)
        try check(inner.studioTab(for:initial)?.0 == inner.selectedID && inner.visible,
                  "The embedded split supports the same real Studio tab")
        a.panel.close(first)
        try check(a.panel.selectedID == tab && !browser.closed && b.panel.studioTab(for:initial) != nil,
                  "Closing one Studio leaves the browser and the other Studio intact")
        inner.closeAll(); b.panel.closeAll(); a.panel.closeAll()
    }
}
