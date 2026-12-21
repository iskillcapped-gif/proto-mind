import SwiftUI

struct PendingAgentAccess: Identifiable {
    let id = UUID()
    let conversationID: UUID
    let workspace: String?
    var provider: String = "codex"
}

struct AgentAccessGrant {
    let token: String
    let workspace: String?
    var bridgeGeneration: UUID? = nil
}

struct AgentAccessSheet: View {
    @ObservedObject var model: AppModel
    let request: PendingAgentAccess
    @State private var acknowledged = false
    private var computerUse: Bool { request.provider == "codex" && model.computerUseAvailable }

    var body: some View {
        let claude = request.provider == "claude"
        let screen = computerUse || claude
        let service = claude ? "Anthropic" : "OpenAI"
        VStack(alignment: .leading, spacing: 17) {
            PanelHeading(title: L10n.pick("Полный доступ к Mac", "Full Mac access"),
                         symbol: "exclamationmark.shield", subtitle: claude ? "Claude Code" : "ChatGPT · Codex", color: .orange)
            VStack(alignment: .leading, spacing: 13) {
                info("folder", L10n.pick("Файлы, команды и интернет", "Files, commands and internet"),
                     L10n.pick("Модель сможет читать и изменять файлы на Mac, запускать команды и выходить в сеть с вашими правами. Отдельных подтверждений для каждого действия не будет.",
                               "The model can read and edit files on your Mac, run commands and use the internet with your user permissions. There is no confirmation for each action."))
                if screen {
                    info("display", L10n.pick("Экран, мышь и клавиатура", "Screen, mouse and keyboard"),
                         claude
                         ? L10n.pick("Если macOS разрешает запись экрана и универсальный доступ, Claude может видеть экран и управлять приложениями. На это время окна PM скрываются.",
                                     "If macOS allows screen recording and Accessibility, Claude can see the screen and control apps. PM hides its windows while Claude works in other apps.")
                         : L10n.pick("OpenAI Computer Use может видеть содержимое приложений, нажимать кнопки, вводить текст и прокручивать страницы.",
                                     "OpenAI Computer Use can see app contents, click buttons, type text and scroll."))
                }
                info("lock.shield", L10n.pick("Какие данные передаются", "What may be shared"),
                     screen
                     ? L10n.pick("Запросы, файлы, страницы, снимки экрана и результаты команд могут обрабатываться \(service). На экране могут оказаться личные данные.",
                                 "\(service) may process requests, files, web pages, screenshots and command results. Your screen can contain private data.")
                     : L10n.pick("Запросы, файлы, страницы и результаты команд могут обрабатываться OpenAI. Управление экраном сейчас недоступно.",
                                 "OpenAI may process requests, files, web pages and command results. Screen control is currently unavailable."))
            }.panelCard()
            VStack(alignment: .leading, spacing: 6) {
                Text(request.workspace.map { L10n.format("Начальная папка: \($0)") }
                     ?? L10n.text("Без проекта · команды начнут работу в домашней папке."))
                    .fontWeight(.medium).textSelection(.enabled)
                Text(L10n.pick("Доступ распространяется и за пределы этой папки. Системными разрешениями управляет macOS.",
                               "Access extends beyond this folder. macOS controls system permissions."))
                if computerUse {
                    Text(L10n.pick("Снимки экрана, координаты, структура интерфейса и ввод с клавиатуры не сохраняются в журнале PM.",
                                   "PM’s activity log excludes screenshots, coordinates, UI structure and keyboard input."))
                }
                Text(L10n.pick("Этот чат сохранит доступ после перезапуска. Смена папки или сервиса отключит его. Остановить работу можно кнопкой «Стоп» или Esc. Уже сделанные изменения останутся, отдельные процессы могут продолжить работу.",
                               "Access stays on for this chat after restart. Changing the folder or provider turns it off. Use Stop or Esc to interrupt the task. Existing changes remain and detached processes may keep running."))
            }.font(.system(size: 12.5)).lineSpacing(2).foregroundStyle(.secondary)
            Toggle(L10n.text("Понимаю область доступа и разрешаю инструменты"), isOn: $acknowledged)
                .toggleStyle(.checkbox).tint(PanelDesign.tint)
            PanelWrap(spacing: 10, trailing: true) {
                Button(L10n.text("Оставить обычный чат")) { model.pendingAgentAccess = nil }.keyboardShortcut(.cancelAction)
                    .buttonStyle(PanelActionStyle())
                Button(L10n.text("Включить полный доступ")) { Task { await model.confirmAgentAccess() } }
                    .buttonStyle(PanelActionStyle(prominent: true)).disabled(!acknowledged || model.operationBusy || model.isRunning(request.conversationID))
            }
        }.padding(24).workspacePageSize(width: 616)
    }

    private func info(_ icon: String, _ title: String, _ text: String) -> some View {
        HStack(alignment: .top, spacing: 11) {
            Image(systemName: icon).frame(width: 20).foregroundStyle(.secondary)
            VStack(alignment: .leading, spacing: 3) {
                Text(title).font(.system(size: 13, weight: .semibold))
                Text(text).font(.system(size: 13)).lineSpacing(2).foregroundStyle(NativeTheme.responseText)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }
}

struct AgentActivityView: View {
    let items: [JSONValue]
    var receipt: JSONValue = .null

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Label(L10n.text("Действия модели"), systemImage: "terminal").font(.callout.weight(.semibold))
                Spacer()
                Text(statusLabel).font(.caption).foregroundStyle(receipt["status"].text == "completed" ? Color.secondary : .orange)
            }
            Text(L10n.text("Полный доступ · наблюдаемые действия, не внутренние рассуждения и не автоматическая проверка результата"))
                .font(.caption2).foregroundStyle(.secondary)
            if !receipt["contract_hash"].text.isEmpty {
                DisclosureGroup(L10n.format("Контракт запуска · \(receipt["contract_hash"].text.prefix(12))")) {
                    VStack(alignment: .leading, spacing: 5) {
                        Text(L10n.text("Провайдер: подписочный Codex · режим: полный доступ"))
                        if ["proto_mind.native_agent_contract.v2", "proto_mind.native_agent_contract.v3"].contains(receipt["contract"]["schema"].text) {
                            Text(L10n.text("Без ограничения длительности и количества действий · остановка кнопкой Стоп"))
                            Text(L10n.format("В локальном журнале — последние \(receipt["contract"]["limits"]["max_retained_items"].integer) действий"))
                        } else {
                            Text(L10n.format("Лимит этого старого запуска: \(receipt["contract"]["limits"]["max_seconds"].integer) с · \(receipt["contract"]["limits"]["max_observed_items"].integer) действий"))
                        }
                        Text(L10n.pick("Автоповтор действий выключен. Завершение ответа не является проверкой результата.", "Actions are not retried automatically. A completed response is not verified task success."))
                        if receipt["contract"]["schema"].text == "proto_mind.native_agent_contract.v3" {
                            Text(L10n.pick("Инструменты ПМ · задачи, вопросы, браузер, документы, память проекта и подключённые сервисы.", "PM tools · tasks, questions, browser, documents, project memory and connected services."))
                            let media = receipt["contract"]["tools"]["workspace"]["media"].items.map { AgentToolRow.workspaceTitle($0.text) }
                            if !media.isEmpty { Text("Show Me · " + media.joined(separator: " · ")) }
                        }
                        if receipt["runtime_inventory"]["verified"].flag {
                            let total = receipt["runtime_inventory"]["computer_use_tools"].items.count
                            Text(L10n.pick("Проверено инструментов управления Mac · \(total)", "Verified Mac control tools · \(total)"))
                        }
                    }.font(.caption2).foregroundStyle(.secondary).textSelection(.enabled)
                }
            }
            ForEach(Array(items.enumerated()), id: \.offset) { _, item in
                AgentToolRow(item: item)
            }
            if !receipt.isNull {
                if receipt["items_truncated"].flag {
                    Text(receipt["file_changes_complete"].flag ? L10n.text("Сохранены последние действия и все правки файлов.")
                         : L10n.text("Сохранена последняя часть действий. Счётчики относятся к этому фрагменту."))
                        .font(.caption2).foregroundStyle(.secondary)
                }
                Text(L10n.format("Run \(receipt["run_id"].text.prefix(8)) · команд: \(receipt["command_count"].integer) · поисков: \(receipt["web_search_count"].integer) · экранных действий: \(receipt["computer_use_count"].integer) · \(receipt["finished_at"].text)"))
                    .font(.caption2).foregroundStyle(.secondary).textSelection(.enabled)
                ForEach(Array(receipt["warnings"].items.enumerated()), id: \.offset) { _, warning in
                    Text(warning.text).font(.caption2).foregroundStyle(.secondary).textSelection(.enabled)
                }
            }
        }.padding(14).background(Color.orange.opacity(0.045), in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.orange.opacity(0.15)))
    }

    private var statusLabel: String {
        switch receipt["status"].text {
        case "completed": return L10n.text("Ход завершён")
        case "failed": return L10n.text("Ошибка · проверьте результат")
        case "interrupted": return L10n.text("Остановлен")
        default: return L10n.text("В работе")
        }
    }

}

struct AgentToolRow: View {
    let item: JSONValue

    var body: some View {
        DisclosureGroup {
            ScrollView {
            VStack(alignment: .leading, spacing: 8) {
                if !item["cwd"].text.isEmpty { Text(L10n.format("Папка: \(item["cwd"].text)")) }
                if !item["exit_code"].isNull { Text(L10n.format("Код завершения: \(item["exit_code"].integer)")) }
                if !item["app"].text.isEmpty { Text(L10n.format("Приложение: \(item["app"].text)")) }
                if item["kind"].text == "dynamicToolCall" {
                    Text(item["tool"].text)
                    if item["note"].text == "Workspace operation; arguments and returned private content omitted." {
                        Text(L10n.pick("Параметры и содержимое ответа скрыты.", "Parameters and response content are hidden."))
                    } else if !item["note"].text.isEmpty { Text(item["note"].text) }
                } else if !item["note"].text.isEmpty { Text(item["note"].text) }
                if !item["failure_message"].text.isEmpty {
                    Text(item["failure_message"].text).foregroundStyle(.orange)
                }
                if !item["recovery"].text.isEmpty { Text(item["recovery"].text) }
                // A command's description is already its title.
                ForEach(["command", "query", "url", "output_preview", "diff_preview", "text", "path"].filter { item["kind"].text != "commandExecution" || $0 != "text" }, id: \.self) { key in
                    if !item[key].text.isEmpty { Text(item[key].text).fixedSize(horizontal: false, vertical: true) }
                }
                ForEach(Array(item["paths"].items.enumerated()), id: \.offset) { _, path in Text(path.text) }
            }.font(NativeTheme.codeFont).textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading).padding(12)
            }.frame(maxHeight: 230)
                .background(NativeTheme.composer, in: RoundedRectangle(cornerRadius: 9))
        } label: {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Image(systemName: Self.icon(item))
                Text(Self.title(item)).lineLimit(1).truncationMode(.middle)
                Spacer(minLength: 4)
                Text(status).font(.system(size: 11)).foregroundStyle(item["status"].text == "failed" ? Color.orange : .secondary)
            }.font(.system(size: 13)).foregroundStyle(.secondary)
        }
    }

    static func workspaceTitle(_ tool: String) -> String {
        let key = tool.replacingOccurrences(of: "mcp__pm__", with: "").replacingOccurrences(of: "pm_", with: "")
        switch key {
        case "overview": return L10n.pick("Обзор задач и окон", "Tasks and windows")
        case "model_routes": return L10n.pick("Подключённые модели", "Connected models")
        case "create_thread": return L10n.pick("Новый чат", "New chat")
        case "manage_task": return L10n.pick("Управление задачей", "Manage task")
        case "show_section": return L10n.pick("Открытие раздела ПМ", "Open PM section")
        case "side_window": return L10n.pick("Боковое окно", "Side window")
        case "place_thread": return L10n.pick("Чат в выбранном окне", "Show chat in window")
        case "list_automations": return L10n.pick("Список автоматизаций", "Automations")
        case "automation": return L10n.pick("Управление расписанием", "Manage schedule")
        case "run_report": return L10n.pick("Отчёт автоматизации", "Automation report")
        case "open_messenger": return L10n.pick("Открытие мессенджера", "Open messenger")
        case "messenger_chats": return L10n.pick("Поиск переписки", "Find chat")
        case "messenger_read": return L10n.pick("Проверка переписки", "Check conversation")
        case "messenger_send": return L10n.pick("Попытка отправки сообщения", "Send attempt")
        case "list_projects": return L10n.pick("Список проектов", "Project list")
        case "list_tasks": return L10n.pick("Список задач", "Task list")
        case "task_status": return L10n.pick("Состояние задачи", "Task status")
        case "open_task": return L10n.pick("Открытие чата", "Open chat")
        case "create_task": return L10n.pick("Новая задача", "Create task")
        case "create_isolated_task": return L10n.pick("Задача в отдельной копии", "Task in a separate checkout")
        case "send_task_message": return L10n.pick("Сообщение в другой чат", "Message another chat")
        case "wait_task": return L10n.pick("Ожидание ответа", "Wait for a reply")
        case "offer_continuation": return L10n.pick("Предложение продолжить", "Offer to continue")
        case "open_file": return L10n.pick("Открытие файла", "Open file")
        case "memory_search": return L10n.pick("Поиск в памяти", "Search memory")
        case "ask_user": return L10n.pick("Вопрос пользователю", "Ask a question")
        case "question_result": return L10n.pick("Ответ на вопрос", "Read the answer")
        case "list_browser_pages": return L10n.pick("Вкладки браузера", "Browser tabs")
        case "browser_open": return L10n.pick("Открытие страницы", "Open page")
        case "browser_inspect": return L10n.pick("Чтение страницы", "Read page")
        case "browser_action": return L10n.pick("Действие на странице", "Interact with page")
        case "browser_navigate": return L10n.pick("Переход по ссылке", "Follow a link")
        case "browser_screenshot": return L10n.pick("Снимок страницы", "Capture page")
        case "list_connections": return L10n.pick("Подключённые сервисы", "Connected services")
        case "list_service_tools": return L10n.pick("Возможности сервиса", "Available service tools")
        case "call_service": return L10n.pick("Запрос к сервису", "Service request")
        case "document_environment": return L10n.pick("Проверка работы с документами", "Check document support")
        case "document_read": return L10n.pick("Чтение документа", "Read document")
        case "document_create": return L10n.pick("Создание документа", "Create document")
        case "read_pdf_page": return L10n.pick("Чтение страницы PDF", "Read PDF page")
        case "clip_frame": return L10n.pick("Просмотр кадра", "Inspect video frame")
        case "record_replay": return L10n.pick("Запись тестового окна", "Record test window")
        case "screen_capture": return L10n.pick("Снимок экрана", "Capture screen")
        case "screen_zoom": return L10n.pick("Увеличение области экрана", "Zoom in on screen")
        case "computer_action", "computer_batch": return L10n.pick("Управление Mac", "Mac control")
        default: return key.replacingOccurrences(of: "_", with: " ")
        }
    }

    static func icon(_ item: JSONValue) -> String {
        switch item["kind"].text {
        case "commandExecution": return "terminal"
        case "fileChange": return "pencil"
        case "fileRead": return "doc.text"
        case "search": return "magnifyingglass"
        case "webSearch": return "globe"
        case "computerUse": return "display.and.arrow.down"
        case "dynamicToolCall": return "cube"
        case "agentTool": return "wrench.and.screwdriver"
        case "imageView": return "photo"
        default: return "list.bullet"
        }
    }

    static func title(_ item: JSONValue) -> String {
        let name = { (path: String) in URL(fileURLWithPath: path).lastPathComponent }
        switch item["kind"].text {
        case "commandExecution":
            // The model's own description reads better than a long command line.
            let command = item["command"].text.split(whereSeparator: \.isNewline).first.map(String.init) ?? ""
            return !item["text"].text.isEmpty ? item["text"].text : !command.isEmpty ? command : L10n.text("Команда в терминале")
        case "fileChange":
            let paths = item["paths"].items.map(\.text).filter { !$0.isEmpty }
            return paths.count == 1 && item["change_count"].integer <= 1 ? L10n.format("Изменение · \(name(paths[0]))")
                : L10n.format("Изменения файлов: \(item["change_count"].integer)")
        case "fileRead": return L10n.format("Чтение · \(name(item["path"].text))")
        case "search": return L10n.format("Поиск · \(item["query"].text)")
        case "agentTool": return item["text"].text.isEmpty ? item["tool"].text : "\(item["tool"].text) · \(item["text"].text)"
        case "imageView": return L10n.text("Просмотр изображения")
        case "dynamicToolCall":
            let tool = item["tool"].text
            // Earlier Claude turns recorded built-in tools (Bash, Read…) as PM tools.
            guard tool.hasPrefix("pm_") || tool.hasPrefix("mcp__pm__") else { return tool }
            return "PM · " + workspaceTitle(tool)
        case "webSearch": return item["query"].text.isEmpty ? (item["url"].text.isEmpty ? L10n.text("Поиск в интернете") : item["url"].text) : item["query"].text
        case "computerUse":
            let names = ["get_app_state": L10n.text("Состояние экрана"), "list_apps": L10n.text("Список приложений"), "click": L10n.text("Нажатие"),
                         "set_value": L10n.text("Ввод значения"), "type_text": L10n.text("Ввод текста"), "press_key": L10n.text("Клавиатура"),
                         "scroll": L10n.text("Прокрутка"), "drag": L10n.text("Перетаскивание"), "select_text": L10n.text("Выбор текста"),
                         "perform_secondary_action": L10n.text("Дополнительное действие"), "move": L10n.text("Перемещение курсора"),
                         "zoom": L10n.text("Приближение экрана"), "wait": L10n.text("Пауза"), "cursor": L10n.text("Позиция курсора"),
                         "batch": L10n.text("Серия действий")]
            let action = names[item["tool"].text] ?? "Computer Use"
            return item["app"].text.isEmpty ? action : "\(action) · \(item["app"].text)"
        default: return L10n.text("План работы")
        }
    }

    private var status: String {
        let duration = item["duration_ms"].isNull ? "" : " · " + WorkLogPresentation.duration(item["duration_ms"].integer)
        switch item["status"].text {
        case "completed": return L10n.text("Завершено") + duration
        case "failed": return L10n.text("Ошибка") + duration
        case "declined": return L10n.text("Отклонено")
        case "unknown": return L10n.text("Исход неизвестен")
        default: return L10n.text("Выполняется")
        }
    }
}
