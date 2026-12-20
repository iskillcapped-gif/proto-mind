"""Native trust boundary for Media Studio. Only the bundled editor gets this channel."""

from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path
from tempfile import NamedTemporaryFile

from PySide6.QtCore import QFile, QObject, QSize, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QInputDialog,
    QLabel,
    QLineEdit,
    QSlider,
)
from shiboken6 import isValid

from proto_mind.studio_catalog import PROVIDERS, draft_from_text, exact_id
from windows import language
from windows.bridge import ROOT, Bridge
from windows.design import MINT, SOFT, Background, ask, box, button, panel, text, warn
from windows.language import t

SITES = {
    "google": "https://aistudio.google.com/apikey",
    "runway": "https://dev.runwayml.com/",
    "eleven": "https://elevenlabs.io/app/settings/api-keys",
    "suno": "https://suno.com/me",
    "runway_mcp": "https://app.runwayml.com/",
}
ACCOUNTS = ("runway_mcp", "suno")
FENCE = re.compile(
    r"(?:^|\n)[ \t]*\x60{3}pm-media[ \t]*\r?\n[\s\S]{1,48000}?\r?\n[ \t]*\x60{3}(?=\s|$)",
    re.I,
)


def storyboard(source):
    if "pm-media" not in source.lower():
        return None
    try:
        draft_from_text(source)
    except ValueError:
        return None
    return FENCE.sub("", source, count=1).strip()


def save_copy(source, destination):
    if destination.resolve() == source.resolve():
        return
    with NamedTemporaryFile(dir=destination.parent, delete=False) as target:
        temp = Path(target.name)
        try:
            with source.open("rb") as original:
                shutil.copyfileobj(original, target, 1024 * 1024)
            target.flush()
            os.fsync(target.fileno())
            target.close()
            os.replace(temp, destination)
        finally:
            temp.unlink(missing_ok=True)


def player(parent, source, asset):
    dialog = QDialog(parent)
    dialog.setWindowTitle(asset["name"])
    dialog.setAttribute(Qt.WA_DeleteOnClose)
    column = box(dialog, margin=14, gap=12)
    image = asset["kind"] == "image"
    video = asset["kind"] == "video"
    size = QSize(760, 504) if video or image else QSize(500, 140)
    dialog.resize(
        size.boundedTo(parent.screen().availableGeometry().size() - QSize(40, 70))
    )
    column.addWidget(text(asset["name"], 14, MINT, True, True))
    if image:
        preview = QLabel()
        preview.setAlignment(Qt.AlignCenter)
        preview.setPixmap(
            QPixmap(str(source)).scaled(
                dialog.size() - QSize(32, 85),
                Qt.KeepAspectRatio,
                Qt.SmoothTransformation,
            )
        )
        column.addWidget(preview, 1)
    else:
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

        media = dialog.media = QMediaPlayer(dialog)
        audio = dialog.audio = QAudioOutput(dialog)
        media.setAudioOutput(audio)
        if video:
            from PySide6.QtMultimediaWidgets import QVideoWidget

            screen = QVideoWidget(dialog)
            column.addWidget(screen, 1)
            media.setVideoOutput(screen)
        track = QSlider(Qt.Horizontal)
        track.setRange(0, 0)
        track.sliderMoved.connect(media.setPosition)
        media.durationChanged.connect(lambda length: track.setMaximum(int(length)))
        media.positionChanged.connect(
            lambda n: None if track.isSliderDown() else track.setValue(int(n))
        )
        bar = box(row=True, gap=8)
        toggle = button(
            "play",
            t("Play / pause", "Пуск / пауза"),
            lambda: media.pause() if media.isPlaying() else media.play(),
            label=t(" Play", " Пуск"),
            style="tag",
            color=MINT,
        )
        media.playingChanged.connect(
            lambda on: toggle.setText(
                t(" Pause", " Пауза") if on else t(" Play", " Пуск")
            )
        )
        bar.addWidget(toggle)
        bar.addWidget(track, 1)
        column.addLayout(bar)
        error = text("", 12, SOFT, wrap=True)
        media.errorOccurred.connect(
            lambda *_: error.setText(
                t(
                    "Cannot play this file here. Save a copy to open it externally.",
                    "Не удалось воспроизвести. Сохраните копию и откройте её в плеере.",
                )
            )
        )
        column.addWidget(error)
        dialog.finished.connect(lambda *_: media.stop())
        media.setSource(QUrl.fromLocalFile(str(source)))
        media.play()
    dialog.show()
    return dialog


class _Preparing:
    """A cancellable order that has not been sent to a generation provider."""


class MediaStudio(QObject):
    changed = Signal(str)

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.vault = host.tasks.vault
        self.clients = set()
        self.running = {}
        self.notices = {}
        self.editors = {}
        self.drafts = {}
        self.credentials_busy = set()
        self.closing = False

    def open(self, parent, key, *, page="edit", assistant=""):
        existing = self.editors.get(key)
        if existing:
            existing.raise_()
            existing.activateWindow()
            return
        try:
            sheet = StudioDialog(self, parent, key, page, assistant)
        except Exception:
            warn(
                parent,
                t("Media Studio could not load.", "Не удалось открыть медиастудию."),
            )
            return
        self.editors[key] = sheet
        sheet.finished.connect(lambda *_: self.editors.pop(key, None))
        sheet.show()

    def rpc(self, key, op, success, *, fail=None, **fields):
        pipe = Bridge(self.host.store.profile, parent=self)
        self.clients.add(pipe)
        pipe.closed.connect(lambda: self.clients.discard(pipe))
        job = op in ("run", "recover")
        if job:
            if key in self.running:
                pipe.dispose()
                self.clients.discard(pipe)
                return self.error(key, t("Studio is busy.", "Студия уже работает."))
            self.running[key] = pipe
            pipe.progress.connect(lambda event: self.progress(key, event))
            self.update(key, {"status": "queued"})

        def finished(data, error):
            pipe.dispose()
            if job:
                self.running.pop(key, None)
            if self.closing:
                return
            try:
                if error:
                    (fail or (lambda msg: self.error(key, msg)))(
                        error.get("message", "Studio")
                    )
                else:
                    success(data)
            except (OSError, RuntimeError, ValueError, TypeError, KeyError) as exc:
                if fail:
                    fail(str(exc))
                else:
                    self.error(key, str(exc))

        try:
            pipe.request("studio", {"op": op, "chat": key, **fields}, finished)
        except (ValueError, RuntimeError) as exc:
            self.clients.discard(pipe)
            finished(None, {"message": str(exc)})

    def update(self, key, data):
        self.notices[key] = data
        self.changed.emit(key)

    def notify(self, key, kind, **fields):
        if sheet := self.editors.get(key):
            sheet.push({"type": kind, **fields})

    def progress(self, key, event):
        if self.closing:
            return
        if event.get("job"):
            self.update(key, event["job"])
        self.notify(key, "live", value=event)

    def error(self, key, message):
        if self.closing:
            return
        if key not in self.running and self.notices.get(key, {}).get("status") in (
            "queued",
            "generating",
            "editing",
            "pending",
        ):
            self.update(key, {"status": "review"})
        if sheet := self.editors.get(key):
            sheet.push({"type": "error", "message": message[:500]})
        else:
            self.host.toast(message[:300])

    def stop(self, key, parent):
        order = self.running.get(key)
        if (
            order is not None
            and ask(
                parent,
                t("Stop waiting?", "Остановить работу студии?"),
                t(
                    "Submitted requests can still finish and use credits. Check the service before retrying.",
                    "Уже отправленные запросы могут завершиться со списанием. Перед повтором проверьте сервис.",
                ),
                t("Stop", "Остановить"),
            )
            and self.running.get(key) is order
        ):
            if isinstance(order, _Preparing):
                self.running.pop(key)
                self.update(key, {"status": "stopped"})
                if sheet := self.editors.get(key):
                    sheet.reload()
            else:
                order.close()

    def with_keys(self, key, routes, then, *, current=lambda: True, on_error=None):
        fail = on_error or (lambda message: self.error(key, message))
        routes = list(dict.fromkeys(routes))
        if not all(r in PROVIDERS for r in routes):
            return fail("Invalid Studio service.")
        secrets = {r: self.vault.read("studio." + r) for r in routes}
        for route, value in secrets.items():
            if not value:
                return fail(
                    t("Connect this service first · ", "Подключите сервис · ")
                    + PROVIDERS[route]
                )
        pending = [r for r in routes if r in ACCOUNTS]

        def next_key():
            if self.closing or not current():
                return
            if not pending:
                if any(
                    self.vault.read("studio." + r) != value
                    for r, value in secrets.items()
                ):
                    return fail(
                        t(
                            "Account changed. Review again.",
                            "Аккаунт изменён. Проверьте заказ снова.",
                        )
                    )
                then(secrets)
                return
            route = pending.pop()
            name = "studio." + route
            existing = secrets[route]
            if route in self.credentials_busy or existing != self.vault.read(name):
                return fail(t("Account changed or busy.", "Аккаунт изменён или занят."))
            self.credentials_busy.add(route)

            def renewed(result):
                self.credentials_busy.discard(route)
                if existing != self.vault.read(name):
                    raise ValueError(t("Account changed.", "Аккаунт изменён."))
                if existing != result["credential"]:
                    self.vault.put(name, result["credential"])
                secrets[route] = result["credential"]
                next_key()

            def failed(message):
                self.credentials_busy.discard(route)
                fail(message)

            self.rpc(
                key, "renew", renewed, fail=failed, route=route, credential=existing
            )

        next_key()

    def start(self, key, routes, **request):
        if self.closing or key not in self.editors or key in self.running:
            return
        pending = _Preparing()
        self.running[key] = pending
        self.progress(key, {"job": {"status": "queued"}})

        def current():
            return self.running.get(key) is pending

        def cancel(message):
            if current():
                self.running.pop(key)
                self.error(key, message)
                if sheet := self.editors.get(key):
                    sheet.reload(message=message)

        def ready(secrets):
            if self.closing or not current():
                return
            self.keep(key)
            self.running.pop(key)
            self.rpc(
                key,
                "run" if "quote" in request else "recover",
                lambda result: self.complete(key, result),
                secrets=secrets,
                **request,
            )

        try:
            self.with_keys(key, routes, ready, current=current, on_error=cancel)
        except (OSError, RuntimeError, ValueError, TypeError, KeyError) as exc:
            cancel(str(exc))

    def keep(self, key):
        store = self.host.store
        chat = store.chat(key)
        if not chat.has_messages:
            store.keep_studio(key, t("Media Studio", "Медиастудия"))
            self.host.refresh_nav()

    def complete(self, key, result):
        self.update(key, result)
        duck = getattr(self.host, "duck", None)
        if duck and duck.present and result.get("status") in ("ready", "failed", "review"):
            duck.action("happy" if result.get("output") else "error", audible=duck.sound=="chirp")
        if sheet := self.editors.get(key):
            sheet.reload(done=True)
        else:
            self.host.toast(
                t("Studio · file ready", "Студия · файл готов")
                if result.get("output")
                else t("Studio · check the result", "Студия · проверьте результат")
            )

    def asset(self, parent, key, identifier, save=False):
        def resolved(row):
            if not isValid(parent):
                return
            asset = row["asset"]
            source = Path(row["path"])
            if not save:
                return player(parent, source, asset)
            hint = re.sub(r'[\\/:*?"<>|]', "-", asset["name"])[:96]
            dest, _ = QFileDialog.getSaveFileName(
                parent,
                t("Save as", "Сохранить как"),
                hint + "." + asset["ext"],
                "Media (*." + asset["ext"] + ")",
            )
            if dest:
                Background(
                    parent,
                    lambda: save_copy(source, Path(dest)),
                    lambda _, err: (
                        warn(parent, err)
                        if err
                        else self.host.toast(t("Saved", "Сохранено"))
                    ),
                )

        self.rpc(key, "resolve", resolved, id=exact_id(identifier))

    def shutdown(self):
        self.closing = True
        for client in list(self.clients):
            if isValid(client):
                client.shutdown()
        self.clients.clear()


class EditorPort(QObject):
    """One string method, no host objects, properties or generic RPC."""

    @Slot(str)
    def post(self, raw):
        self.parent().receive(raw)


class StudioDialog(QDialog):
    def __init__(self, service, parent, key, page, assistant):
        from PySide6.QtWebChannel import QWebChannel

        from windows.inline_web import PreviewSurface

        super().__init__(parent)
        self.service = service
        self.key = exact_id(key)
        self.initial = page
        self.assistant = assistant
        self.jobs = {}
        self.loading = 0
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowModality(Qt.WindowModal)
        self.setWindowTitle(t("Media Studio", "Медиастудия"))
        screen = parent.screen().availableGeometry().size()
        self.resize(QSize(846, 765).boundedTo(screen - QSize(32, 70)))
        container = box(self)
        script = QFile(":/qtwebchannel/qwebchannel.js")
        if not script.open(QFile.ReadOnly):
            raise ValueError("Missing WebChannel")
        html = (ROOT / "proto_mind" / "media_studio.html").read_text("utf-8")
        bootstrap = bytes(script.readAll()).decode()
        self.surface = PreviewSurface(
            html.replace("/*PM_QT_BOOTSTRAP*/", bootstrap), self
        )
        self.channel = QWebChannel(self)
        self.port = EditorPort(self)
        self.channel.registerObject("studio", self.port)
        self.surface.page.setWebChannel(self.channel)
        container.addWidget(self.surface)
        self.surface.page.loadFinished.connect(self.loaded)

    def loaded(self, success):
        if success:
            self.reload()
        else:
            warn(self, t("Reopen Studio to try again.", "Откройте студию ещё раз."))
            self.close()

    def alive(self):
        return isValid(self) and self.service.editors.get(self.key) is self

    def push(self, data):
        if self.alive():
            self.surface.page.runJavaScript(
                "window.studioEvent(" + json.dumps(data) + ")"
            )

    def reload(self, **extra):
        if not self.alive():
            return
        service, key = self.service, self.key
        self.loading += 1
        serial = self.loading

        def done(state):
            if not self.alive() or serial != self.loading:
                return
            if self.assistant:
                self.assistant = ""
            elif key in service.drafts:
                state["draft"] = service.drafts[key]
            self.jobs = {j["id"]: j for j in state["jobs"]}
            self.push(
                dict(
                    type="state",
                    value=state,
                    page=self.initial,
                    lang=language.current,
                    linked=[r for r in PROVIDERS if service.vault.has("studio." + r)],
                    active=key in service.running,
                    **extra,
                )
            )

        def failed(message):
            if self.assistant and self.alive():
                self.assistant = ""
                self.reload(message=message)
            else:
                service.error(key, message)

        service.rpc(key, "state", done, assistant=self.assistant, fail=failed)

    def imported(self, asset):
        self.service.keep(self.key)
        self.reload(imported=asset)

    def review(self, quote):
        if not self.alive():
            return
        routes = quote["routes"]
        if routes and not ask(
            self,
            t("Create and spend credits?", "Создать с расходом средств?"),
            quote["review"]
            + "\n\n"
            + t(
                "Only each prompt and its selected reference go to the indicated service. "
                "Estimates are approximate. Provider charges may differ.",
                "Сервис получит текст своей дорожки и выбранный для неё кадр. "
                "Стоимость ориентировочная, итоговое списание зависит от сервиса.",
            ),
            t("Confirm generation", "Подтвердить генерацию"),
        ):
            self.push({"type": "cancel"})
            return
        self.service.start(self.key, routes, quote=quote)

    def account(self, op, route):
        service, key = self.service, self.key
        label = PROVIDERS[route]
        name = "studio." + route
        if route in service.credentials_busy:
            raise ValueError(t("Sign-in in progress.", "Уже выполняется вход."))
        if op == "disconnect":
            if ask(
                self,
                label,
                t(
                    "Remove access on this computer?",
                    "Удалить доступ на этом компьютере?",
                ),
                t("Disconnect", "Отключить"),
            ):
                service.vault.delete(name)
            self.reload()
        elif op == "check" and route in ACCOUNTS:
            service.with_keys(
                key,
                [route],
                lambda secrets: service.rpc(
                    key,
                    "account_check",
                    lambda row: self.reload(message=label + " · " + row["tool"]),
                    route=route,
                    credential=secrets[route],
                ),
            )
        elif op == "connect" and route in ACCOUNTS:
            service.credentials_busy.add(route)

            def save(result):
                service.credentials_busy.discard(route)
                service.vault.put(name, result["credential"])
                self.reload()

            def failed(message):
                service.credentials_busy.discard(route)
                service.error(key, message)

            service.rpc(key, "login", save, fail=failed, route=route)
        elif op == "connect":
            value, ok = QInputDialog.getText(
                self,
                label,
                t(
                    "API key · saved with Windows DPAPI",
                    "API-ключ · защищён Windows DPAPI",
                ),
                QLineEdit.Password,
            )
            if ok:
                from proto_mind.studio_login import access

                service.vault.put(name, access(route, value.strip()))
            self.reload()
        else:
            self.push({"type": "cancel"})

    def receive(self, raw):
        if not self.alive() or len(raw) > 120000:
            return
        service, key = self.service, self.key
        try:
            request = json.loads(raw)
            if not isinstance(request, dict):
                return
            op = request["op"]
            if op == "stash":
                service.drafts[key] = request["plan"]
            elif op == "reload":
                self.reload()
            elif op == "review" and key not in service.running:
                service.rpc(
                    key,
                    "quote",
                    self.review,
                    plan=request["plan"],
                    ru=language.current == "ru",
                )
            elif op == "recover" and key not in service.running:
                identifier = exact_id(request["id"])
                job = self.jobs[identifier]
                service.start(
                    key, job.get("resume_routes", job["routes"]), id=identifier
                )
            elif op == "stop":
                service.stop(key, self)
            elif op == "pick":
                formats = (
                    "*.png *.jpg *.jpeg"
                    if request.get("picture")
                    else "*.mp4 *.mov *.webm *.wav *.mp3 *.m4a *.jpg *.jpeg *.png"
                )
                selected, _ = QFileDialog.getOpenFileName(
                    self,
                    t("Local media", "Файл с устройства"),
                    "",
                    "Media (" + formats + ")",
                )
                if selected:
                    service.rpc(key, "import", self.imported, path=selected)
                else:
                    self.push({"type": "cancel"})
            elif op in ("save", "play"):
                service.asset(self, key, request["id"], save=op == "save")
            elif op == "defaults":
                service.rpc(
                    key,
                    "defaults",
                    lambda _: self.reload(message=t("Saved", "Сохранено")),
                    defaults=request["defaults"],
                )
            elif op == "voices":
                service.with_keys(
                    key,
                    ["eleven"],
                    lambda keys: service.rpc(
                        key,
                        "voices",
                        lambda row: self.push({"type": "voices", "value": row}),
                        route="eleven",
                        credential=keys["eleven"],
                    ),
                )
            elif op in ("connect", "disconnect", "check"):
                self.account(op, request["route"])
            elif op == "site":
                url = SITES[request["route"]]
                if request.get("link") and re.fullmatch(
                    r"https://suno\.com/(?:song|s)/[a-zA-Z0-9_-]+", request["link"]
                ):
                    url = request["link"]
                QDesktopServices.openUrl(QUrl(url))
            elif op == "brief":
                brief = request["text"].strip()
                if not 1 <= len(brief) <= 3200:
                    raise ValueError("Invalid Studio brief.")
                previous = service.host.store.chat(key).draft
                if previous.strip():
                    raise ValueError(
                        t(
                            "Send or clear the existing draft first.",
                            "Сначала отправьте или очистите текущий черновик.",
                        )
                    )
                service.host.store.update(
                    key, draft=t("🎬 Studio · ", "🎬 Студия · ") + brief
                )
                service.host.chat_changed(key)
                self.accept()
            else:
                self.push({"type": "cancel"})
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            RuntimeError,
        ) as exc:
            service.error(key, str(exc))


class StudioBadge(QObject):
    def __init__(self, view, layout):
        super().__init__(view)
        self.view = view
        self.service = view.host.studio
        self.frame, bar = panel(row=True, gap=4)
        self.label = button(
            "video",
            t("Open Studio library", "Открыть библиотеку студии"),
            self.open,
            label=" ",
            style="tag",
            size=29,
            color=MINT,
        )
        self.play = button(
            "play", t("Play", "Воспроизвести"), self.preview, size=27, color=MINT
        )
        self.save = button(
            "download",
            t("Save a copy", "Сохранить копию"),
            lambda: self.preview(True),
            size=27,
        )
        self.clear = button(
            "close", t("Hide card", "Скрыть карточку"), self.dismiss, size=27
        )
        bar.addWidget(self.label)
        bar.addStretch()
        for b in (self.play, self.save, self.clear):
            bar.addWidget(b)
        layout.addWidget(self.frame)
        self.frame.hide()
        self.service.changed.connect(self.refresh)

    def open(self):
        self.service.open(self.view, self.view.key, page="library")

    def preview(self, save=False):
        key = self.view.key
        asset = self.service.notices.get(key, {}).get("output")
        if asset:
            self.service.asset(self.view, key, asset, save)

    def dismiss(self):
        key = self.view.key
        self.service.notices.pop(key, None)
        self.service.changed.emit(key)

    def refresh(self, key):
        if key != self.view.key:
            return
        current = self.service.notices.get(key)
        self.frame.setVisible(bool(current))
        if not current:
            return
        active = key in self.service.running
        ready = bool(current.get("output"))
        self.clear.setVisible(not active)
        self.play.setVisible(ready)
        self.save.setVisible(ready)
        self.label.setText(
            t(" Studio · working…", " Студия · в работе…")
            if active
            else t(" Studio · ready", " Студия · готово")
            if ready
            else t(" Studio · check", " Студия · проверить")
        )
