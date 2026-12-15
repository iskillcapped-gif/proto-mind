"""Inspect the actual installed App Server. No provider, credentials or user config."""

from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

# Gate optional controls on the shipped method AND the specific fields we send.
_FIELDS = {
    "history": ("thread/turns/list", "itemsView"),
    "branch": ("thread/fork", "lastTurnId", "excludeTurns"),
    "switch": ("turn/settings/update", "turnId", "model", "effort"),
    "ask": ("thread/sample", "expectedTurnId", "allowInProgressTurn"),
    "terminals": ("thread/backgroundTerminals/list", "threadId"),
    "compact": ("thread/compact/start", "threadId"),
    "review": ("review/start", "target"),
    "external": ("turn/start", "toolOutput"),
    "goal": ("thread/goal/set", "origin", "status", "tokenBudget"),
    "project": ("thread/start", "approvalsReviewer", "approvalPolicy", "sandbox"),
}


def capabilities(schema: dict) -> frozenset[str]:
    methods = {}
    for entry in schema["oneOf"]:
        properties = entry["properties"]
        ref = properties.get("params", {}).get("$ref", "").split("/")[-1]
        fields = schema["definitions"].get(ref, {}).get("properties", {})
        for method in properties["method"]["enum"]:
            methods[method] = set(fields)
    enabled = {
        name
        for name, (method, *fields) in _FIELDS.items()
        if method in methods and set(fields) <= methods[method]
    }
    if "turnId" not in methods.get("thread/items/list", ()):
        enabled.discard("history")
    if "history" not in enabled:
        enabled.discard("branch")
    if not {"thread/goal/get", "thread/goal/clear"} <= methods.keys():
        enabled.discard("goal")
    return frozenset(enabled)


@lru_cache(maxsize=4)
def _discover(path: str, stamp: int, size: int) -> frozenset[str]:
    from proto_mind.native_codex import codex_environment

    try:
        with TemporaryDirectory(prefix="pm-cli-schema-") as temporary:
            root = Path(temporary)
            home = root / "profile"
            (home / "tmp").mkdir(parents=True)
            (root / "codex-user-home").mkdir()
            output = root / "schema"
            subprocess.run(
                [path, "app-server", "generate-json-schema", "--experimental", "--out", str(output)],
                cwd=root,
                env=codex_environment(home),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
                timeout=12,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            file = output / "ClientRequest.json"
            if file.stat().st_size < 16 * 1024 * 1024:
                return capabilities(json.loads(file.read_text(encoding="utf-8")))
    except (subprocess.SubprocessError, KeyError, AttributeError, ValueError, OSError, TypeError):
        pass
    return frozenset()


def discover(executable: str) -> frozenset[str]:
    try:
        info = Path(executable).stat()
        return _discover(executable, info.st_mtime_ns, info.st_size)
    except OSError:
        return frozenset()
