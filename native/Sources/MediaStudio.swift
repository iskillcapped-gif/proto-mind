import AppKit
import Combine
import Foundation
import SwiftUI
import UniformTypeIdentifiers

enum StudioRoute: String, CaseIterable {
    case google, eleven, runway, runwayAccount = "runway_mcp", suno
    var account: Bool { self == .suno || self == .runwayAccount }
    var label: String {
        switch self {
        case .google: return "Google Gemini API"
        case .eleven: return "ElevenLabs API"
        case .runway: return "Runway API"
        case .runwayAccount: return "Runway · MCP"
        case .suno: return "Suno · MCP"
        }
    }
    var site: String {
        switch self {
        case .google: return "https://aistudio.google.com/apikey"
        case .eleven: return "https://elevenlabs.io/app/settings/api-keys"
        case .runway: return "https://dev.runwayml.com/"
        case .runwayAccount: return "https://app.runwayml.com/"
        case .suno: return "https://suno.com/me"
        }
    }

    func url(link: String) -> URL? {
        if self == .suno, link.range(of: #"^https://suno\.com/(song|s)/[a-zA-Z0-9_-]+\z"#,
                                    options: .regularExpression) != nil { return URL(string: link) }
        return URL(string: site)
    }
}

/// Separate from model keys. No credentials or paths cross the JavaScript channel.
@MainActor
final class MediaStudio: ObservableObject {
    let configuration: LaunchConfiguration
    private let settings: UserDefaults
    private let preference: String
    private let service: String
    @Published private(set) var linked: Set<String>
    @Published private(set) var active = Set<UUID>()
    @Published var results: [UUID: JSONValue] = [:]
    var drafts: [UUID: JSONValue] = [:]
    // A second Studio for the same conversation may be composing a song
    // while the first is editing a video. Only completed assets are shared.
    var desks: [String: JSONValue] = [:]
    let events = PassthroughSubject<(UUID, JSONValue), Never>()
    // nil broadcasts account availability or defaults. An asset always has its owning chat.
    let sharedChanges = PassthroughSubject<(UUID?, [String: JSONValue]), Never>()
    private var bridges: [UUID: BridgeClient] = [:]
    private var running: [UUID: BridgeClient] = [:]
    private var accountsBusy = Set<StudioRoute>()
    private var closing = false
    var onMediaResult: ((Bool) -> Void)?
    private var cancelledBeforeSend = Set<UUID>()
    private var credentialRevisions = [StudioRoute: UUID]()
    private let readKey: ModelAPIConnections.KeyReader
    var busy: Bool { !active.isEmpty || !accountsBusy.isEmpty }

    init(configuration: LaunchConfiguration, defaults: UserDefaults, readKey: ModelAPIConnections.KeyReader? = nil) {
        self.readKey = readKey ?? { try $0.read() }
        self.configuration = configuration
        settings = defaults
        let hash = ChatHistoryFormat.hash(Data(configuration.stateDirectory.standardizedFileURL.path.utf8))
        preference = "proto-mind.studio.v1." + hash
        service = "local.proto-mind.studio." + hash.prefix(20)
        linked = Set(defaults.stringArray(forKey: preference) ?? []).intersection(StudioRoute.allCases.map(\.rawValue))
    }

    func shutdown() {
        closing = true
        bridges.values.forEach { $0.shutdown() }
    }

    func rpc(_ operation: String, chat id: UUID, _ fields: [String: JSONValue] = [:]) async throws -> JSONValue {
        guard !closing else { throw CancellationError() }
        let client = BridgeClient(configuration: configuration)
        let requestID = UUID()
        bridges[requestID] = client
        let generation = operation == "run" || operation == "recover"
        if generation {
            running[id] = client
            client.onEvent = { [weak self] event in
                guard let self, event["event"].text == "studio_progress" else { return }
                if !event["job"].isNull { results[id] = event["job"] }
                events.send((id, event))
            }
        }
        defer {
            if generation { running[id] = nil }
            client.shutdown()
            bridges[requestID] = nil
        }
        var payload = fields
        payload["op"] = .string(operation)
        payload["chat"] = .string(id.uuidString.lowercased())
        return try await client.request("studio", payload, id: requestID.uuidString)
    }

    private func vault(_ route: StudioRoute) -> ModelAPIKeychain {
        let entry = ModelAPIConnection(id: UUID(uuid: (65, 60, 63, 61, 69, 45, 76, 86, 146, 252, 31, 5, 14, 57, 87, 112)),
            name: route.label, endpoint: "studio/" + route.rawValue)
        return ModelAPIKeychain(service: service, connection: entry)
    }

    func save(_ route: StudioRoute, value: String?) throws {
        guard !configuration.isGuest, !closing else {
            throw NativeError.message(L10n.pick("Выйдите из гостевого режима для подключения.", "Use your regular profile to connect."))
        }
        let store = vault(route)
        if let value {
            try store.save(value, maximum: route.account ? 32768 : 8192)
            linked.insert(route.rawValue)
        } else {
            try store.remove()
            linked.remove(route.rawValue)
        }
        credentialRevisions[route] = UUID()
        settings.set(linked.sorted(), forKey: preference)
        sharedChanges.send((nil, ["linked": .array(linked.sorted().map(JSONValue.string)),
                                  "route": .string(route.rawValue)]))
    }

    private func reserve(_ route: StudioRoute) throws {
        guard !configuration.isGuest, !closing, accountsBusy.insert(route).inserted else {
            throw NativeError.message(L10n.pick("Проверьте профиль или дождитесь завершения входа.", "Use your regular profile or wait for sign-in."))
        }
    }

    func disconnect(_ route: StudioRoute) throws {
        try reserve(route)
        defer { accountsBusy.remove(route) }
        try save(route, value: nil)
    }

    func login(_ route: StudioRoute, id: UUID) async throws {
        try reserve(route)
        defer { accountsBusy.remove(route) }
        let result = try await rpc("login", chat: id, ["route": .string(route.rawValue)])
        try save(route, value: result["credential"].text)
    }

    func credential(_ route: StudioRoute, id: UUID) async throws -> String {
        guard linked.contains(route.rawValue) else {
            throw NativeError.message(L10n.pick("Сначала подключите ", "Connect this service first · ") + route.label)
        }
        try reserve(route)
        defer { accountsBusy.remove(route) }
        let revision = credentialRevisions[route]
        let store = vault(route)
        let original = try await Task.detached(priority: .userInitiated) { [readKey] in try readKey(store) }.value
        guard !closing, revision == credentialRevisions[route] else { throw CancellationError() }
        guard route.account else { return original }
        let refreshed = try await rpc("renew", chat: id, ["route": .string(route.rawValue), "credential": .string(original)])
        guard !closing, revision == credentialRevisions[route] else { throw CancellationError() }
        let value = refreshed["credential"].text
        if value != original { try save(route, value: value) }
        return value
    }

    func stop(_ id: UUID) {
        guard active.contains(id) else { return }
        if let bridge = running[id] { bridge.finishStudioWork() }
        else {
            cancelledBeforeSend.insert(id)
            results[id] = .object(["status": .string("stopped")])
        }
    }

    func run(_ id: UUID, quote: JSONValue? = nil, previous: JSONValue? = nil) async throws {
        guard !active.contains(id), (quote == nil) != (previous == nil) else {
            throw NativeError.message(L10n.pick("Студия уже работает.", "Studio is busy."))
        }
        active.insert(id)
        defer {
            cancelledBeforeSend.remove(id)
            active.remove(id)
        }
        var secrets: [String: JSONValue] = [:]
        let routes = quote?["routes"].items ?? previous?["resume_routes"].items ?? []
        let oldResult = results[id]
        let queued = JSONValue.object(["status": .string("queued")])
        results[id] = queued
        events.send((id, .object(["job": queued])))
        // The Keychain prompt and OAuth refresh can outlive an editor or a Stop click.
        var expected = credentialRevisions
        do {
            for name in routes {
                guard let route = StudioRoute(rawValue: name.text) else { throw NativeError.message("Invalid service.") }
                guard !closing, !cancelledBeforeSend.contains(id) else { return }
                guard credentialRevisions[route] == expected[route] else { throw CancellationError() }
                secrets[route.rawValue] = .string(try await credential(route, id: id))
                expected[route] = credentialRevisions[route]
            }
            guard !closing, !cancelledBeforeSend.contains(id) else { return }
            try Task.checkCancellation()
            for route in routes.compactMap({ StudioRoute(rawValue: $0.text) }) {
                guard expected[route] == credentialRevisions[route], linked.contains(route.rawValue) else {
                    throw NativeError.message(L10n.pick("Аккаунт изменён. Проверьте заказ снова.", "Account changed. Review the order again."))
                }
            }
        } catch {
            if cancelledBeforeSend.contains(id) { return }
            results[id] = oldResult
            throw error
        }
        var params = ["secrets": JSONValue.object(secrets)]
        if let quote { params["quote"] = quote }
        if let previous { params["id"] = previous["id"] }
        do {
            let result = try await rpc(quote == nil ? "recover" : "run", chat: id, params)
            results[id] = result
            if result["status"].text == "ready" && !result["output"].text.isEmpty { onMediaResult?(true) }
            else if ["failed", "review"].contains(result["status"].text) { onMediaResult?(false) }
        } catch {
            results[id] = .object(["status": .string("review")])
            throw error
        }
    }

    func resolve(_ id: UUID, asset: String) async throws -> StudioAsset {
        let data = try await rpc("resolve", chat: id, ["id": .string(asset)])
        guard data["asset"]["id"].text == asset, data["path"].text.hasPrefix("/") else {
            throw NativeError.message(L10n.pick("Файл недоступен.", "Media unavailable."))
        }
        return StudioAsset(url: URL(fileURLWithPath: data["path"].text), metadata: data["asset"])
    }
}

struct StudioAsset: Identifiable {
    let id = UUID()
    let url: URL
    let metadata: JSONValue
    var name: String { metadata["name"].text }
    @MainActor func save(_ app: AppModel, in presentations: WorkspacePresentations?) {
        let picker = NSSavePanel()
        picker.nameFieldStringValue = name.replacingOccurrences(of: "/", with: "-") + "." + url.pathExtension
        if let type = UTType(filenameExtension: url.pathExtension) { picker.allowedContentTypes = [type] }
        app.presentFilePicker(picker, in: presentations) { response in
            guard response == .OK, let destination = picker.url, destination != url else { return }
            let source = url
            Task {
                do {
                    try await Task.detached(priority: .userInitiated) {
                        let fm = FileManager.default
                        let tmp = destination.deletingLastPathComponent().appendingPathComponent(".pm-" + UUID().uuidString)
                        defer { try? fm.removeItem(at: tmp) }
                        try fm.copyItem(at: source, to: tmp)
                        if fm.fileExists(atPath: destination.path) {
                            _ = try fm.replaceItemAt(destination, withItemAt: tmp)
                        } else { try fm.moveItem(at: tmp, to: destination) }
                    }.value
                } catch { app.report(error) }
            }
        }
    }
}

extension AppModel {
    func keepStudioChat(_ id: UUID) throws {
        guard let chat = conversations.first(where: { $0.id == id }), !chat.archived,
              !historyPersistence.blocksSubmission, !store.writeBlocked else {
            throw NativeError.message(L10n.pick("Сначала откройте активный чат.", "Open an active conversation first."))
        }
        if provisionalPanelConversations.contains(id) {
            guard beginPanelConversation(id, text: "") else {
                throw NativeError.message(L10n.pick("Не удалось сохранить чат.", "Could not save the conversation."))
            }
        }
        if chat.messages.isEmpty && ["", "Новый диалог", "Новый чат"].contains(chat.title) && id != homeChatID {
            renameConversation(id, title: L10n.pick("Медиастудия", "Media Studio"))
        }
    }

    func openMediaStudio(_ id: UUID, in source: WorkspacePresentations?, page: String = "home", assistant: String = "") {
        // Keep shortcuts in the composer, settings and answer card. All
        // three lead to an actual tab, just like a click on the launchpad.
        let destination = source ?? presentations.currentDestination
        guard !destination.locked else { return }
        let side = desktop.companions.surfaces
        let origin = side.first(where: { $0.presentations === destination })?.panel
        let existing = allWorkspacePanels.first { $0.studioTab(for: id) != nil }
        let selected = conversationRouting.panel
        let current = selected?.sourceConversationID == id ? selected : nil
        let empty = side.first { $0.visible && $0.panel.tabs.isEmpty && !$0.panel.filesSelected }
        let panel = origin ?? current ?? existing ?? empty?.panel ?? desktop.companions.surface(.first).panel
        if page == "accounts" { destination.dismissTop() }
        openStudioTab(in: panel, owner: id, page: page, assistant: assistant)
    }

    func openStudioTab(in panel: WorkspacePanelModel, owner: UUID? = nil, page: String = "home", assistant: String = "", reveal: Bool = true) {
        guard let id = owner ?? panel.sourceConversationID ?? selectedID,
              conversations.contains(where: { $0.id == id && !$0.archived }) else {
            panel.error = L10n.pick("Сначала выберите чат для файлов студии.", "Choose a chat for the Studio files first.")
            return
        }
        let side = desktop.companions.surfaces.first { $0.panel === panel }
        let slot = side.map { $0.id == .first ? "first" : "second" } ?? (panel === workspacePanels.lower ? "lower" : "upper")
        let destination = side?.presentations ?? panel.presentations ?? presentations
        guard !destination.locked else { return }
        let initial = assistant.isEmpty ? page : "edit"
        if let (tab, screen) = panel.studioTab(for: id) {
            guard reveal else { return }
            panel.visible = true; panel.selectedID = tab; panel.error = nil
            if initial != "home" || !assistant.isEmpty {
                screen.navigate(page: initial, assistant: assistant)
            }
        } else {
            let screen = StudioPageModel(model: self, chat: id, page: initial, assistant: assistant,
                                         destination: destination, slot: slot)
            guard panel.open(.studio(screen)) != nil else { screen.end(); return }
        }
        guard reveal else { return }
        if let side {
            if !side.visible { desktop.companions.toggle(side.id) }
            else { desktop.revealWorkspace() }
            if !side.expanded { desktop.companions.toggleExpansion(side.id) }
            else { desktop.companions.layout() }
        } else {
            let position: WorkspacePanelPosition = panel === workspacePanels.lower ? .lower : .upper
            if let other = workspacePanels.expanded, other != position { workspacePanels.toggleExpansion(other) }
            workspacePanels.show(position)
        }
        conversationRouting.activate(panel)
    }

    func showStudioBrief(in panel: WorkspacePanelModel, chat: UUID) {
        if let tab = panel.tabs.first(where: {
            if case .conversation(let id) = $0.content { return id == chat }; return false
        }) {
            panel.selectedID = tab.id
            conversationRouting.activate(panel)
            return
        }
        if let side = desktop.companions.surfaces.first(where: { $0.panel === panel }), side.expanded {
            desktop.companions.toggleExpansion(side.id)
        } else if let position = workspacePanels.expanded, workspacePanels.panel(position) === panel {
            workspacePanels.toggleExpansion(position)
        }
        if chat != selectedID { select(chat) }
        desktop.revealWorkspace()
        conversationRouting.activate(nil)
    }
}

extension WorkspacePanelModel {
    func studioTab(for id: UUID) -> (UUID, StudioPageModel)? {
        for tab in tabs {
            if case .studio(let screen) = tab.content, screen.id == id { return (tab.id, screen) }
        }
        return nil
    }
}
