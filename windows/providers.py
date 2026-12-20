"""Per-chat provider choice and live account information. No generation for metadata."""

from __future__ import annotations

import subprocess
from collections import Counter
from dataclasses import asdict
from datetime import datetime
from uuid import uuid4

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QProgressBar,
    QWidget,
)
from shiboken6 import isValid

from proto_mind.native_api import validate_connection
from windows.design import (
    GOLD,
    MINT,
    SOFT,
    TEXT,
    Sheet,
    action,
    ask,
    box,
    button,
    clear,
    line,
    panel,
    pop,
    scroll,
    text,
    warn,
)
from windows.language import effort_name, t
from windows.storage import Model


def _label_key(label):
    return " ".join(label.split()).casefold()


def account_labels(store):
    """Number legacy duplicates in creation order, including profiles currently hidden."""
    accounts = store.get("accounts", {})
    counts = Counter(_label_key(label) for label in accounts.values())
    reserved = set(counts) | {"primary", "основной"}
    numbers = Counter()
    labels = {}
    for key, label in accounts.items():
        name = _label_key(label)
        if counts[name] > 1 or name in ("primary", "основной"):
            while True:
                numbers[name] += 1
                candidate = f"{label} ({numbers[name]})"
                if _label_key(candidate) not in reserved:
                    label = candidate
                    break
        labels[key] = label
    return labels


def choices(store, *, active=""):
    rows = [(t("ChatGPT · Primary", "ChatGPT · Основной"), ("codex", "", ""))]
    hidden = set(store.get("hidden_accounts", []))
    for key, label in account_labels(store).items():
        if key in hidden:
            if key != active:
                continue
            label += t(" · Hidden", " · Скрыт")
        rows.append(("ChatGPT · " + label, ("codex", key, "")))
    rows += [(t("Claude · Subscription", "Claude · Подписка"), ("claude", "", ""))]
    rows += [(v["name"] + " · ACP", ("acp", "", k)) for k, v in store.get("acp_connections", {}).items()]
    rows += [(v["name"] + " · API", ("api", "", k)) for k, v in store.get("api_connections", {}).items()]
    rows += [
        (t("Ollama · Local", "Ollama · Локально"), ("ollama", "", "")),
        (t("Offline demo · No AI", "Офлайн-демо · Без ИИ"), ("mock", "", "")),
    ]
    return rows


def source(model):
    return model.provider, model.account, model.connection


def source_model(combo):
    provider, account, conn = combo.currentData()
    return Model(provider, account=account, connection=conn)


def fill_sources(combo, store, model, *, active=""):
    combo.blockSignals(True)
    combo.clear()
    for title, key in choices(store, active=active):
        combo.addItem(title, key)
        if source(model) == key:
            combo.setCurrentIndex(combo.count() - 1)
    combo.blockSignals(False)


def normalized(provider, data):
    result = []
    for row in data.get("models", []):
        if isinstance(row, str):
            result.append((row, row, []))
            continue
        key = row["id"]
        title = row.get("name") or row.get("title") or key or t("Default", "По умолчанию")
        if provider == "claude" and key.endswith("[1m]"):
            title += "  ·  1M"
        if not key:
            title = t("Default", "По умолчанию") + "    " + title
        efforts = row.get("efforts") or [e["id"] for e in row.get("reasoning_efforts", [])]
        result.append((key, title, efforts))
    return result


class Picker(Sheet):
    def __init__(self, host, key, parent, *, initial=None, on_select=None):
        super().__init__(parent, t("Model and effort", "Модель и усилие"), 460, 490)
        self.host, self.key = host, key
        self.store = host.store
        self.on_select = on_select
        self.old = initial if on_select and initial else self.store.chat(key).model
        self.seq = 0
        self.origin = QComboBox()
        self.fill(initial or self.old)
        self.body.addWidget(self.origin)
        self.origin.currentIndexChanged.connect(self.load)
        self.notice = text("", 13, SOFT, wrap=True)
        self.body.addWidget(self.notice)
        self.catalog = QListWidget()
        self.catalog.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.catalog.currentRowChanged.connect(self.select)
        self.catalog.itemDoubleClicked.connect(lambda _: self.apply())
        self.body.addWidget(self.catalog, 1)
        self.effort = QComboBox()
        self.effort.setAccessibleName(t("Effort", "Усилие"))
        self.body.addWidget(self.effort)
        self.default = QCheckBox(t("Use for new chats", "Выбирать в новых чатах"))
        self.body.addWidget(self.default)
        if on_select:
            self.default.hide()
        self.body.addWidget(
            button(
                "key",
                t("Accounts and API", "Подключения и API"),
                self.configure,
                label=t("  Accounts and API…", "  Подключения и API…"),
                style="nav",
                color=MINT,
            )
        )
        self.buttons(t("Select", "Выбрать"), self.apply)
        self.load()

    def configure(self):
        settings = self.host.settings(self, "providers", chat_key=self.key)
        settings.finished.connect(lambda *_: self.reload(settings.picked_source))

    def selected_source(self):
        return source_model(self.origin)

    def fill(self, selected):
        # Closing nested settings must never silently switch to Primary.
        if selected.account != self.old.account and selected.account in self.store.get("hidden_accounts", []):
            selected = self.old
        fill_sources(self.origin, self.store, selected, active=self.old.account)
        if self.on_select:
            for index in reversed(range(self.origin.count())):
                if self.origin.itemData(index)[0] in ("mock", "acp"):
                    self.origin.removeItem(index)

    def reload(self, selected=None):
        if not isValid(self):
            return
        self.fill(selected or self.selected_source())
        self.load()

    def load(self):
        self.seq += 1
        seq = self.seq
        self.rows = []
        self.catalog.clear()
        self.acceptButton.setEnabled(False)
        self.effort.hide()
        provider, account, conn = self.origin.currentData()
        hidden = account in self.store.get("hidden_accounts", [])
        self.default.setEnabled(not hidden)
        if hidden:
            self.default.setChecked(False)
        self.notice.setText(t("Reading available models…", "Загружаю список моделей…"))

        def ready(data, error):
            if not isValid(self) or seq != self.seq:
                return
            if error or not data or provider == "claude" and not data.get("connected", False):
                self.notice.setText(
                    (error or {}).get("message")
                    or t("Connect this account in Settings.", "Подключите аккаунт в настройках.")
                )
                return
            self.rows = normalized(provider, data)
            if not self.rows:
                self.notice.setText(
                    t(
                        "No available models. Check the connection.",
                        "Нет доступных моделей. Проверьте подключение.",
                    )
                )
                return
            self.notice.setText(
                t("Test replies only. No model is called.", "Тестовые ответы без вызова модели.")
                if provider == "mock"
                else (t("Only this automation will use the selection.", "Выбор относится только к этой автоматизации.")
                      if self.on_select else t("This chat can use a different account.", "У этого чата может быть свой аккаунт."))
            )
            chosen = 0
            for i, (identifier, name, efforts) in enumerate(self.rows):
                item = QListWidgetItem(name)
                item.setToolTip(identifier or name)
                if source(self.old) == self.origin.currentData() and identifier == self.old.model:
                    chosen = i
                self.catalog.addItem(item)
            self.catalog.setCurrentRow(chosen)

        if provider == "acp":
            from windows.external_agents import model_list
            entry = self.store.get("acp_connections", {}).get(conn)
            if entry:
                ready(model_list(entry), None)
                self.notice.setText(t("External CLI · uses its own login, tools and billing.",
                                      "Внешний CLI · свои аккаунт, инструменты и тариф."))
            else:
                ready(None, None)
        elif provider == "api":
            ready({"models": self.store.get("api_connections", {})[conn]["models"]}, None)
        elif provider == "mock":
            ready({"models": [{"id": "", "name": t("Local preview", "Локальная проверка")}]}, None)
        elif provider in ("codex", "claude") and not self.store.get("consent", False):
            self.notice.setText(
                t(
                    "Enable cloud processing in Settings to load your account.",
                    "Для загрузки аккаунта включите облачную обработку в настройках.",
                )
            )
        else:
            self.host.tasks.service(
                {"codex": "models", "claude": "claude_metadata", "ollama": "ollama_status"}[provider],
                {},
                ready,
                account=account,
            )

    def select(self, i):
        self.acceptButton.setEnabled(0 <= i < len(self.rows))
        self.effort.clear()
        if i < 0 or i >= len(self.rows):
            return
        key, _title, efforts = self.rows[i]
        self.effort.setVisible(bool(efforts))
        for name in ["", *efforts]:
            self.effort.addItem(t("Effort", "Усилие") + "   ·   " + effort_name(name), name)
            if name == "persistent":
                from PySide6.QtGui import QColor

                self.effort.setItemData(self.effort.count() - 1, QColor(MINT), Qt.ForegroundRole)
            if key == self.old.model and self.old.effort == name:
                self.effort.setCurrentIndex(self.effort.count() - 1)

    def apply(self):
        if not self.on_select and (self.key in self.host.tasks.running or self.store.chat(self.key).model != self.old):
            warn(
                self, t("This chat has changed. Reopen the picker.", "Чат изменился. Откройте список заново.")
            )
            return
        i = self.catalog.currentRow()
        if i < 0:
            return
        provider, account, conn = self.origin.currentData()
        model = Model(provider, self.rows[i][0], self.effort.currentData() or "", account, conn)
        if self.on_select:
            if provider in ("mock", "acp") or account in self.store.get("hidden_accounts", []):
                warn(self, t("Choose an active connection.", "Выберите активное подключение."))
                return
            self.on_select(model)
            self.accept()
            return
        switching = source(self.old) != source(model) and self.store.chat(self.key).has_messages
        if switching and not ask(
            self,
            t("Switch connections?", "Переключить подключение?"),
            t(
                "Future messages may include earlier messages and project context. Full access switches off.",
                "Новое подключение может получить историю чата и контекст проекта. Полный доступ отключится.",
            ),
        ):
            return
        if account in self.store.get("hidden_accounts", []) and (
            account != self.old.account or self.default.isChecked()
        ):
            warn(self, t("Restore this profile in Settings first.", "Сначала верните профиль в настройках."))
            self.reload()
            return
        if model != self.old or self.store.get("detached." + self.key):
            self.store.update(self.key, model=model)
        if self.default.isChecked():
            self.store.set("default_model", asdict(model))
        self.host.chat_changed(self.key)
        self.accept()


def base_endpoint(raw, kind):
    """The shared transport appends its method path once."""
    from urllib.parse import urlsplit, urlunsplit

    url = urlsplit(raw.strip())
    path = url.path.rstrip("/")
    for suffix, method in (("/responses", "responses"), ("/chat/completions", "chat_completions")):
        if path.endswith(suffix):
            if kind != method:
                raise ValueError(t("The URL and API format differ.", "Адрес и формат API не совпадают."))
            path = path[: -len(suffix)]
            break
    return urlunsplit(url._replace(path=path))


class NewAPI(Sheet):
    def __init__(self, parent, host, changed):
        super().__init__(parent, t("Connect an API", "Подключить API"), 520, 490)
        self.host, self.changed = host, changed
        self.name = self.field(t("Name", "Название"), "OpenAI")
        self.kind = QComboBox()
        self.kind.addItem("Responses API", "responses")
        self.kind.addItem("Chat Completions", "chat_completions")
        self.body.addWidget(self.kind)
        self.endpoint = self.field(t("API base URL", "Базовый адрес API"), "https://api.openai.com/v1")
        self.models = self.field(t("Exact model IDs, comma-separated", "Точные ID моделей через запятую"))
        self.key = self.field(t("API key · Protected by Windows", "Ключ API · Защита Windows"), secret=True)
        self.tools = QCheckBox(
            t("Enable workspace tools on this connection", "Разрешить инструменты ПМ для этого подключения")
        )
        self.body.addWidget(self.tools)
        self.body.addWidget(
            text(
                t(
                    "The key goes only to this endpoint. API charges may apply. Images require vision. The globe enables Bing search and public pages with function calling.",
                    "Ключ передаётся только на этот адрес. Запросы могут быть платными. Для картинок нужна модель со зрением. Глобус включает поиск Bing и чтение сайтов через вызовы функций.",
                ),
                13,
                SOFT,
                wrap=True,
            )
        )
        self.buttons(t("Save connection", "Сохранить"), self.save)

    def save(self):
        try:
            connection = validate_connection(
                dict(
                    endpoint=base_endpoint(self.endpoint.text(), self.kind.currentData()),
                    format=self.kind.currentData(),
                    key=self.key.text().strip(),
                )
            )
            ids = list(dict.fromkeys(x.strip() for x in self.models.text().split(",") if x.strip()))
            if not self.name.text().strip() or not ids or len(ids) > 128 or max(map(len, ids)) > 160:
                raise ValueError(
                    t("Enter a connection name and model IDs.", "Заполните название и ID моделей.")
                )
            if self.tools.isChecked() and not ask(
                self,
                t("Allow workspace tools?", "Разрешить инструменты ПМ?"),
                t(
                    "The provider will be able to read project data and request actions. Only enable this for a trusted endpoint.",
                    "Провайдер сможет читать данные проекта и запрашивать действия. Используйте только доверенный адрес.",
                ),
            ):
                return
            identifier = str(uuid4())
            secret = connection.pop("key")
            if secret:
                self.host.tasks.vault.put("api." + identifier, secret)
            self.key.clear()
            rows = self.host.store.get("api_connections", {})
            rows[identifier] = dict(
                connection, name=self.name.text().strip()[:64], models=ids, tools=self.tools.isChecked()
            )
            self.host.store.set("api_connections", rows)
            self.changed()
            self.accept()
        except (OSError, ValueError) as exc:
            warn(self, exc)


def windows_of(data, provider):
    if provider == "claude":
        return data.get("windows", [])
    buckets = data.get("buckets") or []
    return next(
        (b["windows"] for b in buckets if b["id"].lower() == "codex"),
        buckets[0]["windows"] if buckets else [],
    )


def quota_title(w):
    n = w.get("window_minutes")
    return w.get("title") or {300: t("5 hours", "5 часов"), 10080: t("Week", "Неделя")}.get(
        n, f"{n} " + t("minutes", "мин") if n else t("Limit", "Лимит")
    )


def quota_hint(data, provider):
    chunks = []
    for row in windows_of(data, provider):
        value = row.get("remaining_percent")
        minutes = row.get("window_minutes")
        if value is not None and minutes in (300, 10080) and not row.get("title"):
            chunks.append((t("5h", "5 ч") if minutes == 300 else t("7d", "7 д")) + f"  {value:g}%")
    return (t("Left", "Осталось") + "   " + "   ·   ".join(chunks)) if chunks else ""


class Limits(Sheet):
    def __init__(self, parent, host, model):
        super().__init__(parent, t("Usage and limits", "Использование и лимиты"), 470, 500)
        self.host = host
        self.combo = QComboBox()
        for title, key in choices(host.store, active=model.account):
            if key[0] not in ("codex", "claude"):
                continue
            self.combo.addItem(title, key)
            if source(model) == key:
                self.combo.setCurrentIndex(self.combo.count() - 1)
        self.body.addWidget(self.combo)
        panel_, self.rows = panel(gap=10)
        self.body.addWidget(scroll(panel_), 1)
        self.refreshButton = button(
            "refresh",
            t("Refresh", "Обновить"),
            self.load,
            label=t("  Refresh", "  Обновить"),
            style="neutral",
        )
        self.body.addWidget(self.refreshButton)
        self.seq = 0
        self.combo.currentIndexChanged.connect(self.load)
        self.load()

    def load(self):
        self.seq += 1
        seq = self.seq
        origin = self.combo.currentData()
        self.refreshButton.setEnabled(False)
        clear(self.rows)
        self.rows.addWidget(text(t("Reading limits…", "Проверяю лимиты…"), 14, SOFT))
        self.rows.addStretch()

        def show(data, error):
            if isValid(self) and seq == self.seq:
                self.render(origin, data or {}, error)

        if not self.host.store.get("consent", False):
            show(
                {},
                {
                    "message": t(
                        "Enable cloud processing in Settings.", "Разрешите облачную обработку в настройках."
                    )
                },
            )
            return
        self.host.tasks.service(
            "claude_metadata" if origin[0] == "claude" else "account_usage", {}, show, account=origin[1]
        )

    def render(self, origin, data, error):
        self.refreshButton.setEnabled(True)
        clear(self.rows)
        if error or not data.get("connected"):
            self.rows.addWidget(
                text(
                    (error or {}).get("message")
                    or t("Sign in to this account in Settings.", "Войдите в аккаунт в настройках."),
                    14,
                    SOFT,
                    wrap=True,
                )
            )
            self.rows.addStretch()
            return
        self.host.usage_received(origin, data)
        self.rows.addWidget(
            text(
                "  ·  ".join(filter(None, (data.get("plan", ""), data.get("email", "")))), 14, SOFT, wrap=True
            )
        )
        if data.get("limits_error"):
            self.rows.addWidget(
                text(
                    t("Limits are temporarily unavailable.", "Лимиты временно недоступны."),
                    13,
                    GOLD,
                    wrap=True,
                )
            )
        for bucket in (
            data.get("buckets", []) if origin[0] == "codex" else [{"windows": windows_of(data, "claude")}]
        ):
            if bucket.get("name"):
                self.rows.addWidget(text(bucket["name"], 15, TEXT, True))
            for row in bucket["windows"]:
                value = row.get("remaining_percent")
                if value is None:
                    continue
                line_ = box(row=True)
                line_.addWidget(text(quota_title(row)))
                line_.addStretch()
                line_.addWidget(
                    text(
                        t(f"{value:g}% left", f"Осталось {value:g}%"), 14, MINT if value >= 15 else GOLD, True
                    )
                )
                self.rows.addLayout(line_)
                bar = QProgressBar()
                bar.setTextVisible(False)
                bar.setValue(round(value))
                self.rows.addWidget(bar)
                if row.get("resets_at"):
                    try:
                        date = datetime.fromtimestamp(row["resets_at"]).astimezone().strftime("%d.%m  %H:%M")
                        self.rows.addWidget(text(t("Resets ", "Сброс ") + date, 12, SOFT))
                    except (OSError, ValueError, OverflowError):
                        pass
        reset = data.get("reset") or {}
        if reset and (reset.get("outcome") == "pending" or (data.get("reset_credits") or 0) > 0):
            title = (
                t("Check pending reset", "Проверить прошлый сброс")
                if reset["outcome"] == "pending"
                else t("Use one reset", "Сбросить лимит")
            )
            self.rows.addWidget(
                button("refresh", title, lambda: self.reset(origin, reset), label=title, style="neutral")
            )
        for day in (data.get("activity") or {}).get("daily", []):
            self.rows.addWidget(
                text(str(day["date"]) + "     " + f"{day['tokens']:,} " + t("tokens", "токенов"), 13, SOFT)
            )
        self.rows.addStretch()

    def reset(self, origin, rec):
        from proto_mind.native_codex_reset import CONFIRMATION

        pending = rec["outcome"] == "pending"
        if not ask(
            self,
            t("Use one reset?", "Использовать один сброс?"),
            t(
                "Resubmit the original receipt only. This can complete the pending reset.",
                "Повторится только исходная попытка. Это может завершить прошлый сброс.",
            )
            if pending
            else t("One available reset will be spent.", "Будет потрачен один доступный сброс."),
        ):
            return
        args = dict(
            account_ref=rec["account_ref"],
            expected_attempt=rec["attempt_key"],
            idempotency_key=rec["attempt_key"] if pending else str(uuid4()),
            confirmation=CONFIRMATION,
            credit_id=rec["credit_id"],
        )
        self.setEnabled(False)

        def done(data, error):
            if not isValid(self):
                return
            self.setEnabled(True)
            if error or data["outcome"] == "pending":
                warn(
                    self,
                    (error or {}).get("message")
                    or t("Not confirmed. No automatic retry.", "Нет подтверждения. Автоповтора не будет."),
                )
            else:
                self.host.toast(str(data["outcome"]), self)
            self.load()

        self.host.tasks.service("account_reset", args, done, account=origin[1])


class Connections(QWidget):
    def __init__(self, host, initial, on_choose, parent=None):
        super().__init__(parent)
        self.host = host
        self.store = host.store
        self.tasks = host.tasks
        self.form = box(self, gap=10, margin=(0, 0, 8, 8))
        self.source = QComboBox()
        self.seq = 0
        self.ticks = 0
        self.process = None
        from windows.consent import CloudSwitch

        self.consent = CloudSwitch(host)
        self.form.addWidget(self.consent)
        self.form.addWidget(
            text(
                t(
                    "On send, the selected provider can receive the message, chat history, attachments and selected project context.",
                    "При отправке выбранный сервис сможет получать запрос, историю чата, вложения и выбранный контекст проекта.",
                ),
                13,
                SOFT,
                wrap=True,
            )
        )
        self.form.addWidget(line())
        heading = box(row=True, gap=6)
        heading.addWidget(text(t("Account or source", "Аккаунт или источник"), 15, TEXT, True))
        heading.addStretch()
        title = t("Remove from list", "Убрать из списка")
        self.hide_profile = button("archive", title, self.hide_account, label=" " + title, style="subtle")
        heading.addWidget(self.hide_profile)
        self.form.addLayout(heading)
        self.form.addWidget(self.source)
        self.info = text("", 14, SOFT, wrap=True)
        self.form.addWidget(self.info)
        self.actions = box(row=True, gap=5)
        self.form.addLayout(self.actions)
        title = t("Choose model for this chat", "Выбрать модель для этого чата")
        self.use_source = button(
            "spark",
            title,
            lambda: on_choose(source_model(self.source)),
            label="  " + title,
            style="neutral",
            color=MINT,
        )
        self.form.addWidget(self.use_source)
        self.form.addSpacing(4)
        title = t("Restore profile", "Вернуть профиль")
        self.restore_profile = button("refresh", title, self.restore_menu, label="  " + title, style="nav")
        self.form.addWidget(self.restore_profile)
        title = t("Delete local profile…", "Удалить локальный профиль…")
        self.delete_profile = button("trash", title, self.review_deletion, label="  " + title, style="nav")
        self.form.addWidget(self.delete_profile)
        for title, fn in [
            (t("Add a ChatGPT account", "Добавить аккаунт ChatGPT"), self.add_account),
            (t("External agent · ACP", "Внешний агент · ACP"), self.add_agent),
            (t("Connect an API", "Подключить API"), self.add_api),
        ]:
            self.form.addWidget(button("plus", title, fn, label="  " + title, style="nav", color=MINT))
        self.form.addWidget(line())
        self.form.addWidget(text(t("New chats", "Новые чаты"), 15, TEXT, True))
        self.form.addWidget(
            text(
                t(
                    "Use the model selector inside a chat to set its model, effort and the default for future chats.",
                    "В меню модели внутри чата можно выбрать модель и усилие, а также сохранить их для новых чатов.",
                ),
                13,
                SOFT,
                wrap=True,
            )
        )
        self.form.addStretch()
        self.tasks.cloudChanged.connect(self.reload)
        self.source.currentIndexChanged.connect(self.reload)
        self.repopulate(initial)

    def add_account(self):
        from PySide6.QtWidgets import QInputDialog

        value, ok = QInputDialog.getText(self, "ChatGPT", t("Account label", "Название аккаунта"))
        if not ok or not value.strip():
            return
        rows = self.store.get("accounts", {})
        label = " ".join(value.split())[:48].strip()
        taken = {_label_key(name) for name in (*rows.values(), *account_labels(self.store).values())}
        if _label_key(label) in taken | {"primary", "основной"}:
            warn(
                self,
                t(
                    "That name is taken. Choose another name or restore the hidden profile.",
                    "Это имя уже занято. Выберите другое имя или верните скрытый профиль.",
                ),
            )
            return
        account = str(uuid4())
        rows[account] = label
        self.store.set("accounts", rows)
        self.repopulate(Model("codex", account=account))

    def can_hide(self, account):
        if not account or account not in self.store.get("accounts", {}):
            return False
        if account in self.store.get("hidden_accounts", []):
            return False
        if account == self.store.get("default_model", {}).get("account"):
            warn(
                self,
                t(
                    "Choose another account for new chats in the model picker first.",
                    "Сначала в меню модели выберите другой аккаунт и отметьте «Выбирать в новых чатах».",
                ),
            )
            return False
        if any(run.chat.model.account == account for run in self.tasks.running.values()):
            warn(self, t("This profile is running a task.", "Дождитесь завершения задачи в этом профиле."))
            return False
        return True

    def hide_account(self):
        account = source_model(self.source).account
        if not self.can_hide(account):
            return
        title = self.source.currentText()
        if not ask(
            self,
            t(f"Remove “{title}” from the list?", f"Убрать «{title}» из списка?"),
            t(
                "You will stay signed in. Existing chats will keep using this account. "
                "Choose Restore profile here to show it again.",
                "Вход в аккаунт сохранится. Прежние чаты продолжат с ним работать. "
                "Чтобы снова показать его в списке, нажмите «Вернуть профиль».",
            ),
            t("Remove from list", "Убрать из списка"),
        ):
            return
        if source_model(self.source).account != account or not self.can_hide(account):
            return
        self.store.set("hidden_accounts", [*self.store.get("hidden_accounts", []), account])
        self.repopulate()

    def restore_menu(self):
        menu = QMenu(self)
        labels = account_labels(self.store)
        for key in self.store.get("hidden_accounts", []):
            if key in labels:
                action(menu, "account", "ChatGPT · " + labels[key], lambda k=key: self.restore_account(k))
        pop(self.restore_profile, menu)

    def restore_account(self, account):
        hidden = self.store.get("hidden_accounts", [])
        if account not in hidden or account not in self.store.get("accounts", {}):
            return
        self.store.set("hidden_accounts", [key for key in hidden if key != account])
        self.repopulate(Model("codex", account=account))

    def add_agent(self, key=""):
        from windows.external_agents import AgentSetup
        AgentSetup(self, self.host, self.repopulate, key).show()

    def add_api(self):
        def added():
            self.repopulate(Model("api", connection=list(self.store.get("api_connections"))[-1]))

        NewAPI(self, self.host, added).show()

    def review_deletion(self):
        from windows.data_center import Review

        model = source_model(self.source)
        Review(self, self.host, "profile", model.provider, model.account).show()

    def repopulate(self, model=None):
        model = model or Model()
        fill_sources(self.source, self.store, model, active=model.account)
        self.reload()

    def reload(self):
        self.seq += 1
        self.ticks = 0
        account = source_model(self.source).account
        hidden = set(self.store.get("hidden_accounts", []))
        self.hide_profile.setVisible(bool(account) and account not in hidden)
        self.delete_profile.setVisible(not self.store.profile.guest and source_model(self.source).provider in ("codex", "claude"))
        count = len(hidden.intersection(self.store.get("accounts", {})))
        self.restore_profile.setVisible(bool(count))
        self.restore_profile.setText("  " + t("Restore profile", "Вернуть профиль") + f" ({count})")
        self.check(self.seq)

    def add_button(self, name, title, cb):
        self.actions.addWidget(button(name, title, cb, label=" " + title, style="neutral"))

    def check(self, seq, poll=False):
        if not isValid(self) or seq != self.seq:
            return
        provider, account, conn = self.source.currentData()
        if not poll:
            self.use_source.hide()
            clear(self.actions)
        if provider == "mock":
            self.use_source.show()
            self.info.setText(
                t(
                    "Offline test mode. Replies are generated by a local fixture, without AI.",
                    "Локальный тест. Ответы создаются по шаблону, без ИИ.",
                )
            )
            return
        if provider == "acp":
            from windows.external_agents import remove
            record = self.store.get("acp_connections")[conn]
            self.use_source.setVisible(self.consent.isChecked())
            count = len(record["metadata"]["models"])
            self.info.setText(record["program"]["title"] + "  ·  " + (str(count) + t(" models", " моделей") if count else t("CLI default", "Выбор CLI"))
                              + "\n" + t("Login, tools and billing belong to this CLI.", "Вход, инструменты и тариф задаются в CLI."))
            self.add_button("refresh", t("Review", "Проверить"), lambda: self.add_agent(conn))
            self.add_button("trash", t("Disconnect", "Отключить"), lambda: remove(self, conn))
            self.actions.addStretch()
            return
        if provider == "api":
            record = self.store.get("api_connections")[conn]
            self.use_source.setVisible(self.consent.isChecked())
            self.info.setText(record["endpoint"] + "\n" + ", ".join(record["models"]))
            self.add_button("trash", t("Remove", "Удалить"), lambda: self.remove(conn))
            self.actions.addStretch()
            return
        if provider != "ollama" and not self.consent.isChecked():
            self.info.setText(
                t("Enable cloud processing above to sign in.", "Для входа включите облачную обработку выше.")
            )
            return
        if not poll:
            self.info.setText(t("Checking…", "Проверяю…"))

        def update(data, error):
            if not isValid(self) or seq != self.seq:
                return
            data = data or {}
            logged = bool(data.get("connected"))
            if poll and not logged and self.ticks < 90:
                self.ticks += 1
                QTimer.singleShot(2000, self, lambda: self.check(seq, True))
                return
            clear(self.actions)
            if error or data.get("error"):
                self.info.setText((error or {}).get("message") or data["error"])
            elif provider == "ollama":
                self.use_source.setVisible(bool(data.get("models")))
                self.info.setText(
                    ", ".join(data["models"])
                    if data.get("models")
                    else t(
                        "Start Ollama and install a model locally.",
                        "Запустите Ollama и установите модель локально.",
                    )
                )
            elif logged:
                self.use_source.show()
                self.info.setText(
                    "  ·  ".join(
                        filter(
                            None,
                            [
                                t("Connected", "Подключено"),
                                data.get("email"),
                                data.get("plan") or data.get("subscriptionType"),
                            ],
                        )
                    )
                )
            else:
                self.info.setText(t("Sign in using your subscription.", "Войдите через свою подписку."))
            if provider != "ollama" and not error:
                self.add_button(
                    "account",
                    t("Sign out", "Выйти") if logged else t("Sign in", "Войти"),
                    lambda: self.auth(provider, account, logged),
                )
                if logged:
                    self.add_button(
                        "clock",
                        t("Limits", "Лимиты"),
                        lambda: Limits(self, self.host, Model(provider, account=account)).show(),
                    )
            self.add_button("refresh", t("Refresh", "Обновить"), self.reload)
            self.actions.addStretch()

        method = {"codex": "account_status", "claude": "claude_status", "ollama": "ollama_status"}[provider]
        self.tasks.service(method, {}, update, account=account)

    def remove(self, conn):
        if any(run.chat.model.connection == conn for run in self.tasks.running.values()):
            warn(self, t("This connection is busy.", "Это подключение занято."))
            return
        if not ask(
            self,
            t("Remove connection?", "Удалить подключение?"),
            t(
                "The key will be removed. Conversations remain on this PC.",
                "Ключ будет удалён. Переписка останется на компьютере.",
            ),
        ):
            return
        self.tasks.vault.delete("api." + conn)
        rows = self.store.get("api_connections")
        rows.pop(conn, None)
        self.store.set("api_connections", rows)
        if self.store.get("default_model", {}).get("connection") == conn:
            self.store.set("default_model", {})
        self.repopulate()

    def auth(self, provider, account, logged):
        if self.tasks.busy or self.host.voice_active() or getattr(getattr(self.host, "automations", None), "active", ""):
            warn(
                self,
                t("Wait until active tasks and voice finish.", "Дождитесь завершения задач и разговора."),
            )
            return
        if logged and not ask(
            self,
            t("Sign out?", "Выйти из аккаунта?"),
            t(
                "Your messages remain on this PC. Full access for this account will be revoked.",
                "Ваши сообщения останутся на ПК. Для этого аккаунта полный доступ будет сброшен.",
            ),
        ):
            return
        self.seq += 1
        seq = self.seq
        self.host.clear_usage()
        self.host.provider_changing(provider, account)
        self.use_source.hide()
        self.hide_profile.hide()
        clear(self.actions)
        self.info.setText(t("Connecting…", "Подключаюсь…"))
        op = "logout" if logged else "login"

        def started(data, error):
            if not isValid(self) or seq != self.seq:
                return
            try:
                if error:
                    raise ValueError(error.get("message", "Sign-in failed"))
                if provider == "claude":
                    # Direct invocation with the profile returned by the trusted bridge. No shell or pasted secrets.
                    self.process = subprocess.Popen(
                        [data["executable"], *data["arguments"]],
                        cwd=data["directory"],
                        env=data["environment"],
                        creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
                    )
                    self.wait_for_claude(seq)
                    return
                if logged:
                    self.reload()
                    return
                url = QUrl(data["url"])
                if url.scheme() != "https" or not QDesktopServices.openUrl(url):
                    raise ValueError(t("Could not open the login page.", "Не удалось открыть окно входа."))
                self.info.setText(t("Complete sign-in in your browser.", "Завершите вход в браузере."))
                self.add_button("close", t("Cancel", "Отмена"), lambda: self.cancel(account))
                self.ticks = 0
                QTimer.singleShot(2000, self, lambda: self.check(seq, True))
            except (ValueError, OSError) as exc:
                warn(self, exc)
                self.reload()

        if provider == "claude":
            self.tasks.service("claude_auth_command", {"operation": op}, started)
        else:
            self.tasks.service("account_" + op, {}, started, account=account)

    def wait_for_claude(self, seq):
        if seq != self.seq:
            return
        if self.process.poll() is None:
            self.info.setText(t("Finish in the Claude Code window.", "Завершите вход в окне Claude Code."))
            QTimer.singleShot(1800, self, lambda: self.wait_for_claude(seq))
        else:
            self.reload()

    def cancel(self, account):
        self.seq += 1
        self.tasks.service(
            "account_login_cancel", {}, lambda *_: self.reload() if isValid(self) else None, account=account
        )
