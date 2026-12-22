"""Local Mac maintenance after writers have shut down. Not a bridge method or model tool."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from uuid import UUID, uuid4

from proto_mind.data_integrity import KNOWN_STORES
from proto_mind.native_private_backup import (
    NATIVE_FILES, NATIVE_ITEMS, PrivateBackup, atomic_file, digest, encoded, read_file,
    safe_directory, sync_directory,
)
from proto_mind.private_state_gate import GENERATION_FILE, generation, require_available


# Leave the containing directories and the cooperative lock files in place.
EXTRA = {
    "integration-bin", "private_backups", "claude-profile", "claude_sessions", "codex-profile",
    "codex-user-home", "codex-accounts", "codex-reset-attempts.json",
    "attachment_library", "ShowMeClips", "ShowMePackets", "automations.bin",
    "studio-v1", "studio-defaults.json",
}
PROTECTED = {"work_sessions", "learning_history", "project_memory", "project_learning",
             "session_spine_identity", "session_spine_store", "session_spine_intents"}
MEMORY_BACKUP = re.compile(r"(?:working|persistent)_memory\.[A-Za-z0-9._-]+\.json\Z")


def sign_out_claude(state: Path) -> None:
    """The macOS CLI may keep a credential in Keychain. Use its scoped sign-out only."""
    from proto_mind import native_claude

    if not native_claude.profile_directory(state).is_dir():
        return
    status = native_claude.status(state)
    if status.get("error") or not status.get("installed"):
        raise ValueError("Claude sign-in could not be verified. Check Claude in Settings before removing its profile.")
    if status.get("connected"):
        result = subprocess.run(
            [str(native_claude.executable()), "auth", "logout"], cwd=state,
            env=native_claude.environment(state), stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=45,
        )
        checked = native_claude.status(state)
        if result.returncode or checked.get("connected") or checked.get("error"):
            raise ValueError("Claude sign-out did not finish. Check Claude in Settings.")


def profile_path(raw: str) -> Path:
    # Foundation keeps /var/folders (and /tmp) in its spelling. Normalize just the
    # system alias, never resolve links introduced below it by the user or a CLI.
    path = Path(raw)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("Unexpected profile path.")
    if sys.platform == "darwin" and len(path.parts) > 1 and path.parts[1] in ("var", "tmp"):
        alias = Path("/") / path.parts[1]
        expected = Path("/private") / path.parts[1]
        if alias.resolve(strict=True) == expected:
            path = expected / path.relative_to(alias)
    safe_directory(path)
    return path


def managed(root: Path, state: Path, projects: tuple[Path, ...], *, display_state=None):
    def checked(path, *, regular=False):
        if not os.path.lexists(path):
            return
        safe_directory(path.parent)
        mode = path.lstat().st_mode
        if not stat.S_ISREG(mode) and (regular or not stat.S_ISDIR(mode)):
            raise ValueError("A managed file or folder was replaced by a link or an unexpected item.")
        if any(p.is_relative_to(path) for p in projects):
            raise ValueError("Move the project outside the app data folder before resetting.")
        if stat.S_ISDIR(mode) and (path / ".git").exists():
            raise ValueError("A managed folder is a Git checkout. Move it before resetting.")
        yield path

    for name in sorted(NATIVE_ITEMS | EXTRA):
        path = state / name
        if name in {"codex-accounts", "codex_account_threads"} and os.path.lexists(path):
            safe_directory(path)
            for profile in path.iterdir():
                try:
                    if str(UUID(profile.name)) != profile.name:
                        continue
                except ValueError:
                    continue
                safe_directory(profile)
                names = ("codex_threads.json",) if name == "codex_account_threads" else (
                    "codex-profile", "codex-user-home", "codex-reset-attempts.json")
                for item in names:
                    yield from checked(profile / item, regular=item.endswith(".json"))
        elif name in PROTECTED and os.path.lexists(path):
            safe_directory(path)
            for child in path.iterdir():
                if not child.name.endswith(".lock") and not child.name.startswith(".pm-removing-"):
                    yield from checked(child)
        else:
            if name == "studio-v1" and os.path.lexists(path):
                safe_directory(path)
            yield from checked(path, regular=name in NATIVE_FILES or name in {"automations.bin", "studio-defaults.json"})
    for store in KNOWN_STORES:
        yield from checked(root / store.relative_path, regular=True)
    backups = root / "proto_mind/data/backups"
    if os.path.lexists(backups):
        safe_directory(backups)
        for file in backups.iterdir():
            if MEMORY_BACKUP.fullmatch(file.name):
                yield from checked(file, regular=True)
    scope = hashlib.sha256(str(display_state or state).encode()).hexdigest()[:32]
    for service in ("telegram", "mobile"):
        # Device receipts and sharing are stored next to the profile, outside backups.
        target = state.parent / "ProtoMindConnections" / scope / service / "state.json"
        yield from checked(target, regular=True)


def reset(root: Path, state: Path, manifest: str, projects: tuple[Path, ...], *,
          sign_out=sign_out_claude, fault=lambda: None, display_state=None) -> None:
    if (not root.is_absolute() or not state.is_absolute() or root == state
            or state in (Path.home(), Path(state.anchor)) or root == Path(root.anchor)):
        raise ValueError("Unexpected profile location.")
    if display_state is not None and profile_path(str(display_state)) != state:
        raise ValueError("Profile namespace does not match the local data.")
    safe_directory(root)
    safe_directory(state)
    core = root / "proto_mind/data"
    safe_directory(core, create=True)
    require_available(core)
    require_available(state)
    if os.path.lexists(state / ".history-conversion"):
        raise ValueError("Finish history conversion first.")
    # The caller saves its window and passes the exact manifest fingerprint. Recheck under the
    # same MemoryStore.transaction, persistent history lock and sidecar locks as private restore.
    with PrivateBackup(root, state).locks(write=True):
        require_available(core)
        require_available(state)
        if digest(read_file(state / "conversations.json")) != manifest:
            raise ValueError("Chats changed since the preview. Review them again.")
        list(managed(root, state, projects, display_state=display_state))
        sign_out(state)
        paths = list(managed(root, state, projects, display_state=display_state))
        previous = {directory: generation(directory) for directory in (state, core)}
        stamp = encoded({"id": str(uuid4()), "direction": "reset"})
        moved, staging = [], {}
        try:
            for file in paths:
                # Same-filesystem moves only. Never touch project roots or replace locks.
                if file.parent not in staging:
                    staging[file.parent] = Path(tempfile.mkdtemp(prefix=".pm-removing-", dir=file.parent))
                temp = staging[file.parent] / file.name
                file.rename(temp)
                moved.append((temp, file))
            fault()
            for directory in previous:
                atomic_file(directory / GENERATION_FILE, stamp)
                if generation(directory) != stamp:
                    raise ValueError("Profile revision did not persist.")
            if list(managed(root, state, projects, display_state=display_state)):
                raise ValueError("Another process changed local storage during reset.")
        except BaseException:
            for temp, file in reversed(moved):
                if os.path.lexists(file):
                    raise ValueError("Cleanup interrupted. Staged data is still in the profile.")
                temp.rename(file)
            for directory, old in previous.items():
                if old is None:
                    (directory / GENERATION_FILE).unlink(missing_ok=True)
                else:
                    atomic_file(directory / GENERATION_FILE, old)
            for folder in staging.values():
                folder.rmdir()
            raise
        for folder in staging.values():
            shutil.rmtree(folder)
            sync_directory(folder.parent)


def main():
    # stdin belongs to the local maintenance controller, never a provider command line.
    request = json.loads(sys.stdin.buffer.read(8 * 1024 * 1024))
    state = profile_path(request["state"])
    if request["operation"] == "claude-logout":
        sign_out_claude(state)
    elif request["operation"] == "reset-local-v1" and request["confirmation"] == "RESET":
        projects = tuple(Path(p).resolve() for p in request["projects"])
        reset(profile_path(request["root"]), state, request["manifest"], projects, display_state=request["state"])
    else:
        raise ValueError("Unrecognized maintenance request.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(str(error)[:600], file=sys.stderr)
        sys.exit(1)
