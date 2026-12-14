"""Floating switcher. Visibility is one decision for all of the workspace windows."""

from __future__ import annotations

import time

from PySide6.QtCore import QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QCursor,
    QGuiApplication,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from windows.design import BLUE, GOLD, ICON, INK, MINT, TEXT, action, button, icon, pop
from windows.language import t
from windows.orbit import draw
from windows.panes import fit_rect


class Cube(QWidget):
    def __init__(self, host):
        super().__init__(
            None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
        )
        self.host = host
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAccessibleName(t("Proto-Mind cube", "Куб Proto-Mind"))
        self.setMouseTracking(True)
        self.setCursor(Qt.OpenHandCursor)
        self.enabled_mode = False
        self.pinned = False
        self.drag = None
        self.moved = False
        self.hovered = False
        self.until = 0
        self.mark = QPixmap(ICON)
        self.controls = []
        self.active_tasks = 0
        self.unread = 0
        self.voice_busy = False
        self.folded = None
        for i, (name, caption, fn, x, y) in enumerate(
            [
                ("side1", t("Top window", "Верхнее окно"), lambda: host.show_side(1), 0, 4),
                ("side2", t("Bottom window", "Нижнее окно"), lambda: host.show_side(2), 0, 40),
                (
                    "audio",
                    t("Voice conversation", "Голосовой режим"),
                    lambda: host.voice_for(host.active_chat(), host.active_view()),
                    36,
                    76,
                ),
                ("sidebar", t("Normal mode", "Обычный режим"), host.toggle_cube, 72, 76),
                ("tasks", t("Tasks and replies", "Задачи и ответы"), host.show_tasks, 0, 76),
            ]
        ):
            b = button(name, caption, fn, size=33, color=MINT if i == 2 else TEXT, pixels=17)
            b.setParent(self)
            b.setStyleSheet(
                "QPushButton{background:#21282f; border:1px solid #3b454e; border-radius:16px;}"
                "QPushButton:hover{background:#34595b;border-color:#75dcd0;}"
                "QPushButton:pressed{background:#43666d;}"
            )
            b.move(x, y)
            b.hide()
            self.controls.append(b)
        self.call_controls = []
        for i, (name, caption, method, color) in enumerate(
            (
                ("expand", t("Expand conversation", "Развернуть разговор"), "restore", TEXT),
                ("mic", t("Mute microphone", "Выключить микрофон"), "mute", MINT),
                ("hangup", t("End conversation", "Завершить разговор"), "close", "#ff6574"),
            )
        ):
            b = button(
                name,
                caption,
                lambda fn=method: self.folded and getattr(self.folded, fn)(),
                size=33,
                color=color,
                pixels=18,
            )
            b.setParent(self)
            b.setStyleSheet(self.controls[0].styleSheet())
            b.move(2 + 37 * i, 76)
            b.hide()
            self.call_controls.append(b)
        self.setFixedSize(111, 112)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self.menu)
        self.ticker = QTimer(self, interval=55)
        self.ticker.timeout.connect(self.watch)
        self.area = QRect(35, 0, 76, 76)

    def menu(self, position):
        m = QMenu(self)
        if self.host.update_release:
            label = t("Update", "Обновить") + " · " + self.host.update_release.version
            action(m, "download", label, self.update_app, color=MINT)
        action(m, "tasks", t("Tasks and replies", "Задачи и ответы"), self.host.show_tasks)
        action(m, "record", t("Show Me · Record or open", "Покажи мне · Записать или открыть"), self.capture)
        if self.enabled_mode:
            action(m, "pin", t("Keep open", "Оставить открытым"), self.pin, checked=self.pinned)
            action(m, "sidebar", t("Normal mode", "Обычный режим"), self.host.toggle_cube)
        action(m, "settings", t("Settings", "Настройки"), lambda: self.host.settings(self.host))
        action(m, "close", t("Quit Proto-Mind", "Выйти из Proto-Mind"), self.host.close)
        pop(self, m)

    def update_app(self):
        self.hold()
        self.host.update_app(self.host)

    def capture(self):
        self.hold()
        self.host.media(self.host.active_chat(), self.host.active_view())

    def position_core(self):
        area = (self.host.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        preferred = fit_rect(
            self.host.store.get("cube_pos"), QRect(area.right() - 132, area.center().y() - 55, 111, 112)
        )
        self.move(preferred.topLeft())

    def enter(self):
        if not self.folded:
            self.position_core()
        self.enabled_mode = True
        self.pinned = False
        self.host.set_workspace_visible(False)
        self.sync_controls()
        self.show()
        self.raise_()
        self.ticker.start()

    def leave(self):
        self.enabled_mode = False
        self.pinned = False
        self.sync_controls()
        if not self.folded:
            self.hide()
            self.ticker.stop()
        self.host.set_workspace_visible(True, True)
        if self.folded:
            self.raise_()

    def fold_voice(self, panel):
        if not self.enabled_mode:
            self.position_core()
        self.folded = panel
        self.sync_controls()
        self.show()
        self.raise_()
        self.ticker.start()
        self.update()

    def release_voice(self, panel):
        if self.folded is not panel:
            return
        self.folded = None
        if not self.enabled_mode:
            self.hide()
            self.ticker.stop()
            self.hovered = False
        self.sync_controls()
        self.update()

    def sync_controls(self):
        for i, ctl in enumerate(self.controls):
            ctl.setVisible(self.enabled_mode and self.hovered and (i < 2 or not self.folded))
        for ctl in self.call_controls:
            ctl.setVisible(self.folded is not None)
        if self.folded:
            muted = self.folded.muted
            mic = self.call_controls[1]
            hint = t("Unmute", "Включить микрофон") if muted else t("Mute microphone", "Выключить микрофон")
            mic.setToolTip(hint)
            mic.setAccessibleName(hint)
            mic.setEnabled(self.folded.mic.isEnabled())
            mic.setIcon(icon("mute" if muted else "mic", GOLD if muted else MINT, 18))
            self.call_controls[0].setIcon(icon("expand", MINT if self.folded.pending else TEXT, 18))
            self.setToolTip(self.folded.title.text())
        else:
            self.setToolTip("")

    def hold(self):
        if self.enabled_mode:
            self.pinned = True
            self.host.set_workspace_visible(True, True)
            self.raise_()
            self.update()

    def pin(self):
        if not self.enabled_mode:
            if self.folded:
                self.folded.restore()
            return
        self.pinned = not self.pinned
        self.host.set_workspace_visible(self.pinned, self.pinned)
        self.suppress = not self.pinned
        self.raise_()
        self.update()

    def refresh(self):
        self.active_tasks = len(self.host.tasks.running)
        self.unread = self.host.store.db.execute(
            "SELECT count(*) FROM chats WHERE unread=1 AND archived=0"
        ).fetchone()[0]
        self.voice_busy = self.host.voice_active()
        self.sync_controls()
        for i in (1, 2):
            self.controls[i - 1].setIcon(icon("side" + str(i), MINT if self.host.panes[i].shown else TEXT))
        self.update()

    def watch(self):
        mouse = self.mapFromGlobal(QCursor.pos())
        over = self.area.contains(mouse) or self.hovered and self.rect().contains(mouse)
        if self.drag is not None:
            over = True
        if over != self.hovered:
            self.hovered = over
            if not over:
                self.suppress = False
            self.sync_controls()
            self.update()
        if over:
            self.until = time.monotonic() + 0.23
        if self.enabled_mode and not self.pinned:
            if over and not getattr(self, "suppress", False) and not self.host.isVisible():
                self.host.set_workspace_visible(True)
                self.raise_()
            elif (
                not over
                and time.monotonic() >= self.until
                and self.host.isVisible()
                and not self.host.modal_active()
            ):
                self.host.set_workspace_visible(False)
        if (
            self.active_tasks
            or (self.voice_busy and not self.folded)
            or (self.folded and self.folded.phase != "paused")
        ):
            self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        rect = QRectF(self.area).adjusted(5, 5, -5, -5)
        if self.folded:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#0b1323"))
            p.drawEllipse(rect)
            orb = self.folded.orb
            tick = time.monotonic()
            level = orb.level * max(0, 1 - max(tick - orb.stamp - 0.075, 0) * 5)
            draw(p, QRectF(self.area), self.folded.phase, tick % 24000, level)
        else:
            p.drawPixmap(rect, self.mark, QRectF(self.mark.rect()))
        if self.active_tasks or (self.voice_busy and not self.folded):
            p.setPen(QPen(QColor(MINT), 2.2, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(
                QRectF(self.area).adjusted(2, 2, -2, -2), int((-time.monotonic() * 250 % 360) * 16), 115 * 16
            )
        elif self.pinned:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(MINT))
            p.drawRoundedRect(QRectF(62, 70, 22, 3), 1.5, 1.5)
        for count, y, color in ((self.unread, 3, MINT), (self.active_tasks, 49, BLUE)):
            if not count:
                continue
            p.setPen(QPen(QColor(INK), 1.5))
            p.setBrush(QColor(color))
            bubble = QRectF(86, y, 23, 23)
            p.drawEllipse(bubble)
            font = p.font()
            font.setBold(True)
            font.setPixelSize(11)
            p.setFont(font)
            p.drawText(bubble, Qt.AlignCenter, str(count) if count < 10 else "9+")
        p.end()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.area.contains(e.position().toPoint()):
            self.drag = (e.globalPosition().toPoint(), self.pos())
            self.moved = False
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        if self.drag:
            delta = e.globalPosition().toPoint() - self.drag[0]
            if self.moved or delta.manhattanLength() > QApplication.startDragDistance():
                self.moved = True
                self.move(self.drag[1] + delta)

    def mouseReleaseEvent(self, e):
        if self.drag and e.button() == Qt.LeftButton:
            self.setCursor(Qt.OpenHandCursor)
            self.drag = None
            if self.moved:
                self.move(fit_rect(None, self.geometry()).topLeft())
                self.host.store.set("cube_pos", list(self.geometry().getRect()))
            else:
                self.pin()
