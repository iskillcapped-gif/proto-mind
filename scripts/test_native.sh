#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
PROJECT_DIR="$(pwd)"
source "${PROJECT_DIR}/scripts/python_common.sh"
source "${PROJECT_DIR}/scripts/swift_common.sh"
PYTHON_BIN="$(select_proto_mind_python "${PROJECT_DIR}")"
if [[ " $* " == *" --live-peer-check "* || " $* " == *" --studio-media "* ]]; then
  LIVE_VERSION="$("${PYTHON_BIN}" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
  "${PYTHON_BIN}" scripts/prepare_live_runtime.py --python "${PYTHON_BIN}" \
    --destination "${PROJECT_DIR}/dist/live-runtime-${LIVE_VERSION}"
fi
TEMP_DIR="$(mktemp -d -t proto-mind-native-tests)"
trap 'rm -rf -- "$TEMP_DIR"' EXIT
cp assets/studio-atlas.jpg assets/studio-pulse.png windows/tests/messenger_fixture.html proto_mind/messenger.js proto_mind/browser_reference.js proto_mind/inline_app.html proto_mind/interactive_demo.html proto_mind/media_studio.html proto_mind/duck.html proto_mind/duck-chirp.wav "$TEMP_DIR/"

# AppKit must run its normal event loop to validate WebKit after parking.
if [[ $# -eq 0 || " $* " == *" --duck-only "* ]]; then
  swiftc -sdk "${PROTO_MIND_SELECTED_SDK}" -parse-as-library \
    native/Sources/{MobileRemoteProtocol,DuckState,DuckSurface}.swift \
    native/Tests/Fixtures/DuckWindow.swift -o "${TEMP_DIR}/duck-window"
  args=("$@")
  capture=()
  for ((i=0; i+1<$#; i++)); do
    if [[ "${args[i]}" == "--duck-capture" ]]; then capture=("${args[i+1]}"); fi
  done
  "${TEMP_DIR}/duck-window" ${capture[@]+"${capture[@]}"}
fi

swift build "${PROTO_MIND_SWIFT_BUILD_ARGS[@]}"
PDF_HELPER="$(swift build "${PROTO_MIND_SWIFT_BUILD_ARGS[@]}" --show-bin-path)/ProtoMindPDF"
SOURCES=()
for source_file in native/Sources/*.swift; do
  if [[ "${source_file}" != *ProtoMindApp.swift ]]; then
    SOURCES+=("${source_file}")
  fi
done
BIN_DIR="$(swift build "${PROTO_MIND_SWIFT_BUILD_ARGS[@]}" --show-bin-path)"
TERMINAL_OBJECTS=("${BIN_DIR}"/SwiftTerm.build/*.o)
swiftc -sdk "${PROTO_MIND_SELECTED_SDK}" -I "${BIN_DIR}/Modules" -parse-as-library "${SOURCES[@]}" ios/Shared/*.swift native/Tests/*.swift "${TERMINAL_OBJECTS[@]}" -o "${TEMP_DIR}/native-checks"
"${PYTHON_BIN}" scripts/native_smoke_fixture.py "${TEMP_DIR}/project"
if [[ " $* " == *" --studio-media "* ]]; then
  ln -s "${PROJECT_DIR}/dist/live-runtime-${LIVE_VERSION}" "${TEMP_DIR}/project/live_packages"
fi
# The full and interface suites exercise real Office previews in their isolated bridge.
if [[ $# -eq 0 || " $* " == *" --interface-only "* || " $* " == *" --studio-capture "* ||
      ( " $* " == *" --live-peer-check "* && " $* " != *" --live-voice-only "* ) ]]; then
  DOCUMENT_VERSION="$("${PYTHON_BIN}" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
  DOCUMENT_PACKAGES="${PROJECT_DIR}/dist/document-runtime-${DOCUMENT_VERSION}"
  if [[ ! -f "${DOCUMENT_PACKAGES}/proto-mind-document-runtime.json" ]]; then
    DOCUMENT_PACKAGES="${TEMP_DIR}/document-runtime"
    "${PYTHON_BIN}" scripts/prepare_document_runtime.py --python "${PYTHON_BIN}" --destination "${DOCUMENT_PACKAGES}"
  fi
  ln -s "${DOCUMENT_PACKAGES}" "${TEMP_DIR}/project/document_packages"
fi
"${PYTHON_BIN}" scripts/native_smoke_fixture.py "${TEMP_DIR}/session-spine-project" \
  --session-spine-state "${TEMP_DIR}/session-spine-state"
"${TEMP_DIR}/native-checks" --fixture "${TEMP_DIR}/project" --python "${PYTHON_BIN}" --pdf-helper "${PDF_HELPER}" \
  --icon-source "${PROJECT_DIR}/assets/proto_mind_native_icon.png" \
  --steering-service "${PROJECT_DIR}/native/Tests/Fixtures/steering_account.py" \
  --session-spine-fixture "${TEMP_DIR}/session-spine-project" \
  --session-spine-state "${TEMP_DIR}/session-spine-state" "$@"
