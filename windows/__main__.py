"""Launch the Windows desktop, with one writer per user profile."""

from __future__ import annotations

import argparse
import sys
import traceback
from pathlib import Path


def guest_session():
    # Keep the parent alive until Chromium, provider processes and SQLite have released their files.
    import subprocess
    import tempfile
    from windows.privacy import cleanup_temporary_profile

    profile = tempfile.TemporaryDirectory(prefix="pm-guest-")
    try:
        return subprocess.call([sys.executable, "-X", "utf8", "-B", "-m", "windows",
                                "--guest-window", "--profile", profile.name], cwd=Path(__file__).resolve().parents[1])
    finally:
        cleanup_temporary_profile(profile)


def release_web_profiles(window):
    """Called after pane shutdown and before releasing the profile lock."""
    from PySide6.QtCore import QCoreApplication, QEvent
    from shiboken6 import isValid

    # A WebEnginePage must go away before its persistent profile.
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    for session in list(window.web_profiles.values()):
        if isValid(session.profile):
            session.profile.deleteLater()
    window.web_profiles.clear()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def maintenance(window, store):
    from PySide6.QtCore import QThreadPool
    from windows.privacy import apply

    if not QThreadPool.globalInstance().waitForDone(15000):
        raise RuntimeError("A local operation is still finishing. Review the changes again.")
    release_web_profiles(window)
    apply(store, window.maintenance)


def main():
    parser = argparse.ArgumentParser(prog="Proto-Mind")
    parser.add_argument("--profile", type=Path, help="Separate local workspace for development or testing")
    parser.add_argument("--self-test", type=Path, metavar="OUTPUT", help="Use a disposable offline profile")
    parser.add_argument("--guest", action="store_true", help="Open a new temporary guest workspace")
    parser.add_argument("--guest-window", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.guest:
        if args.profile or args.self_test or args.guest_window:
            parser.error("Guest mode creates its own empty profile.")
        return guest_session()
    if args.guest_window and not args.profile:
        parser.error("Missing guest workspace.")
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
    profile = Profile(args.profile.absolute(), guest=args.guest_window) if args.profile else Profile.default()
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
        try:
            from windows.history_cipher import discard_stage

            discard_stage(profile.root)
            store = Store(profile)
        except Exception:
            warn(None, language.t("Could not open the workspace. Check the original Windows user, database and credentials. No reset was attempted.",
                                  "Не удалось открыть историю. Проверьте пользователя Windows, базу и ключи. Сброс не выполнялся."))
            return 0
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
        result = app.exec()
        if window.maintenance is None or profile.guest:
            if window.closing:
                release_web_profiles(window)
            return result
        server.close()
        server = None
        try:
            maintenance(window, store)
        except Exception as exc:
            warn(None, language.t("Could not finish. Check the local data before trying again. ",
                                  "Не удалось завершить операцию. Проверьте данные перед повтором. ") + str(exc))
            return 0
    finally:
        if server:
            server.close()
        if store:
            store.close()
        lock.unlock()
    try:
        from windows.data_center import launch
        launch(profile=args.profile)
    except OSError:
        warn(None, language.t("Changes saved. Please open Proto-Mind again.",
                              "Изменения сохранены. Откройте ПМ снова."))
    return result


if __name__ == "__main__":
    raise SystemExit(main())
