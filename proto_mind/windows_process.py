"""Windows child-process plumbing. Keep provider keys and credentials isolated."""

import os
import subprocess
from pathlib import Path


def base_environment(*, user=False) -> dict:
    keys = {
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "COMSPEC",
        "PATHEXT",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "PROGRAMW6432",
        "PROGRAMDATA",
        "PROCESSOR_ARCHITECTURE",
        "NUMBER_OF_PROCESSORS",
        "TEMP",
        "TMP",
        "USERNAME",
        "LANG",
        "LC_ALL",
    }
    if user:
        keys.update({"USERPROFILE", "APPDATA", "LOCALAPPDATA", "HOMEDRIVE", "HOMEPATH"})
    env = {key: value for key, value in os.environ.items() if key.upper() in keys}
    env.update(PYTHONUTF8="1", PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
    paths = [str(Path(os.environ["SYSTEMROOT"]) / "System32"), os.environ["SYSTEMROOT"]]
    paths.extend(p for p in os.environ.get("PATH", "").split(";") if Path(p).is_absolute())
    env["PATH"] = ";".join(dict.fromkeys(paths))
    return env


def find_program(name):
    # Resolve the executable explicitly, never via cmd.exe or a project's cwd.
    for root in base_environment()["PATH"].split(";"):
        candidate = Path(root) / name
        if candidate.is_file():
            return str(candidate.resolve())
    return None


def git_executable():
    binary = find_program("git.exe")
    if not binary:
        raise ValueError("Install Git for Windows to use worktrees.")
    return binary


def terminate_tree(process):
    """Only for an explicitly cancelled PM child. No other provider session."""
    if process.poll() is not None:
        return
    path = Path(os.environ["SYSTEMROOT"]) / "System32" / "taskkill.exe"
    try:
        subprocess.run(
            [str(path), "/PID", str(process.pid), "/T", "/F"],
            timeout=5,
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass
    if process.poll() is None:
        process.kill()
    process.wait(timeout=4)


class PipeReader:
    """Selector replacement limited to a single subprocess pipe on Windows."""

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.pipe = None

    def register(self, pipe, _):
        self.pipe = pipe

    def select(self, seconds):
        import ctypes
        import msvcrt
        import time
        from ctypes import wintypes as w

        available = w.DWORD()
        peek = ctypes.WinDLL("kernel32", use_last_error=True).PeekNamedPipe
        peek.argtypes = [w.HANDLE, w.LPVOID, w.DWORD, w.LPVOID, ctypes.POINTER(w.DWORD), w.LPVOID]
        peek.restype = w.BOOL
        end = time.monotonic() + seconds
        handle = msvcrt.get_osfhandle(self.pipe.fileno())
        while True:
            if not peek(handle, None, 0, None, ctypes.byref(available), None):
                raise OSError("Service pipe closed. Check the action before retrying.")
            if available.value:
                return True
            left = end - time.monotonic()
            if left <= 0:
                return False
            time.sleep(min(0.02, left))


class AsyncPipeLines:
    """Read synchronous Popen input without registering it as an overlapped HANDLE.

    The first frame is read by the worker before accepting any other input.
    Only one coroutine owns this stream. Avoid a blocking executor read that
    would stall asyncio.run() shutdown until the parent closes its end.
    """

    def __init__(self, stream, limit):
        self.stream = stream
        self.limit = limit
        self.pending = bytearray()
        self.pipe = PipeReader()
        self.pipe.register(stream, None)

    async def readline(self):
        import asyncio

        start = 0
        while True:
            end = self.pending.find(b"\n", start)
            if end >= 0:
                if end + 1 > self.limit:
                    raise ValueError("Worker input exceeded its limit.")
                result = bytes(self.pending[: end + 1])
                del self.pending[: end + 1]
                return result
            if len(self.pending) >= self.limit:
                raise ValueError("Worker input exceeded its limit.")
            start = len(self.pending)
            if not self.pipe.select(0):
                await asyncio.sleep(0.025)
                continue
            data = os.read(self.stream.fileno(), min(65536, self.limit - start))
            if not data:
                return b""
            self.pending.extend(data)

    def close(self):
        self.pending.clear()
