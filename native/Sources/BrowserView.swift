import AppKit
import SwiftUI
import WebKit

enum NativeBrowserURL {
    static func referenceAddress(_ url: URL?) -> String {
        guard let url, isWebURL(url), var parts = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return "" }
        parts.query = nil
        parts.fragment = nil
        return parts.string ?? ""
    }

    static func isWebURL(_ url: URL) -> Bool {
        ["http", "https"].contains(url.scheme?.lowercased() ?? "") && !(url.host ?? "").isEmpty
            && url.user == nil && url.password == nil
    }

    static func parse(_ input: String) throws -> URL {
        let value = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !value.isEmpty, value.utf8.count <= 8192,
              !value.unicodeScalars.contains(where: { $0.value < 32 || $0.value == 127 }),
              !value.contains(" ") else { throw NativeError.message(L10n.text("Введите адрес сайта, например https://example.com.")) }
        let hasScheme = value.contains("://") || value.lowercased().hasPrefix("about:")
            || value.lowercased().hasPrefix("javascript:") || value.lowercased().hasPrefix("data:")
            || value.lowercased().hasPrefix("file:") || value.lowercased().hasPrefix("mailto:")
        let candidate = hasScheme ? value : "https://" + value
        guard let url = URL(string: candidate), isWebURL(url) else {
            throw NativeError.message(L10n.text("Здесь открываются адреса http и https. Локальные файлы открывайте через «Файлы»."))
        }
        return url
    }
}

@MainActor
final class NativeBrowserTab: NSObject, ObservableObject, WKNavigationDelegate, WKUIDelegate {
    let id = UUID()
    private(set) var navigationRevision = 0
    private(set) var closed = false
    weak var agentPreview: ActionPreview?
    let webView: WKWebView
    let messenger: MessengerService?
    @Published var address = ""
    @Published private var pageTitle: String?
    var title: String { pageTitle ?? L10n.text("Новая страница") }
    @Published private(set) var currentURL: URL?
    @Published private(set) var loading = false
    @Published private(set) var canGoBack = false
    @Published private(set) var canGoForward = false
    @Published var error: String?
    /// A page asked for a passkey or security key. WebKit grants an embedded browser these only
    /// for its own associated domains (any other site needs a browser entitlement from Apple), so
    /// such a request fails here; the tab offers to continue in the default browser instead.
    struct PasskeyRequest: Equatable {
        let host: String
        /// The page the operator opened before the sign-in began; opening it elsewhere restarts it.
        let start: URL?
    }
    @Published private(set) var passkeyRequest: PasskeyRequest?
    /// The last page opened from the address field or a link into this tab; redirects keep it.
    private(set) var startURL: URL?
    var openTab: ((URL) -> Void)?
    weak var sites: BrowserSites?
    weak var downloads: BrowserDownloads?
    // A page opened from a side conversation follows its owner. An unbound
    // browser tracks the selected project, like the main Files panel.
    var bookmarkChatID: UUID?
    private var observations: [NSKeyValueObservation] = []

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard !closed, messenger == nil, let url = webView.url else { return }
        sites?.visited(url)
    }

    override convenience init() { self.init(store: .nonPersistent()) }

    init(store: WKWebsiteDataStore, messenger: MessengerService? = nil) {
        self.messenger = messenger
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = store
        if messenger == .whatsapp {
            // WhatsApp's browser gate expects a Safari version token; WKWebView
            // omits it. Advertise the macOS 14 minimum WebKit compatibility level.
            configuration.applicationNameForUserAgent = "Version/17.0 Safari/605.1.15"
        }
        configuration.mediaTypesRequiringUserActionForPlayback = .all
        configuration.preferences.javaScriptCanOpenWindowsAutomatically = false
        let passkeys = PasskeyRequestRelay()
        configuration.userContentController.addUserScript(WKUserScript(source: PasskeyRequestRelay.script, injectionTime: .atDocumentStart,
                                                                       forMainFrameOnly: false, in: .page))
        configuration.userContentController.add(passkeys, contentWorld: .page, name: PasskeyRequestRelay.name)
        webView = WKWebView(frame: .zero, configuration: configuration)
        super.init()
        passkeys.tab = self
        webView.navigationDelegate = self; webView.uiDelegate = self
        webView.allowsBackForwardNavigationGestures = true
        observations = [
            webView.observe(\.url, options: [.new]) { [weak self] _, _ in self?.queueRefresh() },
            webView.observe(\.title, options: [.new]) { [weak self] _, _ in self?.queueRefresh() },
            webView.observe(\.isLoading, options: [.new]) { [weak self] _, _ in self?.queueRefresh() },
            webView.observe(\.canGoBack, options: [.new]) { [weak self] _, _ in self?.queueRefresh() },
            webView.observe(\.canGoForward, options: [.new]) { [weak self] _, _ in self?.queueRefresh() }
        ]
    }

    nonisolated private func queueRefresh() {
        DispatchQueue.main.async { [weak self] in
            guard let self else { return }
            let nextURL = self.webView.url
            if self.currentURL != nextURL {
                self.currentURL = nextURL
                self.address = nextURL?.absoluteString ?? ""
            }
            self.pageTitle = self.webView.title?.isEmpty == false ? self.webView.title! : nextURL?.host
            self.loading = self.webView.isLoading
            self.canGoBack = self.webView.canGoBack
            self.canGoForward = self.webView.canGoForward
        }
    }

    /// `start: false` for a reload, which must not move where a sign-in began.
    func navigate(_ value: String, start: Bool = true) {
        do {
            let url = try NativeBrowserURL.parse(value)
            endAgentPreview()
            error = nil; address = url.absoluteString
            if start { startURL = url }
            webView.load(URLRequest(url: url))
        } catch { self.error = error.localizedDescription }
    }

    func close() {
        endAgentPreview()
        closed = true; navigationRevision += 1
        webView.stopLoading()
        observations = []; openTab = nil; passkeyRequest = nil
        webView.navigationDelegate = nil; webView.uiDelegate = nil
        webView.configuration.userContentController.removeScriptMessageHandler(forName: PasskeyRequestRelay.name, contentWorld: .page)
    }

    fileprivate func passkeyRequested(by frame: WKFrameInfo) {
        guard !closed else { return }
        let origin = frame.securityOrigin.host
        guard let host = origin.isEmpty ? webView.url?.host : origin, !host.isEmpty else { return }
        passkeyRequest = PasskeyRequest(host: host, start: startURL ?? webView.url)
    }

    func dismissPasskeyRequest() { passkeyRequest = nil }

    func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
        // The sign-in moved on to another site, so the hint no longer applies.
        if let request = passkeyRequest, webView.url?.host != request.host { passkeyRequest = nil }
    }

    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        navigationRevision += 1
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if navigationAction.targetFrame?.isMainFrame == false,
           ["about:blank", "about:srcdoc"].contains(navigationAction.request.url?.absoluteString ?? "") {
            decisionHandler(.allow)
            return
        }
        if navigationAction.shouldPerformDownload {
            let allowed = !closed && downloads != nil &&
                BrowserDownloads.accepts(navigationAction.request.url, from: webView.url)
            decisionHandler(allowed ? .download : .cancel)
            if !allowed { error = L10n.pick("Эта загрузка недоступна.", "This download is unavailable.") }
            return
        }
        guard let url = navigationAction.request.url, NativeBrowserURL.isWebURL(url) else {
            decisionHandler(.cancel)
            error = L10n.text("Этот адрес не открывается во встроенном браузере.")
            return
        }
        if let messenger, navigationAction.targetFrame?.isMainFrame != false, !messenger.accepts(url) {
            decisionHandler(.cancel)
            if navigationAction.navigationType == .linkActivated { openTab?(url) }
            else { error = L10n.pick("Этот переход отклонён. Откройте ссылку в обычной вкладке браузера.", "This navigation was blocked. Open the link in a regular browser tab.") }
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        let response = navigationResponse.response
        let disposition = (response as? HTTPURLResponse)?.value(forHTTPHeaderField: "Content-Disposition")?
            .split(separator: ";").first?.trimmingCharacters(in: .whitespaces).lowercased()
        if disposition != "attachment" && navigationResponse.canShowMIMEType { decisionHandler(.allow) }
        else if !closed, downloads != nil, BrowserDownloads.accepts(response.url, from: webView.url) {
            decisionHandler(.download)
        } else {
            error = L10n.text("Этот файл можно скачать во внешнем браузере.")
            decisionHandler(.cancel)
        }
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        guard let downloads, !closed else { download.cancel { _ in }; return }
        downloads.start(download)
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        guard let downloads, !closed else { download.cancel { _ in }; return }
        downloads.start(download)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        let problem = error as NSError
        if problem.code != NSURLErrorCancelled && !(problem.domain == "WebKitErrorDomain" && problem.code == 102) {
            self.error = error.localizedDescription
        }
    }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        if (error as NSError).code != NSURLErrorCancelled { self.error = error.localizedDescription }
    }
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        error = L10n.text("Страница остановилась. Нажмите «Обновить», чтобы загрузить её заново.")
    }
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = navigationAction.request.url, NativeBrowserURL.isWebURL(url) { openTab?(url) }
        return nil
    }
    func webView(_ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin,
                 initiatedByFrame frame: WKFrameInfo, type: WKMediaCaptureType,
                 decisionHandler: @escaping (WKPermissionDecision) -> Void) { decisionHandler(.deny) }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        guard messenger != nil, let owner = webView.window, owner.attachedSheet == nil else { completionHandler(nil); return }
        let expected = navigationRevision
        let picker = NSOpenPanel()
        picker.canChooseFiles = true; picker.canChooseDirectories = false
        picker.allowsMultipleSelection = parameters.allowsMultipleSelection
        picker.beginSheetModal(for: owner) { [weak self] response in
            guard let self, !self.closed, self.navigationRevision == expected, response == .OK else { completionHandler(nil); return }
            completionHandler(picker.urls)
        }
    }
}

/// Tells the tab when a page asks for a passkey. The script runs in the page's world, so it reports
/// a request only; the tab takes the host from WebKit's frame info, never from page data.
@MainActor
private final class PasskeyRequestRelay: NSObject, WKScriptMessageHandler {
    static let name = "pmPasskeyRequest"
    /// Conditional requests only offer passkeys as autofill, so they are not reported.
    static let script = """
        (() => {
          const credentials = navigator.credentials;
          const relay = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.\(name);
          if (!credentials || !relay) return;
          for (const method of ["get", "create"]) {
            const original = credentials[method];
            if (typeof original !== "function") continue;
            credentials[method] = function (options) {
              if (options && options.publicKey && options.mediation !== "conditional") {
                try { relay.postMessage(method); } catch (_) {}
              }
              return original.apply(this, arguments);
            };
          }
        })();
        """
    weak var tab: NativeBrowserTab?

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        tab?.passkeyRequested(by: message.frameInfo)
    }
}

private struct NativeWebSurface: NSViewRepresentable {
    @Environment(\.isEnabled) private var enabled
    let browser: NativeBrowserTab
    func makeNSView(context: Context) -> WKWebView { browser.webView }
    func updateNSView(_ view: WKWebView, context: Context) {
        // Hidden tabs retain their process/page but must give up keyboard input.
        if !enabled, let responder = view.window?.firstResponder as? NSView,
           responder === view || responder.isDescendant(of: view) { view.window?.makeFirstResponder(nil) }
    }
}

struct BrowserView: View {
    @ObservedObject var browser: NativeBrowserTab
    @ObservedObject var app: AppModel
    var sourcePanel: WorkspacePanelModel? = nil
    @State private var snapshot: BrowserPageSnapshot?
    @State private var snapshotDestination: UUID?
    @State private var capturing = false
    @FocusState private var addressFocused: Bool
    @State private var typed: String?
    @State private var suggestions: [BrowserSuggestion] = []
    @State private var highlighted: Int?
    @State private var showBookmarks = false

    private var bookmarkScope: ProjectBookmarks.Scope? {
        guard browser.messenger == nil,
              let chat = app.conversations.first(where: { $0.id == (browser.bookmarkChatID ?? app.selectedID) && !$0.archived }) else { return nil }
        return ProjectBookmarks.Scope(chat)
    }

    // A late navigation or redirect must not replace a partially edited address.
    private var address: Binding<String> {
        Binding(get: { typed ?? browser.address }, set: { text in
            // AppKit writes the same text again while moving the caret and
            // committing Return. Only actual edits should clear the selection.
            guard text != (typed ?? browser.address) else { return }
            typed = text
            updateSuggestions(text)
        })
    }
    private func updateSuggestions(_ text: String) {
        highlighted = nil
        suggestions = browser.messenger == nil ? BrowserSuggestion.options(
            for: text, recent: app.browserSites.recent, bookmarks: bookmarkScope.map(app.bookmarks.entries) ?? []) : []
    }
    private func choose(_ row: BrowserSuggestion?) {
        let input = typed ?? browser.address
        let destination = row?.url.absoluteString ?? input
        addressFocused = false
        typed = nil; suggestions = []; highlighted = nil
        browser.navigate(destination)
    }
    private func move(_ step: Int) -> KeyPress.Result {
        guard !suggestions.isEmpty else { return .ignored }
        highlighted = BrowserSuggestion.move(highlighted, by: step, count: suggestions.count)
        return .handled
    }
    private func submit() {
        if let i = highlighted, suggestions.indices.contains(i) { choose(suggestions[i]); return }
        // Do not let previously visited sites hijack Return for typed host names.
        if let typed, typed.contains(" "), let search = suggestions.first(where: { $0.kind == .search }) {
            choose(search)
        } else { choose(nil) }
    }
    @Environment(\.workspaceChrome) private var chrome
    @Environment(\.isEnabled) private var enabled
    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 3) {
                Button { browser.webView.goBack() } label: { Image(systemName: "chevron.left") }
                    .disabled(!browser.canGoBack).help(L10n.text("Назад")).accessibilityLabel(L10n.text("Назад"))
                Button { browser.webView.goForward() } label: { Image(systemName: "chevron.right") }
                    .disabled(!browser.canGoForward).help(L10n.text("Вперёд")).accessibilityLabel(L10n.text("Вперёд"))
                Button {
                    if browser.loading { browser.webView.stopLoading() }
                    else if let url = browser.currentURL { browser.navigate(url.absoluteString, start: false) }
                    else { browser.navigate(browser.address) }
                } label: { Image(systemName: browser.loading ? "xmark" : "arrow.clockwise") }
                    .help(browser.loading ? L10n.text("Остановить загрузку") : L10n.text("Обновить страницу"))
                    .accessibilityLabel(browser.loading ? L10n.text("Остановить загрузку") : L10n.text("Обновить страницу"))
                HStack(spacing: 6) {
                    Image(systemName: "globe").font(.system(size: 12)).foregroundStyle(addressFocused ? PanelDesign.tint : .secondary)
                        .accessibilityHidden(true)
                    TextField(browser.messenger == nil ? L10n.pick("Адрес или поиск", "Address or search") : L10n.text("Адрес сайта"), text: address)
                        .textFieldStyle(.plain).onSubmit(submit)
                        .onKeyPress(.downArrow) { move(1) }
                        .onKeyPress(.upArrow) { move(-1) }
                        .onChange(of: addressFocused) { _, focused in
                            if focused { showBookmarks = false }
                            if !focused { typed = nil; suggestions = []; highlighted = nil }
                            else if browser.address.isEmpty { updateSuggestions("") }
                        }
                        .focused($addressFocused).workspaceChromeField($addressFocused)
                        .onExitCommand { addressFocused = false }
                        .accessibilityLabel(L10n.text("Адрес сайта"))
                }.panelField(focused: addressFocused).onTapGesture { addressFocused = true }
                    .padding(.horizontal, 3)
                BrowserDownloadButton(downloads: app.downloads, app: app, panel: sourcePanel, chat: browser.bookmarkChatID)
                if let scope = bookmarkScope {
                    BookmarkButton(store: app.bookmarks, scope: scope, address: browser.currentURL) {
                        addressFocused = false
                        showBookmarks.toggle()
                    }
                }
                Button {
                    guard !capturing else { return }
                    capturing = true
                    snapshotDestination = app.selectedID
                    Task { @MainActor in
                        defer { capturing = false }
                        do { snapshot = try await browser.capturePage() }
                        catch { browser.error = error.localizedDescription }
                    }
                } label: {
                    Image(systemName: capturing ? "hourglass" : "text.badge.plus")
                        .foregroundStyle(browser.currentURL != nil && !browser.loading ? PanelDesign.tint : .secondary)
                }.disabled(capturing || browser.loading || browser.currentURL == nil)
                    .help(L10n.pick("Передать страницу или выделение в задачу", "Use this page or selection in a task"))
                    .accessibilityLabel(L10n.pick("Передать в задачу", "Use in a task"))
                Button {
                    if let url = browser.currentURL, NativeBrowserURL.isWebURL(url) { NSWorkspace.shared.open(url) }
                } label: { Image(systemName: "arrow.up.right.square") }
                    .disabled(browser.currentURL == nil).help(L10n.text("Открыть во внешнем браузере")).accessibilityLabel(L10n.text("Открыть во внешнем браузере"))
            }.panelToolbar()
            Divider().workspacePanelHeader()
            VStack(spacing: 0) {
                if let error = browser.error {
                    HStack(alignment: .top) {
                        Text(error).font(.caption).textSelection(.enabled)
                        Spacer()
                        Button { browser.error = nil } label: { Image(systemName: "xmark") }
                            .buttonStyle(.nativeHover(minSize: 24)).accessibilityLabel(L10n.pick("Закрыть", "Close"))
                    }.padding(12).foregroundStyle(.orange)
                }
                if let request = browser.passkeyRequest { PasskeyRequestBanner(browser: browser, request: request) }
                if browser.currentURL == nil && !browser.loading {
                    ViewThatFits(in: .vertical) {
                        VStack(spacing: 13) {
                            PanelIcon(name: "globe", size: 48)
                            Text(L10n.pick("Браузер рядом с чатом", "Browse alongside your chat"))
                                .font(.system(size: 17, weight: .semibold)).multilineTextAlignment(.center)
                            Text(L10n.pick("Введите адрес или запрос. Выберите подсказку мышью или стрелками и нажмите Return. Поиск выполняется в DuckDuckGo.",
                                           "Type a web address or query. Click a suggestion or use the arrow keys and Return. Search uses DuckDuckGo."))
                                .font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.center).lineSpacing(2)
                            Text(L10n.pick("Входы на сайты действуют до закрытия вкладки.", "Website sign-ins last until the tab closes."))
                                .font(.caption).foregroundStyle(.secondary).multilineTextAlignment(.center)
                        }.frame(maxWidth: 375).padding(22)
                        Label(L10n.pick("Введите адрес сайта", "Enter a website address"), systemImage: "globe")
                            .foregroundStyle(.secondary).padding(10)
                    }.frame(maxWidth: .infinity, maxHeight: .infinity)
                }
                NativeWebSurface(browser: browser).id(ObjectIdentifier(browser))
                    .frame(maxWidth: .infinity, maxHeight: browser.currentURL == nil && !browser.loading ? 0 : .infinity)
            }.frame(maxWidth: .infinity, maxHeight: .infinity)
                .overlay(alignment: .top) {
                    if enabled && addressFocused && !suggestions.isEmpty {
                        BrowserSuggestionsView(rows: suggestions, selection: highlighted, choose: { choose($0) }) {
                            app.browserSites.clear(); updateSuggestions(typed ?? "")
                        }
                    }
                }
                .overlay(alignment: .topTrailing) {
                    if enabled, showBookmarks, let scope = bookmarkScope {
                        ZStack(alignment: .topTrailing) {
                            Color.clear.contentShape(Rectangle()).onTapGesture { showBookmarks = false }
                            BookmarkShelf(store: app.bookmarks, scope: scope, page: browser.loading ? nil : browser.currentURL,
                                          title: browser.title, open: { url in
                                guard scope == bookmarkScope else { return }
                                showBookmarks = false
                                browser.navigate(url.absoluteString)
                            }, close: { showBookmarks = false })
                            .id(scope.key)
                        }
                    }
                }.clipped()
        }.background(NativeTheme.canvas)
            .onChange(of: enabled) { _, value in if !value { showBookmarks = false } }
            .onChange(of: bookmarkScope) { _, _ in
                showBookmarks = false
                addressFocused = false
                typed = nil; highlighted = nil; suggestions = []
            }
            .onReceive(app.bookmarks.$revision.dropFirst()) { _ in
                if addressFocused { updateSuggestions(typed ?? browser.address) }
            }
            .workspaceSheet(item: $snapshot) { value in
                BrowserContextView(app: app, snapshot: value, sourcePanel: sourcePanel, destination: snapshotDestination)
            }
            .task {
                // Wait until the newly selected tab's text field has joined the window.
                await Task.yield()
                if !Task.isCancelled && enabled && browser.currentURL == nil && (chrome?.visible ?? true) { addressFocused = true }
            }
    }
}

/// Shown when a page asks for a passkey, which only a full browser such as Safari can provide.
private struct PasskeyRequestBanner: View {
    let browser: NativeBrowserTab
    let request: NativeBrowserTab.PasskeyRequest

    /// The operator's default browser, by name, for the button.
    private var browserName: String {
        guard let application = NSWorkspace.shared.urlForApplication(toOpen: URL(string: "https://example.com")!) else { return "Safari" }
        let name = FileManager.default.displayName(atPath: application.path)
        return name.hasSuffix(".app") ? String(name.dropLast(4)) : name
    }

    var body: some View {
        let destination = request.start ?? browser.currentURL
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: "person.badge.key.fill").font(.system(size: 17)).foregroundStyle(NativeTheme.accent).accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 4) {
                Text(L10n.pick("\(request.host) просит ключ доступа", "\(request.host) asks for a passkey")).font(.callout.weight(.semibold))
                Text(L10n.pick("Во встроенном браузере ключи доступа не работают: macOS разрешает их только браузерам вроде Safari. Продолжите вход там или выберите на сайте другой способ входа.",
                               "Passkeys don't work in the built-in browser: macOS allows them only in browsers such as Safari. Continue there, or choose another way to sign in on the site."))
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 8)
            if let destination, NativeBrowserURL.isWebURL(destination) {
                Button(L10n.pick("Открыть в ", "Open in ") + browserName) {
                    NSWorkspace.shared.open(destination)
                    browser.dismissPasskeyRequest()
                }.buttonStyle(.borderedProminent).help(destination.absoluteString)
            }
            Button { browser.dismissPasskeyRequest() } label: { Image(systemName: "xmark") }
                .buttonStyle(.borderless).help(L10n.text("Закрыть")).accessibilityLabel(L10n.text("Закрыть"))
        }.padding(12).background(NativeTheme.accent.opacity(0.08))
    }
}
