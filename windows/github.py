"""User-initiated GitHub views. gh retains its own credentials and active login."""

import os
import subprocess
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QLineEdit, QListWidget
from shiboken6 import isValid

from windows.design import (
    SOFT,
    Sheet,
    ask,
    box,
    button,
    clear,
    icon,
    text,
    warn,
)
from windows.language import t


class GitHub(Sheet):
    def __init__(self, parent, host, key):
        super().__init__(parent, "GitHub", 560, 580)
        self.host, self.key = host, key
        self.ticket = 0
        self.page = 1
        self.items = []
        self.status = text("", 14, SOFT, wrap=True)
        self.body.addWidget(self.status)
        self.commands = box(row=True, gap=6)
        self.body.addLayout(self.commands)
        self.query = QLineEdit()
        self.query.setPlaceholderText(t("Filter this page…", "Фильтр на странице…"))
        self.query.setClearButtonEnabled(True)
        self.query.textChanged.connect(self.filter)
        self.body.addWidget(self.query)
        self.list = QListWidget()
        self.body.addWidget(self.list, 1)
        self.list.itemActivated.connect(lambda *_: self.open())
        self.nav = box(row=True, gap=6)
        self.body.addLayout(self.nav)
        self.call("github_status", {}, self.state)

    def call(self, method, params, done):
        self.ticket += 1
        ticket = self.ticket
        self.status.setText(t("Checking GitHub…", "Проверяю GitHub…"))

        def result(data, error):
            if not isValid(self) or self.ticket != ticket:
                return
            if error:
                self.status.setText(
                    error.get("message") or t("Couldn't read GitHub.", "Не удалось прочитать GitHub.")
                )
                self.refresh_btn()
            else:
                done(data)

        self.host.tasks.service(method, params, result)

    def refresh_btn(self):
        clear(self.commands)
        self.add(
            self.commands,
            "refresh",
            t("Refresh", "Обновить"),
            lambda: self.call("github_status", {}, self.state),
        )
        self.commands.addStretch()

    def add(self, row, name, label, fn):
        b = button(name, label, fn, label="  " + label, style="neutral", pixels=15)
        row.addWidget(b)
        return b

    def login(self):
        if os.name != "nt":
            return
        from proto_mind.windows_process import base_environment, find_program

        binary = find_program("gh.exe")
        if not binary:
            return
        try:
            env = base_environment(user=True)
            env.update(GH_CONFIG_DIR=str(Path(os.environ["APPDATA"]) / "GitHub CLI"), GH_HOST="github.com")
            subprocess.Popen(
                [binary, "auth", "login", "--hostname", "github.com", "--git-protocol", "https", "--web"],
                creationflags=subprocess.CREATE_NEW_CONSOLE,
                cwd=Path.home(),
                env=env,
            )
            self.status.setText(
                t(
                    "Finish sign-in in GitHub CLI and select Refresh.",
                    "Войдите через GitHub CLI и нажмите «Обновить».",
                )
            )
        except OSError as exc:
            warn(self, exc)

    def state(self, data):
        self.refresh_btn()
        self.list.clear()
        self.query.setVisible(data.get("connected", False))
        clear(self.nav)
        if data.get("connected"):
            self.login_name = data["login"]
            self.add(self.commands, "close", t("Disconnect", "Отключить"), self.disconnect_account)
            self.repositories(1)
        elif data.get("available_login"):
            login = data["available_login"]
            self.status.setText(t("Available account", "Доступный аккаунт") + "   ·   @" + login)
            self.add(self.commands, "github", t("Connect", "Подключить"), lambda: self.connect_account(login))
        elif data.get("installed"):
            self.status.setText(
                t(
                    "Sign in to GitHub CLI on this PC first.",
                    "Сначала войдите в GitHub CLI на этом компьютере.",
                )
            )
            self.add(self.commands, "github", t("Sign in", "Войти"), self.login)
        else:
            self.status.setText(
                t(
                    "Install GitHub CLI and restart Proto-Mind.",
                    "Установите GitHub CLI и перезапустите Proto-Mind.",
                )
            )
            self.add(
                self.commands,
                "download",
                "GitHub CLI",
                lambda: QDesktopServices.openUrl(QUrl("https://cli.github.com/")),
            )

    def connect_account(self, login):
        if self.host.tasks.busy:
            return self.host.toast(t("Wait for your tasks.", "Дождитесь завершения задач."), self)
        if ask(
            self,
            "GitHub   ·   @" + login,
            t(
                "Show your repositories and make this account available to tasks with full PC access?",
                "Показывать репозитории и предоставить этот аккаунт задачам с полным доступом к компьютеру?",
            ),
        ):
            self.call("github_connect", dict(login=login), self.state)

    def disconnect_account(self):
        if self.host.tasks.busy:
            return self.host.toast(t("Wait for your tasks.", "Дождитесь завершения задач."), self)
        if ask(
            self,
            t("Disconnect from Proto-Mind?", "Отключить от Proto-Mind?"),
            t(
                "GitHub CLI stays signed in. Full PC access can still run it.",
                "Вход в GitHub CLI сохранится. При полном доступе к компьютеру его можно запустить вручную.",
            ),
        ):
            self.call("github_disconnect", {}, self.state)

    def filter(self, query):
        for i in range(self.list.count()):
            row = self.list.item(i)
            row.setHidden(query.casefold() not in row.text().casefold())

    def repositories(self, page):
        def ready(data):
            self.page = page
            self.status.setText("@" + data["login"] + "   ·   " + t("Repositories", "Репозитории"))
            self.query.clear()
            self.list.clear()
            clear(self.nav)
            for item in data["items"]:
                self.list.addItem(item["name"])
                row = self.list.item(self.list.count() - 1)
                row.setData(Qt.UserRole, item)
                row.setToolTip(item["description"])
                row.setIcon(icon("shield" if item["private"] else "github"))
            if page > 1:
                self.add(self.nav, "prev", t("Back", "Назад"), lambda: self.repositories(page - 1))
            if data.get("next_page"):
                self.add(self.nav, "next", t("Next", "Далее"), lambda: self.repositories(page + 1))
            self.nav.addStretch()
            self.add(self.nav, "github", t("Issues and PRs", "Задачи и PR"), self.open)

        self.call("github_repositories", dict(page=page), ready)

    def open(self):
        row = self.list.currentItem()
        if not row:
            return
        item = row.data(Qt.UserRole)
        if "number" in item:
            return self.visit(item["url"])

        def ready(data):
            self.status.setText(data["name"])
            self.list.clear()
            self.query.clear()
            clear(self.nav)
            for kind in ("pr", "issue"):
                for target in data[kind]:
                    self.list.addItem(
                        kind.upper() + "   #" + str(target["number"]) + "  ·  " + target["title"]
                    )
                    self.list.item(self.list.count() - 1).setData(Qt.UserRole, target)
            if not self.list.count():
                self.status.setText(
                    data["name"] + "   ·   " + t("No open issues or PRs.", "Открытых задач и PR нет.")
                )
            self.add(self.nav, "prev", t("Back", "Назад"), lambda: self.repositories(self.page))
            self.nav.addStretch()
            self.add(self.nav, "link", t("To draft", "В черновик"), lambda: self.insert(data))
            self.add(self.nav, "browser", t("Open", "Открыть"), lambda: self.visit(data["url"]))

        self.call("github_repository", dict(name=item["name"]), ready)

    def insert(self, data):
        row = self.list.currentItem()
        result = row.data(Qt.UserRole) if row else data
        self.host.insert(self.key, result.get("title", data["name"]) + "\n" + result["url"])
        self.accept()
        self.host.open_chat(self.key)

    def visit(self, url):
        self.accept()
        self.host.open_tool("browser", url=url, key=self.key)
