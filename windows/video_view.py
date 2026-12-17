"""Video cards shared by the main chat, the side chats and sent messages."""
from __future__ import annotations

import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import Qt, QSize, QUrl
from PySide6.QtGui import QIcon, QPixmap, QPainter, QColor
from PySide6.QtWidgets import QFileDialog, QFrame, QScrollArea, QSizePolicy, QSlider
from shiboken6 import isValid

from windows.design import Background, GOLD, MINT, SOFT, Sheet, box, button, icon, panel, text
from windows.language import t
from windows.video_files import EXTENSIONS, inspect, plan, poster, specs, verified_copy


def duration(ms):
    seconds = ms // 1000
    if seconds >= 3600:
        return f"{seconds // 3600}:{seconds // 60 % 60:02}:{seconds % 60:02}"
    return f"{seconds // 60:02}:{seconds % 60:02}.{ms % 1000 // 100}"


def choose(host, key, parent):
    types = " ".join("*" + suffix for suffix in sorted(EXTENSIONS))
    files, _ = QFileDialog.getOpenFileNames(
        parent, t("Attach up to 6 videos · 2 GB each · 2 hours total", "До 6 видео · по 2 ГБ · до 2 часов в сумме"),
        host.store.chat(key).workspace, t("Videos", "Видео") + " (" + types + ")")
    if files:
        host.attach(key, parent, files)


def add(host, key, parent, paths):
    tasks = host.tasks
    if key in tasks.running or key in tasks.importing_videos or key in tasks.flow.maintenance:
        host.toast(t("Wait until this chat is ready.", "Дождитесь завершения текущей операции."), parent)
        return
    old = host.store.chat(key)
    scope = tasks.flow.scope(old)
    profile = host.store.profile.root
    stop = tasks.importing_videos[key] = threading.Event()
    host.chat_changed(key)

    def ready(items, error):
        if tasks.importing_videos.pop(key, None) is not stop or host.closing:
            return
        try:
            if stop.is_set():
                return
            if error:
                raise ValueError(error)
            chat = host.store.chat(key)
            if (chat.archived or key in tasks.running or tasks.flow.scope(chat) != scope
                    or specs(chat.attachments) != specs(old.attachments)):
                raise ValueError(t("Chat changed. Reattach the videos.", "Чат изменился. Добавьте видео заново."))
            # Treat the selection atomically, replacing duplicate sources only after validation.
            selected = {Path(item["spec"]["path"]) for item in items}
            result = [row for row in chat.attachments
                      if row["kind"] != "videos" or Path(row["spec"]["path"]) not in selected] + items
            plan(specs(result))
            host.store.update(key, attachments=result)
        except (OSError, ValueError, KeyError) as exc:
            host.toast(str(exc), parent if isValid(parent) else host)
        finally:
            host.chat_changed(key)

    Background(host, lambda: inspect(paths, profile, stop), ready)


class Player(Sheet):
    def __init__(self, parent, item, profile):
        super().__init__(parent, Path(item["path"]).name, 680, 486)
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        from PySide6.QtMultimediaWidgets import QVideoWidget

        self.stop = threading.Event()
        self.folder = tempfile.TemporaryDirectory(prefix="pm-play-", ignore_cleanup_errors=True)
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.audio.setMuted(not item["sound"])
        self.player.setAudioOutput(self.audio)
        video = QVideoWidget()
        video.setMinimumSize(212, 128)
        self.player.setVideoOutput(video)
        self.body.addWidget(video, 1)
        self.info = text(t("Verifying local file", "Проверяю локальный файл"), 12, SOFT, wrap=True)
        self.body.addWidget(self.info)
        row = box(row=True, gap=6)
        self.body.addLayout(row)
        self.play = button("play", t("Play / pause", "Воспроизвести или приостановить"), self.toggle)
        row.addWidget(self.play)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, item["duration"])
        self.slider.sliderMoved.connect(self.player.setPosition)
        row.addWidget(self.slider, 1)
        self.sound = button("audio" if item["sound"] else "mute", t("Preview sound", "Звук при просмотре"), self.toggle_sound)
        self.sound.setVisible(item["audio"])
        row.addWidget(self.sound)
        row.addWidget(button("close", t("Close", "Закрыть"), self.reject))
        self.player.positionChanged.connect(self.seek)
        self.player.playbackStateChanged.connect(self.playback)
        self.player.errorOccurred.connect(self.failed)
        self.finished.connect(self.close_media)
        self.play.setEnabled(False)
        self.slider.setEnabled(False)
        folder, cancel = self.folder, self.stop
        Background(self, lambda: verified_copy(item, profile, folder.name, cancel), self.ready)

    def ready(self, path, error):
        if self.stop.is_set():
            return
        if error:
            self.info.setText(error)
            return
        self.slider.setEnabled(True)
        self.play.setEnabled(True)
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        self.player.play()

    def failed(self, *_):
        self.info.setText(t("This video cannot be played locally.", "Не удалось воспроизвести видео на этом компьютере."))

    def toggle(self):
        if self.player.isPlaying():
            self.player.pause()
        else:
            self.player.play()

    def toggle_sound(self):
        self.audio.setMuted(not self.audio.isMuted())
        self.sound.setIcon(icon("mute" if self.audio.isMuted() else "audio"))

    def seek(self, position):
        if not self.slider.isSliderDown():
            self.slider.setValue(position)
        self.info.setText(duration(position) + " / " + duration(self.slider.maximum()))

    def playback(self, *_):
        self.play.setIcon(icon("pause" if self.player.isPlaying() else "play"))

    def close_media(self, *_):
        self.stop.set()
        self.player.stop()
        self.player.setSource(QUrl())
        self.folder.cleanup()


def cover(video):
    image = QPixmap(136, 90)
    image.fill(QColor("#191d22"))
    raw = poster(video["sha256"])
    with QPainter(image) as draw:
        frame = QPixmap()
        if raw and frame.loadFromData(raw):
            frame = frame.scaled(image.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            draw.drawPixmap((136 - frame.width()) // 2, (90 - frame.height()) // 2, frame)
        draw.setRenderHint(QPainter.Antialiasing)
        draw.setBrush(QColor(0, 0, 0, 145))
        draw.setPen(Qt.NoPen)
        draw.drawEllipse(45, 22, 46, 46)
        draw.drawPixmap(55, 31, icon("play", "#ffffff", 28).pixmap(28, 28))
    return QIcon(image)


def strip(view, videos, *, editing=False):
    key = view.key
    host = view.host
    block, body = panel(gap=2)
    block.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
    try:
        batches = plan(videos)
    except ValueError as exc:
        body.addWidget(text(str(exc), 12, GOLD, wrap=True))
        return block

    def edit(item, remove):
        if view.key != key or key in host.tasks.running or key in host.tasks.importing_videos:
            return
        rows = host.store.chat(key).attachments
        for i, row in enumerate(rows):
            if row["kind"] == "videos" and row["spec"] == item:
                if remove:
                    rows.pop(i)
                else:
                    row["spec"]["sound"] = not item["sound"]
                host.store.update(key, attachments=rows)
                host.chat_changed(key)
                return

    scroll = QScrollArea()
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    scroll.setWidgetResizable(True)
    scroll.setStyleSheet("QScrollArea { background: transparent; border: 0 } QScrollBar:horizontal { height: 7px; }")
    scroll.setFixedHeight(71)
    content, cards = panel(row=True, gap=7)
    scroll.setWidget(content)
    body.addWidget(scroll)
    for i, item in enumerate(videos, 1):
        name = Path(item["path"]).name
        card, layout = panel("videoChip", row=True, margin=4, gap=5)
        card.setStyleSheet("QFrame#videoChip {border-radius:10px; background:rgba(142,160,182,26);}")
        card.setFixedHeight(59)
        title = view.fontMetrics().elidedText(name, Qt.ElideMiddle, 92)
        short = f"#{i}  {duration(item['duration'])}"
        play = button("play", t("Play ", "Открыть ") + name,
                      lambda item=item: Player(view, item, host.store.profile.root).show(),
                      label=" " + title + "\n " + short, size=50)
        play.setFixedWidth(172)
        play.setStyleSheet("QPushButton {padding:0; font-size:12px; text-align:left; border-radius:6px;}"
                           "QPushButton:hover {background:rgba(142,160,182,36);}")
        play.setIconSize(QSize(67, 44))
        play.setIcon(cover(item))
        layout.addWidget(play)
        actions = box(gap=1)
        layout.addLayout(actions)
        if editing:
            actions.addWidget(button("close", t("Remove video", "Убрать видео"),
                                     lambda item=item: edit(item, True), size=24, pixels=12))
        if item["audio"]:
            hint = t("Audio included", "Со звуком") if item["sound"] else t("Muted", "Без звука")
            if editing:
                hint = t("Exclude audio", "Отключить звук") if item["sound"] else t("Include audio", "Включить звук")
            mute = button("audio" if item["sound"] else "mute", hint,
                          (lambda item=item: edit(item, False)) if editing else None,
                          size=24, pixels=14, color=MINT if item["sound"] else SOFT)
            if not editing:
                mute.setCursor(Qt.ArrowCursor)
            actions.addWidget(mute)
        cards.addWidget(card)
    cards.addStretch()
    if editing:
        elapsed = duration(sum(item["duration"] for item in videos))
        count = len(batches)
        suffix = ("запросов" if 11 <= count % 100 <= 14 else "запрос" if count % 10 == 1
                  else "запроса" if 2 <= count % 10 <= 4 else "запросов")
        number = t(f"{count} model request" + ("s" if count != 1 else ""), f"{count} {suffix} к модели")
        title = t(f"{len(videos)} video" + ("s" if len(videos) != 1 else ""), f"{len(videos)} видео")
        warning = t("Choose Codex for video", "Выберите Codex для видео") if host.store.chat(key).model.provider != "codex" else ""
        label = text(f"{title} · {elapsed} · {number}" + (f" · {warning}" if warning else ""), 12,
                     GOLD if count > 1 or warning else SOFT, wrap=True)
        label.setToolTip(t("Sampled frames and enabled audio go to Codex when you send. Each request uses quota.",
                           "При отправке Codex получит кадры и включённый звук. Каждый запрос расходует лимит."))
        body.addWidget(label)
    return block
