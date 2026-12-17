"""One Windows UI writer. A private PM bridge owns each scheduled check."""
from __future__ import annotations

from dataclasses import asdict
import json
from time import time

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QSystemTrayIcon
from shiboken6 import isValid

from proto_mind import automation_jobs as jobs
from proto_mind.automation_intent import parse
from proto_mind.automation_schedule import Invalid, local_signature
from proto_mind.automation_sources import digest
from windows.bridge import Bridge
from windows.language import t
from windows.storage import encode

BOOK = "automations.v1"


def password_slot(job):
    s = job.get("spec", {})
    if s.get("source") == "mail":
        return "mail." + digest(encode([job["id"], s["host"], s["target"]]))
    return ""


class Automations(QObject):
    changed = Signal()
    alert = Signal(str)

    def __init__(self, host, factory=Bridge, vault=None):
        super().__init__(host)
        self.host, self.store = host, host.store
        self.vault = vault or host.tasks.vault
        self.factory = factory
        self.records = {}
        self.book_digest = digest("")
        self.blocked = ""
        self.active = ""
        self.worker = None
        self.editors = set()
        self.retiring = set()
        self.panel = None
        self.closing = False
        self.started = False
        self.clock = QTimer(self, interval=15_000)
        self.clock.timeout.connect(self.tick)
        self.changed.connect(self.refresh)
        self.alert.connect(self.notify)

    @property
    def unread(self):
        return sum(bool(j["unread"]) for j in self.records.values())

    @property
    def enabled(self):
        return any(j["enabled"] for j in self.records.values())

    def start(self):
        if self.started or self.store.profile.guest or self.closing:
            return
        self.started = True
        try:
            raw = self.vault.read(BOOK)
            if raw or self.vault.has(BOOK):
                book = json.loads(raw)
                values = book["jobs"]
                if book["version"] != 1 or not isinstance(values, list) or len(values) > jobs.MAX_JOBS:
                    raise Invalid("invalid")
                records = {j["id"]: jobs.validated(j) for j in values}
                secrets = book["credentials"]
                slots = {slot for job in records.values() if (slot := password_slot(job))}
                if (len(records) != len(values) or not isinstance(secrets, dict)
                        or set(secrets) != slots or any(not isinstance(p, str) or not p for p in secrets.values())):
                    raise Invalid("invalid")
                self.book_digest = digest(raw)
                self.records = records
                for job in list(records.values()):
                    if job["pending"]:
                        self.control(job["id"], "recover")
        except Exception:
            self.blocked = "storage"
        self.changed.emit()
        if not self.blocked:
            self.clock.start()
            QTimer.singleShot(0, self, self.tick)

    def refresh(self):
        if self.closing or self.host.closing:
            return
        self.host.sidebar.automation_badge()
        self.host.cube.refresh()

    def notify(self, ident):
        tray = self.host.tray
        if self.closing or not tray or not self.store.get("notifications", True):
            return
        self.host.tray_automation = ident
        msg = t("Automation update. Open the run history.", "Обновление автоматизации. Откройте журнал.")
        tray.showMessage("Proto-Mind", msg, QSystemTrayIcon.Information, 6000)

    def _credentials(self):
        # The lock prevents multiple owners. Recheck our exact snapshot too, for
        # example when an external restore replaced a profile underneath the UI.
        raw = self.vault.read(BOOK)
        if digest(raw) != self.book_digest:
            raise Invalid("storage")
        return json.loads(raw)["credentials"] if raw else {}

    def _commit(self, old, new, password=""):
        if self.blocked or self.store.profile.guest or self.closing:
            raise Invalid("storage")
        key = (old or new)["id"]
        if self.records.get(key) != old or new and new["id"] != key:
            raise Invalid("stale")
        records = self.records.copy()
        if new:
            records[key] = jobs.validated(new)
        else:
            del records[key]
        if len(records) > jobs.MAX_JOBS:
            raise Invalid("capacity")
        try:
            # Publish credentials and schedule in one DPAPI envelope. A failed edit
            # must not silently rotate a credential or orphan one on disk.
            credentials = self._credentials()
            before, after = password_slot(old or {}), password_slot(new or {})
            if before and after != before:
                del credentials[before]
            if after:
                if password:
                    if len(password.encode()) > 4096 or any(c in password for c in "\0\r\n"):
                        raise Invalid("password")
                    credentials[after] = password
                elif after not in credentials:
                    raise Invalid("password")
            payload = encode(dict(version=1, jobs=list(records.values()), credentials=credentials))
            self.vault.put(BOOK, payload)
            if self.vault.read(BOOK) != payload:
                raise Invalid("storage")
            self.book_digest = digest(payload)
        except Exception as exc:
            if isinstance(exc, Invalid) and str(exc) == "password":
                raise
            self.blocked = "storage"
            self.clock.stop()
            self.changed.emit()
            raise Invalid("storage") from None
        self.records = records
        self.changed.emit()

    def _connection(self, spec):
        params = {"consent": bool(self.store.get("consent", False))}
        if spec["provider"] == "api":
            key = spec["connection"]
            conn = self.store.get("api_connections", {}).get(key)
            if conn:
                params["api"] = dict(endpoint=conn["endpoint"], format=conn["format"],
                                     key=self.vault.read("api." + key))
        if spec.get("account") and (spec["account"] in self.store.get("hidden_accounts", [])
                                    or spec["account"] not in self.store.get("accounts", {})):
            raise Invalid("account")
        return params

    def save(self, prior, spec, password, callback, *, valid=lambda: True):
        if self.blocked or self.store.profile.guest:
            return callback(None, "storage")
        if prior and (self.records.get(prior["id"]) != prior or self.active == prior["id"]):
            return callback(None, "stale")
        try:
            spec = jobs.specification(spec)
            params = dict(op="save", job=prior, spec=spec, **self._connection(spec))
            bridge = self.factory(self.store.profile, spec["account"], self)
            self.editors.add(bridge)
        except Invalid as exc:
            return callback(None, str(exc))
        except Exception:
            return callback(None, "storage")

        def ready(data, error):
            self.editors.discard(bridge)
            self._retire(bridge)
            if self.closing or not valid():
                return
            if error or not data or "job" not in data:
                return callback(None, (data or {}).get("error", "invalid"))
            job = data["job"]
            try:
                if prior and (self.records.get(prior["id"]) != prior or self.active == prior["id"]):
                    raise Invalid("stale")
                verified = self._connection(spec)
                if verified["consent"] != params["consent"] or verified.get("api") != params.get("api"):
                    raise Invalid("consent")
                self._commit(prior, job, password)
            except Invalid as exc:
                return callback(None, str(exc))
            except Exception:
                return callback(None, "storage")
            callback(job, "")

        try:
            bridge.request("automation", params, ready)
        except Exception:
            ready(None, True)

    def control(self, key, command):
        old = self.records[key]
        if key == self.active and command != "stop":
            raise Invalid("busy")
        if command == "delete":
            self._commit(old, None)
            return
        result = jobs.control(jobs.validated(old), command, int(time()))
        self._commit(old, result["job"])
        if result.get("signal"):
            self.alert.emit(key)

    def tick(self):
        if self.active or self.closing or self.blocked or self.host.closing or self.host.maintenance:
            return
        now = int(time())
        for j in list(self.records.values()):
            if j["enabled"] and not j["pending"] and j["location"] != local_signature(now):
                try:
                    self.control(j["id"], "travel")
                except Exception:
                    return
        ready = [job for job in self.records.values() if job["enabled"] and not job["pending"]
                 and job["next"] and job["next"] <= now]
        if ready:
            self.start_run(min(ready, key=lambda j: j["next"])["id"])

    def start_run(self, key, manual=False):
        if self.active or self.blocked or self.closing or self.host.maintenance:
            raise Invalid("busy")
        job = self.records[key]
        if job["pending"]:
            raise Invalid("busy")
        self.worker = self.factory(self.store.profile, job["spec"]["account"], self)
        self.active = key
        self.changed.emit()
        self._step(self.worker, job, "begin", manual)

    def _step(self, bridge, job, op, manual):
        spec = job["spec"]

        def finish(data, error):
            if self.closing or self.worker is not bridge:
                return
            if error or not data or "job" not in data:
                return self._abort(job, (data or {}).get("error", "connection"))
            next_job = data["job"]
            try:
                self._commit(job, next_job)
            except Exception:
                self._done()
                return
            if next_job["pending"]:
                self._step(bridge, next_job, "probe" if op == "begin" else "execute", manual)
            else:
                if data.get("signal"):
                    self.alert.emit(job["id"])
                self._done()

        try:
            params = {"op": op, "job": job, "manual": manual}
            if op == "probe":
                params["consent"] = bool(self.store.get("consent", False))
                if slot := password_slot(job):
                    params["password"] = self._credentials()[slot]
            if op == "execute":
                params.update(self._connection(spec))
            bridge.request("automation", params, finish)
        except Invalid as exc:
            self._abort(job, str(exc))
        except Exception:
            self._abort(job, "connection")

    def _abort(self, job, code):
        if job["pending"]:
            try:
                failed = jobs.failed(jobs.validated(job), int(time()), code,
                                     uncertain=job["pending"]["state"] == "working")
                self._commit(job, failed["job"])
                self.alert.emit(job["id"])
            except Exception:
                self.blocked = "storage"
        elif code != "early":
            # Before the first durable claim no source or provider has been called.
            self.blocked = "connection"
            self.clock.stop()
        self._done()

    def _retire(self, bridge):
        # QProcess may still be draining after the last RPC reply. Keep it
        # reachable for a synchronous shutdown if the desktop exits right away.
        self.retiring.add(bridge)
        bridge.destroyed.connect(lambda *_: self.retiring.discard(bridge))
        bridge.dispose()

    def _done(self):
        old, self.worker, self.active = self.worker, None, ""
        if old:
            self._retire(old)
        self.changed.emit()
        if not self.closing and not self.blocked:
            QTimer.singleShot(50, self, self.tick)

    def stop(self):
        if self.active:
            job = self.records[self.active]
            try:
                if job["pending"]:
                    self.control(self.active, "stop")
                elif job["enabled"]:
                    self._commit(job, jobs.control(jobs.validated(job), "pause", int(time()))["job"])
            finally:
                self._done()

    def shutdown(self):
        self.closing = True
        self.clock.stop()
        for bridge in (*self.editors, *self.retiring, self.worker):
            if bridge and isValid(bridge):
                bridge.shutdown()
        self.editors.clear()
        self.retiring.clear()

    def show(self, parent=None, focus=""):
        from windows.automation_view import AutomationCenter

        if self.panel is None or not isValid(self.panel) or not self.panel.isVisible():
            self.panel = AutomationCenter(parent or self.host, self)
            self.panel.show()
        if focus and focus in self.records:
            self.panel.history(focus)
        self.panel.raise_()
        self.panel.activateWindow()
        return self.panel

    def propose(self, key, message, parent=None, *, voice=False, force=False):
        draft = parse(message, int(time()))
        if not draft and not force:
            return False
        if self.store.profile.guest or self.blocked:
            self.host.toast(t("Open a regular profile with working storage first.",
                              "Сначала откройте обычный профиль с доступным хранилищем."), parent)
            return True
        chat = self.store.chat(key)
        preset = {**asdict(chat.model), "project": chat.workspace or "", **draft}
        if not draft:
            preset.update(instruction=message, title=message[:58])
        if draft.get("reminder") or chat.model.provider in ("mock", "acp"):
            preset["provider"] = "none"

        def saved():
            if not voice and self.store.chat(key).draft.strip() == message:
                self.store.update(key, draft="")
                self.host.chat_changed(key)

        panel = self.show(parent)

        def original():
            # Only the untouched original chat may send its own composer contents.
            if (not isValid(parent) or parent.key != key or self.store.chat(key) != chat
                    or key in self.host.tasks.running or self.closing):
                self.host.toast(t("The chat changed. Check the draft before sending.",
                                  "Чат изменился. Проверьте черновик перед отправкой."), panel)
                return
            panel.editor.reject()
            panel.reject()
            parent.send(detect_schedule=False)

        allow_chat = (not voice and not force and not message.startswith("/") and chat.draft.strip() == message
                      and getattr(parent, "key", None) == key and hasattr(parent, "send"))
        panel.edit(None, preset, saved, original if allow_chat else None)
        return True
