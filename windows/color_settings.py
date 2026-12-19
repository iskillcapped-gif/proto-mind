"""Compact, keyboard-accessible color controls for the Windows settings page."""
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QPushButton, QSizePolicy, QSlider, QWidget

from windows import appearance
from windows.design import SOFT, box, button, text
from windows.language import t


class Swatch(QPushButton):
    def __init__(self, hue):
        super().__init__()
        self.hue = hue
        self.setAccessibleName(appearance.title(hue))
        self.setToolTip(appearance.title(hue))
        self.setObjectName("hue." + str(hue if hue is not None else -1))
        self.setCheckable(True)
        self.setAutoDefault(False)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(38)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumWidth(18)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        d = min(34, self.width()-2)
        ring = QRectF((self.width()-d)/2, (self.height()-d)/2, d, d)
        if self.isChecked() or self.hasFocus() or self.underMouse():
            p.setPen(QPen(QColor("white" if self.hasFocus() else appearance.ink(self.hue)), 2 if self.isChecked() else 1))
            p.drawEllipse(ring)
        gradient = QLinearGradient(ring.bottomLeft(), ring.topRight())
        gradient.setColorAt(0, appearance.pigment(self.hue))
        gradient.setColorAt(1, QColor(appearance.ink(self.hue)))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(gradient))
        p.drawEllipse(ring.adjusted(4, 4, -4, -4))
        if self.isChecked():
            p.setPen(QPen(QColor("#0b1116"), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            c = ring.center()
            p.drawLine(int(c.x()-5), 19, int(c.x()-2), 22)
            p.drawLine(int(c.x()-2), 22, int(c.x()+5), 15)
        p.end()


class Spectrum(QSlider):
    def __init__(self):
        super().__init__(Qt.Horizontal)
        self.setObjectName("workspaceHue")
        self.setAccessibleName(t("Interface hue", "Оттенок интерфейса"))
        self.setRange(0, 359)
        self.setPageStep(10)
        self.setTracking(False)
        self.setFixedHeight(28)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        ramp = QLinearGradient(9, 0, self.width()-9, 0)
        for i in range(13):
            ramp.setColorAt(i/12, appearance.pigment(i*30 % 360, .22))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(ramp))
        p.drawRoundedRect(QRectF(7, 9.5, self.width()-14, 9), 4.5, 4.5)
        x = 9 + self.sliderPosition()*(self.width()-18)/359
        p.setPen(QPen(QColor("#ffffff"), 3 if self.hasFocus() else 2))
        p.setBrush(appearance.pigment(self.sliderPosition(), .22))
        p.drawEllipse(QRectF(x-7.5, 6.5, 15, 15))
        p.end()

    def move_to(self, event):
        self.setSliderPosition(round(max(0, min(1, (event.position().x()-9)/max(1, self.width()-18))) * 359))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setSliderDown(True)
            self.move_to(event)

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self.move_to(event)

    def mouseReleaseEvent(self, event):
        if self.isSliderDown():
            self.move_to(event)
            self.setSliderDown(False)

    def wheelEvent(self, event):
        event.ignore()  # Scrolling through settings must not change the theme.


class WorkspaceColors(QWidget):
    def __init__(self, store):
        super().__init__()
        self.store = store
        layout = box(self, gap=8)
        top = box(row=True, gap=8)
        self.cube = appearance.Mark("cube", 40)
        self.avatar = appearance.Mark("pulse", 40)
        top.addWidget(self.cube)
        top.addWidget(self.avatar)
        self.caption = text("", 14, bold=True)
        top.addWidget(self.caption, 1)
        name = t("Reset", "Сбросить")
        self.reset = button("refresh", name, lambda: self.select(None), label="  "+name, style="neutral", pixels=15)
        top.addWidget(self.reset)
        layout.addLayout(top)
        row = box(row=True, gap=2)
        self.buttons = []
        for hue in appearance.SWATCHES:
            swatch = Swatch(hue)
            swatch.clicked.connect(lambda _, h=hue: self.select(h))
            row.addWidget(swatch)
            self.buttons.append(swatch)
        layout.addLayout(row)
        self.slider = Spectrum()
        self.slider.sliderMoved.connect(self.preview)
        self.slider.valueChanged.connect(self.select)
        self.slider.sliderReleased.connect(self.finish_drag)
        layout.addWidget(self.slider)
        layout.addWidget(text(t("Choose a color or drag the slider for a custom hue. The windows, cube and avatar change together.",
                                "Выберите цвет или передвиньте ползунок. Окна, кубик и аватар меняют цвет вместе."),
                              13, SOFT, wrap=True))
        self.sync()

    def preview(self, hue):
        self.caption.setText(appearance.title(hue))
        for mark in (self.cube, self.avatar):
            mark.preview = hue
            mark.update()

    def finish_drag(self):
        if self.slider.value() == self.slider.sliderPosition():
            self.sync()

    def select(self, hue):
        if hue != appearance.CURRENT:
            appearance.select(self.store, hue)
        self.sync()

    def sync(self):
        hue = appearance.CURRENT
        self.reset.setEnabled(hue is not None)
        for swatch in self.buttons:
            swatch.setChecked(swatch.hue == hue)
        self.slider.blockSignals(True)
        self.slider.setValue(appearance.ORIGINAL if hue is None else hue)
        self.slider.blockSignals(False)
        self.preview(hue)
