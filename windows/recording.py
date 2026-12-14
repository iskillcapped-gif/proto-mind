"""User-directed capture. Only the selected window or display is recorded."""

from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtMultimedia import (
    QAudioInput,
    QMediaCaptureSession,
    QMediaDevices,
    QMediaFormat,
    QMediaRecorder,
    QScreenCapture,
    QWindowCapture,
)
from PySide6.QtWidgets import QCheckBox, QComboBox, QFileDialog

from windows.design import GOLD, MINT, SOFT, Sheet, box, button, text
from windows.language import t


class Capture(Sheet):
    recorded = Signal(str)

    def __init__(self, parent, *, target=None, filename=None, seconds=180):
        super().__init__(parent, t("Record an example", "Записать пример"), 475, 298)
        self.target = target
        self.filename = filename
        self.limit = seconds
        self.capturing = False
        self.stopping = False
        self.source = None
        self.audio = None
        self.seconds = 0
        self.error = ""
        self.sources = []
        self.recorder = QMediaRecorder(self)
        self.session = QMediaCaptureSession(self)
        self.session.setRecorder(self.recorder)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        choices = box(row=True, gap=5)
        self.choice = QComboBox()
        self.choice.setMinimumWidth(215)
        self.choice.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        choices.addWidget(self.choice, 1)
        self.refresh = button("refresh", t("Refresh windows", "Обновить окна"), self.populate)
        choices.addWidget(self.refresh)
        self.body.addLayout(choices)
        self.populate()
        self.mic = QCheckBox(t("Include microphone", "Записать микрофон"))
        self.mic.setEnabled(target is None and bool(QMediaDevices.audioInputs()))
        self.body.addWidget(self.mic)
        self.hint = text(
            t(
                "A local recording is saved first. Preview the excerpt before sending anything.",
                "Запись сохраняется локально. Перед отправкой можно выбрать и проверить фрагмент.",
            ),
            13,
            SOFT,
            wrap=True,
        )
        self.body.addWidget(self.hint, 1)
        self.status = text("", 14, GOLD, True, True)
        self.body.addWidget(self.status)
        caption = t("Record", "Начать запись")
        self.toggle = button(
            "record", caption, self.click, label="  " + caption, style="neutral", size=38, color=MINT
        )
        self.body.addWidget(self.toggle)
        self.timer = QTimer(self, interval=250)
        self.timer.timeout.connect(self.tick)
        self.recorder.errorOccurred.connect(lambda *_: self.failed(self.recorder.errorString()))
        self.recorder.recorderStateChanged.connect(self.state)
        self.recorder.setQuality(QMediaRecorder.NormalQuality)
        self.recorder.setVideoFrameRate(24)
        self.recorder.setVideoResolution(QSize(1920, 1080))

    def populate(self):
        self.choice.clear()
        self.sources = []
        if self.target is not None:
            self.choice.addItem(self.target.description())
            self.sources.append(("window", self.target))
            self.choice.setEnabled(False)
            self.refresh.hide()
            return
        for win in QWindowCapture.capturableWindows():
            name = win.description().strip()
            if win.isValid() and name and name != self.windowTitle():
                self.sources.append(("window", win))
                self.choice.addItem(t("Window   ·   ", "Окно   ·   ") + name[:120])
        for i, screen in enumerate(QGuiApplication.screens()):
            self.sources.append(("display", screen))
            self.choice.addItem(t("Entire screen ", "Весь экран ") + str(i + 1) + "   ·   " + screen.name())
        self.choice.setPlaceholderText(t("Choose a window or screen", "Выберите окно или экран"))
        self.choice.setCurrentIndex(-1)

    def click(self):
        if self.capturing:
            return self.stop()
        if self.choice.currentIndex() < 0:
            self.status.setText(t("Select a recording source.", "Выберите источник записи."))
            return
        if self.filename is None:
            proposed = str(Path.home() / "Videos" / ("Proto-Mind-" + time.strftime("%Y%m%d-%H%M%S") + ".mkv"))
            chosen, _ = QFileDialog.getSaveFileName(
                self, t("Save recording", "Сохранить запись"), proposed, "Matroska (*.mkv)"
            )
            if not chosen:
                return
            path = Path(chosen)
        else:
            path = Path(self.filename)
        if path.exists():
            self.status.setText(t("Choose a new filename.", "Выберите новое имя файла."))
            return
        self.record(path)

    def record(self, path):
        if self.capturing or self.choice.currentIndex() < 0 or path.exists():
            raise ValueError("Invalid capture source or output.")
        kind, value = self.sources[self.choice.currentIndex()]
        if kind == "window":
            if not value.isValid():
                self.status.setText(t("That window is closed.", "Это окно закрыто."))
                return
            self.source = QWindowCapture(self)
            self.source.setWindow(value)
            self.session.setWindowCapture(self.source)
        else:
            if value not in QGuiApplication.screens():
                self.status.setText(t("Refresh the list of displays.", "Обновите список экранов."))
                return
            self.source = QScreenCapture(self)
            self.source.setScreen(value)
            self.session.setScreenCapture(self.source)
        self.source.errorOccurred.connect(
            lambda *_: self.failed(self.source.errorString()) if self.source else None
        )
        if self.mic.isChecked() and self.target is None:
            self.audio = QAudioInput(self)
            self.session.setAudioInput(self.audio)
        fmt = QMediaFormat(QMediaFormat.Matroska)
        fmt.setVideoCodec(QMediaFormat.VideoCodec.VP8)
        if self.audio:
            fmt.setAudioCodec(QMediaFormat.AudioCodec.Opus)
        self.recorder.setMediaFormat(fmt)
        self.recorder.setOutputLocation(QUrl.fromLocalFile(str(path)))
        self.error = ""
        self.capturing = True
        self.started = time.monotonic()
        self.toggle.setText(t("  Stop and review", "  Остановить и посмотреть"))
        self.status.setText(t("Starting…", "Запускаю запись…"))
        self.mic.setEnabled(False)
        self.choice.setEnabled(False)
        self.refresh.setEnabled(False)
        self.timer.start()
        self.source.start()
        if self.capturing and not self.error:
            self.recorder.record()

    def tick(self):
        self.seconds = int(time.monotonic() - self.started)
        if self.seconds >= self.limit or self.stopping:
            if not self.stopping:
                self.stop()
            return
        if self.capturing and self.recorder.recorderState() == QMediaRecorder.RecordingState:
            self.status.setText(
                "●  REC    "
                + f"{self.seconds // 60:02}:{self.seconds % 60:02}  /  {self.limit // 60:02}:{self.limit % 60:02}"
            )
        elif self.seconds > 8:
            self.failed(t("No video frames.", "Кадры не поступают."))

    def failed(self, reason):
        if self.error or not self.capturing:
            return
        self.error = reason or t("Recording unavailable.", "Запись недоступна.")
        QTimer.singleShot(0, self, self.stop)

    def stop(self):
        if not self.capturing or self.stopping:
            return
        self.stopping = True
        self.toggle.setEnabled(False)
        self.status.setText(t("Saving recording…", "Сохраняю запись…"))
        if self.recorder.recorderState() == QMediaRecorder.StoppedState:
            self.finish()
        else:
            self.recorder.stop()

    def state(self, state):
        if state == QMediaRecorder.StoppedState and self.capturing:
            QTimer.singleShot(0, self, self.finish)

    def finish(self):
        if not self.capturing:
            return
        self.timer.stop()
        self.capturing = False
        self.stopping = False
        self.session.setAudioInput(None)
        if self.audio:
            self.audio.deleteLater()
            self.audio = None
        if self.source:
            self.source.stop()
            self.session.setWindowCapture(None)
            self.session.setScreenCapture(None)
            self.source.deleteLater()
            self.source = None
        path = Path(self.recorder.actualLocation().toLocalFile())
        if self.error or not path.is_file() or path.stat().st_size < 256:
            self.status.setText(self.error or t("No recording was saved.", "Запись не сохранилась."))
            self.toggle.setText(t("Try again", "Повторить"))
            self.toggle.setEnabled(True)
            self.choice.setEnabled(self.target is None)
            self.refresh.setEnabled(True)
            self.mic.setEnabled(self.target is None and bool(QMediaDevices.audioInputs()))
            return
        self.recorded.emit(str(path))
        self.accept()

    def reject(self):
        if self.capturing:
            return self.stop()
        super().reject()

    def closeEvent(self, event):
        if self.capturing:
            self.stop()
            event.ignore()
        else:
            super().closeEvent(event)
