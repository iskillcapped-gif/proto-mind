#!/usr/bin/env bash
set -eu -o pipefail
cd "$(dirname "$0")/../.."
source scripts/swift_common.sh
source scripts/python_common.sh
PYTHON="$(select_proto_mind_python "$PWD")"
TMP="$(mktemp -d -t pm-archive-check)"
trap 'rm -rf -- "$TMP"' EXIT
swift build "${PROTO_MIND_SWIFT_BUILD_ARGS[@]}"
OUT="$(swift build "${PROTO_MIND_SWIFT_BUILD_ARGS[@]}" --show-bin-path)"
swiftc -parse-as-library -sdk "$PROTO_MIND_SELECTED_SDK" -I "$OUT/Modules" \
    windows/ci/ChatExchange.swift "$OUT"/ProtoMindNative.build/*.o "$OUT"/SwiftTerm.build/*.o -o "$TMP/transfer"
"$PYTHON" -B - "$TMP" <<'PY'
from pathlib import Path
import sys
from windows.tests.test_history import sample
from windows.history import export_archive
root=Path(sys.argv[1]).resolve()
store, _=sample(root)
export_archive(store.profile, root/"windows")
store.close()
PY
"$TMP/transfer" "$TMP"
"$PYTHON" -B - "$TMP" <<'PY'
from pathlib import Path
import sys
from windows.history import read_archive, merge
from windows.storage import Profile, Store
root=Path(sys.argv[1])
profile=Profile(root/"test-import")
profile.prepare()
db=Store(profile)
try:
    key,=merge(db, read_archive(root/"mac"))
    chat=db.chat(key)
    assert not (chat.workspace or chat.model.account or chat.full)
    assert db.history(key)[-1]["content"]=="Готово ✅"
    assert len(db.messages(key))==7
finally:
    db.close()
print("Verified Mac → Windows including draft, roles, Unicode and account isolation.")
PY
