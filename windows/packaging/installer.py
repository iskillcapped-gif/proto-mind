"""Build with Inno Setup 6. Exercise a complete install cycle only in Windows CI."""

from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

from assemble import HERE, ROOT, check_desktop

sys.path.insert(0, str(ROOT))
from windows import VERSION


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def build(work):
    compiler = Path(os.environ["ProgramFiles(x86)"]) / "Inno Setup 6" / "ISCC.exe"
    if not compiler.is_file():
        raise SystemExit("Install Inno Setup 6 to create the installer.")
    subprocess.run(
        [str(compiler), "/Qp", "/DWork=" + str(work), "/DVersion=" + VERSION, str(HERE / "ProtoMind.iss")],
        check=True,
        timeout=760,
    )
    installer = work / "output" / f"Proto-Mind-{VERSION}-Windows-x64-Setup.exe"
    checksum = digest(installer)
    (installer.parent / "SHA256SUMS").write_text(
        checksum + "  " + installer.name + "\n", encoding="ascii", newline="\n"
    )
    print("Windows x64 installer", installer.stat().st_size, "bytes", checksum)
    return installer


def validate(work, installer):
    if (
        os.environ.get("GITHUB_ACTIONS") != "true"
        or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"
        or not work.is_relative_to(Path(os.environ["RUNNER_TEMP"]).resolve())
    ):
        raise SystemExit("Use the disposable GitHub-hosted Windows VM to exercise installation.")
    target = work / "Проверка приложения"
    # Qt shader caching can precede installation. The profile store itself must
    # never have been opened by self-tests on this disposable hosted VM.
    profile = Path(os.environ["LOCALAPPDATA"]) / "VIRENCORE" / "Proto-Mind"
    assert not target.exists()
    private = ("core", "state", "credentials", "workspace.sqlite3", "web", ".desktop.lock")
    assert not any((profile / name).exists() for name in private)
    marker = profile / "profile-check"
    marker.parent.mkdir(parents=True, exist_ok=True)
    assert not marker.exists()
    marker.write_text(str(uuid4()))
    original = marker.read_text()
    flags = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]
    shortcut = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Proto-Mind.lnk"
    assert not shortcut.exists()
    cmd = [str(installer), *flags, "/DIR=" + str(target)]

    def call(args, blocked=False):
        result = subprocess.run(args, timeout=155, check=False)
        if blocked:
            if result.returncode == 0:
                raise AssertionError("Update was allowed while the desktop was running.")
        else:
            result.check_returncode()
        if marker.read_text() != original:
            raise AssertionError("Setup must preserve the profile.")

    try:
        call(cmd)
        assert (target / "Proto-Mind.exe").is_file()
        print("Fresh installation in Unicode path: OK")
        check_desktop(target, work / "installed-test")
        assert not any((profile / name).exists() for name in private), (
            "Self-test touched the default profile."
        )
        from verify_launch import verify

        verify(target, shortcut, when_active=lambda: call(cmd, blocked=True))
        saved_history = digest(profile / "workspace.sqlite3")
        call(cmd)
        assert digest(profile / "workspace.sqlite3") == saved_history
        for source in (work / "app").rglob("*"):
            if source.is_file():
                installed = target / source.relative_to(work / "app")
                if not installed.is_file() or digest(source) != digest(installed):
                    raise RuntimeError(
                        "Installed file did not match " + str(source.relative_to(work / "app"))
                    )
        print("Reinstall verified against assembled files: OK")
    finally:
        uninstaller = target / "unins000.exe"
        if uninstaller.is_file():
            call([str(uninstaller), *flags])
    assert not (target / "Proto-Mind.exe").exists()
    assert not (target / "runtime/pythonw.exe").exists()
    assert not shortcut.exists()
    assert digest(profile / "workspace.sqlite3") == saved_history
    assert marker.read_text() == original
    print("Uninstall and user profile preservation: OK")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("work", type=Path)
    cli.add_argument("--test-install", action="store_true")
    args = cli.parse_args()
    work = args.work.resolve()
    package = build(work)
    if args.test_install:
        validate(work, package)
