"""Optional SQLCipher workspace. All other profile files have separate lifetimes."""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import sqlite3
import stat
from contextlib import closing
from pathlib import Path

HEADER = b"SQLite format 3\0"
KEY = "history.sqlcipher.v1"
DB = "workspace.sqlite3"
STAGE = ".pm-converting.sqlite3"
MARK = ".pm-history-conversion-v1"


def _plain_file(path):
    if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
        raise ValueError("Unexpected link in the workspace.")
    if path.exists():
        st = path.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise ValueError("Expected a private workspace file.")


def encrypted(path):
    path = Path(path)
    _plain_file(path)
    if not path.exists() or path.stat().st_size == 0:
        return False
    with path.open("rb") as stream:
        return stream.read(16) != HEADER


def _driver():
    from sqlcipher3 import dbapi2
    return dbapi2


def _vault(root):
    from windows.credentials import Credentials
    return Credentials(root / "credentials")


def _read_key(root):
    key = _vault(root).read(KEY)
    if not re.fullmatch(r"[a-f0-9]{64}", key):
        raise ValueError("Missing workspace key. Open this profile under its original Windows user.")
    return key


def _connect(path, key, *, readonly=False, convert=False):
    driver = _driver() if key or convert else sqlite3
    if readonly:
        db = driver.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=3)
    else:
        db = driver.connect(str(path), timeout=3)
    try:
        db.row_factory = driver.Row
        if key:
            if not re.fullmatch("[a-f0-9]{64}", key):
                raise ValueError("Invalid key")
            db.execute(f"""PRAGMA key="x'{key}'" """)
        if (key or convert) and not db.execute("PRAGMA cipher_version").fetchone():
            raise RuntimeError("SQLCipher unavailable.")
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("SELECT count(*) FROM sqlite_master").fetchone()
        return db
    except Exception:
        db.close()
        raise


def open_db(path, *, readonly=False):
    path = Path(path)
    key = _read_key(path.parent) if encrypted(path) else ""
    if not key and not readonly and _vault(path.parent).has(KEY):
        raise ValueError("Protected workspace missing. Restore the original database before starting.")
    return _connect(path, key, readonly=readonly)


def _inventory(db):
    if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
        raise ValueError("History integrity check failed.")
    # Compare every value, including BLOB attachments, without loading an archive into RAM.
    result = {"version": db.execute("PRAGMA user_version").fetchone()[0]}
    for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
        if not re.fullmatch(r"[a-z_]+", name):
            raise ValueError("Unrecognised history table.")
        digest = hashlib.sha256()
        for row in db.execute(f'SELECT * FROM "{name}" ORDER BY rowid'):
            for value in row:
                data = value if isinstance(value, bytes) else repr(value).encode("utf8")
                digest.update(type(value).__name__.encode() + len(data).to_bytes(8, "big"))
                digest.update(data)
        result[name] = digest.digest()
    return result


def discard_stage(root):
    # A crash while decrypting may have left an incomplete cleartext export.
    # A file with the staging name alone never establishes ownership.
    marker = root / MARK
    _plain_file(marker)
    if not marker.exists():
        return
    if marker.stat().st_size > 16 or marker.read_bytes() not in (b"PM-encrypt", b"PM-decrypt"):
        raise ValueError("Unrecognized conversion marker.")
    if (root / DB).is_file() and not encrypted(root / DB) and (root / DB).stat().st_size:
        _vault(root).delete(KEY)
    for suffix in ("-shm", "-wal", "-journal", ""):
        file = root / (STAGE + suffix)
        _plain_file(file)
        file.unlink(missing_ok=True)
    marker.unlink()


def convert_database(root, enable):
    """Only while holding the desktop profile lock with all readers closed."""
    path, scratch = root / DB, root / STAGE
    if not path.is_file() or enable == encrypted(path):
        raise ValueError("History changed. Reopen the data center.")
    for suffix in ("-wal", "-shm", "-journal"):
        _plain_file(root / (DB + suffix))
    discard_stage(root)
    vault = _vault(root)
    old_key = "" if enable else _read_key(root)
    if enable and vault.has(KEY):
        raise ValueError("The workspace already has an encryption key.")
    if any(os.path.lexists(root / (STAGE + suffix)) for suffix in ("", "-shm", "-wal", "-journal")):
        raise ValueError("Conversion location is already in use.")
    with (root / MARK).open("xb") as marker:
        marker.write(b"PM-encrypt" if enable else b"PM-decrypt")
        marker.flush()
        os.fsync(marker.fileno())
    try:
        if enable:
            vault.put(KEY, secrets.token_hex(32))
        new_key = _read_key(root) if enable else ""
        with closing(_connect(path, old_key, convert=True)) as db:
            if db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
                raise ValueError("History is in use.")
            if db.execute("PRAGMA journal_mode=DELETE").fetchone()[0].lower() != "delete":
                raise ValueError("History is in use.")
            db.execute("PRAGMA synchronous=FULL")
            before = _inventory(db)
            stamp = path.stat()
            key = f""" "x'{new_key}'" """ if enable else "''"
            db.execute(f"ATTACH DATABASE ? AS next KEY {key}", (str(scratch),))
            db.execute("PRAGMA next.synchronous=FULL")
            db.execute("SELECT sqlcipher_export('next')").fetchall()
            db.execute(f"PRAGMA next.user_version={int(before['version'])}")
            db.execute("DETACH DATABASE next")
        if encrypted(scratch) != enable:
            raise ValueError("History conversion failed verification.")
        with closing(_connect(scratch, new_key, readonly=True)) as verify:
            if _inventory(verify) != before:
                raise ValueError("Converted workspace did not match the original.")
        if any((root / (DB + suffix)).exists() for suffix in ("-wal", "-shm", "-journal")):
            raise ValueError("Other readers still have this workspace open.")
        latest = path.stat()
        if (stamp.st_ino, stamp.st_mtime_ns, stamp.st_size) != (latest.st_ino, latest.st_mtime_ns, latest.st_size):
            raise ValueError("Workspace changed during conversion.")
        os.replace(scratch, path)
    finally:
        discard_stage(root)
