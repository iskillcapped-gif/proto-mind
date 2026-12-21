"""Main window, split/float layout and the active-window routing policy."""

from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import (
    QCursor,
    QGuiApplication,
    QKeySequence,
    QShortcut,
    QWindow,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMenu,
    QSplitter,
)
from shiboken6 import isValid

from windows.cube import Cube
from windows.design import (
    TEXT,
    Sheet,
    action,
    ask,
    button,
    icon,
    panel,
    pop,
    text,
    warn,
)
from windows.features import Features
from windows.language import provider_name, t
from windows.panes import Pane, fit_rect
from windows.providers import Limits, Picker, source
from windows.sidebar import Sidebar
from windows.storage import Store
from windows.tasks import Tasks


class Desktop(Features, QMainWindow):
    def __init__(self, store: Store, *, testing=False):
        super().__init__()
        from windows import appearance
        self.store = store
        appearance.restore(store)
        self.testing = testing
        self.closing = False
        from windows.downloads import Downloads
        self.downloads = Downloads(self)
        self.maintenance = None
        self.tasks = Tasks(store, self)
        from windows.studio import MediaStudio
        self.studio = MediaStudio(self)
        from windows.automations import Automations
        self.automations = Automations(self)
        self.tray_automation = ""
        self.quitting = False
        self.tasks.visible = self.chat_visible
        self.usage = {}
        self.pending_usage = set()
        self.update_release = None
        self.focus_index = 0
        self.expanded = None
        self.panes = []
        self.voice = None
        self.terminals = []
        self.setWindowTitle("Proto-Mind")
        self.overlay_sidebar = False
        area = QGuiApplication.primaryScreen().availableGeometry()
        # A high display scale can leave fewer than 615 logical pixels even
        # before restoring the last layout. Reserve the native frame as well.
        self.setMinimumSize(min(615, max(489, area.width() - 16)), 418)
        self.minimum_pane_width = min(290, (self.minimumWidth() - 5) // 2)
        self.setAcceptDrops(True)
        preferred = QRect(
            0,
            0,
            max(self.minimumWidth(), min(1330, area.width() - 60)),
            max(self.minimumHeight(), min(850, area.height() - 55)),
        )
        preferred.moveCenter(area.center())
        self.setGeometry(fit_rect(store.get("geometry"), preferred, framed=True))
        self.delayed = QTimer(self, interval=250, singleShot=True)
        self.delayed.timeout.connect(self.save_layout)
        self.draft_timer = QTimer(self, interval=280, singleShot=True)
        self.draft_timer.timeout.connect(self.refresh_nav)
        self.hover_timer = QTimer(self, interval=110)
        self.hover_timer.timeout.connect(self.hover)
        self.usage_timer = QTimer(self, interval=5 * 60_000)
        self.usage_timer.timeout.connect(self.refresh_usage)
        self.update_timer = QTimer(self, interval=6 * 60 * 60_000)
        self.update_timer.timeout.connect(self.check_update)
        self.make_layout()
        from windows.duck import DesktopDuck
        self.duck = DesktopDuck(self)
        self.cube = Cube(self)
        self.cube.refresh()
        self.tasks.started.connect(self.task_started)
        self.tasks.completed.connect(self.task_completed)
        self.tasks.warning.connect(lambda key, msg: self.toast(msg, self.find_parent(key)))
        self.tasks.tool.connect(self.workspace_call)
        self.shortcuts = []
        for k, fn in (
            ("Ctrl+N", self.new_chat),
            ("Ctrl+K", self.find),
            ("Ctrl+,", lambda: self.settings(self)),
            ("Ctrl+J", self.show_tasks),
            ("Ctrl+O", self.pick_folder),
            ("Ctrl+Shift+Space", self.toggle_cube),
            ("Ctrl+1", lambda: self.open_chat(self.panes[0].chat.key, 0)),
            ("Ctrl+2", lambda: self.show_side(1)),
            ("Ctrl+3", lambda: self.show_side(2)),
            ("Ctrl+Shift+V", lambda: self.voice_for(self.active_chat(), self.active_view())),
            ("Ctrl+Shift+S", lambda: self.export_chat(self.active_chat(), self)),
            ("Ctrl+Q", self.quit_desktop),
            ("Ctrl+Shift+J", lambda: self.automations.show(self)),
        ):
            shortcut = QShortcut(QKeySequence(k), self)
            shortcut.setContext(Qt.ApplicationShortcut)
            shortcut.activated.connect(lambda fn=fn: fn() if not self.modal_active() else None)
            self.shortcuts.append(shortcut)
        self.dragging_pane = None
        self.toast_widget = None
        # A process-wide Python filter forces Shiboken to wrap internal
        # WebEngine QObjects mid-construction. Observe only our own windows,
        # chrome and focus changes, including newly detached panes.
        self.installEventFilter(self)
        for pane in self.panes:
            for widget in (pane, pane.header, pane.title):
                widget.installEventFilter(self)
        QApplication.instance().focusChanged.connect(self.focus_changed)
        self.install_features()
        self.refresh_nav()
        self.apply_preferences()

    def make_layout(self):
        self.base = QSplitter(Qt.Horizontal)
        self.base.setChildrenCollapsible(False)
        self.base.setHandleWidth(1)
        self.base.setObjectName("desktop")
        self.setCentralWidget(self.base)
        self.sidebar = Sidebar(self)
        self.base.addWidget(self.sidebar)
        self.workspace = QSplitter(Qt.Horizontal)
        self.workspace.setHandleWidth(5)
        self.workspace.setChildrenCollapsible(False)
        self.base.addWidget(self.workspace)
        self.base.setStretchFactor(0, 0)
        self.base.setStretchFactor(1, 1)
        self.right = QSplitter(Qt.Vertical)
        self.right.setHandleWidth(7)
        self.right.setChildrenCollapsible(False)
        known = {c.id for c in self.store.chats()}
        ids = self.store.get("window_chats", [])
        for key in ids:
            try:
                chat = self.store.chat(key)
                if chat.project and not chat.archived:
                    known.add(key)
            except KeyError:
                pass
        self.store.prune_empty(set(ids))
        for i in range(3):
            key = ids[i] if i < len(ids) and ids[i] in known else self.store.create()
            pane = Pane(self, i, key)
            self.panes.append(pane)
            if i == 0:
                self.workspace.addWidget(pane)
                self.workspace.addWidget(self.right)
            else:
                pane.shown = self.store.get("side_" + str(i), False)
                self.right.addWidget(pane)
        self.sidebar_preferred = self.store.get("sidebar", True)
        self.sidebar.setVisible(self.sidebar_preferred)
        self.base.setSizes(self.store.get("base_sizes", [258, 980]))
        self.workspace.setSizes(self.store.get("workspace_sizes", [690, 410]))
        self.right.setSizes(self.store.get("side_sizes", [400, 400]))
        for splitter in [self.base, self.workspace, self.right]:
            splitter.splitterMoved.connect(lambda *_: self.schedule_layout())
        self.sync()
        self.panes[0].set_active(True)

    def start(self):
        if self.store.get("maximized", False):
            self.showMaximized()
        else:
            self.show()
        self.restore_side_windows()
        if not self.testing:
            self.automations.start()
        self.focus_pane(self.panes[0])
        if self.store.get("cube", False):
            self.toggle_cube()
        self.duck.sync_walk()
        if not self.testing:
            if self.store.get("check_updates", True):
                QTimer.singleShot(2600, self, lambda: self.check_update(None))
            self.update_timer.start()
            self.usage_timer.start()
            QTimer.singleShot(1600, self, self.refresh_usage)
        self.dwm()

    def restore_side_windows(self):
        for pane in self.panes[1:]:
            if self.store.get(f"detached_{pane.index}", False):
                self.undock(pane, restoring=True)
        self.sync()

    def reveal(self):
        if self.closing:
            return
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        if self.cube.enabled_mode:
            self.cube.show()
            self.cube.hold()
        else:
            self.set_workspace_visible(True, True)
        modal = QApplication.activeModalWidget()
        if modal:
            modal.raise_()
            modal.activateWindow()

    def dwm(self):
        if os.name != "nt":
            return
        import ctypes as c

        for window in [self, *[p for p in self.panes if p.detached]]:
            if window.isVisible():
                state = c.c_int(1)
                try:
                    c.windll.dwmapi.DwmSetWindowAttribute(
                        c.c_void_p(int(window.winId())), 20, c.byref(state), c.sizeof(state)
                    )
                except (OSError, AttributeError):
                    pass

    def focus_changed(self, old, current):
        if self.closing or not current:
            return
        for pane in self.panes:
            if pane.isAncestorOf(current) and self.focus_index != pane.index:
                self.focus_pane(pane)
                return

    def eventFilter(self, obj, e):
        if self.closing:
            return False
        if isinstance(obj, QWindow):
            if e.type() != QEvent.MouseButtonPress:
                return False
            owner = next((w for w in (self, *self.panes) if w.isWindow() and w.windowHandle() == obj), None)
            if owner is None:
                return False
            obj = owner.childAt(owner.mapFromGlobal(e.globalPosition().toPoint())) or owner
        elif e.type() == QEvent.Show and obj.isWindow() and obj.windowHandle():
            obj.windowHandle().installEventFilter(self)
        if (
            e.type() == QEvent.MouseButtonPress
            or e.type() == QEvent.FocusIn
            and e.reason() in (Qt.TabFocusReason, Qt.MouseFocusReason)
        ):
            for pane in self.panes:
                if obj is pane or pane.isAncestorOf(obj):
                    if (
                        self.overlay_sidebar
                        and not self.sidebar.isHidden()
                        and obj is not self.panes[0].sidebar_toggle
                        and e.type() == QEvent.MouseButtonPress
                    ):
                        self.toggle_sidebar()
                    if (
                        e.type() == QEvent.MouseButtonPress
                        and self.cube.enabled_mode
                        and not self.cube.pinned
                    ):
                        self.cube.hold()
                    if (
                        pane.index
                        and obj in (pane.title, pane.header)
                        and e.type() == QEvent.MouseButtonPress
                        and e.button() == Qt.LeftButton
                    ):
                        self.dragging_pane = (
                            pane,
                            e.globalPosition().toPoint(),
                            pane.mapToGlobal(QPoint(0, 0)),
                        )
                    if self.focus_index != pane.index or self.store.chat(pane.chat.key).unread:
                        self.focus_pane(pane)
                    break
        if self.dragging_pane:
            p, origin, top = self.dragging_pane
            if e.type() == QEvent.MouseMove and e.buttons() & Qt.LeftButton:
                delta = e.globalPosition().toPoint() - origin
                if delta.manhattanLength() > QApplication.startDragDistance():
                    if not p.detached:
                        self.undock(p)
                    p.move(top + delta)
                    return True
            elif e.type() == QEvent.MouseButtonRelease:
                self.dragging_pane = None
                if p.detached and (e.globalPosition().toPoint() - origin).manhattanLength() > 6:
                    if self.can_snap(p, e.globalPosition().toPoint()):
                        self.dock(p)
                    self.schedule_layout()
        if e.type() in (QEvent.Resize, QEvent.Move) and obj in (self, *self.panes):
            self.schedule_layout()
        if e.type() == QEvent.WindowActivate and obj in (self, *self.panes):
            QTimer.singleShot(0, self, self.mark_visible)
        return False

    def can_snap(self, p, mouse):
        dest = self.workspace.mapToGlobal(QPoint(self.workspace.width(), 0))
        return dest.y() - 10 <= mouse.y() <= dest.y() + self.workspace.height() + 10 and (
            abs(mouse.x() - dest.x()) < 56
            or abs(p.x() - dest.x()) < 30
            or (self.right.isVisible() and abs(p.x() - self.right.mapToGlobal(QPoint(0, 0)).x()) < 34)
        )

    def modal_active(self):
        app = QApplication.instance()
        return bool(
            app.activeModalWidget()
            or app.activePopupWidget()
            or any(w.isVisible() and isinstance(w, QDialog) for w in app.topLevelWidgets())
        )

    def hover(self):
        if not self.isVisible() or self.isMinimized():
            return
        pos = QCursor.pos()
        for pane in self.panes[1:]:
            if pane.isVisible():
                pane.update_mode(
                    pane.rect().contains(pane.mapFromGlobal(pos)) or bool(QApplication.activePopupWidget())
                )

    def schedule_layout(self):
        if not self.closing:
            self.delayed.start()

    def save_layout(self):
        s = self.store.set
        project = self.store.chat(self.panes[0].chat.key).project
        if project and self.store.get("remember_positions", True):
            from windows.layouts import geometry

            s("positions." + project, geometry(self))
        s("window_chats", [p.chat.key for p in self.panes])
        s("sidebar", self.sidebar_preferred)
        s("maximized", self.isMaximized())
        if not self.isMaximized() and not self.isMinimized():
            s("geometry", list(self.geometry().getRect()))
        for splitter, key in (
            (self.base, "base_sizes"),
            (self.workspace, "workspace_sizes"),
            (self.right, "side_sizes"),
        ):
            if splitter.count() == 2 and all(v > 0 for v in splitter.sizes()):
                s(key, splitter.sizes())
        for p in self.panes[1:]:
            s(f"side_{p.index}", p.shown)
            s(f"side_chat_{p.index}", p.is_chat())
            s(f"detached_{p.index}", p.detached)
            if p.detached and not p.isMinimized():
                s(self.frame_key(p), list(p.geometry().getRect()))

    def apply_preferences(self):
        alpha = self.store.get("opacity_main", 100) / 100 if self.cube.enabled_mode else 1
        self.setWindowOpacity(alpha)
        for p in self.panes[1:]:
            if p.detached:
                p.setWindowOpacity(self.store.get(f"opacity_{p.index}", 100) / 100)
        self.hover()

    def toggle_sidebar(self):
        self.sidebar.setVisible(self.sidebar.isHidden())
        self.present_update(self.update_release)
        if self.overlay_sidebar:
            self.sidebar.raise_()
        else:
            self.sidebar_preferred = not self.sidebar.isHidden()
        if not self.overlay_sidebar and not self.sidebar.isHidden():
            self.base.setSizes(self.store.get("base_sizes", [258, 980]))
        self.schedule_layout()

    def fit_sidebar(self):
        # On a small or scaled display, two chat columns and a permanently
        # docked sidebar need more room than the monitor. Preserve the
        # user's normal sidebar preference and splitter sizes on return.
        compact = (
            self.width() < 820
            and not self.expanded
            and any(p.shown and not p.detached for p in self.panes[1:])
        )
        if compact != self.overlay_sidebar:
            self.overlay_sidebar = compact
            if compact:
                self.sidebar.hide()
                self.sidebar.setParent(self)
            else:
                self.base.insertWidget(0, self.sidebar)
                self.base.setStretchFactor(0, 0)
                self.base.setStretchFactor(1, 1)
                self.sidebar.setVisible(self.sidebar_preferred)
                self.base.setSizes(self.store.get("base_sizes", [258, 980]))
            self.present_update(self.update_release)
        if compact:
            self.sidebar.setGeometry(0, 0, 258, self.height())
            self.sidebar.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "sidebar_preferred") and not self.closing:
            self.fit_sidebar()

    def toggle_cube(self):
        if self.cube.enabled_mode:
            self.cube.leave()
        else:
            self.cube.enter()
        self.store.set("cube", self.cube.enabled_mode)
        if self.voice and not self.voice.closed:
            self.voice.sync_character()
        self.panes[0].update_cube()
        self.apply_preferences()

    def set_workspace_visible(self, visible, activate=False):
        if visible:
            self.setAttribute(Qt.WA_ShowWithoutActivating, not activate)
            self.show()
            self.raise_()
        for p in self.panes[1:]:
            if p.detached and p.shown:
                p.setAttribute(Qt.WA_ShowWithoutActivating, not activate)
                p.setVisible(visible)
                if visible:
                    p.raise_()
        if not visible:
            self.hide()
        elif activate:
            self.activateWindow()
            self.mark_visible()
        if visible:
            self.dwm()

    def sync(self):
        self.fit_sidebar()
        connected = [p for p in self.panes[1:] if not p.detached and p.shown]
        self.panes[0].setVisible(not self.expanded)
        self.right.setVisible(bool(connected))
        for p in self.panes[1:]:
            if not p.detached:
                p.setVisible(p.shown and (not self.expanded or self.expanded is p))
            else:
                p.setVisible(p.shown and self.isVisible())
            p.refresh_title()
        self.panes[0].refresh_title()
        if any(p.shown for p in self.panes[1:]):
            self.hover_timer.start()
        else:
            self.hover_timer.stop()
        if hasattr(self, "cube"):
            self.cube.refresh()
        self.schedule_layout()

    def show_side(self, index, visible=None):
        if index == 0:
            return
        p = self.panes[index]
        p.shown = not p.shown if visible is None else visible
        if self.expanded:
            self.expanded.full = False
            self.expanded = None
        self.sync()
        if p.shown:
            if not p.detached:
                self.workspace.setSizes(self.store.get("workspace_sizes", [680, 425]))
                if all(side.shown for side in self.panes[1:]):
                    self.right.setSizes(self.store.get("side_sizes", [400, 400]))
            if self.cube.enabled_mode:
                self.cube.hold()
            self.focus_pane(p)
        elif self.focus_index == index:
            self.focus_pane(self.panes[0])

    def frame_key(self, p):
        return ("large_" if p.full else "small_") + str(p.index)

    def expand(self, p):
        if p.detached:
            self.store.set(self.frame_key(p), list(p.geometry().getRect()))
            p.full = not p.full
            area = p.screen().availableGeometry()
            default = QRect(p.geometry().topLeft(), p.geometry().size())
            default.setWidth(int(area.width() * 0.72) if p.full else 480)
            default.setHeight(int(area.height() * 0.81) if p.full else 420)
            p.setGeometry(fit_rect(self.store.get(self.frame_key(p)), default, framed=True))
        else:
            if self.expanded and self.expanded is not p:
                self.expanded.full = False
            p.full = not p.full
            self.expanded = p if p.full else None
        self.sync()
        self.focus_pane(p)

    def undock(self, p, restoring=False):
        if p.detached or not p.index:
            return
        if self.expanded:
            self.expanded.full = False
        self.expanded = None
        pos = p.mapToGlobal(QPoint(0, 0))
        p.full = False
        p.detached = True
        p.setParent(None, Qt.Window)
        p.setWindowIcon(self.windowIcon())
        default = QRect(pos.x() + 22, pos.y() + 16, max(p.width(), 430), max(310, p.height()))
        p.setGeometry(fit_rect(self.store.get(self.frame_key(p)), default, framed=True))
        self.sync()
        self.apply_preferences()
        if not restoring:
            self.focus_pane(p)
        self.dwm()

    def dock(self, p):
        if self.expanded:
            self.expanded.full = False
        self.expanded = None
        if p.detached:
            self.store.set(self.frame_key(p), list(p.geometry().getRect()))
            p.setWindowOpacity(1.0)
            p.setParent(self.right, Qt.Widget)
        p.full = p.detached = False
        self.right.insertWidget(p.index - 1, p)
        self.sync()
        self.workspace.setSizes([max(320, self.workspace.width() - 420), 420])
        self.right.setSizes([1, 1])
        self.focus_pane(p)
        self.schedule_layout()

    def focus_pane(self, p):
        self.focus_index = p.index
        for item in self.panes:
            item.set_active(item is p)
        self.mark_visible()
        self.refresh_nav()
        if not self.testing:
            self.refresh_usage()

    def active_pane(self):
        return self.panes[self.focus_index]

    def active_view(self):
        return self.active_pane().chat

    def active_chat(self):
        return self.active_view().key

    def find_parent(self, key):
        return next((p for p in self.panes if p.chat.key == key and p.isVisible()), self)

    def chat_visible(self, key):
        return any(
            p.isVisible()
            and not p.window().isMinimized()
            and p.window().isActiveWindow()
            and p.chat.key == key
            and p.is_chat()
            for p in self.panes
        )

    def mark_visible(self):
        if self.closing:
            return
        changed = False
        for pane in self.panes:
            key = pane.chat.key
            if self.chat_visible(key) and self.store.chat(key).unread:
                self.store.update(key, unread=False)
                changed = True
        if changed:
            self.refresh_nav()

    def refresh_nav(self):
        if self.closing:
            return
        self.sidebar.refresh()
        self.cube.refresh()
        for p in self.panes:
            p.refresh_title()
            if p.chat.key == self.store.home_id():
                p.chat.home.refresh_header()

    def refresh_visible(self):
        for pane in self.panes:
            self.chat_changed(pane.chat.key)
        self.refresh_nav()

    def chat_changed(self, key):
        for pane in self.panes:
            if pane.chat.key == key:
                pane.chat.last_rows = None
                pane.chat.refresh(key)
        self.refresh_nav()
        self.schedule_layout()

    def draft_changed(self, view):
        for pane in self.panes:
            if pane.chat is not view and pane.chat.key == view.key:
                pane.chat.refresh(view.key)
        if not self.store.chat(view.key).has_messages:
            self.draft_timer.start()

    def task_started(self, key):
        run = self.tasks.running[key]
        run.pane = next(
            (p.index for p in (self.active_pane(), *self.panes) if p.chat.key == key and p.isVisible()), 0
        )
        self.refresh_nav()
        self.schedule_layout()

    def nativeEvent(self, kind, message):
        duck = getattr(self, "duck", None)
        if duck and duck.watched is not None and kind == "windows_generic_MSG" and message:
            from ctypes import wintypes
            msg = wintypes.MSG.from_address(int(message))
            if msg.message in (0x0218, 0x02B1):
                duck.session_change(msg.message, msg.wParam)
        return super().nativeEvent(kind, message)

    def task_completed(self, key, turn, status):
        self.duck.finished(key, turn, status)
        self.refresh_nav()
        self.notify(key, status)
        if not self.testing:
            QTimer.singleShot(900, self, lambda: self.refresh_usage(True))

    def target(self, index=None):
        p = self.panes[index] if index is not None else self.active_pane()
        if self.expanded and self.expanded is not p and not p.detached:
            self.expand(self.expanded)
        if p.index and not p.shown:
            self.show_side(p.index, True)
        return p

    def open_chat(self, key, index=None):
        self.cube.hold()
        if self.overlay_sidebar and not self.sidebar.isHidden():
            self.toggle_sidebar()
        p = self.target(index)
        if p.index == 0:
            self.project_selected(key)
        if self.store.chat(key).archived:
            self.store.update(key, archived=False)
        p.open_chat(key)
        if p.detached:
            p.raise_()
            p.activateWindow()
        self.schedule_layout()

    def open_home(self):
        from windows.home import home_name
        self.open_chat(self.store.home(home_name()), 0)

    def new_chat(self, project="", index=None, model=None):
        p = self.target(index)
        key = self.store.create(project, model)
        self.open_chat(key, p.index)
        return key

    def choose_project(self, view):
        p = next(item for item in self.panes if item.chat is view)
        m = QMenu(view)
        action(m, "plus", t("Open folder…", "Открыть папку…"), lambda: self.pick_folder(p.index))
        for project in self.store.projects():
            action(m, "folder", project["title"], lambda key=project["id"]: self.move_draft(p, key))
        if self.store.chat(view.key).project:
            action(m, "close", t("No project", "Без проекта"), lambda: self.move_draft(p, ""))
        pop(view.badge if view.badge.isVisible() else view.plus, m)

    def pick_folder(self, index=None):
        p = self.target(index)
        folder = QFileDialog.getExistingDirectory(p, t("Project folder", "Папка проекта"))
        if not folder:
            return
        try:
            key = self.store.project(Path(folder))
            self.move_draft(p, key)
        except (OSError, ValueError) as exc:
            warn(p, exc)

    def move_draft(self, p, key):
        old = self.store.chat(p.chat.key)
        if old.project == key:
            p.show_page(p.chat)
            return
        if old.id != self.store.home_id() and not old.has_messages and not old.attachments and old.id not in self.tasks.running:
            if not p.index and old.project:
                from windows.layouts import geometry

                if self.store.get("remember_positions", True):
                    self.store.set("positions." + old.project, geometry(self))
            with self.store.db:
                self.store.db.execute("UPDATE chats SET project=?,full=0 WHERE id=?", (key or None, old.id))
            self.chat_changed(old.id)
            p.show_page(p.chat)
        else:
            self.new_chat(key, p.index, old.model)
        if key:
            self.duck.project()

    def tool_project(self, project, kind):
        found = next((c.id for c in self.store.chats() if c.project == project), None)
        key = found or self.store.create(project)
        if kind == "memory":
            self.memory(key, self)
        else:
            self.open_tool(kind, key=key)

    def open_tool(self, kind, **kw):
        index = self.focus_index or next((p.index for p in self.panes[1:] if p.shown), 1)
        owner = kw.pop("key", self.active_chat())
        return self.target(index).new_page(kind, key=owner, **kw)

    def find(self):
        if self.sidebar.isHidden():
            self.toggle_sidebar()
        self.sidebar.search()

    def history(self, parent):
        d = Sheet(parent, t("Conversations", "Диалоги"), 540, 520)
        search = QLineEdit()
        search.setPlaceholderText(t("Search titles and messages…", "Поиск по названиям и текстам…"))
        d.body.addWidget(search)
        results = QListWidget()
        d.body.addWidget(results, 1)

        def reload():
            results.clear()
            for archive in (False, True):
                for c in self.store.chats(search.text(), archive):
                    title = (t("Archive", "Архив") + "   ·   " if archive else "") + (
                        c.title or t("Draft", "Черновик")
                    )
                    results.addItem(title)
                    item = results.item(results.count() - 1)
                    item.setData(Qt.UserRole, c.id)
                    item.setIcon(icon("folder" if c.project else "chats"))

        search.textChanged.connect(reload)

        def select():
            if results.currentItem():
                self.open_chat(results.currentItem().data(Qt.UserRole))
                d.accept()

        d.buttons(t("Open", "Открыть"), select)
        results.itemDoubleClicked.connect(lambda *_: select())
        reload()
        d.show()
        search.setFocus()

    def archive(self, key):
        if key in self.tasks.running or key == self.store.home_id():
            return
        self.store.update(key, archived=True, full=False)
        for p in self.panes:
            if p.chat.key == key:
                p.chat.open(self.store.create())
        self.refresh_nav()

    def insert(self, key, value):
        chat = self.store.chat(key)
        self.store.update(key, draft=(chat.draft + "\n\n" if chat.draft.strip() else "") + value)
        self.chat_changed(key)

    def ready(self, key, parent):
        chat = self.store.chat(key)
        if chat.model.cloud and not self.store.get("consent", False):
            self.settings(parent, "providers", chat_key=key)
            return False
        return True

    def model_picker(self, key, parent):
        if key not in self.tasks.running:
            Picker(self, key, parent).show()

    def access(self, key, parent):
        chat = self.store.chat(key)
        if key in self.tasks.running:
            return
        if chat.full:
            self.store.update(key, full=False)
        else:
            if chat.model.provider not in ("codex", "claude"):
                self.toast(
                    t(
                        "Full access needs Codex or Claude Code.",
                        "Полный доступ доступен в Codex или Claude Code.",
                    ),
                    parent,
                )
                return
            if not self.ready(key, parent):
                return
            desc = t(
                "This assistant can run commands, use the network and change files anywhere your Windows user can. "
                "Access stays on for this chat across restarts until you turn it off or change the model.",
                "Помощник сможет выполнять команды, использовать сеть и изменять файлы везде, где есть доступ у вашей учётной записи Windows. "
                "Доступ сохранится для этого чата после перезапуска до отключения или смены модели.",
            )
            if not ask(
                parent,
                t("Grant full access for this chat?", "Разрешить полный доступ для этого чата?"),
                provider_name(chat.model.provider)
                + "   ·   "
                + (chat.title or t("New chat", "Новый чат"))
                + "\n\n"
                + desc,
                t("Allow", "Разрешить"),
            ):
                return
            if chat != self.store.chat(key) or key in self.tasks.running:
                return
            self.store.update(key, full=True)
        self.chat_changed(key)

    def provider_changing(self, provider, account):
        self.tasks.forget_models(provider, account)
        shared = self.store.get("phone.shared", {})
        bot = self.telegram.basic().get("shared", {})
        for chat in self.store.chats():
            if (chat.model.provider, chat.model.account) == (provider, account):
                if chat.id in shared:
                    self.companion.share(chat, False)
                if chat.id in bot:
                    self.telegram.share(chat, False)
        if provider == "claude":
            for key in list(self.tasks.renewals.pending):
                self.tasks.renewals.cancel(key)
        for key, pipe in list(self.tasks.bridges.items()):
            if pipe.account == account and not pipe.pending:
                self.tasks.bridges.pop(key).dispose()
        with self.store.db:
            for r in self.store.db.execute("SELECT id FROM chats WHERE full=1").fetchall():
                model = self.store.chat(r["id"]).model
                if (model.provider, model.account) == (provider, account):
                    self.store.update(r["id"], full=False)
        self.refresh_visible()

    def limits(self, parent):
        Limits(parent, self, self.store.chat(self.active_chat()).model).show()

    def clear_usage(self):
        self.usage.clear()
        self.sidebar.update_quota()

    def usage_received(self, origin, data):
        self.usage[tuple(origin)] = data
        self.sidebar.update_quota()

    def refresh_usage(self, force=False):
        if self.closing or self.testing or not self.store.get("consent", False):
            return
        model = self.store.chat(self.active_chat()).model
        origin = source(model)
        if origin in self.pending_usage or origin[0] not in ("codex", "claude"):
            return
        if not force and time.time() - self.usage.get(origin, {}).get("checked_at", 0) < 150:
            return
        self.pending_usage.add(origin)

        def ready(data, error):
            self.pending_usage.discard(origin)
            if self.closing or not self.store.get("consent", False):
                return
            self.usage_received(origin, data or {"checked_at": time.time()})

        self.tasks.service(
            "account_limits" if origin[0] == "codex" else "claude_metadata", {}, ready, account=origin[1]
        )

    def toast(self, value, parent=None):
        if self.closing:
            return
        owner = parent.window() if parent is not None and isValid(parent) else self
        if self.toast_widget is not None and isValid(self.toast_widget):
            self.toast_widget.hide()
            self.toast_widget.deleteLater()
        w, l = panel("toast", margin=(14, 10, 10, 10), row=True, gap=9)
        self.toast_widget = w
        w.setParent(owner)
        msg = text(str(value)[:620], 13, TEXT, wrap=True)
        msg.setMaximumWidth(max(160, min(445, owner.width() - 85)))
        l.addWidget(msg)
        l.addWidget(button("close", t("Dismiss", "Скрыть"), w.hide, size=23, pixels=13))
        w.adjustSize()
        w.move(max(5, (owner.width() - w.width()) // 2), 14)
        w.show()
        w.raise_()
        QTimer.singleShot(6500, w, w.hide)

    def quit_desktop(self):
        self.quitting = True
        try:
            self.close()
        finally:
            self.quitting = False

    def closeEvent(self, e):
        if self.closing:
            e.accept()
            return
        if (not self.quitting and self.tray and self.automations.enabled
                and self.store.get("automation_tray", False) and not self.maintenance):
            self.stop_voice()
            self.set_workspace_visible(False)
            self.cube.hide()
            e.ignore()
            return
        if self.automations.active:
            self.toast(t("Wait for the automation or stop it before quitting.",
                         "Дождитесь автоматизации или остановите её перед выходом."))
            e.ignore()
            return
        if self.studio.running:
            self.toast(t("Wait for Studio or stop it before quitting.",
                         "Дождитесь работы студии или остановите её перед выходом."))
            e.ignore()
            return
        if self.tasks.busy:
            self.toast(
                t(
                    "Tasks are still running. Stop them or wait before quitting.",
                    "Задачи ещё идут. Остановите их или дождитесь завершения перед выходом.",
                )
            )
            e.ignore()
            return
        if self.downloads.running and not ask(
            self, t("Cancel active downloads?", "Отменить текущие загрузки?"),
            t("Closing will interrupt these files.", "При выходе загрузка файлов прервётся."),
            t("Cancel downloads and quit", "Отменить загрузки и выйти"),
        ):
            e.ignore()
            return
        if not self.can_exit():
            e.ignore()
            return
        self.closing = True
        for key in list(self.downloads.running):
            self.downloads.cancel(key)
        self.delayed.stop()
        self.draft_timer.stop()
        self.hover_timer.stop()
        self.usage_timer.stop()
        self.update_timer.stop()
        QApplication.instance().focusChanged.disconnect(self.focus_changed)
        self.save_layout()
        self.duck.stop()
        self.studio.shutdown()
        self.automations.shutdown()
        self.finish_features()
        self.cube.hide()
        self.cube.ticker.stop()
        for p in self.panes:
            p.shutdown()
            if p.detached:
                p.close()
        self.tasks.close()
        e.accept()
        if not self.testing:
            QApplication.instance().quit()
