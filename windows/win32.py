"""Small typed Win32 surface, shared by reviewed replays and interactive PC control.

Window pixels always come from the selected HWND. The desktop fallback is never
used for an individual window, even if it cannot draw itself into our bitmap.
"""

from __future__ import annotations

import ctypes as c
import os
import struct
from ctypes import wintypes as w
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


@dataclass(frozen=True)
class Window:
    hwnd: int
    pid: int
    image: str
    title: str
    rect: tuple[int, int, int, int]

    @property
    def app(self):
        return Path(self.image).stem

    @property
    def identity(self):
        return self.hwnd, self.pid, self.image

    def in_checkout(self, root):
        try:
            image = Path(self.image)
            path = image.resolve(strict=True)
            return (
                path == image
                and path.is_file()
                and path.suffix.lower() == ".exe"
                and path.is_relative_to(Path(root).resolve(strict=True))
            )
        except (OSError, ValueError):
            return False


def signature(lib, name, result, *args):
    fun = getattr(lib, name)
    fun.argtypes = list(args)
    fun.restype = result
    return fun


@lru_cache
def api():
    if os.name != "nt":
        raise ValueError("Windows desktop is required.")
    user = c.WinDLL("user32", use_last_error=True)
    kernel = c.WinDLL("kernel32", use_last_error=True)
    gdi = c.WinDLL("gdi32", use_last_error=True)
    P, H, I, B, D = c.POINTER, w.HANDLE, w.INT, w.BOOL, w.DWORD
    proc = c.WINFUNCTYPE(B, H, w.LPARAM)
    signature(user, "EnumWindows", B, proc, w.LPARAM)
    signature(user, "GetWindowThreadProcessId", D, H, P(D))
    signature(user, "GetWindowRect", B, H, P(w.RECT))
    signature(user, "GetWindowTextW", I, H, w.LPWSTR, I)
    signature(user, "GetAncestor", H, H, w.UINT)
    signature(user, "GetForegroundWindow", H)
    signature(user, "WindowFromPoint", H, w.POINT)
    signature(user, "IsWindowVisible", B, H)
    signature(user, "IsIconic", B, H)
    signature(user, "SetForegroundWindow", B, H)
    signature(user, "ShowWindowAsync", B, H, I)
    signature(user, "GetSystemMetrics", I, I)
    signature(user, "GetCursorPos", B, P(w.POINT))
    signature(user, "SetCursorPos", B, I, I)
    signature(user, "GetAsyncKeyState", c.c_short, I)
    signature(user, "GetDC", H, H)
    signature(user, "ReleaseDC", I, H, H)
    signature(user, "PrintWindow", B, H, H, w.UINT)
    signature(user, "SendInput", w.UINT, w.UINT, c.c_void_p, I)
    signature(user, "RegisterHotKey", B, H, I, w.UINT, w.UINT)
    signature(user, "UnregisterHotKey", B, H, I)
    signature(kernel, "CloseHandle", B, H)
    signature(kernel, "CreateMutexW", H, c.c_void_p, B, w.LPCWSTR)
    signature(kernel, "OpenProcess", H, D, B, D)
    signature(kernel, "QueryFullProcessImageNameW", B, H, D, w.LPWSTR, P(D))
    signature(gdi, "CreateCompatibleDC", H, H)
    signature(gdi, "DeleteDC", B, H)
    signature(gdi, "CreateDIBSection", H, H, c.c_void_p, w.UINT, P(c.c_void_p), H, D)
    signature(gdi, "SelectObject", H, H, H)
    signature(gdi, "DeleteObject", B, H)
    signature(gdi, "BitBlt", B, H, I, I, I, I, H, I, I, D)
    signature(gdi, "GdiFlush", B)
    return user, kernel, gdi, proc


def dpi():
    if os.name == "nt":
        user = api()[0]
        # A helper may be launched by an unaware parent. The UI already uses
        # PerMonitorV2. Keep input and frame rectangles in physical pixels.
        if hasattr(user, "SetThreadDpiAwarenessContext"):
            signature(user, "SetThreadDpiAwarenessContext", w.HANDLE, w.HANDLE)(-4)


def identify(hwnd, *, title=True):
    user, kernel, *_ = api()
    pid = w.DWORD()
    rect = w.RECT()
    if not (
        hwnd
        and user.IsWindowVisible(hwnd)
        and user.GetWindowRect(hwnd, c.byref(rect))
        and user.GetWindowThreadProcessId(hwnd, c.byref(pid))
    ):
        return None
    name = c.create_unicode_buffer(1025)
    if title:
        user.GetWindowTextW(hwnd, name, len(name))
    proc = kernel.OpenProcess(0x1000, False, pid.value)
    if not proc:
        return None
    try:
        image = c.create_unicode_buffer(32768)
        length = w.DWORD(len(image))
        if not kernel.QueryFullProcessImageNameW(proc, 0, image, c.byref(length)):
            return None
    finally:
        kernel.CloseHandle(proc)
    return Window(
        int(hwnd), pid.value, image.value, name.value, (rect.left, rect.top, rect.right, rect.bottom)
    )


def windows(*, include_own=False):
    user, _, _, proc = api()
    entries = []

    @proc
    def visit(hwnd, _):
        pid = w.DWORD()
        if not user.GetWindowThreadProcessId(hwnd, c.byref(pid)):
            return True
        if not include_own and pid.value == os.getpid():
            return True
        info = identify(hwnd)
        if info and info.title.strip() and info.rect[2] > info.rect[0] and info.rect[3] > info.rect[1]:
            entries.append(info)
        return True

    user.EnumWindows(visit, 0)
    return entries


def screen_rect():
    user = api()[0]
    return 0, 0, user.GetSystemMetrics(0), user.GetSystemMetrics(1)


def checked(identity):
    user = api()[0]
    info = identify(identity[0], title=False)
    if not info or info.identity != tuple(identity) or user.IsIconic(info.hwnd):
        raise ValueError("The window changed, closed or is minimized.")
    return info


def pixels(identity):
    """Capture into a top-down 32-bit DIB. Only called in a killable child."""
    user, _, gdi, _ = api()
    rect = checked(identity).rect if identity else screen_rect()
    left, top, right, bottom = rect
    width, height = right - left, bottom - top
    if not (0 < width <= 16384 and 0 < height <= 16384 and width * height <= 38_000_000):
        raise ValueError("Unsupported window dimensions.")
    dc = user.GetDC(None)
    if not dc:
        raise RuntimeError("No screen drawing surface.")
    memory = bitmap = previous = None
    try:
        header = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = c.c_void_p()
        memory = gdi.CreateCompatibleDC(dc)
        bitmap = gdi.CreateDIBSection(dc, header, 0, c.byref(bits), None, 0)
        if not (memory and bitmap and bits):
            raise RuntimeError("Cannot allocate recording surface.")
        previous = gdi.SelectObject(memory, bitmap)
        if not previous:
            raise RuntimeError("Cannot select recording surface.")
        if identity:
            if not user.PrintWindow(identity[0], memory, 2) or checked(identity).rect != rect:
                raise ValueError("The app cannot share this window or its size changed.")
        elif not gdi.BitBlt(memory, 0, 0, width, height, dc, left, top, 0x40CC0020):
            raise RuntimeError("Cannot capture primary monitor.")
        gdi.GdiFlush()
        return rect, c.string_at(bits, width * height * 4)
    finally:
        if previous:
            gdi.SelectObject(memory, previous)
        if bitmap:
            gdi.DeleteObject(bitmap)
        if memory:
            gdi.DeleteDC(memory)
        user.ReleaseDC(None, dc)
