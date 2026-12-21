"""One content stack per window. Switching back to a chat never discards a tab."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QMenu,
    QSizePolicy,
    QStackedWidget,
    QWidget,
)

from windows.chat import ChatView
from windows.design import (
    INK,
    MINT,
    SOFT,
    TEXT,
    Elide,
    action,
    box,
    button,
    icon,
    panel,
    pop,
    text,
    warn,
)
from windows.hints import describe
from windows.language import t


def side_action(index, shown):
    if index == 1:
        return (
            t("Hide top window", "Скрыть верхнее окно")
            if shown
            else t("Show top window", "Показать верхнее окно")
        )
    return (
        t("Hide bottom window", "Скрыть нижнее окно")
        if shown
        else t("Show bottom window", "Показать нижнее окно")
    )


def fit_rect(rect, default, *, framed=False):
    candidate = (
        QRect(*rect)
        if isinstance(rect, list) and len(rect) == 4 and all(type(x) == int for x in rect)
        else default
    )
    screen = QGuiApplication.screenAt(candidate.center()) or QGuiApplication.primaryScreen()
    safe = screen.availableGeometry()
    if framed:
        # QWidget.geometry() omits the resize borders and title bar.
        safe = safe.adjusted(8, 32, -8, -8)
    w = min(safe.width(), max(120, candidate.width()))
    h = min(safe.height(), max(90, candidate.height()))
    return QRect(
        min(safe.right() - w + 1, max(safe.left(), candidate.x())),
        min(safe.bottom() - h + 1, max(safe.top(), candidate.y())),
        w,
        h,
    )


def tools():
    return {
        "chat": ("chats", t("PM chat", "Чат ПМ")),
        "browser": ("browser", t("Browser", "Браузер")),
        "files": ("folder", t("Files", "Файлы")),
        "terminal": ("terminal", t("Terminal", "Терминал")),
        "messengers": ("telegram", t("Messengers", "Мессенджеры")),
        "studio": ("video", t("Studio", "Студия")),
    }


class ToolsHome(QWidget):
    kind = "home"

    def __init__(self, pane):
        super().__init__()
        self.setWindowTitle(t("Side window ", "Окно ") + str(pane.index))
        tight = pane.minimumWidth() < 290
        l = box(self, margin=7 if tight else 16, gap=12 if tight else 18)
        l.addStretch()
        self.label = text(t("Open in this window", "Открыть в этом окне"), 17, TEXT, True)
        l.addWidget(self.label, 0, Qt.AlignCenter)
        grid = QGridLayout()
        grid.setSpacing(5 if tight else 8)
        for i, (k, (name, title)) in enumerate(tools().items()):
            holder = button(
                name,
                title,
                lambda k=k: pane.new_page(k),
                label=(" " if tight else "  ") + title,
                style="nav",
                size=40,
                color=MINT,
                pixels=14 if tight else 17,
            )
            dimensions = "font-size:12px; padding:0 3px;" if tight else "font-size:13px; padding:0 6px;"
            holder.setStyleSheet(
                "QPushButton#nav{background:#20252b;" + dimensions + "} QPushButton#nav:hover{background:#2b383f;}"
            )
            holder.setMaximumWidth(215)
            if k == "studio":
                holder.setObjectName("studioLaunch")
                holder.setStyleSheet(
                    "QPushButton#studioLaunch {background:#173635;color:#89e8d9;border:1px solid #2d5650;"
                    "border-radius:9px;font-size:13px;font-weight:600;} QPushButton#studioLaunch:hover{background:#21504b;}"
                )
            grid.addWidget(holder, i // 2, i % 2)
        l.addLayout(grid)
        l.addStretch()
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)

    def resizeEvent(self, e):
        self.label.setVisible(self.height() > 210)
        super().resizeEvent(e)


class Pane(QFrame):
    def __init__(self, host, index, key):
        super().__init__()
        self.host, self.index = host, index
        self.detached = False
        self.full = False
        self.shown = index == 0
        self.tab_index = 0
        self.pages = {}
        self.setMinimumSize(host.minimum_pane_width, 205)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setObjectName("dock" if index else "main")
        root = box(self, margin=1 if index else 0)
        self.header, h = panel(
            "" if index else "toolbar", row=True, margin=(6, 2, 6, 2) if index else (14, 6, 12, 6), gap=3
        )
        self.header.setFixedHeight(40 if index else 54)
        root.addWidget(self.header)
        if index:
            self.kind = button("chats", t("Change view", "Выбрать содержимое"), self.menu, color=MINT)
            h.addWidget(self.kind)
        else:
            self.sidebar_toggle = button(
                "sidebar",
                t("Show or hide the sidebar", "Показать или скрыть боковую панель"),
                host.toggle_sidebar,
                pixels=19,
            )
            h.addWidget(self.sidebar_toggle)
            h.addSpacing(4)
        self.title = Elide(size=13 if index else 15, bold=True)
        h.addWidget(self.title, 1)
        self.more = button(
            "down", t("Tabs and tools", "Вкладки и инструменты"), self.menu, size=27, pixels=14
        )
        h.addWidget(self.more)
        if index:
            self.expand_button = button(
                "expand",
                t("Expand or restore", "Развернуть или свернуть"),
                lambda: host.expand(self),
                size=29,
                pixels=15,
            )
            self.reset = button(
                "refresh",
                t("Dock at the top", "Вернуть окно наверх")
                if index == 1
                else t("Dock at the bottom", "Вернуть окно вниз"),
                lambda: host.dock(self),
                size=29,
                pixels=15,
            )
            self.float_button = button(
                "detach",
                t("Detach this window", "Отделить окно"),
                lambda: host.undock(self),
                size=29,
                pixels=15,
            )
            h.addWidget(self.float_button)
            h.addWidget(self.expand_button)
            h.addWidget(self.reset)
            h.addWidget(
                button(
                    "close",
                    side_action(index, True),
                    lambda: host.show_side(index, False),
                    size=29,
                    pixels=16,
                )
            )
        else:
            self.update_button = button(
                "download",
                t("Update", "Обновить"),
                lambda: host.update_app(self),
                color=INK,
                style="primary",
                label=t(" Update", " Обновить"),
                size=30,
            )
            self.update_button.hide()
            h.addWidget(self.update_button)
            h.addSpacing(8)
            h.addWidget(
                button(
                    "tasks",
                    t("Tasks and replies · Ctrl+J", "Задачи и ответы · Ctrl+J"),
                    host.show_tasks,
                    size=32,
                    pixels=18,
                )
            )
            self.switches = []
            group, switches = panel("panelSwitches", row=True, margin=2, gap=1)
            group.setFixedHeight(36)
            h.addWidget(group)
            for i in (1, 2):
                name = side_action(i, False) + f" · Ctrl+{i + 1}"
                b = button("side" + str(i), name, lambda i=i: host.show_side(i), size=30, pixels=19)
                b.setCheckable(True)
                self.switches.append(b)
                switches.addWidget(b)
            h.addSpacing(5)
            self.cube_button = button(
                "cube",
                "",
                host.toggle_cube,
                label=t(" Cube", " Куб"),
                style="cubeButton",
                color=MINT,
                size=34,
                pixels=19,
            )
            h.addWidget(self.cube_button)
            self.update_cube()
        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)
        self.chat = ChatView(host, key)
        self.pages["chat"] = self.chat
        self.stack.addWidget(self.chat)
        self.corner = None
        if index:
            home = ToolsHome(self)
            self.pages["home"] = home
            self.stack.addWidget(home)
            if not host.store.get("side_chat_" + str(index), host.store.chat(key).has_messages):
                self.stack.setCurrentWidget(home)
            self.corner = button(
                "expand",
                t("Expand or restore", "Развернуть или свернуть"),
                lambda: host.expand(self),
                size=25,
                pixels=14,
                color=MINT,
            )
            self.corner.setParent(self)
            self.corner.hide()
        self.refresh_title()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.index:
            tiny = event.size().width() < 290
            self.header.layout().setContentsMargins(5 if tiny else 14, 6, 5 if tiny else 12, 6)
            self.update_cube()
            compact = event.size().width() < 490
            if compact != (not self.update_button.text()):
                self.update_button.setText("" if compact else t(" Update", " Обновить"))
                self.update_button.setStyleSheet("QPushButton#primary {padding:0}" if compact else "")
                self.update_button.setFixedWidth(31 if compact else self.update_button.sizeHint().width())

    def update_cube(self):
        active = getattr(self.host, "cube", None) and self.host.cube.enabled_mode
        title = t(" Window", " Окно") if active else t(" Cube", " Куб")
        hint = (
            t("Return to normal window", "Вернуться в обычное окно")
            if active
            else t("Switch to cube mode", "Свернуть в куб")
        )
        b = self.cube_button
        describe(b, hint + t(" · Ctrl+Shift+Space", " · Ctrl+Shift+Пробел"))
        b.setIcon(icon("window" if active else "cube", MINT, 19))
        compact = self.width() < 415
        b.setText("" if compact else title)
        b.setFixedWidth(34 if compact else 42 + b.fontMetrics().horizontalAdvance(title))

    @property
    def current(self):
        return self.stack.currentWidget()

    def is_chat(self):
        return self.current is self.chat

    def update_mode(self, hover=True):
        if not self.index:
            return
        compact = not self.full and self.height() < 525 and self.host.store.get("autohide", True)
        show = not compact or hover
        if self.header.isHidden() == show:
            self.header.setVisible(show)
            if hasattr(self.current, "set_header"):
                self.current.set_header(show)
        if self.corner:
            p = self.mapFromGlobal(QCursor.pos())
            y = self.height() - 28 if self.index == 1 else 41
            self.corner.move(3, y)
            self.corner.setVisible(hover and p.x() < 58 and abs(p.y() - y) < 45)
            if self.corner.isVisible():
                self.corner.raise_()

    def set_active(self, state):
        if self.property("active") == state:
            return
        self.setProperty("active", state)
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def refresh_title(self):
        chat = self.host.store.chat(self.chat.key)
        if self.is_chat():
            name = chat.title or t("New chat", "Новый чат")
            if chat.workspace and not self.index:
                name = Path(chat.workspace).name + "   /   " + name
        else:
            name = self.current.windowTitle()
        self.title.setText(name)
        self.setWindowTitle(name + "  ·  Proto-Mind")
        if self.index:
            kind = getattr(self.current, "kind", "chat")
            self.kind.setIcon(icon(tools().get(kind, ("file", ""))[0], MINT))
            self.expand_button.setIcon(icon("shrink" if self.full else "expand"))
            self.corner.setIcon(icon("shrink" if self.full else "expand", MINT))
            label = (
                t("Return to small window", "Вернуть маленькое окно")
                if self.full
                else t("Expand window", "Развернуть окно")
            )
            describe(self.expand_button, label)
            describe(self.corner, label)
            self.float_button.setVisible(not self.detached)
        elif getattr(self.host, "panes", None) and len(self.host.panes) == 3:
            for i, b in enumerate(self.switches, 1):
                shown = self.host.panes[i].shown
                b.setChecked(shown)
                b.setIcon(icon("side" + str(i), MINT if shown else SOFT, 19))
                describe(b, side_action(i, shown) + f" · Ctrl+{i + 1}")

    def show_page(self, page):
        for other in self.pages.values():
            if hasattr(other, "set_header"):
                other.set_header(True)
        self.stack.setCurrentWidget(page)
        self.header.show()
        self.refresh_title()
        self.host.focus_pane(self)
        self.host.schedule_layout()

    def open_chat(self, key):
        if key != self.chat.key:
            self.chat.open(key)
        self.show_page(self.chat)
        self.chat.input.setFocus()

    def add(self, page, kind):
        self.tab_index += 1
        self.pages[str(self.tab_index)] = page
        page.kind = kind
        self.stack.addWidget(page)
        page.windowTitleChanged.connect(self.refresh_title)
        self.show_page(page)
        return page

    def new_page(self, kind, **kw):
        if kind == "studio":
            owner = kw.get("key") or getattr(self.current, "key", None) or self.host.panes[0].chat.key
            return self.host.studio.open(self, owner, pane=self if self.index else None)
        if kind == "chat":
            self.show_page(self.chat)
            self.chat.input.setFocus()
            return self.chat
        from windows.tools import create_page

        try:
            page = create_page(self, kind, **kw)
            return self.add(page, kind) if page else None
        except (OSError, RuntimeError, ValueError, ImportError) as exc:
            if self.host.testing:
                raise
            warn(self, exc)
            return None

    def remove_page(self, page):
        if page is self.chat:
            return
        if hasattr(page, "can_close") and not page.can_close():
            return
        if hasattr(page, "shutdown"):
            page.shutdown()
        self.stack.removeWidget(page)
        self.pages = {k: v for k, v in self.pages.items() if v is not page}
        page.deleteLater()
        self.show_page(self.stack.currentWidget())

    def menu(self):
        m = QMenu(self)
        for page in self.pages.values():
            title = page.windowTitle() if page != self.chat else t("PM chat", "Чат ПМ")
            sym = tools().get(getattr(page, "kind", "chat"), ("file", ""))[0]
            action(m, sym, title[:44], lambda page=page: self.show_page(page), checked=page == self.current)
        if self.current not in (self.chat, self.pages.get("home")):
            action(m, "close", t("Close this tab", "Закрыть вкладку"), lambda: self.remove_page(self.current))
        m.addSeparator()
        for k, (name, caption) in tools().items():
            if k == "chat":
                action(m, "new", t("New chat", "Новый чат"), lambda: self.host.new_chat(index=self.index))
            else:
                action(m, name, caption, lambda k=k: self.new_page(k))
        m.addSeparator()
        action(m, "settings", t("Settings", "Настройки"), lambda: self.host.settings(self))
        pop(self.more, m, above=False)

    def closeEvent(self, e):
        if self.detached and not self.host.closing:
            e.ignore()
            self.host.show_side(self.index, False)
        else:
            e.accept()

    def shutdown(self):
        for page in self.pages.values():
            if hasattr(page, "shutdown"):
                page.shutdown()
