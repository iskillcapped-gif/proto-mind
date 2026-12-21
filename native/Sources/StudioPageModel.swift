import AppKit
import Combine
import SwiftUI
import UniformTypeIdentifiers
import WebKit

enum StudioPrompt {
    case quote(JSONValue), key(StudioRoute), disconnect(StudioRoute), stop
}

@MainActor
final class StudioPageModel: ObservableObject {
    weak var model: AppModel?
    let studio: MediaStudio
    let id: UUID
    private(set) var page: String
    private let slot: String?
    private var desk: String { id.uuidString + "|" + (slot ?? "standalone") }
    private var navigation: String?
    private var assistant: String
    private(set) weak var destination: WorkspacePresentations?
    weak var web: WKWebView?
    @Published var prompt: StudioPrompt?
    @Published var preview: StudioAsset?
    @Published var error: String?
    @Published var ready = false
    var light = false
    var dismiss: (() -> Void)?
    private var ended = false
    private var loading = 0
    private var webReady = false
    private var jobs: [JSONValue] = []
    private var updates: AnyCancellable?
    private var watching: AnyCancellable?
    private var sharing: AnyCancellable?
    private var wasRunning = false

    init(model: AppModel, chat: UUID, page: String, assistant: String, destination: WorkspacePresentations, slot: String? = nil) {
        self.model = model
        self.slot = slot
        studio = model.studio
        id = chat
        self.page = page
        self.assistant = assistant
        self.destination = destination
        updates = studio.events.sink { [weak self] pair in
            guard let self, pair.0 == id else { return }
            push("live", value: pair.1)
        }
        sharing = studio.sharedChanges.sink { [weak self] change in
            guard let self, ready, change.0 == nil || change.0 == id else { return }
            push("shared", extra: change.1)
        }
        watching = studio.$active.sink { [weak self] ids in
            guard let self else { return }
            let finished = wasRunning && !ids.contains(id)
            wasRunning = ids.contains(id)
            if finished {
                Task { @MainActor [weak self] in
                    guard let self, !ended else { return }
                    await reload(done: studio.results[id] != nil)
                }
            }
        }
    }

    func attach(_ view: WKWebView) {
        loading += 1
        web = view
        webReady = false
    }

    func didLoad(_ view: WKWebView) async {
        guard web === view, !ended else { return }
        webReady = true
        await reload()
    }

    func navigate(page: String, assistant: String) {
        guard !ended, prompt == nil else { return }
        self.page = page
        self.assistant = assistant
        navigation = page
        if web != nil && webReady && ready {
            Task { @MainActor [weak self] in await self?.reload() }
        }
    }

    func appearance(light: Bool, hue: Int?) {
        self.light = light
        if ready {
            push("appearance", extra: ["lang": .string(L10n.language.rawValue), "light": .bool(light),
                                       "hue": hue.map { .number(Double($0)) } ?? .null])
        }
    }

    func end() {
        ended = true
        prompt = nil
        updates = nil
        watching = nil
        sharing = nil
        dismiss = nil
        web = nil
    }

    func push(_ kind: String, value: JSONValue = .null, extra: [String: JSONValue] = [:]) {
        guard !ended, webReady, let web else { return }
        var fields = extra
        fields["type"] = .string(kind)
        fields["value"] = value
        guard let data = try? JSONEncoder().encode(JSONValue.object(fields)),
              let json = String(data: data, encoding: .utf8) else { return }
        web.callAsyncJavaScript("window.studioEvent(JSON.parse(payload))", arguments: ["payload": json],
                               in: nil, in: .page) { [weak self] response in
            if case .failure = response {
                self?.error = L10n.pick("Не удалось отобразить студию. Откройте её заново.", "Could not display Studio. Reopen it to try again.")
            }
        }
    }

    func reload(imported: JSONValue = .null, done: Bool = false, message: String = "") async {
        guard !ended, webReady else { return }
        loading += 1
        let current = loading
        do {
            var state = try await studio.rpc("state", chat: id, ["assistant": .string(assistant)])
            guard !ended, current == loading else { return }
            let broughtPlan = !assistant.isEmpty
            if !broughtPlan, slot == nil, let draft = studio.drafts[id], case .object(var fields) = state {
                fields["draft"] = draft
                state = .object(fields)
            }
            assistant = ""
            let jump = navigation
            navigation = nil
            jobs = state["jobs"].items
            push("state", value: state, extra: [
                "lang": .string(L10n.language.rawValue), "light": .bool(light),
                "page": .string(page), "active": .bool(studio.active.contains(id)),
                "open": jump.map(JSONValue.string) ?? .null,
                "book": studio.desks[desk] ?? .null, "storyboard": .bool(broughtPlan),
                "chat": .string(model?.conversations.first(where: { $0.id == id })?.displayTitle ?? ""),
                "hue": WorkspacePalette.current.degrees.map { .number(Double($0)) } ?? .null,
                "linked": .array(studio.linked.sorted().map(JSONValue.string)),
                "imported": imported, "done": .bool(done), "message": .string(message)
            ])
            ready = true
        } catch {
            if !assistant.isEmpty {
                assistant = ""
                await reload(message: error.localizedDescription)
            } else { self.error = error.localizedDescription }
        }
    }

    func receive(_ raw: String) {
        guard !ended, raw.utf8.count <= 820_000,
              let request = try? JSONDecoder().decode(JSONValue.self, from: Data(raw.utf8)) else { return }
        if request["op"].text == "stash" {
            guard request["plan"]["items"].items.count <= 12 else { return }
            if slot == nil { studio.drafts[id] = request["plan"] }
            if request["book"]["version"].integer == 1 {
                studio.desks[desk] = request["book"]
                if navigation == nil { page = request["book"]["page"].text }
            }
            return
        }
        perform { [self] in try await handle(request) }
    }

    private func perform(_ command: @escaping @MainActor () async throws -> Void) {
        Task { [weak self] in
            guard let self, !ended else { return }
            do { try await command() }
            catch {
                self.error = error.localizedDescription
                self.push("cancel")
            }
        }
    }

    private func handle(_ request: JSONValue) async throws {
        guard let model else { return }
        let op = request["op"].text
        switch op {
        case "previews":
            guard (1...4).contains(request["ids"].items.count) else { return }
            let result = try? await studio.rpc("previews", chat: id, ["ids": request["ids"]])
            push("previews", value: result ?? .object([:]), extra: ["ids":request["ids"]])
        case "review":
            guard prompt == nil, !studio.active.contains(id) else { push("cancel"); return }
            let quote = try await studio.rpc("quote", chat: id, [
                "plan": request["plan"], "ru": .bool(L10n.language.rawValue == "ru")
            ])
            guard !ended else { return }
            if quote["routes"].items.isEmpty {
                try model.keepStudioChat(id)
                try await studio.run(id, quote: quote)
            } else { prompt = .quote(quote) }
        case "recover":
            guard let job = jobs.first(where: { $0["id"].text == request["id"].text }) else {
                throw NativeError.message(L10n.pick("Обновите список заданий.", "Refresh the list first."))
            }
            try model.keepStudioChat(id)
            try await studio.run(id, previous: job)
        case "stop": prompt = .stop
        case "reload": await reload()
        case "pick": pick(model, picture: request["picture"].flag, audio: request["audio"].flag)
        case "save", "play":
            let asset = try await studio.resolve(id, asset: request["id"].text)
            guard !ended else { return }
            if op == "play" { preview = asset } else { asset.save(model, in: destination) }
        case "defaults":
            let saved = try await studio.rpc("defaults", chat: id, ["defaults": request["defaults"]])
            studio.sharedChanges.send((nil, ["defaults": saved["defaults"]]))
            await reload(message: L10n.pick("Сохранено", "Saved"))
        case "voices":
            let key = try await studio.credential(.eleven, id: id)
            let data = try await studio.rpc("voices", chat: id, ["route": .string("eleven"), "credential": .string(key)])
            push("voices", value: data)
        case "connect", "disconnect", "site", "check":
            guard let route = StudioRoute(rawValue: request["route"].text) else { push("cancel"); return }
            switch op {
            case "connect":
                if route.account {
                    try await studio.login(route, id: id)
                    await reload()
                } else { prompt = .key(route) }
            case "disconnect": prompt = .disconnect(route)
            case "check":
                let credential = try await studio.credential(route, id: id)
                let data = try await studio.rpc("account_check", chat: id, [
                    "route": .string(route.rawValue), "credential": .string(credential)
                ])
                await reload(message: route.label + " · " + data["tool"].text)
            default:
                if let url = route.url(link: request["link"].text) { NSWorkspace.shared.open(url) }
            }
        case "brief":
            let text = request["text"].text.trimmingCharacters(in: .whitespacesAndNewlines)
            let context = ConversationComposerContext(app: model, id: id)
            guard (1...3200).contains(text.count), !context.hasInput, context.conversation?.archived == false else {
                throw NativeError.message(L10n.pick("Сначала отправьте или очистите текущий черновик в активном чате.",
                                                   "Send or clear the draft in the active chat first."))
            }
            context.setDraft(L10n.pick("🎬 Студия · ", "🎬 Studio · ") + text)
            push("briefed")
            dismiss?()
        default: push("cancel")
        }
    }

    func accept(_ selection: StudioPrompt, key: String) {
        prompt = nil
        if case .stop = selection { studio.stop(id); return }
        perform { [self] in
            switch selection {
            case .key(let route): try studio.save(route, value: key); await reload()
            case .disconnect(let route): try studio.disconnect(route); await reload()
            case .stop: break
            case .quote(let quote):
                guard let model else { return }
                try model.keepStudioChat(id)
                try await studio.run(id, quote: quote)
            }
        }
    }

    private func pick(_ app: AppModel, picture: Bool, audio: Bool) {
        let picker = NSOpenPanel()
        picker.canChooseDirectories = false
        picker.allowsMultipleSelection = false
        let formats = audio ? ["wav","m4a","mp3"] : picture ? ["png","jpg","jpeg"] :
            ["png","jpg","jpeg","mp4","mov","webm","wav","m4a","mp3"]
        picker.allowedContentTypes = formats.compactMap { UTType(filenameExtension: $0) }
        app.presentFilePicker(picker, in: destination) { [weak self] status in
            guard let self, !ended else { return }
            guard status == .OK, let url = picker.url else { push("cancel"); return }
            self.perform { [self] in
                let scoped = url.startAccessingSecurityScopedResource()
                defer { if scoped { url.stopAccessingSecurityScopedResource() } }
                let asset = try await self.studio.rpc("import", chat: self.id, ["path": .string(url.path)])
                try app.keepStudioChat(self.id)
                self.studio.sharedChanges.send((self.id, ["asset": asset]))
                await self.reload(imported: asset)
            }
        }
    }
}

private enum StudioArtwork {
    static let document: String? = {
        let bundle = Bundle.main
        guard let source = bundle.url(forResource: "media_studio", withExtension: "html"),
              var html = try? String(contentsOf: source, encoding: .utf8) else { return nil }
        for (tag,name,ext) in [("__PM_STUDIO_ART__","studio-atlas","jpg"),("__PM_STUDIO_PULSE__","studio-pulse","png")] {
            guard let path = bundle.url(forResource: name, withExtension: ext),
                  let data = try? Data(contentsOf: path) else { return nil }
            html = html.replacingOccurrences(of: tag, with: data.base64EncodedString())
        }
        return html
    }()
}

struct StudioWeb: NSViewRepresentable {
    let screen: StudioPageModel

    @MainActor
    final class Coordinator: NSObject, WKNavigationDelegate, WKScriptMessageHandler {
        weak var screen: StudioPageModel?
        var initial = true
        init(_ screen: StudioPageModel) { self.screen = screen }

        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                     decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            let allowed = initial && action.targetFrame?.isMainFrame == true &&
                action.navigationType == .other && action.request.url?.absoluteString == "about:blank"
            initial = false
            decisionHandler(allowed ? .allow : .cancel)
        }
        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            Task { [weak screen] in await screen?.didLoad(webView) }
        }
        func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
            screen?.error = L10n.pick("Откройте студию снова.", "Please reopen Studio.")
        }
        func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
            guard message.name == "studio", message.frameInfo.isMainFrame, message.webView === screen?.web,
                  let raw = message.body as? String else { return }
            screen?.receive(raw)
        }
    }
    func makeCoordinator() -> Coordinator { Coordinator(screen) }
    func makeNSView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.userContentController.add(context.coordinator, name: "studio")
        config.preferences.javaScriptCanOpenWindowsAutomatically = false
        config.mediaTypesRequiringUserActionForPlayback = .all
        let view = WKWebView(frame: .zero, configuration: config)
        view.navigationDelegate = context.coordinator
        view.allowsLinkPreview = false
        view.allowsBackForwardNavigationGestures = false
        screen.attach(view)
        if let html = StudioArtwork.document {
            view.loadHTMLString(html, baseURL: nil)
        } else {
            Task { screen.error = L10n.pick("Переустановите приложение целиком.", "Install the complete app.") }
        }
        return view
    }
    func updateNSView(_ nsView: WKWebView, context: Context) {}
    static func dismantleNSView(_ view: WKWebView, coordinator: Coordinator) {
        view.configuration.userContentController.removeScriptMessageHandler(forName: "studio")
        view.navigationDelegate = nil
        view.stopLoading()
    }
}
