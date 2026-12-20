import AppKit
import SwiftUI

/// The desktop supplies the route on direct turns only. The core owns the
/// separate permission and must match it to the actual destination again.
enum PersonalArchiveRoute {
    static func official(_ profile: ModelAPIConnection) -> Bool {
        !profile.model.isEmpty && ["https://api.openai.com/v1", "https://api.openai.com/v1/"].contains(profile.endpoint)
    }

    static func viewID(_ chat: Conversation?) -> String {
        guard let chat else { return "none" }
        return [
            chat.id.uuidString, chat.provider, chat.model, chat.apiConnectionID?.uuidString ?? "",
            chat.codexAccountID?.uuidString ?? "", chat.acpConnectionID?.uuidString ?? "", chat.workspacePath ?? "",
            String(chat.archived),
        ]
        .joined(separator: "|")
    }

    static func destination(
        _ chat: Conversation, connections: [ModelAPIConnection],
        optionalRoutes: Bool = false, claudeRef: String? = nil,
        external: ExternalAgent? = nil
    ) -> JSONValue? {
        guard !chat.archived, chat.workspacePath == nil, chat.workspaceParentID == nil,
            chat.pendingBranch == nil
        else { return nil }
        var connection = ""
        var binding: String?
        switch chat.provider {
        case "api":
            guard let profile = connections.first(where: { $0.id == chat.apiConnectionID }),
                profile.model == chat.model, !chat.model.isEmpty
            else { return nil }
            if !official(profile) {
                guard optionalRoutes, (try? profile.validate()) != nil else { return nil }
                binding = ChatHistoryFormat.hash(Data(profile.endpoint.utf8))
            }
            connection = profile.id.uuidString
        case "claude":
            guard optionalRoutes, let claudeRef, NativeTurnReceipt.isHash(claudeRef) else { return nil }
            binding = claudeRef
        case "acp":
            guard optionalRoutes, let external, external.id == chat.acpConnectionID,
                NativeTurnReceipt.isHash(external.program["digest"].text)
            else { return nil }
            binding = external.program["digest"].text
            connection = external.id.uuidString
        case "codex": guard chat.codexAccountID == nil else { return nil }
        case "ollama":
            if ["-cloud", ":cloud"].contains(where: chat.model.lowercased().hasSuffix) { return nil }
        default: return nil
        }
        var route: [String: JSONValue] = [
            "conversation": .string(chat.id.uuidString), "provider": .string(chat.provider),
            "model": .string(chat.model), "connection": .string(connection),
        ]
        if let binding { route["binding"] = .string(binding) }
        return .object(route)
    }

    static func usedArchive(_ reply: ChatMessage) -> Bool {
        if let personal = reply.personalTurn { return personal }
        // Builds before 173 recorded a count, before a per-turn marker existed.
        return reply.notices.contains { line in
            ["Из архива ChatGPT подобрано заметок: ", "Notes selected from ChatGPT history: "].contains { prefix in
                guard line.hasPrefix(prefix), let count = Int(line.dropFirst(prefix.count)) else { return false }
                return (1...5).contains(count)
            }
        }
    }

    /// Hand off only completed, source-verified pairs in this exact chat.
    /// The bridge checks these fingerprints against the existing history.
    static func trail(_ chat: Conversation) -> [JSONValue] {
        guard ["claude", "codex"].contains(chat.provider), chat.workspaceParentID == nil,
            chat.workspacePath == nil, !chat.archived, chat.pendingBranch == nil
        else { return [] }
        var pairs: [JSONValue] = []
        var index = chat.messages.count
        while index >= 2 && pairs.count < 3 {
            let user = chat.messages[index - 2]
            let reply = chat.messages[index - 1]
            guard usedArchive(reply), let raw = reply.turnReference,
                let reference = try? NativeTurnReference(raw),
                reference.matches(source: user, assistant: reply, conversation: chat.id),
                raw["provider"].text != chat.provider, raw["mode"].text == "chat",
                user.operatorInput == false, user.fileContext?.isEmpty != false,
                user.pdfContext?.isEmpty != false, user.videoContext?.isEmpty != false,
                user.imageContext?.isEmpty != false, user.taskUpdates?.isEmpty != false,
                user.text.unicodeScalars.count <= 2000, reply.text.unicodeScalars.count <= 2000,
                reply.raw.isEmpty || reply.raw == reply.text
                    || (reply.evidence["response"].text == reply.text && reply.raw.contains(reply.text))
            else { break }
            // The receipt binds PM's complete response envelope. Only the
            // visible answer is eligible for a handoff. Never relay diagnostics.
            pairs.insert(
                .object([
                    "provider": raw["provider"], "question": raw["input_sha256"],
                    "reply": .string(NativeTurnReceipt.hash(reply.text)),
                ]), at: 0)
            index -= 2
        }
        return pairs
    }
}

extension AppModel {
    func personalDestination(_ chat: Conversation) -> JSONValue? {
        let account = claudeAccount.snapshot
        return PersonalArchiveRoute.destination(
            chat, connections: apiConnections.items, optionalRoutes: true,
            claudeRef: account?.connected == true && account?.email.isEmpty == false ? account?.accountRef : nil,
            external: chat.acpConnectionID.flatMap { externalAgents.find($0) })
    }
    /// Both context inspection and Send must use the originating text chat.
    /// A preview never asks the keychain for an API credential.
    func attachPersonalRoute(for chat: Conversation, to params: inout [String: JSONValue], preview: Bool = false) {
        let home = chat.id == homeChatID && chat.provider == "codex"
        guard !serviceClient.configuration.isGuest,
            !hasAgentAccessSelection(chat) || home,
            chat.pendingFiles.isEmpty, chat.pendingImages.isEmpty, chat.pendingPDFs.isEmpty,
            chat.pendingVideos.isEmpty, chat.pendingCriteria.isEmpty, chat.draftContinuation == nil,
            preparedSkillTasks[chat.id] == nil, projectNoteSelections[chat.id]?.isEmpty != false,
            !apiWebEnabled(chat), !apiWorkspaceToolsAllowed(chat),
            let route = personalDestination(chat)
        else { return }
        params["personal_archive"] = route
        let trail = PersonalArchiveRoute.trail(chat)
        if !trail.isEmpty { params["personal_turns"] = .array(trail) }
        if chat.provider == "acp" {
            params["personal_acp_connection_id"] = route["connection"]
            if preview { params["personal_preview_agent"] = route["binding"] }
        }
        if home { params["personal_home"] = .bool(true) }
        if chat.provider == "api", let connection = chat.apiConnectionID {
            params["personal_api_connection_id"] = .string(connection.uuidString)
            if preview, let api = apiConnections.items.first(where: { $0.id == connection }) {
                params["personal_preview_endpoint"] = .string(api.endpoint)
            }
        }
    }
}

struct PersonalArchiveSettings: View {
    @ObservedObject var app: AppModel
    let chat: Conversation?
    @State private var info: JSONValue = .null
    @State private var busy = false
    @State private var error: String?
    @State private var open = false
    @State private var question = ""
    @State private var matches: [JSONValue] = []
    @State private var hits: [JSONValue] = []
    @State private var searched = false
    @State private var panel = "notes"
    @State private var mine = false
    @State private var confirm = ""
    @State private var reviewedDestination: JSONValue?
    @State private var source = ""
    @State private var selectedRef = ""
    @State private var editingID = ""
    @State private var removingID = ""
    @State private var note = ""
    @State private var topics = ""

    private var target: JSONValue? {
        guard let chat else { return nil }
        return app.personalDestination(chat)
    }
    private var available: Bool { info["available"].flag }
    private var enabled: Bool { info["enabled"].flag }
    private var notes: [JSONValue] { info["notes"].items }
    private var summary: JSONValue { info["summary"] }
    private var total: Int { summary["user"].integer + summary["assistant"].integer }
    private var destinationName: String {
        guard let chat else { return "" }
        return chat.displayTitle + " · " + (chat.model.isEmpty ? label("По умолчанию", "Default") : chat.model)
    }
    private var externalName: String? {
        guard let chat, let target, !target["binding"].text.isEmpty else { return nil }
        switch chat.provider {
        case "claude": return "Claude · " + (app.claudeAccount.snapshot?.email ?? "")
        case "api": return app.apiConnections.items.first { $0.id == chat.apiConnectionID }?.endpoint
        case "acp": return chat.acpConnectionID.flatMap { app.externalAgents.find($0)?.name }
        default: return nil
        }
    }
    private func label(_ ru: String, _ en: String) -> String { L10n.pick(ru, en) }

    var body: some View {
        Section {
            DisclosureGroup(isExpanded: $open) {
                if available {
                    overview
                    if confirm.isEmpty { controls } else { confirmation }
                    library
                } else if !busy && error == nil {
                    Text(
                        label(
                            "Выберите распакованный экспорт ChatGPT с файлом conversations.json. ПМ создаст поиск по тексту личных чатов. Группы, архивные чаты, вложения и служебные сообщения пропускаются.",
                            "Choose an extracted ChatGPT export containing conversations.json. PM indexes visible personal chat text and skips archived and group chats, attachments and internal messages."
                        ))
                    Button(label("Выбрать папку экспорта…", "Choose export folder…")) { pickFolder() }
                }
                if let error {
                    Text(error).foregroundStyle(.orange)
                    Button(label("Обновить", "Refresh")) { Task { await load() } }
                }
            } label: {
                SettingsRow(
                    title: label("Архив ChatGPT", "ChatGPT archive"), detail: caption,
                    symbol: "books.vertical"
                ) {
                    if busy {
                        ProgressView().controlSize(.small)
                    } else if shared || enabled {
                        Image(systemName: "checkmark.circle.fill").foregroundStyle(Color.accentColor)
                    }
                }
            }
            .disabled(busy)
        } header: {
            Text(label("Личная память", "Personal memory"))
        }
        .task { await load() }
        .onChange(of: target) { _, _ in
            confirm = ""
            reviewedDestination = nil
            if !busy { Task { await load() } }
        }
        .onChange(of: open) { _, value in
            if !value {
                resetSearch()
                confirm = ""
            }
        }
    }
    private var shared: Bool { info["shared"].flag }
    private var covered: Bool { info["covered"].flag }
    private var readerConnected: Bool { info["reader_connected"].flag }
    private var readerProfile: Bool { info["reader_profile"].flag }
    private var activeCount: Int { notes.filter { $0["active"].flag }.count }

    private var caption: String {
        guard available else {
            return label("Локальный поиск по истории", "Search your history on this device")
        }
        let count = summary["chats"].integer
        let scope: String
        if info["excluded"].flag && shared {
            scope = label("Этот чат исключён", "This chat is excluded")
        } else if shared {
            scope = label("Общая память включена", "Shared memory on")
        } else if enabled {
            scope = label("Подключено к чату", "Connected to this chat")
        } else {
            scope = label("Локальный поиск", "Local search")
        }
        return label("Чатов: \(count) · ", "\(count) chats · ") + scope
    }

    private var currentUse: String {
        guard let chat, target != nil else {
            return label(
                "Здесь доступен локальный поиск. В проекты, поручения и другие аккаунты личные заметки не добавляются.",
                "Search is available here. Personal notes stay out of projects, delegated tasks and other accounts.")
        }
        if info["excluded"].flag {
            return label("Этот чат исключён даже при смене модели.", "This chat stays excluded across model changes.")
        }
        guard enabled else {
            if externalName != nil {
                return label(
                    "Отдельное подключение. Доступ можно дать только для этого чата и модели.",
                    "Separate destination. Access can be granted just for this chat and model.")
            }
            if shared && !covered {
                return label(
                    "Новое API-подключение. Разрешить доступ можно отдельно для этого чата.",
                    "A new API connection. You can choose access for this chat separately.")
            }
            return label("Личные заметки не подключены к чату.", "No personal notes connected here.")
        }
        if activeCount == 0 {
            return label("Все заметки выключены.", "All notes are off.")
        }
        if !app.cloudConsent && chat.provider != "ollama" {
            return label("Облачная обработка выключена.", "Cloud processing is off.")
        }
        if app.apiWebEnabled(chat) || app.apiWorkspaceToolsAllowed(chat) {
            return label(
                "Память на паузе, пока в API-чате включён поиск в сети или инструменты ПМ.",
                "Notes are paused while API web search or PM tools are enabled.")
        }
        if app.hasAgentAccessSelection(chat) {
            if info["full_access_home"].flag && chat.id == app.homeChatID {
                return label(
                    "Работает в главном чате при полном доступе. Поручения другим чатам не получают архив.",
                    "Available in the home chat with full access. Assigned tasks do not inherit this archive.")
            }
            return label(
                "Перейдите в «Только чат», чтобы возобновить личную память.",
                "Switch to chat-only mode to resume personal memory.")
        }
        return label(
            "Заметки подбираются к сообщениям без вложений.", "Notes are selected for messages without attachments.")
    }

    @ViewBuilder private var overview: some View {
        HStack {
            Label("\(summary["first"].text) — \(summary["last"].text)", systemImage: "calendar")
                .font(.caption).monospacedDigit()
            Spacer()
            Text(label("Сообщений: \(total)", "\(total) messages")).font(.caption)
        }.foregroundStyle(.secondary)
        SettingsRow(
            title: label("Общая память ПМ", "Shared PM memory"),
            detail: label(
                "Главный чат и личные диалоги без проекта во всех окнах, включая новые.",
                "Home and personal chats without a project, in all windows, including new chats."),
            symbol: "person.2"
        ) {
            Toggle(
                label("Общая память ПМ", "Shared PM memory"),
                isOn: Binding(
                    get: { shared },
                    set: { on in
                        if on { confirm = "share" } else { share(false) }
                    })
            )
            .toggleStyle(.switch).labelsHidden().disabled(!shared && activeCount == 0 || !confirm.isEmpty)
        }
        if shared {
            let skipped = info["exceptions"].integer
            let api = info["api_profiles"].integer
            Text(
                label(
                    "Основной Codex · локальная Ollama · профили OpenAI API: \(api) · исключения: \(skipped)",
                    "Default Codex · local Ollama · OpenAI API profiles: \(api) · exceptions: \(skipped)")
            )
            .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
        VStack(alignment: .leading, spacing: 5) {
            if target != nil {
                Text(verbatim: destinationName).font(.callout.weight(.medium)).lineLimit(2)
            }
            Text(currentUse).font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if let name = externalName {
                Text(verbatim: name).font(.caption).foregroundStyle(.secondary)
            } else if chat?.provider == "claude" && target == nil && chat?.workspacePath == nil {
                Button(label("Обновить аккаунт Claude", "Refresh Claude account")) {
                    Task {
                        await app.claudeAccount.refresh(app: app, minimumInterval: 0)
                        await load()
                    }
                }
            }
        }
        if readerConnected {
            SettingsRow(
                title: readerProfile
                    ? label("Codex · все локальные чаты", "Codex · all local chats")
                    : label("Этот Mac · диалог Codex", "This Mac · Codex conversation"),
                detail: readerProfile
                    ? label(
                        "Чаты этого профиля Codex на Mac могут читать заметки и запрашивать короткие выдержки по теме, в том числе из других папок проектов.",
                        "Conversations in this Codex profile on this Mac can read notes and request short excerpts, including from other project folders."
                    )
                    : label(
                        "Один связанный диалог может запрашивать заметки и короткие выдержки по теме. Только чтение.",
                        "One linked conversation can look up notes and short topic excerpts. Read only."),
                symbol: "link"
            ) {
                if readerProfile {
                    Button(label("Только исходный чат", "Original chat only")) {
                        Task { await load("limit_reader", ["confirm": .bool(true)]) }
                    }.disabled(!confirm.isEmpty)
                }
                Button(label("Отвязать Codex", "Unlink Codex")) {
                    Task { await load("disconnect_reader", ["confirm": .bool(true)]) }
                }.disabled(!confirm.isEmpty)
            }
        }
    }

    @ViewBuilder private var controls: some View {
        PanelWrap {
            if target != nil {
                if enabled {
                    Button(
                        covered
                            ? label("Исключить этот чат", "Exclude this chat")
                            : label("Отключить от чата", "Disconnect chat")
                    ) {
                        access(false)
                    }
                } else if covered {
                    Button(label("Вернуть в общую память", "Include this chat again")) { access(true) }.disabled(
                        activeCount == 0)
                } else {
                    Button(label("Подключить к этому чату…", "Connect to this chat…")) {
                        reviewedDestination = target
                        confirm = "connect"
                    }
                    .disabled(activeCount == 0)
                }
            }
            if shared || info["connections"].integer > 0 || readerConnected {
                Button(label("Отключить везде", "Disconnect all")) { access(false, all: true) }
            }
            Menu {
                Button(label("Удалить локальный архив…", "Remove local archive…"), role: .destructive) {
                    confirm = "remove"
                }
            } label: {
                Image(systemName: "ellipsis.circle")
            }
            .menuStyle(.borderlessButton).fixedSize()
            .accessibilityLabel(label("Действия с архивом", "Archive actions"))
        }
        Text(
            label(
                "Активно заметок: \(activeCount) из \(notes.count). ПМ подбирает до пяти за раз. История хранится на Mac отдельно от резервных копий.",
                "\(activeCount) of \(notes.count) notes enabled. PM selects up to five at a time. History stays on this Mac, separate from PM backups."
            )
        )
        .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
    }

    private var confirmation: some View {
        VStack(alignment: .leading, spacing: 10) {
            if confirm == "share" || confirm == "connect" {
                if confirm == "connect", let name = externalName {
                    Text(verbatim: name).font(.headline)
                    Text(
                        label(
                            "Этот сервис сможет получать выбранные воспоминания и профиль общения. Проверьте получателя. Остальные чаты к нему не подключатся.",
                            "This service may receive selected memories and your conversation profile. Check the recipient. Other chats will stay unlinked."
                        )
                    )
                    .foregroundStyle(.orange)
                }
                if confirm == "share" {
                    Text(label("Включить память для личных чатов?", "Enable memory for personal chats?")).fontWeight(
                        .medium)
                    Text(
                        label(
                            "Включает основной Codex, локальную Ollama и уже настроенные подключения OpenAI API. Главный чат Codex сможет использовать заметки и с полным доступом. Новые аккаунты, проекты и поручения исключены.",
                            "Applies to default Codex, local Ollama and existing OpenAI API connections. The Codex home chat can also use notes with full access. New accounts, projects and delegated tasks are excluded."
                        ))
                } else {
                    Text(
                        label(
                            "Подключить личные заметки к этому чату и модели?",
                            "Connect personal notes to this chat and model?")
                    ).fontWeight(.medium)
                }
                Text(
                    label(
                        "В обычном текстовом запросе модель получит до пяти заметок. Провайдер может сохранить их в истории. Отключение действует на будущие запросы.",
                        "Plain text requests may include up to five notes. Providers may retain them in their history. Disconnecting affects future requests."
                    )
                ).font(.callout)
            } else {
                Text(
                    label(
                        "Удалить поиск и все заметки из этого архива? Исходный экспорт и обычная память ПМ останутся на месте.",
                        "Remove this local index and all its notes? The original export and ordinary PM memory will be kept."
                    ))
            }
            PanelWrap {
                Button(label("Отмена", "Cancel")) { confirm = "" }
                if confirm == "connect" {
                    Button(label("Подключить", "Connect")) { access(true) }
                        .buttonStyle(.borderedProminent).disabled(target == nil || target != reviewedDestination)
                } else if confirm == "share" {
                    Button(label("Включить общую память", "Enable shared memory")) { share(true) }
                        .buttonStyle(.borderedProminent)
                } else {
                    Button(label("Удалить", "Remove"), role: .destructive) {
                        Task { await load("remove", ["confirm": .bool(true)]) }
                    }
                }
            }
        }.padding(.vertical, 6)
    }

    private func share(_ on: Bool) {
        var params: [String: JSONValue] = ["enabled": .bool(on)]
        if on {
            let profiles = app.apiConnections.items.filter(PersonalArchiveRoute.official)
            params["api_ids"] = .array(profiles.map { .string($0.id.uuidString) })
            if let home = app.homeChat { params["home"] = .string(home.id.uuidString) }
        }
        Task { await load("sharing", params) }
    }
    @ViewBuilder private var library: some View {
        Picker(label("Раздел архива", "Archive view"), selection: $panel) {
            Text(label("Заметки", "Notes")).tag("notes")
            Text(label("Поиск", "Search")).tag("search")
            Text(label("Проверка", "Preview")).tag("preview")
        }.pickerStyle(.segmented).labelsHidden()
            .onChange(of: panel) { _, _ in resetSearch() }
        if panel == "notes" {
            if notes.isEmpty {
                Text(
                    label(
                        "Найдите свою реплику в поиске и добавьте короткую заметку.",
                        "Find your own message in Search to create a note."))
            }
            ForEach(notes, id: \.archiveNoteID) { card in
                VStack(alignment: .leading, spacing: 6) {
                    Toggle(
                        isOn: Binding(
                            get: { card["active"].flag },
                            set: { access($0, note: card["id"].text) })
                    ) {
                        Text(verbatim: card["content"].text).font(.callout).fixedSize(
                            horizontal: false, vertical: true)
                    }
                    PanelWrap {
                        ForEach(card["sources"].items, id: \.archiveRef) { ref in
                            Button {
                                reference(ref["key"].text, cardID: card["id"].text)
                            } label: {
                                Label(ref["day"].text, systemImage: "quote.bubble")
                                    .font(.caption.monospacedDigit())
                            }.buttonStyle(.borderless)
                        }
                        Menu {
                            Button(label("Изменить…", "Edit…")) {
                                resetSearch()
                                editingID = card["id"].text
                                note = card["content"].text
                                topics = card["topics"].items.map(\.text).joined(separator: ", ")
                            }
                            Button(label("Удалить заметку…", "Remove note…"), role: .destructive) {
                                resetSearch()
                                removingID = card["id"].text
                            }
                        } label: {
                            Image(systemName: "ellipsis.circle")
                        }
                        .menuStyle(.borderlessButton).fixedSize()
                        .accessibilityLabel(label("Действия с заметкой", "Note actions"))
                    }
                    if editingID == card["id"].text {
                        editor
                    } else if removingID == card["id"].text {
                        Text(
                            label(
                                "Удалить эту заметку? Оригинал из экспорта сохранится.",
                                "Remove this note? Any source in the original export will be kept.")
                        )
                        .font(.callout)
                        PanelWrap {
                            Button(label("Отмена", "Cancel")) { removingID = "" }
                            Button(label("Удалить", "Remove"), role: .destructive) {
                                Task { await load("delete_note", ["note": card["id"], "confirm": .bool(true)]) }
                            }
                        }
                    } else if source == card["id"].text {
                        ForEach(matches, id: \.archiveRef) { row in line(row) }
                    }
                }.padding(.vertical, 6)
            }
        } else {
            HStack {
                TextField(
                    panel == "search"
                        ? label("Слова из переписки", "Words from a conversation")
                        : label("Пример вопроса без отправки", "Try a question without sending"),
                    text: $question
                )
                .textFieldStyle(.roundedBorder).onSubmit { search() }
                .onChange(of: question) { _, _ in
                    matches = []
                    hits = []
                    searched = false
                    source = ""
                }
                Button(panel == "search" ? label("Найти", "Search") : label("Проверить", "Check")) {
                    search()
                }
                .disabled(question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
            if panel == "search" {
                Toggle(label("Только мои реплики", "Only my messages"), isOn: $mine)
                    .onChange(of: mine) { _, _ in
                        matches = []
                        searched = false
                    }
                ForEach(matches, id: \.archiveRef) { row in
                    line(row)
                    if row["role"].text == "user" {
                        if source == row["key"].text {
                            editor
                        } else {
                            Button(label("Добавить заметку…", "Add a note…")) {
                                source = row["key"].text
                                note = ""
                                topics = ""
                            }.buttonStyle(.borderless)
                        }
                    }
                }
            } else {
                Text(
                    label(
                        "Такую подборку получит модель в подключённом чате. Проверка выполняется на Mac без отправки запроса.",
                        "These notes would be selected for a connected text chat. Preview runs locally without sending a request."
                    )
                )
                .font(.caption).foregroundStyle(.secondary)
                ForEach(hits.indices, id: \.self) { i in Text(verbatim: hits[i]["note"].text).font(.callout)
                }
            }
            if searched && hits.isEmpty && matches.isEmpty {
                Text(label("Нет совпадений", "No matches")).foregroundStyle(.secondary)
            }
        }
    }
    private var editor: some View {
        VStack(alignment: .leading, spacing: 8) {
            TextField(
                label("Суть своими словами", "Summarize in your own words"), text: $note, axis: .vertical)
            TextField(label("Темы через запятую", "Topics separated by commas"), text: $topics)
            Text(
                label(
                    "Заметка будет доступна подключённым чатам. Не добавляйте пароли и контакты.",
                    "Linked chats can use this note. Leave out passwords and contact information.")
            ).font(.caption)
            PanelWrap {
                Button(label("Отмена", "Cancel")) {
                    source = ""
                    editingID = ""
                    note = ""
                    topics = ""
                }
                Button(label("Сохранить заметку", "Save note")) { save() }
                    .disabled(note.isEmpty || note.count > 420 || topics.isEmpty)
            }
        }.textFieldStyle(.roundedBorder)
    }
    private func line(_ row: JSONValue) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(
                verbatim: [
                    row["day"].text, row["role"].text == "user" ? label("Вы", "You") : "ChatGPT",
                    row["title"].text,
                ]
                .filter { !$0.isEmpty }.joined(separator: " · ")
            )
            .font(.caption).foregroundStyle(.secondary).lineLimit(2)
            Text(verbatim: row["text"].text).font(.callout).textSelection(.enabled)
        }.padding(.vertical, 5)
    }
    private func search() {
        let q = question.trimmingCharacters(in: .whitespacesAndNewlines)
        let limit = panel == "preview" ? 32_000 : 300
        guard q.unicodeScalars.count <= limit else {
            error = label("Сократите запрос до \(limit) символов.", "Use up to \(limit) characters.")
            return
        }
        guard !q.isEmpty else { return }
        let action = panel == "preview" ? "preview" : "search"
        Task { await load(action, ["query": .string(q), "author": .string(mine ? "user" : "both")]) }
    }
    private func reference(_ key: String, cardID: String) {
        let closing = source == cardID && selectedRef == key
        resetSearch()
        guard !closing else { return }
        source = cardID
        selectedRef = key
        Task { await load("search", ["reference": .string(key)]) }
    }
    private func resetSearch() {
        question = ""
        source = ""
        selectedRef = ""
        editingID = ""
        removingID = ""
        note = ""
        topics = ""
        matches = []
        hits = []
        searched = false
    }
    private func access(_ on: Bool, note: String? = nil, all: Bool = false) {
        var params: [String: JSONValue] = ["enabled": .bool(on), "disconnect_all": .bool(all)]
        if let note { params["note"] = .string(note) }
        Task { await load("access", params) }
    }
    private func save() {
        let keywords = topics.split(separator: ",").map {
            $0.trimmingCharacters(in: .whitespacesAndNewlines)
        }.filter { !$0.isEmpty }
        let value = note.trimmingCharacters(in: .whitespacesAndNewlines)
        if !editingID.isEmpty {
            let updates: [String: JSONValue] = [
                "note": .string(editingID), "content": .string(value),
                "topics": .array(keywords.map(JSONValue.string)),
            ]
            Task { await load("edit_note", updates) }
        } else {
            let card: JSONValue = .object([
                "category": .string("story"), "content": .string(value),
                "topics": .array(keywords.map(JSONValue.string)), "refs": .array([.string(source)]),
            ])
            Task { await load("note", ["card": card]) }
        }
    }
    private func pickFolder() {
        let picker = NSOpenPanel()
        picker.canChooseDirectories = true
        picker.canChooseFiles = false
        picker.allowsMultipleSelection = false
        picker.prompt = label("Создать локальную копию", "Index locally")
        app.presentFilePicker(picker) { result in
            guard result == .OK, let folder = picker.url else { return }
            Task { await load("import", ["folder": .string(folder.path)]) }
        }
    }
    @MainActor private func load(_ action: String = "status", _ input: [String: JSONValue] = [:])
        async
    {
        guard !busy, !app.serviceClient.configuration.isGuest else { return }
        busy = true
        error = nil
        defer { busy = false }
        var params = input
        if action == "access", confirm == "connect", target != reviewedDestination {
            confirm = ""
            self.error = label(
                "Подключение изменилось. Проверьте получателя.", "The connection changed. Review the recipient.")
            return
        }
        if let target { params["route"] = target }
        if available { params["version"] = info["version"] }
        do {
            let reply = try await app.serviceClient.request("personal_archive_" + action, params)
            guard !Task.isCancelled else { return }
            if action == "search" {
                searched = true
                matches = reply["results"].items
                hits = []
            } else if action == "preview" {
                searched = true
                hits = reply["notes"].items
                matches = []
            } else {
                if action != "status" { app.invalidateContextPreview() }
                info = reply
                confirm = ""
                resetSearch()
                if action == "note" || !enabled { panel = "notes" }
            }
        } catch {
            self.error = label(
                "Не удалось выполнить действие. Проверьте архив, выбранный чат и текст заметки.",
                "Could not finish. Check the archive, selected chat and note.")
        }
    }
}

extension JSONValue {
    fileprivate var archiveRef: String { self["key"].text }
    fileprivate var archiveNoteID: String { self["id"].text }
}
