"""Last observation of a running task. No pixels or markers in the message store."""

from __future__ import annotations

import time
from dataclasses import dataclass, field, replace

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QFrame, QLabel, QPushButton

from windows.design import BLUE, SOFT, Elide, box, button, icon
from windows.language import t


@dataclass(frozen=True, eq=False)
class Observation:
    source: str  # browser tab id, or "screen" for this execution's approved screen session
    title: str
    action: str
    image: QImage | None = field(default=None, repr=False)
    marker: tuple | None = field(default=None, repr=False)
    region: tuple | None = field(default=None, repr=False)  # physical desktop x, y, width, height
    updated: float = field(default_factory=time.monotonic)
    viewport: tuple | None = field(default=None, repr=False)
    hit: tuple | None = field(default=None, repr=False)

    @classmethod
    def page(cls, source, title, action, viewport, previous, marker=None, image=None):
        # A follow-up inspection may arrive before Chromium paints the click.
        # Preserve only that target, scoped to this tab, document and viewport.
        now = time.monotonic()
        hit = (tuple(marker), now) if marker is not None else None
        if previous and previous.source == source and previous.viewport == viewport and action != "open":
            if image is None:
                image = previous.image
            if action == "inspect" and previous.hit and now - previous.hit[1] < 2:
                hit, action = previous.hit, previous.action
        return cls(source, title, action, image, updated=now, viewport=viewport, hit=hit)

    def painted(self, image, title, viewport):
        hit = self.hit
        if self.viewport != viewport or (hit and time.monotonic() - hit[1] >= 2):
            hit = None
        return replace(self, title=title, image=image, viewport=viewport, hit=hit, marker=hit[0] if hit else None)

    def stepped(self, action, point):
        marker = None
        if self.region and point:
            x, y, w, h = self.region
            if x <= point[0] < x + w and y <= point[1] < y + h:
                marker = ((point[0] - x) / w, (point[1] - y) / h)
        return replace(self, action=action, marker=marker, updated=time.monotonic())


def label(action):
    if "click" in action or action in ("mouse_down", "mouse_up"):
        return t("Click", "Нажатие")
    if action in ("key", "hold_key"):
        return t("Keyboard", "Клавиши")
    if action in ("fill", "type"):
        return t("Typing", "Ввод текста")
    return {
        "open": t("Navigation", "Переход"),
        "inspect": t("Inspect", "Просмотр"),
        "select": t("Selection", "Выбор"),
        "move": t("Pointer", "Курсор"),
        "cursor_position": t("Pointer", "Курсор"),
        "drag": t("Drag", "Перетаскивание"),
        "wait": t("Waiting", "Ожидание"),
        "scroll": t("Scroll", "Прокрутка"),
        "zoom": t("Zoom", "Увеличение"),
    }.get(action, t("Action", "Действие"))


class Picture(QPushButton):
    def __init__(self, preview):
        super().__init__(preview)
        self.preview = preview
        self.clicked.connect(preview.enlarge)
        self.setCursor(Qt.PointingHandCursor)
        self.pulse = QTimer(self, interval=40)
        self.pulse.timeout.connect(self.update)

    def hideEvent(self, event):
        self.pulse.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        item = self.preview.current()
        if not item or not item.image or item.image.isNull():
            self.pulse.stop()
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), 8, 8)
        painter.setClipPath(path)
        painter.fillRect(self.rect(), QColor("#14171b"))
        size = item.image.size().scaled(self.size(), Qt.KeepAspectRatio)
        rect = QRectF(0, 0, size.width(), size.height())
        rect.moveCenter(QRectF(self.rect()).center())
        painter.drawImage(rect, item.image)
        age = time.monotonic() - (item.hit[1] if item.hit else item.updated)
        if item.marker and age < 2:
            x, y = item.marker
            center = QPointF(rect.left() + x * rect.width(), rect.top() + y * rect.height())
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor("white"), 4))
            painter.drawEllipse(center, 9, 9)
            painter.setPen(QPen(QColor("#2086f3"), 2))
            painter.drawEllipse(center, 9, 9)
            if age < 0.8:
                glow = QColor(BLUE)
                glow.setAlphaF(1 - max(0, age) / 0.8)
                painter.setPen(QPen(glow, 2))
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(center, 8 + age * 14, 8 + age * 14)
            if not self.pulse.isActive():
                self.pulse.start()
        else:
            self.pulse.stop()
        painter.end()


class ActionPreview(QFrame):
    def __init__(self, chat):
        # A viewport child leaves the scroll range and the space beside it
        # untouched. It must never become a row in the chat layout.
        super().__init__(chat.view.viewport())
        self.chat = chat
        self.setObjectName("card")
        self.expanded = self.folded = False
        self.anchor = None
        self.drag = None
        self.turn = ""
        layout = box(self, margin=5, gap=3)
        row = box(row=True, margin=(4, 0, 0, 0), gap=4)
        layout.addLayout(row)
        self.symbol = QLabel()
        self.caption = Elide(size=12, bold=True)
        self.detail = Elide(size=11, color=SOFT)
        row.addWidget(self.symbol)
        row.addWidget(self.caption, 3)
        row.addWidget(self.detail, 2)
        for label_widget in (self.symbol, self.caption, self.detail):
            label_widget.setCursor(Qt.OpenHandCursor)
            label_widget.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.open_page = button("link", t("Open tab", "Открыть вкладку"), self.reveal, size=25, pixels=15)
        self.zoom = button("expand", "", self.enlarge, size=25, pixels=15)
        self.fold = button("down", "", self.collapse, size=25, pixels=15)
        for control in (self.open_page, self.zoom, self.fold):
            row.addWidget(control)
        self.picture = Picture(self)
        layout.addWidget(self.picture)
        self.setToolTip(
            t(
                "Drag the title to move the preview. Frames are not saved to history.",
                "Перетащите за заголовок, чтобы переместить кадр. Кадры не сохраняются в истории.",
            )
        )
        self.hide()
        chat.tasks.previewChanged.connect(self.sync)

    def current(self):
        run = self.chat.tasks.running.get(self.chat.key)
        return run.preview if run and not run.done and not run.stopping else None

    def enlarge(self):
        self.expanded = not self.expanded
        self.sync()

    def collapse(self):
        self.folded = not self.folded
        self.sync()

    def reveal(self):
        item = self.current()
        if not item:
            return
        host = self.chat.host
        for pane in host.panes:
            for page in pane.pages.values():
                if getattr(page, "uid", "") == item.source:
                    host.target(pane.index).show_page(page)
                    return

    def travel(self):
        viewport = self.parentWidget()
        return max(0, viewport.width() - self.width() - 24), max(0, viewport.height() - self.height() - 16)

    def place(self):
        dx, dy = self.travel()
        if self.anchor is None:
            bar = self.chat.view.verticalScrollBar()
            self.move(12 + dx, 8 + (dy if bar.maximum() <= 60 else 0))
        else:
            self.move(12 + round(self.anchor.x() * dx), 8 + round(self.anchor.y() * dy))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and event.position().y() <= 34:
            self.drag = event.globalPosition() - QPointF(self.pos())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.drag is not None and event.buttons() & Qt.LeftButton:
            p = event.globalPosition() - self.drag
            dx, dy = self.travel()
            if self.anchor is None:
                self.anchor = QPointF(1, 1 if self.y() > 8 else 0)
            if dx:
                self.anchor.setX(min(1, max(0, (p.x() - 12) / dx)))
            if dy:
                self.anchor.setY(min(1, max(0, (p.y() - 8) / dy)))
            self.place()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self.drag = None
        super().mouseReleaseEvent(event)

    def fit(self):
        item = self.current()
        viewport = self.parentWidget()
        w, h = viewport.width() - 24, viewport.height() - 16
        if item is None or w < 164 or h < 37:
            self.hide()
            return
        large = self.expanded and not self.folded
        minimum = 164 if w < 400 else 188
        small = min(212, int(w * .55)) if w < 400 else min(344, int(w * .43))
        width = min(w, 752 if large else max(minimum, small))
        limit = min(h - 40, int(h * (.72 if large else .32)))
        available = item.image is not None and not item.image.isNull() and not self.folded and limit >= 50
        self.zoom.setVisible(available)
        self.picture.setVisible(available)
        height = 0
        if available:
            ratio = item.image.width() / item.image.height()
            width = min(width, max(minimum, int(limit * ratio) + 12))
            height = max(1, min(limit, int((width - 12) / ratio)))
            self.picture.setFixedSize(width - 12, height)
        else:
            width = min(width, 250)
        self.symbol.setVisible(width >= 212 or item.source == "screen")
        self.detail.setVisible(width > 314)
        self.setFixedSize(width, 40 + height if available else 37)
        self.place()
        self.show()
        self.raise_()

    def sync(self, key=None):
        if key is not None and key != self.chat.key:
            return
        item = self.current()
        if not item:
            self.hide()
            self.caption.setText("")
            self.detail.setText("")
            return
        turn = self.chat.tasks.running[self.chat.key].turn
        if self.turn != turn:
            self.turn, self.folded, self.expanded = turn, False, False
            self.anchor = None
            self.drag = None
        browser = item.source != "screen"
        self.symbol.setPixmap(icon("browser" if browser else "terminal").pixmap(16, 16))
        self.caption.setText(item.title)
        self.detail.setText(label(item.action))
        self.open_page.setVisible(browser)
        self.fit()
        self.zoom.setIcon(icon("shrink" if self.expanded else "expand"))
        self.fold.setIcon(icon("up" if self.folded else "down"))
        zoom = (
            t("Shrink preview", "Уменьшить кадр")
            if self.expanded
            else t("Enlarge preview", "Увеличить кадр")
        )
        fold = (
            t("Show preview", "Показать кадр")
            if self.folded
            else t("Collapse preview", "Свернуть просмотр")
        )
        for control, hint in ((self.zoom, zoom), (self.picture, zoom), (self.fold, fold)):
            control.setToolTip(hint)
            control.setAccessibleName(hint)
        self.picture.update()
