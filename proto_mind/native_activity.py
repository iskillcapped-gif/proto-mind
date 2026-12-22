"""Short UI captions for observed actions. Never run or reproduce a command.

Only trusted phrases, fixed program names and a conservative source basename
can reach a caption. Tool bodies remain in their existing bounded receipts.
"""
from __future__ import annotations

import re
import shlex

# Per-turn style hint. Stable provider thread instructions and identities stay intact.
PROGRESS_GUIDANCE = (
    "For multi-step tasks, give specific public updates in the user's language unless asked to skip them. "
    "Name the concrete target and purpose, then share findings and the next check at meaningful milestones. "
    "Avoid repetitive tool narration, secrets and private reasoning.\n"
)


def question_guidance(channel) -> str:
    """Per-request UI hint only when the turn actually has the question tools.

    Keep session instruction hashes stable so existing conversations continue.
    """
    catalog = getattr(channel, "catalog", None)
    if not isinstance(catalog, dict) or not {"pm_ask_user", "pm_question_result"}.issubset(catalog):
        return ""
    return (
        "If you need the user's decision during work, use pm_ask_user instead of listing choices in prose. "
        "Ask one concise question in their language and offer 2-4 distinct, self-contained replies "
        "(under 200 characters each), or [] for free text. The user can always write their own reply. "
        "Continue independent work, then read pm_question_result with that question_id before relying "
        "on the answer. Pending is not consent. Never treat a proposed option as the user's reply.\n"
    )

# (present, neutral) in Russian and English. Neutral never implies success.
_OPERATIONS = {
    "read": ("Читаю файл", "Чтение файла", "Reading a file", "File inspection"),
    "edit": ("Редактирую файл", "Правка файла", "Editing a file", "File edit"),
    "search": ("Ищу по проекту", "Поиск по проекту", "Searching the project", "Project search"),
    "files": ("Смотрю структуру папок", "Структура папок", "Exploring folders", "Folder listing"),
    "status": ("Проверяю состояние Git", "Состояние Git", "Checking Git status", "Git status"),
    "diff": ("Сравниваю изменения в Git", "Сравнение изменений в Git", "Reviewing the Git diff", "Git diff"),
    "log": ("Изучаю историю Git", "История Git", "Reading Git history", "Git history"),
    "test": ("Запускаю тесты", "Запуск тестов", "Running tests", "Test run"),
    "build": ("Собираю проект", "Сборка проекта", "Building the project", "Project build"),
    "check": ("Проверяю код", "Проверка кода", "Checking the code", "Code check"),
    "web": ("Ищу источники в интернете", "Поиск источников", "Searching the web", "Web search"),
    "page": ("Открываю страницу", "Открытие страницы", "Opening a page", "Page visit"),
    "find": ("Ищу на странице", "Поиск на странице", "Searching the page", "Page search"),
    "apps": ("Проверяю открытые приложения", "Список приложений", "Checking open apps", "Open apps"),
    "screen": ("Изучаю окно приложения", "Просмотр окна", "Inspecting an app window", "Window inspection"),
    "click": ("Нажимаю на экране", "Нажатие на экране", "Clicking on screen", "Screen click"),
    "scroll": ("Прокручиваю окно", "Прокрутка окна", "Scrolling the window", "Window scroll"),
    "type": ("Ввожу текст", "Ввод текста", "Typing text", "Text input"),
    "keys": ("Нажимаю клавиши", "Нажатие клавиш", "Using the keyboard", "Keyboard action"),
    "drag": ("Перетаскиваю элемент", "Перетаскивание", "Dragging an item", "Drag action"),
    "image": ("Рассматриваю изображение", "Просмотр изображения", "Inspecting an image", "Image inspection"),
    "pm_overview": ("Проверяю задачи и окна", "Обзор задач и окон", "Checking tasks and windows", "Task overview"),
    "pm_ask_user": ("Задаю вопрос", "Вопрос по задаче", "Asking a question", "Task question"),
    "pm_question_result": ("Жду ответа", "Проверка ответа", "Waiting for a reply", "Reply check"),
    "pm_open_messenger": ("Открываю мессенджер", "Открытие мессенджера", "Opening the messenger", "Messenger tab"),
    "pm_messenger_chats": ("Ищу чат", "Поиск чата", "Finding a chat", "Chat lookup"),
    "pm_messenger_read": ("Проверяю переписку", "Проверка переписки", "Checking a conversation", "Chat check"),
    "pm_messenger_send": ("Отправляю сообщение", "Попытка отправки сообщения", "Sending a message", "Send attempt"),
}

_FILES = {
    "read": ("Читаю", "Чтение", "Reading", "File inspection"),
    "edit": ("Редактирую", "Правка", "Editing", "File edit"),
    "search": ("Ищу в", "Поиск в", "Searching", "Search in"),
    "diff": ("Сравниваю изменения в", "Изменения в", "Reviewing changes in", "Changes in"),
}

_SOURCE = re.compile(r"[a-zA-Z_][\w.-]{0,49}\.(?:swift|py|ts|tsx|js|jsx|mjs|css|html|go|rs|java|cs|cpp|c|h|md|sh|kt|rb|sql)", re.ASCII | re.I)
_PRIVATE = re.compile(r"key|passw|secret|token|credent|private|auth|session|^sk[-_]|[0-9a-f]{12}", re.I)


def _source(path: object) -> str:
    if not isinstance(path, str) or "://" in path:
        return ""
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    return name if _SOURCE.fullmatch(name) and not _PRIVATE.search(name) else ""


def _classified(actions: object) -> tuple[str, str]:
    """Codex supplies structured commandActions. Its query/command stay private."""
    if not isinstance(actions, list):
        return "", ""
    first = ("", "")
    for action in actions[:16]:
        if not isinstance(action, dict):
            continue
        kind = action.get("type")
        if kind not in ("read", "search", "listFiles"):
            continue
        operation = "files" if kind == "listFiles" else kind
        name = _source(action.get("path"))
        if operation == "read" and not name:
            name = _source(action.get("name"))
        if name and operation != "files":
            return operation, name
        if not first[0]:
            first = (operation, "")
    return first


def _command(command: str) -> tuple[str, str]:
    """Best effort on one simple operation, with shell wrappers stripped."""
    if not isinstance(command, str) or len(command) > 1600:
        return "", ""
    for _ in range(3):
        lexer = shlex.shlex(command.strip(), posix=True, punctuation_chars=";&|<>")
        lexer.whitespace_split = True
        try:
            args = list(lexer)
        except ValueError:
            return "", ""
        if args and args[0] in ("env", "/usr/bin/env"):
            args.pop(0)
        while args and re.fullmatch(r"[A-Za-z_]\w*=.*", args[0]):
            args.pop(0)
        if not args:
            return "", ""
        name = args.pop(0).rsplit("/", 1)[-1]
        if name in ("bash", "zsh", "sh", "fish") and len(args) >= 2 and args[0] in ("-c", "-lc", "-ic"):
            command = args[1]
            continue
        if name in ("cd", "set", "pwd"):
            offset = next((i for i, arg in enumerate(args) if arg in ("&&", ";")), None)
            if offset is not None:
                command = shlex.join(args[offset + 1:])
                continue
        break
    else:
        return "", ""
    args = args[:next((i for i, arg in enumerate(args) if arg and set(arg) <= set(";&|<>")), len(args))]
    first = args[0] if args else ""
    target = _source(args[-1]) if args else ""
    if name == "git":
        if args[:1] == ["-C"]:
            args = args[2:]
        operation = next((v for v in args if not v.startswith("-")), "")
        if operation in ("status", "diff", "log"):
            return operation, target if operation == "diff" else ""
        if operation in ("show", "blame"):
            return "log", ""
    if name in ("rg", "grep", "ag"):
        if "--files" in args:
            return "files", ""
        return "search", target if len([v for v in args if not v.startswith("-")]) > 1 else ""
    if name in ("ls", "find", "fd", "tree"):
        return "files", ""
    if name in ("cat", "head", "tail", "less", "nl", "bat", "sed"):
        if name == "sed" and "-n" not in args:
            return "", ""
        return "read", target
    if name in ("sh", "bash", "zsh"):
        name = first.rsplit("/", 1)[-1]
    if name in ("pytest", "run_tests.sh", "test_native.sh", "jest", "vitest"):
        return "test", {"test_native.sh": "macOS", "run_tests.sh": "Python", "pytest": "Python"}.get(name, "")
    if re.fullmatch(r"python(?:3(?:\.\d+)?)?", name) and "-m" in args:
        module = (args[args.index("-m") + 1:] or [""])[0]
        if module in ("unittest", "pytest"):
            return "test", "Python"
        if module in ("py_compile", "compileall", "ruff", "mypy"):
            return "check", "Python"
    if name in ("swiftc", "ruff", "mypy", "tsc", "eslint"):
        return "check", {"swiftc": "Swift", "ruff": "Python", "mypy": "Python", "tsc": "TypeScript", "eslint": "ESLint"}[name]
    if name in ("build_native_app.sh", "build_native_release.sh"):
        return "build", "macOS"
    if name in ("swift", "cargo", "go", "npm", "pnpm", "yarn", "bun", "xcodebuild", "make", "dotnet"):
        action = next((value for value in args if value in {"test", "build", "check", "lint"}), "")
        if action:
            return ("check" if action == "lint" else action), name
    return "", ""


def activity_label(item: dict, actions: object = None) -> dict[str, str]:
    kind = item.get("kind")
    operation, target = "", ""
    if kind == "commandExecution":
        operation, target = _classified(actions)
        if not operation:
            operation, target = _command(item.get("command", ""))
    elif kind in ("fileRead", "search"):
        operation, target = ("read" if kind == "fileRead" else "search"), _source(item.get("path"))
    elif kind == "fileChange":
        paths = item.get("paths")
        if isinstance(paths, list) and len(paths) == 1:
            operation, target = "edit", _source(paths[0])
    elif kind == "imageView":
        operation = "image"
    elif kind == "webSearch":
        operation = "find" if item.get("action_type") == "findInPage" else "page" if item.get("url") else "web"
    elif kind == "dynamicToolCall":
        tool = str(item.get("tool", "")).removeprefix("mcp__pm__")
        if tool.startswith("pm_"):
            operation = tool
    elif kind == "computerUse":
        operation = {"list_apps": "apps", "get_app_state": "screen", "pm_screen_capture": "screen",
                     "click": "click", "type_text": "type", "set_value": "type", "press_key": "keys",
                     "scroll": "scroll", "drag": "drag", "zoom": "image"}.get(str(item.get("tool")), "")
        if item.get("app") in ("Safari", "Finder", "Xcode", "Terminal", "Google Chrome", "Firefox", "Preview"):
            target = item["app"]
    if operation not in _OPERATIONS:
        return {}
    running = item.get("status") in ("starting", "inProgress", "running")
    phrases = _OPERATIONS[operation]
    if target and operation in _FILES:
        phrases = _FILES[operation]
        suffix = " " + target
    else:
        suffix = " · " + target if target else ""
    return {"ru": phrases[0 if running else 1] + suffix, "en": phrases[2 if running else 3] + suffix}


def describe_activity(item: dict, actions: object = None) -> None:
    """Enrich the existing receipt only. WorkLog retains just its references."""
    label = activity_label(item, actions)
    if label:
        item["activity"] = label
    else:
        item.pop("activity", None)
