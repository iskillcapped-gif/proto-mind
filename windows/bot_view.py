"""Controls for the optional bot. Never display the previously saved token."""

import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QLineEdit, QListWidget, QListWidgetItem

from windows.design import (
    GOLD,
    MINT,
    SOFT,
    TEXT,
    Sheet,
    ask,
    box,
    button,
    clear,
    text,
    warn,
)
from windows.language import t


class BotPanel(Sheet):
    def __init__(self, parent, host):
        super().__init__(parent, t("Telegram  ·  Bot", "Telegram  ·  Бот"), 630, 620)
        self.bot = b = host.telegram
        self.body.addWidget(
            text(
                t(
                    "Use a dedicated bot. Telegram receives your commands and replies. Your token is saved locally with Windows DPAPI. This connection stays off after restarting PM.",
                    "Используйте отдельного бота. Telegram получит команды и ответы. Токен сохраняется на ПК с помощью Windows DPAPI. После перезапуска ПМ связь выключена.",
                ),
                13,
                SOFT,
                wrap=True,
            )
        )
        row = box(row=True, gap=8)
        self.token = QLineEdit()
        self.token.setAccessibleName(t("Bot token", "Токен бота"))
        self.token.setEchoMode(QLineEdit.Password)
        row.addWidget(self.token, 1)
        self.save = button("save", t("Save token", "Сохранить токен"), self.update_token)
        self.save.setEnabled(False)
        self.token.textChanged.connect(lambda v: self.save.setEnabled(bool(v.strip())))
        row.addWidget(self.save)
        self.remove = button("trash", t("Forget token and pairing", "Удалить токен и привязку"), self.forget)
        row.addWidget(self.remove)
        self.enabled = button("link", "", self.toggle, label=" ", style="neutral", color=MINT)
        row.addWidget(self.enabled)
        self.body.addLayout(row)
        self.status = box(gap=5)
        self.body.addLayout(self.status)
        self.body.addWidget(text(t("Shared chats", "Доступные чаты"), 15, TEXT, True))
        self.body.addWidget(
            text(
                t(
                    "The paired account can read the last reply and launch tasks in selected chats. Choose a chat in Telegram with /tasks and /use 1.",
                    "Привязанный аккаунт может читать последний ответ и давать задания в выбранных чатах. В Telegram выберите чат через /tasks и /use 1.",
                ),
                13,
                GOLD,
                wrap=True,
            )
        )
        self.list = QListWidget()
        self.list.itemChanged.connect(self.changed)
        self.body.addWidget(self.list, 1)
        foot = box(row=True)
        foot.addStretch()
        done = t("Done", "Готово")
        foot.addWidget(button("", done, self.accept, label=done, style="primary"))
        self.body.addLayout(foot)
        b.changed.connect(self.reload, Qt.QueuedConnection)
        timer = QTimer(self, interval=1000)
        timer.timeout.connect(self.expire)
        timer.start()
        self.reload()

    def expire(self):
        b = self.bot
        if (b.peer_request or b.code) and b.expires < time.time():
            b.peer_request = None
            b.code = ""
            self.reload()

    def update_token(self):
        if self.bot.tasks.vault.has("telegram") and not ask(
            self,
            t("Replace bot?", "Заменить бота?"),
            t(
                "This disconnects Telegram and clears the chat selection.",
                "Привязка и выбор чатов будут сброшены.",
            ),
        ):
            return
        try:
            self.bot.set_token(self.token.text().strip())
            self.token.clear()
        except (OSError, ValueError) as exc:
            warn(self, exc)

    def forget(self):
        if ask(
            self,
            t("Forget Telegram bot?", "Удалить токен бота?"),
            t("Only the local connection will be removed.", "Будет удалено только подключение на этом ПК."),
        ):
            try:
                self.bot.set_token("")
            except (OSError, ValueError) as exc:
                warn(self, exc)

    def toggle(self):
        try:
            if self.bot.state == "off":
                self.bot.start()
            else:
                self.bot.stop()
        except (OSError, ValueError) as exc:
            warn(self, exc)

    def approve(self, peer):
        try:
            self.bot.approve(peer)
        except ValueError as exc:
            warn(self, exc)

    def changed(self, item):
        chat = item.data(Qt.UserRole)
        on = item.checkState() == Qt.Checked
        if (
            on
            and chat.full
            and not ask(
                self,
                t("Share a full-access chat?", "Разрешить управление чатом с полным доступом?"),
                t(
                    "Commands sent via Telegram could run programs and change your files.",
                    "Команды из Telegram смогут запускать программы и менять файлы на компьютере.",
                ),
            )
        ):
            self.reload()
            return
        try:
            self.bot.share(chat, on)
        except ValueError as exc:
            self.reload()
            warn(self, exc)

    def reload(self):
        b = self.bot
        saved = b.tasks.vault.has("telegram")
        self.token.setPlaceholderText(
            t("Saved on this PC", "Сохранён на ПК")
            if saved
            else t("Token from @BotFather", "Токен от @BotFather")
        )
        self.token.setEnabled(b.state == "off")
        self.remove.setEnabled(saved)
        self.enabled.setEnabled(saved)
        self.enabled.setText(
            t(" Connect", " Включить") if b.state == "off" else t(" Disconnect", " Отключить")
        )
        self.enabled.setAccessibleName(self.enabled.text())
        clear(self.status)
        info = b.basic()
        if b.error:
            self.status.addWidget(text(b.error, 13, GOLD, wrap=True))
        if b.state == "checking":
            self.status.addWidget(text(t("Verifying connection…", "Проверяю подключение…"), 13, SOFT))
        if b.active:
            self.status.addWidget(text("@" + info["username"], 14, MINT, True))
            if b.peer_request:
                peer = b.peer_request
                name = t("Approve", "Подтвердить")
                self.status.addWidget(text(peer["name"] + "  ·  " + str(peer["id"]), 14, TEXT, wrap=True))
                self.status.addWidget(
                    button("", name, lambda: self.approve(peer["id"]), label=name, style="primary")
                )
            elif b.code:
                self.status.addWidget(
                    text(
                        t(
                            "Send this in a private chat with the bot within 10 minutes.",
                            "Отправьте в личный чат с ботом в течение 10 минут.",
                        ),
                        13,
                        SOFT,
                        wrap=True,
                    )
                )
                code = QLineEdit("/start pm_" + b.code)
                code.setReadOnly(True)
                self.status.addWidget(code)
            elif not info.get("peer"):
                name = t("New pairing code", "Новый код")
                self.status.addWidget(button("", name, b.begin_pairing, label=name, style="neutral"))
        if info.get("peer"):
            row = box(row=True)
            peer = info["peer"]
            row.addWidget(text(peer["name"] + "  ·  " + str(peer["id"]), 13, SOFT), 1)
            name = t("Unpair", "Отвязать")
            row.addWidget(button("close", name, b.forget, label=" " + name, style="neutral"))
            self.status.addLayout(row)
        self.list.blockSignals(True)
        pos = self.list.verticalScrollBar().value()
        self.list.clear()
        for chat in b.store.chats():
            if not chat.title:
                continue
            label = ("→  " if info.get("selected") == chat.id else "") + chat.title
            if chat.full:
                label += "   ·   " + t("Full access", "Полный доступ")
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, chat)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if b.allowed(chat.id) else Qt.Unchecked)
            self.list.addItem(item)
        self.list.verticalScrollBar().setValue(pos)
        self.list.blockSignals(False)
        self.list.setEnabled(bool(info.get("id")))
