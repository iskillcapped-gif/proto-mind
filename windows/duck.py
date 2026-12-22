"""Optional desktop character and read-only pose samples for an approved PM Remote device."""

from __future__ import annotations

import json
import math
import os
import time
from datetime import datetime

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from windows import language
from windows.bridge import ROOT
from windows.design import SOFT, text
from windows.language import t
from windows.storage import question_open

STYLES = ("cube", "sphere", "duck")
SOUNDS = ("silent", "chirp", "voice")
GESTURES = {
    "look": ("Look around", "Осмотреться"),
    "glasses": ("Adjust glasses", "Поправить очки"),
    "stretch": ("Stretch", "Потянуться"),
    "shrimp": ("Catch a shrimp", "Поймать креветку"),
    "yawn": ("Yawn", "Зевнуть"),
    "nod": ("Nod off", "Клевать носом"),
    "wave": ("Wave hello", "Помахать крылышком"),
    "ruffle": ("Fluff up", "Распушить пёрышки"),
    "heart": ("Send a heart", "Послать сердечко"),
    "bubble": ("Blow a bubble", "Надуть пузырь"),
    "firefly": ("Catch a firefly", "Поймать светлячка"),
    "dance": ("Headphone dance", "Танец в наушниках"),
    "skate": ("Go skateboarding", "Прокатиться на скейте"),
    "tracks": ("Follow the footprints", "Чьи тут следы?"),
    "tail": ("Show off the tail", "Показать хвостик"),
}
# Mirror DuckRhythm in DuckState.swift. Only the timer, not the animation,
# runs twice as fast between midnight and 05:00 local time.
CURIOUS, DROWSY, ASLEEP = 120, 300, 600
DURATION = 6
BEATS = (
    (CURIOUS, "look"),
    (135, "wave"),
    (149, "glasses"),
    (166, "bubble"),
    (182, "stretch"),
    (198, "ruffle"),
    (214, "shrimp"),
    (232, "dance"),
    (249, "heart"),
    (266, "skate"),
    (283, "firefly"),
    (DROWSY, "yawn"),
    (323, "nod"),
    (357, "nod"),
    (391, "yawn"),
    (431, "nod"),
    (473, "nod"),
    (514, "yawn"),
    (549, "nod"),
    (576, "nod"),
    (587, "nod"),
)


def gesture_mood(gesture):
    return "sleepy" if gesture in ("yawn", "nod") else "idle"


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
        self.sampled = now
        self.quiet = 0
        self.preview = self.beat = None
        self.beat_started = 0
        self.night_nap = False
        self.forced = False
        self.event = 0
        self.special = None
        self.until = None

    def activity(self, now):
        if not math.isfinite(now) or now < self.rested:
            return
        self.rested = self.sampled = now
        self.quiet = 0
        self.beat = None
        if self.night_nap and now >= self.until:
            self.forced = self.night_nap = False

    def action(self, mood, now):
        self.event = (self.event + 1) & 0x7FFFFFFF
        self.activity(now)
        self.preview = None
        self.night_nap = mood == "night"
        self.forced = mood in ("night", "sleeping")
        self.special = mood
        self.until = now + {
            "night": 10.1,
            "happy": 1.6,
            "limit": 4.8,
            "error": 3.3,
        }.get(mood, 0)

    def play(self, gesture, now):
        if gesture not in GESTURES:
            raise ValueError("Unknown Duck gesture")
        self.action("idle", now)
        self.special = None
        self.preview = gesture
        self.until = now + DURATION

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
        night=False,
    ):
        important = voice or ("waiting" if waiting else "working" if jobs else None)
        # GetTickCount can be quantized to ~16 ms. Do not treat small
        # differences from the monotonic clock as fresh input.
        if (
            idle is not None
            and math.isfinite(idle)
            and idle >= 0
            and now - idle > self.rested + 0.025
        ):
            self.activity(now - idle)
        if moved or important:
            self.activity(now)
        rate = 2 if night else 1
        previous = self.quiet
        self.quiet = min(ASLEEP, previous + max(0, now - self.sampled) * rate)
        self.sampled = now
        if important:
            self.preview = None
            self.forced = False
            self.night_nap = False
            if self.special == "night" or voice == "speaking" or waiting:
                self.special = None
        if self.until is not None and now >= self.until:
            self.special = self.preview = None
        if CURIOUS <= self.quiet < ASLEEP:
            for start, gesture in reversed(BEATS):
                if previous < start <= self.quiet:
                    self.beat = gesture
                    self.beat_started = now - (self.quiet - start) / rate
                    break
        if now - self.beat_started >= DURATION:
            self.beat = None
        mood = (
            "waiting"
            if waiting
            else self.special
            or ("sleeping" if self.forced else important)
            or (gesture_mood(self.preview) if self.preview else None)
            or (
                "sleeping"
                if self.quiet >= ASLEEP
                else "sleepy"
                if self.quiet >= DROWSY
                else "idle"
            )
        )
        if voice and voice != "muted":
            mood = voice
        frame = dict(
            version=1,
            x=unit(gaze[0]),
            y=unit(gaze[1]),
            mood=mood,
            level=max(0, unit(volume)) if mood in ("speaking", "listening") else 0,
            jobs=min(9, max(0, jobs)),
            event=self.event,
        )
        gesture = self.preview or self.beat
        if gesture and not important and gesture_mood(gesture) == mood:
            frame["gesture"] = gesture
        return frame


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
        self.walking = self.store.get("duck.walking", False) is True
        self.wander = self.store.get("duck.wander", True) is True
        today = datetime.now()
        season = (today.month == 12 and today.day >= 15) or (today.month == 1 and today.day <= 7)
        self.holiday_hat = self.store.get("duck.hat", season) is True
        self.walk = None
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
        self.night = False
        self.observing_scroll = False
        self.watch_scroll()
        host.tasks.duck_active = lambda: self.present

    def watch_scroll(self):
        active = self.present and not self.closed
        if self.observing_scroll == active:
            return
        self.observing_scroll = active
        # Only fully constructed PM widgets. An application-wide Python
        # event filter can wrap a partially initialized WebEngine object.
        # GetLastInputInfo also covers other apps and browser child windows.
        for pane in self.host.panes:
            viewport = pane.chat.view.viewport()
            if active:
                viewport.installEventFilter(self)
            else:
                viewport.removeEventFilter(self)

    def eventFilter(self, obj, event):
        # Precision trackpads and Qt scrolling can leave the cursor fixed.
        # Never consume the wheel event or inspect the scrolled document.
        if (
            event.type() in (QEvent.Type.Wheel, QEvent.Type.Scroll)
            and self.can_travel()
        ):
            self.behavior.activity(time.monotonic())
        return False

    @property
    def present(self):
        return self.style == "duck" or self.visitor is not None or self.walking

    @property
    def on_desktop(self):
        return self.style == "duck" and self.visitor is None and not self.walking

    def sync_walk(self):
        if self.walking and self.visitor is None and self.can_travel():
            if self.walk is None:
                from windows.duck_walk import DuckWalk
                try:
                    if not self.watch_session():
                        raise OSError("Session notifications unavailable")
                    self.walk = DuckWalk(self)
                except (OSError, RuntimeError, ImportError, ValueError):
                    self.set_walking(False)
        elif self.walk is not None:
            walk, self.walk = self.walk, None
            walk.stop()

    def set_walking(self, enabled):
        if self.walking == bool(enabled):
            return
        self.store.set("duck.walking", bool(enabled))
        self.walking = bool(enabled)
        self.watch_scroll()
        self.sync_walk()
        if self.visitor is None:
            self.action("idle", False)
        else:
            self.changed.emit()

    def set_holiday_hat(self, enabled):
        self.store.set("duck.hat", bool(enabled))
        self.holiday_hat = bool(enabled)
        self.changed.emit()

    def set_wander(self, enabled):
        if self.wander == bool(enabled):
            return
        self.store.set("duck.wander", bool(enabled))
        self.wander = bool(enabled)
        self.changed.emit()

    def recall(self):
        if self.walk:
            self.action("idle", False)
            self.walk.recall()

    def set_style(self, value):
        if value in STYLES and value != self.style:
            self.store.set("duck.style", value)
            self.style = value
            self.watch_scroll()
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
        elif message in (0x02B1, 0x0218):
            self.behavior.activity(time.monotonic())
            self.next_query = 0
            self.pointer = None
        self.sync_walk()

    def can_travel(self):
        return not self.closed and not self.locked and not self.host.closing

    def depart(self, name):
        self.silence()
        self.visitor = name
        self.sync_walk()
        self.watch_scroll()
        self.action("idle", False)

    def return_home(self):
        self.visitor = None
        self.sync_walk()
        self.watch_scroll()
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
        cube = self.walk or self.host.cube
        if (
            not (self.on_desktop or self.walk)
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
        cube = self.walk or self.host.cube
        area = cube.screen().availableGeometry()
        body = cube.rect() if self.walk else cube.area
        center = cube.mapToGlobal(body.center())
        y = center.y() - body.height() // 2 - msg.height() - 8
        if y < area.top():
            y = center.y() + body.height() // 2 + (8 if self.walk else 37)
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
        self.sync_walk()
        self.watch_scroll()
        self.clear_bubble()
        self.silence()

    def action(self, mood, audible=True):
        self.clear_bubble()
        self.behavior.action(mood, time.monotonic())
        self.resting = self.behavior.forced
        if mood == "night" and (self.on_desktop or self.walk):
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

    def play(self, gesture):
        if not self.can_travel():
            return
        self.clear_bubble()
        self.silence()
        self.behavior.play(gesture, time.monotonic())
        self.resting = False
        self.changed.emit()

    def gesture_menu(self, parent):
        menu = QMenu(t("Duck antics", "Утиные дела"), parent)
        hat = menu.addAction(t("Holiday hat", "Новогодняя шапка"))
        hat.setCheckable(True)
        hat.setChecked(self.holiday_hat)
        hat.triggered.connect(self.set_holiday_hat)
        menu.aboutToShow.connect(lambda: hat.setChecked(self.holiday_hat))
        menu.addSeparator()
        for gesture, labels in GESTURES.items():
            if gesture in ("wave", "bubble"):
                menu.addSeparator()
            menu.addAction(t(*labels)).triggered.connect(
                lambda checked=False, key=gesture: self.play(key)
            )
        return menu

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
        idle = None
        if now >= self.next_query:
            self.next_query = now + 0.16
            self.waiting = any(
                run.flow.get("approval")
                or any(
                    question_open(q) and q.get("turn") == run.turn
                    for q in self.store.get("questions." + key, [])
                )
                for key, run in running.items()
            )
            # GetLastInputInfo includes wheel events outside PM. A cached age
            # must not be fed back as a new input at every intervening frame.
            idle = idle_seconds()
            self.night = datetime.now().hour < 5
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
            idle=idle,
            night=self.night,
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
            frame.pop("gesture", None)
            if frame["mood"] == "idle":
                frame["mood"] = "speaking"
            frame["level"] = unit(0.48 + math.sin(now * 29) * 0.32)
        if seat is None and self.holiday_hat:
            frame["hat"] = True
        return frame


class DuckPicture(QWidget):
    """Static trusted page behind native controls. No web channel is registered."""

    broken = Signal()

    def __init__(self, duck, compact=False, parent=None):
        super().__init__(parent)
        from windows.inline_web import PreviewSurface

        self.duck = duck
        self.compact = compact
        self.motion = None
        self.loaded = False
        self.dead = False
        self.writing = False
        self.last = None
        self.sleep_since = None
        self.parked = False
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
        self.sleep_since = None
        self.parked = False
        if not self.dead:
            self.timer.start(44)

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
        if self.motion:
            self.motion(row)
        # Keep the final tucked-in frame. Continue sampling input, including
        # stationary scrolling, but stop requesting frames from Chromium.
        now = time.monotonic()
        if row["mood"] == "sleeping" and (self.compact or self.duck.reduced):
            if self.sleep_since is None:
                self.sleep_since = now
        else:
            self.sleep_since = None
        parked = self.sleep_since is not None and now - self.sleep_since > 3.2
        if self.parked and parked and (self.last or {}).get("hat") == row.get("hat"):
            return
        if parked != self.parked:
            self.parked = parked
            self.timer.setInterval(140 if parked else 44)
        row.update(
            russian=language.current == "ru", reduced=self.duck.reduced, paused=parked
        )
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
        self.walking = QCheckBox(t("Let Duck roam", "Отпустить Уточку гулять"))
        self.walking.toggled.connect(self.duck.set_walking)
        self.layout_box.addWidget(self.walking)
        self.wander = QCheckBox(t("Idle strolls", "Самостоятельные прогулки"))
        self.wander.toggled.connect(self.duck.set_wander)
        self.layout_box.addWidget(self.wander)
        self.walk_hint = text("", 13, SOFT, wrap=True)
        self.layout_box.addWidget(self.walk_hint)
        self.recall = QPushButton()
        self.recall.clicked.connect(self.duck.recall)
        self.layout_box.addWidget(self.recall)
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
        self.antics = QPushButton(t("Duck antics", "Утиные дела"))
        self.antics.setMenu(self.duck.gesture_menu(self.antics))
        self.antics.setToolTip(
            t(
                "Curious at 2 minutes, drowsy at 5, asleep at 10. At night, twice as fast. Scrolling keeps Duck awake.",
                "Через 2 минуты Уточка займётся своими делами, через 5 начнёт дремать, через 10 уснёт. Ночью вдвое быстрее. Прокрутка тоже учитывается.",
            )
        )
        self.actions.addWidget(self.antics)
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
        self.refresh()

    def refresh(self):
        self.walking.setChecked(self.duck.walking)
        self.wander.setChecked(self.duck.wander)
        self.wander.setVisible(self.duck.walking)
        self.wander.setEnabled(not self.duck.reduced)
        self.walk_hint.setVisible(self.duck.walking)
        self.walk_hint.setText(
            t("Reduce motion is on. Duck appears beside actions without animation and skips idle strolls.",
              "Включено уменьшение движения. Уточка появляется рядом с действием без анимации и не гуляет сама.")
            if self.duck.reduced else
            t("Duck follows the assistant’s actions and lets clicks through. The cube stays put. Turn off idle strolls to keep Duck near the cube between tasks.",
              "Уточка подходит к действиям помощника и пропускает клики. Кубик остаётся на месте. Отключите самостоятельные прогулки, если хотите, чтобы между задачами она ждала у кубика.")
        )
        self.recall.setVisible(self.duck.walking and self.duck.visitor is None)
        self.recall.setText(t("Back to cube", "К кубику") if self.host.cube.enabled_mode else t("Back to edge", "К краю экрана"))
        self.options.setVisible(self.duck.style == "duck" or self.duck.walking)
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
