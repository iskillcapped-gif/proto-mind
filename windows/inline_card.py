"""In-place launch, source and preview controls for a finished answer."""
from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication, QFrame, QPlainTextEdit, QSizePolicy

from windows.inline_document import InlineDocument
from windows.design import Elide, MINT, SOFT, box, button, icon, panel, text
from windows.language import t


class InlineCard(QFrame):
    def __init__(self, document: InlineDocument, scroll, close_example=None):
        super().__init__()
        self.document = document
        self.scroll = scroll
        self.example = close_example is not None
        self.surface = self.code = None
        self.expanded = self.source_visible = self.error = False
        self.setObjectName("card")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.stack = box(self, margin=(7, 5, 7, 7), gap=4)
        header = box(row=True, margin=(3, 0, 0, 0), gap=2)
        self.stack.addLayout(header)
        name = (
            t("Interactive demo", "Интерактив · Пример")
            if self.example else document.title or t("Interactive", "Интерактив")
        )
        # The shared elided label also uses its text as a Qt rich tooltip.
        header.addWidget(Elide(name.replace("<", "‹").replace(">", "›"), size=13, bold=True, color=MINT), 1)
        self.toggle = button("code", t("Source code", "Исходный код"), self.toggle_source, size=26)
        self.copy = button("copy", t("Copy code", "Копировать код"), self.copy_source, size=26)
        self.reset = button("refresh", t("Restart", "Запустить заново"), self.run, size=26)
        self.expand = button("expand", t("Expand", "Увеличить"), self.resize_preview, size=26)
        self.stop = (
            button("close", t("Close demo", "Закрыть пример"), close_example, size=26)
            if self.example else button("stop", t("Stop", "Остановить"), self.halt, size=26)
        )
        for item in (self.toggle, self.copy, self.reset, self.expand, self.stop):
            header.addWidget(item)
        self.launch, controls = panel(row=True, margin=(3, 5, 3, 5), gap=12)
        self.stack.addWidget(self.launch)
        run_label = t("Run", "Запустить")
        self.play = button("play", run_label, self.run, label=" " + run_label, style="tag", color=MINT, size=31)
        controls.addWidget(self.play)
        self.hint = text(size=12, color=SOFT, wrap=True)
        controls.addWidget(self.hint, 1)
        self.sync()
        if self.example:
            self.run()

    @staticmethod
    def describe(control, symbol, label):
        control.setIcon(icon(symbol))
        control.setToolTip(label)
        control.setAccessibleName(label)

    def sync(self):
        running = self.surface is not None
        self.describe(self.toggle, "play" if self.source_visible else "code",
                      t("Back to preview", "К интерактиву") if self.source_visible else t("Source code", "Исходный код"))
        self.describe(self.expand, "shrink" if self.expanded else "expand",
                      t("Shrink", "Уменьшить") if self.expanded else t("Expand", "Увеличить"))
        self.copy.setVisible(self.source_visible)
        self.reset.setVisible(running and not self.source_visible)
        self.stop.setVisible(self.example or running)
        self.expand.setVisible(running or self.source_visible)
        self.launch.setVisible(not running and not self.source_visible)
        self.hint.setText(
            t("Preview unavailable. Retry or view the code.", "Не удалось открыть. Можно повторить или посмотреть код.")
            if self.error else t("Runs locally. Keep personal data out of this preview.",
                                 "Код из ответа работает локально. Не вводите личные данные.")
        )
        for widget, visible in ((self.surface, not self.source_visible), (self.code, self.source_visible)):
            if widget is not None:
                widget.setVisible(visible)
        self.fit()
        self.updateGeometry()

    def fit(self):
        available = self.scroll.viewport().height() - 96
        height = min(720, max(368, available)) if self.expanded else min(318, max(240, available))
        for widget in (self.surface, self.code):
            if widget is not None and widget.height() != height:
                widget.setFixedHeight(height)

    def reveal(self):
        QTimer.singleShot(0, self, lambda: self.scroll.ensureWidgetVisible(self, 0, 6))

    def toggle_source(self):
        if self.code is None:
            self.code = QPlainTextEdit(self)
            self.code.setReadOnly(True)
            self.code.setLineWrapMode(QPlainTextEdit.NoWrap)
            self.code.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
            self.code.setPlainText(self.document.source)
            self.stack.addWidget(self.code)
        self.source_visible = not self.source_visible
        self.sync()
        if self.source_visible:
            self.reveal()

    def copy_source(self):
        QApplication.clipboard().setText(self.document.source)
        self.copy.setIcon(icon("check", MINT))
        QTimer.singleShot(1600, self, lambda: self.copy.setIcon(icon("copy")))

    def resize_preview(self):
        self.expanded = not self.expanded
        self.sync()
        if self.expanded:
            self.reveal()

    def release(self):
        surface, self.surface = self.surface, None
        if surface is not None:
            surface.failed.disconnect(self.failed)
            surface.view.stop()
            self.stack.removeWidget(surface)
            surface.hide()
            surface.deleteLater()

    def failed(self):
        if self.sender() == self.surface:
            self.error = True
            self.release()
            self.sync()

    def halt(self):
        self.release()
        self.expanded = self.source_visible = False
        self.sync()

    def run(self):
        self.release()
        self.error = False
        try:
            from windows.inline_web import PreviewSurface

            self.surface = PreviewSurface(self.document.isolated_html(), self)
            self.surface.failed.connect(self.failed)
            self.stack.addWidget(self.surface)
        except (ImportError, OSError, ValueError, RuntimeError):
            self.error = True
        self.sync()
        self.reveal()
