"""Scale and bound tool images before they leave the desktop."""

import base64

from PySide6.QtCore import QBuffer, QIODevice, Qt


def jpeg(image, limit=245000, edge=1440):
    if image.isNull():
        raise ValueError("Empty screenshot.")
    for size in (edge, 1136, 896, 640):
        shot = (
            image
            if max(image.width(), image.height()) <= size
            else image.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        )
        for quality in (83, 64, 45):
            buffer = QBuffer()
            buffer.open(QIODevice.WriteOnly)
            if not shot.save(buffer, "JPEG", quality):
                raise ValueError("Could not encode image.")
            if buffer.size() <= limit:
                return "data:image/jpeg;base64," + base64.b64encode(buffer.data().data()).decode("ascii")
    raise ValueError("Screenshot exceeds the size limit.")
