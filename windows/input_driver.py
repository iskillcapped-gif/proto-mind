"""Input for the one explicitly approved foreground window.

Stage and validate every operation before starting a batch. No clipboard, global
input hooks, privilege escalation or background typing. The GUI drives each
short step and releases all pressed buttons on stop or loss of focus.
"""

from __future__ import annotations

import ctypes as c
import struct
from ctypes import wintypes as w
from dataclasses import dataclass

from windows.win32 import api, checked


@dataclass(frozen=True)
class Frame:
    window: tuple | None
    rect: tuple[int, int, int, int]
    width: int
    height: int

    def screen(self, x, y):
        if not (type(x) == type(y) == int and 0 <= x < self.width and 0 <= y < self.height):
            raise ValueError("Position outside the current screenshot.")
        l, t, r, b = self.rect
        return l + int((x + 0.5) * (r - l) / self.width), t + int((y + 0.5) * (b - t) / self.height)

    def position(self, x, y):
        l, t, r, b = self.rect
        if not (l <= x < r and t <= y < b):
            raise ValueError("Pointer is outside the approved window.")
        return int((x - l) * self.width / (r - l)), int((y - t) * self.height / (b - t))

    def crop(self, region):
        a, b, d, e = region
        if not (0 <= a < d <= self.width and 0 <= b < e <= self.height):
            raise ValueError("Invalid zoom range.")
        l, t, r, h = self.rect
        x = (r - l) / self.width
        y = (h - t) / self.height
        return (int(a * x), int(b * y), max(1, round((d - a) * x)), max(1, round((e - b) * y)))


class _Mouse(c.Structure):
    _fields_ = [
        ("dx", w.LONG),
        ("dy", w.LONG),
        ("mouseData", w.DWORD),
        ("dwFlags", w.DWORD),
        ("time", w.DWORD),
        ("extra", c.c_size_t),
    ]


class _Key(c.Structure):
    _fields_ = [
        ("key", w.WORD),
        ("scan", w.WORD),
        ("flags", w.DWORD),
        ("time", w.DWORD),
        ("extra", c.c_size_t),
    ]


class _Payload(c.Union):
    _fields_ = [("mouse", _Mouse), ("key", _Key)]


class _Input(c.Structure):
    _fields_ = [("type", w.DWORD), ("value", _Payload)]


MOD = {"ctrl": 17, "control": 17, "cmd": 17, "shift": 16, "alt": 18, "option": 18}
KEYS = {
    **{ch: ord(ch.upper()) for ch in "abcdefghijklmnopqrstuvwxyz0123456789"},
    **{f"f{i}": 111 + i for i in range(1, 13)},
    "backspace": 8,
    "tab": 9,
    "enter": 13,
    "return": 13,
    "escape": 27,
    "esc": 27,
    "space": 32,
    "pageup": 33,
    "pagedown": 34,
    "end": 35,
    "home": 36,
    "left": 37,
    "up": 38,
    "right": 39,
    "down": 40,
    "insert": 45,
    "delete": 46,
    "del": 46,
    "plus": 187,
    "equal": 187,
    "minus": 189,
    "comma": 188,
    "period": 190,
    "slash": 191,
    "backslash": 220,
    "bracketleft": 219,
    "bracketright": 221,
}
MOUSE = {
    "click",
    "double_click",
    "triple_click",
    "right_click",
    "middle_click",
    "mouse_down",
    "mouse_up",
    "move",
    "drag",
    "scroll",
}


def keys(value, *, modifiers=False):
    if modifiers and not value:
        return ()
    if not value or len(value) > 80:
        raise ValueError("Specify a key or key combination.")
    words = [part.strip().lower().replace("_", "") for part in value.split("+")]
    try:
        mods = tuple(MOD[w] for w in (words if modifiers else words[:-1]))
        if len(mods) != len(set(mods)):
            raise KeyError()
        if modifiers:
            return mods
        return mods + (KEYS[words[-1]],)
    except KeyError:
        raise ValueError("Invalid key combination.") from None


def prepare(steps, frame, down=False):
    if not frame.window:
        raise ValueError("Capture a specific app for input. Desktop previews are read-only.")
    if not 1 <= len(steps) <= 16:
        raise ValueError("Invalid action count.")
    items = []
    seconds = 0
    for raw in steps:
        action = raw["action"]
        extra = raw.get("amount")
        value = raw.get("text")
        if action in MOUSE:
            if raw.get("x") is not None or raw.get("y") is not None:
                point = frame.screen(raw.get("x"), raw.get("y"))
            elif action in ("move", "drag"):
                raise ValueError("Supply a mouse position.")
            else:
                point = None
            mods = keys(value, modifiers=True)
            if action == "scroll" and (
                not raw.get("direction") or extra is not None and not 1 <= extra <= 100
            ):
                raise ValueError("Choose a scroll direction and 1–100 lines.")
            if down and action not in ("move", "mouse_up"):
                raise ValueError("Release the mouse button first.")
            if action == "mouse_down":
                down = True
            if action == "mouse_up":
                if not down:
                    raise ValueError("The task has not pressed the mouse button.")
                down = False
            end = frame.screen(raw.get("x2"), raw.get("y2")) if action == "drag" else None
            items.append((action, (point, end, mods, raw.get("direction"), extra)))
        elif action == "type":
            if not value or len(value) > 4000 or "\x00" in value:
                raise ValueError("Use a shorter non-empty message.")
            value.encode("utf-16-le")
            items.append((action, value))
        elif action in ("key", "hold_key"):
            if extra is not None and not 1 <= extra <= (30 if action == "hold_key" else 20):
                raise ValueError("Key duration or repeat outside limits.")
            if action == "hold_key":
                seconds += extra or 1
            items.append((action, (keys(value), extra or 1)))
        elif action == "wait":
            if extra is not None and not 1 <= extra <= 30:
                raise ValueError("Wait must be 1–30 seconds.")
            seconds += extra or 1
            items.append((action, extra or 1))
        elif action == "cursor_position":
            items.append((action, None))
        else:
            raise ValueError("Unsupported computer action.")
    if seconds > 45:
        raise ValueError("Keep total waits below 45 seconds.")
    return items


def key_event(key, flags=0):
    if key in (33, 34, 35, 36, 37, 38, 39, 40, 45, 46):
        flags |= 1
    return _Input(1, _Payload(key=_Key(key, 0, flags, 0, 0)))


def mouse_event(flags, delta=0):
    return _Input(0, _Payload(mouse=_Mouse(0, 0, delta & 0xFFFFFFFF, flags, 0, 0)))


def send(*events):
    if not events:
        return
    data = (_Input * len(events))(*events)
    n = api()[0].SendInput(len(events), data, c.sizeof(_Input))
    if n != len(events):
        raise OSError("Windows did not accept every input. Check the target before continuing.")


class Driver:
    def __init__(self):
        self.keys = []
        self.button = 0
        self.frame = None

    def reset(self):
        release = self.keys[::-1]
        self.keys = []
        up, self.button = self.button, 0
        if up:
            try:
                send(mouse_event(up))
            except OSError:
                pass
        for key in release:
            try:
                send(key_event(key, 2))
            except OSError:
                pass

    def verify(self, *, point=None):
        user = api()[0]
        window = checked(self.frame.window)
        if user.GetForegroundWindow() != window.hwnd or window.rect != self.frame.rect:
            raise ValueError("The approved window moved or lost focus. Inspect it again.")
        if point is not None:
            self.frame.position(*point)
            child = user.WindowFromPoint(w.POINT(*point))
            if not child or user.GetAncestor(child, 2) != window.hwnd:
                raise ValueError("Another window covers this point. No click.")
        return user

    def pointer(self):
        p = w.POINT()
        if not self.verify().GetCursorPos(c.byref(p)):
            raise ValueError("Cannot read pointer position.")
        return p.x, p.y

    def move(self, point):
        if not self.verify(point=point).SetCursorPos(*point) or self.pointer() != point:
            raise ValueError("The pointer was moved. Check the window.")

    def press(self, chord):
        self.keys.extend(chord)
        send(*(key_event(k) for k in chord))

    def unpress(self):
        send(*(key_event(k, 2) for k in reversed(self.keys)))
        self.keys = []

    def down(self, flags, up):
        if self.button:
            raise ValueError("Mouse is held.")
        self.button = up
        send(mouse_event(flags))

    def up(self):
        if self.button:
            send(mouse_event(self.button))
            self.button = 0

    def perform(self, item, result, *, attention=None):
        action, args = item
        marker = None
        self.verify()
        if attention and action in ("type", "key", "hold_key"):
            attention(None)
        if action == "wait":
            yield int(args * 1000)
        elif action == "cursor_position":
            marker = self.pointer()
            result["x"], result["y"] = self.frame.position(*marker)
        elif action == "type":
            for i in range(0, len(args), 20):
                self.verify()
                codes = args[i : i + 20].encode("utf-16-le")
                events = [
                    _Input(1, _Payload(key=_Key(0, k, flag, 0, 0)))
                    for (k,) in struct.iter_unpack("<H", codes)
                    for flag in (4, 6)
                ]
                send(*events)
                yield 12
        elif action in ("key", "hold_key"):
            chord, amount = args
            for _ in range(amount if action == "key" else 1):
                self.verify()
                self.press(chord)
                if action == "hold_key":
                    yield amount * 1000
                self.unpress()
                yield 30
        else:
            start, end, mods, direction, amount = args
            if start is None:
                start = self.pointer()
            self.move(start)
            if attention:
                attention(end or start)
            if mods:
                self.press(mods)
            if action in ("click", "double_click", "triple_click", "right_click", "middle_click"):
                press, release = {"right_click": (8, 16), "middle_click": (32, 64)}.get(action, (2, 4))
                for _ in range({"double_click": 2, "triple_click": 3}.get(action, 1)):
                    self.verify(point=start)
                    if self.pointer() != start:
                        raise ValueError("Pointer moved before the click.")
                    self.down(press, release)
                    self.up()
                    yield 42
            elif action == "scroll":
                delta = (amount or 5) * 120 * (-1 if direction in ("down", "left") else 1)
                send(mouse_event(0x800 if direction in ("up", "down") else 0x1000, delta))
            elif action == "drag":
                self.down(2, 4)
                for i in range(1, 19):
                    yield 16
                    self.move(tuple(round(a + (b - a) * i / 18) for a, b in zip(start, end)))
                self.up()
            elif action == "mouse_down":
                self.down(2, 4)
            elif action == "mouse_up":
                self.up()
            if mods:
                self.unpress()
            marker = end or start
        result["ok"] = True
        return marker  # Local pixels only, separate from the tool response.
