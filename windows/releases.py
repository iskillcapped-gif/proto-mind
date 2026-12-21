"""Only a published Windows asset from our fixed repository may light up Update."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QProgressBar
from shiboken6 import isValid

from windows import VERSION
from windows.design import SOFT, Background, Sheet, button, text
from windows.language import t

REPO = "iskillcapped-gif/proto-mind"
API = "https://api.github.com/repos/" + REPO + "/releases?per_page=50"
DOWNLOAD = "https://github.com/" + REPO + "/releases/download/"
TAG = re.compile(r"v([0-9]{1,8}\.[0-9]{1,8}\.[0-9]{1,8})(-beta)?")
MAX_SIZE = 2_000_000_000


@dataclass(frozen=True)
class Release:
    version: str
    tag: str
    name: str
    digest: str
    size: int

    @property
    def url(self):
        return DOWNLOAD + self.tag + "/" + self.name


def select_release(rows, current=VERSION):
    if not isinstance(rows, list):
        raise ValueError("Invalid releases.")
    best = (*map(int, current.split(".")), True)
    found = None
    for row in rows:
        if not isinstance(row, dict) or row.get("draft") is not False:
            continue
        match = TAG.fullmatch(str(row.get("tag_name")))
        if not match or not isinstance(row.get("assets"), list):
            continue
        version = match[1]
        key = (*map(int, version.split(".")), not match[2])
        if key <= best:
            continue
        name = f"Proto-Mind-{version}-Windows-x64-Setup.exe"
        for item in row["assets"]:
            if not isinstance(item, dict) or item.get("name") != name or item.get("state") != "uploaded":
                continue
            digest = re.fullmatch("sha256:([a-f0-9]{64})", str(item.get("digest")))
            if digest and type(item.get("size")) is int and 0 < item["size"] <= MAX_SIZE:
                found = Release(version, match[0], name, digest[1], item["size"])
                best = key
    return found


def latest():
    req = Request(
        API, headers={"User-Agent": "Proto-Mind/" + VERSION, "Accept": "application/vnd.github+json"}
    )
    with urlopen(req, timeout=15) as r:
        raw = r.read(2_000_001)
        if r.status != 200 or r.url != API or len(raw) > 2_000_000:
            raise ValueError("Invalid response.")
    return select_release(json.loads(raw))


def save_download(release, path, stop):
    request = Request(release.url, headers={"User-Agent": "Proto-Mind/" + VERSION})
    with urlopen(request, timeout=45) as source:
        target = urlsplit(source.url)
        if (
            source.status != 200
            or target.scheme != "https"
            or target.hostname
            not in ("github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com")
        ):
            raise ValueError("Unexpected download host")
        write_verified(source, release, path, stop)
    return str(path)


def write_verified(source, release, path, stop):
    digest = hashlib.sha256()
    total = 0
    fd, tmp = tempfile.mkstemp(prefix=".pm-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            while not stop.is_set() and (data := source.read(1024**2)):
                total += len(data)
                if total > release.size:
                    raise ValueError("Unexpected size.")
                digest.update(data)
                f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if stop.is_set():
            raise InterruptedError("Cancelled.")
        if total != release.size or digest.hexdigest() != release.digest:
            raise ValueError("Checksum mismatch.")
        # Another program may have saved a file here during the download.
        # Publish a completed installer without ever replacing that file.
        if os.name == "nt":
            os.rename(tmp, path)
        else:
            os.link(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


class Updates:
    checking = False

    def present_update(self, release):
        self.update_release = release
        self.sidebar.updateButton.setVisible(bool(release))
        if release:
            label = t("Update", "Обновить") + " · " + release.version
            self.sidebar.updateButton.setText("  " + label)
            self.sidebar.updateButton.setAccessibleName(label)
            self.panes[0].update_button.setToolTip(label)
            self.panes[0].update_button.setAccessibleName(label)
        self.panes[0].update_button.setVisible(bool(release) and self.sidebar.isHidden())

    def check_update(self, parent=None):
        if self.closing or (parent is None and not self.store.get("check_updates", True)):
            return
        if self.checking:
            if parent:
                self.toast(t("Checking for updates…", "Проверяю обновления…"), parent)
            return
        self.checking = True

        def done(release, error):
            self.checking = False
            if self.closing or (parent is None and not self.store.get("check_updates", True)):
                return
            if not error:
                self.present_update(release)
            if parent is None or not isValid(parent):
                return
            if error:
                self.toast(
                    t(
                        "Couldn't check GitHub. Try again later.",
                        "Не удалось проверить GitHub. Попробуйте позже.",
                    ),
                    parent,
                )
            elif release:
                self.update_app(parent)
            else:
                self.toast(
                    t(
                        "No newer verified Windows installer was found.",
                        "Более нового установщика для Windows с контрольной суммой пока нет.",
                    ),
                    parent,
                )

        Background(self, latest, done)

    def update_app(self, parent):
        release = self.update_release
        if not release:
            return self.check_update(parent)
        dialog = Sheet(parent, t("Update Proto-Mind", "Обновить Proto-Mind"), 495, 260)
        dialog.body.addWidget(
            text(
                VERSION
                + "    →    "
                + release.version
                + "     ·     Windows x64     ·     "
                + str(round(release.size / 1024**2))
                + " MB",
                16,
            )
        )
        progress = QProgressBar()
        progress.setRange(0, 0)
        progress.hide()
        dialog.body.addWidget(progress)
        info = text(
            t(
                "We’ll verify the download before saving. Finish your tasks and close Proto-Mind before running the installer.",
                "Перед сохранением сверим контрольную сумму. Когда задачи завершатся, закройте ПМ и запустите установщик.",
            ),
            14,
            SOFT,
            wrap=True,
        )
        dialog.body.addWidget(info, 1)
        stop = threading.Event()
        dialog.finished.connect(lambda *_: stop.set())

        def accept():
            folder = QFileDialog.getExistingDirectory(
                dialog, t("Save installer in…", "Папка для установщика…")
            )
            if not folder:
                return
            path = Path(folder) / release.name
            if path.exists():
                info.setText(
                    t(
                        "That file already exists. Pick a different folder.",
                        "Такой файл уже есть. Выберите другую папку.",
                    )
                )
                return
            progress.show()
            dialog.acceptButton.setEnabled(False)

            def ready(saved, error):
                progress.hide()
                if error:
                    dialog.acceptButton.setEnabled(True)
                    info.setText(
                        t(
                            "The download or verification failed. Nothing was installed.",
                            "Не удалось скачать или проверить файл. Установка не запускалась.",
                        )
                    )
                    return
                info.setText(t("SHA-256 verified. Saved to ", "SHA-256 совпадает. Файл сохранён в ") + saved)
                dialog.acceptButton.hide()
                title = t("Open folder", "Открыть папку")
                dialog.body.addWidget(
                    button(
                        "folder",
                        title,
                        lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(folder)),
                        label="  " + title,
                        style="neutral",
                    )
                )

            Background(dialog, lambda: save_download(release, path, stop), ready)

        dialog.buttons(t("Download", "Скачать"), accept)
        dialog.show()
