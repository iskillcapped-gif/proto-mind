"""Optional desktop character and read-only pose samples for an approved PM Remote device."""

from __future__ import annotations

import json
import math
import os
import time
from datetime import datetime

from PySide6.QtCore import QObject, QPoint, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from windows import language
from windows.bridge import ROOT
from windows.design import SOFT, text
from windows.language import t

STYLES = ("cube", "sphere", "duck")
SOUNDS = ("silent", "chirp", "voice")


def unit(value):
    return round(min(1, max(-1, value)), 3) if math.isfinite(value) else 0.0


def screen_gaze(seat, u, v):
    x, y = min(1, max(0, u)), min(1, max(0, v))
    if seat == "left":
        return 0.15 + x * 0.85, (y - 0.5) * 2
    if seat == "right":
        return -0.15 - (1 - x) * 0.85, (y - 0.5) * 2
    return (x - 0.5) * 2, 0.14 + y * 0.86 if seat == "above" else -0.14 - (1 - y) * 0.86


def idle_seconds():
    """Only the duration, never which keys were used or which window has focus."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    info = (wintypes.DWORD * 2)(8, 0)
    if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return ((ctypes.windll.kernel32.GetTickCount() - info[1]) & 0xFFFFFFFF) / 1000
    return None


class Behavior:
    def __init__(self, now):
        self.rested = now
        self.forced = False
        self.event = 0
        self.special = None
        self.until = self.signal = None

    def action(self, mood, now):
        self.event = (self.event + 1) & 0x7FFFFFFF
        self.rested = now
        self.forced = mood in ("night", "sleeping")
        self.special = mood
        self.until = now + {
            "night": 10.1,
            "happy": 1.6,
            "limit": 4.8,
            "error": 3.3,
        }.get(mood, 0)

    def pose(
        self,
        now,
        gaze,
        moved,
        *,
        voice=None,
        volume=0,
        jobs=0,
        waiting=False,
        idle=None,
    ):
        important = voice or ("waiting" if waiting else "working" if jobs else None)
        if moved or important:
            self.rested = now
        if idle is not None and idle >= 0:
            self.rested = max(self.rested, now - idle)
        if important and important != self.signal:
            self.forced = False
            if self.special == "night" or voice == "speaking" or waiting:
                self.special = None
        self.signal = important
        if self.until is not None and now >= self.until:
            self.special = None
        quiet = now - self.rested
        mood = (
            "waiting"
            if waiting
            else self.special
            or ("sleeping" if self.forced else important)
            or ("sleeping" if quiet >= 16 else "sleepy" if quiet >= 7 else "idle")
        )
        if voice and voice != "muted":
            mood = voice
        return dict(
            version=1,
            x=unit(gaze[0]),
            y=unit(gaze[1]),
            mood=mood,
            level=max(0, unit(volume)) if mood in ("speaking", "listening") else 0,
            jobs=min(9, max(0, jobs)),
            event=self.event,
        )


class DuckBubble(QLabel):
    """Paint the pale backing explicitly: translucent top-level QLabel styles can skip it."""

    def paintEvent(self, event):
        from PySide6.QtGui import QPainter

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#eaf4ff"))
        p.drawRoundedRect(self.rect(), 14, 14)
        p.end()
        super().paintEvent(event)


class DesktopDuck(QObject):
    changed = Signal()

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.store = host.store
        self.style = self.store.get("duck.style", "cube")
        self.sound = self.store.get("duck.sound", "silent")
        if self.style not in STYLES:
            self.style = "cube"
        if self.sound not in SOUNDS:
            self.sound = "silent"
        self.bedtime = self.store.get("duck.bedtime", True)
        self.reduced = self.store.get("duck.reduced", False) is True
        self.behavior = Behavior(time.monotonic())
        self.resting = False
        self.visitor = None
        self.pointer = None
        self.speaker = None
        self.chime = None
        self.last_sound = -100
        self.last_wait = False
        self.reader_stamp = -100.0
        self.reader_peak = 0.0
        self.last_voice = None
        self.closed = False
        self.locked = False
        self.watched = None
        self.message = None
        self.show_later = QTimer(self, interval=2400, singleShot=True)
        self.show_later.timeout.connect(self.show_bubble)
        self.hide_later = QTimer(self, interval=5800, singleShot=True)
        self.hide_later.timeout.connect(self.clear_bubble)
        self.pending = QTimer(self, interval=2450, singleShot=True)
        self.pending.timeout.connect(lambda: self.announce("night"))
        self.touch = None
        self.next_query = 0
        self.waiting = False
        self.idle = None
        host.tasks.duck_active = lambda: self.present

    @property
    def present(self):
        return self.style == "duck" or self.visitor is not None

    @property
    def on_desktop(self):
        return self.style == "duck" and self.visitor is None

    def set_style(self, value):
        if value in STYLES and value != self.style:
            self.store.set("duck.style", value)
            self.style = value
            self.silence()
            self.action("idle", False)

    def set_sound(self, value):
        if value in SOUNDS:
            self.store.set("duck.sound", value)
            self.sound = value
            self.silence()

    def set_bedtime(self, value):
        self.store.set("duck.bedtime", bool(value))
        self.bedtime = bool(value)

    def watch_session(self):
        if (
            self.watched is not None
            or os.name != "nt"
            or QGuiApplication.platformName() != "windows"
        ):
            return True
        from windows.live_screen import watch_session

        try:
            handle = int(self.host.winId())
            watch_session(handle, True)
            self.watched = handle
            return True
        except OSError:
            return False

    def session_change(self, message, code):
        if message == 0x02B1:
            if code in (1, 3, 5, 8):
                self.locked = False
            elif code in (2, 4, 6, 7, 11):
                self.locked = True
        elif message == 0x0218:
            if code == 4:
                self.locked = True
            elif code in (7, 18):
                self.locked = False
        if self.locked:
            self.silence()
            self.clear_bubble()
            if hasattr(self.host, "companion"):
                self.host.companion.release_duck()

    def can_travel(self):
        return not self.closed and not self.locked and not self.host.closing

    def depart(self, name):
        self.silence()
        self.visitor = name
        self.action("idle", False)

    def return_home(self):
        self.visitor = None
        self.pointer = None
        self.action("idle", False)

    def clear_bubble(self):
        self.show_later.stop()
        self.hide_later.stop()
        if self.message and isValid(self.message):
            self.message.hide()
            self.message.deleteLater()
        self.message = None

    def show_bubble(self):
        cube = self.host.cube
        if (
            not self.on_desktop
            or not self.can_travel()
            or not cube.isVisible()
            or self.host.voice_active()
            or self.behavior.special != "night"
        ):
            return
        msg = DuckBubble(
            t("Bro… We agreed to go to bed.", "Брат… Мы же договорились спать."),
            cube,
            Qt.ToolTip
            | Qt.FramelessWindowHint
            | Qt.WindowTransparentForInput
            | Qt.WindowDoesNotAcceptFocus,
        )
        msg.setTextFormat(Qt.PlainText)
        msg.setAttribute(Qt.WA_ShowWithoutActivating)
        msg.setAttribute(Qt.WA_TransparentForMouseEvents)
        msg.setAttribute(Qt.WA_TranslucentBackground)
        msg.setStyleSheet(
            "QLabel {color:#152941;background:transparent;font-size:14px;font-weight:500;border:0;padding:10px 15px;}"
        )
        msg.adjustSize()
        self.message = msg
        self.position_bubble()
        msg.show()
        self.hide_later.start()

    def position_bubble(self):
        if not self.message or not isValid(self.message):
            return
        msg = self.message
        cube = self.host.cube
        area = cube.screen().availableGeometry()
        center = cube.mapToGlobal(cube.area.center())
        y = center.y() - cube.area.height() // 2 - msg.height() - 8
        if y < area.top():
            y = center.y() + cube.area.height() // 2 + 37
        msg.move(
            max(
                area.left() + 4,
                min(center.x() - msg.width() // 2, area.right() - msg.width() - 4),
            ),
            max(area.top() + 4, min(y, area.bottom() - msg.height() - 4)),
        )

    def silence(self):
        self.pending.stop()
        if self.speaker:
            self.speaker.stop()
        if self.chime:
            self.chime.stop()

    def stop(self):
        if self.watched is not None:
            from windows.live_screen import watch_session

            watch_session(self.watched, False)
            self.watched = None
        self.closed = True
        self.clear_bubble()
        self.silence()

    def action(self, mood, audible=True):
        self.clear_bubble()
        self.behavior.action(mood, time.monotonic())
        self.resting = self.behavior.forced
        if mood == "night" and self.on_desktop:
            self.show_later.start()
        self.changed.emit()
        self.silence()
        if audible and self.sound != "silent" and not self.visitor:
            if mood == "night":
                self.pending.start()
            else:
                self.announce(mood)

    def pat(self):
        self.action("happy", self.sound == "chirp")
        if self.sound == "voice":
            self.announce("idle")

    def nap(self):
        self.action("idle" if self.resting else "sleeping")

    def finished(self, key, turn, status):
        if not self.present or status == "stopped":
            return
        if status == "complete":
            self.action("happy")
        else:
            row = self.store.db.execute(
                "SELECT text FROM messages WHERE chat=? ORDER BY seq DESC LIMIT 1",
                (key,),
            ).fetchone()
            limited = row and row[0].startswith(
                ("Claude: достигнут лимит", "Claude: usage limit reached")
            )
            self.action("limit" if limited else "error")

    def project(self, hour=None):
        if hour is None:
            hour = datetime.now().hour
        if (
            self.present
            and self.bedtime
            and hour in range(5)
            and not self.host.voice_active()
        ):
            self.action("night")

    def announce(self, mood):
        if (
            not self.can_travel()
            or self.visitor
            or self.host.voice_active()
            or getattr(self.host, "dictation", None)
            or getattr(getattr(self.host, "reader", None), "busy", False)
            or getattr(self.host, "testing", False)
            or time.monotonic() - self.last_sound < 0.75
        ):
            return
        self.last_sound = time.monotonic()
        if not self.watch_session():
            return
        try:
            if self.sound == "chirp":
                if self.chime is None:
                    from PySide6.QtMultimedia import QSoundEffect

                    self.chime = QSoundEffect(self)
                    self.chime.setSource(
                        QUrl.fromLocalFile(str(ROOT / "proto_mind" / "duck-chirp.wav"))
                    )
                self.chime.setVolume(0.24 if mood == "night" else 0.46)
                self.chime.play()
            elif self.sound == "voice":
                from windows.audio import Speaker
                from windows.language_packs import PACKS
                from windows.voice_preferences import selected_language, speaker_key

                if self.speaker:
                    self.speaker.deleteLater()
                lang = selected_language(self.store)
                self.speaker = Speaker(
                    self, PACKS[lang], self.store.get(speaker_key(lang), "")
                )
                message = {
                    "night": t(
                        "Bro, we agreed to go to bed.",
                        "Брат… Мы же договорились спать.",
                    ),
                    "sleeping": t("Good night.", "Спокойной ночи."),
                    "waiting": t("I need your input.", "Нужен твой ответ."),
                    "error": t("Please check the chat.", "Загляни в чат."),
                    "limit": t("Please check the chat.", "Загляни в чат."),
                    "idle": t("I'm here.", "Я тут."),
                }.get(mood, t("Your reply is ready.", "Ответ готов."))
                self.speaker.say(message)
        except (RuntimeError, ValueError, OSError):
            # System voice packs are optional. A missing voice must not interrupt a running chat.
            self.host.toast(
                t(
                    "Check the system voice in Settings.",
                    "Проверьте системный голос в настройках.",
                )
            )

    def reading_word(self, _word, _sentence, _start, length):
        self.reader_stamp = time.monotonic()
        self.reader_peak = unit(0.25 + 0.08 * max(0, length))

    def sample(self, seat=None):
        if not self.can_travel():
            return dict(version=1, x=0, y=0, level=0, mood="sleeping", jobs=0, event=0)
        now = time.monotonic()
        point = QCursor.pos()
        moved = self.pointer is None or (point - self.pointer).manhattanLength() > 1
        if moved:
            self.pointer = QPoint(point)
        screen = QGuiApplication.screenAt(point) or QGuiApplication.primaryScreen()
        rect = screen.geometry()
        cube = self.host.cube
        if seat:
            gaze = screen_gaze(
                seat,
                (point.x() - rect.x()) / max(1, rect.width()),
                (point.y() - rect.y()) / max(1, rect.height()),
            )
        elif self.touch and self.touch[0] > now:
            gaze = self.touch[1]
        else:
            origin = (
                cube.mapToGlobal(cube.area.center())
                if cube.isVisible()
                else rect.center()
            )
            gaze = (
                math.tanh((point.x() - origin.x()) / 170),
                math.tanh((point.y() - origin.y()) / 158),
            )
        phase = None
        volume = 0
        if self.host.voice_active():
            call = self.host.voice
            phase = {
                "paused": "muted",
                "connecting": "thinking",
                "listening": "listening",
                "speaking": "speaking",
                "thinking": "thinking",
            }.get(call.phase, "thinking")
            if getattr(call, "pending", False):
                phase = "waiting"
            volume = call.orb.level * max(
                0, 1 - max(now - call.orb.stamp - 0.075, 0) * 5
            )
            if (
                phase == "speaking"
                and getattr(call, "local", False)
                and now - call.orb.stamp > 0.32
            ):
                # Some Windows voices do not deliver word events.
                volume = 0.24 + 0.12 * math.sin(now * 19) + 0.08 * math.sin(now * 29)
        elif getattr(getattr(self.host, "reader", None), "busy", False):
            phase = "speaking"
            elapsed = now - self.reader_stamp
            volume = (
                self.reader_peak * max(0, 1 - max(0, elapsed - 0.07) * 5)
                if elapsed < 0.32
                else 0.22 + 0.13 * math.sin(now * 26)
            )
        if phase and not self.last_voice:
            self.silence()
        self.last_voice = phase
        running = self.host.tasks.running
        if now >= self.next_query:
            self.next_query = now + 0.24
            self.waiting = any(
                run.flow.get("approval")
                or any(
                    not q.get("answer") and q.get("turn") == run.turn
                    for q in self.store.get("questions." + key, [])
                )
                for key, run in running.items()
            )
            self.idle = idle_seconds()
        if self.waiting and not self.last_wait and self.present and not phase:
            self.action("waiting")
        self.last_wait = self.waiting
        count = len(running) + len(self.host.studio.running)
        if getattr(self.host, "automations", None) and self.host.automations.active:
            count += 1
        frame = self.behavior.pose(
            now,
            gaze,
            moved,
            voice=phase,
            volume=volume,
            jobs=count,
            waiting=self.waiting,
            idle=self.idle,
        )
        asleep = frame["mood"] in ("night", "sleeping")
        if asleep != self.resting:
            self.resting = asleep
            QTimer.singleShot(0, self, self.changed.emit)
        if frame["mood"] != "night" and self.message:
            self.clear_bubble()
        if (
            self.speaker and self.speaker.busy or self.chime and self.chime.isPlaying()
        ) and not phase:
            if frame["mood"] == "idle":
                frame["mood"] = "speaking"
            frame["level"] = unit(0.48 + math.sin(now * 29) * 0.32)
        return frame


class DuckPicture(QWidget):
    """Static trusted page behind native controls. No web channel is registered."""

    broken = Signal()

    def __init__(self, duck, compact=False, parent=None):
        super().__init__(parent)
        from windows.inline_web import PreviewSurface

        self.duck = duck
        self.compact = compact
        self.loaded = False
        self.dead = False
        self.writing = False
        self.last = None
        source = (ROOT / "proto_mind" / "duck.html").read_text("utf-8")
        if compact:
            source = source.replace(
                "'use strict';", "'use strict';globalThis.pmDuckCompact=true;", 1
            )
        self.surface = PreviewSurface(source, self)
        self.surface.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.surface.view.setFocusPolicy(Qt.NoFocus)
        self.surface.view.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.surface.view.setAttribute(Qt.WA_TranslucentBackground)
        self.surface.page.setBackgroundColor(QColor(0, 0, 0, 0))
        self.surface.setStyleSheet("background: transparent; border: none;")
        self.setStyleSheet("background: transparent; border: none;")
        self.setAccessibleName(t("Duck", "Уточка"))
        self.timer = QTimer(self, interval=44)
        self.timer.timeout.connect(self.sync)
        self.surface.page.loadFinished.connect(self.ready)
        self.surface.failed.connect(self.failed)
        if compact:
            self.setAttribute(Qt.WA_TransparentForMouseEvents)
        else:
            self.setMouseTracking(True)
            self.setCursor(Qt.PointingHandCursor)
            self.setToolTip(t("Click to pet Duck", "Нажмите, чтобы погладить Уточку"))

    def mouseMoveEvent(self, event):
        p = event.position()
        size = max(1, min(self.width(), self.height()) * 0.28)
        self.duck.touch = (
            time.monotonic() + 1.6,
            (
                math.tanh((p.x() - self.width() / 2) / size),
                math.tanh((p.y() - self.height() * 0.45) / size),
            ),
        )

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.duck.pat()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.surface.setGeometry(self.rect())

    def showEvent(self, event):
        super().showEvent(event)
        self.last = None
        if not self.dead:
            self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def ready(self, ok):
        self.loaded = ok
        if not ok:
            self.failed()
        elif self.isVisible():
            self.sync()

    def failed(self):
        if not self.dead:
            self.dead = True
            self.timer.stop()
            self.broken.emit()

    def sync(self):
        if self.dead or not self.loaded or self.writing or not self.isVisible():
            return
        row = self.duck.sample()
        row.update(russian=language.current == "ru", reduced=self.duck.reduced)
        if self.last == row:
            return
        self.last = row
        self.writing = True

        def done(result):
            if not isValid(self):
                return
            self.writing = False
            if result is not True:
                self.failed()

        self.surface.page.runJavaScript(
            "window.PMDuck.receive(" + json.dumps(row, allow_nan=False) + ");true",
            0,
            done,
        )


class DuckBadges(QWidget):
    def __init__(self, cube):
        super().__init__(cube)
        self.cube = cube
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setGeometry(cube.rect())
        self.setStyleSheet("background: transparent;")

    def paintEvent(self, event):
        from PySide6.QtGui import QPainter

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        self.cube.paint_badges(p)
        p.end()


class DuckOptions(QFrame):
    def __init__(self, host, parent=None):
        super().__init__(parent)
        self.host = host
        self.duck = host.duck
        self.setObjectName("duckOptions")
        self.setFrameShape(QFrame.NoFrame)
        self.layout_box = QVBoxLayout(self)
        self.layout_box.setContentsMargins(0, 0, 0, 0)
        self.layout_box.setSpacing(10)
        self.styles = QComboBox()
        self.styles.setAccessibleName(t("Desktop character", "Персонаж"))
        self.styles.addItems([t("Cube", "Куб"), t("Orb", "Сфера"), t("Duck", "Уточка")])
        self.styles.setCurrentIndex(STYLES.index(self.duck.style))
        self.styles.currentIndexChanged.connect(
            lambda i: self.duck.set_style(STYLES[i])
        )
        self.layout_box.addWidget(self.styles)
        self.options = QWidget()
        self.layout_box.addWidget(self.options)
        self.actions = QVBoxLayout(self.options)
        self.actions.setContentsMargins(0, 0, 0, 0)
        self.actions.setSpacing(9)
        self.preview = None
        self.away = text("", 13, SOFT, wrap=True)
        self.actions.addWidget(self.away)
        self.line = QHBoxLayout()
        self.rest = QPushButton()
        self.rest.clicked.connect(self.duck.nap)
        self.line.addWidget(self.rest)
        project = QPushButton(t("One more project · 03:00", "Ещё один проект · 03:00"))
        project.setToolTip(
            t(
                "Play the night scene now. Keeps the current project folder.",
                "Показать ночную сценку сейчас. Папка проекта останется прежней.",
            )
        )
        project.clicked.connect(lambda: self.duck.action("night"))
        self.line.addWidget(project)
        self.actions.addLayout(self.line)
        self.sounds = QComboBox()
        self.sounds.setAccessibleName(t("Duck sounds", "Реакции Уточки"))
        self.sounds.addItems(
            [t("Silent", "Тихо"), t("Chirps", "Писк"), t("Voice", "Голос")]
        )
        self.sounds.setCurrentIndex(SOUNDS.index(self.duck.sound))
        self.sounds.currentIndexChanged.connect(
            lambda i: self.duck.set_sound(SOUNDS[i])
        )
        self.actions.addWidget(self.sounds)
        self.bedtime = QCheckBox(
            t(
                "Night scene for new project folders, midnight to 5 AM",
                "Ночная сценка при выборе папки с 00:00 до 05:00",
            )
        )
        self.bedtime.setChecked(self.duck.bedtime)
        self.bedtime.toggled.connect(self.duck.set_bedtime)
        self.actions.addWidget(self.bedtime)
        reduce = QCheckBox(t("Reduce motion", "Уменьшить движение"))
        reduce.setChecked(self.duck.reduced)
        reduce.toggled.connect(self.set_reduced)
        self.actions.addWidget(reduce)
        self.actions.addWidget(
            text(
                t(
                    "Use the mic in cube mode to have a conversation. For iPad, enable Duck next to your paired device in PM Remote settings.",
                    "Для разговора нажмите микрофон в режиме кубика. На iPad откройте PM Remote, а на ПК разрешите Уточку рядом с привязанным устройством.",
                ),
                13,
                SOFT,
                wrap=True,
            )
        )
        self.launch = QPushButton(
            t("Show Duck on desktop", "Поселить на рабочем столе")
        )
        self.launch.clicked.connect(self.launch_desktop)
        self.actions.addWidget(self.launch)
        self.duck.changed.connect(self.refresh)
        self.refresh()

    def launch_desktop(self):
        if not self.host.cube.enabled_mode:
            dialog = self.window()
            if hasattr(dialog, "accept"):
                dialog.accept()
            self.host.toggle_cube()

    def set_reduced(self, value):
        self.duck.store.set("duck.reduced", bool(value))
        self.duck.reduced = bool(value)

    def refresh(self):
        self.options.setVisible(self.duck.style == "duck")
        self.launch.setVisible(not self.host.cube.enabled_mode)
        self.styles.setCurrentIndex(STYLES.index(self.duck.style))
        if self.duck.on_desktop and not self.preview:
            self.preview = DuckPicture(self.duck, parent=self)
            self.preview.setFixedHeight(225)
            self.actions.insertWidget(0, self.preview)
        if self.preview:
            self.preview.setVisible(self.duck.on_desktop)
        self.away.setVisible(self.duck.visitor is not None)
        self.away.setText(
            t("Duck is visiting ", "Уточка сейчас на ") + (self.duck.visitor or "")
        )
        self.rest.setText(
            t("Wake", "Разбудить") if self.duck.resting else t("Sleep", "Спать")
        )
