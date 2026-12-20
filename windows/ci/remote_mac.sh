#!/usr/bin/env bash
set -eu -o pipefail
cd "$(dirname "$0")/../.."
source scripts/swift_common.sh
TMP="$(mktemp -d -t pm-remote-check)"
trap 'rm -rf -- "$TMP"' EXIT
swiftc -parse-as-library -sdk "$PROTO_MIND_SELECTED_SDK" windows/ci/RemoteExchange.swift \
    native/Sources/MobileRemoteProtocol.swift native/Sources/DuckState.swift ios/Shared/*.swift -o "$TMP/ios"
QT_QPA_PLATFORM=offscreen python3 -B -m windows.ci.remote_mac "$TMP/ios"
