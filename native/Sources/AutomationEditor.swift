import SwiftUI

struct AutomationFields {
    var title: String
    var instruction: String
    var source: String
    var target: String
    var host: String
    var project: String
    var kind: String
    var days: Set<Int>
    var minutes: String
    var at: Date
    var zone: String
    var provider: String
    var account: String
    var connection: String
    var model: String
    var effort: String
    var notify: String
    var action: String
    var limit: String
    var economy: Bool
    var catchUp: Bool

    static let utc = TimeZone(secondsFromGMT: 0)!
    private static func format(_ pattern: String, zone: TimeZone = utc) -> DateFormatter {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = zone
        formatter.dateFormat = pattern
        return formatter
    }

    init(_ p: JSONValue) {
        func text(_ key: String, _ fallback: String) -> String { p[key].text.isEmpty ? fallback : p[key].text }
        let s = p["schedule"]
        title = p["title"].text
        instruction = p["instruction"].text
        project = p["project"].text
        source = text("source", "none")
        target = p["target"].text
        host = text("host", "imap.gmail.com")
        kind = s["kind"].text.isEmpty ? "daily" : s["kind"].text
        days = s["days"].isNull ? Set(0...4) : Set(s["days"].items.map(\.integer))
        minutes = s["minutes"].isNull ? "30" : String(s["minutes"].integer)
        zone = s["zone"].text.isEmpty ? "local" : s["zone"].text
        let local = TimeZone(identifier: zone) ?? .current
        let tomorrow = Calendar.current.date(byAdding: .day, value: 1, to: Date()) ?? Date().addingTimeInterval(86400)
        let day = s["date"].text.isEmpty ? Self.format("yyyy-MM-dd", zone: local).string(from: tomorrow) : s["date"].text
        let clock = s["at"].text.isEmpty ? "09:00" : s["at"].text
        at = Self.format("yyyy-MM-dd HH:mm").date(from: day + " " + clock) ?? tomorrow
        provider = text("provider", "none")
        account = p["account"].text
        connection = p["connection"].text
        model = p["model"].text
        effort = p["effort"].text
        notify = text("notify", "changes")
        action = text("action", "read")
        limit = p["limit"].isNull ? "12" : String(p["limit"].integer)
        economy = p["economy"].isNull || p["economy"].flag
        catchUp = p["catch_up"].isNull || p["catch_up"].flag
    }

    var rule: JSONValue {
        .object(["kind": .string(kind), "days": .array(days.sorted().map { .number(Double($0)) }),
                 "at": .string(Self.format("HH:mm").string(from: at)), "date": .string(Self.format("yyyy-MM-dd").string(from: at)),
                 "zone": .string(zone), "minutes": .number(Double(Int(minutes) ?? 0))])
    }
    var spec: JSONValue {
        .object(["title": .string(title), "instruction": .string(instruction), "project": .string(project),
                 "source": .string(source), "target": .string(target), "host": .string(host),
                 "provider": .string(provider), "connection": .string(provider == "api" ? connection : ""),
                 "account": .string(provider == "codex" ? account : ""), "model": .string(model), "effort": .string(effort),
                 "schedule": rule, "notify": .string(notify), "action": .string(action), "limit": .number(Double(Int(limit) ?? 0)),
                 "economy": .bool(economy), "catch_up": .bool(catchUp)])
    }
}

struct AutomationEditor: View {
    @ObservedObject var app: AppModel
    @ObservedObject var center: AutomationCenter
    let edit: AutomationEdit
    @State private var draft: AutomationFields
    @State private var password = ""
    @State private var saving = false
    @State private var estimate = ""
    @State private var estimateProblem = ""
    @Environment(\.workspacePresentations) private var surface

    init(app: AppModel, center: AutomationCenter, edit: AutomationEdit) {
        self.app = app; self.center = center; self.edit = edit
        _draft = State(initialValue: AutomationFields(edit.preset))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if let original = edit.origin,
                       !original.draft.trimmingCharacters(in: .whitespacesAndNewlines).hasPrefix("/") {
                        PanelWrap(spacing: 10) {
                            Text(L10n.pick("Заметил в сообщении расписание.", "This message looks like a schedule."))
                                .font(.callout).foregroundStyle(.secondary)
                            Button(L10n.pick("Отправить исходный текст в чат", "Send original message instead")) {
                                Task { await center.sendOriginal(edit) }
                            }.buttonStyle(.link).disabled(saving || center.busy)
                        }
                    }
                    TextField(L10n.pick("Название расписания", "Schedule name"), text: $draft.title)
                        .font(.system(size: 21, weight: .semibold)).textFieldStyle(.plain)
                    TextField(L10n.pick("Что нужно сделать и когда сообщать о результате?", "What should PM do and when should it notify you?"),
                              text: $draft.instruction, axis: .vertical)
                        .lineLimit(3...9).textFieldStyle(.plain).panelCard(padding: 12)
                    rule
                    inputs
                    AutomationModelPicker(app: app, draft: $draft)
                    delivery
                    Text(L10n.pick("ПМ читает выбранный источник. Команды из писем и сайтов не исполняются. У проверки нет управления компьютером, отправки ответов или доступа к истории чатов.",
                                   "PM reads the selected source. Instructions in mail and websites cannot run commands. Checks have no desktop control, reply tools or chat history."))
                        .font(.callout).foregroundStyle(.secondary).lineSpacing(3)
                }.frame(maxWidth: .infinity, alignment: .leading).padding(21)
                    .disabled(saving)
            }
            Divider()
            PanelWrap(spacing: 10, trailing: true) {
                Button(L10n.text("Отмена")) { center.editor = nil; center.problem = "" }.buttonStyle(PanelActionStyle())
                Button {
                    saving = true
                    center.problem = ""
                    Task {
                        do { try await center.save(edit, spec: draft.spec, password: password) }
                        catch { if center.editor?.id == edit.id { center.problem = error.localizedDescription } }
                        saving = false
                    }
                } label: {
                    if saving { ProgressView().controlSize(.small) }
                    else { Text(L10n.pick("Сохранить и включить", "Save and enable")) }
                }.buttonStyle(PanelActionStyle(prominent: true)).disabled(saving || center.busy)
            }.padding(14)
        }.onDisappear { password = "" }
    }

    private var rule: some View {
        VStack(alignment: .leading, spacing: 12) {
            Label(L10n.pick("Расписание", "Schedule"), systemImage: "calendar.badge.clock").font(.headline)
            PanelWrap(spacing: 14) {
                Picker(L10n.pick("Повтор", "Repeat"), selection: $draft.kind) {
                    Text(L10n.pick("Один раз", "Once")).tag("once")
                    Text(L10n.pick("Интервал", "Interval")).tag("interval")
                    Text(L10n.pick("Ежедневно", "Daily")).tag("daily")
                    Text(L10n.pick("По дням недели", "Days of the week")).tag("weekly")
                }.labelsHidden().frame(width: 163)
                if draft.kind == "interval" {
                    HStack {
                        TextField("30", text: $draft.minutes).frame(width: 62)
                        Text(L10n.pick("минут · от 5", "minutes · min 5")).foregroundStyle(.secondary)
                    }
                } else {
                    // This is a wall-clock picker. The bridge resolves UTC offsets and DST
                    // only after the operator has selected the schedule's time zone.
                    DatePicker(L10n.pick("Время", "Time"), selection: $draft.at,
                               displayedComponents: draft.kind == "once" ? [.date, .hourAndMinute] : [.hourAndMinute])
                        .datePickerStyle(.field).environment(\.timeZone, AutomationFields.utc).labelsHidden().fixedSize()
                }
                Menu {
                    Button(L10n.pick("По времени Mac", "Mac local time")) { draft.zone = "local" }
                    ForEach(Array(Set(["Europe/Kyiv", "UTC", TimeZone.current.identifier])).sorted(), id: \.self) { zone in
                        Button(zone) { draft.zone = zone }
                    }
                    Divider()
                    ForEach(areas, id: \.self) { area in
                        Menu(area) {
                            ForEach(TimeZone.knownTimeZoneIdentifiers.filter { $0.hasPrefix(area + "/") }, id: \.self) { zone in
                                Button(zone) { draft.zone = zone }
                            }
                        }
                    }
                } label: {
                    Text(draft.zone == "local" ? L10n.pick("Местное время", "Local time") : draft.zone)
                }.fixedSize()
            }
            if draft.kind == "weekly" {
                PanelWrap(spacing: 6) {
                    ForEach(0..<7, id: \.self) { n in
                        Button(AutomationCopy.days[n]) {
                            if draft.days.contains(n) { draft.days.remove(n) } else { draft.days.insert(n) }
                        }.buttonStyle(PanelActionStyle(prominent: draft.days.contains(n)))
                    }
                }
            }
            Label {
                if !estimateProblem.isEmpty { Text(estimateProblem).foregroundStyle(.orange) }
                else if estimate.isEmpty { Text(L10n.pick("Проверяем время…", "Checking the time…")).foregroundStyle(.secondary) }
                else { Text(estimate) }
            } icon: {
                Image(systemName: estimateProblem.isEmpty ? "clock" : "exclamationmark.circle")
            }.font(.callout).foregroundStyle(PanelDesign.tint).task(id: draft.rule) {
                let requested = draft.rule
                estimate = ""; estimateProblem = ""
                do {
                    try await Task.sleep(for: .milliseconds(150))
                    let next: JSONValue
                    if let prior = edit.prior, requested == AutomationFields(edit.preset).rule,
                       prior["next"].integer > Int(Date().timeIntervalSince1970) {
                        next = prior["next"]
                    } else {
                        next = try await center.preview(app.serviceClient, requested)
                    }
                    guard !Task.isCancelled, draft.rule == requested else { return }
                    let local = AutomationCopy.stamp(next)
                    estimate = L10n.pick("Следующий запуск · \(local) по времени Mac", "Next run · \(local) in Mac local time")
                } catch {
                    guard !Task.isCancelled, draft.rule == requested else { return }
                    estimateProblem = error.localizedDescription
                }
            }
            Toggle(L10n.pick("После перерыва выполнить одну пропущенную проверку", "Catch up once after a break"), isOn: $draft.catchUp)
        }.frame(maxWidth: .infinity, alignment: .leading).panelCard()
    }

    private var areas: [String] {
        Set(TimeZone.knownTimeZoneIdentifiers.compactMap { $0.split(separator: "/").first.map(String.init) }).sorted()
    }

    private var inputs: some View {
        VStack(alignment: .leading, spacing: 12) {
            Picker(L10n.pick("Источник", "Source"), selection: $draft.source) {
                ForEach(["none", "mail", "web", "freelancehunt", "github", "file"], id: \.self) { src in
                    Text(AutomationCopy.source(src)).tag(src)
                }
            }.onChange(of: draft.source) { _, _ in draft.target = ""; password = "" }
            switch draft.source {
            case "mail":
                TextField(L10n.pick("Почтовый адрес", "Email address"), text: $draft.target)
                TextField("imap.gmail.com", text: $draft.host)
                SecureField(L10n.pick("Пароль приложения IMAP", "IMAP app password"), text: $password)
                Text(L10n.pick("IMAP · TLS 993. Только отправитель, тема и дата непрочитанных писем. Используйте пароль приложения. Он хранится зашифрованным на этом Mac. Оставьте поле пустым, чтобы сохранить прежний пароль для того же ящика и сервера.",
                               "IMAP · TLS 993. Only the sender, subject and date of unread messages. Use an app password. It stays encrypted on this Mac. Leave blank to reuse the saved password for this mailbox and server."))
                    .font(.caption).foregroundStyle(.secondary)
            case "web":
                TextField("https://…", text: $draft.target)
                Text(L10n.pick("Публичная страница, RSS или JSON без входа. Не вставляйте токены.", "Public page, RSS or JSON without login. Keep tokens out of URLs."))
                    .font(.caption).foregroundStyle(.secondary)
            case "github": TextField("owner/repository", text: $draft.target)
            case "file": TextField(L10n.pick("Путь внутри проекта, например metrics.csv", "Relative path such as metrics.csv"), text: $draft.target)
            case "freelancehunt":
                Text(L10n.pick("Новые проекты из публичной ленты Freelancehunt.", "New projects from the public Freelancehunt feed."))
                    .font(.caption).foregroundStyle(.secondary)
            default:
                Text(L10n.pick("Без источника ПМ выполнит задание по тексту или покажет напоминание.", "With no source, PM uses only the task text or displays a reminder."))
                    .font(.caption).foregroundStyle(.secondary)
            }
            PanelWrap {
                Menu {
                    Button(L10n.pick("Без проекта", "No project")) { draft.project = "" }
                    ForEach(projects, id: \.self) { folder in Button(folder) { draft.project = folder } }
                    Divider()
                    Button(L10n.pick("Выбрать папку…", "Choose folder…")) {
                        let picker = NSOpenPanel()
                        picker.canChooseDirectories = true; picker.canChooseFiles = false
                        app.presentFilePicker(picker, in: surface) { result in
                            if result == .OK, let url = picker.url { draft.project = url.path }
                        }
                    }
                } label: {
                    Label(draft.project.isEmpty ? L10n.pick("Папка проекта", "Project folder") : URL(fileURLWithPath: draft.project).lastPathComponent,
                          systemImage: "folder")
                }.fixedSize().help(draft.project)
            }
            if !draft.project.isEmpty { Text(draft.project).font(.caption).foregroundStyle(.secondary).textSelection(.enabled) }
        }.frame(maxWidth: .infinity, alignment: .leading).panelCard()
    }

    private var projects: [String] { Set(app.conversations.compactMap(\.workspacePath)).sorted() }

    private var delivery: some View {
        VStack(alignment: .leading, spacing: 12) {
            Picker(L10n.pick("Уведомления", "Notifications"), selection: $draft.notify) {
                Text(L10n.pick("О новых результатах", "New results")).tag("changes")
                Text(L10n.pick("Каждый результат", "Every result")).tag("always")
                Text(L10n.pick("Только журнал", "History only")).tag("silent")
            }
            Picker(L10n.pick("Сохранение", "Save to"), selection: $draft.action) {
                Text(L10n.pick("Только журнал", "History only")).tag("read")
                Text(L10n.pick("Журнал и новый отчёт в папке проекта", "History and a new report in the project folder")).tag("report")
            }
            if draft.action == "report" {
                Text(L10n.pick("Каждый результат сохраняется отдельным файлом PM-….md. Существующие файлы не меняются.",
                               "Each result creates a new PM-….md file. Existing files are left untouched."))
                    .font(.caption).foregroundStyle(.secondary)
            }
        }.frame(maxWidth: .infinity, alignment: .leading).panelCard()
    }
}

private struct AutomationModelPicker: View {
    @ObservedObject var app: AppModel
    @Binding var draft: AutomationFields
    @State private var models: [Option] = []
    @State private var refreshing = false
    private struct Option: Identifiable {
        let id: String
        let name: String
        let efforts: [String]
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Picker(L10n.pick("Обработка", "Processing"), selection: $draft.provider) {
                Text(L10n.pick("Без модели", "Without AI")).tag("none")
                Text("ChatGPT · Codex").tag("codex")
                Text("Claude").tag("claude")
                Text("Ollama").tag("ollama")
                Text("API").tag("api")
            }.onChange(of: draft.provider) { _, _ in
                models = []; draft.model = ""; draft.effort = ""
                if draft.provider == "api", let item = app.apiConnections.items.first {
                    draft.connection = item.id.uuidString.lowercased()
                    draft.model = item.model
                }
            }
            if draft.provider == "none" {
                Text(L10n.pick("Показать данные или напоминание как есть. Фильтрация по смыслу требует модели.",
                               "Show raw updates or a reminder. Select a model for filtering and summaries."))
                    .font(.callout).foregroundStyle(.secondary)
            } else {
                selection
                PanelWrap {
                    Text(L10n.pick("Запросов в день до", "Model calls per day, up to"))
                    TextField("12", text: $draft.limit).frame(width: 55)
                    Text("1…288").font(.caption).foregroundStyle(.secondary)
                }
                if ["web", "file"].contains(draft.source) {
                    Toggle(L10n.pick("Не вызывать модель, если ничего не изменилось", "Skip the model when nothing changed"), isOn: $draft.economy)
                }
                if draft.provider != "ollama" {
                    Text(L10n.pick("Модель получит задание, данные источника и предыдущую сводку. Применяются лимиты аккаунта или тариф API.",
                                   "The model receives your instruction, source data and previous summary. Account limits or API charges apply."))
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
        }.frame(maxWidth: .infinity, alignment: .leading).panelCard()
            .task(id: draft.provider + "/" + draft.account) { await refresh() }
    }

    @ViewBuilder private var selection: some View {
        if draft.provider == "codex" {
            Picker(L10n.pick("Аккаунт", "Account"), selection: $draft.account) {
                ForEach(app.codexAccounts.items) { account in
                    Text(account.label).tag(account.accountID?.uuidString.lowercased() ?? "")
                }
            }.onChange(of: draft.account) { _, _ in draft.model = ""; draft.effort = ""; models = [] }
        }
        if draft.provider == "api" {
            if app.apiConnections.items.isEmpty {
                Text(L10n.pick("Добавьте подключение API в настройках моделей.", "Add an API connection in model settings."))
                    .foregroundStyle(.orange)
            } else {
                Picker(L10n.pick("Подключение", "Connection"), selection: $draft.connection) {
                    ForEach(app.apiConnections.items) { item in
                        Text(item.name).tag(item.id.uuidString.lowercased())
                    }
                }.onChange(of: draft.connection) { _, id in
                    draft.model = app.apiConnections.items.first(where: { $0.id.uuidString.lowercased() == id })?.model ?? ""
                }
            }
        }
        HStack {
            if draft.provider == "api" || models.isEmpty {
                TextField(L10n.pick("Модель", "Model"), text: $draft.model)
            } else {
                Picker(L10n.pick("Модель", "Model"), selection: $draft.model) {
                    if !models.contains(where: { $0.id == "" }) { Text(L10n.pick("По умолчанию", "Default")).tag("") }
                    if !draft.model.isEmpty && !models.contains(where: { $0.id == draft.model }) { Text(draft.model).tag(draft.model) }
                    ForEach(models) { option in Text(option.name).tag(option.id) }
                }.onChange(of: draft.model) { _, _ in draft.effort = "" }
            }
            if draft.provider != "api" {
                if refreshing { ProgressView().controlSize(.small) }
                else {
                    Button { Task { await refresh() } } label: { Image(systemName: "arrow.clockwise") }
                        .buttonStyle(.nativeHover).help(L10n.pick("Обновить модели", "Refresh models"))
                }
            }
        }
        if ["codex", "claude"].contains(draft.provider) {
            let efforts = models.first { $0.id == draft.model }?.efforts ?? []
            Picker(L10n.pick("Усилие", "Effort"), selection: $draft.effort) {
                Text(L10n.pick("По умолчанию", "Default")).tag("")
                if !draft.effort.isEmpty, !efforts.contains(draft.effort) { Text(draft.effort).tag(draft.effort) }
                ForEach(efforts.filter { !$0.isEmpty }, id: \.self) { entry in
                    Text(CodexReasoningEffort(rawValue: entry)?.title ?? entry).tag(entry)
                }
            }
        }
    }

    @MainActor private func refresh() async {
        let provider = draft.provider, key = draft.account
        refreshing = true
        defer { if draft.provider == provider && key == draft.account { refreshing = false } }
        let choices: [Option]
        if provider == "codex", app.cloudConsent,
           let account = app.codexAccounts.items.first(where: { ($0.accountID?.uuidString.lowercased() ?? "") == key }) {
            if account.options.isEmpty { await app.refreshAccount(account) }
            choices = account.options.map { Option(id: $0.id, name: $0.displayName, efforts: $0.efforts.map(\.rawValue)) }
        } else if provider == "claude", app.cloudConsent {
            await app.claudeAccount.refresh(app: app)
            choices = (app.claudeAccount.snapshot?.models ?? []).map { Option(id: $0.id, name: $0.menuTitle, efforts: $0.efforts) }
        } else if provider == "ollama" {
            let data = try? await app.serviceClient.request("ollama_status")
            choices = (data?["models"].items ?? []).map { Option(id: $0.text, name: $0.text, efforts: []) }
        } else { choices = [] }
        guard provider == draft.provider, key == draft.account, !Task.isCancelled else { return }
        models = choices
    }
}
