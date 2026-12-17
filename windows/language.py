"""Small shared vocabulary used by the desktop views and notifications."""

import locale

current = "ru" if (locale.getlocale()[0] or "").lower().startswith(("ru", "uk")) else "en"


def use(code):
    global current
    current = "ru" if code == "ru" else "en"


def t(en, ru):
    return ru if current == "ru" else en


def provider_name(key):
    return {
        "codex": "ChatGPT",
        "claude": "Claude",
        "ollama": "Ollama",
        "api": "API",
        "acp": "ACP",
        "mock": t("Demo", "Демо"),
    }.get(key, key)


def label(model):
    return model.model or provider_name(model.provider)


def effort_name(value):
    return {
        "": t("Auto", "Авто"),
        "none": t("None", "Выкл."),
        "minimal": t("Minimal", "Мин."),
        "low": t("Low", "Легко"),
        "medium": t("Medium", "Среднее"),
        "high": t("High", "Высокое"),
        "xhigh": t("Extra high", "Очень высокое"),
        "max": t("Max", "Макс."),
        "persistent": t("Persistent", "Непрерывный"),
    }.get(value, value)
