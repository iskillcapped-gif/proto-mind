"""Local, read-only interpretation of a ChatGPT export.

Only visible text on the selected branch is indexed. No HTML, linked assets,
system prompts, tools, other people's group chats or account settings are read.
The local search index and the notes eligible for model recall are distinct.
"""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import stat
import sys
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

SCHEMA = 1
MAX_FILE = 256 * 1024 * 1024
MAX_ARCHIVE = 1024 * 1024 * 1024
MAX_INDEXED = 192 * 1024 * 1024
SOURCE = re.compile(r"conversations(?:[-_]\d{1,6})?\.json")
SECRET = re.compile(
    r"(?i)-----BEGIN [A-Z0-9 ]*PRIVATE|(?:sk-|gh[pousr]_|github_pat_|AIza|xox[baprs]-|eyJ)[a-z0-9_.-]{10,}"
    r"|[a-z0-9_+/=-]{40,}|[^\s@]{1,128}@[^\s@]{1,255}\.[^\s@]{1,64}|(?:\d[\s().-]*){9,}"
    r"|\b(?:password|passphrase|secret|bearer|api[ _-]?key|access[ _-]?token|pin[ _-]?code|"
    r"seed phrase|парол\w*|паспорт\w*|ключ\s+(?:доступа|api)|код\s+(?:доступа|входа|подтверждения)|"
    r"номер\s+(?:карт\w*|телефон\w*)|секретн\w*\s+ключ|одноразов\w*\s+код)\b"
    r"|(?:https?://\S+)[?@#]|(?:/Users/|C:\\Users\\|/home/)"
)
FORGET = re.compile(
    r"(?i)\b(?:не\s+(?:сохраняй|запоминай|записывай)|"
    r"don['’]?t remember|do not (?:save|remember)|не запам[’'ʼ]?ятовуй|не зберігай)\b"
)
HIDDEN = {
    "is_visually_hidden_from_conversation",
    "is_hidden",
    "hidden",
    "is_deleted",
    "is_do_not_remember",
    "is_redacted",
    "is_sensitive",
    "is_temporary",
}
EXCLUDED_CHAT = HIDDEN | {
    "is_archived",
    "is_read_only",
    "is_ephemeral",
    "gizmo_id",
    "project_id",
    "group_id",
    "is_group",
    "is_group_chat",
    "conversation_template_id",
    "shared_conversation_id",
    "is_shared_with_me",
    "team_id",
}


def fail():
    raise ValueError("Invalid ChatGPT export")


def read_source(path: Path, limit: int):
    """Do not follow links or trust filenames supplied by a manifest."""
    if not path.is_absolute() or path.is_symlink() or path.resolve(strict=True) != path:
        fail()
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
        fail()
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    with os.fdopen(fd, "rb") as f:
        if not os.path.samestat(info, os.fstat(f.fileno())):
            fail()
        raw = f.read(info.st_size + 1)
        if (
            len(raw) != info.st_size
            or info.st_mtime_ns != os.fstat(f.fileno()).st_mtime_ns
            or not os.path.samestat(info, path.lstat())
        ):
            fail()
    return raw


def sources(folder: Path) -> list[Path]:
    # Foundation returns /var and /tmp even after resolvingSymlinksInPath.
    # Accept only those system aliases and still reject symlinks deeper down.
    if sys.platform == "darwin" and folder.parts[:2] in (("/", "var"), ("/", "tmp")):
        canonical = Path("/private", *folder.parts[1:])
        if folder.resolve(strict=True) != canonical:
            fail()
        folder = canonical
    if folder.name == "conversations.json" and folder.is_file():
        folder = folder.parent
    if not folder.is_dir() or folder.is_symlink() or folder.resolve(strict=True) != folder:
        fail()
    manifest = folder / "export_manifest.json"
    if not manifest.exists():
        return [folder / "conversations.json"]
    meta = json.loads(read_source(manifest, 16 * 1024 * 1024))
    bundle = meta["logical_files"]["conversations.json"]
    names = bundle["files"]
    if (
        not isinstance(names, list)
        or not 1 <= len(names) <= 256
        or not all(isinstance(name, str) and SOURCE.fullmatch(name) for name in names)
        or len(set(names)) != len(names)
        or bundle.get("shard_count", len(names)) != len(names)
    ):
        fail()
    sizes = {}
    for entry in meta["export_files"]:
        name = entry["path"]
        if name not in names:
            continue
        if name in sizes or type(entry["size_bytes"]) is not int:
            fail()
        sizes[name] = entry["size_bytes"]
    if any((folder / name).lstat().st_size != sizes.get(name) for name in names):
        fail()
    return [folder / name for name in names]


def _branch(chat):
    graph, cursor = chat.get("mapping"), chat.get("current_node")
    if not isinstance(graph, dict) or not cursor or len(graph) > 250000:
        return None
    chain = []
    seen = set()
    while cursor is not None:
        if not isinstance(cursor, str) or cursor in seen or cursor not in graph:
            return None
        seen.add(cursor)
        node = graph[cursor]
        if not isinstance(node, dict) or node.get("id", cursor) != cursor:
            return None
        if node.get("message") is not None:
            chain.append((cursor, node["message"]))
        cursor = node.get("parent")
    return reversed(chain)


def visible(message):
    if not isinstance(message, dict):
        return None
    author = message.get("author")
    role = author.get("role") if isinstance(author, dict) else None
    if (
        role not in ("user", "assistant")
        or message.get("recipient") not in (None, "all")
        or message.get("channel") not in (None, "final")
        or message.get("status") not in (None, "finished_successfully")
        or message.get("end_turn") is False
    ):
        return None
    meta, body = message.get("metadata") or {}, message.get("content")
    if (
        not isinstance(meta, dict)
        or any(meta.get(k) or message.get(k) for k in HIDDEN)
        or not isinstance(body, dict)
        or body.get("content_type") not in ("text", "multimodal_text")
        or not isinstance(body.get("parts"), list)
    ):
        return None
    text = "\n".join(s for s in body["parts"] if type(s) is str).strip()
    if not text or "\x00" in text:
        return None
    return role, text


def _day(value):
    if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value < 4102444800:
        return None
    return datetime.fromtimestamp(value, timezone.utc).date().isoformat()


def _headline(value):
    if type(value) is not str or SECRET.search(value) or FORGET.search(value):
        return ""
    return " ".join(value.split())[:120]


def clean_text(raw):
    # Keep a searchable local copy of ordinary prose only. Drop credential-like
    # messages in full, including their nearby labels. No code or markup is run.
    text = unicodedata.normalize("NFKC", raw)
    text = "".join(c for c in text if c in "\n\t" or unicodedata.category(c) not in ("Cf", "Cc", "Cs"))
    if not text or len(text) > 24000 or FORGET.search(text) or SECRET.search(text):
        return ""
    text = re.sub(r"\x60\x60\x60.*?(?:\x60\x60\x60|\Z)", " ", text, flags=re.S)
    return " ".join(text.split())


def build(db: sqlite3.Connection, folder: Path):
    """Build in a new private database. The caller publishes only on success."""
    db.executescript("""
        CREATE TABLE meta(name TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE chats(id TEXT PRIMARY KEY, title TEXT NOT NULL, day TEXT NOT NULL);
        CREATE TABLE lines(id INTEGER PRIMARY KEY, chat TEXT NOT NULL REFERENCES chats(id),
                           origin TEXT UNIQUE NOT NULL, day TEXT NOT NULL,
                           role TEXT NOT NULL CHECK(role IN ('user','assistant')), body TEXT NOT NULL);
        CREATE INDEX by_chat ON lines(chat,id);
        CREATE VIRTUAL TABLE lookup USING fts5(body, content='lines', content_rowid='id');
        CREATE TABLE notes(id TEXT PRIMARY KEY, category TEXT NOT NULL, content TEXT NOT NULL,
                           topics TEXT NOT NULL, refs TEXT NOT NULL);
    """)
    sha = sha256()
    totals = Counter()
    total_size = total_indexed = 0
    seen = set()
    for path in sources(folder):
        raw = read_source(path, min(MAX_ARCHIVE - total_size, MAX_FILE))
        total_size += len(raw)
        sha.update(sha256(raw).digest())
        records = json.loads(raw)
        del raw
        if not isinstance(records, list):
            fail()
        for row in records:
            totals["input_chats"] += 1
            if not isinstance(row, dict):
                fail()
            if (
                any(row.get(flag) for flag in EXCLUDED_CHAT)
                or row.get("conversation_type") in ("group", "group_chat", "shared", "temporary")
                or len(row.get("participants") or []) > 1
                or row.get("memory_scope") not in (None, "global_enabled")
            ):
                totals["excluded_chats"] += 1
                continue
            branch = _branch(row)
            key = row.get("conversation_id") or row.get("id")
            if not branch or not isinstance(key, str) or not 1 <= len(key) <= 128:
                totals["invalid_chats"] += 1
                continue
            ident = sha256(key.encode()).hexdigest()[:24]
            if ident in seen:
                totals["duplicates"] += 1
                continue
            seen.add(ident)
            first = True
            for mid, message in branch:
                item = visible(message)
                if item is None:
                    totals["non_text_or_hidden"] += 1
                    continue
                role, plain = item
                text = clean_text(plain)
                day = _day(message.get("create_time")) or _day(row.get("create_time"))
                if not day or not text:
                    totals["filtered"] += 1
                    continue
                if first:
                    db.execute(
                        "INSERT INTO chats VALUES (?,?,?)", (ident, _headline(row.get("title")), day)
                    )
                    first = False
                    totals["chats"] += 1
                origin = sha256((key + "\0" + mid).encode()).hexdigest()
                db.execute(
                    "INSERT INTO lines(chat,origin,day,role,body) VALUES (?,?,?,?,?)",
                    (ident, origin, day, role, text),
                )
                totals[role] += 1
                total_indexed += len(text.encode())
                if total_indexed > MAX_INDEXED or totals["user"] + totals["assistant"] > 1_000_000:
                    fail()
        del records
    if not totals["user"]:
        fail()
    db.execute("INSERT INTO lookup(lookup) VALUES('rebuild')")
    info = dict(totals)
    info.update(schema=SCHEMA, source=sha.hexdigest())
    info["first"], info["last"] = db.execute("SELECT min(day),max(day) FROM lines").fetchone()
    db.execute("INSERT INTO meta VALUES('export',?)", (json.dumps(info),))
    return info
