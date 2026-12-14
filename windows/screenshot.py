"""One disposable process per screenshot. Never cache pixels or write them to disk."""

from __future__ import annotations

import base64
import json
import sys

from PySide6.QtGui import QImage

from windows.images import jpeg
from windows.win32 import dpi, pixels


def take(identity, rect=None, crop=None):
    bounds, raw = pixels(identity)
    if rect and tuple(rect) != bounds:
        raise ValueError("Window moved. Capture it again.")
    l, t, r, b = bounds
    pic = QImage(raw, r - l, b - t, (r - l) * 4, QImage.Format_RGB32)
    if crop:
        x, y, width, height = crop
        if x < 0 or y < 0 or width < 1 or height < 1 or x + width > r - l or y + height > b - t:
            raise ValueError("Invalid zoom bounds.")
        pic = pic.copy(x, y, width, height)
    url = jpeg(pic)
    small = QImage.fromData(base64.b64decode(url.split(",", 1)[1]), "JPEG")
    if small.isNull():
        raise ValueError("Empty screenshot.")
    return dict(rect=bounds, image_url=url, width=small.width(), height=small.height())


if __name__ == "__main__":
    dpi()
    try:
        data = take(**json.loads(sys.stdin.buffer.readline(65536)))
    except (OSError, ValueError, RuntimeError) as exc:
        data = dict(error=str(exc))
    sys.stdout.buffer.write(json.dumps(data).encode("utf-8"))
