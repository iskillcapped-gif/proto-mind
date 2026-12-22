"""Local maintenance only. No provider or network requests.

Run destructive plans after the window and its writers close, with the same
per-profile lock still held. Workspaces supplied to --profile need not be empty:
only the named PM stores, never the profile root, may be removed.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import tempfile
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import UUID

from windows.history_cipher import DB, convert_database
from windows.storage import Model, encode

DATABASE_FILES = (DB, DB + "-wal", DB + "-shm", DB + "-journal")


def account_key(key):
    try:
        return str(UUID(key)) == key
    except (AttributeError, ValueError, TypeError):
        return False


def disk_accounts(root):
    keys = set()
    for rel in ("state/codex-accounts", "state/codex_account_threads"):
        folder = _checked(root, rel, ())
        if folder.is_dir():
            keys.update(p.name for p in folder.iterdir() if account_key(p.name) and not linked(p) and p.is_dir())
    return sorted(key for key in keys if any(os.path.lexists(_checked(root, path, ()))
                                              for path in account_paths("codex", key)))


def reset_paths(root, projects):
    """A custom --profile may contain user work. Never sweep the whole state or core."""
    from proto_mind.data_integrity import KNOWN_STORES
    from windows.language_packs import PACKS

    result = list(DATABASE_FILES) + ["web"]
    for name, directory in (("studio-v1", True), ("studio-defaults.json", False)):
        relative = "state/" + name
        managed = _checked(root, relative, projects)
        if managed.exists() and not (managed.is_dir() if directory else managed.is_file()):
            raise ValueError("Unexpected Studio storage type. No files were removed.")
        result.append(relative)
    result.extend("core/" + spec.relative_path for spec in KNOWN_STORES)
    result.extend("Speech/" + pack.name for pack in PACKS.values())
    result.extend(account_paths("claude", ""))
    for account in [""] + disk_accounts(root):
        result.extend(account_paths("codex", account))
    for name in (
        "private_backups", "ShowMePackets", "ShowMeClips", "project_memory", "project_learning",
        "session_spine_identity", "session_spine_store", "session_spine_intents", "learning_history",
        "integrations.json", "integration-bin", "preferences.json", "attachment_library",
    ):
        result.append("state/" + name)
    for rel, pattern in (
        ("credentials", r"[0-9a-f]{64}\.dpapi"),
        ("Replays", r"[0-9a-f-]{36}\.mkv"),
        ("clipboard", r"[0-9a-f-]{36}\.(?:png|jpg|jpeg|webp|pdf)"),
        ("state/work_sessions", r"[0-9a-f-]{36}\.json"),
        ("core/proto_mind/data/backups", r"(?:working|persistent)_memory\.[a-zA-Z0-9._-]+\.json"),
    ):
        folder = _checked(root, rel, projects)
        if folder.is_dir():
            result.extend(rel + "/" + item.name for item in folder.iterdir()
                          if re.fullmatch(pattern, item.name) and item.is_file())
    return result


def linked(path):
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def byte_count(path):
    if linked(path):
        return 0
    try:
        info = path.lstat()
        if stat.S_ISREG(info.st_mode):
            return info.st_size
        if stat.S_ISDIR(info.st_mode):
            return sum(byte_count(child) for child in path.iterdir())
    except FileNotFoundError:
        pass
    return 0


def studio_size(profile):
    return sum(byte_count(profile.state / name) for name in ("studio-v1", "studio-defaults.json"))


def sizes(profile):
    root = profile.root
    result = dict(database=sum(byte_count(root / p) for p in DATABASE_FILES),
                  logs=byte_count(profile.state / "work_sessions"),
                  backups=byte_count(profile.state / "private_backups"),
                  web=byte_count(root / "web"),
                  recordings=byte_count(root / "Replays"),
                  memory=byte_count(profile.core / "proto_mind/data"),
                  speech=byte_count(root / "Speech"))
    result["studio"] = studio_size(profile)
    result["accounts"] = max(0, byte_count(profile.state) - result["logs"] - result["backups"] - result["studio"]) + byte_count(profile.secrets)
    result["total"] = sum(result.values()) + byte_count(root / "clipboard")
    result["disk_accounts"] = disk_accounts(root)
    return result


def account_paths(provider, account):
    if provider == "claude" and not account:
        return ("state/claude-profile", "state/claude_sessions")
    if provider != "codex":
        raise ValueError("Choose a subscription account.")
    if not account:
        return ("state/codex-profile", "state/codex-user-home", "state/codex_threads.json",
                "state/codex-reset-attempts.json")
    if str(UUID(account)) != account:
        raise ValueError("Invalid account.")
    # A task may have saved user work in the sibling codex-empty-workspace.
    return (f"state/codex-accounts/{account}/codex-profile",
            f"state/codex-accounts/{account}/codex-user-home",
            f"state/codex-accounts/{account}/codex-reset-attempts.json",
            f"state/codex_account_threads/{account}/codex_threads.json")


@dataclass(frozen=True)
class Plan:
    kind: str
    provider: str = ""
    account: str = ""
    delete_chats: bool = False
    chats: tuple = ()
    name: str = ""
    messages: int = 0
    folders: tuple = ()
    records: tuple = ()
    listed: int = 0
    revision: bytes = b""
    studio_bytes: int = 0


def _folders(store):
    return tuple(sorted(row["path"] for row in store.projects()))


def preview(store, kind, provider="", account="", delete_chats=False):
    if kind not in {"profile", "reset", "encrypt", "decrypt", "web", "copies", "logs", "backups"}:
        raise ValueError("Unknown maintenance action.")
    ids, label, messages = (), "", 0
    if kind == "profile":
        account_paths(provider, account)
        if account:
            label = store.get("accounts", {}).get(account)
            if not label and (account in store.get("hidden_accounts", []) or account in disk_accounts(store.profile.root)):
                label = "ChatGPT · " + account[:8]
            if not label:
                raise ValueError("The selected account is no longer available.")
        ids = tuple(sorted(row["id"] for row in store.db.execute("SELECT id, model FROM chats")
                           if matches(row["model"], provider, account)))
    elif kind == "reset":
        ids = tuple(sorted(r[0] for r in store.db.execute("SELECT id FROM chats")))
    listed = 0
    revision = b""
    if ids:
        owners = set(ids)
        counts = dict(store.db.execute("SELECT chat, count(*) FROM messages GROUP BY chat"))
        messages = sum(counts.get(k, 0) for k in owners)
        pending = {row[0][6:]: row[1] for row in store.db.execute(
            "SELECT key,value FROM prefs WHERE key LIKE 'queue.%' AND value <> '[]'")}
        stamp = hashlib.sha256()
        # Keep empty pane IDs for detachment, but count only actual conversations.
        for row in store.db.execute("""
            SELECT c.id, c.title, c.draft, c.attachments, c.full, c.model, c.archived,
                   EXISTS(SELECT 1 FROM named_chats n WHERE n.chat=c.id)
            FROM chats c ORDER BY c.id
        """):
            key = row[0]
            if key not in owners:
                continue
            if counts.get(key) or row[7] or row[2].strip() or row[3] != "[]" or key in pending:
                listed += 1
            stamp.update(encode([*row, counts.get(key, 0), pending.get(key)]).encode("utf-8"))
        revision = stamp.digest()
    records = ()
    if kind == "logs":
        records = tuple(sorted(key for key, in store.db.execute("SELECT id FROM turns WHERE status='complete'")
                               if str(UUID(key)) == key and (store.profile.state / "work_sessions" / (key + ".json")).is_file()))
    elif kind == "copies":
        records = tuple(store.db.execute("SELECT digest FROM file_copies ORDER BY digest").fetchall())
        records = tuple(row[0] for row in records)
    return Plan(kind, provider, account, delete_chats, ids, label, messages, _folders(store), records, listed, revision,
                studio_size(store.profile) if kind == "reset" else 0)


def matches(raw, provider, account):
    import json
    model = Model(**json.loads(raw)) if isinstance(raw, str) else Model(**raw)
    return (model.provider, model.account) == (provider, account)


def _checked(root, rel, projects):
    path = root
    if linked(root) or root.parent == root or root.resolve() == Path.home().resolve():
        raise ValueError("Unsafe profile location.")
    for component in Path(rel).parts:
        if component in (".", "..") or Path(component).anchor:
            raise ValueError("Invalid profile location.")
        path = path / component
        if linked(path):
            raise ValueError("A managed folder is a link. No files were removed.")
    if path.is_dir() and (path / ".git").exists():
        raise ValueError("A project was found inside the managed folder. Move it before resetting.")
    if any(Path(project).resolve().is_relative_to(path.resolve()) for project in projects):
        raise ValueError("Move the project outside the app data folder first.")
    return path


def _remove(path):
    if linked(path):
        raise ValueError("Unexpected link.")
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink()


def after_web_close(operation):
    """Allow pending Windows handles and Chromium's final storage flush to finish."""
    for attempt in range(21):
        try:
            return operation()
        except OSError as exc:
            # A late LevelDB write can briefly make a just-emptied folder
            # nonempty (ERROR_DIR_NOT_EMPTY is OSError, not PermissionError).
            if getattr(exc, "winerror", None) not in (5, 32, 33, 145) or attempt == 20:
                raise
            time.sleep(.1)


def cleanup_temporary_profile(directory):
    """Remove a disposable guest/test profile and verify removal across Python versions."""
    if not isinstance(directory, tempfile.TemporaryDirectory):
        raise TypeError("Expected a temporary profile")
    root = Path(directory.name)
    # Some Python versions detach the finalizer on the first cleanup call.
    # Retries must actually traverse the remaining temporary files again.
    after_web_close(lambda: shutil.rmtree(root) if os.path.lexists(root) else None)
    directory.cleanup()
    if os.path.lexists(root):
        raise OSError("Temporary browser profile still in use.")


@contextmanager
def staged(root, names, projects):
    # Roll back renamed paths if another application holds a file open or SQLite rejects the commit.
    paths = [_checked(root, name, projects) for name in names]
    work = Path(tempfile.mkdtemp(prefix=".pm-removing-", dir=root))
    moved = []
    try:
        for path, name in zip(paths, names):
            if not path.exists():
                continue
            dest = work / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            if name == "web":
                after_web_close(lambda src=path, target=dest: src.rename(target))
            else:
                path.rename(dest)
            moved.append((dest, path))
        yield
    except BaseException:
        for dest, path in reversed(moved):
            if os.path.lexists(path):
                raise RuntimeError("Cleanup interrupted. Check " + str(work))
            dest.rename(path)
        shutil.rmtree(work)
        raise
    try:
        if "web" in names:
            after_web_close(lambda: _remove(work))
        else:
            _remove(work)
    except Exception as exc:
        raise RuntimeError("Cleanup incomplete. Check " + str(work)) from exc


def _set(db, key, value):
    db.execute("INSERT OR REPLACE INTO prefs VALUES (?,?)", (key, encode(value)))


def _forget_profile(store, plan):
    db = store.db
    if plan.account:
        accounts = store.get("accounts", {})
        accounts.pop(plan.account, None)
        _set(db, "accounts", accounts)
        _set(db, "hidden_accounts", [x for x in store.get("hidden_accounts", []) if x != plan.account])
    if matches(store.get("default_model", {}), plan.provider, plan.account):
        _set(db, "default_model", asdict(Model("mock")))
    store._unshare(set(plan.chats))
    for chat in plan.chats:
        db.executemany("DELETE FROM prefs WHERE key=?", [(s + chat,) for s in ("queue.", "goal.", "branch.", "plan.", "continue.", "repair.", "questions.", "reply_draft.", "replay.")])
        if plan.delete_chats:
            db.execute("DELETE FROM prefs WHERE key LIKE 'history.imported.%' AND value=?", (encode(chat),))
            db.execute("DELETE FROM messages WHERE chat=?", (chat,))
            db.execute("DELETE FROM turns WHERE chat=?", (chat,))
            db.execute("DELETE FROM chats WHERE id=?", (chat,))
        else:
            # Never let an account deletion silently forward a transcript to the primary login.
            _set(db, "detached." + chat, True)
            db.execute("UPDATE chats SET full=0,model=? WHERE id=?", (encode(asdict(Model("mock"))), chat))
    if plan.delete_chats:
        db.execute("DELETE FROM file_copies WHERE NOT EXISTS (SELECT 1 FROM sent_files WHERE retained=1 AND digest=file_copies.digest)")
        _set(db, "window_chats", [k for k in store.get("window_chats", []) if k not in plan.chats])


def apply(store, plan):
    """Called on exit under the exclusive desktop lock. May close the database."""
    db, root = store.db, store.profile.root
    if db.in_transaction or db.execute("SELECT 1 FROM turns WHERE status='running'").fetchone():
        raise ValueError("Wait for all tasks to finish.")
    if preview(store, plan.kind, plan.provider, plan.account, plan.delete_chats) != plan:
        raise ValueError("The affected data changed. Please review again.")
    if plan.kind in ("encrypt", "decrypt"):
        store.close()
        convert_database(root, plan.kind == "encrypt")
        return
    if plan.kind == "reset":
        store.close()
        with staged(root, reset_paths(root, plan.folders), plan.folders):
            pass
        return
    if plan.kind in ("logs", "backups"):
        names = ("state/private_backups",) if plan.kind == "backups" else tuple(
            f"state/work_sessions/{key}.json" for key in plan.records)
        with staged(root, names, plan.folders):
            pass
        return
    if plan.kind == "web":
        with staged(root, ("web",), plan.folders), db:
            db.execute("DELETE FROM prefs WHERE key='addresses' OR key LIKE 'addresses.%'")
        return
    db.execute("PRAGMA secure_delete=ON")
    if plan.kind == "copies":
        with db:
            db.execute("UPDATE sent_files SET retained=0")
            db.execute("DELETE FROM file_copies")
    else:
        names = list(account_paths(plan.provider, plan.account))
        if plan.delete_chats:
            owners = set(plan.chats)
            for key, chat in db.execute("SELECT id,chat FROM turns"):
                if chat in owners and str(UUID(key)) == key:
                    names.append(f"state/work_sessions/{key}.json")
        with staged(root, names, plan.folders), db:
            _forget_profile(store, plan)
        if plan.account:
            for folder in ("codex-accounts", "codex_account_threads"):
                try:
                    (store.profile.state / folder / plan.account).rmdir()
                except OSError:
                    pass  # A nonempty workspace or a retained lock must stay.
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
