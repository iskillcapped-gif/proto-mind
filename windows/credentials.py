"""Per-user DPAPI envelopes. Neither API secrets nor OAuth tokens enter SQLite."""

from __future__ import annotations

import ctypes as c
import hashlib
import os
from ctypes import wintypes as w
from pathlib import Path

from windows.storage import atomic_write


class _Blob(c.Structure):
    _fields_ = [("size", w.DWORD), ("data", c.c_void_p)]


def _transform(data: bytes, protect: bool) -> bytes:
    if os.name != "nt":
        raise OSError("Windows DPAPI is required to save credentials.")
    dll = c.WinDLL("crypt32", use_last_error=True)
    free = c.WinDLL("kernel32", use_last_error=True).LocalFree
    free.argtypes, free.restype = [w.HANDLE], w.HANDLE
    fn = dll.CryptProtectData if protect else dll.CryptUnprotectData
    fn.argtypes = [
        c.POINTER(_Blob),
        c.c_void_p,
        c.c_void_p,
        c.c_void_p,
        c.c_void_p,
        w.DWORD,
        c.POINTER(_Blob),
    ]
    fn.restype = w.BOOL
    buf = c.create_string_buffer(data)
    original = _Blob(len(data), c.addressof(buf))
    target = _Blob()
    try:
        if not fn(c.byref(original), None, None, None, None, 1, c.byref(target)):
            raise c.WinError(c.get_last_error())
        return c.string_at(target.data, target.size)
    finally:
        c.memset(buf, 0, len(buf))
        if target.data:
            c.memset(target.data, 0, target.size)
            free(target.data)


class Credentials:
    def __init__(self, folder: Path):
        self.folder = folder

    def _file(self, name):
        return self.folder / (hashlib.sha256(name.encode()).hexdigest() + ".dpapi")

    def has(self, name):
        return self._file(name).is_file()

    def put(self, name, value):
        if not value:
            raise ValueError("A credential cannot be empty")
        atomic_write(self._file(name), _transform(value.encode("utf-8"), True))

    def read(self, name):
        path = self._file(name)
        if not path.exists():
            return ""
        return _transform(path.read_bytes(), False).decode("utf-8")

    def delete(self, name):
        self._file(name).unlink(missing_ok=True)
