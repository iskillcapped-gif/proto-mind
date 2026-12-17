"""Ordinary local video attachments. No original file path crosses the chat bridge."""
from __future__ import annotations

import base64
import hashlib
import os
import re
import stat
import tempfile
from collections import OrderedDict
from contextlib import contextmanager
from pathlib import Path
from threading import Lock
from uuid import uuid4

from proto_mind.native_chat_videos import (
    MAX_VIDEOS, MAX_VIDEO_BYTES, MAX_VIDEO_MS, VIDEO_SCHEMA, binding, groups, intervals,
)
from windows import clip
from windows.language import t

EXTENSIONS = {".mov", ".mp4", ".m4v", ".webm", ".mkv", ".ogv", ".avi", ".3gp", ".3g2",
              ".mpg", ".mpeg", ".mts", ".m2ts", ".flv", ".wmv"}
_posters = OrderedDict()
_lock = Lock()


def specs(items):
    return [item["spec"] for item in items if item["kind"] == "videos"]


def bounds_error():
    return t("Attach up to 6 different videos, up to 2 hours in total.",
             "Добавьте до 6 разных видео общей длительностью до 2 часов.")


def plan(videos):
    try:
        if len({Path(v["path"]) for v in videos}) != len(videos) or any(
            set(v) != {"path", "duration", "sound", "audio", "sha256"}
            or not isinstance(v["path"], str) or not Path(v["path"]).is_absolute()
            or Path(v["path"]).suffix.lower() not in EXTENSIONS or not re.fullmatch("[a-f0-9]{64}", v["sha256"])
            or type(v["sound"]) is not bool or type(v["audio"]) is not bool or v["sound"] and not v["audio"]
            for v in videos
        ):
            raise ValueError
        return groups([v["duration"] for v in videos])
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ValueError(bounds_error()) from None


def _check(stop):
    if stop is not None and stop.is_set():
        raise InterruptedError(t("Video preparation cancelled.", "Подготовка видео остановлена."))


def _changed():
    return ValueError(t("Video missing or changed. Attach it again.",
                        "Видео недоступно или изменилось. Добавьте файл заново."))


def fingerprint(path, protected):
    if not path.is_absolute() or path.suffix.lower() not in EXTENSIONS or ".." in path.parts:
        raise _changed()
    if os.name == "nt" and (not re.fullmatch("[A-Za-z]:", path.drive)
                            or any(":" in p or p.endswith((".", " ")) for p in path.parts[1:])):
        raise _changed()
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode) or not 0 < metadata.st_size <= MAX_VIDEO_BYTES:
        raise ValueError(t("Choose a regular video file up to 2 GB.", "Выберите обычный видеофайл до 2 ГБ."))
    if (path.is_symlink() or getattr(metadata, "st_file_attributes", 0) & 0x400
            or path.resolve().is_relative_to(Path(protected).resolve())
            or os.name == "nt" and any(p.is_symlink() or getattr(p, "is_junction", lambda: False)()
                                       for p in path.parents)):
        raise _changed()
    return [metadata.st_size, metadata.st_mtime_ns, metadata.st_ino]


def _digest(path, expected, stop, copy=None):
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        info = os.fstat(handle.fileno())
        if expected != [info.st_size, info.st_mtime_ns, info.st_ino]:
            raise _changed()
        while block := handle.read(512 * 1024):
            _check(stop)
            size += len(block)
            if size > expected[0]:
                raise _changed()
            h.update(block)
            if copy is not None:
                copy.write(block)
    if size != expected[0]:
        raise _changed()
    return h.hexdigest()


def poster(digest):
    with _lock:
        return _posters.get(digest)


def inspect(paths, protected, stop=None):
    from windows.media import decode

    if not 1 <= len(paths) <= MAX_VIDEOS or len(set(paths)) != len(paths):
        raise ValueError(bounds_error())
    items, total = [], 0
    for path in paths:
        _check(stop)
        expected = fingerprint(path, protected)
        info = decode(path, stop=stop)
        if not info["video"] or expected != info["fingerprint"]:
            raise ValueError(t("Choose a video or open Show Me for audio.",
                               "Выберите видео. Для аудио откройте Show Me."))
        total += info["duration"]
        if total > MAX_VIDEO_MS:
            raise ValueError(bounds_error())
        digest = _digest(path, expected, stop)
        sample = decode(path, "select", start=0, end=min(1500, info["duration"]), audio=False,
                        fingerprint=expected, stop=stop)
        if not sample["frames"] or fingerprint(path, protected) != expected:
            raise _changed()
        with _lock:
            _posters[digest] = base64.b64decode(sample["frames"][0]["jpeg"], validate=True)
            if len(_posters) > 40:
                _posters.popitem(last=False)
        item = dict(path=str(path), sha256=digest, duration=info["duration"],
                    audio=info["audio"], sound=info["audio"])
        items.append(dict(kind="videos", name=path.name, spec=item))
    plan(specs(items))
    return items


def verified_copy(video, protected, folder, stop=None):
    """Bind playback and sampling to the exact file selected, including on removable drives."""
    path = Path(video["path"])
    try:
        expected = fingerprint(path, protected)
        copy = Path(folder) / ("source" + path.suffix.lower())
        with copy.open("xb") as output:
            digest = _digest(path, expected, stop, output)
        if digest != video["sha256"] or fingerprint(path, protected) != expected:
            raise _changed()
        return copy
    except InterruptedError:
        raise
    except OSError:
        raise _changed() from None


@contextmanager
def snapshot(video, protected, stop):
    with tempfile.TemporaryDirectory(prefix="pm-video-") as folder:
        yield verified_copy(video, protected, folder, stop)


def cleanup(state, ref):
    if not ref:
        return
    for item in ref["clips"]:
        for part in item["parts"]:
            if re.fullmatch("[a-f0-9-]{36}", part["id"]):
                try:
                    (state / "ShowMePackets" / (part["id"] + ".json")).unlink(missing_ok=True)
                except OSError:
                    pass


def prepare(videos, state, protected, key, mode, stop, progress):
    from windows.media import decode

    batches = plan(videos)
    total = sum(map(len, batches))
    ref = dict(schema=VIDEO_SCHEMA, id=str(uuid4()), clips=[], requests=len(batches))
    done = 0
    try:
        for number, video in enumerate(videos):
            _check(stop)
            duration, sound = video["duration"], video["sound"]
            item = dict(duration=duration, sound=sound, parts=[])
            ref["clips"].append(item)
            with snapshot(video, protected, stop) as path:
                info = decode(path, stop=stop)
                if not info["video"] or info["duration"] != duration or info["audio"] != video["audio"]:
                    raise _changed()
                for index, (start, end) in enumerate(intervals(duration)):
                    _check(stop)
                    progress(done + 1, total)
                    part = decode(path, "select", start=start, end=end, audio=sound,
                                  fingerprint=info["fingerprint"], stop=stop, cover_end=True)
                    if not part["frames"] or bool(part.get("audio")) != sound:
                        raise ValueError(t("Missing video frames or audio. Check the clip or mute its audio.",
                                           "В части ролика нет кадров или звука. Проверьте файл или отключите звук."))
                    _check(stop)
                    label = binding(ref["id"], len(videos), number, duration, index)
                    item["parts"].append(clip.packet(state, key, part, mode, video=label))
                    done += 1
        _check(stop)
        return ref
    except Exception:
        cleanup(state, ref)
        raise
