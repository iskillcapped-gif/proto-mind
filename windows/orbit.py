"""Port of native/Sources/VoiceOrb.swift. Draw the surface only while visible."""

from __future__ import annotations

import time
from math import cos, pi, sin

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QSizePolicy, QWidget

COLORS = {
    "listening": ("#19ffe1", "#2ea8ff", "#8545ff"),
    "speaking": ("#54e5ff", "#8f5cff", "#ff5cc7"),
    "thinking": ("#ffd161", "#ff5e45", "#9e42ff"),
    "paused": ("#d9eaff", "#7d9bbd", "#707a94"),
    "error": ("#ffb261", "#f0563d", "#d6426b"),
    "connecting": ("#24ebff", "#5270ff", "#b252ff"),
}
CIRCLE = [(a, cos(a), sin(a)) for a in (i * pi / 36 for i in range(73))]
DUST = [
    (i * 2.399963, 0.82 + abs(sin(i * 18.927)) ** 2.8 * 0.76, 0.5 + 0.5 * cos(i * 37.2))
    for i in range(1, 168)
]


def tint(a, b, f):
    return QColor.fromRgbF(*(x * (1 - f) + y * f for x, y in zip(a.getRgbF()[:3], b.getRgbF()[:3])))


def light(color, opacity):
    value = QColor(color)
    value.setAlphaF(max(0, min(1, opacity)))
    return value


def draw(p, rect, phase, elapsed, energy):
    t = elapsed * 0.59
    dim = 0.52 if phase in ("paused", "error") else 1
    energy = max(0.0, min(energy, 1.0))
    scale = min(rect.width(), rect.height()) * (0.354 + 0.022 * energy + 0.007 * sin(t * 2))
    if scale < 1:
        return
    top, mid, low = (QColor(z) for z in COLORS.get(phase, COLORS["connecting"]))
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setCompositionMode(QPainter.CompositionMode_Plus)
    p.translate(rect.center())
    p.setPen(Qt.NoPen)
    for x, y, r, c, a in [
        (0, 0, 1.39, mid, 0.25),
        (-0.29, -0.35, 0.99, top, 0.22 + energy * 0.09),
        (0.29, 0.35, 0.99, low, 0.43),
        (0.03, 0.07, 0.78, mid, 0.28),
    ]:
        point = QPointF(x * scale, y * scale)
        grad = QRadialGradient(point, r * scale)
        grad.setColorAt(0, light(c, a * dim))
        grad.setColorAt(0.48, light(c, 0.36 * a * dim))
        grad.setColorAt(1, light(c, 0))
        p.setBrush(QBrush(grad))
        p.drawEllipse(point, r * scale, r * scale)

    slope = -0.46 + 0.22 * sin(t * 0.8)
    roll = -0.4 + 0.24 * cos(t * 0.61)
    cr, sr, cs, ss = cos(roll), sin(roll), cos(slope), sin(slope)
    strength = 0.12 + energy * 0.145
    compact = scale < 50
    circle = [(a, co, si, sin(a + t * 1.2) * 0.17) for a, co, si in (CIRCLE[::2] if compact else CIRCLE)]
    rows = 16 if compact else 38
    for row in range(rows + 1):
        f = row / rows
        lat = (f - 0.5) * 3.05
        y, r = sin(lat), cos(lat)
        col = tint(top, mid, f * 2) if f < 0.5 else tint(mid, low, f * 2 - 1)
        bright = (0.5 + 0.5 * sin(lat * 5 + 2.6 * sin(t))) ** 5
        front, back = QPainterPath(), QPainterPath()
        px = py = 0
        before = None
        pulse = tint(col, QColor("#ffffff"), 0.54)
        p.setBrush(light(pulse, dim * 0.73))
        wave_phase = y * 3.8 - t * 2.2
        warp_phase = t * 1.8 - y * 4.6
        for i, (a, co, si, flow) in enumerate(circle):
            wave = sin(3 * a + wave_phase)
            warp = cos(2 * a + warp_phase)
            swell = r * (1 + 0.066 * wave * r + strength * 0.47 * warp)
            x, z = co * swell, si * swell
            h = y * 0.94 + r * (wave * strength + warp * 0.13 + flow)
            height = cs * h - ss * z
            depth = ss * h + cs * z
            k = 0.955 * scale / (1 - depth * 0.12)
            u, v = (cr * x - sr * height) * k, (sr * x + cr * height) * k
            near = depth > 0
            path = front if near else back
            if i == 0:
                path.moveTo(u, v)
            else:
                if before != near:
                    path.moveTo(px, py)
                path.lineTo(u, v)
            px, py, before = u, v, near
            if near and (i + row * 17) % 5 == 0:
                radius = 0.62 + 0.32 * sin(i * 19 + row * 13 + t * 3.1)
                p.drawEllipse(QPointF(u, v), radius, radius)
        p.strokePath(back, QPen(light(col, 0.21 * dim), 0.6))
        p.strokePath(front, QPen(light(col, (0.52 + 0.4 * bright) * dim), 0.72 + 0.35 * bright))
        if row % 2 == 0:
            p.strokePath(front, QPen(light(col, dim * (0.04 + 0.104 * bright)), 4.8))
    for a, r, b in DUST[:42] if compact else DUST:
        a += t * (0.12 + 0.13 * b)
        r += 0.09 * sin(3 * a + t) + energy * 0.07
        if r > 1.54:
            continue
        p.setBrush(light(top if sin(a) < 0 else low, max(0, 1.55 - r) * (0.13 + 0.72 * b) * dim))
        p.drawEllipse(QPointF(cos(a) * r * scale, sin(a) * r * scale), 0.42 + b * 0.52, 0.42 + b * 0.52)
    p.restore()


class Orb(QWidget):
    def __init__(self):
        super().__init__()
        self.phase = "connecting"
        self.level = 0.0
        self.stamp = time.monotonic()
        self.animate = QTimer(self, interval=47)
        self.animate.timeout.connect(self.pulse)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumHeight(155)

    def showEvent(self, event):
        self.pace()

    def hideEvent(self, event):
        self.animate.stop()

    def pace(self):
        if self.phase in ("error", "ended", "paused") or not self.isVisible():
            self.animate.stop()
        else:
            self.animate.start(59 if self.phase == "connecting" else 47)
        self.update()

    def state(self, phase):
        if phase != self.phase:
            self.phase = phase
            self.level = 0.0
            self.pace()

    def meter(self, value):
        self.level = min(1.0, max(value, self.level * 0.86))
        self.stamp = time.monotonic()

    def pulse(self):
        if time.monotonic() - self.stamp > 0.05:
            self.level *= 0.78
        self.update()

    def paintEvent(self, event):
        tick = time.monotonic() % 24000
        value = self.level
        if self.phase == "speaking" and tick and time.monotonic() - self.stamp > 0.18:
            value = 0.27 + 0.16 * sin(tick * 9) + 0.07 * sin(tick * 24)
        p = QPainter(self)
        try:
            draw(p, QRectF(self.rect()), self.phase, tick, value)
        finally:
            p.end()
