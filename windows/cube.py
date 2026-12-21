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
)
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from windows import appearance
from windows.design import BLUE, GOLD, INK, MINT, TEXT, action, button, icon, pop
from windows.hints import describe, hints
from windows.language import t
from windows.orbit import draw
from windows.panes import fit_rect, side_action


class Cube(QWidget):
    def __init__(self, host):
        super().__init__(
            None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
        )
        self.host = host
        self.setObjectName("floatingCube")
        self.tips = hints()
        self.installEventFilter(self.tips)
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
                (
                    "window",
                    t("Return to normal window", "Вернуться в обычное окно"),
                    host.toggle_cube,
                    72,
                    76,
                ),
                ("tasks", t("Show tasks and replies", "Показать задачи и ответы"), host.show_tasks, 0, 76),
            ]
        ):
            b = button(name, caption, fn, size=33, color=MINT if i == 2 else TEXT, pixels=19)
            b.setParent(self)
            b.setObjectName("orbitAction")
            b.move(x, y)
            b.hide()
            self.controls.append(b)
        self.call_controls = []
        for i, (name, caption, method, color) in enumerate(
            (
                ("expand", t("Expand conversation", "Развернуть разговор"), "restore", TEXT),
                ("mic", t("Mute microphone", "Выключить микрофон"), "mute", MINT),
                ("hangup", t("End conversation", "Завершить разговор"), "close", "#ff8992"),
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
            b.setObjectName(("orbitAction", "orbitMic", "orbitEnd")[i])
            if method == "close":
                b.setToolTip(
                    t(
                        "End conversation\nChat tasks keep running",
                        "Завершить разговор\nЗадачи в чате продолжат выполняться",
                    )
                )
            b.move(2 + 37 * i, 76)
            b.hide()
            self.call_controls.append(b)
        self.reply_sound = button("replySpeaker", t("Mute replies", "Выключить звук ответов"),
                                  lambda: self.folded and self.folded.toggle_replies(),
                                  size=26, color=TEXT, pixels=16)
        self.reply_sound.setParent(self)
        self.reply_sound.setObjectName("orbitAction")
        self.reply_sound.move(56, 80)
        self.reply_sound.hide()
        self.setFixedSize(111, 112)
        self.stop_video = button("stop", t("Stop sharing", "Остановить показ"),
                                 self.stop_sharing, size=29, color="#1d1920", pixels=16)
        self.stop_video.setParent(self)
        self.stop_video.setStyleSheet("QPushButton{background:#ffaf56;border:1px solid #ffe0b0;"
                                      "border-radius:14px}QPushButton:hover{background:#ffd291}")
        self.stop_video.move(80, 1)
        self.stop_video.hide()
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self.menu)
        self.ticker = QTimer(self, interval=55)
        self.ticker.timeout.connect(self.watch)
        self.area = QRect(35, 0, 76, 76)
        self.picture = None
        self.duck_badges = None
        self.picture_failed = False
        self.host.duck.changed.connect(self.sync_character)
        self.sync_character()

    def sync_character(self):
        guest = self.host.duck
        if guest.on_desktop and not self.picture and not self.picture_failed and self.isVisible():
            try:
                from windows.duck import DuckBadges, DuckPicture
                self.picture = DuckPicture(guest, compact=True, parent=self)
                self.picture.broken.connect(self.duck_fallback)
                self.duck_badges = DuckBadges(self)
            except (OSError, RuntimeError, ImportError, ValueError):
                self.duck_fallback()
        if self.picture:
            if guest.on_desktop and not self.picture_failed:
                self.picture.setGeometry(self.area)
                self.picture.lower()
                self.picture.show()
                self.duck_badges.show()
                self.duck_badges.raise_()
                self.stop_video.raise_()
            else:
                self.picture.hide()
                self.duck_badges.hide()
        self.setAccessibleName(t("Proto-Mind Duck", "Уточка Proto-Mind") if guest.on_desktop else
                               t("Proto-Mind cube","Куб Proto-Mind"))
        self.describe_core()
        self.update()

    def duck_fallback(self):
        self.picture_failed = True
        if self.picture:
            self.picture.hide()
        if self.duck_badges:
            self.duck_badges.hide()
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        self.sync_character()

    def character_menu(self, menu):
        guest = self.host.duck
        if not guest.walking:
            action(menu, "orbit", t("Use cube", "Вернуть куб") if guest.style == "duck" else t("Use Duck","Позвать Уточку"),
                   lambda: guest.set_style("cube" if guest.style=="duck" else "duck"))
        action(menu, "duck", t("End Duck’s walk", "Завершить прогулку") if guest.walking
               else t("Let Duck roam", "Отпустить Уточку гулять"),
               lambda: guest.set_walking(not guest.walking))
        if guest.walking:
            action(menu, "schedule", t("Idle strolls", "Самостоятельные прогулки"),
                   lambda: guest.set_wander(not guest.wander), checked=guest.wander, enabled=not guest.reduced)
            if guest.visitor is not None:
                action(menu, "pin", t("Duck is visiting ", "Уточка сейчас на ") + guest.visitor,
                       lambda: None, enabled=False)
            else:
                action(menu, "pin", t("Call Duck to cube", "Позвать к кубику"), guest.recall)
        if not guest.present:
            return
        action(menu, "chat", t("Home chat","Главный чат"), self.host.open_home)
        action(menu, "pin", t("Wake Duck","Разбудить") if guest.resting else t("Let Duck sleep","Уложить спать"), guest.nap)
        menu.addMenu(guest.gesture_menu(menu))
        action(menu, "schedule", t("One more project · 03:00","Ещё один проект · 03:00"), lambda:guest.action("night"))

    def menu(self, position):
        self.tips.track_cube(self, None)
        m = QMenu(self)
        self.character_menu(m)
        self.host.reply_sound_action(m)
        if self.host.update_release:
            label = t("Update", "Обновить") + " · " + self.host.update_release.version
            action(m, "download", label, self.update_app, color=MINT)
        action(m, "tasks", t("Tasks and replies", "Задачи и ответы"), self.host.show_tasks)
        if hasattr(self.host, "automations"):
            action(m, "schedule", t("Automations", "Автоматизации"), self.host.open_automations)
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

    def stop_sharing(self):
        screen = getattr(self.folded or getattr(self.host, "voice", None), "screen_card", None)
        if screen and screen.sharing:
            screen.stop()

    def sync_controls(self):
        screen = getattr(self.folded or getattr(self.host, "voice", None), "screen_card", None)
        self.stop_video.setVisible(bool(screen and screen.sharing))
        # In classic mode there are no side buttons to the left of the voice orb.
        self.area.moveLeft(18 if self.folded and not self.enabled_mode else 35)
        if self.picture:
            self.picture.setGeometry(self.area)
            if self.duck_badges: self.duck_badges.update()
        for i, ctl in enumerate(self.controls):
            ctl.setVisible(self.enabled_mode and self.hovered and (i < 2 or not self.folded))
        live_call = bool(self.folded and not self.folded.local)
        self.reply_sound.setVisible(live_call)
        if live_call:
            quiet = self.folded.replies_muted
            describe(self.reply_sound, self.folded.reply_action())
            self.reply_sound.setIcon(icon("replySilent" if quiet else "replySpeaker", GOLD if quiet else TEXT, 16))
            self.reply_sound.setEnabled(self.folded.reply_button.isEnabled())
        for i, ctl in enumerate(self.call_controls):
            if live_call:
                ctl.setFixedSize(26, 26)
                ctl.move((0, 28, 84)[i], 80)
            else:
                ctl.setFixedSize(33, 33)
                ctl.move(2 + 37 * i, 76)
            ctl.setVisible(self.folded is not None)
        for ctl in (*self.call_controls, self.reply_sound):
            if ctl.property("liveControl") != live_call:
                ctl.setProperty("liveControl", live_call)
                ctl.style().polish(ctl)
        for i, ctl in enumerate(self.controls[:2], 1):
            shown = self.host.panes[i].shown
            describe(ctl, side_action(i, shown))
            ctl.setIcon(icon("side" + str(i), MINT if shown else TEXT, 19))
        describe(
            self.controls[2],
            t("Show voice conversation", "Открыть разговор")
            if self.voice_busy
            else t("Start voice conversation", "Начать голосовой разговор"),
        )
        armed = getattr(self.host, "quiet_next_live", False)
        self.controls[2].setIcon(icon("replySilent" if armed else "audio", GOLD if armed else MINT, 19))
        if armed:
            describe(self.controls[2], t("Mute replies for the next call", "Следующий звонок без звука"))
        self.describe_core()
        if self.folded:
            muted = self.folded.muted
            mic = self.call_controls[1]
            hint = (
                t("Unmute microphone", "Включить микрофон")
                if muted
                else t("Mute microphone", "Выключить микрофон")
            )
            if not self.folded.mic.isEnabled():
                hint = t("Microphone unavailable", "Микрофон пока недоступен")
            describe(mic, hint)
            mic.setEnabled(self.folded.mic.isEnabled())
            mic.setIcon(icon("mute" if muted else "mic", GOLD if muted else MINT, 18))
            if mic.property("muted") != muted:
                mic.setProperty("muted", muted)
                mic.style().polish(mic)
            expand = self.call_controls[0]
            describe(
                expand,
                t("Review the phrase", "Развернуть и проверить фразу")
                if self.folded.pending
                else t("Expand conversation", "Развернуть разговор"),
            )
            expand.setIcon(icon("expand", MINT if self.folded.pending else TEXT, 18))

    def describe_core(self):
        if self.folded and not self.enabled_mode:
            action = t("Click to expand the conversation", "Нажмите, чтобы развернуть разговор")
        elif self.pinned:
            action = t("Click to hide the workspace", "Нажмите, чтобы скрыть окна")
        else:
            action = t("Click to keep the workspace open", "Нажмите, чтобы закрепить окна")
        if self.folded:
            status = self.folded.title.text() or t("Voice conversation", "Голосовой разговор")
            self.setToolTip(status + "\n" + action)
        elif self.host.duck.on_desktop:
            if self.host.duck.resting:
                action = t("Click to wake Duck", "Нажмите, чтобы разбудить Уточку")
            self.setToolTip(action + "\n" + t("Right-click for Duck antics", "Правая кнопка мыши — «Утиные дела»"))
        else:
            self.setToolTip(action + "\n" + t("Drag to move the cube", "Потяните, чтобы переместить куб"))

    def moveEvent(self, event):
        super().moveEvent(event)
        if hasattr(self,"host"):
            self.host.duck.position_bubble()

    def hideEvent(self, event):
        self.host.duck.clear_bubble()
        self.tips.track_cube(self, None)
        super().hideEvent(event)

    def hold(self):
        if self.enabled_mode:
            self.pinned = True
            self.describe_core()
            self.host.set_workspace_visible(True, True)
            self.raise_()
            self.update()

    def pin(self):
        if not self.enabled_mode:
            if self.folded:
                self.folded.restore()
            return
        self.pinned = not self.pinned
        self.describe_core()
        self.host.set_workspace_visible(self.pinned, self.pinned)
        self.suppress = not self.pinned
        self.raise_()
        self.update()

    def refresh(self):
        automations = getattr(self.host, "automations", None)
        self.active_tasks = len(self.host.tasks.running) + int(bool(automations and automations.active))
        self.unread = self.host.store.db.execute(
            "SELECT count(*) FROM chats WHERE unread=1 AND archived=0"
        ).fetchone()[0]
        self.unread += automations.unread if automations else 0
        self.voice_busy = self.host.voice_active()
        self.sync_controls()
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
        target = None
        if (
            self.drag is None
            and self.isVisible()
            and self.rect().contains(mouse)
            and not QApplication.activePopupWidget()
            and not QApplication.activeModalWidget()
        ):
            target = self.childAt(mouse)
            if not target and self.area.contains(mouse):
                target = self
        self.tips.track_cube(self, target)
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
        if self.picture and self.picture.isVisible() and not self.picture_failed:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(10, 20, 30, 1))
            p.drawEllipse(rect)
            self.duck_badges.update()
            p.end()
            return
        if (self.folded and not self.host.duck.walking) or self.host.duck.style == "sphere":
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#0b1323"))
            p.drawEllipse(rect)
            panel = self.folded or getattr(self.host, "voice", None)
            tick = time.monotonic()
            if panel and self.host.voice_active():
                orb = panel.orb
                level = orb.level * max(0, 1 - max(tick - orb.stamp - 0.075, 0) * 5)
                draw(p, QRectF(self.area), panel.phase, tick % 24000, level)
            else:
                draw(p, QRectF(self.area), "connecting", tick % 24000, 0)
        else:
            p.drawImage(rect, appearance.artwork("cube", appearance.CURRENT))
        self.paint_badges(p)
        p.end()

    def paint_badges(self, p):
        if self.active_tasks or (self.voice_busy and not self.folded):
            p.setPen(QPen(QColor(appearance.accent()), 2.2, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(
                QRectF(self.area).adjusted(2, 2, -2, -2), int((-time.monotonic() * 250 % 360) * 16), 115 * 16
            )
        elif self.pinned:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(appearance.accent()))
            p.drawRoundedRect(QRectF(62, 70, 22, 3), 1.5, 1.5)
        for count, y, color in ((self.unread, 3, appearance.accent()), (self.active_tasks, 49, BLUE)):
            if not count:
                continue
            p.setPen(QPen(QColor(INK), 1.5))
            p.setBrush(QColor(color))
            bubble = QRectF(self.area.right() - 24, y, 23, 23)
            p.drawEllipse(bubble)
            font = p.font()
            font.setBold(True)
            font.setPixelSize(11)
            p.setFont(font)
            p.drawText(bubble, Qt.AlignCenter, str(count) if count < 10 else "9+")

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
                if self.host.duck.on_desktop and not self.folded:
                    self.host.duck.pat()
                elif self.host.duck.walk and self.host.duck.resting:
                    self.host.duck.action("idle", False)
                self.pin()
