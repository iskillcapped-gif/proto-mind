"""Wire-compatible PM Remote v1. A phone only sees explicitly shared conversations."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import time
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid5

from PySide6.QtCore import QObject, Signal

from proto_mind.native_chat_history import _decode, _uuid
from windows.language import provider_name, t
from windows.private_http import DuckFeed, Loopback, Refused
from windows.storage import encode, question_open

LIMIT = 100000


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode()).hexdigest()


def milliseconds():
    return int(time.time() * 1000)


def stamp(iso):
    return round(datetime.fromisoformat(iso).timestamp() * 1000)


def secret(v):
    return isinstance(v, str) and re.fullmatch("[a-f0-9]{64}", v) is not None


def endpoint(value):
    value = value.strip().lower().rstrip("/")
    if not re.fullmatch(r"https://[a-z0-9][a-z0-9-]{0,62}\.[a-z0-9][a-z0-9-]{0,62}\.ts\.net(?::443)?", value):
        raise ValueError(
            t(
                "Use the private Tailscale Serve address for this PC.",
                "Укажите приватный адрес Tailscale Serve этого компьютера.",
            )
        )
    return value


def seal(store, chat):
    api = store.get("api_connections", {}).get(chat.model.connection, {})
    return digest(
        encode([chat.project, asdict(chat.model), chat.full, api.get("endpoint"), api.get("tools")])
    )


def outcome_notice(status):
    # A stored notice can contain provider diagnostics, filenames or partial output.
    # Never return the raw payload to the phone, including through the parts endpoint.
    if status == "stopped":
        return t("Task stopped. Check any changes before retrying.",
                 "Задача остановлена. Проверьте изменения перед повтором.")
    if status == "failed":
        return t("Task failed. Review the details on your PC before retrying.",
                 "Задача завершилась с ошибкой. Перед повтором проверьте подробности на ПК.")
    return t("Outcome unconfirmed. Check the task and any files on your PC before retrying.",
             "Результат не подтверждён. Перед повтором проверьте задачу и файлы на ПК.")


def validate_command(data):
    if not isinstance(data, dict) or set(data) - {
        "id",
        "conversationID",
        "kind",
        "text",
        "createdAt",
        "expectedRunID",
        "questionID",
        "expectedAccessMode",
    }:
        raise ValueError("command")
    if "expectedAccessMode" in data and data["expectedAccessMode"] not in ("chat", "project", "full_access"):
        raise ValueError("access mode")
    uid, key = _uuid(data["id"]), _uuid(data["conversationID"])
    kind, text = data["kind"], data["text"]
    when = data["createdAt"]
    if type(when) != int or not -30_000 <= milliseconds() - when <= 600_000:
        raise Refused(409, "task_unavailable")
    if not isinstance(text, str) or "\0" in text or len(text) > 20000:
        raise ValueError("text")
    text.encode()
    turn = data.get("expectedRunID")
    if turn is not None and (not isinstance(turn, str) or len(turn) > 200):
        raise ValueError("turn")
    if bool(kind == "answer") != bool(data.get("questionID") is not None):
        raise ValueError("question")
    if kind == "stop":
        if text or not turn:
            raise ValueError("stop")
    elif kind in ("send", "create", "answer"):
        if not text.strip():
            raise ValueError("empty")
        if kind == "create" and (len(text) > 160 or turn is not None or any(ord(c) < 32 for c in text)):
            raise ValueError("create")
        if kind == "answer" and (not turn or len(text) > 4000 or not _uuid(data["questionID"])):
            raise ValueError("answer")
        if kind == "send" and text.lstrip().startswith("/"):
            raise Refused(409, "task_unavailable")
    else:
        raise ValueError("kind")
    return uid, key, kind, text, turn


class Companion(QObject):
    changed = Signal()

    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.store = host.store
        self.tasks = host.tasks
        self.http = Loopback(self, self.handle)
        self.epoch = 0
        self.viewer = None
        self.lease = None
        self.link = ""
        self.code = ""
        self.expires = 0
        self.pending = None
        self.attempts = []

    @property
    def active(self):
        return self.http.server.isListening()

    def start(self, address, *, port=8765):
        address = endpoint(address)
        if self.active:
            return
        self.store.set("phone.address", address)
        with self.store.db as db:
            db.execute("""CREATE TABLE IF NOT EXISTS mobile_commands(
                id TEXT PRIMARY KEY, created INTEGER NOT NULL, receipt TEXT NOT NULL)""")
            db.execute("""UPDATE mobile_commands SET receipt=json_set(receipt,'$.status','unknown',
                  '$.code','delivery_unconfirmed') WHERE json_extract(receipt,'$.status')='reserved'""")
        self.http.start(port)
        self.changed.emit()

    def stop(self):
        self.epoch += 1
        self.release_duck()
        self.http.close()
        self.clear_pair()

    def clear_pair(self):
        self.link = self.code = ""
        self.expires = 0
        self.pending = None
        self.changed.emit()

    def pair(self):
        if not self.active:
            raise Refused(503, "connection_off")
        self.expires = milliseconds() + 600_000
        self.pending = None
        self.code = secrets.token_hex(32)
        packet = encode(
            dict(version=1, endpoint=self.store.get("phone.address"), code=self.code, expiresAt=self.expires)
        )
        self.link = "protomind-remote://pair#" + base64.urlsafe_b64encode(packet.encode()).decode().rstrip(
            "="
        )
        self.changed.emit()

    def enroll(self, body):
        now = milliseconds()
        self.attempts = [d for d in self.attempts if d > now - 60_000]
        if len(self.attempts) >= 20:
            raise Refused(429, "try_later")
        self.attempts.append(now)
        data = _decode(body)
        name = data["name"]
        code, token = data["code"], data["token"]
        device = _uuid(data["deviceID"])
        devices = self.store.get("phone.devices", {})
        if (
            data["version"] != 1
            or self.expires <= now
            or self.pending
            or not secret(code)
            or not secret(token)
            or not hmac.compare_digest(code, self.code)
            or code == token
            or not isinstance(name, str)
            or not name.strip()
            or len(name) > 80
            or any(ord(c) < 32 for c in name)
            or len(devices) >= 8
            or device in devices
            or any(d["hash"] == digest(token) for d in devices.values())
        ):
            raise Refused(403, "pairing_expired")
        name.encode()
        self.pending = (device, dict(name=name, hash=digest(token)))
        self.link = self.code = ""
        self.changed.emit()
        return 202, dict(version=1, name="Proto-Mind", status="awaiting_approval")

    def approve(self, device):
        if not self.active or not self.pending or self.pending[0] != device or self.expires <= milliseconds():
            raise Refused(403, "pairing_expired")
        devices = self.store.get("phone.devices", {})
        devices[device] = self.pending[1]
        self.store.set("phone.devices", devices)
        self.clear_pair()

    def revoke(self, device):
        self.epoch += 1
        devices = self.store.get("phone.devices", {})
        devices.pop(device, None)
        if self.viewer == device:
            self.release_duck()
        self.store.set("phone.devices", devices)
        self.changed.emit()

    def allow_duck(self, device, enabled):
        devices = self.store.get("phone.devices", {})
        if device not in devices or type(enabled) is not bool:
            raise Refused(401, "not_paired")
        devices[device]["duck"] = enabled
        self.store.set("phone.devices", devices)
        if not enabled and self.viewer == device:
            self.release_duck()
        self.changed.emit()

    def release_duck(self):
        if self.lease is not None:
            self.viewer = self.lease = None
            self.host.duck.return_home()

    def duck_feed(self, url, device):
        meta = self.store.get("phone.devices", {}).get(device)
        if not meta or meta.get("duck") is not True:
            raise Refused(403, "duck_disabled")
        if url not in {"/v1/duck?seat="+s for s in ("below", "left", "right", "above")}:
            raise Refused(400, "bad_request")
        if not self.host.duck.can_travel() or not self.host.duck.watch_session():
            raise Refused(409, "duck_paused")
        if self.viewer and self.viewer != device:
            raise Refused(409, "duck_visiting")
        seat = url.rsplit("=", 1)[1]
        lease = object()
        self.viewer, self.lease = device, lease
        self.host.duck.depart(meta["name"])

        def sample():
            if (self.lease is not lease or not self.active or self.host.closing
                    or not self.host.duck.can_travel()
                    or self.store.get("phone.devices", {}).get(device) != meta):
                return None
            frame = self.host.duck.sample(seat)
            if frame.get("gesture") in ("wave", "ruffle", "heart", "bubble", "firefly", "dance", "skate", "tracks", "tail"):
                # PM Remote <= 0.3.3 ignores this key instead of rejecting
                # an unknown member of the original gesture enum.
                frame = dict(frame)
                frame["extraGesture"] = frame.pop("gesture")
            return frame

        def finish():
            if self.lease is lease:
                self.release_duck()

        return 200, DuckFeed(sample, finish)

    def authenticate(self, auth):
        if not auth.startswith("Bearer ") or not secret(auth[7:]):
            raise Refused(401, "not_paired")
        hashed = digest(auth[7:])
        for uid, row in self.store.get("phone.devices", {}).items():
            if hmac.compare_digest(row["hash"], hashed):
                return uid
        if (
            self.pending
            and self.expires > milliseconds()
            and hmac.compare_digest(self.pending[1]["hash"], hashed)
        ):
            raise Refused(403, "awaiting_approval")
        raise Refused(401, "not_paired")

    def share(self, chat, on):
        if not on:
            self.epoch += 1
        records = self.store.get("phone.shared", {})
        if on:
            if (
                self.store.chat(chat.id) != chat
                or chat.archived
                or len(records) >= 500
                and chat.id not in records
            ):
                raise Refused(409, "task_changed")
            records[chat.id] = seal(self.store, chat)
        else:
            records.pop(chat.id, None)
        self.store.set("phone.shared", records)
        self.changed.emit()

    def visible(self, chat, shared):
        return not chat.archived and chat.id in shared and shared[chat.id] == seal(self.store, chat)

    def chat(self, key):
        try:
            chat = self.store.chat(key)
        except KeyError:
            raise Refused(404, "chat_unavailable") from None
        if not self.visible(chat, self.store.get("phone.shared", {})):
            raise Refused(404, "chat_unavailable")
        return chat

    def listing(self, chat):
        key = chat.id
        run = self.tasks.running.get(key)
        active = bool(run and not run.done)
        row = self.store.db.execute(
            """SELECT updated,(SELECT status FROM turns WHERE chat=? ORDER BY rowid DESC LIMIT 1) s
                      FROM chats WHERE id=?""",
            (key, key),
        ).fetchone()
        status = (
            "running"
            if active
            else "needs_attention"
            if run or row["s"] in ("stopped", "failed", "unknown")
            else "response_received"
            if row["s"]
            else "idle"
        )
        model = chat.model
        mode = run.mode if active else self.tasks.flow.mode(chat)
        account = self.store.get("accounts", {}).get(model.account) or provider_name(model.provider)
        return dict(
            id=key,
            title=chat.title[:500],
            projectID=digest(chat.project),
            projectName=Path(chat.workspace).name if chat.workspace else t("No project", "Без проекта"),
            provider=model.provider,
            model=model.model,
            effort=model.effort,
            account=account,
            fullAccess=mode == "full_access",
            accessMode=mode,
            # Windows grants project edits to local launches only. A phone can
            # steer an active project task but cannot start a new one in that mode.
            **({"remoteChatOnly": True} if not active and mode == "project" else {}),
            status=status,
            runID=run.turn if active else None,
            updatedAt=stamp(row["updated"]),
            canUpdate=bool(active and run.steering and not run.stopping and not run.pending),
            **({"home": True} if self.store.home_id() == key else {}),
        )

    def resolve(self, key, uid):
        namespace = UUID(key)
        for (seq,) in self.store.db.execute(
            "SELECT seq FROM messages WHERE chat=? AND role IN ('user','assistant','notice') ORDER BY seq DESC", (key,)
        ):
            if str(uuid5(namespace, str(seq))) == uid:
                return seq
        raise Refused(409, "history_changed")

    def transcript(self, chat, before):
        key = chat.id
        maxseq = self.resolve(key, _uuid(before)) if before else 9223372036854775807
        rows = self.store.db.execute(
            """SELECT m.seq, CASE WHEN m.role!='notice' THEN m.text END AS text, m.role, m.time, m.pending, t.status
               FROM messages m LEFT JOIN turns t ON t.id=m.turn AND t.chat=m.chat
               WHERE m.chat=? AND m.seq<? AND m.role IN ('user','assistant','notice')
               ORDER BY m.seq DESC LIMIT 31""",
            (key, maxseq),
        )
        items = []
        remaining = 250000
        cursor = None
        for r in rows:
            notice = r["role"] == "notice"
            line = outcome_notice(r["status"]) if notice else r["text"]
            if len(items) >= 30 or min(len(line), LIMIT) > remaining:
                cursor = items[-1]["id"]
                break
            remaining -= min(len(line), LIMIT)
            short = len(line) > LIMIT
            items.append(
                dict(
                    id=str(uuid5(UUID(key), str(r["seq"]))),
                    role="report" if notice else r["role"],
                    createdAt=stamp(r["time"]),
                    text=line[:LIMIT],
                    isError=notice or bool(r["pending"]),
                    truncated=short,
                    updates=[],
                    updatesTruncated=False,
                    revision=digest(line) if short else None,
                )
            )
        summary = self.listing(chat)
        run = self.tasks.running.get(key)
        live = run.text if run and not run.done else ""
        questions = [
            dict(id=x["id"], text=x["text"], options=x["options"])
            for x in self.store.get("questions." + key, [])
            if run and run.turn == x["turn"] and not (run.done or run.stopping) and question_open(x)
        ]
        return dict(
            chat=summary,
            messages=items[::-1],
            before=cursor,
            liveText=live[-LIMIT:],
            liveTruncated=len(live) > LIMIT,
            activity=summary["status"] if run else "",
            questions=questions,
        )

    def part(self, key, mid, index):
        self.chat(key)
        seq = self.resolve(key, mid)
        row = self.store.db.execute(
            "SELECT text FROM messages WHERE chat=? AND seq=? AND role IN ('user','assistant')", (key, seq)
        ).fetchone()
        if not row:
            raise Refused(409, "history_changed")
        line = row[0]
        if index < 1 or index * LIMIT >= len(line):
            raise ValueError("part")
        return dict(
            messageID=mid,
            index=index,
            revision=digest(line),
            text=line[index * LIMIT : (index + 1) * LIMIT],
            hasMore=len(line) > (index + 1) * LIMIT,
        )

    def receipt(self, device, uid):
        row = self.store.db.execute("SELECT receipt FROM mobile_commands WHERE id=?", (uid,)).fetchone()
        if not row:
            raise Refused(404, "receipt_not_found")
        result = _decode(row[0].encode())
        if result["deviceID"] != device:
            raise Refused(404, "receipt_not_found")
        return result

    def execute(self, device, body):
        data = _decode(body)
        if not isinstance(data, dict):
            raise ValueError("command")
        uid = _uuid(data["id"])
        # iOS uses exactly MobileWire.encoder() for both fingerprint and body.
        fingerprint = digest(body)
        db = self.store.db
        existing = db.execute("SELECT receipt FROM mobile_commands WHERE id=?", (uid,)).fetchone()
        if existing:
            result = _decode(existing[0].encode())
            if result["deviceID"] != device or result["fingerprint"] != fingerprint:
                raise Refused(409, "command_conflict")
            return result
        _, key, kind, content, expected = validate_command(data)
        chat = self.chat(key)
        run = self.tasks.running.get(key)
        active = run and not (run.done or run.stopping)
        if "expectedAccessMode" in data and data["expectedAccessMode"] != (run.mode if active else self.tasks.flow.mode(chat)):
            raise Refused(409, "task_changed")
        if kind != "create" and (
            (run.turn if run else None) != expected
            or (run and not active)
            or (run and run.chat.full and not chat.full and kind != "stop")
        ):
            raise Refused(409, "task_changed")
        if any(r.unsaved for r in self.tasks.running.values()):
            raise Refused(503, "history_unavailable")
        now = milliseconds()
        result = dict(
            id=uid,
            deviceID=device,
            fingerprint=fingerprint,
            conversationID=key,
            createdAt=now,
            status="reserved",
            code="preparing",
        )
        with db:
            db.execute("DELETE FROM mobile_commands WHERE created<?", (now - 86_400_000,))
            if db.execute("SELECT count(*) FROM mobile_commands").fetchone()[0] >= 5000:
                raise Refused(503, "receipt_store_full")
            db.execute("INSERT INTO mobile_commands VALUES(?,?,?)", (uid, now, encode(result)))
        try:
            if kind == "send":
                epoch = self.epoch

                def still_allowed():
                    return (
                        self.active
                        and self.epoch == epoch
                        and device in self.store.get("phone.devices", {})
                        and self.visible(self.store.chat(key), self.store.get("phone.shared", {}))
                    )

                if run:
                    if not run.steering or run.pending:
                        raise Refused(409, "task_unavailable")
                    self.tasks.steer(key, content, preserve=True, paired_authorization=still_allowed)
                    result["code"] = "update_queued"
                else:
                    self.tasks.start(
                        key, content, preserve=True, chat_only=not chat.full, authorized=still_allowed,
                        from_paired_device=True,
                    )
            elif kind == "stop":
                self.tasks.stop(key)
                result["code"] = "stop_requested"
            elif kind == "answer":
                qid = _uuid(data["questionID"])
                rows = self.store.get("questions." + key, [])
                q = next(
                    (x for x in rows if x["id"] == qid and x["turn"] == expected and question_open(x)), None
                )
                if not q:
                    raise Refused(409, "question_closed")
                q["answer"] = content.strip()
                self.store.set("questions." + key, rows)
                self.host.chat_changed(key)
                result["code"] = "answer_saved"
            elif kind == "create":
                if len(self.store.get("phone.shared", {})) >= 500:
                    raise Refused(409, "too_many_chats")
                new = self.store.create(chat.project, chat.model, title=content.strip())
                self.share(self.store.chat(new), True)
                self.host.refresh_nav()
                result.update(code="chat_created", createdConversationID=new)
            result["status"] = "accepted"
        except Refused as ex:
            result.update(status="rejected", code=ex.code)
        except Exception:
            result.update(status="unknown", code="delivery_unconfirmed")
        with db:
            db.execute("UPDATE mobile_commands SET receipt=? WHERE id=?", (encode(result), uid))
        return result

    def handle(self, method, url, auth, body):
        if not self.active or self.host.closing:
            raise Refused(503, "connection_off")
        if method == "POST" and url == "/v1/pair":
            return self.enroll(body)
        device = self.authenticate(auth)
        if method == "GET":
            if url == "/v1/status":
                status = dict(version=1, name="Proto-Mind", status="connected")
                if self.store.get("phone.devices", {}).get(device, {}).get("duck") is True:
                    status["duck"] = True
                return 200, status
            if url.startswith("/v1/duck?"):
                return self.duck_feed(url, device)
            if url == "/v1/chats":
                shared = self.store.get("phone.shared", {})
                chats = [self.listing(chat) for chat in self.store.chats() if self.visible(chat, shared)]
                return 200, dict(version=1, chats=chats)
            m = re.fullmatch(r"/v1/chats/([A-Fa-f0-9-]+)(?:\?before=([A-Fa-f0-9-]+))?", url)
            if m:
                return 200, self.transcript(self.chat(_uuid(m[1])), m[2])
            m = re.fullmatch(r"/v1/chats/([A-Fa-f0-9-]+)/messages/([A-Fa-f0-9-]+)\?part=([0-9]+)", url)
            if m:
                return 200, self.part(_uuid(m[1]), _uuid(m[2]), int(m[3]))
            m = re.fullmatch(r"/v1/commands/([A-Fa-f0-9-]+)", url)
            if m:
                return 200, self.receipt(device, _uuid(m[1]))
        elif url == "/v1/commands":
            return 200, self.execute(device, body)
        raise Refused(404, "not_found")
