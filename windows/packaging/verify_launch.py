"""First-class launcher, profile lock, taskbar restore and clean exit in a disposable Windows VM."""

import ctypes as c
import os
import subprocess
import sys
import time
from contextlib import nullcontext
from ctypes import wintypes as w
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from windows.storage import Model, Profile, Store


def verify(dest, shortcut=None, *, when_active=None):
    if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        raise ValueError("This check needs a disposable Windows runner")
    user = c.WinDLL("user32", use_last_error=True)

    def call(name, result, *args):
        fn = getattr(user, name)
        fn.argtypes = args
        fn.restype = result
        return fn

    find = call("FindWindowW", w.HWND, w.LPCWSTR, w.LPCWSTR)
    owner = call("GetWindowThreadProcessId", w.DWORD, w.HWND, c.POINTER(w.DWORD))
    minimized = call("IsIconic", w.BOOL, w.HWND)
    visible = call("IsWindowVisible", w.BOOL, w.HWND)
    show = call("ShowWindowAsync", w.BOOL, w.HWND, c.c_int)
    post = call("PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    with (
        TemporaryDirectory(prefix="PM запуск ", dir=dest.parent)
        if shortcut is None
        else nullcontext(str(Profile.default().root))
    ) as folder:
        profile = Profile(Path(folder))
        profile.prepare()
        store = Store(profile)
        store.set("check_updates", False)
        key = store.create(model=Model("mock"))
        turn = store.begin(store.chat(key), "Проверка истории")
        assert store.finish(key, turn, "complete", "Текст для сохранения", detail={}, unread=False)
        store.update(key, draft="Мой черновик 💙")
        store.set("window_chats", [key])
        store.close()
        launch = [str(dest / "Proto-Mind.exe")]
        if shortcut is None:
            launch += ["--profile", folder]
        env = {
            **os.environ,
            "QT_QPA_PLATFORM": "windows",
            "PATH": os.pathsep.join([os.environ["WINDIR"] + r"\System32", os.environ["WINDIR"]]),
        }
        lock = profile.root / ".desktop.lock"
        proc = subprocess.Popen(launch, cwd=dest.parent, env=env)

        def wait(fn):
            start = time.monotonic()
            while time.monotonic() - start < 35:
                result = fn()
                if result:
                    return result
                if proc.poll() is not None:
                    raise RuntimeError("Client quit before showing its window " + str(proc.returncode))
                time.sleep(0.09)
            raise RuntimeError("Timed out waiting for " + fn.__name__)

        def window():
            if not lock.exists():
                return
            hwnd = find(None, "Proto-Mind")
            if not hwnd or not visible(hwnd):
                return
            pid = w.DWORD()
            owner(hwnd, c.byref(pid))
            if int(lock.read_bytes().splitlines()[0]) != pid.value:
                raise RuntimeError("Unexpected desktop owner")
            return hwnd

        try:
            hwnd = wait(window)
            assert show(hwnd, 6)
            wait(lambda: minimized(hwnd))
            if shortcut is not None:
                assert shortcut.is_file()
                os.startfile(shortcut)
            else:
                subprocess.run(launch, cwd=dest.parent, env=env, check=True, timeout=30)
            wait(lambda: window() == hwnd and not minimized(hwnd))
            if shortcut:
                print("Real Start menu shortcut restored the original window", flush=True)
            if when_active:
                when_active()
                assert proc.poll() is None and window() == hwnd
                print("Setup left the running instance and profile lock intact", flush=True)
            assert post(hwnd, 0x10, 0, 0)
            if proc.wait(timeout=25) != 0:
                raise RuntimeError("Unclean shutdown")
        finally:
            if proc.poll() is None:
                subprocess.run(["taskkill", "/pid", str(proc.pid), "/t", "/f"], timeout=20, check=False)
                proc.wait(timeout=10)
        assert not lock.exists()
        store = Store(profile)
        assert store.chat(key).draft == "Мой черновик 💙"
        assert store.messages(key)[-1]["text"] == "Текст для сохранения"
        store.close()
        print("First launch, relaunch to restore one window, profile lock and clean exit: OK", flush=True)
