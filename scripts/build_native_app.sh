#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
PROJECT_DIR="$(pwd)"
source "${PROJECT_DIR}/scripts/python_common.sh"
source "${PROJECT_DIR}/scripts/swift_common.sh"
PYTHON_BIN="$(select_proto_mind_python "${PROJECT_DIR}")" || {
  echo "Proto-Mind Native requires Python 3.11+." >&2
  exit 1
}
command -v swift >/dev/null || { echo "Install Apple Command Line Tools before building." >&2; exit 1; }
DOCUMENT_PYTHON_VERSION="$("${PYTHON_BIN}" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
"${PYTHON_BIN}" scripts/prepare_document_runtime.py --python "${PYTHON_BIN}" --destination "${PROJECT_DIR}/dist/document-runtime-${DOCUMENT_PYTHON_VERSION}"
"${PYTHON_BIN}" scripts/prepare_claude_runtime.py --python "${PYTHON_BIN}" --destination "${PROJECT_DIR}/dist/claude-runtime-${DOCUMENT_PYTHON_VERSION}"
"${PYTHON_BIN}" scripts/prepare_live_runtime.py --python "${PYTHON_BIN}" --destination "${PROJECT_DIR}/dist/live-runtime-${DOCUMENT_PYTHON_VERSION}"

swift build "${PROTO_MIND_SWIFT_BUILD_ARGS[@]}" -c release --product ProtoMindNative
swift build "${PROTO_MIND_SWIFT_BUILD_ARGS[@]}" -c release --product ProtoMindPDF
BIN_DIR="$(swift build "${PROTO_MIND_SWIFT_BUILD_ARGS[@]}" -c release --show-bin-path)"
APP_DIR="${PROTO_MIND_NATIVE_OUTPUT:-${PROJECT_DIR}/dist/Proto-Mind Native.app}"
CONTENTS="${APP_DIR}/Contents"
mkdir -p "${CONTENTS}/MacOS" "${CONTENTS}/Resources"
cp "${BIN_DIR}/ProtoMindNative" "${CONTENTS}/MacOS/ProtoMindNative"
cp "${BIN_DIR}/ProtoMindPDF" "${CONTENTS}/MacOS/ProtoMindPDF"
cp -Rf "${BIN_DIR}/SwiftTerm_SwiftTerm.bundle" "${CONTENTS}/Resources/"
mkdir -p "${CONTENTS}/Resources/Licenses"
cp proto_mind/recall_vectors.LICENSE "${CONTENTS}/Resources/Licenses/Blink-LICENSE.txt"
cp native/Distribution/SwiftTerm-LICENSE.txt "${CONTENTS}/Resources/Licenses/"
cp native/Info.plist "${CONTENTS}/Info.plist"
cp -R native/Resources/*.lproj "${CONTENTS}/Resources/"
cp assets/pulse.png assets/studio-atlas.jpg assets/studio-pulse.png proto_mind/messenger.js proto_mind/browser_reference.js proto_mind/inline_app.html proto_mind/interactive_demo.html proto_mind/media_studio.html proto_mind/duck.html proto_mind/duck-chirp.wav "${CONTENTS}/Resources/"
scripts/build_native_icon.sh "${CONTENTS}/Resources/ProtoMindCube.icns"

# Machine-local build metadata, not credentials or a public distributable config.
"${PYTHON_BIN}" -c 'import json, pathlib, sys; pathlib.Path(sys.argv[1]).write_text(json.dumps({"project_root": sys.argv[2], "python": sys.argv[3]}, indent=2) + "\n", encoding="utf-8")' \
  "${CONTENTS}/Resources/native-config.json" "${PROJECT_DIR}" "${PYTHON_BIN}"
chmod +x "${CONTENTS}/MacOS/ProtoMindNative"
chmod +x "${CONTENTS}/MacOS/ProtoMindPDF"
plutil -lint "${CONTENTS}/Info.plist"
# macOS ties privacy grants (screen, microphone, speech, automation) to the
# designated requirement. An ad-hoc one is the build's code hash, so every
# rebuild loses them; a local "Proto-Mind Local Signing" identity keeps them.
SIGNING_IDENTITY="${PROTO_MIND_CODESIGN_IDENTITY:-$(security find-identity -p codesigning 2>/dev/null \
  | awk -F'"' '$2 == "Proto-Mind Local Signing" { split($1, field, " "); print field[2]; exit }')}"
SIGNING_IDENTITY="${SIGNING_IDENTITY:--}"
codesign --force --sign "${SIGNING_IDENTITY}" "${CONTENTS}/MacOS/ProtoMindPDF"
codesign --force --sign "${SIGNING_IDENTITY}" "${APP_DIR}"
codesign --verify --strict "${APP_DIR}"
# Refresh this bundle's icon registration without resetting Dock or global caches.
touch "${APP_DIR}"
LSREGISTER="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
if [ -x "${LSREGISTER}" ]; then
  "${LSREGISTER}" -f "${APP_DIR}" || echo "App built; local icon registration refresh was unavailable." >&2
fi
printf 'Native app: %s\nLegacy PySide app was not modified.\n' "${APP_DIR}"
