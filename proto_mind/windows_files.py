"""Windows implementation of the small descriptor-based file API used by PM.

Directory handles pin each ancestor without delete sharing. A child operation
accepts exactly one path component. Never follow a junction or a symbolic link
while traversing a workspace or store. Native lock ranges belong to the open
file handle and survive other handles being closed.
"""

from __future__ import annotations

import ctypes as c
import errno
import msvcrt
import os as _os
import stat as _stat
import threading
from ctypes import wintypes as w
from pathlib import Path

O_DIRECTORY, O_NOFOLLOW, O_NONBLOCK = 1 << 27, 1 << 28, 1 << 29
LOCK_SH, LOCK_EX, LOCK_NB, LOCK_UN = 1, 2, 4, 8
_kernel = c.WinDLL("kernel32", use_last_error=True)


def _api(name, result, *params):
    func = getattr(_kernel, name)
    func.restype, func.argtypes = result, params
    return func


_create = _api("CreateFileW", w.HANDLE, w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE)
_info = _api("GetFileInformationByHandleEx", w.BOOL, w.HANDLE, c.c_int, w.LPVOID, w.DWORD)
_close = _api("CloseHandle", w.BOOL, w.HANDLE)
_lock = _api("LockFileEx", w.BOOL, w.HANDLE, w.DWORD, w.DWORD, w.DWORD, w.DWORD, w.LPVOID)
_unlock = _api("UnlockFileEx", w.BOOL, w.HANDLE, w.DWORD, w.DWORD, w.DWORD, w.LPVOID)
_move = _api("MoveFileExW", w.BOOL, w.LPCWSTR, w.LPCWSTR, w.DWORD)
_INVALID = c.c_void_p(-1).value
_offset_lock = threading.Lock()


def __getattr__(name):
    return getattr(_os, name)


def local_drive(path):
    drive = Path(path).drive
    return len(drive) == 2 and drive[0].isascii() and drive[0].isalpha() and drive[1] == ":"


def _part(name):
    name = _os.fspath(name)
    if (
        not isinstance(name, str)
        or not name
        or name[-1] in " ."
        or any(ch in '<>:"/\\|?*' or ord(ch) < 32 for ch in name)
    ):
        raise OSError(errno.EINVAL, "Invalid local path component")
    reserved = getattr(_os.path, "isreserved", None)
    if reserved(name) if reserved else Path(name).is_reserved():
        raise OSError(errno.EINVAL, "Reserved local path component")
    return name


def _path(path, parent=None):
    if parent is not None:
        if not isinstance(parent, _Directory) or not parent.pins:
            raise OSError(errno.EBADF, "Directory already closed")
        return parent.path / _part(path)
    path = Path(path)
    if not path.is_absolute() or not local_drive(path):
        raise OSError(errno.EINVAL, "Select a folder on a local Windows drive")
    for part in path.parts[1:]:
        _part(part)
    return path


class _Pin:
    handle = None

    def __init__(self, path, directory, flags=0):
        # FILE_FLAG_OPEN_REPARSE_POINT inspects the link rather than its target.
        access = 0x80 if directory else 0x80000000  # READ_ATTRIBUTES or GENERIC_READ
        if flags & (_os.O_RDWR | _os.O_WRONLY):
            access = 0x40000000 if flags & _os.O_WRONLY else 0xC0000000
        if flags & _os.O_CREAT:
            disposition = 1 if flags & _os.O_EXCL else 4  # CREATE_NEW or OPEN_ALWAYS
        else:
            disposition = 3  # OPEN_EXISTING
        value = _create(str(path), access, 3, None, disposition, 0x02200000, None)
        if value == _INVALID:
            raise c.WinError(c.get_last_error())
        self.handle = value
        try:
            attrs = (w.DWORD * 2)()  # FILE_ATTRIBUTE_TAG_INFO
            if not _info(value, 9, c.byref(attrs), c.sizeof(attrs)):
                raise c.WinError(c.get_last_error())
            if attrs[0] & _stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise OSError(errno.ELOOP, "Links and junctions are not supported here")
            if bool(attrs[0] & _stat.FILE_ATTRIBUTE_DIRECTORY) != directory:
                raise OSError(errno.ENOTDIR if directory else errno.EISDIR, "Unexpected file type")
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.handle is not None:
            _close(self.handle)
            self.handle = None

    def __del__(self):
        self.close()


class _Directory:
    def __init__(self, path, parent=None):
        self.path = path
        if parent is not None:
            self.pins = parent.pins + (_Pin(path, True),)
        else:
            self.pins = tuple(_Pin(item, True) for item in [*reversed(path.parents), path])


def open(path, flags, mode=0o600, *, dir_fd=None):
    path = _path(path, dir_fd)
    if flags & O_DIRECTORY or (flags == _os.O_RDONLY and path.is_dir()):
        return _Directory(path, dir_fd)
    # Hold the parent chain until the leaf is open, including for absolute paths.
    chain = dir_fd or _Directory(path.parent)
    pin = _Pin(path, False, flags)
    try:
        mode = _os.O_BINARY | (flags & (_os.O_APPEND | _os.O_WRONLY | _os.O_RDWR))
        fd = msvcrt.open_osfhandle(pin.handle, mode)
        pin.handle = None
        try:
            if flags & _os.O_TRUNC:
                _os.ftruncate(fd, 0)
            return fd
        except BaseException:
            _os.close(fd)
            raise
    finally:
        pin.close()
        del chain


def close(fd):
    if isinstance(fd, _Directory):
        fd.pins = ()
    else:
        _os.close(fd)


def flock(fd, operation):
    handle = msvcrt.get_osfhandle(fd)
    overlapped = (c.c_size_t * 5)()
    if operation & LOCK_UN:
        ok = _unlock(handle, 0, 0xFFFFFFFF, 0xFFFFFFFF, overlapped)
    else:
        flags = int(bool(operation & LOCK_NB)) | (2 if operation & LOCK_EX else 0)
        ok = _lock(handle, flags, 0, 0xFFFFFFFF, 0xFFFFFFFF, overlapped)
    if not ok:
        error = c.get_last_error()
        if error == 33 and operation & LOCK_NB:
            raise BlockingIOError(errno.EWOULDBLOCK, "This file is busy")
        raise c.WinError(error)


def pread(fd, count, offset):
    # All descriptors here are private to a store operation.
    with _offset_lock:
        old = _os.lseek(fd, 0, _os.SEEK_CUR)
        try:
            _os.lseek(fd, offset, _os.SEEK_SET)
            return _os.read(fd, count)
        finally:
            _os.lseek(fd, old, _os.SEEK_SET)


def fsync(fd):
    # Windows does not support _commit on a directory. Publication uses
    # flushed file handles and a write-through rename below.
    if not isinstance(fd, _Directory):
        _os.fsync(fd)


def stat(path, *, dir_fd=None, follow_symlinks=True):
    return _os.stat(_path(path, dir_fd), follow_symlinks=follow_symlinks)


def fstat(fd):
    if isinstance(fd, _Directory):
        return _os.stat(fd.path, follow_symlinks=False)
    return _os.fstat(fd)


def scandir(fd):
    return _os.scandir(fd.path if isinstance(fd, _Directory) else fd)


def listdir(fd):
    return _os.listdir(fd.path if isinstance(fd, _Directory) else fd)


def mkdir(name, mode=0o700, *, dir_fd=None):
    return _os.mkdir(_path(name, dir_fd), mode)


def replace(src, dst, *, src_dir_fd=None, dst_dir_fd=None):
    source, target = _path(src, src_dir_fd), _path(dst, dst_dir_fd)
    if not _move(str(source), str(target), 0x9):
        raise c.WinError(c.get_last_error())


def link(src, dst, *, src_dir_fd=None, dst_dir_fd=None, follow_symlinks=False):
    source, target = _path(src, src_dir_fd), _path(dst, dst_dir_fd)
    _os.link(source, target, follow_symlinks=False)


def unlink(path, *, dir_fd=None):
    return _os.unlink(_path(path, dir_fd))


def owned_file(fd):
    """Accept the user SID or the token's default owner for newly created files."""
    security = c.WinDLL("advapi32", use_last_error=True)
    process = _api("GetCurrentProcess", w.HANDLE)()
    token, owner, descriptor = w.HANDLE(), w.LPVOID(), w.LPVOID()
    security.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, c.POINTER(w.HANDLE)]
    security.GetSecurityInfo.argtypes = [w.HANDLE, w.DWORD, w.DWORD] + [w.LPVOID] * 5
    security.GetTokenInformation.argtypes = [w.HANDLE, w.DWORD, w.LPVOID, w.DWORD, w.LPVOID]
    security.EqualSid.argtypes = [w.LPVOID, w.LPVOID]
    if not security.OpenProcessToken(process, 8, c.byref(token)):
        raise c.WinError(c.get_last_error())
    try:
        status = security.GetSecurityInfo(
            msvcrt.get_osfhandle(fd), 1, 1, c.byref(owner), None, None, None, c.byref(descriptor)
        )
        if status:
            raise c.WinError(status)
        for kind in (1, 4):  # TokenUser, TokenOwner
            size = w.DWORD()
            security.GetTokenInformation(token, kind, None, 0, c.byref(size))
            info = c.create_string_buffer(size.value)
            if not security.GetTokenInformation(token, kind, info, size.value, c.byref(size)):
                raise c.WinError(c.get_last_error())
            if security.EqualSid(owner, c.c_void_p.from_buffer(info)):
                return True
        return False
    finally:
        _close(token)
        if descriptor:
            _api("LocalFree", w.HANDLE, w.HANDLE)(descriptor)
