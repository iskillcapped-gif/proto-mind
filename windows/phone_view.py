"""A local, explicit connection and sharing screen. No secrets in external links."""

from io import BytesIO

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QStackedWidget,
    QWidget,
)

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
    panel,
    text,
    warn,
)
from windows.language import t
from windows.remote import milliseconds


def show_pairing(link):
    import segno

    stream = BytesIO()
    segno.make_qr(link, error="m").save(stream, kind="png", scale=5, border=4)
    pix = QPixmap()
    if not pix.loadFromData(stream.getvalue(), "PNG"):
        raise ValueError("QR")
    edge = pix.width() // 5
    return pix.scaledToWidth(edge * max(1, 290 // edge), Qt.FastTransformation)


class Phone(Sheet):
    def __init__(self, parent, host):
        super().__init__(parent, "iPhone / iPad   ·   PM Remote", 660, 620)
        self.host = host
        self.conn = host.companion
        self.store = host.store
        self.body.addWidget(
            text(
                t(
                    "Use private Tailscale Serve on port 8765. Only the chats you select are shared. The connection is off each time you open PM.",
                    "Нужен приватный адрес Tailscale Serve на порту 8765. Телефон получит только выбранные чаты. При запуске ПМ связь выключена.",
                ),
                13,
                SOFT,
                wrap=True,
            )
        )
        self.address = QLineEdit(self.store.get("phone.address", ""))
        self.address.setPlaceholderText("https://pc.tailnet.ts.net")
        self.address.setAccessibleName("Tailscale Serve")
        row = box(row=True)
        row.addWidget(self.address, 1)
        self.enable = button("link", "", self.toggle, label=" ", style="neutral", color=MINT)
        row.addWidget(self.enable)
        self.body.addLayout(row)
        self.pages = QStackedWidget()
        self.body.addWidget(self.pages, 1)
        self.shared = QWidget()
        browse = box(self.shared, gap=8)
        browse.addWidget(text(t("Shared chats", "Доступные чаты"), 15, TEXT, True))
        browse.addWidget(
            text(
                t(
                    "All paired devices can read messages and submit tasks in checked chats. Computer access follows the chosen chat.",
                    "Все привязанные телефоны видят переписку и могут давать задания в отмеченных чатах. Доступ к компьютеру определяется чатом.",
                ),
                13,
                GOLD,
                wrap=True,
            )
        )
        self.list = QListWidget()
        self.list.setMinimumHeight(115)
        self.list.itemChanged.connect(self.check)
        browse.addWidget(self.list, 1)
        self.devices = box(gap=5)
        browse.addLayout(self.devices)
        self.pages.addWidget(self.shared)
        self.pairing = QWidget()
        self.pair_layout = box(self.pairing, gap=8)
        self.pages.addWidget(self.pairing)
        footer = box(row=True)
        self.pair_btn = button("plus", "", self.pair, label=" ", style="neutral", color=MINT)
        footer.addWidget(self.pair_btn)
        footer.addStretch()
        ok = t("Done", "Готово")
        footer.addWidget(button("", ok, self.accept, label=ok, style="primary"))
        self.body.addLayout(footer)
        self.conn.changed.connect(self.refresh, Qt.QueuedConnection)
        timer = QTimer(self)
        timer.setInterval(1000)
        timer.timeout.connect(self.expire)
        timer.start()
        self.refresh()

    def expire(self):
        if self.conn.expires and self.conn.expires <= milliseconds():
            self.conn.clear_pair()

    def pair(self):
        if self.conn.link or self.conn.pending:
            self.conn.clear_pair()
        else:
            self.conn.pair()

    def toggle(self):
        try:
            if self.conn.active:
                self.conn.stop()
            else:
                self.conn.start(self.address.text())
        except Exception as ex:
            warn(self, ex)

    def approve(self, device):
        try:
            self.conn.approve(device)
        except Exception as ex:
            warn(self, ex)

    def check(self, item):
        chat = item.data(Qt.UserRole)
        enabled = item.checkState() == Qt.Checked
        if (
            enabled
            and chat.full
            and not ask(
                self,
                t("Share a full-access chat?", "Открыть чат с полным доступом?"),
                t(
                    "Paired devices will be able to start tasks that can modify files and run programs on this PC.",
                    "Привязанные устройства смогут запускать задачи, способные менять файлы и запускать программы на этом ПК.",
                ),
            )
        ):
            self.refresh()
            return
        try:
            self.conn.share(chat, enabled)
        except Exception as ex:
            self.refresh()
            warn(self, ex)

    def refresh(self):
        c = self.conn
        pairing = bool(c.link or c.pending)
        self.enable.setText(t(" Disconnect", " Отключить") if c.active else t(" Connect", " Включить"))
        self.enable.setAccessibleName(self.enable.text())
        self.address.setEnabled(not c.active)
        self.pair_btn.setEnabled(c.active)
        self.pair_btn.setText(
            t(" Cancel pairing", " Отменить привязку") if pairing else t(" Pair a device", " Привязать устройство")
        )
        self.pair_btn.setAccessibleName(self.pair_btn.text())
        self.pages.setCurrentIndex(1 if pairing else 0)
        clear(self.pair_layout)
        if pairing:
            self.pair_layout.addStretch()
            if c.pending:
                device, meta = c.pending
                self.pair_layout.addWidget(
                    text(t("Pair this device?", "Привязать устройство?"), 17, TEXT, True)
                )
                self.pair_layout.addWidget(text(meta["name"], 16, MINT, wrap=True))
                msg = t("Approve device", "Подтвердить устройство")
                self.pair_layout.addWidget(
                    button("", msg, lambda: self.approve(device), label=msg, style="primary")
                )
            else:
                code = QLabel()
                code.setAlignment(Qt.AlignCenter)
                code.setPixmap(show_pairing(c.link))
                self.pair_layout.addWidget(code)
                self.pair_layout.addWidget(
                    text(
                        t(
                            "Scan in PM Remote within 10 minutes. Keep this code private.",
                            "Отсканируйте в PM Remote за 10 минут. Никому не передавайте код.",
                        ),
                        13,
                        SOFT,
                        wrap=True,
                    )
                )
                value = QLineEdit(c.link)
                value.setReadOnly(True)
                value.setAccessibleName(t("Private pairing link", "Личная ссылка привязки"))
                self.pair_layout.addWidget(value)
            self.pair_layout.addStretch()
            return
        self.list.blockSignals(True)
        offset = self.list.verticalScrollBar().value()
        self.list.clear()
        shared = self.store.get("phone.shared", {})
        for chat in self.store.chats():
            if not chat.title:
                continue
            label = chat.title + ("   ·   " + t("Full access", "Полный доступ") if chat.full else "")
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, chat)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if c.visible(chat, shared) else Qt.Unchecked)
            item.setToolTip(chat.workspace or chat.model.model)
            self.list.addItem(item)
        self.list.verticalScrollBar().setValue(offset)
        self.list.blockSignals(False)
        clear(self.devices)
        for uid, meta in self.store.get("phone.devices", {}).items():
            line, l = panel("card", row=True, gap=6, margin=5)
            l.addWidget(text(meta["name"], 13, SOFT), 1)
            duck = QCheckBox(t("Duck", "Уточка"))
            duck.setAccessibleName(t("Share Duck with ", "Разрешить Уточку для ") + meta["name"])
            duck.setChecked(meta.get("duck") is True)
            duck.toggled.connect(lambda on, device=uid: self.conn.allow_duck(device, on))
            l.addWidget(duck)
            remove = t("Revoke", "Отвязать")
            l.addWidget(
                button(
                    "close",
                    remove,
                    lambda uid=uid: self.conn.revoke(uid),
                    label=" " + remove,
                    style="neutral",
                )
            )
            self.devices.addWidget(line)
        if self.store.get("phone.devices", {}):
            self.devices.addWidget(text(t(
                "Duck shares gaze, voice level and overall task activity, including unshared chats. No screen images, audio or chat text in this stream.",
                "Уточка передаёт направление взгляда, уровень голоса и общую активность задач, включая недоступные устройству чаты. Поток не содержит изображений, звука и переписки.",
            ), 12, SOFT, wrap=True))
