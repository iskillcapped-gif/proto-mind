"""Reproducible package inventory. Preserve every wheel's own metadata and notices."""

import json
import re
import shutil
from importlib.metadata import distributions
from pathlib import Path

EXTRA_NOTICES = {
    "SQLCipher-LICENSE.md": (
        "https://raw.githubusercontent.com/sqlcipher/sqlcipher/v4.20.0/LICENSE.md",
        "2a2826f6acf46fa650730cf42cbb22a642be33a7ef119c9c4f4bf6daf3bef48e",
    ),
    "LGPL-2.1.txt": (
        "https://raw.githubusercontent.com/FFmpeg/FFmpeg/n9.1/COPYING.LGPLv2.1",
        "246041b6ecf9bc32d718a62c57877c78b5eb397b6467e74ed7ae2626ab189c30",
    ),
    "GPL-2.0.txt": (
        "https://raw.githubusercontent.com/qt/qtbase/v6.12.1/LICENSES/GPL-2.0-only.txt",
        "8177f97513213526df2cf6184d8ff986c675afb514d4e68a404010521b880643",
    ),
    "Qt-LGPL-3.0.txt": (
        "https://raw.githubusercontent.com/qt/qtbase/v6.12.1/LICENSES/LGPL-3.0-only.txt",
        "da7eabb7bafdf7d3ae5e9f223aa5bdc1eece45ac569dc21b3b037520b4464768",
    ),
    "Qt-GPL-3.0.txt": (
        "https://raw.githubusercontent.com/qt/qtbase/v6.12.1/LICENSES/GPL-3.0-only.txt",
        "8ceb4b9ee5adedde47b31e975c1d90c73ad27b6b165a1dcd80c7c545eb65b903",
    ),
    "Codex-NOTICE.txt": (
        "https://raw.githubusercontent.com/openai/codex/rust-v0.177.4/NOTICE",
        "9d71575ecfd9a843fc1677b0efb08053c6ba9fd686a0de1a6f5382fd3c220915",
    ),
    "Codex-LICENSE.txt": (
        "https://raw.githubusercontent.com/openai/codex/rust-v0.177.4/LICENSE",
        "d17f227e4df5da1600391338865ce0f3055211760a36688f816941d58232d8dc",
    ),
    "Vosk-LICENSE.txt": (
        "https://raw.githubusercontent.com/alphacep/vosk-api/v0.3.45/COPYING",
        "bb618af833c817ab01c1564bd3ec75ba4b4f9cf30910a4a2168e30a674ee8cc6",
    ),
}

INFO = """Proto-Mind for Windows  |  VIRENCORE
The application source license is in LICENSE. Third-party components retain
their own terms. The libraries are dynamically loaded and replaceable.
To rebuild, use the instructions in windows/TESTING.md in the source tree.
https://github.com/iskillcapped-gif/proto-mind/releases

SQLCipher Community 4.20.0    notices/SQLCipher-LICENSE.md
https://github.com/sqlcipher/sqlcipher

Python 3.13.17    runtime/LICENSE.txt
https://www.python.org/downloads/release/python-31317/

OpenAI Codex CLI 0.177.4    notices/Codex-LICENSE.txt and notices/Codex-NOTICE.txt
https://github.com/openai/codex/tree/rust-v0.177.4
Bundled voice components include codex/codex-resources/voice/NOTICE.md.

Claude Agent SDK and Claude Code
https://github.com/anthropics/claude-agent-sdk-python
https://code.claude.com/docs/en/legal-and-compliance
https://www.anthropic.com/legal/commercial-terms
The SDK and the included provider executable have separate terms.
Claude Code is installed unmodified. Each user signs in with their own account.
See claude_packages for the installed components and their original notices.

Qt 6.12.1 / PySide6 and Shiboken
Qt libraries are dynamically loaded. The application does not prevent
replacement of these libraries with ABI-compatible versions or debugging
modifications to the libraries. See notices/Qt-LGPL-3.0.txt and Qt-GPL-3.0.txt.
Corresponding source archives and build instructions
https://download.qt.io/archive/qt/6.12/6.12.1/single/qt-everywhere-src-6.12.1.tar.xz
https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/pyside-setup-everywhere-src-6.12.1.tar.xz
https://doc.qt.io/qtforpython-6/building_from_source/windows.html
https://doc.qt.io/qtforpython-6/licenses.html
Chromium and other Qt WebEngine dependencies
https://doc.qt.io/qt-6/qtwebengine-licensing.html

The multimedia stack includes PyAV 19.1.0 and its FFmpeg 9.1 shared libraries.
Library licenses are separate. See notices/LGPL-2.1.txt, GPL-2.0.txt,
Qt-LGPL-3.0.txt and Qt-GPL-3.0.txt. The upstream build includes x264 and x265.
Source, patches, exact dependency versions and build scripts
https://github.com/PyAV-Org/PyAV/tree/v19.1.0
https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz
https://github.com/PyAV-Org/pyav-ffmpeg/tree/9.1-2
https://github.com/PyAV-Org/pyav-ffmpeg/blob/9.1-2/scripts/build-ffmpeg.py
https://ffmpeg.org/legal.html
Vosk speech recognition 0.3.45    notices/Vosk-LICENSE.txt
https://github.com/alphacep/vosk-api/tree/v0.3.45
Optional speech models are downloaded separately.
https://alphacephei.com/vosk/models

Installed Python components
Each .dist-info directory contains the publisher's metadata and any license
files provided in that wheel. Other embedded components can have additional
terms. See notices/inventory.json for the build hashes and source links.
"""


def wheel_key(name, version):
    return re.sub(r"[-_.]+", "-", name).lower() + "==" + version


def installed_hashes(lock, report):
    """Only publish the matching wheel hash, never a pip log or host details."""
    allowed = {}
    for line in lock.splitlines():
        line = line.partition("#")[0].strip()
        if not line:
            continue
        requirement, *options = line.split()
        name, _, version = requirement.partition("==")
        key = wheel_key(name, version)
        if (
            not version
            or key in allowed
            or not options
            or not all(re.fullmatch(r"--hash=sha256:[0-9a-f]{64}", option) for option in options)
        ):
            raise ValueError("Invalid or duplicate wheel pin for " + name)
        allowed[key] = {option.partition(":")[2] for option in options}
    hashes = {}
    for item in report["install"]:
        meta = item["metadata"]
        key = wheel_key(meta["name"], meta["version"])
        digest = item["download_info"]["archive_info"]["hashes"]["sha256"]
        if digest not in allowed.pop(key, ()):
            raise ValueError("Unverified wheel for " + key)
        hashes[key] = digest
    if allowed:
        raise ValueError("Missing wheels: " + ", ".join(allowed))
    return hashes


def write(dest, cache, fetch, components):
    folder = dest / "notices"
    folder.mkdir()
    for name, spec in EXTRA_NOTICES.items():
        shutil.copyfile(fetch(cache, spec), folder / name)
    here = Path(__file__).parent
    info = [INFO]
    packages = []
    for group, location in (
        ("ui", "packages"),
        ("claude", "claude_packages"),
        ("documents", "document_packages"),
    ):
        hashes = installed_hashes(
            (here / (group + ".txt")).read_text(encoding="utf8"),
            json.loads((cache / f"installed-{group}.json").read_text(encoding="utf8")),
        )
        for row in sorted(distributions(path=[str(dest / location)]), key=lambda d: d.name.lower()):
            key = row.name + "==" + row.version
            source = "https://pypi.org/project/" + row.name + "/" + row.version + "/"
            info.append(location + " / " + key + "    " + source)
            packages.append(
                dict(
                    name=row.name,
                    version=row.version,
                    group=group,
                    source=source,
                    sha256=hashes.pop(wheel_key(row.name, row.version)),
                )
            )
        if hashes:
            raise ValueError("Missing installed metadata: " + ", ".join(hashes))
    (folder / "inventory.json").write_text(
        json.dumps(dict(archives=components, wheels=packages), ensure_ascii=False, indent=2) + "\n",
        encoding="utf8",
    )
    (dest / "Third-party notices.txt").write_text("\n".join(info) + "\n", encoding="utf-8-sig")
    print("Verified package inventory against pinned wheels", len(packages))
