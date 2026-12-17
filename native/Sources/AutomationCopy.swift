import Foundation

enum AutomationCopy {
    static var title: String { L10n.pick("Автоматизации", "Automations") }
    static func error(_ code: String) -> String {
        switch code {
        case "storage": return L10n.pick("Разблокируйте Связку ключей и проверьте хранилище. До повторного открытия проверки приостановлены.", "Unlock Keychain and check your profile storage. No checks will run until you retry.")
        case "title": return L10n.pick("Введите название до 100 символов.", "Enter a name up to 100 characters.")
        case "instruction": return L10n.pick("Введите задание до 4000 символов.", "Enter a task up to 4,000 characters.")
        case "schedule": return L10n.pick("Выберите расписание.", "Choose a schedule.")
        case "past": return L10n.pick("Укажите дату и время в будущем.", "Choose a future date and time.")
        case "time": return L10n.pick("Проверьте время.", "Choose a valid time.")
        case "days": return L10n.pick("Выберите хотя бы один день.", "Select at least one day.")
        case "zone": return L10n.pick("Укажите часовой пояс, например Europe/Kyiv.", "Choose a time zone such as Europe/Kyiv.")
        case "interval": return L10n.pick("Укажите интервал от 5 до 43 200 минут.", "Choose an interval of 5 to 43,200 minutes.")
        case "limit": return L10n.pick("Укажите от 1 до 288 обращений к модели в день.", "Choose 1 to 288 model calls per day.")
        case "capacity": return L10n.pick("В профиле может быть до 48 расписаний.", "Up to 48 schedules per profile.")
        case "folder": return L10n.pick("Проверьте исходную папку проекта. Возможно, её заменили.", "Check the original project folder. Its identity may have changed.")
        case "project": return L10n.pick("Выберите папку проекта.", "Select a project folder.")
        case "file": return L10n.pick("Выберите текстовый файл в папке проекта.", "Choose a readable text file inside the project.")
        case "output": return L10n.pick("Не удалось подтвердить запись отчёта. Проверьте папку перед повтором.", "Could not verify the report. Check the folder before retrying.")
        case "web": return L10n.pick("Введите публичный HTTPS-адрес.", "Enter a public HTTPS address.")
        case "url": return L10n.pick("Нужен публичный HTTPS-адрес без паролей, ключей и якорей.", "Use public HTTPS without passwords, keys or fragments.")
        case "repo": return L10n.pick("Введите владелец/репозиторий.", "Use owner/repository.")
        case "github": return L10n.pick("Укажите публичный репозиторий.", "Enter a public repository.")
        case "content": return L10n.pick("Источник не вернул читаемый текст.", "No readable content returned.")
        case "size": return L10n.pick("Превышен лимит объёма или времени чтения.", "Source exceeds the text or time limit.")
        case "host": return L10n.pick("Укажите публичное имя сервера.", "Choose a public server name.")
        case "mail": return L10n.pick("Проверьте адрес почты.", "Check the mailbox address.")
        case "password": return L10n.pick("Введите пароль приложения для IMAP.", "Enter an IMAP app password.")
        case "mail_access": return L10n.pick("Проверьте доступ по IMAP и пароль приложения.", "Check IMAP access and the app password.")
        case "model": return L10n.pick("Проверьте модель, подключение и усилие.", "Check the model, connection and effort.")
        case "api": return L10n.pick("Выберите подключённую модель API.", "Select a configured API model.")
        case "consent": return L10n.pick("Разрешите облачную обработку в настройках или выберите локальную модель.", "Allow cloud processing in Settings or choose a local model.")
        case "account": return L10n.pick("Аккаунт изменился или отключён. Проверьте расписание.", "Account changed or signed out. Review this schedule.")
        case "provider": return L10n.pick("Ответ модели не подтверждён. Автоповтора не будет.", "Model response not confirmed. No automatic retry.")
        case "network": return L10n.pick("Источник недоступен. Проверьте соединение.", "Source unavailable. Check the connection.")
        case "http": return L10n.pick("Сайт отклонил или перенаправил запрос.", "The site refused or redirected the request.")
        case "connection": return L10n.pick("Служба ПМ недоступна. Перезапустите ПМ и проверьте журнал.", "PM service unavailable. Reopen the app and check the journal.")
        case "stale": return L10n.pick("Расписание изменилось. Откройте его заново.", "The schedule has changed. Reopen it.")
        case "busy": return L10n.pick("Уже идёт другая проверка.", "Another check is running.")
        case "recover": return L10n.pick("ПМ закрылся во время запуска. Проверьте результат перед повтором.", "PM closed during this run. Review before repeating.")
        case "stop": return L10n.pick("Остановлено по запросу. Проверьте результат перед повтором.", "Stopped by request. Review before repeating.")
        case "guest": return L10n.pick("Откройте обычный профиль для создания расписания.", "Open a regular profile to schedule a task.")
        case "other": return L10n.pick("Расписания уже открыты в другом экземпляре ПМ.", "Another instance of Proto-Mind owns these schedules.")
        default: return L10n.pick("Проверьте настройки автоматизации.", "Check the automation settings.")
        }
    }

    static func source(_ key: String) -> String {
        switch key {
        case "none": return L10n.pick("Без внешнего источника", "No external source")
        case "mail": return L10n.pick("Почта · IMAP", "Email · IMAP")
        case "web": return L10n.pick("Сайт, RSS или JSON", "Web page, RSS or JSON")
        case "freelancehunt": return "Freelancehunt"
        case "github": return L10n.pick("GitHub · коммиты", "GitHub · commits")
        case "file": return L10n.pick("Файл проекта", "Project file")
        default: return key
        }
    }

    static func state(_ key: String) -> String {
        switch key {
        case "checking": return L10n.pick("Проверяю источник", "Checking source")
        case "working": return L10n.pick("В работе", "Running")
        case "failed": return L10n.pick("Ошибка проверки", "Check failed")
        case "unknown": return L10n.pick("Нужна проверка", "Needs review")
        case "stopped": return L10n.pick("Остановлено", "Stopped")
        case "success": return L10n.pick("Готово", "Ready")
        case "same": return L10n.pick("Без изменений", "No changes")
        case "budget": return L10n.pick("Лимит на день", "Daily cap reached")
        case "missed": return L10n.pick("Пропущено", "Missed")
        case "quiet": return L10n.pick("Нет совпадений", "No matches")
        default: return key
        }
    }

    struct Template: Identifiable {
        let id: String
        let symbol: String
        let title: String
        let instruction: String
        let rule: JSONValue
    }
    static var templates: [Template] {
        [
            Template(id: "mail", symbol: "envelope", title: L10n.pick("Важные письма", "Important mail"),
                     instruction: L10n.pick("Выдели новые письма, которые требуют моего внимания. Укажи отправителя, тему и возможную срочность. Учитывай только заголовки.", "Flag new mail that needs my attention. Give the sender, subject and likely urgency. Use headers only."),
                     rule: .object(["kind": .string("interval"), "minutes": .number(30)])),
            Template(id: "freelancehunt", symbol: "briefcase", title: L10n.pick("Новые заказы", "New projects"),
                     instruction: L10n.pick("Отбери новые заказы на разработку на Freelancehunt. Дай ссылки, бюджет и причину выбора. Пропускай повторы.", "Find suitable development projects on Freelancehunt. Include links, budgets and why each fits. Skip duplicates."),
                     rule: .object(["kind": .string("interval"), "minutes": .number(120)])),
            Template(id: "web", symbol: "newspaper", title: L10n.pick("Утренний дайджест", "Morning digest"),
                     instruction: L10n.pick("Выбери три главные новости, коротко перескажи и дай ссылки.", "Summarize the top three new stories with source links."),
                     rule: .object(["kind": .string("daily"), "at": .string("09:00")])),
            Template(id: "github", symbol: "point.3.connected.trianglepath.dotted", title: L10n.pick("Неделя в коде", "Week in code"),
                     instruction: L10n.pick("Расскажи о последних изменениях, исправлениях и рисках проекта.", "Summarize the latest commits, fixes and risks for this project."),
                     rule: .object(["kind": .string("weekly"), "at": .string("17:00"), "days": .array([.number(4)])])),
            Template(id: "file", symbol: "chart.xyaxis.line", title: L10n.pick("Показатели проекта", "Project metrics"),
                     instruction: L10n.pick("Сравни свежие показатели с прошлой сводкой и выдели существенные изменения.", "Compare the updated figures with the previous summary and highlight significant changes."),
                     rule: .object(["kind": .string("daily"), "at": .string("18:00")])),
            Template(id: "none", symbol: "bell", title: L10n.pick("Напоминание", "Reminder"),
                     instruction: "",
                     rule: .object(["kind": .string("once"), "at": .string("09:00")])),
        ]
    }

    static var days: [String] { L10n.pick("Пн Вт Ср Чт Пт Сб Вс", "Mo Tu We Th Fr Sa Su").components(separatedBy: " ") }
    static func stamp(_ value: JSONValue) -> String {
        let fmt = DateFormatter()
        fmt.locale = L10n.locale
        fmt.dateFormat = "d MMM, HH:mm"
        return fmt.string(from: Date(timeIntervalSince1970: Double(value.integer)))
    }
    static func caption(_ rule: JSONValue) -> String {
        let zone = ["local", ""].contains(rule["zone"].text) ? "" : " · " + rule["zone"].text
        let at = "  " + rule["at"].text + zone
        switch rule["kind"].text {
        case "weekly": return rule["days"].items.map { days[max(0, min(6, $0.integer))] }.joined(separator: " ") + at
        case "daily": return L10n.pick("Ежедневно", "Daily") + at
        case "once": return rule["date"].text + at
        default:
            let n = rule["minutes"].integer
            return L10n.pick("Интервал ", "Every ") + (n % 60 == 0 ? "\(n / 60)" + L10n.pick(" ч", " h") : "\(n)" + L10n.pick(" мин", " min"))
        }
    }
    static func selection(_ chat: Conversation?) -> [String: JSONValue] {
        let provider = chat?.provider ?? ""
        let supported = ["codex", "claude", "ollama", "api"].contains(provider)
        return ["provider": .string(supported ? provider : "none"), "model": .string(supported ? chat?.model ?? "" : ""),
                "effort": .string(chat?.reasoningEffort ?? ""),
                "connection": .string(chat?.apiConnectionID?.uuidString.lowercased() ?? ""),
                "account": .string(chat?.codexAccountID?.uuidString.lowercased() ?? ""),
                "project": .string(chat?.workspacePath ?? "")]
    }
}
