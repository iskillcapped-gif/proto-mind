"""Call-bound preview. Screen pixels stay out of chat attachments and history."""
from __future__ import annotations

import math
import sys
import time
from uuid import uuid4

from PySide6.QtCore import QBuffer, QIODevice, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen, QRegion
from PySide6.QtMultimedia import QMediaCaptureSession, QScreenCapture, QVideoSink, QWindowCapture
from PySide6.QtWidgets import QComboBox, QSizePolicy, QWidget
from shiboken6 import isValid

from windows.design import GOLD, MINT, SOFT, box, button, text
from windows.language import t


def interrupts_capture(message, code):
    # WM_WTSSESSION_CHANGE (switch/disconnect/logoff/lock) and WM_POWERBROADCAST.
    return ((message == 0x02B1 and code in (1, 2, 3, 4, 6, 7, 9, 11)) or
            (message == 0x0218 and code in (4, 7, 18)))


def watch_session(window, start):
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes

    api = ctypes.windll.wtsapi32
    handle = wintypes.HWND(window)
    if start:
        if not api.WTSRegisterSessionNotification(handle, 0):  # NOTIFY_FOR_THIS_SESSION
            raise OSError("Session notifications unavailable")
    else:
        api.WTSUnRegisterSessionNotification(handle)


class Selection(QWidget):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.frame = QImage()
        self.region = self.origin = None
        self.editable = True
        self.setMinimumHeight(70)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setAccessibleName(t("Screen preview", "Предпросмотр экрана"))

    def area(self):
        size = self.frame.size().scaled(self.size(), Qt.KeepAspectRatio)
        rect = QRectF(0, 0, size.width(), size.height())
        rect.moveCenter(QRectF(self.rect()).center())
        return rect

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#070e1b"))
        if not self.frame.isNull():
            a = self.area()
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawImage(a, self.frame)
            if self.region is not None and self.editable:
                r = self.region
                box = QRectF(a.x()+r.x()*a.width(), a.y()+r.y()*a.height(), r.width()*a.width(), r.height()*a.height())
                p.setClipRegion(self.visibleRegion().subtracted(QRegion(box.toRect())))
                p.fillRect(a, QColor(0, 0, 0, 148))
                p.setClipping(False)
                p.setPen(QPen(QColor(MINT), 2))
                p.drawRect(box)
        else:
            p.setPen(QColor(SOFT))
            p.drawText(self.rect(), Qt.AlignCenter, t("No video sent", "Изображение не отправляется"))
        p.end()

    def mousePressEvent(self, event):
        if self.editable and event.button() == Qt.LeftButton and not self.frame.isNull():
            self.origin = event.position()

    def mouseMoveEvent(self, event):
        if self.origin is None or not self.editable:
            return
        a = self.area()
        r = QRectF(self.origin, event.position()).normalized().intersected(a)
        if r.width() >= 10 and r.height() >= 10:
            self.region = QRectF((r.left()-a.left())/a.width(), (r.top()-a.top())/a.height(),
                                 r.width()/a.width(), r.height()/a.height())
            self.changed.emit()
            self.update()

    def mouseReleaseEvent(self, event):
        self.mouseMoveEvent(event)
        self.origin = None

    def clear(self):
        self.origin = self.region = None
        self.changed.emit()
        self.update()

    def selected(self, image):
        if self.region is None:
            return image
        r = self.region
        w, h = image.width(), image.height()
        x, y = math.ceil(w*r.left()), math.ceil(h*r.top())
        crop = QRect(x, y, math.floor(w*r.right())-x, math.floor(h*r.bottom())-y)
        # QImage.copy(nullRect) copies the entire original image.
        if min(crop.width(), crop.height()) < 2 or not image.rect().contains(crop):
            raise ValueError("Invalid region")
        return image.copy(crop)


class ScreenCard(QWidget):
    changed = Signal()

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.available = False
        self.stage = "off"
        self.token = self.target = self.source = self.sink = self.session = None
        self.sources = []
        self.watched = None
        self.timer = QTimer(self, interval=250)
        self.timer.timeout.connect(self.sample)
        self.deadline = 0
        self.last = 0
        self.notice = ""
        layout = box(self, gap=5)
        self.choice = QComboBox()
        self.choice.setMinimumContentsLength(12)
        self.choice.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        label = t("Choose a window or screen", "Выберите окно или экран")
        self.choice.setPlaceholderText(label)
        self.choice.setAccessibleName(label)
        self.choice.setMinimumHeight(30)
        self.choice.setStyleSheet(
            "QComboBox {color:#edf4ff;background:#1b2c3f;border:1px solid #39566e;"
            "border-radius:8px;padding:2px 9px;} QComboBox:hover,QComboBox:focus {border-color:#52e1ca;}"
            "QComboBox QAbstractItemView {background:#182438;color:#edf4ff;outline:0;"
            "selection-color:#06261f;selection-background-color:#52e1ca;}"
        )
        self.choice.activated.connect(self.select)
        layout.addWidget(self.choice)
        self.label = text("", 12, MINT, True)
        self.label.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.label)
        self.preview = Selection()
        self.preview.changed.connect(self.refresh)
        layout.addWidget(self.preview, 1)
        actions = box(row=True, gap=6)
        self.clear = button("close", t("Reset selection", "Сбросить область"), self.preview.clear,
                            label=t("  Reset", "  Сбросить"), style="neutral")
        self.go = button("eye", t("Share the preview", "Показать выбранное"), self.confirm,
                         label=t("  Share", "  Показать"), style="primary", color="#0a2030")
        self.cancel = button("stop", t("Stop sharing", "Остановить показ"), self.stop,
                             label=t("  Stop sharing", "  Остановить показ"), style="neutral", color=GOLD)
        for widget, background, foreground, hover in (
            (self.clear, "#233346", "#e6effb", "#34485d"),
            (self.go, "#56e3cb", "#0a2030", "#83f4df"),
            (self.cancel, "#392d25", GOLD, "#50392b"),
        ):
            widget.setStyleSheet(
                f"QPushButton {{padding:0 13px;border:1px solid transparent;border-radius:15px;"
                f"background:{background};color:{foreground};font-weight:600;}}"
                f"QPushButton:hover,QPushButton:focus {{background:{hover};border-color:{foreground};}}"
            )
        actions.addStretch()
        for widget in (self.clear, self.go, self.cancel):
            actions.addWidget(widget)
        actions.addStretch()
        layout.addLayout(actions)
        self.hide()

    @property
    def sharing(self):
        return self.stage in ("starting", "live")

    def allowed(self):
        call = self.panel.channel
        return (self.available and not self.panel.closed and call is not None
                and call.running and not call.closed and self.panel.store.get("consent"))

    def feedback(self, msg):
        if msg["op"] == "video":
            self.available = msg["available"] is True
            if not self.available:
                self.stop(error=True)
        elif self.token and msg.get("id") == self.token:
            if msg["op"] == "sharing" and self.stage == "starting":
                self.stage = "live"
            elif msg["op"] == "unavailable":
                self.stop(error=True)
        self.refresh()

    def toggle(self):
        if self.stage != "off":
            return self.stop()
        if not self.allowed():
            return
        self.stage = "choosing"
        self.notice = ""
        try:
            for window in QWindowCapture.capturableWindows():
                name = window.description().strip()
                if name and window.isValid() and name != self.panel.windowTitle():
                    self.sources.append(("window", window))
                    self.choice.addItem(t("Window  ·  ", "Окно  ·  ") + name[:100])
            for i, display in enumerate(QGuiApplication.screens()):
                self.sources.append(("screen", display))
                name = display.name().strip()
                self.choice.addItem(t("Screen ", "Экран ") + str(i+1) + ("  ·  " + name if name else ""))
        except RuntimeError:
            return self.stop(error=True)
        if not self.sources:
            return self.stop(error=True)
        self.choice.setCurrentIndex(-1)
        self.refresh()

    def select(self, index):
        if not self.allowed() or self.sharing or self.stage == "off" or not 0 <= index < len(self.sources):
            return
        self.stage = "choosing"
        self.release()
        self.target = self.sources[index]
        kind, target = self.target
        try:
            handle = int(self.panel.winId())
            watch_session(handle, True)
            self.watched = handle
            session = self.session = QMediaCaptureSession(self)
            if kind == "window" and target.isValid():
                source = self.source = QWindowCapture(session)
                source.setWindow(target)
                session.setWindowCapture(source)
            elif kind == "screen" and target in QGuiApplication.screens():
                source = self.source = QScreenCapture(session)
                source.setScreen(target)
                session.setScreenCapture(source)
            else:
                return self.stop(error=True)
            source.errorOccurred.connect(lambda *_: self.lost(source))
            self.sink = QVideoSink(session)
            session.setVideoSink(self.sink)
            self.last = time.monotonic()
            self.deadline = time.monotonic() + 10
            source.start()
            if self.source is source:
                self.timer.start()
                self.refresh()
        except (ValueError, RuntimeError, OSError, AttributeError):
            self.stop(error=True)

    def lost(self, source):
        if self.source is source:
            self.stop(error=True)

    def sample(self):
        if not self.allowed() or not self.source or not self.sink:
            return self.stop(error=True)
        try:
            kind, item = self.target
            if kind == "window" and not item.isValid():
                return self.stop(error=True)
            if kind == "screen" and (not isValid(item) or item not in QGuiApplication.screens()
                                     or self.source.screen() != item):
                return self.stop(error=True)
            if self.stage in ("starting", "choosing") and time.monotonic() > self.deadline:
                return self.stop(error=True)
            if self.stage != "choosing" and (not self.source.isActive() or time.monotonic() - self.last > 3):
                return self.stop(error=True)
            video = self.sink.videoFrame()
            if video.isValid():
                self.accept(video.toImage())
            elif self.sharing and time.monotonic() - self.last > 2:
                self.stop(error=True)
        except (RuntimeError, ValueError, OSError):
            self.stop(error=True)

    def accept(self, image):
        if self.stage == "off" or not self.allowed() or image.isNull():
            return
        self.last = time.monotonic()
        if self.sharing:
            image = self.preview.selected(image)
        limit = QSize(1280, 720) if image.width() >= image.height() else QSize(720, 1280)
        if image.width() > limit.width() or image.height() > limit.height():
            image = image.scaled(limit, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.preview.frame = image
        self.preview.update()
        if self.stage == "choosing":
            self.stage = "preview"
            self.refresh()
        if self.sharing:
            out = QBuffer()
            out.open(QIODevice.WriteOnly)
            if not image.save(out, "JPEG", 82) or out.size() > 1_500_000:
                return self.stop(error=True)
            self.panel.channel.frame(bytes(out.data()), self.token)

    def confirm(self):
        if not self.allowed() or self.stage != "preview" or self.preview.frame.isNull():
            return
        self.token = str(uuid4())
        self.stage = "starting"
        self.preview.editable = False
        self.deadline = time.monotonic() + 8
        self.panel.channel.share(self.token)
        self.refresh()

    def refresh(self):
        self.choice.setVisible(not self.sharing)
        self.go.setVisible(self.stage == "preview")
        self.clear.setVisible(self.stage == "preview" and self.preview.region is not None)
        self.cancel.setVisible(self.sharing)
        self.preview.editable = not self.sharing
        self.preview.setCursor(Qt.ArrowCursor if self.sharing else Qt.CrossCursor)
        if self.sharing:
            source = (t("Region", "Область") if self.preview.region else
                      t("Window", "Окно") if self.target and self.target[0] == "window" else t("Screen", "Экран"))
            self.label.setText(("●  " + source + "  ·  GPT Live 1.2") if self.stage == "live"
                               else t("Connecting video…", "Подключаю показ…"))
        else:
            self.label.setText(t("Local preview  ·  Drag to select a region", "Предпросмотр на ПК  ·  Можно выделить область"))
        visible = self.stage != "off"
        self.setVisible(visible)
        self.panel.orb.setVisible(not visible)
        self.changed.emit()

    def release(self):
        self.timer.stop()
        if self.watched is not None:
            watch_session(self.watched, False)
            self.watched = None
        source, self.source = self.source, None
        session, self.session = self.session, None
        self.sink = self.target = None
        if source is not None:
            source.stop()
        if session is not None:
            session.deleteLater()
        self.preview.frame = QImage()
        self.preview.clear()

    def stop(self, *_args, error=False):
        shared = self.sharing
        self.token = None
        self.stage = "off"
        if shared and self.panel.channel:
            self.panel.channel.share(None)
        self.release()
        self.sources.clear()
        self.choice.clear()
        self.notice = (t("Sharing unavailable. Voice can continue.", "Показ недоступен. Голос продолжает работать.")
                       if error else t("Sharing stopped", "Показ остановлен") if shared else "")
        self.refresh()
