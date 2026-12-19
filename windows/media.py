"""Show Me. Review local evidence, then analyze or repair an isolated checkout."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
)
from shiboken6 import isValid

from proto_mind.native_show_me import MAX_DURATION_MS, MAX_PACKET_BYTES, ShowMe
from windows import clip
from windows.bridge import ROOT, runtime
from windows.design import (
    GOLD,
    MINT,
    SOFT,
    TEXT,
    Background,
    Sheet,
    ask,
    box,
    button,
    panel,
    scroll,
    text,
    warn,
)
from windows.language import t
from windows.storage import encode

LIMIT = 512 * 1024 * 1024


def validate_media_url(url):
    address = urlsplit(url)
    if (
        len(url) > 8192
        or address.scheme != "https"
        or not address.hostname
        or address.username is not None
        or address.password is not None
        or address.fragment
        or "\\" in url
        or any(ord(c) < 33 for c in url)
    ):
        raise ValueError(
            t("Use a direct HTTPS link to the media file.", "Укажите прямую HTTPS-ссылку на медиафайл.")
        )
    return url


class SecureRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return super().redirect_request(request, fp, code, msg, headers, validate_media_url(newurl))


def download(url, path, stop):
    try:
        request = Request(validate_media_url(url), headers={"User-Agent": "Proto-Mind"})
        with build_opener(SecureRedirect).open(request, timeout=25) as response:
            if response.status != 200 or response.headers.get_content_type() in (
                "text/html",
                "application/json",
            ):
                raise ValueError()
            if int(response.headers.get("content-length", 0)) > LIMIT:
                raise ValueError()
            with path.open("xb") as f:
                while not stop.is_set() and (chunk := response.read(512 * 1024)):
                    if f.tell() + len(chunk) > LIMIT:
                        raise ValueError()
                    f.write(chunk)
        if stop.is_set():
            raise InterruptedError()
        return path
    except Exception:
        path.unlink(missing_ok=True)
        raise ValueError(
            t(
                "Provide a direct HTTPS media file up to 512 MB, or select a local copy.",
                "Нужна прямая HTTPS-ссылка на медиафайл до 512 МБ или локальная копия.",
            )
        ) from None


def decode(path, operation="probe", *, stop=None, **kw):
    data = encode(dict(file=str(path), operation=operation, **kw)).encode("utf-8")
    extra = {}
    if os.name == "nt":
        from proto_mind.windows_process import base_environment

        extra = dict(creationflags=subprocess.CREATE_NO_WINDOW, env=base_environment())
    if stop is not None and stop.is_set():
        raise InterruptedError("Video preparation cancelled.")
    with subprocess.Popen(
        [runtime(), "-X", "utf8", "-s", "-B", "-m", "windows.clip"],
        cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **extra,
    ) as proc:
        deadline = time.monotonic() + 125
        try:
            while True:
                if stop is not None and stop.is_set():
                    raise InterruptedError("Video preparation cancelled.")
                try:
                    output, _ = proc.communicate(input=data, timeout=0.25 if stop is not None else 125)
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= deadline:
                        raise ValueError(t("Video decoding timed out.", "Время чтения видео истекло."))
                    data = None  # already written, do not replay input
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
    if proc.returncode or len(output) > MAX_PACKET_BYTES:
        raise ValueError(
            t(
                "Cannot decode this selection. Check the source file and interval.",
                "Не удалось прочитать фрагмент. Проверьте исходный файл и границы.",
            )
        )
    return json.loads(output)


def show_time(ms):
    sec = ms // 1000
    return f"{sec // 60:02d}:{sec % 60:02d}.{ms % 1000 // 100}"


class MediaPreview(Sheet):
    def __init__(self, host, key, parent):
        super().__init__(parent, t("Show Me", "Покажи мне"), 685, 664)
        self.host, self.key = host, key
        self.origin = host.store.chat(key)
        self.source = None
        self.info = None
        self.prepared = None
        self.preview_id = 0
        self.temp = tempfile.TemporaryDirectory(prefix="PM-clip-", ignore_cleanup_errors=True)
        self.stop = threading.Event()
        self.sound = None
        self.finished.connect(self.cleanup)
        self.controls, main = panel(gap=9, margin=(0, 0, 8, 0))
        self.body.addWidget(scroll(self.controls), 1)
        bar = box(row=True, gap=7)
        for glyph, caption, fn in [
            ("folder", t("File", "Файл"), self.choose),
            ("link", t("Link", "Ссылка"), self.url),
            ("record", t("Record", "Записать"), self.capture),
        ]:
            bar.addWidget(button(glyph, caption, fn, label="  " + caption, style="neutral", color=MINT))
        bar.addStretch()
        self.length = text("", 13, SOFT)
        bar.addWidget(self.length)
        main.addLayout(bar)
        self.summary = text(
            t(
                "Open a video, audio file or direct media link. Select up to three minutes. You can check the frames and audio before sending.",
                "Откройте видео, аудио или прямую ссылку. Выберите до трёх минут и проверьте кадры и звук перед отправкой.",
            ),
            13,
            SOFT,
            wrap=True,
        )
        main.addWidget(self.summary)
        self.selection, r = panel(row=True, gap=7)
        for prop, label in [("start", t("From", "От")), ("end", t("To", "До"))]:
            spin = QDoubleSpinBox()
            spin.setDecimals(3)
            spin.setSuffix(t(" s", " с"))
            spin.setRange(0, 180)
            spin.setSingleStep(0.5)
            spin.valueChanged.connect(self.invalidate)
            setattr(self, prop, spin)
            r.addWidget(text(label, 13, SOFT))
            r.addWidget(spin, 1)
        self.audio = QCheckBox(t("Audio", "Звук"))
        self.audio.toggled.connect(self.invalidate)
        r.addWidget(self.audio)
        label = t("Preview", "Проверить")
        self.prepare = button("play", label, self.extract, label=" " + label, style="neutral")
        r.addWidget(self.prepare)
        main.addWidget(self.selection)
        self.selection.hide()
        self.frames = QListWidget()
        self.frames.setFlow(QListWidget.LeftToRight)
        self.frames.setIconSize(QSize(120, 80))
        self.frames.setFixedHeight(115)
        self.frames.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.frames.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.frames.setWrapping(False)
        self.frames.itemActivated.connect(self.enlarge)
        self.frames.hide()
        main.addWidget(self.frames)
        self.listen = button(
            "audio",
            t("Listen", "Прослушать"),
            self.play,
            label=t("  Listen to selected audio", "  Прослушать выбранный звук"),
            style="compact",
        )
        self.listen.hide()
        main.addWidget(self.listen)
        main.addSpacing(5)
        self.mode = QComboBox()
        self.mode.addItem(t("Analyze only   ·   No changes", "Только разбор   ·   Без изменений"), "chat")
        if self.origin.workspace:
            self.mode.addItem(
                t("Repair   ·   Separate Git checkout", "Исправить   ·   Отдельная Git-копия"), "full_access"
            )
        self.mode.currentIndexChanged.connect(self.mode_changed)
        main.addWidget(self.mode)
        self.prompt = QPlainTextEdit()
        self.prompt.setPlaceholderText(
            t("What happens, and what did you expect?", "Что происходит и как должно быть?")
        )
        self.prompt.setMaximumHeight(96)
        self.prompt.setMinimumHeight(62)
        main.addWidget(self.prompt)
        self.warning = text("", 13, GOLD, wrap=True)
        main.addWidget(self.warning)
        self.replay = QCheckBox(
            t(
                "Allow a short after video of the test app",
                "Разрешить короткую запись исправленного приложения",
            )
        )
        self.replay.hide()
        main.addWidget(self.replay)
        main.addStretch()
        self.note = text("", 13, SOFT, wrap=True)
        self.body.addWidget(self.note)
        self.buttons(t("Send to Codex", "Передать Codex"), self.send)
        self.mode_changed()
        self.invalidate()

    def cleanup(self, *_):
        self.stop.set()
        if self.sound:
            self.sound.stop()
        self.temp.cleanup()

    def mode_changed(self, *_):
        repair = self.mode.currentData() == "full_access"
        self.replay.setVisible(repair)
        self.warning.setText(
            t(
                "Code changes use a separate branch at HEAD with full access for one turn. Review the patch before applying it.",
                "Правки выполняются в отдельной ветке от HEAD с полным доступом на один ход. Перед переносом проверьте изменения.",
            )
            if repair
            else t(
                "This turn uses chat-only access. The provider receives selected frames and any included audio.",
                "На этот ход действует режим чата. Провайдер получит выбранные кадры и включённый звук.",
            )
        )

    def choose(self):
        name, _ = QFileDialog.getOpenFileName(
            self,
            t("Video or audio", "Видео или аудио"),
            "",
            "Video & Audio (*.mp4 *.mov *.mkv *.webm *.avi *.mp3 *.m4a *.wav *.aac *.flac *.ogg *.opus *.m4v *.wmv *.wma);;All files (*)",
        )
        if name:
            self.probe(Path(name))

    def url(self):
        raw, ok = QInputDialog.getText(
            self, t("Open media", "Открыть запись"), t("Direct HTTPS link", "Прямая HTTPS-ссылка")
        )
        if not ok:
            return
        try:
            url = validate_media_url(raw.strip())
        except ValueError as exc:
            return warn(self, exc)
        path = Path(self.temp.name) / (str(uuid4()) + ".media")
        stop = self.stop
        self.invalidate()
        self.controls.setEnabled(False)
        self.note.setText(t("Downloading to a temporary folder…", "Загружаю во временную папку…"))

        def ready(file, error):
            self.controls.setEnabled(True)
            if error:
                self.note.setText(error)
            else:
                self.probe(file)

        Background(self, lambda: download(url, path, stop), ready)

    def capture(self):
        from windows.recording import Capture

        self.host.stop_samples()
        d = Capture(self)
        d.recorded.connect(lambda path: self.probe(Path(path)))
        d.show()

    def probe(self, path):
        self.invalidate()
        self.selection.hide()
        self.controls.setEnabled(False)
        self.note.setText(t("Reading media locally…", "Читаю запись на компьютере…"))
        self.source = None

        def ready(info, error):
            self.controls.setEnabled(True)
            if error:
                self.note.setText(error)
                return
            self.source = path
            self.info = info
            for spin in (self.start, self.end):
                spin.setMaximum(info["duration"] / 1000)
            self.start.setValue(0)
            self.end.setValue(min(MAX_DURATION_MS, info["duration"]) / 1000)
            self.audio.setEnabled(info["audio"] and info["video"])
            self.audio.setChecked(info["audio"] and not info["video"])
            self.selection.show()
            self.length.setText(show_time(info["duration"]))
            self.summary.setText(
                t("Downloaded media", "Загруженная запись")
                if path.parent == Path(self.temp.name)
                else path.name
            )
            self.extract()

        Background(self, lambda: decode(path), ready)

    def invalidate(self, *args):
        self.preview_id += 1
        self.prepared = None
        self.frames.clear()
        self.frames.hide()
        self.listen.hide()
        if self.sound:
            self.sound.stop()
        self.acceptButton.setEnabled(False)
        if self.source:
            self.note.setText(t("Preview to continue.", "Нажмите «Проверить», чтобы продолжить."))

    def extract(self):
        self.invalidate()
        start, end = round(self.start.value() * 1000), round(self.end.value() * 1000)
        if not 0 < end - start <= MAX_DURATION_MS:
            self.note.setText(t("Select a range of up to 180 seconds.", "Выберите фрагмент до 180 секунд."))
            return
        audio = self.audio.isChecked()
        token = self.preview_id
        path = self.source
        fingerprint = self.info["fingerprint"]
        self.controls.setEnabled(False)
        self.note.setText(t("Preparing local preview…", "Готовлю предварительный просмотр…"))

        def ready(value, error):
            self.controls.setEnabled(True)
            if token != self.preview_id:
                return
            if error:
                return self.note.setText(error)
            self.prepared = value
            for row in value["frames"]:
                frame = QPixmap()
                frame.loadFromData(base64.b64decode(row["jpeg"]))
                item = QListWidgetItem(
                    QIcon(frame.scaled(200, 130, Qt.KeepAspectRatio, Qt.SmoothTransformation)),
                    show_time(row["ms"]),
                )
                self.frames.addItem(item)
            n = len(value["frames"])
            self.frames.setVisible(bool(n))
            self.listen.setVisible("audio" in value)
            self.acceptButton.setEnabled(True)
            sound = t("Audio included", "Со звуком") if value.get("audio") else t("No audio", "Без звука")
            self.note.setText(
                t(f"{n} frames  ·  ", f"Кадров — {n}  ·  ")
                + sound
                + "  ·  "
                + show_time(start)
                + " — "
                + show_time(end)
            )

        Background(
            self,
            lambda: decode(path, "select", start=start, end=end, audio=audio, fingerprint=fingerprint),
            ready,
        )

    def enlarge(self, item):
        if not self.prepared:
            return
        row = self.prepared["frames"][self.frames.row(item)]
        pic = QPixmap()
        pic.loadFromData(base64.b64decode(row["jpeg"]))
        d = Sheet(self, show_time(row["ms"]), 800, 490)
        image = QLabel()
        image.setPixmap(pic.scaled(756, 400, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        image.setAlignment(Qt.AlignCenter)
        d.body.addWidget(image, 1)
        d.show()

    def play(self):
        if self.sound:
            self.sound.stop()
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

        path = Path(self.temp.name) / "preview.wav"
        path.write_bytes(base64.b64decode(self.prepared["audio"]))
        self.sound = QMediaPlayer(self)
        self.output = QAudioOutput(self.sound)
        self.sound.setAudioOutput(self.output)
        self.sound.setSource(QUrl.fromLocalFile(str(path)))
        self.sound.play()

    def valid(self):
        chat = self.host.store.chat(self.key)
        return (
            self.prepared
            and self.key not in self.host.tasks.running
            and not chat.archived
            and chat.workspace == self.origin.workspace
            and chat.model == self.origin.model
            and chat.model.provider == "codex"
            and self.host.store.get("consent", False)
        )

    def send(self):
        if not self.valid():
            warn(
                self,
                t(
                    "Choose an idle Codex chat and enable cloud processing. Reopen Show Me if the chat changed.",
                    "Выберите свободный чат Codex и разрешите облачную обработку. Если чат изменился, откройте «Покажи мне» заново.",
                ),
            )
            return
        repair = self.mode.currentData() == "full_access"
        message = self.prompt.toPlainText().strip()
        if message.startswith("/"):
            return warn(self, t("Use a regular message.", "Введите обычное сообщение."))
        if repair:
            if not message:
                return warn(self, t("Describe what to fix.", "Опишите, что нужно исправить."))
            Repair(self, message).show()
        else:
            self.launch(
                self.key,
                message or t("Explain what happens in this clip.", "Объясни, что происходит в записи."),
            )

    def launch(self, key, prompt, repair=None):
        mode = "full_access" if repair else "chat"
        state = self.host.store.profile.state
        ref = None
        try:
            if not self.valid():
                raise ValueError(t("The source chat changed.", "Исходный чат изменился."))
            ref = clip.packet(state, key, self.prepared, mode, repair is not None and self.replay.isChecked())
            self.host.tasks.start(
                key, prompt, preserve=True, media=ref, one_turn_access=bool(repair), chat_only=not repair
            )
        except (OSError, ValueError, RuntimeError) as exc:
            if ref and key not in self.host.tasks.running:
                (state / "ShowMePackets" / (ref["id"] + ".json")).unlink(missing_ok=True)
            warn(self, exc)
            return
        self.host.open_chat(key)
        self.accept()


class Repair(Sheet):
    def __init__(self, preview, message):
        super().__init__(preview, t("Prepare a repair", "Подготовить исправление"), 610, 528)
        self.preview = preview
        self.host = preview.host
        self.message = message
        self.busy = False
        self.base = None
        self.root = preview.origin.workspace
        self.body.addWidget(text(self.root, 14, TEXT, True, True))
        self.hint = text(t("Checking the Git project…", "Проверяю Git-проект…"), 13, SOFT, wrap=True)
        self.body.addWidget(self.hint)
        self.files = QListWidget()
        self.files.setSelectionMode(QAbstractItemView.NoSelection)
        self.body.addWidget(self.files, 1)
        self.body.addWidget(
            text(
                t(
                    "Codex will have full PC access for this one task. A separate checkout keeps edits apart but is not a sandbox. Save a backup of important files.",
                    "У Codex будет полный доступ к компьютеру на одну задачу. Отдельная копия разделяет правки, но не ограничивает системный доступ. Сохраните копию важных файлов.",
                ),
                13,
                GOLD,
                wrap=True,
            )
        )
        self.buttons(t("Allow once and start", "Разрешить один раз и начать"), self.create)
        self.acceptButton.setEnabled(False)
        self.host.tasks.service("show_me_sources", dict(workspace_root=self.root), self.loaded)

    def loaded(self, data, error):
        if not isValid(self):
            return
        if error:
            self.hint.setText(error["message"])
            return
        self.base = data["base"]
        for row in data["files"]:
            caption = t("Deleted", "Удалён") if row["stamp"] == "removed" else f"{row['bytes']:,} B"
            item = QListWidgetItem(row["path"] + "   ·   " + caption)
            item.setData(Qt.UserRole, row)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Unchecked)
            self.files.addItem(item)
        if not self.files.count():
            self.files.hide()
        self.hint.setText(
            t("The copy starts at ", "Отдельная копия будет создана от ")
            + self.base[:10]
            + ". "
            + (
                t("Optionally include these local changes.", "Можно добавить выбранные локальные изменения.")
                if self.files.count()
                else t("No local changes to include.", "Нет локальных изменений для включения.")
            )
            + (
                t("  Skipped files — ", "  Пропущено файлов — ") + str(data["skipped"])
                if data["skipped"]
                else ""
            )
        )
        self.acceptButton.setEnabled(True)

    def create(self):
        if self.busy or not self.base:
            return
        if self.host.store.profile.guest:
            return warn(self, t("Use a persistent profile to create a Git checkout.",
                                "Для создания рабочей копии Git откройте постоянный профиль."))
        if not self.preview.valid():
            return warn(
                self,
                t(
                    "The original chat changed. Reopen Show Me.",
                    "Исходный чат изменился. Заново откройте «Покажи мне».",
                ),
            )
        rows = (self.files.item(i) for i in range(self.files.count()))
        self.selected = {
            item.data(Qt.UserRole)["path"]: item.data(Qt.UserRole)["stamp"]
            for item in rows
            if item.checkState() == Qt.Checked
        }
        self.busy = True
        self.setEnabled(False)
        self.hint.setText(t("Creating a separate checkout…", "Создаю отдельную копию…"))
        args = dict(workspace_root=self.root, base_commit=self.base, local_sources=self.selected)
        self.host.tasks.service(
            "show_me_worktree" if self.selected else "workspace_worktree", args, self.created
        )

    def created(self, data, error):
        if not isValid(self):
            return
        self.busy = False
        self.setEnabled(True)
        if error:
            self.hint.setText(error["message"])
            self.acceptButton.setEnabled(False)
            return
        try:
            if (
                data["base_commit"] != self.base
                or Path(data["source_project"]) != Path(self.root)
                or not self.preview.valid()
            ):
                raise ValueError(
                    t(
                        "The project or chat changed. Inspect the separate checkout.",
                        "Проект или чат изменился. Проверьте отдельную копию.",
                    )
                )
            store = self.host.store
            project = store.project(Path(data["path"]))
            key = store.create(project, self.preview.origin.model)
            store.set(
                "repair." + key,
                dict(
                    workspace_root=data["path"],
                    source_project=self.root,
                    base_commit=self.base,
                    local_sources=self.selected,
                ),
            )
        except (OSError, ValueError, KeyError) as exc:
            self.acceptButton.setEnabled(False)
            self.hint.setText(str(exc) + "\n" + data.get("path", ""))
            return
        self.accept()
        self.preview.launch(key, self.message, repair=data)

    def reject(self):
        if not self.busy:
            super().reject()


class Review(Sheet):
    def __init__(self, parent, host, key):
        super().__init__(parent, t("Review repair", "Проверить исправление"), 814, 602)
        self.host, self.key = host, key
        self.payload = host.store.get("repair." + key)
        self.digest = None
        self.busy = False
        self.body.addWidget(
            text(
                t("Destination   ·   ", "Куда перенести   ·   ") + self.payload["source_project"],
                14,
                TEXT,
                True,
                True,
            )
        )
        self.note = text(
            t("Comparing with the reviewed baseline…", "Сравниваю с исходной версией…"), 13, SOFT, wrap=True
        )
        self.body.addWidget(self.note)
        self.patch = QPlainTextEdit()
        self.patch.setObjectName("mono")
        self.patch.setReadOnly(True)
        self.patch.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.body.addWidget(self.patch, 1)
        actions = box(row=True, gap=5)
        actions.addWidget(
            button(
                "folder",
                t("Inspect files", "Просмотреть файлы"),
                self.open_copy,
                label=t("  Separate checkout", "  Отдельная копия"),
                style="neutral",
            )
        )
        replay = host.store.get("replay." + key)
        if replay and Path(replay).is_file():
            actions.addWidget(
                button(
                    "video",
                    t("View recording", "Посмотреть запись"),
                    lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(replay)),
                    label=t("  After video", "  Результат"),
                    style="neutral",
                )
            )
        actions.addStretch()
        actions.addWidget(
            button(
                "close",
                t("Keep this branch separate", "Оставить ветку отдельно"),
                self.dismiss,
                label=t("  Keep separate", "  Не переносить"),
                style="compact",
                color=SOFT,
            )
        )
        self.body.addLayout(actions)
        self.buttons(t("Apply reviewed changes", "Перенести проверенные изменения"), self.apply)
        self.acceptButton.setEnabled(False)
        host.tasks.service("show_me_preview", self.payload, self.show_patch)

    def open_copy(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.payload["workspace_root"]))

    def dismiss(self):
        if self.busy:
            return
        if ask(
            self,
            t("Finish review without applying?", "Завершить проверку без переноса?"),
            t(
                "The separate checkout and branch stay on disk.",
                "Отдельная копия и ветка останутся на диске.",
            ),
        ):
            self.complete()

    def complete(self):
        self.host.store.set("repair." + self.key, None)
        self.host.chat_changed(self.key)
        self.accept()

    def show_patch(self, value, error):
        if not isValid(self):
            return
        if error:
            self.note.setText(error["message"])
            return
        self.patch.setPlainText(value["patch"])
        if value["ready"] and value["patch"]:
            self.digest = value["digest"]
            self.note.setText(t("Files to change — ", "Файлов к изменению — ") + str(len(value["files"])))
            self.acceptButton.setEnabled(True)
        elif value["patch"]:
            self.note.setText(
                t(
                    "Resolve changes in the original folder manually.",
                    "Исходные файлы изменились. Сравните версии вручную.",
                )
            )
        else:
            self.note.setText(t("There are no changes to apply.", "Переносить нечего."))

    def apply(self):
        if self.busy or not self.digest:
            return
        if not ask(
            self,
            t("Apply these changes to the original project?", "Перенести правки в исходный проект?"),
            self.payload["source_project"],
            t("Apply", "Перенести"),
        ):
            return
        if self.key in self.host.tasks.running or self.host.store.get("repair." + self.key) != self.payload:
            return self.note.setText(
                t("The task changed. Reopen review.", "Задача изменилась. Откройте проверку заново.")
            )
        self.busy = True
        self.setEnabled(False)
        self.host.tasks.service(
            "show_me_apply", dict(self.payload, reviewed_digest=self.digest), self.done_applying,
            account=self.host.store.chat(self.key).model.account,
        )

    def done_applying(self, data, error):
        if not isValid(self):
            return
        self.busy = False
        self.setEnabled(True)
        self.acceptButton.setEnabled(False)
        self.digest = None
        if error or not data.get("applied"):
            self.note.setText(
                t(
                    "Inspect the original folder before retrying. ",
                    "Проверьте исходную папку перед повтором. ",
                )
                + (error["message"] if error else "")
            )
            return
        learning = data.get("learning") or {}
        if learning.get("state") == "review" and self.payload.get("learning_run"):
            self.host.store.set("learning.offer." + self.payload["learning_run"]["run_id"], True)
        if learning.get("state") == "unavailable":
            self.host.toast(t("Changes applied. Check project memory.", "Правки перенесены. Проверьте память проекта."))
        else:
            self.host.toast(t("Changes applied", "Правки перенесены"))
        self.complete()

    def reject(self):
        if not self.busy:
            super().reject()


def frame_at(media, ms):
    if not media.frames or not media.start <= ms < media.end:
        raise ValueError("Choose a timestamp inside the reviewed interval.")
    row = min(media.frames, key=lambda item: abs(item["ms"] - ms))
    return dict(
        ms=row["ms"],
        requested_ms=ms,
        image_url="data:image/jpeg;base64," + row["jpeg"],
        notice="Nearest reviewed sample at the indicated time. Not a continuous recording.",
    )


class Media:
    def install_media(self):
        self.packets = {}
        self.recordings = {}
        self.tasks.started.connect(self.track_media)
        self.tasks.completed.connect(self.finish_media)
        self.tasks.changed.connect(self.check_media)

    def media(self, key, parent, *, path=None):
        if key in self.tasks.running:
            return self.toast(
                t("Finish the current task first.", "Сначала завершите текущую задачу."), parent
            )
        if self.store.chat(key).model.provider != "codex":
            self.toast(t("Select Codex for Show Me.", "Для «Покажи мне» выберите Codex."), parent)
            return self.model_picker(key, parent)
        if self.ready(key, parent):
            dialog = MediaPreview(self, key, parent)
            dialog.show()
            if path is not None:
                dialog.probe(path)

    def track_media(self, key):
        run = self.tasks.running[key]
        if run.media:
            self.packets[run.turn] = run.media["id"]

    def check_media(self, key):
        run = self.tasks.running.get(key)
        if run and (run.stopping or run.done):
            self.stop_recording(run.turn)

    def stop_recording(self, turn):
        job = self.recordings.pop(turn, None)
        if job:
            job.cancel()

    def finish_media(self, key, turn, status):
        self.stop_recording(turn)
        packet = self.packets.pop(turn, None)
        if packet:
            repair = self.store.get("repair." + key)
            if status == "complete" and repair and "learning_run" not in repair:
                self.store.set("repair." + key, dict(repair, learning_run=dict(run_id=turn, conversation_id=key)))
            try:
                (self.store.profile.state / "ShowMePackets" / (packet + ".json")).unlink(missing_ok=True)
            except OSError:
                self.toast(t("Check the local media cache.", "Проверьте локальный кэш записей."))
            self.chat_changed(key)

    def media_action(self, c, name, args):
        if not c.chat.full:
            raise ValueError("A repair checkout is required.")
        media = ShowMe.read(self.store.profile.state, c.run.media, conversation=c.key, mode="full_access")
        if name == "pm_clip_frame":
            return frame_at(media, args["ms"])
        if not media.replay or not self.store.get("repair." + c.key):
            raise ValueError("After video not enabled.")
        from windows.replay import capture_replay

        return capture_replay(self, c, args)
