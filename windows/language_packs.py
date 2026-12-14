"""Explicit local speech languages. Downloads contain model data, never executables."""

from __future__ import annotations

import shutil
import tempfile
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZipFile

from windows.language import t


@dataclass(frozen=True)
class Pack:
    label: str
    locale: str
    name: str
    size: int
    digest: str

    @property
    def url(self):
        return "https://alphacephei.com/vosk/models/" + self.name + ".zip"

    def folder(self, root):
        return root / "Speech" / self.name

    def available(self, root):
        folder = self.folder(root)
        try:
            return (
                folder.resolve() == folder
                and (folder / "am/final.mdl").is_file()
                and (folder / "verified.sha256").read_text() == self.digest
            )
        except (ValueError, OSError):
            return False


PACKS = {
    "en": Pack(
        "English",
        "en_US",
        "vosk-model-small-en-us-0.15",
        41205931,
        "30f26242c4eb449f948e42cb302dd7a686cb29a3423a8367f99ff41780942498",
    ),
    "ru": Pack(
        "Русский",
        "ru_RU",
        "vosk-model-small-ru-0.22",
        46236750,
        "961d5ff98a17f4aa6de69864d0aa71fa5bac682301d2b5d17a3f24c5c99a46d4",
    ),
    "uk": Pack(
        "Українська",
        "uk_UA",
        "vosk-model-small-uk-v3-small",
        143914407,
        "ee05b6a8c796c53c61cd1c821d38e897e5bd67b4d691d8797ec8f9e5100d4247",
    ),
}


def install(root, pack, *, progress=lambda _: None, source=None, cancelled=lambda: False):
    if pack.available(root):
        return pack
    destination = pack.folder(root)
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if destination.parent.resolve(strict=True) != destination.parent or destination.exists():
        raise ValueError(t("Inspect the existing speech folder.", "Проверьте папку речевых моделей."))
    with tempfile.TemporaryDirectory(dir=destination.parent) as folder:
        base = Path(folder)
        archive = base / "package.zip"
        digest = sha256()
        with source.open("rb") if source else urlopen(pack.url, timeout=30) as inp, archive.open("xb") as out:
            if not source and not inp.url.startswith("https://"):
                raise ValueError("Secure download required.")
            while chunk := inp.read(256 * 1024):
                if cancelled():
                    raise InterruptedError("Cancelled")
                if out.tell() + len(chunk) > pack.size:
                    raise ValueError("Unexpected model size.")
                out.write(chunk)
                digest.update(chunk)
                progress(int(out.tell() * 95 / pack.size))
        if digest.hexdigest() != pack.digest or archive.stat().st_size != pack.size:
            raise ValueError(t("Download verification failed.", "Загруженный файл не прошёл проверку."))
        with ZipFile(archive) as data:
            if sum(m.file_size for m in data.infolist()) > 512 * 1024**2:
                raise ValueError("Unexpected language pack.")
            for entry in data.infolist():
                if cancelled():
                    raise InterruptedError("Cancelled")
                parts = entry.filename.rstrip("/").split("/")
                if (
                    parts[0] != pack.name
                    or any(name in {"", ".", ".."} or "\\" in name or ":" in name for name in parts)
                    or entry.external_attr >> 28 == 10
                ):
                    raise ValueError("Invalid language pack.")
                if not entry.is_dir():
                    output = base.joinpath(*parts)
                    output.parent.mkdir(parents=True, exist_ok=True)
                    with data.open(entry) as read, output.open("xb") as write:
                        shutil.copyfileobj(read, write)
        if not (base / pack.name / "am/final.mdl").is_file():
            raise ValueError("Incomplete language pack.")
        (base / pack.name / "verified.sha256").write_text(pack.digest, encoding="ascii")
        (base / pack.name).rename(destination)
        progress(100)
    return pack
