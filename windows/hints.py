"""One non-activating hint for icon buttons, including the floating controls."""

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QCursor, QGuiApplication
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid


def place_hint(anchor, size, screen, *, below=False):
    """Stay clear of the whole floating control, even at a monitor edge."""
    gap = 8
    above_y = anchor.top() - gap - size.height()
    below_y = anchor.bottom() + gap + 1
    y = below_y if below else above_y
    if not below and above_y < screen.top():
        y = below_y
    elif below and below_y + size.height() > screen.bottom() + 1:
        y = above_y
    x = anchor.center().x() - size.width() // 2
    if y < screen.top() or y + size.height() > screen.bottom() + 1:
        x = anchor.right() + gap + 1
        if x + size.width() > screen.right() + 1:
            x = anchor.left() - size.width() - gap
        y = anchor.center().y() - size.height() // 2
    return QPoint(
        max(screen.left(), min(x, screen.right() + 1 - size.width())),
        max(screen.top(), min(y, screen.bottom() + 1 - size.height())),
    )


def describe(widget, title):
    if widget.toolTip() != title:
        widget.setToolTip(title)
    if widget.accessibleName() != title:
        widget.setAccessibleName(title)


def hints():
    app = QApplication.instance()
    if not hasattr(app, "_pm_hints"):
        app._pm_hints = HoverHint()
    return app._pm_hints


class HoverHint(QWidget):
    def __init__(self):
        super().__init__(
            None,
            Qt.ToolTip
            | Qt.FramelessWindowHint
            | Qt.NoDropShadowWindowHint
            | Qt.WindowDoesNotAcceptFocus
            | Qt.WindowTransparentForInput
            | Qt.WindowStaysOnTopHint,
        )
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setFocusPolicy(Qt.NoFocus)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSizeConstraint(QLayout.SetNoConstraint)
        body = QFrame()
        self.body = body
        body.setObjectName("hoverHint")
        outer.addWidget(body)
        row = QHBoxLayout(body)
        row.setContentsMargins(11, 7, 11, 7)
        row.setSpacing(10)
        self.lines = QVBoxLayout()
        self.lines.setSpacing(3)
        row.addLayout(self.lines)
        self.title, self.detail, self.key = QLabel(), QLabel(), QLabel()
        for widget, name in ((self.title, "action"), (self.detail, "detail"), (self.key, "shortcut")):
            widget.setTextFormat(Qt.PlainText)
            widget.setObjectName(name)
        self.lines.addWidget(self.title)
        self.lines.addWidget(self.detail)
        row.addWidget(self.key)
        self.target = None
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.present)

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.ToolTip:
            return True  # Suppress the second, native tooltip.
        if kind == QEvent.Enter and obj.window().objectName() != "floatingCube":
            self.request(obj)
        elif obj is self.target:
            if kind in (QEvent.Leave, QEvent.Hide, QEvent.MouseButtonPress, QEvent.KeyPress, QEvent.Wheel):
                self.dismiss()
            elif kind == QEvent.ToolTipChange and self.isVisible():
                self.present()
        return False

    def dismiss(self):
        self.timer.stop()
        self.target = None
        self.hide()

    def request(self, target):
        if target is self.target:
            return
        fast = self.isVisible()
        self.dismiss()
        if target.toolTip() and not QApplication.mouseButtons():
            self.target = target
            self.timer.start(90 if fast else 520 if target.isWindow() else 290)

    def track_cube(self, cube, target):
        # A disabled microphone and an inactive tool window may not get Enter.
        # Reuse the cube's existing hit test instead of installing a desktop hook.
        if target is not None:
            self.request(target)
        elif self.target is not None and (not isValid(self.target) or self.target.window() is cube):
            self.dismiss()

    def present(self):
        obj = self.target
        if obj is None or not isValid(obj) or not obj.isVisible() or not obj.toolTip():
            return self.dismiss()
        mouse = QCursor.pos()
        if (
            not obj.rect().contains(obj.mapFromGlobal(mouse))
            or QApplication.mouseButtons()
            or QApplication.activePopupWidget()
        ):
            return self.dismiss()
        window = obj.window()
        floating = window.objectName() == "floatingCube"
        if floating and QApplication.activeModalWidget():
            return self.dismiss()
        area = (QGuiApplication.screenAt(mouse) or obj.screen()).availableGeometry().adjusted(5, 5, -5, -5)
        title, _, detail = obj.toolTip().partition("\n")
        name, _, key = title.rpartition("·")
        if name and key.strip().startswith(("Ctrl+", "Shift+", "Alt+")):
            title, key = name.strip(), key.strip()
        else:
            key = ""
        self.ensurePolished()
        self.key.setText(key)
        self.key.setVisible(bool(key))
        # The shortcut has its own column. A wide font or a localized key
        # should not consume the action's text budget on a roomy display.
        shortcut = self.key.sizeHint().width() + self.body.layout().spacing() if key else 0
        width = min(405, area.width() - 28 - shortcut)
        for widget, value in ((self.title, title), (self.detail, detail)):
            widget.setText(widget.fontMetrics().elidedText(value, Qt.ElideRight, max(30, width)))
            widget.setVisible(bool(value))
        # Text and visibility changes invalidate the nested layout on the
        # next event turn. Measure the new card before clamping it to a screen.
        self.lines.invalidate()
        self.body.layout().invalidate()
        self.resize(self.body.sizeHint())
        anchor = window if floating else obj
        rect = QRect(anchor.mapToGlobal(QPoint()), anchor.size())
        self.move(place_hint(rect, self.size(), area, below=floating and obj is not window))
        self.show()
