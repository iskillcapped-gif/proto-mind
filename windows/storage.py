"""One UI writer, explicit request receipts, and a per-user Windows profile."""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

try:
    from sqlcipher3.dbapi2 import Error as CipherError
except (ImportError, OSError):
    CipherError = sqlite3.Error

DATABASE_ERRORS = (sqlite3.Error, CipherError)


def question_open(row):
    return not row.get("answer") and not row.get("closed")


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def atomic_write(path: Path, content: bytes):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".pm-")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


@dataclass(frozen=True)
class Profile:
    root: Path
    guest: bool = False

    @classmethod
    def default(cls):
        if os.name != "nt":
            raise RuntimeError(
                "Provide an isolated --profile to test the Windows desktop on another platform."
            )
        return cls(Path(os.environ["LOCALAPPDATA"]) / "VIRENCORE" / "Proto-Mind")

    def prepare(self):
        for path in (self.root, self.state, self.core / "proto_mind" / "data", self.secrets):
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
            if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
                raise ValueError("Choose a private local directory for the Proto-Mind profile.")
        if self.root.resolve().is_relative_to(Path(__file__).resolve().parent):
            raise ValueError("Profile must be outside the application directory.")

    @property
    def core(self):
        return self.root / "core"

    @property
    def state(self):
        return self.root / "state"

    @property
    def secrets(self):
        return self.root / "credentials"


@dataclass(frozen=True)
class Model:
    provider: str = "codex"
    model: str = ""
    effort: str = ""
    account: str = ""
    connection: str = ""

    def __post_init__(self):
        if self.provider not in {"codex", "api", "claude", "ollama", "mock", "acp"}:
            raise ValueError("Unknown provider")
        if self.account and self.provider != "codex" or self.connection and self.provider not in ("api", "acp"):
            raise ValueError("Invalid account or connection")

    @property
    def cloud(self):
        return self.provider in ("codex", "api", "claude", "acp")


@dataclass(frozen=True)
class Chat:
    id: str
    project: str
    title: str
    model: Model
    full: bool
    draft: str
    unread: bool
    pinned: bool
    archived: bool
    attachments: list
    workspace: str
    has_messages: bool


class Store:
    """All mutation runs on the owning UI thread under the application profile lock."""

    def __init__(self, profile: Profile):
        self.profile = profile
        self.uncertain_updates = set()
        self._reply_undo = {}
        self._generation = {}
        from windows.history_cipher import open_db
        self.db = open_db(profile.root / "workspace.sqlite3")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("PRAGMA journal_mode=WAL")
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version not in (0, 1):
            self.db.close()
            raise ValueError("This profile was created in a newer version of Proto-Mind.")
        self.db.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS prefs(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS projects(
                id TEXT PRIMARY KEY, title TEXT NOT NULL, path TEXT UNIQUE NOT NULL,
                position INTEGER NOT NULL, identity TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS chats(
                id TEXT PRIMARY KEY, project TEXT REFERENCES projects(id), title TEXT NOT NULL,
                model TEXT NOT NULL, full INTEGER NOT NULL DEFAULT 0, draft TEXT NOT NULL DEFAULT '',
                unread INTEGER NOT NULL DEFAULT 0, pinned INTEGER NOT NULL DEFAULT 0,
                archived INTEGER NOT NULL DEFAULT 0, attachments TEXT NOT NULL DEFAULT '[]', updated TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS named_chats(chat TEXT PRIMARY KEY REFERENCES chats(id) ON DELETE CASCADE);
            CREATE TABLE IF NOT EXISTS turns(
                id TEXT PRIMARY KEY, chat TEXT NOT NULL REFERENCES chats(id),
                status TEXT NOT NULL, start TEXT NOT NULL, finish TEXT, model TEXT NOT NULL,
                full INTEGER NOT NULL, detail TEXT NOT NULL DEFAULT '{}');
            CREATE UNIQUE INDEX IF NOT EXISTS running ON turns(chat) WHERE status='running';
            CREATE TABLE IF NOT EXISTS messages(
                seq INTEGER PRIMARY KEY, chat TEXT NOT NULL REFERENCES chats(id), turn TEXT NOT NULL REFERENCES turns(id),
                role TEXT NOT NULL, text TEXT NOT NULL, time TEXT NOT NULL,
                pending INTEGER NOT NULL DEFAULT 0);
            CREATE INDEX IF NOT EXISTS timeline ON messages(chat, seq);
            CREATE TABLE IF NOT EXISTS video_attachments(
                message INTEGER PRIMARY KEY REFERENCES messages(seq) ON DELETE CASCADE,
                metadata TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS sent_files(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message INTEGER NOT NULL REFERENCES messages(seq) ON DELETE CASCADE,
                kind TEXT NOT NULL, name TEXT NOT NULL, path TEXT NOT NULL,
                digest TEXT NOT NULL, pages TEXT NOT NULL, retained INTEGER NOT NULL DEFAULT 0);
            CREATE INDEX IF NOT EXISTS sent_by_message ON sent_files(message);
            CREATE INDEX IF NOT EXISTS sent_by_digest ON sent_files(digest,retained);
            CREATE TABLE IF NOT EXISTS file_copies(digest TEXT PRIMARY KEY, content BLOB NOT NULL);
            PRAGMA user_version=1;
            COMMIT;
        """)
        with self.db:
            # The surviving receipt can be inspected. Never replay a paid turn.
            from windows.language import t

            self.db.execute(
                """INSERT INTO messages(chat,turn,role,text,time)
                SELECT chat,id,'notice',?,? FROM turns WHERE status='running'""",
                (
                    t(
                        "The app closed before the outcome was saved. Inspect the task and any files. The request was not sent again.",
                        "PM закрылся до сохранения итога. Проверьте задачу и файлы. Повторной отправки не было.",
                    ),
                    timestamp(),
                ),
            )
            self.db.execute(
                "UPDATE chats SET unread=1 WHERE id IN (SELECT chat FROM turns WHERE status='running')"
            )
            self.db.execute(
                "UPDATE turns SET status='unknown', finish=? WHERE status='running'", (timestamp(),)
            )
            self.db.execute("UPDATE messages SET pending=-1 WHERE pending=1")

    def get(self, key, default=None):
        row = self.db.execute("SELECT value FROM prefs WHERE key=?", (key,)).fetchone()
        return default if not row else json.loads(row[0])

    def set(self, key, value):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO prefs VALUES (?,?)", (key, encode(value)))
            if key == "consent" and not value:
                self.db.execute("UPDATE chats SET full=0 WHERE full=1")
                self._unshare(
                    {
                        row["id"]
                        for row in self.db.execute(
                            "SELECT id FROM chats WHERE json_extract(model,'$.provider') IN ('codex','claude','api','acp')"
                        )
                    }
                )
        if key in ("consent", "recall", "skills", "screen_tools", "home.control"):
            self.invalidate("")

    def _remember_reply(self, key, draft):
        # Qt's undo stack only lives in this process. Remember a bounded set of
        # content fingerprints, never a second copy of the text on disk.
        stamp = (key, sha256(draft.strip().encode()).digest())
        self._reply_undo.pop(stamp, None)
        self._reply_undo[stamp] = True
        if len(self._reply_undo) > 64:
            self._reply_undo.pop(next(iter(self._reply_undo)))

    def take_question(self, key, question, reply=None):
        """Dismiss or move exactly one unanswered question into the existing draft atomically."""
        name = "questions." + key
        with self.db:
            saved = self.get(name, [])
            if question not in saved or not question_open(question):
                return False
            if reply is not None:
                chat = self.chat(key)
                if chat.archived:
                    return False
                message = question["text"] + "\n" + reply
                draft = (chat.draft + "\n\n" if chat.draft.strip() else "") + message
                self.db.execute("UPDATE chats SET draft=? WHERE id=?", (draft, key))
                self.db.execute("INSERT OR REPLACE INTO prefs VALUES(?,?)", ("reply_draft." + key, "true"))
            # Keep the turn and prompt identity so its final text stays inert.
            saved[saved.index(question)]["closed"] = True
            self.db.execute("UPDATE prefs SET value=? WHERE key=?", (encode(saved), name))
        if reply is not None:
            self._remember_reply(key, draft)
        return True

    def _unshare(self, keys):
        # Require explicit sharing again after a permission change, even if
        # the previous settings are later restored.
        for name in ("phone.shared", "bot"):
            data = self.get(name, {})
            shared = data if name == "phone.shared" else data.get("shared", {})
            removed = keys.intersection(shared)
            if not removed:
                continue
            for key in removed:
                del shared[key]
            if name == "bot" and data.get("selected") in removed:
                data.pop("selected", None)
            self.db.execute("UPDATE prefs SET value=? WHERE key=?", (encode(data), name))

    def invalidate(self, key):
        self._generation[key] = self._generation.get(key, 0) + 1

    def generation(self, key):
        return (self._generation.get("", 0), self._generation.get(key, 0))

    def projects(self):
        return [dict(r) for r in self.db.execute("SELECT * FROM projects ORDER BY position, title")]

    def project(self, path: Path) -> str:
        if os.name == "nt":
            from proto_mind.native_workspace import WorkspaceReader

            WorkspaceReader(
                str(path), protected_roots=(self.profile.state, self.profile.core, self.profile.secrets)
            )
        path = path.resolve(strict=True)
        from proto_mind.native_show_me_review import worktree_parent

        managed = path.parent == worktree_parent(self.profile.state)
        if not path.is_dir() or path.is_relative_to(self.profile.root) and not managed:
            raise ValueError("Select a project folder outside your private data.")
        identity = str(path.stat().st_ino)
        for item in self.projects():
            if Path(item["path"]) == path:
                self.verify_project(item["id"])
                return item["id"]
        key = str(uuid4())
        with self.db:
            self.db.execute(
                "INSERT INTO projects VALUES(?,?,?,?,?)",
                (key, path.name, str(path), len(self.projects()), identity),
            )
        return key

    def verify_project(self, key):
        if not key:
            return
        row = self.db.execute("SELECT * FROM projects WHERE id=?", (key,)).fetchone()
        if not row or str(Path(row["path"]).stat().st_ino) != row["identity"]:
            raise ValueError("This folder changed. Select the intended project again.")

    def order_projects(self, ids):
        if sorted(ids) != sorted(row["id"] for row in self.projects()):
            raise ValueError("The project list changed.")
        with self.db:
            self.db.executemany("UPDATE projects SET position=? WHERE id=?", enumerate(ids))

    def home_id(self):
        return self.get("home.id", "")

    def home(self, default_title):
        """One named, projectless conversation per desktop, created only on opening."""
        with self.db:
            # Take a write claim before checking, including on a second application launch.
            self.db.execute("INSERT OR IGNORE INTO prefs VALUES ('home.id', 'null')")
            key = self.home_id()
            if key and self.db.execute(
                "SELECT 1 FROM chats JOIN named_chats ON id=chat WHERE id=? AND project IS NULL AND archived=0",
                (key,),
            ).fetchone():
                return key
            key = str(uuid4())
            m = Model(**self.get("default_model", {}))
            if m.provider not in ("codex", "claude", "api", "mock"):
                m = Model()
            self.db.execute(
                "INSERT INTO chats(id,title,model,updated) VALUES (?,?,?,?)",
                (key, default_title, encode(asdict(m)), timestamp()),
            )
            self.db.execute("INSERT INTO named_chats VALUES(?)", (key,))
            self.db.execute("UPDATE prefs SET value=? WHERE key='home.id'", (encode(key),))
            return key

    def create(self, project="", model: Model | None = None, *, title=""):
        key = str(uuid4())
        model = model or Model(**self.get("default_model", {}))
        with self.db:
            self.db.execute(
                "INSERT INTO chats(id,project,title,model,updated) VALUES (?,?,?,?,?)",
                (key, project or None, title, encode(asdict(model)), timestamp()),
            )
            # An explicit named chat created from a companion is a destination
            # before the first message. A provisionally titled subtask is not.
            if title:
                self.db.execute("INSERT INTO named_chats VALUES(?)", (key,))
        return key

    _select = """SELECT c.*, coalesce(p.path,'') AS workspace,
                 EXISTS(SELECT 1 FROM messages m WHERE m.chat=c.id) AS has_messages,
                 EXISTS(SELECT 1 FROM named_chats n WHERE n.chat=c.id) AS named
                 FROM chats c LEFT JOIN projects p ON c.project=p.id"""

    @staticmethod
    def _decode(r):
        return Chat(
            r["id"],
            r["project"] or "",
            r["title"],
            Model(**json.loads(r["model"])),
            bool(r["full"]),
            r["draft"],
            bool(r["unread"]),
            bool(r["pinned"]),
            bool(r["archived"]),
            json.loads(r["attachments"]),
            r["workspace"],
            bool(r["has_messages"]),
        )

    def chat(self, key):
        row = self.db.execute(self._select + " WHERE c.id=?", (key,)).fetchone()
        if row is None:
            raise KeyError("Unknown conversation")
        return self._decode(row)

    def chats(self, query="", archived=False):
        sql = self._select + " WHERE c.archived=? ORDER BY c.pinned DESC,c.updated DESC"
        query = query.casefold().strip()
        rows = [
            self._decode(r)
            for r in self.db.execute(sql, (archived,))
            if r["has_messages"] or r["named"] or r["draft"].strip() or r["attachments"] != "[]"
        ]
        if query:
            rows = [
                r
                for r in rows
                if query in (r.title + " " + r.workspace + " " + r.draft).casefold()
                or any(query in m["text"].casefold() for m in self.messages(r.id))
            ]
        return rows

    def keep_studio(self, key, fallback):
        """A studio containing imported media is real work, even before the first chat turn."""
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO named_chats VALUES(?)", (key,))
            self.db.execute("UPDATE chats SET title=? WHERE id=? AND title=''", (fallback, key))

    def prune_empty(self, keep):
        with self.db:
            rows = self.db.execute("""SELECT id FROM chats WHERE draft='' AND attachments='[]'
                      AND id NOT IN (SELECT chat FROM turns) AND id NOT IN (SELECT chat FROM named_chats)""").fetchall()
            removable = [(r[0],) for r in rows if r[0] not in keep and not self.get("queue." + r[0])]
            self.db.executemany("DELETE FROM chats WHERE id=?", removable)
            self.db.executemany("DELETE FROM prefs WHERE key=?", [
                (name + key,) for key, in removable for name in ("queue.", "goal.", "branch.")
            ])

    def update(self, key, **fields):
        if not fields or not set(fields).issubset(
            {"title", "draft", "attachments", "pinned", "unread", "model", "archived", "full"}
        ):
            raise ValueError("Unsupported conversation change")
        if fields.get("archived") and key == self.home_id():
            raise ValueError("The home chat stays in the sidebar.")
        if "model" in fields:
            fields["model"] = encode(asdict(fields["model"]))
            fields["full"] = False
        if "attachments" in fields:
            fields["attachments"] = encode(fields["attachments"])
        if "draft" in fields and not fields["draft"].strip() and self.get("reply_draft." + key):
            self._remember_reply(key, self.chat(key).draft)
        with self.db:
            sets = ", ".join(f"{name}=?" for name in fields)
            if self.db.execute(f"UPDATE chats SET {sets} WHERE id=?", (*fields.values(), key)).rowcount != 1:
                raise KeyError("Unknown conversation")
            if "model" in fields:
                self.db.execute("DELETE FROM prefs WHERE key=?", ("detached." + key,))
            if "draft" in fields and not fields["draft"].strip():
                self.db.execute("DELETE FROM prefs WHERE key=?", ("reply_draft." + key,))
            elif "draft" in fields and self._reply_undo and (key, sha256(fields["draft"].strip().encode()).digest()) in self._reply_undo:
                self.db.execute("INSERT OR REPLACE INTO prefs VALUES(?,?)", ("reply_draft." + key, "true"))
            if fields.keys() & {"model", "full", "archived"}:
                self._unshare({key})
        if fields.keys() & {"model", "full", "archived"}:
            self.invalidate(key)

    def revision(self, chat):
        # Streaming and dictation updates should not deserialize an entire
        # thread's receipts, patches, or attachments on each frame.
        return tuple(
            self.db.execute(
                """SELECT count(*),max(seq),coalesce(sum(pending),0)
                              FROM messages WHERE chat=?""",
                (chat,),
            ).fetchone()
        ) + (len(self.uncertain_updates),)

    def messages(self, chat, limit=-1, *, near=None):
        ceiling = 9223372036854775807
        if near is not None:
            row = self.db.execute(
                "SELECT seq FROM messages WHERE chat=? AND seq>=? ORDER BY seq LIMIT 1 OFFSET 5", (chat, near)
            ).fetchone()
            if row:
                ceiling = row[0]
            limit = 12
        rows = self.db.execute(
            """
            SELECT m.*, t.status,t.model,t.full,CASE WHEN m.role='user' THEN '{}' ELSE t.detail END AS detail,
             (SELECT metadata FROM video_attachments WHERE message=m.seq) AS videos,
             (SELECT group_concat(name, '  ·  ') FROM sent_files WHERE message=m.seq) AS filenames
            FROM messages m JOIN turns t ON t.id=m.turn
            WHERE m.chat=? AND m.seq<=? ORDER BY m.seq DESC LIMIT ?""",
            (chat, ceiling, limit),
        )
        result = [dict(r) for r in rows][::-1]
        for row in result:
            if row["pending"] and (row["turn"], row["seq"]) in self.uncertain_updates:
                row["pending"] = -1
        return result

    def history(self, chat, limit=-1):
        rows = self.db.execute(
            """SELECT m.role,CASE WHEN EXISTS(SELECT 1 FROM video_attachments WHERE message=m.seq)
                    THEN '[Earlier video is not reattached. Ask for the file to re-examine it.]' || char(10) || m.text
                    ELSE m.text END AS content FROM messages m JOIN turns t ON t.id=m.turn
            WHERE m.chat=? AND t.status='complete' AND NOT m.pending AND m.role IN ('user','assistant')
            ORDER BY m.seq DESC LIMIT ?""",
            (chat, limit),
        )
        return [dict(r) for r in rows][::-1]

    def begin(self, chat: Chat, text, *, preserve=False, full=None, consume_plan=None,
              queued=None, mode="", branch=None, sender=None):
        if self.chat(chat.id) != chat or chat.archived:
            raise ValueError("Conversation changed before send.")
        self.verify_project(chat.project)
        turn, now = str(uuid4()), timestamp()
        with self.db:
            if (
                consume_plan
                and self.db.execute(
                    "DELETE FROM prefs WHERE key=? AND value=?", ("plan." + chat.id, encode(consume_plan))
                ).rowcount
                != 1
            ):
                raise ValueError("Task criteria changed. Review the draft.")
            if queued:
                queue = self.get("queue." + chat.id, [])
                if not queue or queue[0] != queued or text != queued["text"] or not preserve:
                    raise ValueError("The next task changed.")
                self.db.execute("UPDATE prefs SET value=? WHERE key=?", (encode(queue[1:]), "queue." + chat.id))
            if branch and self.get("branch." + chat.id) != branch:
                raise ValueError("The branch changed.")
            detail = {"access_mode": mode} if mode else {}
            if sender:
                detail["sender"] = sender
            self.db.execute(
                "INSERT INTO turns(id,chat,status,start,model,full,detail) VALUES(?,?,'running',?,?,?,?)",
                (turn, chat.id, now, encode(asdict(chat.model)), chat.full if full is None else full, encode(detail)),
            )
            receipt = self.db.execute(
                "INSERT INTO messages(chat,turn,role,text,time) VALUES(?,?,'user',?,?)",
                (chat.id, turn, text, now),
            )
            if not preserve and chat.attachments:
                from windows.shelf import record

                record(self.db, receipt.lastrowid, chat.attachments)
                videos = [item["spec"] for item in chat.attachments if item.get("kind") == "videos"]
                if videos:
                    self.db.execute("INSERT INTO video_attachments(message,metadata) VALUES(?,?)",
                                    (receipt.lastrowid, encode(videos)))
            self.db.execute(
                "UPDATE chats SET title=?,updated=?,unread=0,draft=?,attachments=? WHERE id=?",
                (
                    chat.title or " ".join(text.split())[:76],
                    now,
                    chat.draft if preserve else "",
                    encode(chat.attachments if preserve else []),
                    chat.id,
                ),
            )
            if not preserve:
                self.db.execute("DELETE FROM prefs WHERE key=?", ("reply_draft." + chat.id,))
        return turn

    def steer(self, chat, turn, text, *, preserve=False, attachments=None):
        with self.db:
            receipt = self.db.execute(
                """INSERT INTO messages(chat,turn,role,text,time,pending)
                SELECT chat,id,'user',?,?,1 FROM turns WHERE chat=? AND id=? AND status='running'""",
                (text, timestamp(), chat, turn),
            )
            if receipt.rowcount != 1:
                raise ValueError("This turn has already ended.")
            if not preserve:
                if attachments:
                    from windows.shelf import record

                    record(self.db, receipt.lastrowid, attachments)
                current = self.db.execute("SELECT draft FROM chats WHERE id=?", (chat,)).fetchone()[0]
                if current.strip() == text.strip():
                    self.db.execute("UPDATE chats SET draft='' WHERE id=?", (chat,))
                    self.db.execute("DELETE FROM prefs WHERE key=?", ("reply_draft." + chat,))
            return receipt.lastrowid

    def delivered(self, seq, confirmed):
        with self.db:
            self.db.execute(
                "UPDATE messages SET pending=? WHERE seq=? AND pending=1", (0 if confirmed else -1, seq)
            )

    def finish(self, chat, turn, status, text="", detail=None, unread=False, *, goal=None, branched=False, restore=None,
               restore_reply=False):
        if status not in {"complete", "stopped", "failed", "unknown"}:
            raise ValueError("Invalid task state.")
        now = timestamp()
        with self.db:
            if (
                self.db.execute(
                    "UPDATE turns SET finish=?,status=?,detail=? WHERE chat=? AND id=? AND status='running'",
                    (now, status, encode(detail or {}), chat, turn),
                ).rowcount
                != 1
            ):
                return False
            self.db.execute(
                "INSERT INTO messages(chat,turn,role,text,time) VALUES(?,?,?,?,?)",
                (chat, turn, "assistant" if status == "complete" else "notice", text, now),
            )
            if goal is not None:
                self.db.execute("UPDATE prefs SET value=? WHERE key=?", (encode(goal), "goal." + chat))
            if branched:
                self.db.execute("DELETE FROM prefs WHERE key=?", ("branch." + chat,))
            if restore is not None and status != "complete" and restore.id == chat:
                # A preparation failure must never overwrite a newer draft.
                restored = self.db.execute("UPDATE chats SET draft=?,attachments=? WHERE id=? AND draft='' AND attachments='[]'",
                                           (restore.draft, encode(restore.attachments), chat))
                if restored.rowcount and restore_reply and restore.draft:
                    self.db.execute("INSERT OR REPLACE INTO prefs VALUES(?,?)", ("reply_draft." + chat, "true"))
            failed = [seq for owner, seq in self.uncertain_updates if owner == turn]
            self.db.executemany("UPDATE messages SET pending=-1 WHERE turn=? AND seq=? AND pending=1",
                                [(turn, seq) for seq in failed])
            self.db.execute("UPDATE chats SET updated=?,unread=? WHERE id=?", (now, unread, chat))
        self.uncertain_updates.difference_update((turn, seq) for seq in failed)
        return True

    def recover_answer(self, chat, ref, result):
        """Attach the text to its original turn, leaving the execution outcome and notice intact."""
        import hashlib
        if (result.get("status") != "recovered" or not isinstance(result.get("text"), str)
                or not result["text"].strip() or chat != self.chat(chat.id)
                or any(result.get(k) != ref[k] for k in ("conversation_id", "run_id", "mode"))
                or chat.id != ref["conversation_id"]):
            raise ValueError("No matching final answer.")
        with self.db:
            row = self.db.execute(
                """SELECT t.*, m.text FROM turns t JOIN messages m ON m.turn=t.id AND m.role='user'
                WHERE t.id=? AND t.chat=? AND t.status IN ('unknown','failed','stopped')
                AND NOT EXISTS(SELECT 1 FROM messages WHERE turn=t.id AND role='assistant')
                ORDER BY m.seq LIMIT 1""", (ref["run_id"], chat.id)
            ).fetchone()
            if (not row or hashlib.sha256(row["text"].encode()).hexdigest() != result.get("input_sha256")
                    or json.loads(row["detail"]).get("access_mode") != ref["mode"]
                    or (model := Model(**json.loads(row["model"]))).provider != "codex"
                    or model.account != chat.model.account or chat.model.provider != "codex"):
                raise ValueError("Already recovered, or chat changed.")
            detail = {**json.loads(row["detail"]), "recovered": True}
            if isinstance(result.get("usage"), dict):
                detail["codex_context"] = result["usage"]
            self.db.execute("UPDATE turns SET detail=? WHERE id=?", (encode(detail), ref["run_id"]))
            self.db.execute("INSERT INTO messages(chat,turn,role,text,time) VALUES(?,?,'assistant',?,?)",
                            (chat.id, ref["run_id"], result["text"], timestamp()))
            self.db.execute("UPDATE chats SET updated=? WHERE id=?", (timestamp(), chat.id))

    def close(self):
        self.db.close()
