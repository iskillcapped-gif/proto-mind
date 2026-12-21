"""Color only PM's UI surfaces and artwork. Never filter a window or its contents."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPalette
from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox, QLabel, QListWidget

from windows.language import t

ASSETS = Path(__file__).resolve().parents[1] / "assets"
ART = {"cube": ASSETS / "proto_mind_native_icon.png", "pulse": ASSETS / "pulse.png"}
PREF = "workspace_hue"
ORIGINAL = 174
SWATCHES = (None, 210, 262, 322, 9, 40, 85, 141)
MINT = "#6ae2d5"
CURRENT = None


def valid(value):
    return value if type(value) is int and 0 <= value < 360 else None


def title(hue):
    return {
        None: t("Original", "Фирменный"), 210: t("Azure", "Лазурь"), 262: t("Iris", "Ирис"),
        322: t("Peony", "Пион"), 9: t("Coral", "Коралл"), 40: t("Amber", "Янтарь"),
        85: t("Lime", "Лайм"), 141: t("Mint", "Мята"),
    }.get(hue, t("Hue ", "Оттенок ") + str(hue) + "°")


def pigment(hue, low=0.27, high=0.96):
    return QColor.fromHsvF((ORIGINAL if hue is None else hue) / 360, 1-low/high, high)


def luminance(color):
    def linear(x):
        return x / 12.92 if x <= 0.04045 else ((x+0.055)/1.055)**2.4
    r, g, b, _ = color.getRgbF()
    return linear(r)*0.2126 + linear(g)*0.7152 + linear(b)*0.0722


@lru_cache(maxsize=361)
def ink(hue):
    if hue is None:
        return MINT
    floor = 0.36
    while luminance(pigment(hue, floor, 0.99)) < 0.515:
        floor += 0.015
    return pigment(hue, floor, 0.99).name()


def accent():
    return ink(CURRENT)


# Surfaces get a small wash. Warnings, errors, permission controls, stop
# buttons, status badges, link blue and neutral body text are independent.
_WASH = {
    "#101215": .034, "#181b1f": .07, "#13161a": .045, "#1b2026": .07,
    "#1e2227": .06, "#1d2025": .05, "#24282e": .115, "#1a1e22": .04,
    "#14171b": .04, "#20242a": .055, "#23282e": .06, "#2c3239": .09,
    "#21262b": .08, "#272c32": .05, "#2c4445": .16, "#2b3238": .18, "#26383b": .18,
}


@lru_cache(maxsize=768)
def shade(value, hue):
    if hue is None:
        return value
    color = QColor(value)
    r, g, b, _ = color.getRgb()
    if value in _WASH:
        amount = _WASH[value]
        base = pigment(hue).getRgb()
        return QColor(*(round(v*(1-amount) + k*amount) for v, k in zip((r, g, b), base))).name()
    # Palette tokens for mint highlights, borders, buttons and selection fills.
    if g > r + 10 and b > r + 9 and abs(g - b) <= max(10, (g-r)*0.35):
        if g >= 184:
            return ink(hue) if r < 174 else pigment(hue, .83, 1).name()
        return pigment(hue, r/255, max(g, b)/255).name()
    return value


def ui(value):
    return shade(value, CURRENT)


@lru_cache(maxsize=1)
def stylesheet():
    return Path(__file__).with_name("desktop.qss").read_text(encoding="utf-8")


def apply(app, hue, *, force=False):
    """Change the live Qt palette in place. There is no chat or browser reload."""
    global CURRENT
    hue = valid(hue)
    if not force and hue == CURRENT:
        return
    CURRENT = hue
    palette = app.palette()
    palette.setColor(QPalette.Window, QColor(ui("#101215")))
    palette.setColor(QPalette.Link, QColor(accent()))
    palette.setColor(QPalette.Highlight, QColor(ui("#266860")))
    app.setPalette(palette)
    app.setStyleSheet(re.sub(r"#[0-9a-fA-F]{6}\b", lambda m: ui(m[0]), stylesheet()))
    # Existing QIcons are immutable pixmaps, so refresh only branded icons.
    from windows.design import refresh_icon, _tinted_icons
    # Preserve the recipes only while replacing icons on live controls.
    icons = _tinted_icons.copy()
    _tinted_icons.clear()
    for widget in app.allWidgets():
        if isinstance(widget, QAbstractButton):
            refresh_icon(icons, widget.icon(), widget.setIcon)
        elif isinstance(widget, QListWidget) and widget.objectName() == "prefs":
            for i in range(widget.count()):
                item = widget.item(i)
                if item:
                    refresh_icon(icons, item.icon(), item.setIcon)
        elif isinstance(widget, QComboBox) and widget.objectName() == "prefsCompact":
            for i in range(widget.count()):
                refresh_icon(icons, widget.itemIcon(i), lambda art: widget.setItemIcon(i, art))
        if widget.objectName() == "mediaStudioTab" and getattr(widget, "ready", False):
            widget.push(dict(type="appearance", hue=hue))
        if isinstance(widget, Mark) or widget.objectName() == "floatingCube":
            widget.update()


def select(store, hue):
    hue = valid(hue)
    if not store.profile.guest:
        store.set(PREF, hue)
    apply(QApplication.instance(), hue)


def restore(store):
    apply(QApplication.instance(), None if store.profile.guest else store.get(PREF))


@lru_cache(maxsize=2)
def layers(kind):
    """Split the originals once into a neutral layer and two light masks.
    Compositing the masks is fast even on high-DPI displays. Preserve alpha.
    """
    source = QImage(str(ART[kind])).scaledToWidth(288, Qt.SmoothTransformation)
    if source.isNull():
        raise ValueError("Missing workspace artwork")
    source = source.convertToFormat(QImage.Format_RGBA8888_Premultiplied)
    size = source.size()
    data = bytes(source.constBits())
    gray = bytearray(data)
    gray[1::4] = gray[2::4] = gray[::4]
    base = QImage(gray, size.width(), size.height(), source.bytesPerLine(), source.format()).copy()

    def mask(channel):
        values = bytes(max(0, c - r) for c, r in zip(data[channel::4], data[::4]))
        return QImage(values, size.width(), size.height(), size.width(), QImage.Format_Alpha8).copy()

    # Use both light channels so the darker side of the cube stays visible.
    return source, base, mask(1), mask(2)


@lru_cache(maxsize=12)
def artwork(kind, hue):
    source, base, green, blue = layers(kind)
    if hue is None:
        return source
    key = pigment(hue, 0, 1)
    image = base.copy()
    # Composite only the highlights. Restore the original edge alpha after
    # additive blending without passing over each pixel in a Python loop.
    painter = QPainter(image)
    painter.setCompositionMode(QPainter.CompositionMode_Plus)
    for mask, strength in ((green, .52), (blue, .48)):
        light = QImage(image.size(), QImage.Format_ARGB32_Premultiplied)
        light.fill(key)
        light.setAlphaChannel(mask)
        painter.setOpacity(strength)
        painter.drawImage(0, 0, light)
    painter.end()
    image.bits()[3::4] = bytes(source.constBits()[3::4])
    return image


class Mark(QLabel):
    def __init__(self, kind, size):
        super().__init__()
        self.kind = kind
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        img = artwork(self.kind, getattr(self, "preview", CURRENT))
        # Pre-filter the large source for small sidebar and picker sizes.
        size = max(1, round(self.width() * self.devicePixelRatioF()))
        p.drawImage(QRectF(self.rect()), img.scaledToWidth(size, Qt.SmoothTransformation))
        p.end()
