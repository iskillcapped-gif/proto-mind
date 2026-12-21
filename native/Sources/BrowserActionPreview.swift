import AppKit
import WebKit

extension WorkspacePanelModel {
    /// Agent tabs start in the background, including popups. The originating
    /// conversation (or an unrelated task being viewed) keeps keyboard focus.
    func openAgentBrowser(_ url: URL, owner: UUID) throws -> NativeBrowserTab {
        let browser = NativeBrowserTab()
        browser.webView.frame = NSRect(x: 0, y: 0, width: 1024, height: 672)
        guard open(.browser(browser), activate: false) != nil else {
            browser.close()
            throw NativeError.message("Close a panel tab first.")
        }
        browser.bookmarkChatID = owner
        browser.openTab = { [weak self] link in _ = try? self?.openAgentBrowser(link, owner: owner) }
        browser.navigate(url.absoluteString)
        return browser
    }
}

extension NativeBrowserTab {
    func endAgentPreview() {
        if agentPreview?.item?.source == .browser(id) { agentPreview?.clear() }
        agentPreview = nil
    }
}

extension AppModel {
    func revealAgentBrowser(_ id: UUID) {
        guard let page = browserPages.first(where: { $0.browser.id == id && $0.browser.messenger == nil }),
              let tab = page.panel.tabs.first(where: {
                  if case .browser(let browser) = $0.content { return browser === page.browser }
                  return false
              }) else { return }
        if let companion = desktop.companions.surfaces.first(where: { $0.panel === page.panel }) {
            if !companion.visible { desktop.companions.toggle(companion.id) }
        } else {
            let position: WorkspacePanelPosition = page.panel === workspacePanels.lower ? .lower : .upper
            if let other = workspacePanels.expanded, other != position {
                workspacePanels.toggleExpansion(other)
            }
            workspacePanels.show(position)
        }
        page.panel.selectedID = tab.id
    }

    /// Observe only the tab touched by this tool. This snapshot is local and
    /// never alters the tool's response or delays a click, even if WebKit stalls.
    func watchPage(_ page: NativeBrowserTab, action: ActionPreview.Action, state: ConversationExecution,
                   request: String, target: ActionPreview.BrowserHit? = nil) {
        guard !page.closed, page.messenger == nil, (try? requireWorkspaceTurn(state, request)) != nil else { return }
        let preview = state.preview
        if page.agentPreview !== preview { page.endAgentPreview() }
        page.agentPreview = preview
        let id = preview.page(page, action: action, target: target)
        if let walk = duck.walk, target != nil, let hit = preview.item?.browserHit,
           let point = DuckWalk.point(in: page.webView, marker: hit.marker) {
            walk.attend(point, request: request)
        }
        preview.refresh(id) { [weak self, weak page, weak state] in
            // Wait for the next layout, including a navigation initiated by a
            // successful click. Stop after this page, not on future human input.
            for attempt in 0..<80 {
                do { try await Task.sleep(for: .milliseconds(attempt == 0 ? 90 : 160)) } catch { return }
                guard let self, let page, let state, !page.closed, page.messenger == nil,
                      page.agentPreview === state.preview, state.preview.item?.id == id,
                      state.running, state.workspaceToolsAllowed, state.requestID == request else { return }
                let web = page.webView
                guard page.error == nil else { state.preview.clear(); return }
                if web.isLoading || web.url == nil || web.bounds.isEmpty { continue }
                guard (try? self.requireWorkspaceTurn(state, request)) != nil,
                      let url = web.url, NativeBrowserURL.isWebURL(url) else { state.preview.clear(); return }
                let bounds = web.bounds
                let current = page.navigationRevision
                let config = WKSnapshotConfiguration()
                config.snapshotWidth = NSNumber(value: min(600, 600 * bounds.width / bounds.height))
                config.afterScreenUpdates = true
                web.takeSnapshot(with: config) { [weak self, weak page, weak state] image, _ in
                    guard let self, let page, let state, state.preview.item?.id == id else { return }
                    guard !page.closed, page.messenger == nil, page.agentPreview === state.preview,
                          !page.webView.isLoading, page.webView.url == url, page.navigationRevision == current,
                          page.webView.bounds == bounds, (try? self.requireWorkspaceTurn(state, request)) != nil,
                          let cg = image?.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
                        state.preview.clear()
                        return
                    }
                    let frame = ActionPreview.Frame(image: cg, pixels: bounds)
                    let hit = state.preview.item?.browserHit
                    let marker = hit.flatMap {
                        $0.revision == current && $0.bounds == bounds && $0.urlHash == url.hashValue &&
                            $0.until > .now ? $0.marker : nil
                    }
                    state.preview.show(frame, for: id, title: url.host, marker: marker)
                }
                return
            }
            if state?.preview.item?.id == id { state?.preview.clear() }
        }
    }
}
