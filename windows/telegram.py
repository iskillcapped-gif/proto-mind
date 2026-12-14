"""Optional Telegram bot transport. Independent from both Telegram Web and PM Remote."""

from __future__ import annotations

import hmac
import json
import re
import secrets
import time
from collections import deque

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkProxy, QNetworkRequest

from windows.language import t
from windows.remote import seal
from windows.storage import encode


def permitted_update(item, now, started):
    record = item.get("message")
    if not isinstance(record, dict):
        return None
    person = record.get("from")
    chat = record.get("chat")
    if not isinstance(person, dict) or not isinstance(chat, dict):
        return None
    uid = person.get("id")
    date = record.get("date")
    content = record.get("text")
    if (
        type(uid) != int
        or uid <= 0
        or type(chat.get("id")) != int
        or chat.get("id") != uid
        or chat.get("type") != "private"
        or person.get("is_bot") is not False
        or record.keys()
        & {
            "forward_origin",
            "sender_chat",
            "forward_date",
            "via_bot",
            "is_automatic_forward",
            "business_connection_id",
        }
        or type(date) != int
        or date < max(started, now - 600)
        or date > now + 60
        or not isinstance(content, str)
        or not content.strip()
        or "\0" in content
        or len(content) > 20_000
    ):
        return None
    return (
        uid,
        (" ".join(str(person.get(k, "")) for k in ("first_name", "last_name"))).strip()[:100],
        content.strip(),
    )


def token_valid(value):
    return re.fullmatch(r"[0-9]{5,20}:[a-zA-Z0-9_-]{20,200}", value) is not None


def help_text():
    return t(
        "/tasks · Shared chats\n/use 1 · Choose a chat\n/new title · New chat\n/status · Last reply\n/stop · Stop current task\n\nSend a message to start a task or add a correction.",
        "/tasks · Доступные чаты\n/use 1 · Выбрать чат\n/new название · Создать чат\n/status · Последний ответ\n/stop · Остановить задачу\n\nОбычное сообщение запускает задачу или добавляет уточнение.",
    )


class BotHTTP(QObject):
    """One explicit instance per session. Never put a secret-bearing URL in diagnostics."""

    def __init__(self, parent, token):
        super().__init__(parent)
        if not token_valid(token):
            raise ValueError(t("Check the bot token.", "Проверьте токен бота."))
        self.token = token
        self.manager = QNetworkAccessManager(self)
        self.manager.setProxy(QNetworkProxy(QNetworkProxy.NoProxy))
        self.open = set()

    def call(self, method, data, cb):
        if method not in ("getMe", "getWebhookInfo", "getUpdates", "sendMessage"):
            raise ValueError("method")
        req = QNetworkRequest(QUrl("https://api.telegram.org/bot" + self.token + "/" + method))
        req.setHeader(QNetworkRequest.ContentTypeHeader, "application/json")
        req.setTransferTimeout(42000)
        req.setAttribute(QNetworkRequest.RedirectPolicyAttribute, QNetworkRequest.ManualRedirectPolicy)
        for name in (
            QNetworkRequest.CookieLoadControlAttribute,
            QNetworkRequest.CookieSaveControlAttribute,
            QNetworkRequest.AuthenticationReuseAttribute,
        ):
            req.setAttribute(name, QNetworkRequest.Manual)
        reply = self.manager.post(req, encode(data).encode())
        reply.setReadBufferSize(2_000_001)
        self.open.add(reply)
        buffer = bytearray()

        def read():
            buffer.extend(bytes(reply.readAll()))
            if len(buffer) > 2_000_000 and not reply.isFinished():
                reply.abort()

        def done():
            if reply not in self.open:
                return
            self.open.remove(reply)
            read()
            obj = None
            if reply.attribute(QNetworkRequest.HttpStatusCodeAttribute) == 200 and len(buffer) <= 2_000_000:
                try:
                    res = json.loads(buffer)
                    if isinstance(res, dict) and res.get("ok") is True:
                        obj = res.get("result")
                except (ValueError, RecursionError):
                    pass
            reply.deleteLater()
            cb(obj)

        reply.readyRead.connect(read)
        reply.finished.connect(done)
        QTimer.singleShot(48_000, reply, reply.abort)

    def close(self):
        inflight, self.open = self.open, set()
        for r in inflight:
            r.abort()
        self.token = ""
        self.deleteLater()


class Telegram(QObject):
    changed = Signal()

    def __init__(self, host):
        super().__init__(host)
        self.host, self.store, self.tasks = host, host.store, host.tasks
        self.http = None
        self.state = "off"
        self.epoch = 0
        self.error = ""
        self.code = ""
        self.expires = 0
        self.peer_request = None
        self.queue = deque()
        self.sending = False
        self.watching = {}
        self.began = 0
        self.poll_timer = QTimer(self, singleShot=True)
        self.poll_timer.timeout.connect(self.poll)
        self.queue_timer = QTimer(self, singleShot=True)
        self.queue_timer.timeout.connect(self.send_next)
        self.tasks.completed.connect(self.completed)

    @property
    def active(self):
        return self.state == "connected"

    def set_token(self, value):
        if value and not token_valid(value):
            raise ValueError(t("Invalid Telegram bot token.", "Проверьте токен Telegram-бота."))
        self.stop()
        self.forget()
        if value:
            self.tasks.vault.put("telegram", value)
        else:
            self.tasks.vault.delete("telegram")
        self.changed.emit()

    def forget(self):
        self.stop()
        self.store.set("bot", {})
        self.changed.emit()

    def basic(self):
        return self.store.get("bot", {})

    def save(self, **fields):
        self.store.set("bot", {**self.basic(), **fields})
        self.changed.emit()

    def stop(self, reason=""):
        self.state = "off"
        self.poll_timer.stop()
        self.queue_timer.stop()
        self.epoch += 1
        if self.http:
            self.http.close()
        self.http = None
        self.code = ""
        self.peer_request = None
        self.queue.clear()
        self.watching.clear()
        self.sending = False
        self.error = reason
        self.changed.emit()

    def start(self):
        self.stop()
        self.http = BotHTTP(self, self.tasks.vault.read("telegram"))
        self.state = "checking"
        self.changed.emit()

        def connected(info):
            if (
                not isinstance(info, dict)
                or info.get("is_bot") is not True
                or type(info.get("id")) != int
                or not re.fullmatch(r"[A-Za-z0-9_]{4,64}", str(info.get("username", "")))
            ):
                return self.failure()

            def hook(result):
                if not isinstance(result, dict):
                    return self.failure()
                if result.get("url") != "":
                    return self.stop(
                        t(
                            "This bot is connected to another service. Use a dedicated bot.",
                            "Бот привязан к другому сервису. Выберите отдельного бота.",
                        )
                    )
                if self.basic().get("id") != info["id"]:
                    self.store.set("bot", {})
                self.began = int(time.time())
                self.state = "connected"
                self.save(id=info["id"], username=info["username"])
                if not self.basic().get("peer"):
                    self.begin_pairing()
                self.poll_timer.start(10)

            self.http.call("getWebhookInfo", {}, hook)

        self.http.call("getMe", {}, connected)

    def failure(self):
        self.stop(
            t(
                "Telegram connection stopped. Check the token, connection and other bot clients.",
                "Связь с Telegram остановлена. Проверьте токен, сеть и другие подключения бота.",
            )
        )

    def begin_pairing(self):
        if not self.active:
            return
        self.code = secrets.token_hex(16)
        self.expires = time.time() + 600
        self.peer_request = None
        self.changed.emit()

    def approve(self, uid):
        if (
            not self.active
            or not self.peer_request
            or self.peer_request["id"] != uid
            or self.expires <= time.time()
        ):
            raise ValueError(t("This pairing request expired.", "Запрос на привязку истёк."))
        new = self.peer_request
        self.peer_request = None
        self.code = ""
        self.began = int(time.time()) + 1
        self.save(peer=new)

    def poll(self):
        if not self.active:
            return
        epoch = self.epoch

        def done(items):
            if epoch != self.epoch:
                return
            if not isinstance(items, list) or len(items) > 50:
                return self.failure()
            try:
                for item in items:
                    if not self.active:
                        return
                    self.consume(item)
            except Exception:
                return self.failure()
            if self.active:
                self.poll_timer.start(400 if items else 1000)

        self.http.call(
            "getUpdates",
            dict(offset=self.basic().get("offset", 0), timeout=25, limit=50, allowed_updates=["message"]),
            done,
        )

    def share(self, chat, enabled):
        state = self.basic()
        shared = state.get("shared", {})
        selected = state.get("selected")
        if enabled:
            if (
                self.store.chat(chat.id) != chat
                or chat.archived
                or len(shared) >= 64
                and chat.id not in shared
            ):
                raise ValueError(
                    t("Check the chat and the 64-chat limit.", "Проверьте чат и ограничение в 64 чата.")
                )
            shared[chat.id] = seal(self.store, chat)
            selected = selected or chat.id
        else:
            shared.pop(chat.id, None)
            self.watching.pop(chat.id, None)
            if selected == chat.id:
                selected = None
        self.save(shared=shared, selected=selected)

    def allowed(self, key):
        mark = self.basic().get("shared", {}).get(key)
        if not mark:
            return False
        try:
            chat = self.store.chat(key)
        except KeyError:
            return False
        return not chat.archived and mark == seal(self.store, chat)

    def consume(self, item):
        if not self.active or not isinstance(item, dict):
            return
        state = self.basic()
        number = item.get("update_id")
        if type(number) != int or not state.get("offset", 0) <= number < 2**63 - 1:
            return
        # Persist before acting so no accepted message is replayed on reconnect.
        self.store.set("bot", dict(state, offset=number + 1))
        message = permitted_update(item, time.time(), self.began)
        if not message:
            return
        uid, name, value = message
        peer = state.get("peer")
        if not peer:
            if (
                not self.peer_request
                and self.code
                and self.expires > time.time()
                and hmac.compare_digest(value.encode(), ("/start pm_" + self.code).encode())
            ):
                self.peer_request = dict(id=uid, name=name)
                self.code = ""
                self.changed.emit()
            return
        if uid != peer["id"]:
            return
        try:
            self.command(value)
        except Exception:
            self.reply(
                t(
                    "Check the chat or task in PM. Nothing was retried.",
                    "Проверьте чат и задачу в ПМ. Повторной отправки не было.",
                )
            )

    def command(self, value):
        parts = value.split(None, 1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""
        state = self.basic()
        key = state.get("selected")
        ids = list(state.get("shared", {}))
        if cmd in ("/help", "/start"):
            return self.reply(help_text())
        if cmd == "/tasks":
            lines = []
            seen = []
            for i, uid in enumerate(ids, 1):
                if self.allowed(uid):
                    seen.append(uid)
                    title = self.store.chat(uid).title.replace("\n", " ")[:120]
                    lines.append(f"{i}. " + ("→ " if uid == key else "") + title)
            return self.reply(
                "\n".join(lines) or t("Share chats in PM settings.", "Выберите чаты в настройках ПМ."),
                tuple(seen),
            )
        if cmd == "/use" and arg.isdecimal() and 0 < int(arg) <= len(ids):
            key = ids[int(arg) - 1]
            if self.allowed(key):
                self.save(selected=key)
                return self.reply("→ " + self.store.chat(key).title, (key,))
        if not key or not self.allowed(key):
            return self.reply(
                t("Select a shared chat using /tasks and /use 1.", "Выберите чат через /tasks и /use 1.")
            )
        chat = self.store.chat(key)
        run = self.tasks.running.get(key)
        if cmd == "/new":
            if len(ids) >= 64 or len(arg) > 160 or "\n" in arg:
                raise ValueError("title")
            new = self.store.create(chat.project, chat.model, title=arg or t("New chat", "Новый чат"))
            self.share(self.store.chat(new), True)
            self.save(selected=new)
            self.host.refresh_nav()
            return self.reply(
                t("New chat ready. Full access is off.", "Новый чат готов. Полный доступ выключен."), (new,)
            )
        if cmd == "/status" and not arg:
            if run:
                return self.reply(t("Working…", "Работаю…"), (key,))
            return self.summary(key)
        if cmd == "/stop" and not arg and run:
            self.tasks.stop(key)
            return self.reply(t("Stop requested.", "Остановка запрошена."), (key,))
        if cmd.startswith("/"):
            return self.reply(help_text())
        if run:
            if run.done or run.stopping or run.chat.full and not chat.full:
                raise ValueError("task")
            self.tasks.steer(key, value, preserve=True)
            self.watching[key] = run.turn
            return self.reply(t("Update queued.", "Уточнение в очереди."), (key,))
        epoch = self.epoch
        turn = self.tasks.start(
            key,
            value,
            preserve=True,
            chat_only=not chat.full,
            authorized=lambda: self.active and self.epoch == epoch and self.allowed(key),
        )
        self.watching[key] = turn
        self.reply(t("Task accepted.", "Задача принята."), (key,))

    def summary(self, key, turn=None):
        last = self.store.db.execute(
            """SELECT m.text,m.turn,m.role,t.status FROM messages m
                  JOIN turns t ON m.turn=t.id WHERE m.chat=? ORDER BY m.seq DESC LIMIT 1""",
            (key,),
        ).fetchone()
        if not last:
            return self.reply(t("No replies yet.", "Ответов пока нет."), (key,))
        if turn and turn != last["turn"]:
            return
        if last["role"] == "assistant" and last["status"] == "complete":
            self.reply(self.store.chat(key).title + "\n\n" + last["text"], (key,))
        else:
            self.reply(t("Review this task on the PC.", "Проверьте эту задачу на ПК."), (key,))

    def completed(self, key, turn, status):
        if self.active and self.watching.get(key) == turn:
            self.watching.pop(key, None)
            if self.allowed(key):
                self.summary(key, turn)

    def reply(self, content, keys=()):
        if not self.active or len(self.queue) > 32:
            return
        self.queue.append((content, keys))
        self.send_next()

    def send_next(self):
        if not self.active or self.sending or not self.queue:
            return
        content, keys = self.queue.popleft()
        peer = self.basic().get("peer")
        if not peer or any(not self.allowed(k) for k in keys):
            return self.queue_timer.start(10)
        self.sending = True

        def sent(data):
            self.sending = False
            if not isinstance(data, dict):
                self.error = t(
                    "Message delivery uncertain. Check Telegram before sending again.",
                    "Доставка не подтверждена. Проверьте Telegram перед повтором.",
                )
                self.changed.emit()
            self.queue_timer.start(1100)

        self.http.call(
            "sendMessage",
            dict(
                chat_id=peer["id"],
                text=content[:3800] + ("…" if len(content) > 3800 else ""),
                link_preview_options={"is_disabled": True},
            ),
            sent,
        )
