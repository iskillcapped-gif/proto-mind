import CryptoKit
import Foundation
import SwiftUI

/// An ACP grant binds one named connection to the exact reviewed local program.
/// The executable is independent of the chat archive, including on a profile restore.
struct ExternalAgent: Identifiable, Codable, Equatable {
    let id: UUID
    let name: String
    let program: JSONValue
    let metadata: JSONValue
    var signature: Data
    var models: [JSONValue] { metadata["models"].items }
    var efforts: [JSONValue] { metadata["efforts"].items }
    var subtitle: String {
        let count = models.isEmpty ? L10n.pick("Модель из CLI", "CLI default") : "\(models.count) " + L10n.pick("моделей", "models")
        return (metadata["server"].text.isEmpty ? program["title"].text : metadata["server"].text) + " · " + count
    }

    func material() throws -> Data {
        var grant = self
        grant.signature = Data()
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        return try encoder.encode(grant)
    }
}

@MainActor final class ExternalAgents: ObservableObject {
    @Published private(set) var items: [ExternalAgent] = []
    let defaults: UserDefaults
    private let preference: String
    private let keys: HistoryKeySource
    var catalog: (BridgeClient) async throws -> [JSONValue] = { service in
        let rows = try await service.request("acp_agents", ["op": .string("catalog")])["agents"].items
        guard !rows.isEmpty else { throw NativeError.message(ExternalAgents.message("catalog")) }
        return rows
    }

    nonisolated static func grants(_ folder: URL) -> HistoryKeySource {
        .keychain(folder, service: "local.proto-mind.external-agents.v1", label: "Proto-Mind · ACP")
    }

    init(configuration: LaunchConfiguration, defaults: UserDefaults, keys: HistoryKeySource? = nil) {
        self.defaults = defaults
        self.keys = keys ?? Self.grants(configuration.stateDirectory)
        preference = NativeUIPreference.key("externalAgents", stateDirectory: configuration.stateDirectory)
        guard !configuration.isGuest, let data = defaults.data(forKey: preference),
              let rows = try? JSONDecoder().decode([ExternalAgent].self, from: data),
              rows.count <= 24, Set(rows.map(\.id)).count == rows.count else { return }
        items = rows
    }

    func find(_ id: UUID?) -> ExternalAgent? { items.first { $0.id == id } }
    func approved(_ id: UUID?) throws -> JSONValue {
        guard let item = find(id), let data = try? keys.load(false),
              HMAC<SHA256>.isValidAuthenticationCode(item.signature, authenticating: try item.material(),
                                                      using: SymmetricKey(data: data)) else {
            throw NativeError.message(Self.message("missing"))
        }
        return item.program
    }

    func save(_ id: UUID, name: String, program: JSONValue, metadata: JSONValue) throws {
        let title = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !title.isEmpty, title.count <= 80, program["digest"].text.count == 64, !metadata.isNull,
              items.count < 24 || find(id) != nil else {
            throw NativeError.message(L10n.pick("Проверьте название. Можно сохранить до 24 подключений.", "Check the name. Up to 24 connections can be saved."))
        }
        var item = ExternalAgent(id: id, name: title, program: program, metadata: metadata, signature: Data())
        guard let raw = try? keys.load(true) else { throw NativeError.message(Self.message("key")) }
        item.signature = Data(HMAC<SHA256>.authenticationCode(for: try item.material(), using: SymmetricKey(data: raw)))
        try persist(items.filter { $0.id != id } + [item])
    }

    func remove(_ id: UUID) throws { try persist(items.filter { $0.id != id }) }
    private func persist(_ next: [ExternalAgent]) throws {
        let bytes = try JSONEncoder().encode(next)
        defaults.set(bytes, forKey: preference)
        guard defaults.data(forKey: preference) == bytes else { throw NativeError.message(Self.message("key")) }
        items = next
    }

    static func message(_ code: String) -> String {
        switch code {
        case "catalog": return L10n.pick("Не удалось загрузить список агентов.", "Could not load the agent list.")
        case "path": return L10n.pick("Выберите локальную программу CLI, у которой есть право на запуск.", "Choose a local executable CLI program.")
        case "changed": return L10n.pick("Программа изменилась. Проверьте подключение заново в настройках.", "The program changed. Review the connection again in Settings.")
        case "login": return L10n.pick("Войдите через официальный CLI и повторите проверку.", "Sign in through the official CLI and check again.")
        case "key": return L10n.pick("Не удалось сохранить выбор. Проверьте доступ к Связке ключей.", "Could not save this choice. Check Keychain access.")
        case "missing": return L10n.pick("Подключите агента заново в настройках.", "Reconnect this agent in Settings.")
        case "selection": return L10n.pick("Модель или усилие недоступны. Обновите подключение.", "Model or effort unavailable. Refresh the connection.")
        case "timeout": return L10n.pick("CLI не отвечает.", "The CLI is not responding.")
        case "cancelled": return L10n.pick("Запрошена остановка.", "Stop requested.")
        case "permission": return L10n.pick("ПМ отклонил запрос внешнего агента на доступ.", "PM declined an external permission request.")
        case "incomplete": return L10n.pick("Агент прервал ответ.", "Agent returned an incomplete response.")
        case "rejected": return L10n.pick("Агент отклонил запрос. Проверьте вход, модель и лимиты.", "Agent rejected the request. Check login, model and limits.")
        default: return L10n.pick("Проверьте вход и поддержку ACP в выбранной программе.", "Check sign-in and ACP support in the selected CLI.")
        }
    }
}

extension AppModel {
    func chooseAgent(_ connection: ExternalAgent, in id: UUID, model: String = "", effort: String = "") {
        guard !operationBusy, !isRunning(id), let index = conversations.firstIndex(where: { $0.id == id }),
              !conversations[index].archived, externalAgents.find(connection.id) == connection,
              model.isEmpty || connection.models.contains(where: { $0["id"].text == model }),
              effort.isEmpty || connection.efforts.contains(where: { $0["id"].text == effort }) else { return }
        discardAgentGrants(for: id)
        limitContinuations.cancel(id)
        conversations[index].apiConnectionID = nil
        conversations[index].apiWorkspaceGeneration = nil
        conversations[index].apiWorkspaceToolsEnabled = false
        conversations[index].provider = "acp"
        conversations[index].acpConnectionID = connection.id
        conversations[index].model = model
        conversations[index].reasoningEffort = effort
        if selectedID == id { pendingPersonaActivation = nil; codexThreadStatus = .null; modelSelectionNotice = nil }
        invalidateContextPreview(); invalidateSessionSpinePilot(); persist()
    }
}

struct ExternalAgentSetup: View {
    @ObservedObject var app: AppModel
    @ObservedObject var connections: ExternalAgents
    @Environment(\.workspacePresentations) private var surface
    @State private var entries: [JSONValue] = []
    @State private var selected = "cursor"
    @State private var name = ""
    @State private var path = ""
    @State private var current: ExternalAgent?
    @State private var removing: UUID?
    @State private var review: JSONValue?
    @State private var busy = false
    @State private var status = ""
    @State private var error = ""
    @State private var live = false
    @State private var reload = 0
    private var entry: JSONValue { entries.first { $0["agent"].text == selected } ?? .null }
    private var locked: Bool { app.globalBusy || app.privateBackupRestartRequired || app.serviceClient.configuration.isGuest }

    var body: some View {
        Section {
            Toggle(L10n.text("Разрешить облачную обработку"), isOn: $app.cloudConsent).disabled(app.globalBusy || busy)
        } footer: {
            Text(L10n.pick("Авторизация, модель, инструменты и тариф принадлежат внешнему CLI. На одну реплику он может сделать несколько запросов. Используйте только доверенные программы.",
                           "Your CLI manages sign-in, model, tools and billing. It may make several requests per message. Use trusted programs only."))
        }
        if !connections.items.isEmpty {
            Section(L10n.pick("Подключено", "Connected")) {
                ForEach(connections.items) { item in
                    HStack {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(item.name).fontWeight(.medium)
                            Text(item.subtitle).font(.caption).foregroundStyle(.secondary)
                        }
                        Spacer()
                        Menu {
                            Button(L10n.pick("Проверить заново…", "Review again…")) { select(item.program["agent"].text, item: item) }
                            Button(L10n.pick("Отключить…", "Disconnect…"), role: .destructive) { removing = item.id }
                        } label: { Image(systemName: "ellipsis") }.menuStyle(.borderlessButton).fixedSize()
                    }
                    if removing == item.id {
                        Text(L10n.pick("Чаты сохранятся. Вход в самом CLI останется активным.", "Chats are preserved. The CLI will remain signed in."))
                        PanelWrap {
                            Button(L10n.text("Отмена")) { removing = nil }
                            Button(L10n.pick("Отключить", "Disconnect"), role: .destructive) {
                                do { try connections.remove(item.id); select(selected) } catch { self.error = error.localizedDescription }
                            }
                        }.buttonStyle(PanelActionStyle())
                    }
                }
            }.disabled(locked || busy)
        }
        Group {
            if !entries.isEmpty { editor }
            else if !error.isEmpty {
                Section {
                    Text(error).foregroundStyle(.secondary)
                    Button(L10n.pick("Повторить", "Retry")) { error = ""; reload += 1 }
                }
            } else {
                Section {
                    ProgressView(L10n.pick("Ищем установленные программы…", "Looking for installed programs…"))
                        .controlSize(.small)
                }
            }
        }
        .task(id: reload) {
            live = true
            guard entries.isEmpty else { return }
            do {
                let rows = try await connections.catalog(app.serviceClient)
                guard !Task.isCancelled else { return }
                entries = rows
                if name.isEmpty { select(selected) }
            } catch { if !Task.isCancelled { self.error = error.localizedDescription } }
        }
        .onDisappear { live = false }
    }

    private var editor: some View {
        Section {
            Picker(L10n.pick("Агент", "Agent"), selection: Binding(get: { selected }, set: { select($0) })) {
                ForEach(entries.map { $0["agent"].text }, id: \.self) { key in
                    if let item = entries.first(where: { $0["agent"].text == key }) { Text(item["title"].text).tag(key) }
                }
            }.disabled(current != nil)
            TextField(L10n.pick("Название", "Name"), text: $name).onChange(of: name) { _, _ in review = nil }
            HStack {
                TextField(L10n.pick("Путь к программе", "Program path"), text: $path)
                    .onChange(of: path) { _, _ in review = nil }
                Button(L10n.pick("Найти…", "Browse…")) {
                    let panel = NSOpenPanel()
                    panel.canChooseDirectories = false
                    panel.canChooseFiles = true
                    panel.showsHiddenFiles = true
                    app.presentFilePicker(panel, in: surface) { if $0 == .OK, let url = panel.url { path = url.path } }
                }
            }
            PanelWrap {
                if let url = URL(string: entry["docs"].text), url.scheme == "https" {
                    Link(L10n.pick("Официальная инструкция", "Official guide"), destination: url)
                }
                if !entry["login"].text.isEmpty {
                    Button(L10n.pick("Скопировать команду входа", "Copy sign-in command")) {
                        NSPasteboard.general.clearContents()
                        NSPasteboard.general.setString(entry["login"].text, forType: .string)
                        status = L10n.pick("Скопировано. Выполните команду в Терминале.", "Copied. Run the command in Terminal.")
                    }
                }
            }
            if !entry["login"].text.isEmpty { Text(entry["login"].text).font(.callout.monospaced()).textSelection(.enabled) }
            if let review {
                VStack(alignment: .leading, spacing: 7) {
                    Text(review["resolved"].text).textSelection(.enabled)
                    Text(([URL(fileURLWithPath: path).lastPathComponent] + review["args"].items.map(\.text)).joined(separator: " "))
                        .font(.callout.monospaced()).textSelection(.enabled)
                    Text("SHA-256  " + review["digest"].text).font(.caption.monospaced()).foregroundStyle(.secondary).textSelection(.enabled)
                    Text(L10n.pick("ПМ откроет пустой сеанс без сообщения. Внешняя программа работает с правами пользователя Mac. ПМ не подтверждает её запросы доступа. Программа может использовать свои инструменты и оставлять фоновые службы включёнными.",
                                   "PM opens an empty session without a prompt. The CLI runs with your Mac user permissions. PM declines agent permission requests. The CLI may use its own tools and keep its background services running."))
                        .font(.callout).fixedSize(horizontal: false, vertical: true)
                }
            }
            if !status.isEmpty { Text(status).foregroundStyle(PanelDesign.tint) }
            if !error.isEmpty { Text(error).foregroundStyle(.orange).textSelection(.enabled) }
            PanelWrap {
                if current != nil || review != nil { Button(L10n.text("Отмена")) { select(selected) } }
                Button {
                    Task { await submit() }
                } label: {
                    if busy { ProgressView().controlSize(.small) }
                    else { Text(review == nil ? L10n.pick("Проверить файл", "Review file") : L10n.pick("Запустить и подключить", "Run and connect")) }
                }.buttonStyle(PanelActionStyle(prominent: true)).disabled(path.isEmpty || name.isEmpty || review != nil && !app.cloudConsent)
            }
        } header: {
            Text(current == nil ? L10n.pick("Новое подключение", "New connection") : L10n.pick("Проверка подключения", "Review connection"))
        } footer: {
            Text(L10n.pick("Сначала установите официальный CLI и войдите в нём. ПМ не запрашивает пароль или токен. При обновлении программы повторите проверку.",
                           "Install the official CLI and sign in there first. PM never asks for its password or token. Review the connection after CLI updates."))
        }.disabled(locked || busy)
    }

    private func select(_ key: String, item: ExternalAgent? = nil) {
        selected = key; current = item
        let template = entries.first { $0["agent"].text == key }
        path = item?.program["path"].text ?? template?["path"].text ?? ""
        name = item?.name ?? template?["title"].text ?? ""
        error = ""; status = ""; review = nil; removing = nil
    }

    @MainActor private func submit() async {
        guard !locked, !busy else { return }
        busy = true; status = ""; error = ""
        defer { busy = false }
        do {
            let bridge = BridgeClient(configuration: app.serviceClient.configuration)
            defer { bridge.shutdown() }
            if let review {
                guard app.cloudConsent else { return }
                let r = try await bridge.request("acp_agents", ["op": .string("probe"), "program": review])
                guard live, app.cloudConsent, !locked, self.review == review, current.flatMap({ connections.find($0.id) }) == current else { return }
                guard !r["metadata"].isNull else { error = ExternalAgents.message(r["error"].text); return }
                let key = current?.id ?? UUID()
                try connections.save(key, name: name, program: review, metadata: r["metadata"])
                select(selected)
                status = L10n.pick("Сеанс проверен. Выберите агента в «Источниках модели».", "Session checked. Choose the agent under Model source.")
            } else {
                let r = try await bridge.request("acp_agents", ["op": .string("inspect"), "agent": .string(selected), "path": .string(path)])
                guard !r["program"].isNull else { error = ExternalAgents.message(r["error"].text); return }
                review = r["program"]
            }
        } catch { self.error = error.localizedDescription }
    }
}


struct ExternalAgentPicker: View {
    @ObservedObject var app: AppModel
    @ObservedObject var connections: ExternalAgents
    let id: UUID?
    var body: some View {
        if let id, let chat = app.conversations.first(where: { $0.id == id }) {
            let connection = connections.find(chat.acpConnectionID)
            Group {
                Picker(L10n.pick("Агент", "Agent"), selection: Binding<UUID?>(
                    get: { connection?.id },
                    set: { if let item = connections.find($0) { app.chooseAgent(item, in: id) } }
                )) {
                    if connection == nil { Text(L10n.pick("Выберите подключение", "Choose a connection")).tag(UUID?.none) }
                    ForEach(connections.items) { item in Text(item.name).tag(Optional(item.id)) }
                }
                if let connection {
                    if !connection.models.isEmpty {
                        menu(connection.models, title: L10n.text("Модель"), current: chat.model) {
                            app.chooseAgent(connection, in: id, model: $0)
                        }
                    }
                    if !connection.efforts.isEmpty {
                        menu(connection.efforts, title: L10n.text("Глубина рассуждения"), current: chat.reasoningEffort) {
                            app.chooseAgent(connection, in: id, model: chat.model, effort: $0)
                        }
                    }
                }
                Toggle(L10n.text("Разрешить облачную обработку"), isOn: $app.cloudConsent)
            }.disabled(app.globalBusy)
        }
    }
    private func menu(_ options: [JSONValue], title: String, current: String,
                      change: @escaping (String) -> Void) -> some View {
        Picker(title, selection: Binding(get: { current }, set: change)) {
            Text(L10n.pick("Выбор CLI", "CLI default")).tag("")
            ForEach(options.indices, id: \.self) { index in
                Text(options[index]["name"].text).tag(options[index]["id"].text)
            }
            if !current.isEmpty && !options.contains(where: { $0["id"].text == current }) {
                Text(current + L10n.pick(" · недоступно", " · unavailable")).tag(current)
            }
        }
    }
}

struct ExternalAgentChoices: View {
    @ObservedObject var app: AppModel
    let chat: Conversation
    let connection: ExternalAgent?
    let effort: Bool
    let filter: String
    let done: () -> Void

    var body: some View {
        if let connection {
            let levels = effort && !connection.efforts.isEmpty
            let current = levels ? chat.reasoningEffort : chat.model
            let items = levels ? connection.efforts : connection.models.filter {
                filter.isEmpty || ($0["id"].text + " " + $0["name"].text).localizedStandardContains(filter)
            }
            ModelChoiceRow(title: L10n.pick("Выбор CLI", "CLI default"), detail: connection.name, selected: current.isEmpty) {
                app.chooseAgent(connection, in: chat.id, model: levels ? chat.model : ""); done()
            }
            ForEach(items.indices, id: \.self) { index in
                let item = items[index]
                let key = item["id"].text
                ModelChoiceRow(title: item["name"].text, detail: item["name"].text == key ? nil : key, selected: current == key) {
                    app.chooseAgent(connection, in: chat.id, model: levels ? chat.model : key, effort: levels ? key : "")
                    done()
                }
            }
            if items.isEmpty && !filter.isEmpty { Text(L10n.pick("Ничего не найдено", "No matches")).foregroundStyle(.secondary).padding(8) }
        } else {
            Text(ExternalAgents.message("missing")).foregroundStyle(.secondary).padding(8)
        }
    }
}
