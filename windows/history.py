"""Text-only transfer using ChatStore's v6 format. Never copy provider sessions or executable actions."""

from __future__ import annotations

import hashlib
import shutil
import sqlite3
import stat
import tempfile
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4, uuid5

from proto_mind.native_chat_history import (
    FILE_LIMIT,
    _decode,
    _uuid,
    manifest_entries,
    verified_conversation,
)
from windows.storage import Model, encode

EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)
BUDGET = 512 * 1024 * 1024


def read_file(path, limit=FILE_LIMIT):
    if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
        raise ValueError("History cannot contain links or junctions.")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size < limit:
        raise ValueError("Invalid conversation file or size.")
    with path.open("rb") as src:
        data = src.read(info.st_size + 1)
    if len(data) != info.st_size:
        raise ValueError("History changed during import.")
    return data


def when(seconds):
    if type(seconds) not in (int, float):
        raise ValueError("Invalid date.")
    try:
        return (EPOCH + timedelta(seconds=seconds)).isoformat(timespec="microseconds")
    except OverflowError:
        raise ValueError("Date outside the supported range.") from None


def seconds(iso):
    return (datetime.fromisoformat(iso) - EPOCH).total_seconds()


def plain(value):
    if not isinstance(value, str) or "\0" in value:
        raise ValueError("Invalid conversation text.")
    value.encode("utf-8")
    return value


@dataclass(frozen=True)
class Transcript:
    digest: str
    title: str
    updated: str
    draft: str
    archived: bool
    lines: tuple


def transcript(data, digest):
    lines = []
    seen = set()
    for row in data["messages"]:
        mid = _uuid(row["id"])
        if mid in seen:
            raise ValueError("Duplicate message.")
        seen.add(mid)
        role = row["role"]
        if role not in ("user", "assistant") or row.get("operatorInput") or row.get("isError"):
            role = "notice"
        lines.append((role, plain(row["text"]), when(row["createdAt"])))
        for update in row.get("taskUpdates") or []:
            delivered = update["state"] == "accepted" and role == "user"
            lines.append(
                ("user" if delivered else "notice", plain(update["text"]), when(update["createdAt"]))
            )
    return Transcript(
        digest,
        plain(data["title"]),
        when(data["updatedAt"]),
        plain(data.get("draft", "")),
        data.get("archived") is True,
        tuple(lines),
    )


def read_archive(folder):
    folder = Path(folder)
    objects = folder / "chat_objects"
    if any(p.is_symlink() or getattr(p, "is_junction", lambda: False)() for p in (folder, objects)):
        raise ValueError("Choose the original history folder.")
    raw = read_file(folder / "conversations.json")
    entries = manifest_entries(_decode(raw))
    if sum(e["bytes"] for e in entries.values()) > BUDGET:
        raise ValueError("History exceeds the 512 MiB transfer limit.")
    result = []
    for uid, entry in entries.items():
        digest = entry["sha256"]
        blob = read_file(objects / (digest + ".json"), entry["bytes"] + 1)
        conv = verified_conversation(uid, entry, blob)
        record = transcript(conv, digest)
        if record.lines or record.draft.strip():
            result.append(record)
    if raw != read_file(folder / "conversations.json"):
        raise ValueError("History changed during import.")
    return tuple(result)


def merge(store, transcripts):
    """Append only. Treat even a reused Mac conversation UUID as untrusted."""
    model = encode(asdict(Model()))
    restored = []
    with store.db as db:
        for chat in transcripts:
            key = str(uuid4())
            if not db.execute(
                "INSERT OR IGNORE INTO prefs VALUES(?,?)", ("history.imported." + chat.digest, encode(key))
            ).rowcount:
                continue
            db.execute(
                "INSERT INTO chats(id,title,model,archived,draft,updated) VALUES(?,?,?,?,?,?)",
                (key, chat.title, model, chat.archived, chat.draft, chat.updated),
            )
            restored.append(key)
            # Imported turns have no local run, approval, receipt or action to resume.
            group = []

            def put(status, group=group, key=key):
                if not group:
                    return
                turn = str(uuid4())
                db.execute(
                    "INSERT INTO turns VALUES(?,?,?,?,?,?,0,?)",
                    (turn, key, status, group[0][2], group[-1][2], model, encode(dict(imported=True))),
                )
                db.executemany(
                    "INSERT INTO messages(chat,turn,role,text,time) VALUES(?,?,?,?,?)",
                    [(key, turn, *line) for line in group],
                )
                group.clear()

            for line in chat.lines:
                group.append(line)
                if line[0] == "assistant":
                    put("complete")
                if line[0] == "notice":
                    put("unknown")
            put("unknown")
        if restored:
            count = db.execute(
                "SELECT count(*) FROM chats WHERE id IN (SELECT value FROM json_each(?))", (encode(restored),)
            ).fetchone()[0]
            if count != len(restored):
                raise ValueError("Unable to verify the imported chats.")
    return restored


def export_chat(db, row):
    lines = []
    for item in db.execute(
        """SELECT m.*,t.status FROM messages m JOIN turns t ON t.id=m.turn
                        WHERE m.chat=? ORDER BY seq""",
        (row["id"],),
    ):
        role = item["role"]
        error = role == "notice" or bool(item["pending"]) or item["status"] != "complete"
        lines.append(
            dict(
                id=str(uuid5(UUID(row["id"]), str(item["seq"]))).upper(),
                role=role if role != "notice" else "assistant",
                text=item["text"],
                raw="",
                evidence=None,
                notices=[],
                createdAt=seconds(item["time"]),
                isError=error,
                operatorInput=error,
            )
        )
    updated = seconds(row["updated"])
    return dict(
        id=row["id"].upper(),
        title=row["title"] or "Новый диалог",
        draft=row["draft"],
        archived=bool(row["archived"]),
        createdAt=lines[0]["createdAt"] if lines else updated,
        updatedAt=updated,
        messages=lines,
        provider="codex",
        model="",
        autoSkillsEnabled=False,
        autoProjectRecallEnabled=False,
        memorySuggestionsEnabled=False,
    )


def export_archive(profile, dest):
    """Read a consistent SQLite snapshot in the worker. Verify before publishing."""
    dest = Path(dest)
    if dest.exists() or dest.is_symlink() or dest.resolve().is_relative_to(profile.root.resolve()):
        raise ValueError("Select a new destination outside the profile.")
    stage = Path(tempfile.mkdtemp(dir=dest.parent, prefix=".pm-text-"))
    try:
        objects = stage / "chat_objects"
        objects.mkdir()
        entries = []
        total = 0
        uri = (profile.root / "workspace.sqlite3").resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            if db.execute("SELECT 1 FROM turns WHERE status='running'").fetchone():
                raise ValueError("Please wait until all tasks have stopped.")
            for r in db.execute("""SELECT id,title,draft,updated,archived FROM chats
                      WHERE EXISTS (SELECT 1 FROM messages m WHERE m.chat=chats.id)
                         OR length(trim(draft))>0 ORDER BY updated DESC"""):
                item = export_chat(db, r)
                data = encode(item).encode()
                total += len(data)
                if not len(data) < FILE_LIMIT or total > BUDGET or len(entries) >= 10000:
                    raise ValueError("This export exceeds the transfer size limit.")
                digest = hashlib.sha256(data).hexdigest()
                (objects / (digest + ".json")).write_bytes(data)
                entries.append(dict(id=item["id"], sha256=digest, bytes=len(data), runIDs=[]))
        if not entries:
            raise ValueError("There are no conversations to export.")
        manifest = dict(version=6, selectedID=entries[0]["id"], conversations=entries)
        (stage / "conversations.json").write_bytes(encode(manifest).encode())
        checked = read_archive(stage)
        if [r.digest for r in checked] != [e["sha256"] for e in entries]:
            raise ValueError("History verification failed.")
        if dest.exists():
            raise FileExistsError(dest)
        stage.rename(dest)
        return len(entries)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
