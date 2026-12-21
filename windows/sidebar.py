"""Conversation navigator. Dropping a project reorders whole groups, never conversations."""

from __future__ import annotations

from PySide6.QtCore import QMimeData, QPoint, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QDrag, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
)

from windows import appearance
from windows.design import (
    GHOST,
    GOLD,
    INK,
    MINT,
    SOFT,
    TEXT,
    Elide,
    action,
    box,
    button,
    icon,
    line,
    pop,
    text,
)
from windows.language import t
from windows.providers import quota_hint, source


class Row(QStyledItemDelegate):
    def paint(self, p, option, index):
        kind, _key, title, state = index.data(Qt.UserRole)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(option.rect).adjusted(0, 1, 0, -1)
        p.setPen(Qt.NoPen)
        if kind == "chat" and state["active"]:
            p.setBrush(QColor(appearance.ui("#2b3238")))
            p.drawRoundedRect(r, 8, 8)
        elif index.data(Qt.UserRole + 1) or kind != "section" and option.state & QStyle.State_MouseOver:
            p.setBrush(QColor(appearance.ui("#26383b" if index.data(Qt.UserRole + 1) else "#23282e")))
            p.drawRoundedRect(r, 8, 8)
        left = 10
        y = int(r.center().y())
        f = p.font()
        color = TEXT
        if kind == "project":
            symbol = "next" if state["collapsed"] else "down"
            icon(symbol, GHOST, 11).paint(p, 3, y - 5, 11, 11)
            icon("folder", SOFT, 16).paint(p, 19, y - 8, 16, 16)
            left = 43
            f.setPixelSize(13)
            f.setWeight(f.Weight.DemiBold)
            color = SOFT
        elif kind == "section":
            color = GHOST
            f.setPixelSize(12)
            f.setWeight(f.Weight.DemiBold)
        else:
            left = 32 if state["project"] else 11
            if state["pinned"]:
                icon("pin", GHOST, 13).paint(p, 9, y - 6, 13, 13)
                left = 32
            f.setPixelSize(14)
            color = TEXT if state["active"] or state["unread"] else "#c0c7ce"
            if state["running"]:
                p.setPen(QPen(QColor(appearance.accent()), 1.9, Qt.SolidLine, Qt.RoundCap))
                p.drawArc(QRectF(r.right() - 22, y - 6, 12, 12), self.parent().angle, 260 * 16)
            elif state["unread"]:
                p.setBrush(QColor(appearance.accent()))
                p.drawEllipse(QRectF(r.right() - 19, y - 3.5, 7, 7))
        p.setFont(f)
        p.setPen(QColor(color))
        bounds = r.adjusted(left, 0, -(29 if state.get("running") or state.get("unread") else 10), 0)
        p.drawText(
            bounds,
            Qt.AlignLeft | Qt.AlignVCenter,
            p.fontMetrics().elidedText(title, Qt.ElideRight, int(bounds.width())),
        )
        p.restore()


class Conversations(QListWidget):
    MIME = "application/x-proto-mind-project"

    def __init__(self, sidebar):
        super().__init__()
        self.sidebar = sidebar
        self.host = sidebar.host
        self.angle = 0
        self.target = None
        self.setMouseTracking(True)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDropIndicatorShown(False)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setStyleSheet("QListWidget { background:transparent; padding:0; outline:0; border:0; }")
        self.setItemDelegate(Row(self))
        self.timer = QTimer(self, interval=70)
        self.timer.timeout.connect(self.animate)
        self.itemClicked.connect(self.clicked_row)
        self.itemActivated.connect(self.activated_row)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self.menu_for)
        self.setAccessibleName(t("Conversations and projects", "Чаты и проекты"))

    def animate(self):
        self.angle = (self.angle - 300) % (360 * 16)
        for i in range(self.count()):
            it = self.item(i)
            if it.data(Qt.UserRole)[3].get("running"):
                self.viewport().update(self.visualItemRect(it))

    def hideEvent(self, e):
        self.timer.stop()
        super().hideEvent(e)

    def showEvent(self, e):
        super().showEvent(e)
        if self.host.tasks.running:
            self.timer.start()

    def add(self, kind, key, title, hint="", **state):
        item = QListWidgetItem(title)
        item.setSizeHint(QSize(10, 36 if kind != "section" else 31))
        item.setData(Qt.UserRole, (kind, key, title, state))
        item.setToolTip(hint or title if kind != "section" else "")
        item.setFlags(
            Qt.ItemIsEnabled
            | Qt.ItemIsSelectable
            | (Qt.ItemIsDragEnabled if kind == "project" else Qt.NoItemFlags)
        )
        self.addItem(item)

    def clicked_row(self, item):
        kind, key, _, _state = item.data(Qt.UserRole)
        if kind == "project":
            collapsed = set(self.host.store.get("collapsed", []))
            collapsed.symmetric_difference_update({key})
            self.host.store.set("collapsed", sorted(collapsed))
            self.sidebar.refresh()
        elif kind == "chat":
            self.host.open_chat(key)

    def activated_row(self, item):
        if item.data(Qt.UserRole)[0] == "chat":
            self.host.open_chat(item.data(Qt.UserRole)[1])

    def menu_for(self, p):
        it = self.itemAt(p)
        if not it:
            return
        kind, key, _, _ = it.data(Qt.UserRole)
        menu = QMenu(self)
        menu.setAttribute(Qt.WA_DeleteOnClose)
        if kind == "chat":
            chat = self.host.store.chat(key)

            def update(**kw):
                self.host.store.update(key, **kw)
                self.host.chat_changed(key)

            def rename():
                name, ok = QInputDialog.getText(
                    self, t("Rename", "Переименовать"), t("Chat name", "Название чата"), text=chat.title
                )
                if ok and name.strip():
                    update(title=name.strip()[:120])

            action(menu, "new", t("Rename", "Переименовать"), rename)
            action(
                menu,
                "pin",
                (t("Unpin", "Открепить") if chat.pinned else t("Pin", "Закрепить")),
                lambda: update(pinned=not chat.pinned),
            )
            action(
                menu,
                "save",
                t("Export conversation…", "Экспорт чата…"),
                lambda: self.host.export_chat(key, self),
            )
            menu.addSeparator()
            for i in range(3):
                title = (
                    t("Main window", "Главное окно")
                    if i == 0
                    else t("Side window ", "Боковое окно ") + str(i)
                )
                action(
                    menu,
                    "sidebar" if not i else "side" + str(i),
                    title,
                    lambda i=i: self.host.open_chat(key, i),
                )
            action(
                menu,
                "archive",
                t("Archive", "В архив"),
                lambda: self.host.archive(key),
                enabled=key not in self.host.tasks.running,
            )
        elif kind == "project":
            action(menu, "new", t("New chat", "Новый чат"), lambda: self.host.new_chat(key))
            action(
                menu,
                "folder",
                t("Project files", "Файлы проекта"),
                lambda: self.host.tool_project(key, "files"),
            )
            action(
                menu,
                "memory",
                t("Project memory", "Память проекта"),
                lambda: self.host.tool_project(key, "memory"),
            )
            if self.host.store.get("layout." + key):
                action(
                    menu,
                    "sidebar",
                    t("Restore layout", "Открыть раскладку"),
                    lambda: self.host.restore_layout(key),
                )
                action(
                    menu,
                    "close",
                    t("Forget layout", "Забыть раскладку"),
                    lambda: self.host.store.set("layout." + key, None),
                )
            action(
                menu,
                "save",
                t("Save current layout", "Запомнить раскладку"),
                lambda: self.host.remember_layout(key),
                enabled=self.host.store.chat(self.host.panes[0].chat.key).project == key,
            )
            for delta, symbol, title in [
                (-1, "up", t("Move up", "Выше")),
                (1, "down", t("Move down", "Ниже")),
            ]:
                action(menu, symbol, title, lambda d=delta: self.reorder(key, delta=d))
        if not menu.isEmpty():
            menu.popup(self.viewport().mapToGlobal(p))

    def reorder(self, key, target=None, delta=None):
        ids = [p["id"] for p in self.host.store.projects()]
        start = ids.index(key)
        end = ids.index(target) if target else max(0, min(len(ids) - 1, start + delta))
        ids.insert(end, ids.pop(start))
        self.host.store.order_projects(ids)
        self.sidebar.refresh()

    def startDrag(self, actions):
        item = self.currentItem()
        if not item or item.data(Qt.UserRole)[0] != "project":
            return
        d = QDrag(self)
        mime = QMimeData()
        mime.setData(self.MIME, item.data(Qt.UserRole)[1].encode())
        d.setMimeData(mime)
        d.setPixmap(self.viewport().grab(self.visualItemRect(item)))
        d.setHotSpot(QPoint(25, 18))
        try:
            d.exec(Qt.MoveAction)
        finally:
            self.mark(None)

    def mark(self, it):
        if self.target is not None and self.target is not it:
            self.target.setData(Qt.UserRole + 1, False)
        self.target = it
        if it is not None:
            it.setData(Qt.UserRole + 1, True)

    def dragEnterEvent(self, e):
        if e.source() is self and e.mimeData().hasFormat(self.MIME):
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        if e.source() is not self:
            return
        it = self.itemAt(e.position().toPoint())
        if it:
            kind, key, _, state = it.data(Qt.UserRole)
            if kind != "project":
                key = state.get("project")
            self.mark(
                next(
                    (
                        self.item(i)
                        for i in range(self.count())
                        if self.item(i).data(Qt.UserRole)[:2] == ("project", key)
                    ),
                    None,
                )
            )
        e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self.mark(None)
        e.accept()

    def dropEvent(self, e):
        if e.source() is not self or not self.target:
            self.mark(None)
            e.ignore()
            return
        destination = self.target.data(Qt.UserRole)[1]
        self.mark(None)
        self.reorder(bytes(e.mimeData().data(self.MIME)).decode(), destination)
        e.acceptProposedAction()


class Sidebar(QFrame):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.store = host.store
        self.setObjectName("sidebar")
        self.setMinimumWidth(214)
        self.setMaximumWidth(410)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        l = box(self, margin=(12, 14, 12, 12), gap=4)
        head = box(row=True, margin=(5, 0, 0, 0), gap=9)
        head.addWidget(appearance.Mark("cube", 34))
        head.addWidget(text("Proto-Mind", 18, TEXT, True), 1)
        head.addWidget(button("search", t("Search chats · Ctrl+K", "Поиск по чатам · Ctrl+K"), self.search))
        l.addLayout(head)
        if self.store.profile.guest:
            l.addWidget(text(t("Guest · cleared on exit", "Гость · до закрытия ПМ"), 13, MINT, True, True))
        l.addSpacing(13)
        self.filter = QLineEdit()
        self.filter.setObjectName("filter")
        self.filter.setPlaceholderText(t("Find a chat…", "Найти чат…"))
        self.filter.setClearButtonEnabled(True)
        self.filter.hide()
        self.debounce = QTimer(self, interval=125, singleShot=True)
        self.debounce.timeout.connect(self.refresh)
        self.filter.textChanged.connect(lambda _: self.debounce.start())
        l.addWidget(self.filter)
        for name, caption, callback in [
            ("new", t("New chat", "Новый чат"), lambda: host.new_chat()),
            ("orbit", t("Home chat · Pulse", "Главный чат · Пульс"), host.open_home),
            ("folder", t("Project files", "Файлы проекта"), lambda: host.open_tool("files")),
            ("browser", t("Browser", "Браузер"), lambda: host.open_tool("browser")),
            ("memory", t("Memory", "Память"), lambda: host.memory(host.active_chat(), self)),
            ("schedule", t("Automations", "Автоматизации"), lambda: host.automations.show(host)),
            ("library", t("Library", "Библиотека"), self.library),
        ]:
            b = button(
                name,
                caption,
                callback,
                label="   " + caption,
                style="newChat" if name == "new" else "nav",
                size=36,
                color=MINT if name in ("new", "orbit") else SOFT,
                pixels=24 if name == "orbit" else 18,
            )
            if name == "new":
                b.setToolTip(caption + " · Ctrl+N")
            if name == "orbit":
                self.home_button = b
            if name == "schedule":
                self.automation_button = b
            if name == "library":
                self.library_button = b
            l.addWidget(b)
        l.addSpacing(12)
        header = box(row=True, margin=(10, 0, 0, 0))
        header.addWidget(text(t("Projects", "Проекты"), 13, GHOST, True), 1)
        header.addWidget(
            button(
                "clock",
                t("All chats and archive", "Все чаты и архив"),
                lambda: host.history(self),
                size=29,
                pixels=16,
            )
        )
        header.addWidget(
            button(
                "plus",
                t("Add project folder · Ctrl+O", "Добавить папку проекта · Ctrl+O"),
                lambda: host.pick_folder(),
                size=29,
                pixels=16,
            )
        )
        l.addLayout(header)
        self.rows = Conversations(self)
        l.addWidget(self.rows, 1)
        self.updateButton = button(
            "download",
            t("Update", "Обновить"),
            lambda: host.update_app(self),
            style="primary",
            color=INK,
            label=t("  Update", "  Обновить"),
            size=37,
        )
        self.updateButton.hide()
        l.addWidget(self.updateButton)
        l.addWidget(line())
        l.addSpacing(4)
        footer = box(row=True, gap=6)
        self.menuButton = button(
            "menu", t("Menu", "Меню"), self.menu, label=t("   Menu", "   Меню"), style="nav", size=37
        )
        footer.addWidget(self.menuButton, 1)
        self.voice_button = button(
            "audio", t("Voice conversation · Ctrl+Shift+V", "Голосовой разговор · Ctrl+Shift+V"),
            lambda: host.voice_for(host.active_chat(), host.active_view()), color=MINT, style="neutral", size=37, pixels=19,
        )
        self.voice_button.setContextMenuPolicy(Qt.CustomContextMenu)
        self.voice_button.customContextMenuRequested.connect(self.voice_menu)
        footer.addWidget(self.voice_button)
        l.addLayout(footer)
        self.quota = Elide(size=12, color=SOFT)
        self.quota.hide()
        l.addWidget(self.quota)

    @staticmethod
    def highlight(control, name, active):
        if bool(control.property(name)) != active:
            control.setProperty(name, active)
            control.style().unpolish(control)
            control.style().polish(control)
            control.update()

    def automation_badge(self):
        count = self.host.automations.unread
        caption = t("Automations", "Автоматизации")
        self.automation_button.setText("   " + caption + (f"  ·  {count}" if count else ""))
        self.highlight(self.automation_button, "pmScheduled", bool(count))

    def search(self):
        if self.filter.isVisible() and self.filter.hasFocus():
            self.filter.clear()
            self.filter.hide()
        else:
            self.filter.show()
            self.filter.setFocus()
            self.filter.selectAll()

    def refresh(self):
        self.rows.mark(None)
        offset = self.rows.verticalScrollBar().value()
        self.rows.clear()
        query = self.filter.text()
        chats = self.store.chats(query)
        active = self.host.active_chat()
        from windows.home import home_name
        key = self.store.home_id()
        pinned_home = next((c for c in chats if c.id == key), None)
        if key and pinned_home is None:
            try:
                pinned_home = self.store.chat(key)
            except KeyError:
                pass
        title = pinned_home.title if pinned_home else home_name()
        suffix = "   ···" if key in self.host.tasks.running else "  ●" if pinned_home and pinned_home.unread else ""
        self.home_button.setText("   " + self.fontMetrics().elidedText(title, Qt.ElideRight, max(88, self.width() - 89)).replace("&", "&&") + suffix)
        self.home_button.setToolTip(t("Home chat · ", "Главный чат · ") + title)
        self.highlight(self.home_button, "pmHome", bool(key and key == active))
        chats = [row for row in chats if row.id != key]

        def add(chat):
            self.rows.add(
                "chat",
                chat.id,
                chat.title or t("Draft", "Черновик"),
                project=chat.project,
                pinned=chat.pinned,
                unread=chat.unread,
                running=chat.id in self.host.tasks.running,
                active=chat.id == active,
            )

        pinned = [chat for chat in chats if chat.pinned]
        for chat in pinned:
            add(chat)
        collapsed = set(self.store.get("collapsed", []))
        for p in self.store.projects():
            bucket = [chat for chat in chats if not chat.pinned and chat.project == p["id"]]
            if query and not bucket:
                continue
            hidden = p["id"] in collapsed and not query
            self.rows.add("project", p["id"], p["title"], p["path"], collapsed=bool(hidden))
            if not hidden:
                for chat in bucket:
                    add(chat)
        rest = [chat for chat in chats if not chat.project and not chat.pinned]
        if rest and self.rows.count():
            self.rows.add("section", "", t("Other chats", "Другие чаты"))
        for chat in rest:
            add(chat)
        if not self.rows.count():
            self.rows.add(
                "section",
                "",
                t("No matches", "Ничего не найдено") if query else t("No projects yet", "Пока нет проектов"),
            )
        if self.host.tasks.running and self.isVisible():
            self.rows.timer.start()
        else:
            self.rows.timer.stop()
        self.rows.verticalScrollBar().setValue(offset)
        self.update_quota()

    def update_quota(self):
        model = self.store.chat(self.host.active_chat()).model
        hint = quota_hint(self.host.usage.get(source(model), {}), model.provider)
        self.quota.setText("   " + hint)
        self.quota.setVisible(bool(hint))

    def voice_menu(self, _position):
        menu = QMenu(self)
        self.host.reply_sound_action(menu)
        if menu.isEmpty():
            menu.deleteLater()
        else:
            pop(self.voice_button, menu, align_right=True)

    def voice_indicator(self, quiet):
        from windows.hints import describe

        self.voice_button.setIcon(icon("replySilent" if quiet else "audio", GOLD if quiet else MINT, 19))
        describe(
            self.voice_button,
            t("Mute replies for the next call", "Следующий звонок без звука") if quiet
            else t("Voice conversation · Ctrl+Shift+V", "Голосовой разговор · Ctrl+Shift+V"),
        )

    def menu(self):
        m = QMenu(self)
        m.setFixedWidth(self.width() - 24)
        m.setStyleSheet("QMenu::item {padding:8px 10px 8px 14px;}")
        action(m, "clock", t("Limits", "Лимиты"), lambda: self.host.limits(self))
        action(m, "settings", t("Settings", "Настройки"), lambda: self.host.settings(self))
        action(
            m,
            "download",
            t("Check for updates", "Проверить обновления"),
            lambda: self.host.check_update(self),
        )
        pop(self.menuButton, m)

    def library(self):
        m = QMenu(self)
        key = self.host.active_chat()
        action(m, "spark", t("Skills and commands", "Навыки и команды"), lambda: self.host.library(key, self))
        action(m, "paperclip", t("Attachments", "Вложения"), lambda: self.host.attachment_library(key, self))
        action(
            m,
            "video",
            t("Analyze a video", "Разобрать видео"),
            lambda: self.host.media(key, self.host.active_view()),
        )
        action(m, "github", "GitHub", lambda: self.host.github(key, self))
        action(m, "terminal", t("Terminal", "Терминал"), lambda: self.host.open_tool("terminal"))
        action(m, "telegram", t("Messengers", "Мессенджеры"), lambda: self.host.open_tool("messengers"))
        pop(self.library_button, m, above=False)
