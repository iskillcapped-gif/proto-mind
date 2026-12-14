"""In-memory, one-shot opt-in after a real Claude rate-limit receipt."""

from __future__ import annotations

import json
import math
import time
from dataclasses import asdict, dataclass
from datetime import datetime

from PySide6.QtCore import QObject, QTimer

from windows.language import t


def interruption_label():
    return t(
        "Claude reached its usage limit. Check any changes already made. You can continue the same task when the limit renews.",
        "Лимит Claude исчерпан. Проверьте уже сделанные изменения. После сброса можно продолжить ту же задачу.",
    )


def when(stamp):
    value = datetime.fromtimestamp(stamp)
    return value.strftime("%H:%M" if value.date() == datetime.now().date() else "%d.%m  %H:%M")


def is_time(value):
    return type(value) in (int, float) and math.isfinite(value) and 0 < value < time.time() + 9 * 86400


@dataclass
class Ticket:
    turn: str
    account: str
    after: float
    policy: tuple
    checking: bool = False


class Renewals(QObject):
    def __init__(self, tasks):
        super().__init__(tasks)
        self.tasks, self.store = tasks, tasks.store
        self.pending = {}
        self.timer = QTimer(self, interval=5000)
        self.timer.timeout.connect(self.poll)
        tasks.started.connect(self.cancel)
        self.closed = False

    def policy(self, chat):
        return (
            self.store.generation(chat.id),
            chat.model,
            chat.full,
            chat.workspace,
            chat.project,
            *(self.store.get(k, False) for k in ("recall", "skills", "screen_tools", "consent")),
        )

    def receipt(self, key, turn):
        if self.closed or key in self.tasks.running or not self.store.get("consent", False):
            return
        chat = self.store.chat(key)
        if chat.archived or chat.model.provider != "claude":
            return
        row = self.store.db.execute(
            """SELECT t.* FROM messages m JOIN turns t ON m.turn=t.id
         WHERE m.chat=? ORDER BY m.seq DESC LIMIT 1""",
            (key,),
        ).fetchone()
        if (
            not row
            or row["id"] != turn
            or row["status"] != "failed"
            or json.loads(row["model"]) != asdict(chat.model)
            or bool(row["full"]) != chat.full
        ):
            return
        detail = json.loads(row["detail"])
        stamp, account = detail.get("resets_at"), detail.get("claude_account")
        if is_time(stamp) and isinstance(account, str) and len(account) == 64:
            return Ticket(turn, account, stamp + 60, self.policy(chat))

    def label(self, key, turn):
        ticket = self.pending.get(key)
        if ticket and ticket.turn == turn:
            return (
                t("Cancel check", "Отменить проверку")
                if ticket.checking
                else t("Cancel continuation", "Отменить продолжение") + "  ·  " + when(ticket.after)
            )
        ticket = self.receipt(key, turn)
        if ticket:
            return (
                t("Continue after reset", "Продолжить после сброса") + "  ·  " + when(ticket.after)
                if ticket.after > time.time()
                else t("Check limit and continue", "Проверить лимит и продолжить")
            )
        return ""

    def toggle(self, key, turn):
        if key in self.pending:
            return self.cancel(key)
        ticket = self.receipt(key, turn)
        if not ticket:
            return
        self.store.verify_project(self.store.chat(key).project)
        self.pending[key] = ticket
        self.timer.start()
        self.tasks.changed.emit(key)
        self.poll()

    def cancel(self, key):
        if self.pending.pop(key, None) is not None:
            self.tasks.changed.emit(key)
        if not self.pending:
            self.timer.stop()

    def close(self):
        self.timer.stop()
        self.closed = True
        self.pending.clear()

    def authorized(self, key, ticket):
        if self.pending.get(key) is not ticket or self.closed:
            return False
        try:
            fresh = self.receipt(key, ticket.turn)
            if fresh and ticket.account == fresh.account and ticket.policy == fresh.policy:
                self.store.verify_project(self.store.chat(key).project)
                return True
        except (OSError, KeyError, ValueError):
            pass
        self.cancel(key)
        self.tasks.warning.emit(
            key,
            t(
                "Task settings changed. Confirm continuation again.",
                "Настройки задачи изменились. Подтвердите продолжение заново.",
            ),
        )
        return False

    def poll(self):
        for key, ticket in list(self.pending.items()):
            if not self.authorized(key, ticket) or ticket.checking or time.time() < ticket.after:
                continue
            ticket.checking = True
            self.tasks.changed.emit(key)
            self.tasks.service(
                "claude_metadata", {}, lambda data, err, k=key, r=ticket: self.checked(k, r, data, err)
            )

    def checked(self, key, ticket, data, error):
        if not self.authorized(key, ticket):
            return
        if error or not data or not data.get("connected") or data.get("account_ref") != ticket.account:
            self.cancel(key)
            self.tasks.warning.emit(
                key,
                t(
                    "Could not verify the original Claude account. No message sent.",
                    "Не удалось подтвердить исходный аккаунт Claude. Сообщение не отправлено.",
                ),
            )
            return
        now = time.time()
        blocked = [w for w in data.get("windows", []) if w.get("remaining_percent") == 0]
        later = max(
            (w["resets_at"] for w in blocked if is_time(w.get("resets_at")) and w["resets_at"] > now),
            default=0,
        )
        if later:
            ticket.checking = False
            ticket.after = later + 60
            self.tasks.changed.emit(key)
            return
        self.cancel(key)
        if blocked:
            self.tasks.warning.emit(
                key,
                t(
                    "Claude still reports no remaining usage. Check limits.",
                    "У Claude всё ещё нет доступного лимита. Проверьте остаток.",
                ),
            )
            return
        try:
            # Consume the ticket before the one and only message dispatch. An
            # error or uncertain outcome never reschedules this request.
            self.tasks.start(
                key,
                t("Continue where you left off.", "Продолжай с того места, где остановился."),
                preserve=True,
                expected_claude_account=ticket.account,
            )
        except (ValueError, RuntimeError, OSError) as exc:
            self.tasks.warning.emit(key, str(exc))
