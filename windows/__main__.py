"""Launch the Windows desktop, with one writer per user profile."""

from __future__ import annotations

import argparse
import sys
import traceback
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(prog="Proto-Mind")
    parser.add_argument("--profile", type=Path, help="Separate local workspace for development or testing")
    parser.add_argument("--self-test", type=Path, metavar="OUTPUT", help="Use a disposable offline profile")
    args = parser.parse_args()
    if args.self_test and args.profile:
        parser.error("Self-test creates its own empty profile.")
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("VIRENCORE.ProtoMind.Desktop")
    from PySide6.QtCore import QLockFile, Qt
    from PySide6.QtWidgets import QApplication

    from windows import language
    from windows.design import setup, warn
    from windows.shell import Desktop
    from windows.storage import Profile, Store

    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
    # Chromium and the graphics backend ask Qt for app-specific cache paths.
    # Use distinct paths even for Qt's process-global caches in test profiles.
    if args.self_test or args.profile:
        from hashlib import sha256

        from PySide6.QtCore import QStandardPaths

        scope = str((args.self_test or args.profile).absolute()).encode("utf-8")
        if args.self_test:
            QStandardPaths.setTestModeEnabled(True)
        QApplication.setOrganizationName("VIRENCORE")
        QApplication.setApplicationName("PM-" + sha256(scope).hexdigest()[:12])
    else:
        QApplication.setOrganizationName("VIRENCORE")
        QApplication.setApplicationName("Proto-Mind")
    app = QApplication([sys.argv[0]])
    app.setQuitOnLastWindowClosed(False)
    setup(app)
    if args.self_test:
        from windows.selfcheck import run

        return run(app, args.self_test.resolve())
    profile = Profile(args.profile.absolute()) if args.profile else Profile.default()
    profile.prepare()
    lock = QLockFile(str(profile.root / ".desktop.lock"))
    lock.setStaleLockTime(0)
    from windows.activation import listen, reveal

    if not lock.tryLock(0):
        if reveal(profile):
            return 0
        warn(
            None,
            language.t(
                "Proto-Mind is already using this profile. Check the taskbar or the floating cube.",
                "Профиль уже открыт в Proto-Mind. Посмотрите на панель задач или найдите куб.",
            ),
        )
        return 0
    store = server = None
    try:
        store = Store(profile)
        language.use(store.get("language", language.current))
        window = Desktop(store)

        def handle(exc, reason, tb):
            if sys.stderr is not None:
                traceback.print_exception(exc, reason, tb)
            if not window.closing:
                window.toast(
                    language.t(
                        "This action failed. Check the result before trying again.",
                        "Не удалось выполнить действие. Проверьте результат перед повтором.",
                    )
                )

        sys.excepthook = handle
        window.start()
        server = listen(window, profile, window.reveal)
        return app.exec()
    finally:
        if server:
            server.close()
        if store:
            store.close()
        lock.unlock()


if __name__ == "__main__":
    raise SystemExit(main())
