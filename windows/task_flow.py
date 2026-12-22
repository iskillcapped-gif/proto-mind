"""Per-chat controls. Store queued text, never a standing right to execute it."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import time
from uuid import uuid4

from PySide6.QtCore import QTimer

from proto_mind.native_bridge import describe_input
from windows.language import t
from windows.storage import Model, encode


def task_text(value):
    text = value.strip()
    if not text or len(text) > 20000 or "\0" in text or text.startswith("/"):
        raise ValueError(t("Queue a regular text message.", "В очередь можно добавить обычный текст."))
    description = describe_input(text)
    if any(description.get(k) for k in ("blocked", "operator", "requires_confirmation")):
        raise ValueError(t("Send this command manually.", "Отправьте эту команду вручную."))
    return text


def turn_ref(chat, row):
    if not row or chat.model.provider != "codex" or row["chat"] != chat.id:
        return None
    model = Model(**json.loads(row["model"]))
    mode = json.loads(row["detail"]).get("access_mode")
    if (
        model.provider != "codex"
        or model.account != chat.model.account
        or mode not in ("chat", "project", "full_access")
    ):
        return None
    ref = dict(conversation_id=chat.id, run_id=row["turn"], mode=mode)
    if chat.workspace:
        ref["workspace_root"] = chat.workspace
    return ref


def exhausted(goal):
    return goal and goal["spent"] >= goal["budget"]


class TaskFlow:
    def __init__(self, tasks):
        self.tasks = tasks
        self.store = tasks.store
        self.leases = {}
        self.projects = {}
        self.maintenance = {}
        self.outputs = {}

    def scope(self, chat):
        api = self.store.get("api_connections", {}).get(chat.model.connection, {})
        return (
            self.store.generation(chat.id),
            chat.model,
            chat.workspace,
            self.mode(chat),
            encode(api),
            encode(self.store.get("acp_connections", {}).get(chat.model.connection, {}))
            if chat.model.provider == "acp" else "",
            self.store.get("home.control", True) if chat.id == self.store.home_id() else False,
            self.store.get("consent", False),
        )

    def mode(self, chat):
        if chat.full:
            return "full_access"
        if (
            chat.model.provider == "codex"
            and chat.workspace
            and not chat.archived
            and self.projects.get(chat.id) == self.store.generation(chat.id)
        ):
            return "project"
        return "chat"

    def project(self, key, enabled):
        chat = self.store.chat(key)
        if key in self.tasks.running or key in self.maintenance or chat.archived:
            raise ValueError(t("Wait for this task to finish.", "Дождитесь окончания задачи."))
        if enabled:
            if chat.model.provider != "codex" or not chat.workspace or not self.store.get("consent"):
                raise ValueError(t("Choose Codex and a project first.", "Выберите Codex и папку проекта."))
            self.store.verify_project(chat.project)
        self.store.update(key, full=False)
        self.pause(key)
        self.projects.pop(key, None)
        if enabled:
            self.projects[key] = self.store.generation(key)
        self.tasks.changed.emit(key)

    def queue(self, key):
        return self.store.get("queue." + key, [])

    def pause(self, key):
        self.leases.pop(key, None)

    def armed(self, chat):
        lease = self.leases.get(chat.id)
        if not lease:
            return False
        if lease[0] != self.scope(chat):
            self.pause(chat.id)
            return False
        return True

    def enqueue(self, key, text):
        chat, run = self.store.chat(key), self.tasks.running.get(key)
        if (
            not run
            or run.stopping
            or run.done
            or chat.archived
            or chat.attachments
            or self.store.get("plan." + key)
            or run.ancestors
            or chat != self.store.chat(key)
            or run.scope != self.scope(chat)
            or run.mode != self.mode(chat)
        ):
            raise ValueError(
                t("Queue plain text for the current chat.", "Добавьте текст для текущего чата без вложений.")
            )
        row = {"id": str(uuid4()), "text": task_text(text)}
        if self.store.get("reply_draft." + key, False):
            row["reply"] = True
        queue = self.queue(key)
        if len(queue) >= 32:
            raise ValueError(t("Queue is full.", "Очередь заполнена."))
        with self.store.db:
            self.store.db.execute(
                "INSERT OR REPLACE INTO prefs VALUES(?,?)", ("queue." + key, encode([*queue, row]))
            )
            if self.store.db.execute("UPDATE chats SET draft='' WHERE id=? AND draft=?", (key, text)).rowcount:
                self.store.db.execute("DELETE FROM prefs WHERE key=?", ("reply_draft." + key,))
        if not queue:
            self.leases[key] = (run.scope, run.flow.get("proof"))
        self.tasks.changed.emit(key)

    def edit(self, key, original, *, move=0, text=None, remove=False):
        rows = self.queue(key)
        if original not in rows:
            raise ValueError(t("This task has changed.", "Задача уже изменилась."))
        i = rows.index(original)
        if remove:
            rows.pop(i)
        elif text is not None:
            rows[i] = dict(original, text=task_text(text))
        elif abs(move) == 1 and 0 <= i + move < len(rows):
            rows[i], rows[i + move] = rows[i + move], rows[i]
        self.store.set("queue." + key, rows)
        if not rows:
            self.pause(key)
        self.tasks.changed.emit(key)

    def resume(self, key):
        chat, run = self.store.chat(key), self.tasks.running.get(key)
        if (
            chat.archived
            or not self.queue(key)
            or key in self.maintenance
            or exhausted(self.goal(chat))
            or run
            and (run.stopping or run.done or run.scope != self.scope(chat) or run.mode != self.mode(chat))
        ):
            raise ValueError(t("Check this chat’s access and goal.", "Проверьте режим доступа и цель чата."))
        self.leases[key] = (self.scope(chat), run.flow.get("proof") if run else None)
        if not run:
            self.launch(key)
        else:
            self.tasks.changed.emit(key)

    def launch(self, key):
        if self.tasks.finished or key not in self.leases:
            return
        try:
            chat, rows = self.store.chat(key), self.queue(key)
            if (
                not rows
                or chat.archived
                or key in self.maintenance
                or key in self.tasks.running
                or not self.armed(chat)
                or exhausted(self.goal(chat))
            ):
                self.pause(key)
                self.tasks.changed.emit(key)
                return
            self.tasks.start(key, task_text(rows[0]["text"]), preserve=True, queued=rows[0])
        except (KeyError, ValueError, RuntimeError, OSError, sqlite3.Error) as exc:
            self.pause(key)
            self.tasks.warning.emit(key, str(exc))
            self.tasks.changed.emit(key)

    def advance(self, run, success):
        key = run.chat.id
        if key not in self.leases:
            return
        proof = run.flow.get("proof")
        queue = self.queue(key)
        if (
            not success
            or run.stopping
            or run.flow.get("update_unconfirmed")
            or run.scope != self.leases[key][0]
            or not queue
            or run.chat.model.provider in ("codex", "claude")
            and not proof
        ):
            self.pause(key)
            return
        self.leases[key] = (run.scope, proof)
        run.flow["next_after_receipts"] = (self.leases[key], queue[0])
        self.after_receipts(run)

    def update_settled(self, run, confirmed):
        key = run.chat.id
        if not confirmed:
            run.flow["update_unconfirmed"] = True
            waiting = run.flow.pop("next_after_receipts", None)
            if self.tasks.running.get(key) is run or (waiting and self.leases.get(key) is waiting[0]):
                self.pause(key)
            return
        self.after_receipts(run)

    def after_receipts(self, run):
        # The process reply, live controls and steer replies use separate RPCs.
        # Whichever finishes last may schedule this exact queue head only once.
        if run.pending or run.flow.get("pending"):
            return
        waiting = run.flow.pop("next_after_receipts", None)
        if not waiting:
            return
        lease, head = waiting
        key = run.chat.id

        def launch_if_current():
            if self.tasks.finished or self.leases.get(key) is not lease or key in self.tasks.running:
                return
            if self.queue(key)[:1] != [head]:
                self.pause(key)
                self.tasks.changed.emit(key)
                return
            self.launch(key)

        QTimer.singleShot(0, launch_if_current)

    def goal(self, chat):
        data = self.store.get("goal." + chat.id)
        if (
            data
            and chat.model.provider == "codex"
            and data["account"] == chat.model.account
            and data["ref"]["mode"] == self.mode(chat)
        ):
            return data

    def goal_progress(self, run):
        goal = self.goal(run.chat)
        if (
            run.goal
            and goal
            and run.goal["ref"] == goal["ref"]
            and run.goal["objective"] == goal["objective"]
        ):
            tokens = run.flow.get("usage", {}).get("turn_tokens", 0)
            if type(tokens) is not int or tokens <= 0:
                self.pause(run.chat.id)
                return dict(goal, paused=True)
            spent = run.goal["spent"] + tokens
            paused = spent >= goal["budget"] or run.stopping or run.unsaved[0] != "complete"
            if paused:
                self.pause(run.chat.id)
            return dict(
                goal,
                spent=spent,
                paused=paused,
                seconds=run.goal["seconds"] + int(time.monotonic() - run.start),
            )

    def latest(self, chat):
        rows = self.store.db.execute(
            """SELECT t.id AS turn,t.model,t.detail,t.chat FROM turns t
               WHERE t.chat=? AND (t.status='complete' OR json_extract(t.detail,'$.recovered')=1)
               AND json_extract(t.detail,'$.access_mode')=? AND json_extract(t.model,'$.provider')='codex'
               AND json_extract(t.model,'$.account')=? ORDER BY t.rowid DESC LIMIT 1""",
            (chat.id, self.mode(chat), chat.model.account),
        )
        row = rows.fetchone()
        if row and (ref := turn_ref(chat, row)):
            return ref, json.loads(row["detail"]).get("codex_context")
        return None, None

    def event(self, run, e):
        if run.chat.id != e.get("conversation_id"):
            return
        name = e["event"]
        if name == "queue_owner" and run.chat.model.provider == "claude":
            run.flow["proof"] = e.get("account_ref")
        if run.chat.model.provider != "codex":
            return
        if name == "codex_controls" and e.get("run_id") == run.turn and e.get("mode") == run.mode:
            run.flow.update(
                features=e.get("capabilities", []), models=e.get("models", []), proof=e.get("account_ref")
            )
        elif name == "codex_context":
            run.flow["usage"] = e["usage"]
        elif name == "codex_approval" and run.mode == "project":
            run.flow["approval"] = e
        elif name == "codex_approval_closed":
            run.flow.pop("approval", None)
        elif name == "codex_rerouted":
            run.flow["rerouted"] = e["model"]

    def live(self, run, action, callback, **values):
        key = run.chat.id
        if (
            run is not self.tasks.running.get(key)
            or run.done
            or run.stopping
            or not run.steering
            or action != "approval"
            and action not in run.flow.get("features", [])
            or action in run.flow.get("pending", set())
        ):
            raise ValueError(t("This action is no longer available.", "Действие уже недоступно."))
        if action in ("ask", "switch") and not self.store.get("consent"):
            raise ValueError(t("Cloud processing is off.", "Облачная обработка отключена."))
        token, generation = run.steering, self.store.generation(key)
        pending = run.flow.setdefault("pending", set())
        pending.add(action)

        def done(data, err):
            pending.discard(action)
            if run is self.tasks.running.get(key) and run.steering == token and not err:
                if action == "switch" and data.get("status") == "applied":
                    from windows.language import effort_name

                    display = next(
                        (
                            item["name"]
                            for item in run.flow.get("models", [])
                            if item.get("id") == data["model"] and item.get("name")
                        ),
                        data["model"],
                    )
                    run.flow["applied"] = (display + " " + effort_name(data["effort"])).strip()
                    run.flow.pop("rerouted", None)
                if action == "terminals":
                    run.flow["terminals"] = data
            if action == "ask" and not err and not self.tasks.finished:
                if run.stopping or self.store.generation(key) != generation or not self.store.get("consent"):
                    err = {"message": t("Task or account changed.", "Задача или аккаунт изменились.")}
                    data = None
                else:
                    answer = data["text"] + ("\n…" if data.get("truncated") else "")
                    self.outputs[key] = (action, answer, generation)
            self.after_receipts(run)
            self.tasks.changed.emit(key)
            callback(data, err)

        try:
            run.pipe.request(
                "codex_live",
                dict(
                    values,
                    action=action,
                    request_id=run.turn,
                    token=token,
                    conversation_id=key,
                    action_id=str(uuid4()),
                    cloud_consent=self.store.get("consent", False),
                ),
                done,
            )
        except Exception:
            pending.discard(action)
            raise
        self.tasks.changed.emit(key)

    def cancel(self, key):
        if entry := self.maintenance.get(key):
            entry[0].request("cancel", {"request_id": entry[1]}, lambda *_: None)

    def manage(self, key, action, ref, callback, **values):
        chat = self.store.chat(key)
        if (
            chat.model.provider != "codex"
            or chat.archived
            or key in self.tasks.running
            or key in self.maintenance
        ):
            raise ValueError(t("Select an idle Codex chat.", "Выберите свободный чат Codex."))
        self.store.verify_project(chat.project)
        params = {
            "action": action,
            "cloud_consent": self.store.get("consent", False),
            "model": chat.model.model,
            **values,
        }
        if action == "review":
            if not chat.workspace:
                raise ValueError(t("Select a Git project.", "Выберите Git-проект."))
            params["workspace_root"] = chat.workspace
        else:
            if not ref or ref["conversation_id"] != key or ref.get("workspace_root", "") != chat.workspace:
                raise ValueError(t("No matching Codex message.", "Нет подходящего сообщения Codex."))
            params.update(ref)
        request, generation = str(uuid4()), self.store.generation(key)
        pipe = self.tasks._bridge(key, chat.model.account)
        if pipe.pending:
            raise ValueError(t("Wait for the previous action.", "Дождитесь предыдущего действия."))
        self.maintenance[key] = (pipe, request, action)

        def done(data, err):
            self.maintenance.pop(key, None)
            try:
                if not err:
                    current = self.store.chat(key)
                    if (
                        self.store.generation(key) != generation
                        or current.model != chat.model
                        or current.archived
                    ):
                        raise ValueError(
                            t("Chat changed during this operation.", "Во время операции чат изменился.")
                        )
                    if action != "review" and any(
                        data.get(k) != ref[k] for k in ("conversation_id", "mode", "run_id")
                    ):
                        raise ValueError("Unexpected Codex receipt.")
                    if action == "recover" and data.get("status") == "recovered":
                        self.store.recover_answer(current, ref, data)
                    elif action == "review":
                        self.outputs[key] = (action, data["text"], generation)
                    elif action == "compact" and data.get("status") == "compacted":
                        with self.store.db:
                            self.store.db.execute(
                                "UPDATE turns SET detail=json_set(json_remove(detail,'$.codex_context'),'$.codex_compacted',1) WHERE chat=? AND id=?",
                                (key, ref["run_id"]),
                            )
                    elif action == "goal_set":
                        goal = data["goal"]
                        self.store.set(
                            "goal." + key,
                            dict(
                                ref=ref,
                                account=chat.model.account,
                                objective=goal["objective"],
                                budget=goal["budget"],
                                paused=False,
                                spent=0,
                                seconds=0,
                            ),
                        )
                    elif action == "goal_clear":
                        self.store.set("goal." + key, None)
            except (KeyError, ValueError, OSError, sqlite3.Error, TypeError) as exc:
                err = {"message": str(exc)}
            self.tasks.changed.emit(key)
            callback(data, err)

        try:
            pipe.request("codex_manage", params, done, key=request)
        except Exception:
            self.maintenance.pop(key, None)
            raise
        self.tasks.changed.emit(key)

    def fork(self, key, ref, isolated, callback):
        parent = self.store.chat(key)

        def created(data, err):
            if err:
                callback(None, err)
                return
            try:
                if self.store.chat(key).model != parent.model:
                    raise ValueError("Restore the source account.")
                project = self.store.project(Path(data["path"])) if isolated else parent.project
                new = self.store.create(project, parent.model)
                self.store.set(
                    "branch." + new,
                    dict(ref=ref, account=parent.model.account, title=parent.title, isolated=isolated),
                )
            except (KeyError, OSError, ValueError, sqlite3.Error) as exc:
                callback(None, {"message": str(exc)})
                return
            callback(new, None)

        def verified(data, err):
            if err or data.get("status") != "completed":
                callback(None, err or {"message": t("No complete turn.", "Ход не завершён.")})
            elif isolated:
                self.tasks.service("workspace_worktree", {"workspace_root": parent.workspace}, created)
            else:
                created(None, None)

        self.manage(key, "branch", ref, verified)
