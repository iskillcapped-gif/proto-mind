"""Labels and example schedules. None of these templates is enabled by default."""
from datetime import datetime

from windows.language import t, effort_name
from windows.providers import choices


def failure(code):
    labels = {
        "storage": ("Protected storage is unavailable. Reopen the original Windows profile.",
                    "Хранилище недоступно. Откройте исходный профиль Windows."),
        "invalid": ("Check the automation settings.", "Проверьте настройки автоматизации."),
        "title": ("Enter a name up to 100 characters.", "Введите название до 100 символов."),
        "instruction": ("Enter a task up to 4,000 characters.", "Введите задание до 4000 символов."),
        "schedule": ("Choose a schedule.", "Выберите расписание."),
        "past": ("Choose a future date and time.", "Укажите дату и время в будущем."),
        "time": ("Choose a valid time.", "Проверьте время."),
        "days": ("Select at least one day.", "Выберите хотя бы один день."),
        "zone": ("Choose a time zone such as Europe/Kyiv.", "Укажите часовой пояс, например Europe/Kyiv."),
        "interval": ("Choose an interval of 5 to 43,200 minutes.", "Укажите интервал от 5 до 43 200 минут."),
        "limit": ("Choose 1 to 288 model calls per day.", "Укажите от 1 до 288 обращений к модели в день."),
        "capacity": ("Up to 48 schedules per profile.", "В профиле может быть до 48 расписаний."),
        "folder": ("Check the original project folder. Its identity may have changed.",
                   "Проверьте исходную папку проекта. Возможно, её заменили."),
        "project": ("Select a project folder.", "Выберите папку проекта."),
        "file": ("Choose a readable text file inside the project.", "Выберите текстовый файл в папке проекта."),
        "output": ("Could not verify the report. Check the folder before retrying.",
                   "Не удалось подтвердить запись отчёта. Проверьте папку перед повтором."),
        "web": ("Enter a public HTTPS address.", "Введите публичный HTTPS-адрес."),
        "url": ("Use public HTTPS without passwords, keys or fragments.", "Нужен публичный HTTPS-адрес без паролей, ключей и якорей."),
        "repo": ("Use owner/repository.", "Введите владелец/репозиторий."),
        "github": ("Enter a public repository.", "Укажите публичный репозиторий."),
        "content": ("No readable content returned.", "Источник не вернул читаемый текст."),
        "size": ("Source exceeds the text or time limit.", "Превышен лимит объёма или времени чтения."),
        "host": ("Choose a public server name.", "Укажите публичное имя сервера."),
        "mail": ("Check the mailbox address.", "Проверьте адрес почты."),
        "password": ("Enter an IMAP app password.", "Введите пароль приложения для IMAP."),
        "mail_access": ("Check IMAP access and the app password.", "Проверьте доступ по IMAP и пароль приложения."),
        "model": ("Check the model, connection and effort.", "Проверьте модель, подключение и усилие."),
        "api": ("Select a configured API model.", "Выберите подключённую модель API."),
        "consent": ("Allow cloud processing in Settings or choose a local model.", "Разрешите облачную обработку в настройках или выберите локальную модель."),
        "account": ("Account changed or signed out. Review this schedule.", "Аккаунт изменился или отключён. Проверьте расписание."),
        "provider": ("Model response not confirmed. No automatic retry.", "Ответ модели не подтверждён. Автоповтора не будет."),
        "network": ("Source unavailable. Check the connection.", "Источник недоступен. Проверьте соединение."),
        "http": ("The site refused or redirected the request.", "Сайт отклонил или перенаправил запрос."),
        "connection": ("PM service unavailable. Reopen the app and check the journal.", "Служба ПМ недоступна. Перезапустите ПМ и проверьте журнал."),
        "stale": ("The schedule has changed. Reopen it.", "Расписание изменилось. Откройте его заново."),
        "busy": ("Another check is running.", "Уже идёт другая проверка."),
        "recover": ("PM closed during this run. Review before repeating.", "ПМ закрылся во время запуска. Проверьте результат перед повтором."),
        "stop": ("Stopped by request. Review before repeating.", "Остановлено по запросу. Проверьте результат перед повтором."),
    }
    return t(*labels.get(code, labels["invalid"]))


def sources():
    return {"none": t("No external source", "Без внешнего источника"),
            "mail": t("Email · IMAP", "Почта · IMAP"),
            "web": t("Web page, RSS or JSON", "Сайт, RSS или JSON"),
            "freelancehunt": "Freelancehunt", "github": t("GitHub · commits", "GitHub · коммиты"),
            "file": t("Project file", "Файл проекта")}


def state_label(state):
    return {
        "checking": t("Checking source", "Проверяю источник"),
        "working": t("Running", "В работе"),
        "failed": t("Check failed", "Ошибка проверки"),
        "unknown": t("Needs review", "Нужна проверка"),
        "stopped": t("Stopped", "Остановлено"),
        "success": t("Ready", "Готово"),
        "same": t("No changes", "Без изменений"),
        "budget": t("Daily cap reached", "Лимит на день"),
        "missed": t("Missed", "Пропущено"),
        "quiet": t("No matches", "Нет совпадений"),
    }.get(state, state)


def model_label(store, spec):
    if spec.get("provider", "none") == "none":
        return t("Without AI", "Без модели")
    key = (spec["provider"], spec.get("account", ""), spec.get("connection", ""))
    label = next((name for name, source in choices(store, active=key[1]) if source == key), key[0])
    parts = [label, spec.get("model") or t("Default", "По умолчанию")]
    if spec.get("effort"):
        parts.append(effort_name(spec["effort"]))
    return "  ·  ".join(parts)


def stamp(stamp):
    return datetime.fromtimestamp(stamp).strftime("%d.%m  %H:%M")


def weekdays():
    return t("Mo Tu We Th Fr Sa Su", "Пн Вт Ср Чт Пт Сб Вс").split()


def caption(s):
    kind, at = s["kind"], s.get("at", "")
    zone = "" if s["zone"] == "local" else " · " + s["zone"]
    if kind == "interval":
        n = s["minutes"]
        return (t("Every ", "Интервал ") + (str(n // 60) + t(" h", " ч") if n % 60 == 0 else str(n) + t(" min", " мин")))
    if kind == "daily":
        return t("Daily", "Ежедневно") + "  " + at + zone
    if kind == "weekly":
        return " ".join(weekdays()[d] for d in s["days"]) + "  " + at + zone
    return s["date"] + "  " + at + zone


def templates():
    return [
        ("mail", "mail", t("Important mail", "Важные письма"),
         t("Flag new mail that needs my attention. Give the sender, subject and likely urgency. Use headers only.",
           "Выдели новые письма, которые требуют моего внимания. Укажи отправителя, тему и возможную срочность. Учитывай только заголовки."),
         dict(kind="interval", minutes=30)),
        ("handoff", "freelancehunt", t("New projects", "Новые заказы"),
         t("Find suitable development projects on Freelancehunt. Include links, budgets and why each fits. Skip duplicates.",
           "Отбери новые заказы на разработку на Freelancehunt. Дай ссылки, бюджет и причину выбора. Пропускай повторы."),
         dict(kind="interval", minutes=120)),
        ("browser", "web", t("Morning digest", "Утренний дайджест"),
         t("Summarize the top three new stories with source links.", "Выбери три главные новости, коротко перескажи и дай ссылки."),
         dict(kind="daily", at="09:00")),
        ("github", "github", t("Week in code", "Неделя в коде"),
         t("Summarize the latest commits, fixes and risks for this project.", "Расскажи о последних изменениях, исправлениях и рисках проекта."),
         dict(kind="weekly", at="17:00", days=[4])),
        ("file", "file", t("Project metrics", "Показатели проекта"),
         t("Compare the updated figures with the previous summary and highlight significant changes.",
           "Сравни свежие показатели с прошлой сводкой и выдели существенные изменения."),
         dict(kind="daily", at="18:00")),
        ("clock", "none", t("Reminder", "Напоминание"), "", dict(kind="once", at="09:00")),
    ]
