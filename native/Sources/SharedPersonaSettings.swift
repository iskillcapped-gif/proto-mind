import Foundation
import SwiftUI

/// These fields describe the conversation, never a provider, account or tool grant.
struct SharedPersonality: Codable, Equatable {
    var enabled = false
    var name = ""
    var address = ""
    var tone = "close"
    var humor = "adaptive"
    var emoji = "adaptive"
    var candor = "direct"
    var initiative = "balanced"
    var stories = "natural"
    var followups = true
    var handoff = true
    var pins: [String] = []

    init() {}
    init(_ raw: JSONValue) throws {
        self = try JSONDecoder().decode(Self.self, from: JSONEncoder().encode(raw))
    }

    var payload: JSONValue {
        .object([
            "enabled": .bool(enabled), "name": .string(name), "address": .string(address),
            "tone": .string(tone), "humor": .string(humor), "emoji": .string(emoji),
            "candor": .string(candor), "initiative": .string(initiative), "stories": .string(stories),
            "followups": .bool(followups), "handoff": .bool(handoff), "pins": .array(pins.map(JSONValue.string)),
        ])
    }

    static func label(_ tag: String) -> String {
        switch tag {
        case "origin": return L10n.pick("Начало вашей истории", "Earliest memories")
        case "timeline": return L10n.pick("Вехи общей истории", "Shared milestones")
        case "topic": return L10n.pick("По теме сообщения", "Message topic")
        case "identity": return L10n.pick("Знакомство и имена", "Names and identity")
        case "followup": return L10n.pick("Продолжение предыдущей темы", "Previous topic")
        case "another": return L10n.pick("Другой эпизод", "Another memory")
        case "shared": return L10n.pick("Знакомые истории", "Shared memories")
        case "work": return L10n.pick("Совместная работа", "Working together")
        case "correction": return L10n.pick("Уточнение", "Correction")
        case "greeting": return L10n.pick("Встреча", "Greeting")
        case "farewell": return L10n.pick("Прощание", "Farewell")
        case "support": return L10n.pick("Поддержка", "Support")
        case "format": return L10n.pick("Строго по запросу", "Requested format")
        case "memory": return L10n.pick("Воспоминания", "Recall")
        default: return L10n.pick("Разговор", "Conversation")
        }
    }

    static func heading(_ profile: JSONValue) -> String {
        let kind = profile["selection"].text
        return label(kind.isEmpty || kind == "none" ? profile["scene"].text : kind)
    }
}

struct SharedPersonaSettings: View {
    @ObservedObject var app: AppModel
    let chat: Conversation?
    @Binding var active: Bool
    @State private var info: JSONValue = .null
    @State private var saved = SharedPersonality()
    @State private var draft = SharedPersonality()
    @State private var busy = false
    @State private var failed = false
    @State private var previous = ""
    @State private var question = ""
    @State private var sample: JSONValue = .null
    @State private var notice = ""
    @State private var adding = false
    @State private var event = ""
    @State private var tags = ""
    @State private var previewOpen = false

    private func l(_ ru: String, _ en: String) -> String { L10n.pick(ru, en) }
    private var connected: Bool { info["enabled"].flag }
    private var dirty: Bool { draft != saved }
    private var route: JSONValue? { chat.flatMap { app.personalDestination($0) } }
    private var archivePresent: Bool { info["available"].flag }
    private var stories: [JSONValue] {
        info["notes"].items.filter { ["story", "project"].contains($0["category"].text) && $0["active"].flag }
    }
    private var profileTitle: String { draft.name.isEmpty ? "Proto-Mind" : draft.name }
    private var recipient: String {
        if let chat, chat.workspacePath != nil || chat.workspaceParentID != nil {
            return l("В этом чате личные воспоминания не используются.", "This chat does not use personal history.")
        }
        if !connected {
            return l(
                "Для этого чата откройте «Память» и выберите доступ.", "Choose access for this conversation under Memory.")
        }
        if let chat,
            app.apiWebEnabled(chat) || app.apiWorkspaceToolsAllowed(chat)
                || (app.hasAgentAccessSelection(chat) && !info["full_access_home"].flag)
        {
            return l(
                "Подключено. Для обычного разговора приостановите инструменты.",
                "Connected. Pause tools to use personal history.")
        }
        return l(
            "Профиль следует за диалогом при смене подключённой модели.",
            "The same profile follows the chat across connected models.")
    }

    var body: some View {
        Group {
            Section {
                if info.isNull && !failed {
                    ProgressView().controlSize(.small)
                } else if !archivePresent && !failed {
                    SettingsRow(
                        title: l("Общая история", "Shared history"),
                        detail: l(
                            "Создайте личный архив и выберите чаты. Здесь можно настроить имя, характер и память для разных моделей.",
                            "Create a personal archive and choose chats. Then set up a name, conversation style and memories across models."
                        ),
                        symbol: "person.crop.circle")
                    jumpToMemory
                } else if archivePresent {
                    SettingsRow(title: profileTitle, detail: recipient, symbol: "person.wave.2") {
                        Toggle(l("Единая личность", "Shared identity"), isOn: $draft.enabled)
                            .labelsHidden().toggleStyle(.switch)
                            .accessibilityLabel(l("Единая личность", "Shared identity"))
                            .disabled(app.personaEnabled && !draft.enabled)
                    }
                    if app.personaEnabled {
                        Text(
                            l(
                                "Чтобы сменить профиль, отключите прежний Brother внизу.",
                                "To switch profiles, turn off the previous Brother profile below.")
                        )
                        .font(.caption).foregroundStyle(.orange)
                    }
                    if !connected && !dirty { jumpToMemory }
                    if draft.enabled {
                        identity
                    }
                    if dirty { saveBar }
                    if !notice.isEmpty && !failed {
                        Label(notice, systemImage: "checkmark.circle").foregroundStyle(PanelDesign.tint).font(.caption)
                    }
                }
                if failed {
                    Text(
                        l(
                            "Не удалось выполнить действие. Проверьте текст или обновите профиль, если он изменился в другом окне.",
                            "Unable to complete this action. Check your text or reload a profile changed in another window."
                        )
                    )
                    .font(.callout).foregroundStyle(.orange)
                    Button(l("Загрузить сохранённое", "Reload saved settings")) { Task { await run() } }
                }
            } header: {
                Text(l("Единая личность", "Shared identity"))
            }
            if archivePresent && draft.enabled {
                personality
                remembering
                if dirty { Section { saveBar } }
                preview
            }
        }
        .disabled(busy)
        .task { if info.isNull && !failed { await run() } }
        .onChange(of: draft) { _, _ in
            sample = .null
            notice = ""
        }
    }

    private var jumpToMemory: some View {
        Button {
            app.settingsSection = .learning
        } label: {
            Label(l("Открыть память", "Open memory"), systemImage: "books.vertical")
        }
    }

    @ViewBuilder private var identity: some View {
        TextField(l("Имя помощника", "Assistant name"), text: $draft.name, prompt: Text("Proto-Mind"))
            .textFieldStyle(.roundedBorder)
        TextField(
            l("Как обращаться к тебе", "How to address you"), text: $draft.address,
            prompt: Text(l("По ситуации", "Automatic"))
        ).textFieldStyle(.roundedBorder)
        let since = info["summary"]["first"].text
        Text(
            l(
                "Первая запись от \(since)   ·   Историй и проектов — \(stories.count)",
                "Earliest record on \(since)   ·   \(stories.count) stories and projects")
        )
        .font(.caption).foregroundStyle(.secondary).monospacedDigit()
    }

    private var saveBar: some View {
        HStack {
            Text(l("Изменения не сохранены", "Unsaved changes")).font(.caption).foregroundStyle(.secondary)
            Spacer()
            Button(l("Отменить", "Cancel")) {
                draft = saved
                failed = false
            }
            Button(l("Сохранить", "Save")) {
                Task { await run("personality", ["personality": draft.payload]) }
            }.buttonStyle(.borderedProminent).disabled(draft.name.count > 36 || draft.address.count > 36)
        }
    }

    private var personality: some View {
        Section {
            Picker(l("Тон", "Tone"), selection: $draft.tone) {
                Text(l("По-домашнему", "Familiar")).tag("close")
                Text(l("Дружеский", "Friendly")).tag("friendly")
                Text(l("Сдержанный", "Reserved")).tag("reserved")
            }
            Picker(l("Юмор", "Humor"), selection: $draft.humor) {
                Text(l("По ситуации", "Adapt")).tag("adaptive")
                Text(l("Чаще шутить", "More playful")).tag("playful")
                Text(l("Без шуток", "No jokes")).tag("off")
            }
            Picker(l("Эмодзи", "Emoji"), selection: $draft.emoji) {
                Text(l("Подстраиваться", "Match me")).tag("adaptive")
                Text(l("Изредка", "Rarely")).tag("rare")
                Text(l("Без эмодзи", "None")).tag("off")
            }
            Picker(l("Как возражать", "Disagreement"), selection: $draft.candor) {
                Text(l("Прямо и по делу", "Direct")).tag("direct")
                Text(l("Мягко", "Gently")).tag("gentle")
            }
            Picker(l("Инициатива", "Initiative"), selection: $draft.initiative) {
                Text(l("По ситуации", "Balanced")).tag("balanced")
                Text(l("Предлагать идеи", "Suggest ideas")).tag("proactive")
                Text(l("Только по запросу", "Only when asked")).tag("quiet")
            }
        } header: {
            Text(l("Манера общения", "Conversation style"))
        } footer: {
            SettingsFooter(
                l(
                    "В сложном разговоре важнее поддержать. Для работы и писем приоритет у задачи и её получателя.",
                    "In a difficult moment, support comes first. Work and drafts follow the task and its audience."))
        }
    }

    private var remembering: some View {
        Section {
            Picker(l("Личные истории", "Personal stories"), selection: $draft.stories) {
                Text(l("Вспоминать к месту", "When relevant")).tag("natural")
                Text(l("По моей просьбе", "On request")).tag("requested")
            }
            Toggle(l("Подхватывать тему коротких вопросов", "Follow the topic of brief follow-ups"), isOn: $draft.followups)
            Toggle(l("Продолжать после смены модели", "Continue across model changes"), isOn: $draft.handoff)
            Text(
                l(
                    "Если сохранённая сессия пропустила часть этого чата, ПМ передаст до трёх последних пар реплик. Точный состав виден в контексте перед отправкой.",
                    "When a saved session missed turns in this chat, PM can include up to three recent exchanges. Inspect the selection before sending."
                )
            )
            .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            if !stories.isEmpty {
                DisclosureGroup {
                    ForEach(stories, id: \.personalityNoteID) { card in
                        let id = card["id"].text
                        Toggle(
                            isOn: Binding(
                                get: { draft.pins.contains(id) },
                                set: { on in
                                    if on && !draft.pins.contains(id) && draft.pins.count < 9 {
                                        draft.pins.append(id)
                                    } else if !on {
                                        draft.pins.removeAll { $0 == id }
                                    }
                                })
                        ) {
                            Text(verbatim: card["content"].text).font(.callout).fixedSize(horizontal: false, vertical: true)
                        }.disabled(draft.pins.count >= 9 && !draft.pins.contains(id))
                    }
                } label: {
                    SettingsRow(
                        title: l("Важные для нас моменты", "Shared milestones"),
                        detail: l(
                            "Выбрано \(draft.pins.count) из 9. Помогают, когда вопрос без конкретной темы.",
                            "\(draft.pins.count) of 9 selected. Used for questions without a specific topic."),
                        symbol: "bookmark")
                }
            }
            if adding {
                newStory
            } else {
                Button {
                    adding = true
                } label: {
                    Label(l("Добавить воспоминание", "Add a memory"), systemImage: "plus.circle")
                }
                .disabled(dirty)
            }
            if !dirty { jumpToMemory }
        } header: {
            Text(l("Наша история", "Our history"))
        } footer: {
            SettingsFooter(
                l(
                    "Личные данные получают только подключённые чаты. Смена модели не расширяет разрешения.",
                    "Only connected chats receive personal context. Switching models does not extend permissions."))
        }
    }

    private var newStory: some View {
        VStack(alignment: .leading, spacing: 8) {
            if connected, let chat, chat.workspacePath == nil, chat.workspaceParentID == nil {
                let recent = Self.eligiblePrompts(chat)
                if !recent.isEmpty {
                    Menu(l("Взять мою фразу из чата", "Start with my message")) {
                        ForEach(recent) { message in
                            Button {
                                event = message.text
                            } label: {
                                Text(verbatim: String(message.text.prefix(64))).lineLimit(1)
                            }
                        }
                    }.fixedSize().disabled(!event.isEmpty)
                }
            }
            TextField(l("Что важно сохранить?", "What should we keep?"), text: $event, axis: .vertical).lineLimit(2...6)
            TextField(l("Темы через запятую", "Topics separated by commas"), text: $tags)
            Text(
                l(
                    "Это твоя запись. Она станет доступна связанным чатам. Не добавляй пароли или контакты.",
                    "Your note will be available in linked chats. Omit credentials and contact details.")
            )
            .font(.caption).foregroundStyle(.secondary)
            PanelWrap {
                Button(l("Отменить", "Cancel")) {
                    adding = false
                    event = ""
                    tags = ""
                }
                Button(l("Запомнить", "Remember")) {
                    let keywords = tags.split(separator: ",").map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
                        .filter { !$0.isEmpty }
                    let body = event.split(whereSeparator: \.isWhitespace).joined(separator: " ")
                    let card: JSONValue = .object([
                        "content": .string(body), "topics": .array(keywords.map(JSONValue.string)),
                        "category": .string("story"),
                    ])
                    Task { await run("moment", ["card": card, "confirm": .bool(true)]) }
                }.buttonStyle(.borderedProminent)
                    .disabled(
                        dirty || event.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || tags.isEmpty
                            || event.unicodeScalars.count > 420)
            }
        }.textFieldStyle(.roundedBorder)
    }

    /// Offer only the operator's own verified text in this chat. The explicit
    /// Save below records the edited version as a new, owner-authored note.
    static func eligiblePrompts(_ chat: Conversation) -> [ChatMessage] {
        guard !chat.archived, chat.workspacePath == nil, chat.workspaceParentID == nil, chat.pendingBranch == nil else {
            return []
        }
        let messages = chat.messages
        return messages.indices.reversed().prefix(40).compactMap { index -> ChatMessage? in
            guard index > 0, PersonalArchiveRoute.usedArchive(messages[index]),
                let raw = messages[index].turnReference,
                let receipt = try? NativeTurnReference(raw)
            else { return nil }
            let source = messages[index - 1]
            guard receipt.matches(source: source, assistant: messages[index], conversation: chat.id),
                source.operatorInput == false, !source.text.isEmpty, source.text.unicodeScalars.count <= 420,
                source.taskUpdates?.isEmpty != false, source.imageContext?.isEmpty != false,
                source.fileContext?.isEmpty != false, source.videoContext?.isEmpty != false,
                source.pdfContext?.isEmpty != false,
                !source.text.hasPrefix("/")
            else { return nil }
            return source
        }.prefix(6).map { $0 }
    }

    private var preview: some View {
        Section {
            DisclosureGroup(isExpanded: $previewOpen) {
                PanelWrap {
                    Button(l("Начало истории", "How it started")) {
                        previous = ""
                        question = l("С чего мы начинали?", "What was our first conversation?")
                    }
                    Button(l("Что-нибудь наше", "Shared moment")) {
                        previous = ""
                        question = l("Вспомни что-нибудь наше", "Recall a shared memory")
                    }
                    Button(l("Сложный день", "Hard day")) {
                        previous = ""
                        question = l("Мне тяжело. Давай без шуток.", "I'm exhausted. No jokes today.")
                    }
                }
                TextField(l("Предыдущая реплика (необязательно)", "Previous message (optional)"), text: $previous)
                    .onChange(of: previous) { _, _ in sample = .null }
                TextField(l("Что бы ты спросил?", "Try a question"), text: $question, axis: .vertical)
                    .onChange(of: question) { _, _ in sample = .null }
                Button(l("Проверить локально", "Preview locally")) {
                    Task {
                        await run(
                            "preview",
                            ["query": .string(question), "previous": .string(previous), "draft_profile": draft.payload])
                    }
                }.disabled(question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                if !sample.isNull {
                    let view = sample["personality"]
                    Label(SharedPersonality.heading(view), systemImage: "quote.bubble").font(.callout.weight(.medium))
                    ForEach(Array(sample["notes"].items.enumerated()), id: \.offset) { _, item in
                        Text(verbatim: item["note"].text).font(.callout).fixedSize(horizontal: false, vertical: true)
                    }
                    if sample["notes"].items.isEmpty {
                        Text(l("Без личных заметок", "No personal notes")).foregroundStyle(.secondary)
                    }
                }
            } label: {
                SettingsRow(
                    title: l("Проверить без отправки", "Try without sending"),
                    detail: l(
                        "Посмотри, какие воспоминания подходят к вопросу. Модель не вызывается.",
                        "See which memories fit a question. No model call."), symbol: "magnifyingglass")
            }.textFieldStyle(.roundedBorder)
        } header: {
            Text(l("Предпросмотр", "Preview"))
        }
    }

    @MainActor private func run(_ action: String = "status", _ fields: [String: JSONValue] = [:]) async {
        guard !busy, !app.serviceClient.configuration.isGuest else { return }
        busy = true
        failed = false
        notice = ""
        defer { busy = false }
        var params = fields
        if let route { params["route"] = route }
        if archivePresent { params["version"] = info["version"] }
        do {
            let reply = try await app.serviceClient.request("personal_archive_" + action, params)
            guard !Task.isCancelled else { return }
            if action == "preview" {
                sample = reply
                return
            }
            if reply["available"].flag {
                let loaded = try SharedPersonality(reply["personality"])
                saved = loaded
                draft = loaded
                active = loaded.enabled
            } else {
                active = false
            }
            info = reply
            sample = .null
            if action != "status" {
                app.invalidateContextPreview()
                notice = action == "moment" ? l("Воспоминание добавлено", "Memory added") : l("Сохранено", "Saved")
                event = ""
                tags = ""
                adding = false
            }
        } catch { failed = true }
    }
}

extension JSONValue {
    fileprivate var personalityNoteID: String { self["id"].text }
}
