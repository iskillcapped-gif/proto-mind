"""Local attachment index. Metadata belongs to the sending message, not the open window."""

import json
import re
import sqlite3
from hashlib import sha256
from pathlib import Path, PurePosixPath

from proto_mind.native_images import MAX_IMAGE_BYTES, ImageReader
from proto_mind.native_pdf import MAX_PDF_BYTES
from proto_mind.native_workspace import MAX_FILE_BYTES, TEXT_EXTENSIONS, TEXT_NAMES
from windows.language import t

LIMITS = {"images": MAX_IMAGE_BYTES, "pdfs": MAX_PDF_BYTES, "files": MAX_FILE_BYTES}
MAX_STORAGE = 256 * 1024**2


def record(db, seq, items):
    for item in items:
        kind = item.get("kind") if isinstance(item, dict) else None
        if kind not in LIMITS:
            continue
        spec = item["spec"]
        digest = spec.get("sha256", "")
        if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
            continue
        path = spec["path"]
        name = Path(path).name
        pages = [int(p["number"]) for p in spec["pages"]] if kind == "pdfs" else []
        db.execute(
            """INSERT INTO sent_files(message,kind,name,path,digest,pages)
                      VALUES(?,?,?,?,?,?)""",
            (seq, kind, name, path, digest, json.dumps(pages)),
        )


def entries(store, *, seq=None, turn=None, project=None):
    args = []
    where = []
    for key, value in (("f.message", seq), ("m.turn", turn), ("coalesce(c.project,'')", project)):
        if value is not None:
            where.append(key + "=?")
            args.append(value)
    query = """SELECT f.*, m.chat,m.turn,m.time,m.pending,c.title,c.project,p.path AS workspace,p.title AS folder
       FROM sent_files f JOIN messages m ON m.seq=f.message JOIN chats c ON m.chat=c.id
       LEFT JOIN projects p ON c.project=p.id"""
    if where:
        query += " WHERE " + " AND ".join(where)
    return [dict(r) for r in store.db.execute(query + " ORDER BY f.message DESC, f.id", args)]


def source(row):
    path = Path(row["path"])
    if row["kind"] == "files":
        relative = PurePosixPath(row["path"])
        if (
            not row["workspace"]
            or path.drive
            or path.root
            or "\\" in row["path"]
            or ":" in row["path"]
            or ".." in relative.parts
        ):
            raise ValueError("Invalid project attachment.")
        if path.suffix.lower() not in TEXT_EXTENSIONS and path.name.lower() not in TEXT_NAMES:
            raise ValueError("Unsupported file.")
        path = Path(row["workspace"]) / path
    elif (
        row["kind"] == "pdfs"
        and path.suffix.lower() != ".pdf"
        or row["kind"] == "images"
        and path.suffix.lower() not in {".jpg", ".jpeg", ".png"}
    ):
        raise ValueError("Invalid attachment type.")
    if not path.is_absolute() or ".." in path.parts or path.name != row["name"]:
        raise ValueError("Invalid path.")
    return path


def read_source(profile, row):
    path = source(row)
    allowed = profile.root / "clipboard"
    if path.is_relative_to(profile.root) and path.parent != allowed:
        raise ValueError("Private profile.")
    reader = ImageReader(protected_roots=(profile.core, profile.secrets, profile.state))
    return reader.read_bytes(
        str(path),
        row["digest"],
        suffixes={path.suffix.lower()},
        maximum=LIMITS[row["kind"]],
        label="Attachment",
    )[1]


def checked(row, data):
    if data is None or len(data) > LIMITS[row["kind"]] or sha256(data).hexdigest() != row["digest"]:
        raise ValueError(t("Missing or changed copy.", "Копия отсутствует или изменилась."))
    return data


def retain(store, row, data):
    checked(row, data)
    db = store.db
    with db:
        if (
            db.execute(
                "UPDATE sent_files SET retained=1 WHERE id=? AND digest=?", (row["id"], row["digest"])
            ).rowcount
            != 1
        ):
            raise ValueError(t("This entry no longer exists.", "Запись уже удалена."))
        if not db.execute("SELECT 1 FROM file_copies WHERE digest=?", (row["digest"],)).fetchone():
            used = db.execute("SELECT COALESCE(SUM(length(content)),0) FROM file_copies").fetchone()[0]
            if used + len(data) > MAX_STORAGE:
                raise ValueError(
                    t(
                        "Local copies reached 256 MiB. Remove unused copies first.",
                        "Копии заняли 256 МиБ. Удалите ненужные копии.",
                    )
                )
            db.execute("INSERT INTO file_copies VALUES(?,?)", (row["digest"], data))


def copy_bytes(store, row):
    saved = store.db.execute(
        """SELECT b.content FROM sent_files f JOIN file_copies b ON f.digest=b.digest
                          WHERE f.id=? AND f.digest=? AND f.retained=1""",
        (row["id"], row["digest"]),
    ).fetchone()
    return checked(row, saved[0] if saved else None)


def remove(store, row, *, forget=False):
    with store.db:
        statement = "DELETE FROM sent_files" if forget else "UPDATE sent_files SET retained=0"
        store.db.execute(statement + " WHERE id=? AND digest=?", (row["id"], row["digest"]))
        store.db.execute(
            """DELETE FROM file_copies WHERE digest=? AND NOT EXISTS
            (SELECT 1 FROM sent_files WHERE retained=1 AND digest=file_copies.digest)""",
            (row["digest"],),
        )


def remember(tasks, turn, seq=None):
    """Opt-in copies only after confirmed delivery. Never change the outcome of a turn."""
    if not tasks.store.get("keep_attachments", False):
        return
    from windows.design import Background

    store = tasks.store
    profile = store.profile
    rows = [row for row in entries(store, turn=turn, seq=seq) if not row["pending"] and not row["retained"]]
    if not rows:
        return

    def read():
        result = []
        for row in rows:
            try:
                result.append((row, read_source(profile, row)))
            except (OSError, ValueError):
                result.append((row, None))
        return result

    def done(result, error):
        if tasks.finished or not store.get("keep_attachments", False):
            return
        missed = bool(error)
        for row, data in result or []:
            try:
                retain(store, row, data)
            except (sqlite3.Error, ValueError):
                missed = True
        if missed:
            tasks.warning.emit(
                rows[0]["chat"],
                t(
                    "Some attachments could not be saved locally. Check the attachment library.",
                    "Не все вложения удалось сохранить локально. Проверьте библиотеку вложений.",
                ),
            )

    Background(tasks, read, done)
