"""Common desktop controls. Icons use logical coordinates and scale with the DPI."""

from __future__ import annotations

import sys
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import (
    QByteArray,
    QObject,
    QPoint,
    QRectF,
    QRunnable,
    QSize,
    Qt,
    QThreadPool,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QPainter,
    QPalette,
    QPixmap,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
)
from shiboken6 import isValid

from windows import appearance
from windows.hints import hints
from windows.language import t

ICON = str(Path(__file__).resolve().parents[1] / "assets" / "proto_mind_native_icon.png")
MINT = appearance.MINT
BLUE = "#74bcff"
INK = "#101215"
TEXT = "#eef1f4"
SOFT = "#a9b1bb"
GHOST = "#858e9b"
GOLD = "#ffc082"
RED = "#ff8c92"
PATHS = {
    "code": "M8 6l-6 6 6 6 M16 6l6 6-6 6 M14 3l-4 18",
    "wave": "M2 12c4 0 3-8 6-8s4 16 7 16 3-8 7-8",
    "compare": "M3 3h18v18H3z M12 3v18 M5 12h5 M14 12h5 M16.5 9.5v5",
    "tasks": "M3 5l2 2 3-4 M11 5h10 M3 12l2 2 3-4 M11 12h10 M4 19h3 M11 19h10",
    "hangup": "M2 14c0-4 4-6 10-6s10 2 10 6v2h-5l-1-3a14 14 0 0 0-8 0l-1 3H2Z",
    "new": "M12 4H5q-2 0-2 2v13q0 2 2 2h13q2 0 2-2v-7 M10 14l.6-3L19 2.6a1.7 1.7 0 012.4 2.4L13 13.4Z",
    "search": "M19 10a8 8 0 11-16 0 8 8 0 0116 0 M16 16l5 5",
    "duck": "M17 11c2 2 3 7-2 9H9C5 20 2 17 2 12c2 2 5 2 8 0a5 5 0 1 1 8-6l4 2-4 1Z M15 6.7h.1 M7 15c1 2 4 2 6 0",
    "mail": "M3 5h18v14H3Z M3 6l9 7 9-7",
    "orbit": "M5 9C1 2 6 0 13 4S24 16 20 21 M19 15C23 22 17 24 10 19S0 8 5 4 M4 16C-3 23 8 23 16 13S24 1 18 3 M8 12a4 4 0 1 0 8 0a4 4 0 1 0-8 0",
    "schedule": "M4 5h16v16H4Z M8 3v4 M16 3v4 M4 10h16 M10 13l5 2.5L10 18Z",
    "clock": "M3 12a9 9 0 119 9c-3 0-5-1-7-3 M3 6v6h6 M12 7v5l3 2",
    "plus": "M12 4v16 M4 12h16",
    "close": "M6 6l12 12 M6 18L18 6",
    "eye": "M2 12Q12 -3 22 12Q12 27 2 12Z M15.3 12a3.3 3.3 0 1 1-6.6 0a3.3 3.3 0 1 1 6.6 0",
    "stop": "M7 6h10q1 0 1 1v10q0 1-1 1H7q-1 0-1-1V7q0-1 1-1Z",
    "up": "M5 14l7-7 7 7",
    "down": "M5 9l7 7 7-7",
    "next": "M9 5l7 7-7 7",
    "prev": "M15 5l-7 7 7 7",
    "send": "M12 20V4 M5 11l7-7 7 7",
    "download": "M12 3v12 M7 10l5 5 5-5 M4 16v4h16v-4",
    "folder": "M2 7V5a1 1 0 011-1h6l2.5 3H20q2 0 2 2v9q0 2-2 2H4q-2 0-2-2V7Z M2 10h20",
    "file": "M5 3h9l5 5v13H5Z M14 3v6h5 M9 13h6 M9 17h4",
    "paperclip": "M20 11L11 20a5 5 0 01-7-7L14 3a3.5 3.5 0 015 5L9 18a2 2 0 01-3-3l9-9",
    "image": "M4 3h16q1 0 1 2v14q0 2-2 2H5q-2 0-2-2V5q0-2 1-2Z M3 17l5-5 4 4 3-3 6 6 M17 8a1.5 1.5 0 11-3 0 1.5 1.5 0 013 0",
    "video": "M4 5h10q2 0 2 2v10q0 2-2 2H4q-2 0-2-2V7q0-2 2-2Z M16 9l6-3v12l-6-3Z",
    "play": "M7 4l13 8-13 8Z",
    "pause": "M7 5v14 M17 5v14",
    "audio": "M3 10v4 M7 6v12 M12 3v18 M17 7v10 M21 10v4",
    "replySpeaker": "M3 9h4l5-4v14l-5-4H3z M16 8a6 6 0 010 8 M19 5a10 10 0 010 14",
    "replySilent": "M3 9h4l5-4v14l-5-4H3z M16 9l6 6 M22 9l-6 6",
    "mic": "M9 5a3 3 0 016 0v7a3 3 0 01-6 0Z M5 11a7 7 0 0014 0 M12 18v4",
    "mute": "M9 5a3 3 0 016 0v5 M5 11a7 7 0 0011 6 M19 11v2 M12 18v4 M3 3l18 18",
    "browser": "M22 12a10 10 0 11-20 0 10 10 0 0120 0 M2 12h20 M12 2c-6 5-6 15 0 20 M12 2c6 5 6 15 0 20",
    "terminal": "M4 4h16q2 0 2 2v12q0 2-2 2H4q-2 0-2-2V6q0-2 2-2Z M6 9l3 3-3 3 M12 15h5",
    "chats": "M5 4h14q2 0 2 2v10q0 2-2 2H9l-6 4V6q0-2 2-2Z M8 9h8 M8 13h5",
    "telegram": "M2 11L22 3l-4 18-7-6-4 3v-5Z M7 13l10-6-6 8",
    "memory": "M12 6a4 4 0 00-8 1 5 5 0 000 9 4 4 0 008 2v-12a4 4 0 018 1 5 5 0 010 9 4 4 0 01-8 2 M8 8q0 4 4 4 M8 15q-1 2-4 1 M16 11q0 2 2 2",
    "library": "M4 4v16 M8 4v16 M12 6l4-1 5 14-4 1Z",
    "star": "M12 2l3 7 7 .5-5 5 1 7-6-3-6 3 1-7-5-5L9 9Z",
    "spark": "M9 4c1 6 2 7 8 8-6 1-7 2-8 8-1-6-2-7-8-8 6-1 7-2 8-8Z M18 2v6 M15 5h6 M19 16v5 M16.5 18.5h5",
    "github": "M8 20v-5a3 3 0 10-3 0v2a3 3 0 003 3h8a3 3 0 003-3v-6 M5 10V6 M8 4a3 3 0 11-6 0 3 3 0 016 0 M22 8a3 3 0 11-6 0 3 3 0 016 0",
    "menu": "M4 6h16 M4 12h16 M4 18h12",
    "settings": "M4 6h5 M13 6h7 M4 12h11 M19 12h1 M4 18h3 M11 18h9 M13 6a2 2 0 11-4 0 2 2 0 014 0 M19 12a2 2 0 11-4 0 2 2 0 014 0 M11 18a2 2 0 11-4 0 2 2 0 014 0",
    "sidebar": "M4 4h16q2 0 2 2v12q0 2-2 2H4q-2 0-2-2V6q0-2 2-2Z M9 4v16",
    "side1": "M4 4h16q2 0 2 2v12q0 2-2 2H4q-2 0-2-2V6q0-2 2-2Z M12 4v16 M12 12h10",
    "side2": "M4 4h16q2 0 2 2v12q0 2-2 2H4q-2 0-2-2V6q0-2 2-2Z M12 4v16 M12 12h10",
    "window": "M5 4h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V6q0-2 2-2Z M3 9h18 M6 6.5h.5 M9 6.5h.5",
    "cube": "M12 2L2.8 7v10L12 22l9.2-5V7L12 2Z M3 7l9 5 9-5 M12 12v10",
    "more": "M5 12h.1 M12 12h.1 M19 12h.1",
    "pin": "M14 3l7 7-3 1-4 5-1 4-9-9 4-1 5-4Z M9 15l-6 6",
    "archive": "M3 4h18v5H3Z M5 9v11h14V9 M10 13h4",
    "detach": "M13 3h8v8 M21 3L10 14 M9 5H4v15h15v-5",
    "expand": "M4 10V4h6 M14 4h6v6 M20 14v6h-6 M10 20H4v-6",
    "shrink": "M10 4v6H4 M14 4v6h6 M20 14h-6v6 M4 14h6v6",
    "copy": "M9 8h10q2 0 2 2v9q0 2-2 2H10q-2 0-2-2v-9q0-2 1-2Z M15 5V3H5q-2 0-2 2v10h2",
    "check": "M4 12l5 5L20 6",
    "record": "M21 12a9 9 0 11-18 0 9 9 0 0118 0 M16 12a4 4 0 11-8 0 4 4 0 018 0",
    "shield": "M12 2l8 4v6q0 6-8 10-8-4-8-10V6Z M8 12l3 3 5-6",
    "refresh": "M20 10a8.5 8.5 0 10-1 7 M20 4v6h-6",
    "link": "M9 6l2-2a6 6 0 018 9l-2 2 M7 9l-2 2a6 6 0 008 9l2-2 M8 16l8-8",
    "save": "M3 3h14l4 4v14H3Z M8 3v6h8V3 M7 21v-8h10v8",
    "book": "M6 3h12v18l-6-4-6 4Z",
    "handoff": "M4 6h15l-4-4 M20 18H5l4 4",
    "key": "M13 9a5 5 0 109 3 6 6 0 00-9-3Z M13 11L3 21H1v-5l10-10 M18 8h.4",
    "trash": "M4 6h16 M6 6l1 15h10l1-15 M9 6V3h6v3 M10 10v7 M14 10v7",
    "account": "M17 7a5 5 0 11-10 0 5 5 0 0110 0 M3 21a9 7 0 0118 0",
    "info": "M22 12a10 10 0 11-20 0 10 10 0 0120 0 M12 11v5 M12 7v.5",
}


_tinted_icons = {}


def icon(name, color=SOFT, size=18):
    if name == "orbit":
        result = _avatar(appearance.CURRENT, size)
    else:
        result = _icon(name, appearance.accent() if color == MINT else color, size)
    if (color == MINT or name == "orbit") and not result.isNull():
        _tinted_icons[result.cacheKey()] = (name, color, size)
    return result


def refresh_icon(icons, current, setter):
    if spec := icons.get(current.cacheKey()):
        setter(icon(*spec))


@lru_cache(maxsize=8)
def _avatar(hue, size):
    result = QIcon()
    image = appearance.artwork("pulse", hue)
    for scale in (1, 2, 3):
        pm = QPixmap.fromImage(image.scaledToWidth(size * scale, Qt.SmoothTransformation))
        pm.setDevicePixelRatio(scale)
        result.addPixmap(pm)
    return result


@lru_cache(maxsize=320)
def _icon(name, color, size):
    if not name:
        return QIcon()
    wide = "3.4" if name == "more" else "1.65"
    fill = color if name in ("stop", "hangup") else "none"
    accent = ""
    if name in ("side1", "side2"):
        y = 6 if name == "side1" else 14
        accent = f'<rect x="14" y="{y}" width="6" height="4" rx="0.8" fill="{color}"/>'
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path stroke="{color}" '
        f'fill="{fill}" stroke-linejoin="round" stroke-linecap="round" stroke-width="{wide}" d="{PATHS[name]}"/>{accent}</svg>'
    )
    result = QIcon()
    renderer = QSvgRenderer(QByteArray(svg.encode()))
    for scale in (1, 2, 3):
        pm = QPixmap(size * scale, size * scale)
        pm.fill(Qt.transparent)
        painter = QPainter(pm)
        renderer.render(painter, QRectF(pm.rect()))
        painter.end()
        pm.setDevicePixelRatio(scale)
        result.addPixmap(pm)
    return result


def setup(app):
    from PySide6.QtCore import QDir

    QDir.setSearchPaths("pmassets", [str(Path(__file__).resolve().parent)])
    app.setStyle("Fusion")
    font = QFont("Segoe UI Variable Text" if sys.platform == "win32" else "Helvetica Neue")
    if sys.platform == "win32":
        font.setFamilies(["Segoe UI Variable Text", "Segoe UI", "Arial"])
    else:
        font.setFamilies(["Helvetica Neue", "Arial"])
    font.setPixelSize(14)
    app.setFont(font)
    app.setWindowIcon(QIcon(ICON))
    p = QPalette()
    for role, color in (
        (QPalette.Window, INK),
        (QPalette.Base, "#181b20"),
        (QPalette.Button, "#21252b"),
        (QPalette.WindowText, TEXT),
        (QPalette.Text, TEXT),
        (QPalette.ToolTipText, TEXT),
        (QPalette.ButtonText, TEXT),
        (QPalette.Link, MINT),
        (QPalette.Highlight, "#266860"),
        (QPalette.PlaceholderText, GHOST),
        (QPalette.HighlightedText, "#ffffff"),
    ):
        p.setColor(role, QColor(color))
    app.setPalette(p)
    appearance.apply(app, None, force=True)


def box(parent=None, *, row=False, margin=0, gap=0):
    layout = QHBoxLayout(parent) if row else QVBoxLayout(parent)
    layout.setContentsMargins(*((margin,) * 4 if isinstance(margin, int) else margin))
    layout.setSpacing(gap)
    return layout


def panel(name="", **kwargs):
    result = QFrame()
    result.setObjectName(name)
    return result, box(result, **kwargs)


def line(vertical=False):
    f = QFrame()
    f.setObjectName("divider")
    if vertical:
        f.setFixedWidth(1)
    else:
        f.setFixedHeight(1)
    return f


def clear(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout():
            clear(item.layout())


def label_ink(label, color):
    if color == MINT:
        label.setProperty("pmAccent", True)
        return ""
    return f"color:{color};"


def text(value="", size=14, color=TEXT, bold=False, wrap=False):
    w = QLabel(str(value))
    w.setTextFormat(Qt.PlainText)
    w.setWordWrap(wrap)
    ink = label_ink(w, color)
    w.setStyleSheet(
        f"{ink} font-size:{size}px; font-weight:{600 if bold else 400}; background:transparent;"
    )
    return w


class Elide(QLabel):
    def __init__(self, value="", *, size=14, bold=False, color=TEXT):
        super().__init__()
        self.setTextFormat(Qt.PlainText)
        ink = label_ink(self, color)
        self.setStyleSheet(
            f"{ink} font-size:{size}px; font-weight:{600 if bold else 400}; background:transparent"
        )
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(15)
        self.setText(value)

    def setText(self, title):
        self.full = str(title)
        self.render()

    def render(self):
        shortened = self.fontMetrics().elidedText(self.full, Qt.ElideRight, self.width())
        super().setText(shortened)
        self.setToolTip(self.full if shortened != self.full else "")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.render()


def button(name, hint, callback=None, *, label="", style="", size=32, color=SOFT, pixels=17):
    b = QPushButton()
    b.setFlat(True)
    b.setObjectName(style)
    b.setAutoDefault(False)
    b.setIcon(icon(name, color, pixels))
    b.setIconSize(QSize(pixels, pixels))
    if label:
        b.setText(label.replace("&", "&&"))
        b.setFixedHeight(size)
    else:
        b.setFixedSize(size, size)
    b.setCursor(Qt.PointingHandCursor)
    b.setAccessibleName(hint)
    b.setToolTip(hint)
    if not label.strip() or style in ("compact", "access", "cubeButton", "newChat"):
        b.installEventFilter(hints())
    if callback:
        b.clicked.connect(lambda checked=False: callback())
    return b


def action(menu, name, title, cb, *, color=SOFT, checked=None, enabled=True):
    act = menu.addAction(icon(name, color), title.replace("&", "&&"))
    act.setEnabled(enabled)
    if checked is not None:
        act.setCheckable(True)
        act.setChecked(checked)
    act.triggered.connect(lambda state=False: cb())
    return act


def pop(anchor, menu, above=True, align_right=False):
    menu.setAttribute(Qt.WA_DeleteOnClose)
    menu.ensurePolished()
    size = menu.sizeHint()
    pos = anchor.mapToGlobal(QPoint(0, 0))
    win = anchor.window().frameGeometry()
    x = pos.x() + (anchor.width() - size.width() if align_right else 0)
    y = pos.y() - size.height() - 5 if above else pos.y() + anchor.height() + 4
    menu.popup(
        QPoint(
            max(win.left() + 5, min(win.right() - size.width() - 5, x)),
            max(win.top() + 5, min(win.bottom() - size.height() - 5, y)),
        )
    )


def scroll(body):
    view = QScrollArea()
    view.setWidgetResizable(True)
    view.setFrameShape(QFrame.NoFrame)
    view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    view.setWidget(body)
    return view


def ask(parent, heading, message, ok=None):
    dialog = QMessageBox(parent)
    dialog.setIcon(QMessageBox.Question)
    dialog.setWindowTitle("Proto-Mind")
    dialog.setTextFormat(Qt.PlainText)
    dialog.setText(heading)
    dialog.setInformativeText(str(message))
    allowed = dialog.addButton(ok or t("Continue", "Продолжить"), QMessageBox.AcceptRole)
    cancel = dialog.addButton(t("Cancel", "Отмена"), QMessageBox.RejectRole)
    dialog.setDefaultButton(cancel)
    dialog.exec()
    return dialog.clickedButton() == allowed


def warn(parent, message, heading="Proto-Mind"):
    dialog = QMessageBox(parent)
    dialog.setWindowTitle("Proto-Mind")
    dialog.setIcon(QMessageBox.Warning)
    dialog.setTextFormat(Qt.PlainText)
    dialog.setText(str(message)[:2000])
    dialog.exec()


class Sheet(QDialog):
    def __init__(self, parent, title, width=530, height=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowModality(Qt.WindowModal)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        # With display scaling a 1366px laptop can have fewer than 500
        # logical pixels above the taskbar. Keep the buttons reachable even
        # when a form or its translated labels require more room.
        area = (parent.screen() if parent else self.screen()).availableGeometry()
        available = QSize(max(300, area.width() - 28), max(240, area.height() - 56))
        requested = QSize(width, height or 250)
        self.resize(requested.boundedTo(available))
        if (
            requested.height() > available.height()
            or requested.width() > available.width()
            or available.height() < 500
        ):
            content = QFrame()
            viewport = QScrollArea()
            viewport.setFrameShape(QFrame.NoFrame)
            viewport.setWidgetResizable(True)
            viewport.setWidget(content)
            box(self).addWidget(viewport)
        else:
            content = self
        self.body = box(content, margin=20, gap=12)
        self.body.addWidget(text(title, 20, TEXT, True))

    def field(self, title, value="", placeholder="", *, secret=False):
        w = QLineEdit(value)
        w.setPlaceholderText(placeholder)
        w.setAccessibleName(title)
        if secret:
            w.setEchoMode(QLineEdit.Password)
        self.body.addWidget(text(title, 13, SOFT))
        self.body.addWidget(w)
        return w

    def buttons(self, title, cb):
        row = box(row=True, gap=8)
        row.addStretch()
        cancel = t("Cancel", "Отмена")
        row.addWidget(button("", cancel, self.reject, label=cancel, style="neutral"))
        self.acceptButton = button("", title, cb, label=title, style="primary")
        row.addWidget(self.acceptButton)
        self.body.addLayout(row)


def report(parent, heading, value, *, code=False, size=(660, 500)):
    d = Sheet(parent, heading, *size)
    field = QPlainTextEdit()
    field.setReadOnly(True)
    field.setPlainText(str(value))
    if code:
        field.setObjectName("mono")
    d.body.addWidget(field, 1)
    d.show()
    return d


class _Events(QObject):
    ready = Signal(object, str)


class _Job(QRunnable):
    def __init__(self, fn):
        super().__init__()
        self.events = _Events()
        self.fn = fn

    def run(self):
        try:
            result = self.fn()
        except Exception as exc:
            self.events.ready.emit(None, str(exc))
        else:
            self.events.ready.emit(result, "")


class Background(QObject):
    """Only deliver a worker result to its live Qt owner on the UI thread."""

    def __init__(self, parent, fn, callback):
        super().__init__(QApplication.instance())
        self.owner, self.cb = parent, callback
        self.job = _Job(fn)
        self.job.events.ready.connect(self.receive, Qt.QueuedConnection)
        QThreadPool.globalInstance().start(self.job)

    def receive(self, value, error):
        if isValid(self.owner):
            self.cb(value, error)
        self.deleteLater()
