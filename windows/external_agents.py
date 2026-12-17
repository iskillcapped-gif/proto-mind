"""Operator-reviewed ACP connections. The external app owns sign-in and billing."""
from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QComboBox, QFileDialog
from shiboken6 import isValid

from proto_mind.acp_agents import catalog
from windows.design import MINT, SOFT, Sheet, ask, box, button, text, warn
from windows.language import t
from windows.storage import Model, encode


def explanation(code):
    return t(*{
        "login": ("Sign in using the official CLI, then try connecting again.",
                  "Войдите через официальный CLI и повторите проверку."),
        "session": ("Session unavailable. Check CLI sign-in and ACP support.",
                    "Сеанс недоступен. Проверьте вход в CLI и поддержку ACP."),
        "path": ("Choose the local CLI executable (.exe).", "Выберите локальный исполняемый файл CLI (.exe)."),
        "changed": ("The program changed. Review it again in Settings.",
                    "Программа изменилась. Заново проверьте её в настройках."),
        "selection": ("This model or effort is no longer available. Refresh the connection.",
                      "Модель или усилие недоступны. Обновите подключение."),
        "timeout": ("No response from the CLI.", "CLI не отвечает."),
        "cancelled": ("Stop requested.", "Запрошена остановка."),
        "missing": ("Reconnect the external agent in Settings.", "Подключите внешнего агента заново в настройках."),
        "permission": ("PM declined an external permission request.", "ПМ отклонил запрос внешнего агента на доступ."),
        "incomplete": ("The agent stopped before completing its reply.", "Агент прервал ответ."),
        "rejected": ("The agent rejected the request. Check its login, model and limits.",
                     "Агент отклонил запрос. Проверьте вход, модель и лимиты."),
    }.get(code, ("Check the executable, login and ACP support in the official CLI.",
                 "Проверьте программу, вход и поддержку ACP в официальном CLI.")))


def approved(tasks, connection):
    rows = tasks.store.get("acp_connections", {})
    row = rows.get(connection)
    if not row or tasks.store.profile.guest or tasks.vault.read("agent." + connection) != encode(row["program"]):
        raise ValueError(explanation("missing"))
    return row["program"]


def model_list(entry):
    meta = entry["metadata"]
    automatic = t("CLI choice", "Выбор CLI")
    if meta.get("model"):
        automatic += " · " + meta["model"]
    efforts = [v["id"] for v in meta["efforts"]]
    return {"models": [dict(row, efforts=efforts)
                       for row in [{"id": "", "name": automatic}, *meta["models"]]]}


class AgentSetup(Sheet):
    def __init__(self, parent, host, changed, identifier=""):
        super().__init__(parent, t("External agents · ACP", "Внешние агенты · ACP"), 550, 570)
        self.host, self.changed, self.key = host, changed, identifier
        self.entries = catalog()
        self.seq = 0
        self.current = host.store.get("acp_connections", {}).get(identifier)
        self.kind = QComboBox()
        for entry in self.entries:
            self.kind.addItem(entry["title"], entry["agent"])
        self.body.addWidget(self.kind)
        self.name = self.field(t("Connection name", "Название подключения"))
        self.path = self.field(t("Official CLI executable", "Исполняемый файл CLI"), placeholder="… .exe")
        row = box(row=True, gap=8)
        for title, icon, cb in [
            (t("Browse", "Выбрать"), "folder", self.browse),
            (t("Setup guide", "Инструкция"), "browser", self.guide),
            (t("Copy login command", "Команда входа"), "copy", self.copy),
        ]:
            btn = button(icon, title, cb, label=" " + title, style="neutral")
            row.addWidget(btn)
        self.copy_button = btn
        row.addStretch()
        self.body.addLayout(row)
        self.note = text("", 13, MINT, wrap=True)
        self.body.addWidget(self.note)
        self.body.addWidget(text(t(
            "Use the CLI’s own login. PM starts the selected executable in an empty folder and does not approve permission requests. The CLI can still use its own tools, run background services and act with your Windows permissions. Its plan or API charges apply. Only choose a trusted executable.",
            "Войдите в самом CLI. ПМ запустит выбранную программу в пустой папке и отклонит запросы на разрешения. CLI может применять свои инструменты, запускать фоновые службы и работать с правами пользователя Windows. Действуют его тариф и лимиты. Выбирайте только доверенную программу."
        ), 13, SOFT, wrap=True))
        self.body.addStretch()
        self.status = text("", 13, MINT, wrap=True)
        self.body.addWidget(self.status)
        self.buttons(t("Review and connect", "Проверить и подключить"), self.review)
        if self.current:
            self.kind.setCurrentIndex(self.kind.findData(self.current["program"]["agent"]))
            self.kind.setEnabled(False)
        self.kind.currentIndexChanged.connect(self.select)
        self.select()
        self.path.textChanged.connect(self.invalidate)
        self.name.textChanged.connect(self.invalidate)

    def invalidate(self, *_):
        self.seq += 1
        self.acceptButton.setEnabled(True)
        self.status.clear()

    @property
    def entry(self):
        return self.entries[self.kind.currentIndex()]

    def select(self):
        self.name.setText(self.current["name"] if self.current else self.entry["title"])
        self.path.setText(self.current["program"]["path"] if self.current else self.entry["path"])
        login = self.entry["login"]
        self.note.setText(t("Sign in first in your terminal  ·  ", "Сначала войдите в терминале  ·  ") + login
                          if login else t("Choose an ACP v1 stdio executable.", "Программа должна поддерживать ACP v1 через stdio."))
        self.copy_button.setEnabled(bool(login))
        self.invalidate()

    def copy(self):
        QApplication.clipboard().setText(self.entry["login"])
        self.status.setText(t("Login command copied", "Команда входа скопирована"))

    def guide(self):
        QDesktopServices.openUrl(QUrl(self.entry["docs"]))

    def browse(self):
        selected, _ = QFileDialog.getOpenFileName(self, t("CLI program", "Программа CLI"), "", "CLI (*.exe)")
        if selected:
            self.path.setText(selected)

    def review(self):
        title = self.name.text().strip()
        path = self.path.text().strip()
        if not title or len(title) > 80 or not path:
            self.status.setText(t("Enter a name and executable.", "Укажите название и программу."))
            return
        if self.host.store.profile.guest or not self.host.store.get("consent", False):
            self.status.setText(t("Use a regular profile and enable cloud processing.", "Откройте обычный профиль и разрешите облачную обработку."))
            return
        if self.key and any(r.chat.model.connection == self.key for r in self.host.tasks.running.values()):
            self.status.setText(t("Wait for active tasks to finish.", "Дождитесь завершения активных задач."))
            return
        self.seq += 1
        seq = self.seq
        self.acceptButton.setEnabled(False)
        self.status.setText(t("Checking the file…", "Проверяю файл…"))

        def valid():
            return isValid(self) and self.isVisible() and self.seq == seq and self.host.store.get("consent", False)

        def failed(data):
            self.status.setText(explanation((data or {}).get("error")))
            self.acceptButton.setEnabled(True)

        def checked(data, error):
            if not valid():
                return
            program = (data or {}).get("program")
            if error or not program:
                return failed(data)
            message = t("Run this program for a session check?", "Запустить эту программу для проверки сеанса?")
            if not ask(self, title, message + "\n\n" + program["resolved"] + "\n" +
                       " ".join([Path(path).name, *program["args"]]) + "\nSHA-256  " + program["digest"]):
                self.invalidate()
                return
            if not valid():
                return
            self.status.setText(t("Opening an empty session…", "Открываю пустой сеанс…"))

            def probed(result, err):
                if not valid():
                    return
                if err or "metadata" not in (result or {}):
                    return failed(result)
                key = self.key or str(uuid4())
                records = self.host.store.get("acp_connections", {})
                if self.current != records.get(key) or len(records) >= 24 and not self.key:
                    return failed({})
                if any(r.chat.model.connection == key for r in self.host.tasks.running.values()):
                    return failed({})
                records[key] = {"program": program, "metadata": result["metadata"], "name": title}
                try:
                    self.host.tasks.vault.put("agent." + key, encode(program))
                    self.host.store.set("acp_connections", records)
                except Exception:
                    return failed({})
                self.changed(Model("acp", connection=key))
                self.accept()

            self.host.tasks.service("acp_agents", dict(op="probe", program=program), probed)

        self.host.tasks.service("acp_agents", dict(op="inspect", agent=self.entry["agent"], path=path), checked)


def remove(owner, key):
    if any(r.chat.model.connection == key for r in owner.tasks.running.values()):
        warn(owner, t("Wait for active tasks to finish.", "Дождитесь завершения активных задач."))
        return
    if not ask(owner, t("Disconnect agent?", "Отключить агента?"),
               t("Chats will be preserved. The CLI will stay signed in.",
                 "Чаты сохранятся. Вход в самом CLI останется активным.")):
        return
    rows = owner.store.get("acp_connections", {})
    rows.pop(key, None)
    owner.store.set("acp_connections", rows)
    owner.tasks.vault.delete("agent." + key)
    if owner.store.get("default_model", {}).get("connection") == key:
        owner.store.set("default_model", {})
    owner.repopulate()
