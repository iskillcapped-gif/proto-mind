"""Assemble an isolated Windows runtime on Windows. Never traverse a user's profile."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess as sp
import sys
import tarfile
import zipfile
from hashlib import sha256
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
PYTHON = (
    "https://www.python.org/ftp/python/3.13.17/python-3.13.17-embed-amd64.zip",
    "9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38",
)
CODEX = (
    "https://github.com/openai/codex/releases/download/rust-v0.178.0/codex-package-x86_64-pc-windows-msvc.tar.gz",
    "b46485bda8f31d2368e59f6afab21dacc0497b2324c72c64ed36e3cbc017ba64",
)
VOSK = (
    "https://files.pythonhosted.org/packages/c0/4c/deb0861f7da9696f8a255f1731bb73e9412cca29c4b3888a3fcb2a930a59/vosk-0.3.45-py3-none-win_amd64.whl",
    "6994ddc68556c7e5730c3b6f6bad13320e3519b13ce3ed2aa25a86724e7c10ac",
)
EXTRAS = (
    "LICENSE",
    "assets/proto_mind_native_icon.png",
    "assets/pulse.png",
    "assets/studio-atlas.jpg",
    "assets/studio-pulse.png",
    "proto_mind/persona/brother-0.1.0.json",
    "proto_mind/starter_skills.json",
    "proto_mind/recall_vectors.bin",
    "proto_mind/recall_vectors.LICENSE",
    "proto_mind/inline_app.html",
    "proto_mind/messenger.js",
    "proto_mind/browser_reference.js",
    "proto_mind/media_studio.html",
    "proto_mind/duck.html",
    "proto_mind/duck-chirp.wav",
    "proto_mind/interactive_demo.html",
    "proto_mind/voice_samples.json",
)


def download(cache, spec):
    url, digest = spec
    target = cache / url.split("/")[-1]
    if not target.is_file():
        with urlopen(url, timeout=120) as source, target.open("xb") as f:
            shutil.copyfileobj(source, f)
    checksum = sha256()
    with target.open("rb") as f:
        for chunk in iter(lambda: f.read(1024**2), b""):
            checksum.update(chunk)
    if checksum.hexdigest() != digest:
        raise ValueError("Downloaded archive does not match pinned SHA-256: " + target.name)
    return target


def copy_source(dest):
    sources = list(ROOT.glob("proto_mind/*.py")) + list(ROOT.glob("proto_mind/reasoners/*.py"))
    sources += [src for ext in ("py", "qss", "ps1", "svg") for src in ROOT.glob("windows/*." + ext)]
    sources += [ROOT / f for f in EXTRAS]
    for p in sources:
        if p.name in ("pyside_app.py", "desktop_app.py"):
            continue
        if not p.is_file() or p.is_symlink():
            raise ValueError("Unexpected source: " + p.name)
        out = dest / p.relative_to(ROOT)
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, out)


def runtime(dest, cache):
    pyro = dest / "runtime"
    with zipfile.ZipFile(download(cache, PYTHON)) as z:
        z.extractall(pyro)
    # Only the bundled source and libraries. No user site, .pth scripts or CWD.
    (pyro / "python313._pth").write_text(
        "python313.zip\n.\n..\n../packages\n../claude_packages\n../claude_packages/win32\n"
        "../claude_packages/win32/lib\n../claude_packages/Pythonwin\n../claude_packages/pywin32_system32\n"
        "../document_packages\n",
        encoding="ascii",
    )
    with tarfile.open(download(cache, CODEX), "r:gz") as tar:
        tar.extractall(dest / "codex", filter="data")
    (dest / "voice").mkdir()
    with zipfile.ZipFile(download(cache, VOSK)) as z:
        for name in ("libvosk.dll", "libgcc_s_seh-1.dll", "libstdc++-6.dll", "libwinpthread-1.dll"):
            (dest / "voice" / name).write_bytes(z.read("vosk/" + name))
    for group, folder in [
        ("ui", "packages"),
        ("claude", "claude_packages"),
        ("documents", "document_packages"),
    ]:
        out = dest / folder
        sp.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--only-binary=:all:",
                "--disable-pip-version-check",
                "--require-hashes",
                "--report",
                str(cache / f"installed-{group}.json"),
                "--no-compile",
                "-q",
                "--target",
                str(out),
                "-r",
                str(HERE / f"{group}.txt"),
            ],
            check=True,
        )
        if group != "ui":
            marker = "document" if group == "documents" else group
            (out / f"proto-mind-{marker}-runtime.json").write_text(
                json.dumps({"runtime": marker, "target": "win_amd64"})
            )
        # Wheels' console scripts carry build machine paths. PM invokes libraries and bundled binaries directly.
        for sub in ("bin", "Scripts"):
            if (out / sub).is_dir():
                shutil.rmtree(out / sub)
    for ext in ("pywintypes313.dll", "pythoncom313.dll"):
        p = dest / "claude_packages" / "pywin32_system32" / ext
        if p.is_file():
            shutil.copyfile(p, pyro / ext)
    # Qt tools that are not part of the runtime.
    qt = dest / "packages/PySide6"
    for candidate in (
        "include",
        "typesystems",
        "examples",
        "glue",
        "doc",
        "designer.exe",
        "linguist.exe",
        "assistant.exe",
        "lrelease.exe",
        "qml",
        "QtAsyncio",
        "scripts",
        "translations/qtwebengine_locales.qt_pak",
        "translations/designer.qm",
    ):
        p = qt / candidate
        if p.is_file():
            p.unlink()
        elif p.is_dir():
            shutil.rmtree(p)
    for path in qt.glob("*.pyi"):
        path.unlink()
    # A Widgets app. Remove unreferenced designer, 3D, mapping and chart packages.
    unused = (
        "3D",
        "Quick3D",
        "Graphs",
        "Charts",
        "Designer",
        "Help",
        "Test",
        "Bluetooth",
        "VirtualKeyboard",
        "Location",
        "HttpServer",
        "Sensors",
        "Nfc",
        "SpatialAudio",
        "Scxml",
        "Serial",
        "RemoteObjects",
        "DataVisualization",
        "WebView",
        "QuickControls2Designer",
        "QuickTest",
        "OpcUa",
        "StateMachine",
        "QmlDebug",
        "Bodymovin",
        "QuickTimeline",
        "Grpc",
        "Protobuf",
        "ScriptTools",
        "WebEngineQuick",
    )
    for prefix in unused:
        for path in (*qt.glob("Qt" + prefix + "*.pyd"), *qt.glob("Qt6" + prefix + "*.dll")):
            path.unlink()
    for folder in dest.iterdir():
        if folder.is_dir():
            print(
                "Bundle",
                folder.name,
                sum(f.stat().st_size for f in folder.rglob("*") if f.is_file()) // 1024**2,
                "MiB",
            )
    print("Packaged runtimes", flush=True)


def launcher(dest, work):
    # Use a Win32 GUI entry point so the client never needs a terminal or system Python.
    import struct

    from PySide6.QtGui import QImage

    raw = QImage(str(dest / "assets/proto_mind_native_icon.png"))
    if raw.isNull():
        raise ValueError("Missing application artwork")
    sizes = [16, 24, 32, 48, 64, 128, 256]
    directory = struct.pack("<HHH", 0, 1, len(sizes))
    data = b""
    for size in sizes:
        from PySide6.QtCore import Qt

        path = work / "icon.png"
        raw.scaledToWidth(size, Qt.SmoothTransformation).save(str(path))
        image = path.read_bytes()
        directory += struct.pack(
            "<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(image), 6 + 16 * len(sizes) + len(data)
        )
        data += image
    (work / "app.ico").write_bytes(directory + data)
    csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    sp.run(
        [
            str(csc),
            "/nologo",
            "/target:winexe",
            "/platform:x64",
            "/optimize+",
            "/win32icon:" + str(work / "app.ico"),
            "/out:" + str(dest / "Proto-Mind.exe"),
            str(HERE / "Launcher.cs"),
        ],
        check=True,
    )


def main():
    args = argparse.ArgumentParser()
    args.add_argument("output", type=Path)
    work = args.parse_args().output.resolve()
    if sys.platform != "win32" or sys.version_info[:2] != (3, 13):
        raise SystemExit("Build on x64 Windows with CPython 3.13.")
    work.mkdir(exist_ok=True, parents=True)
    dest = work / "app"
    dest.mkdir()
    copy_source(dest)
    runtime(dest, work)
    from notices import write

    write(dest, work, download, dict(python=PYTHON, codex=CODEX, vosk=VOSK))
    launcher(dest, work)
    print(
        "Application assembled",
        sum(f.stat().st_size for f in dest.rglob("*") if f.is_file()) // 1024**2,
        "MiB",
    )
    sp.run(
        [str(dest / "runtime/python.exe"), "-X", "utf8", "-B", str(HERE / "verify_runtime.py")],
        check=True,
        cwd=dest,
        timeout=140,
    )
    sp.run(
        [str(dest / "runtime/python.exe"), "-X", "utf8", "-B", str(HERE / "verify_claude.py")],
        check=True,
        cwd=dest,
        timeout=80,
    )
    if os.environ.get("GITHUB_ACTIONS") == "true":
        sp.run(
            [str(dest / "runtime/python.exe"), "-X", "utf8", "-B", str(HERE / "verify_speech.py")],
            check=True,
            cwd=dest,
            timeout=240,
        )
    print("Verifying the launcher, real desktop and packaged WebEngine", flush=True)
    check_desktop(dest, work / "assembled-test")
    if os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted":
        from verify_launch import verify

        verify(dest)


def check_desktop(dest, out):
    result = sp.run(
        [str(dest / "Proto-Mind.exe"), "--self-test", str(out)],
        cwd=dest.parent,
        check=False,
        env={**os.environ, "QT_QPA_PLATFORM": "windows"},
        timeout=140,
    )
    if result.returncode or not (out / "check.json").is_file():
        if (out / "failure.txt").is_file():
            print((out / "failure.txt").read_text(encoding="utf-8"))
        raise RuntimeError("The standalone desktop did not complete its self-test.")
    test = json.loads((out / "check.json").read_text())
    if test["plugin"] != "windows" or not test["ok"]:
        raise RuntimeError("Desktop tests did not use the Windows platform.")
    print("Verified packaged desktop", test)


if __name__ == "__main__":
    main()
