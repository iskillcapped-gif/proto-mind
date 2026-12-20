"""Explicit MCP registrations. HTTP bearer values only go through the credential vault."""

from __future__ import annotations

from uuid import uuid4

from PySide6.QtWidgets import QComboBox, QFileDialog, QLineEdit, QPlainTextEdit, QWidget

from proto_mind.native_mcp import perform, validate_connection
from windows.design import (
    GOLD,
    MINT,
    SOFT,
    TEXT,
    Background,
    Elide,
    Sheet,
    ask,
    box,
    button,
    clear,
    panel,
    report,
    text,
    warn,
)
from windows.language import t


def config(store, vault, key):
    row = dict(store.get("services", {}).get(key, {}))
    if not row:
        raise ValueError("Unknown service")
    row.pop("title")
    return validate_connection({**row, "secret": vault.read("service." + key)})


class ServiceEditor(Sheet):
    def __init__(self, parent):
        super().__init__(parent, t("Add an MCP service", "Добавить сервис MCP"), 505, 440)
        self.owner = parent
        self.name = self.field(t("Name", "Название"))
        self.kind = QComboBox()
        self.kind.addItem("HTTP · HTTPS", "http")
        self.kind.addItem(t("Local program · stdio", "Локальная программа · stdio"), "stdio")
        self.body.addWidget(self.kind)
        self.remote, l = panel(gap=7)
        self.endpoint = QLineEdit()
        self.endpoint.setPlaceholderText("https://example.org/mcp")
        l.addWidget(self.endpoint)
        self.secret = QLineEdit()
        self.secret.setEchoMode(QLineEdit.Password)
        self.secret.setPlaceholderText(t("Bearer token · optional", "Токен Bearer · если нужен"))
        l.addWidget(self.secret)
        self.body.addWidget(self.remote)
        self.local, l = panel(gap=7)
        self.binary = QLineEdit()
        self.binary.setPlaceholderText(t("Full path to .exe", "Путь к .exe"))
        bar = box(row=True, gap=6)
        bar.addWidget(self.binary, 1)
        bar.addWidget(button("folder", t("Choose program", "Выбрать программу"), self.pick))
        l.addLayout(bar)
        self.arguments = QPlainTextEdit()
        self.arguments.setPlaceholderText(
            t(
                "One argument per line. Keep secrets out of arguments.",
                "По аргументу на строку. Не вводите секреты в аргументах.",
            )
        )
        self.arguments.setMaximumHeight(90)
        l.addWidget(self.arguments)
        self.body.addWidget(self.local)
        self.local.hide()
        self.kind.currentIndexChanged.connect(self.changed)
        self.body.addWidget(
            text(
                t(
                    "Only add trusted services. Local programs run with your Windows user permissions.",
                    "Добавляйте доверенные сервисы. Локальные программы запускаются с правами вашего пользователя Windows.",
                ),
                13,
                GOLD,
                wrap=True,
            )
        )
        self.body.addStretch()
        self.buttons(t("Save", "Сохранить"), self.save)

    def pick(self):
        path, _ = QFileDialog.getOpenFileName(
            self, t("Choose program", "Выбрать программу"), "", "Windows (*.exe)"
        )
        if path:
            self.binary.setText(path)

    def changed(self, i):
        self.local.setVisible(i == 1)
        self.remote.setVisible(i == 0)

    def save(self):
        name = self.name.text().strip()
        if not name:
            return self.name.setFocus()
        local = self.kind.currentData() == "stdio"
        value = dict(
            transport=self.kind.currentData(),
            endpoint="" if local else self.endpoint.text().strip(),
            secret="" if local else self.secret.text().strip(),
            command=self.binary.text().strip() if local else "",
            arguments=self.arguments.toPlainText().splitlines() if local else [],
        )
        try:
            validate_connection(value)
            store = self.owner.host.store
            saved = store.get("services", {})
            key = str(uuid4())
            secret = value.pop("secret")
            if secret:
                self.owner.host.tasks.vault.put("service." + key, secret)
            saved[key] = dict(value, title=name[:60])
            store.set("services", saved)
        except (ValueError, OSError) as exc:
            warn(self, exc)
            return
        self.secret.clear()
        self.owner.refresh()
        self.accept()


class Services(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        l = box(self, gap=10, margin=(0, 0, 8, 8))
        name = t("View repositories", "Посмотреть репозитории")
        l.addWidget(text("GitHub", 16, TEXT, True))
        l.addWidget(
            button(
                "github",
                name,
                lambda: host.github(host.active_chat(), self),
                label="   " + name,
                style="nav",
                color=MINT,
            )
        )
        l.addSpacing(6)
        from windows.bot_view import BotPanel
        from windows.phone_view import Phone

        l.addWidget(text(t("Remote access", "Удалённый доступ"), 16, TEXT, True))
        l.addWidget(
            button(
                "link",
                "PM Remote",
                lambda: Phone(self, host).show(),
                label="   iPhone / iPad  ·  PM Remote",
                style="nav",
                color=MINT,
            )
        )
        label = t("Telegram bot", "Telegram-бот")
        l.addWidget(
            button(
                "telegram",
                label,
                lambda: BotPanel(self, host).show(),
                label="   " + label,
                style="nav",
                color=MINT,
            )
        )
        l.addSpacing(6)
        l.addWidget(text(t("MCP services", "Сервисы MCP"), 16, TEXT, True))
        l.addWidget(
            text(
                t(
                    "Assistants can request a tool call. Review the arguments before approving an action.",
                    "Помощник может запросить вызов инструмента. Перед подтверждением проверьте аргументы.",
                ),
                13,
                SOFT,
                wrap=True,
            )
        )
        self.list = box(gap=6)
        l.addLayout(self.list)
        name = t("Add service", "Добавить сервис")
        l.addWidget(
            button(
                "plus", name, lambda: ServiceEditor(self).show(), label="   " + name, style="nav", color=MINT
            )
        )
        l.addStretch()
        self.refresh()

    def refresh(self):
        clear(self.list)
        for key, item in self.host.store.get("services", {}).items():
            w, row = panel("card", row=True, margin=8, gap=4)
            name = Elide(item["title"], bold=True)
            name.setToolTip(item["endpoint"] or item["command"])
            row.addWidget(name, 1)
            row.addWidget(text(item["transport"], 12, SOFT))
            b = button("refresh", t("Check and list tools", "Проверить и открыть инструменты"))
            b.clicked.connect(lambda _, key=key, b=b: self.check(key, b))
            row.addWidget(b)
            row.addWidget(button("trash", t("Remove", "Удалить"), lambda key=key: self.remove(key)))
            self.list.addWidget(w)

    def remove(self, key):
        if self.host.tasks.busy:
            return self.host.toast(t("Wait for active tasks.", "Дождитесь завершения задач."), self)
        data = self.host.store.get("services", {})
        if key in data and ask(self, t("Remove this service?", "Удалить сервис?"), data[key]["title"]):
            self.host.tasks.vault.delete("service." + key)
            del data[key]
            self.host.store.set("services", data)
            self.refresh()

    def check(self, key, b):
        try:
            entry = config(self.host.store, self.host.tasks.vault, key)
        except (ValueError, OSError) as exc:
            return warn(self, exc)
        label = entry["command"] or entry["endpoint"]
        if not ask(self, t("Connect and list tools?", "Подключиться и открыть список инструментов?"), label):
            return
        b.setEnabled(False)

        def ready(data, error):
            b.setEnabled(True)
            if error:
                return warn(self, error)
            info = [
                str(x.get("name", "")) + "\n" + str(x.get("description", ""))[:500]
                for x in data["tools"]
                if isinstance(x, dict)
            ]
            report(self, label, "\n\n".join(info) or t("No tools.", "Инструментов нет."))

        Background(b, lambda: perform(dict(operation="list", connection=entry)), ready)
