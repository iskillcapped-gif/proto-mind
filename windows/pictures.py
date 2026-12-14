"""On-demand, digest-checked picture thumbnails and an independent pan/zoom viewer."""

from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QImageReader,
    QPainter,
    QPainterPath,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsScene,
    QGraphicsView,
    QPushButton,
    QWidget,
)

from proto_mind.native_images import _dimensions
from windows import shelf
from windows.design import MINT, SOFT, Background, Elide, Sheet, box, button, icon
from windows.language import t


def image_bytes(host, row):
    profile = host.store.profile
    keep = None
    if row.get("id"):
        # Re-read retention state after a copy was saved or forgotten. Never re-use
        # a cached picture for other file actions or as the input to a new turn.
        value = host.store.db.execute(
            "SELECT retained FROM sent_files WHERE id=? AND digest=?", (row["id"], row["digest"])
        ).fetchone()
        if value and value[0]:
            keep = shelf.copy_bytes(host.store, row)

    def read(thumb):
        raw = keep if keep else shelf.read_source(profile, row)
        raw = shelf.checked(row, raw)
        mime, w, h = _dimensions(raw, Path(row["path"]).suffix.lower())
        buffer = QBuffer()
        buffer.setData(raw)
        buffer.open(QIODevice.ReadOnly)
        reader = QImageReader(buffer, b"PNG" if mime == "image/png" else b"JPEG")
        reader.setAutoTransform(True)
        if thumb and max(w, h) > 320:
            reader.setScaledSize(QSize(w, h).scaled(320, 320, Qt.KeepAspectRatio))
        image = reader.read()
        if image.isNull():
            raise ValueError("Unreadable image.")
        return image

    return read


class Thumbnail(QPushButton):
    def __init__(self, host, parent, row, width, height):
        super().__init__()
        self.host, self.source_parent, self.row = host, parent, row
        self.picture = None
        self.started = False
        self.setFixedSize(width, height)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(t("View ", "Открыть ") + row["name"])
        self.setToolTip(row["name"])
        self.clicked.connect(self.view)
        self.setIcon(icon("image"))

    def paintEvent(self, event):
        if not self.started:
            self.started = True
            try:
                read = image_bytes(self.host, self.row)
            except (ValueError, OSError):
                self.missing()
            else:
                Background(self, lambda: read(True), self.painted)
        if not self.picture:
            return super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        frame = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        shape = QPainterPath()
        shape.addRoundedRect(frame, 9, 9)
        p.setClipPath(shape)
        p.fillRect(frame, QColor("#171c21"))
        size = self.picture.size().scaled(self.size(), Qt.KeepAspectRatio)
        p.drawPixmap(
            (self.width() - size.width()) // 2,
            (self.height() - size.height()) // 2,
            size.width(),
            size.height(),
            self.picture,
        )
        p.setClipping(False)
        p.setPen(QColor(MINT if self.underMouse() or self.hasFocus() else "#3c464d"))
        p.drawPath(shape)
        p.end()

    def painted(self, data, error):
        if error:
            return self.missing()
        self.picture = QPixmap.fromImage(data)
        self.update()

    def missing(self):
        self.setToolTip(t("Image missing or changed", "Изображение недоступно или изменилось"))
        self.setEnabled(False)

    def view(self):
        d = Picture(self.source_parent, self.host, self.row)
        d.show()


def draft(host, parent, item, remove):
    spec = item["spec"]
    row = dict(kind="images", name=item["name"], path=spec["path"], digest=spec["sha256"])
    holder = QWidget()
    holder.setFixedSize(70, 62)
    thumbnail = Thumbnail(host, parent, row, 64, 56)
    thumbnail.setParent(holder)
    thumbnail.move(0, 5)
    clear = button(
        "close", t("Remove image", "Убрать изображение"), remove, style="neutral", size=22, pixels=13
    )
    clear.setParent(holder)
    clear.setStyleSheet("border-radius:11px;background:#222a31;border:1px solid #4b565e;")
    clear.move(48, 0)
    return holder


def previews(host, parent, seq, width):
    pictures = [r for r in shelf.entries(host.store, seq=seq) if r["kind"] == "images"]
    if not pictures:
        return None
    line = box(row=True, gap=5)
    visible = pictures[: min(4, max(1, (width - 60) // 90))]
    w = min(180, max(50, (width - 52) // len(visible) - 6))
    for row in visible:
        line.addWidget(Thumbnail(host, parent, row, w, min(110, w)))
    line.addStretch()
    return line


class Canvas(QGraphicsView):
    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setRenderHints(QPainter.SmoothPixmapTransform | QPainter.Antialiasing)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setStyleSheet("QGraphicsView{border:0;border-radius:12px;background:#090b0e}")
        self.fitted = True
        self.pix = None

    def wheelEvent(self, evt):
        delta = evt.angleDelta().y() or evt.pixelDelta().y()
        if delta:
            self.zoom(1.2 if delta > 0 else 1 / 1.2)
        evt.accept()

    def mouseDoubleClickEvent(self, evt):
        if self.fitted:
            self.zoom(max(2, 1 / self.transform().m11()))
        else:
            self.fit()
        evt.accept()

    def zoom(self, change):
        if self.pix is None:
            return
        level = self.transform().m11()
        factor = max(0.01, min(16, level * change)) / level
        self.fitted = False
        self.scale(factor, factor)

    def fit(self):
        if self.pix is None:
            return
        self.fitted = True
        self.resetTransform()
        if self.pix.width() > self.viewport().width() - 6 or self.pix.height() > self.viewport().height() - 6:
            self.fitInView(self.sceneRect(), Qt.KeepAspectRatio)
        self.centerOn(self.sceneRect().center())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.fitted:
            self.fit()


class Picture(Sheet):
    def __init__(self, parent, host, row):
        super().__init__(parent, t("Image", "Изображение"), 840, 585)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)
        self.canvas = canvas = Canvas()
        self.body.addWidget(canvas, 1)
        footer = box(row=True, gap=8)
        self.file = Elide(row["name"], color=SOFT, size=13)
        footer.addWidget(self.file, 1)
        footer.addWidget(button("copy", t("Copy image", "Скопировать изображение"), self.copy))
        for key, fn in (
            ("−", lambda: canvas.zoom(1 / 1.3)),
            (t("Fit", "Вписать"), canvas.fit),
            ("+", lambda: canvas.zoom(1.3)),
        ):
            footer.addWidget(button("", key, fn, label=key, style="neutral"))
        self.body.addLayout(footer)
        self.short = QShortcut("Ctrl+C", self)
        self.short.activated.connect(self.copy)

        def viewed(data, error):
            if error:
                self.file.setText(t("Image missing or changed", "Файл отсутствует или изменился"))
                return
            canvas.pix = QPixmap.fromImage(data)
            canvas.scene().addPixmap(canvas.pix)
            canvas.fit()
            self.file.setText(row["name"] + "  ·  " + str(data.width()) + " × " + str(data.height()))

        try:
            read = image_bytes(host, row)
        except (ValueError, OSError):
            viewed(None, True)
        else:
            Background(self, lambda: read(False), viewed)

    def copy(self):
        if self.canvas.pix is not None:
            QApplication.clipboard().setPixmap(self.canvas.pix)
