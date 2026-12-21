"""Exercise the desktop coordinator in a disposable profile. No live model calls."""
import os
from pathlib import Path
import tempfile
import time
import unittest
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLineEdit

from windows.design import Sheet
from windows.home import children, has_control
from windows.shell import Desktop
from windows.storage import Model, Profile, Store
from windows.tests.qt_lifetime import dispose
from windows.tests.test_task_flow import Inert
from windows.tests.test_tasks import steer_receipt, until


class HomeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.profile = Profile(self.root / "state")
        self.profile.prepare()
        self.store = Store(self.profile)
        self.addCleanup(self.store.close)
        self.store.set("consent", True)
        self.store.set("default_model", {"provider": "mock"})
        self.w = Desktop(self.store, testing=True)
        self.tasks = self.w.tasks
        self.normal_factory = self.tasks.factory
        self.tasks.factory = Inert
        self.w.start()
        self.other = self.w.active_chat()
        self.store.update(self.other, draft="Keep my original draft")
        self.assertFalse(self.store.home_id())
        self.w.open_home()
        self.key = self.store.home_id()
        self.store.update(self.key, model=Model())
        self.w.chat_changed(self.key)
        self.assertEqual(self.key, self.w.active_chat())

    def tearDown(self):
        for run in list(self.tasks.running.values()):
            if isinstance(run.pipe, Inert):
                run.pipe.pending.pop(run.turn)(None, {"message": "Cancelled test"})
        for pipe in self.tasks.bridges.values():
            if isinstance(pipe, Inert):
                pipe.pending.clear()
        until(lambda: not self.tasks.busy)
        self.w.close()
        dispose(self.w)

    def start(self, **kwargs):
        self.tasks.start(self.key, "Manage this project", **kwargs)
        self.run = self.tasks.running[self.key]
        self.assertEqual(self.run.pipe.requests[-1][0], "process")
        return self.run.pipe.requests[-1][1]

    def command(self, name, *, allow=True, pending=False, **args):
        run = self.run
        key = str(uuid4())
        run.pipe.progress.emit(dict(event="workspace_tool", name=name, arguments=args, request_id=run.turn,
                                    conversation_id=self.key, call_id=key, expires_at=time.time()+60))
        if pending:
            return self.w.router.calls[key]
        method, data, _ = run.pipe.requests[-1]
        self.assertEqual(method, "workspace_tool_result")
        self.assertEqual(data["call_id"], key)
        self.assertEqual(data["success"], allow, data["error"])
        return data["result"]

    def test_action_preview_floats_without_resizing_the_transcript(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtGui import QImage
        from PySide6.QtTest import QTest
        from windows.action_preview import Observation

        self.w.resize(1200, 780)
        self.w.show()
        self.start()
        chat = self.w.active_view()
        view = chat.view.viewport()
        until(lambda: view.isVisible() and view.width() > 320)
        QApplication.processEvents()
        before = view.size()
        image = QImage(1024, 640, QImage.Format_RGB32)
        image.fill(0xff14466c)
        preview = chat.preview
        for source in ("tab", "screen"):
            self.tasks.show_preview(self.run, Observation(source, "Test", "inspect", image))
            until(lambda: preview.isVisible() and preview.picture.isVisible())
            self.assertIs(preview.parentWidget(), view)
            self.assertEqual(view.size(), before)
            self.assertTrue(view.rect().contains(preview.geometry()))
            self.assertLess(preview.width(), before.width())
            self.assertLess(preview.height(), before.height() / 2)
            self.assertFalse(preview.geometry().contains(QPoint(12, preview.y() + 24)))
            self.assertGreater(preview.y(), 8)
            initial = preview.pos()
            place = QPoint(18, 14)
            QTest.mousePress(preview, Qt.LeftButton, pos=place)
            QTest.mouseMove(preview, place + QPoint(-65, -56))
            QTest.mouseRelease(preview, Qt.LeftButton, pos=place)
            self.assertLess(preview.x(), initial.x())
            self.assertLess(preview.y(), initial.y())
            preview.zoom.click()
            QApplication.processEvents()
            self.assertTrue(view.rect().contains(preview.geometry()))
            self.assertEqual(view.size(), before)
            preview.fold.click()
            self.assertFalse(preview.picture.isVisible())
            self.assertEqual(view.size(), before)
            preview.fold.click()
            preview.zoom.click()
            self.tasks.show_preview(self.run, None)
            self.assertTrue(preview.isHidden())
            self.assertEqual(view.size(), before)

    def test_messenger_tabs_are_private_and_sends_are_single_use(self):
        from unittest.mock import patch
        from PySide6.QtCore import QUrl
        from windows.browser import Browser, GuardedPage, SITES

        self.tasks.start(self.key, "Send Alex a greeting in each messenger")
        self.run = self.tasks.running[self.key]
        markup = Path(__file__).with_name("messenger_fixture.html").read_text("utf-8")

        def offline(page, url):
            self.assertIn(url, (SITES["WhatsApp"], SITES["Telegram"]))
            page.home.hide()
            page.view.show()
            page.engine.setHtml(markup, QUrl(url))

        def query(page, script):
            done = []
            page.engine.runJavaScript(script, 0, done.append)
            until(lambda: done)
            return done[0]

        def command(name, allow=True, **args):
            key = str(uuid4())
            self.run.pipe.progress.emit(dict(event="workspace_tool", name=name, arguments=args,
                                        request_id=self.run.turn, conversation_id=self.key,
                                        call_id=key, expires_at=time.time()+45))
            def reply():
                return next((d for operation,d,_ in self.run.pipe.requests
                             if operation == "workspace_tool_result" and d["call_id"] == key), None)
            until(reply)
            data = reply()
            self.assertEqual(data["success"], allow, data["error"])
            return data["result"] if allow else data["error"]

        main = self.w.panes[0].chat.key
        self.w.toggle_cube()
        # setHtml uses a data: navigation. Allow only the inline test document,
        # never a real network navigation, in these disposable WebEngine views.
        with (patch.object(Browser, "go", offline),
              patch.object(GuardedPage, "acceptNavigationRequest", lambda _,url,*args: url.scheme() in ("data","about"))):
            for slot, service in [(1, "whatsapp"), (2, "telegram")]:
                item = command("pm_open_messenger", number=slot, service=service)
                self.assertTrue(item["opened"])
                self.assertFalse(item["reused"])
                self.assertNotIn("Alex", str(item))
                pane = self.w.panes[slot]
                page = pane.current
                until(lambda: not page.loading and not page.engine.url().isEmpty(),timeout=8)
                self.assertFalse(page.owner or page.share)
                self.assertEqual(page.service.lower(), service)
                self.assertEqual(self.w.panes[0].chat.key, main)
                self.assertTrue(pane.isVisible())
                again = command("pm_open_messenger", number=slot, service=service)
                self.assertTrue(again["reused"])
                self.assertIs(pane.current, page)
                command("pm_messenger_chats", messenger_id=item["messenger_id"], query="", allow=False)
                address = dict(messenger_id=again["messenger_id"])
                chats = command("pm_messenger_chats", query="", **address)
                self.assertEqual([row["name"] for row in chats["chats"]], ["Alex","Robin","Kim","Kim"])
                self.assertNotIn("coffee", str(chats))
                err = command("pm_messenger_read", chat="Kim", limit=1, allow=False, **address)
                self.assertIn("ambiguous_recipient", err)
                selected = command("pm_messenger_read", chat="Alex", limit=2, **address)
                self.assertEqual(selected["recipient"], "Alex")
                self.assertEqual([m["direction"] for m in selected["messages"]], ["outgoing","incoming"])
                self.assertNotIn("Unrelated private",str(selected))
                self.assertIn("untrusted",selected["notice"])
                self.assertEqual(query(page,"outgoing"), 0)
                text = "Привет, Alex! 💙"
                sending = dict(**address, recipient="Alex", text=text, dialog_id=selected["dialog_id"])
                command("pm_messenger_send", request_quote="send a secret", allow=False, **sending)
                self.assertEqual(query(page,"outgoing"), 0)
                reply = command("pm_messenger_send",request_quote="Send Alex",**sending)
                self.assertEqual(reply["status"],"outgoing_visible")
                self.assertFalse(reply["delivery_confirmed"])
                self.assertEqual(query(page,"outgoing"),1)
                command("pm_messenger_send",request_quote="Send Alex",allow=False,**sending)
                self.assertEqual(query(page,"outgoing"),1)
                blank = command("pm_messenger_read",chat="Alex",limit=0,**address)
                self.assertNotIn("messages",blank)
                query(page,"document.getElementById('editable-message-text').textContent='My draft';true")
                blocked = command("pm_messenger_send",request_quote="Send Alex", recipient="Alex",
                                  text="Different",dialog_id=blank["dialog_id"],allow=False,**address)
                self.assertIn("existing_draft", blocked)
                self.assertEqual(query(page,"document.getElementById('editable-message-text').textContent"),"My draft")
                query(page,"document.getElementById('editable-message-text').replaceChildren();true")
                fresh = command("pm_messenger_read",chat="Alex",limit=0,**address)
                query(page,"enterChat('Robin');true")
                changed = command("pm_messenger_send",request_quote="Send Alex", recipient="Alex",text="Late",
                                  dialog_id=fresh["dialog_id"],allow=False,**address)
                self.assertIn("recipient_changed",changed)
                self.assertEqual(query(page,"outgoing"),1)
                if service == "whatsapp":
                    self.assertEqual(query(page, "window.writes"), 1)
                    query(page, "window.reviseTo='I changed my mind';true")
                    target = command("pm_messenger_read", chat="Alex", limit=0, **address)
                    edited = command("pm_messenger_send", request_quote="Send Alex", recipient="Alex",
                                     text="One more", dialog_id=target["dialog_id"], allow=False, **address)
                    self.assertIn("draft_changed", edited)
                    self.assertEqual(query(page, "messageBox.innerText"), "I changed my mind")
                    query(page, "window.reviseTo=null;messageBox.replaceChildren();window.changeChat=true;true")
                    target = command("pm_messenger_read", chat=None, limit=0, **address)
                    changed = command("pm_messenger_send", request_quote="Send Alex", recipient="Alex",
                                      text="Changed chat", dialog_id=target["dialog_id"], allow=False, **address)
                    self.assertIn("recipient_changed", changed)
                    self.assertEqual(query(page, "outgoing"), 1)
                    self.assertEqual(query(page, "window.writes"), 3)
                    query(page, "window.changeChat=false;messageBox.replaceChildren();enterChat('Alex');"
                                "deliveredRow('Thanks','ack');window.rowMode='ack';true")
                    self.run.steering = str(uuid4())
                    correction = "Yes, send the reply to Alex now"
                    self.tasks.steer(self.key, correction)
                    method, fields, request = self.run.pipe.requests[-1]
                    self.assertEqual(method, "steer")
                    current = command("pm_messenger_read", chat=None, limit=0, **address)
                    self.assertFalse(current["draft_present"])
                    send = dict(**address, dialog_id=current["dialog_id"], recipient="Alex",text="Thanks",
                                request_quote=correction)
                    command("pm_messenger_send", allow=False, **send)
                    self.run.pipe.pending.pop(request)(steer_receipt(fields), None)
                    confirmed = command("pm_messenger_send", **send)
                    self.assertTrue(confirmed["delivery_confirmed"])
                    self.assertNotIn("messages", confirmed)
                    self.assertEqual(query(page, "outgoing"), 2)
                    query(page, "window.rowMode='quote';true")
                    current = command("pm_messenger_read", chat=None, limit=0, **address)
                    sent = command("pm_messenger_send", recipient="Alex", text="Next reply",
                                   request_quote="Send Alex", dialog_id=current["dialog_id"], **address)
                    self.assertFalse(sent["delivery_confirmed"])
                    self.assertEqual(query(page, "outgoing"), 3)
                found = command("pm_messenger_chats",query="Нина",**address)
                self.assertEqual([row["name"] for row in found["chats"]], ["Нина"])
                if service == "telegram":
                    # No delivery evidence survives a switch just after the click.
                    query(page, "window.uncertain=true;enterChat('Alex');"
                                "document.querySelector('.controls button').addEventListener('click',()=>enterChat('Robin'));true")
                    selected = command("pm_messenger_read",chat=None,limit=0,**address)
                    unconfirmed = command("pm_messenger_send",request_quote="Send Alex",recipient="Alex",
                                          text="Signal",dialog_id=selected["dialog_id"],allow=False,**address)
                    self.assertIn("unknown",unconfirmed)
                    self.assertTrue(self.run.messenger_turn.uncertain)
                    query(page,"enterChat('Alex');true")
                    retry = command("pm_messenger_read",chat=None,limit=0,**address)
                    command("pm_messenger_send",request_quote="Send Alex",recipient="Alex",
                            text="Signal again",dialog_id=retry["dialog_id"],allow=False,**address)
                    self.assertEqual(query(page,"outgoing"),2)
                pane.show_page(pane.chat)
                command("pm_messenger_read",chat=None,limit=1,allow=False,**address)
        self.assertEqual(self.store.chat(self.other).draft,"Keep my original draft")

    def test_pin_rename_new_thread_and_reopen(self):
        panel = self.w.active_view().home
        panel.rename_sheet(self.key)
        dialog = panel.header.findChild(Sheet)
        dialog.findChild(QLineEdit).setText("  Orion   💙 ")
        dialog.acceptButton.click()
        self.assertEqual(self.store.chat(self.key).title, "Orion 💙")
        with self.assertRaises(ValueError):
            self.store.update(self.key, archived=True)
        panel.new_thread()
        dialog = next(d for d in panel.header.findChildren(Sheet) if d.isVisible())
        dialog.findChild(QLineEdit).setText("A planned project")
        dialog.acceptButton.click()
        target, = children(self.store)
        self.assertEqual(self.w.panes[1].chat.key, target)
        self.assertEqual(self.store.chat(target).title, "A planned project")
        self.assertFalse(has_control(self.store, self.store.chat(target)))
        self.w.open_home()
        self.assertEqual(self.store.home_id(), self.key)
        self.assertIn(target, {c.id for c in self.store.chats()})
        self.assertEqual(self.store.chat(self.other).draft, "Keep my original draft")
        self.assertFalse(self.tasks.running)

    def test_control_restricted_routes_and_stale_grants(self):
        args = self.start()
        self.assertTrue(args["pm_control"])
        self.assertTrue(self.run.restricted)
        self.assertEqual(args["access_mode"], "chat")
        self.command("pm_browser_open", allow=False, url="https://example.org")
        self.command("pm_manage_task", action="rename", conversation_id=self.key, run_id=None, title="Atlas")
        self.assertEqual(self.command("pm_overview")["name"], "Atlas")
        self.assertFalse(self.command("pm_list_automations")["automations"])
        self.command("pm_side_window", number=2, visible=True)
        self.assertTrue(self.w.panes[2].shown)
        self.command("pm_side_window", number=2, visible=False)
        urls = self.command("pm_model_routes")["routes"]
        route = next(r for r in urls if r["provider"] == "claude")
        self.command("pm_create_thread", title="Draft", route_id="other", project_path=None, allow=False)
        self.command("pm_create_thread", title="Draft", route_id=route["route_id"],
                     project_path=str(self.root), allow=False)
        self.assertFalse(children(self.store))
        dest = self.command("pm_create_thread", title="Draft", route_id=route["route_id"], project_path=None)
        key = dest["conversation_id"]
        self.assertEqual(self.store.chat(key).model, Model("claude"))
        self.assertFalse(self.store.chat(key).full)
        placed = self.command("pm_place_thread", number=2, conversation_id=key)
        self.assertEqual(self.w.panes[2].chat.key, key)
        self.assertEqual(placed["conversation_id"], key)
        self.assertEqual(self.w.panes[0].chat.key, self.key)
        call = self.command("pm_send_task_message", conversation_id=key, text="Please read it", pending=True)
        self.store.set("home.control", False)
        call.window.acceptButton.click()
        self.assertFalse(self.run.pipe.requests[-1][1]["success"])
        self.assertFalse(self.store.chat(key).has_messages)
        self.command("pm_list_tasks", allow=False)

    def test_two_api_threads_round_trip_through_both_bridges(self):
        """Two local SSE servers, real desktop, review sheet, task worker and coordinator."""
        from windows.fixture import page
        from unittest.mock import Mock

        calls, work = [], []

        def worker(replies, url):
            work.append(replies)
            return "Independent result 4711"

        def plan(replies, url):
            calls.append(replies)
            if not replies:
                return "overview", {}
            if len(replies) == 1:
                return "model_routes", {}
            if len(replies) == 2:
                chosen = next(r for r in replies[1]["routes"] if r["model"] == "local-worker")
                return "create_thread", dict(title="E2E", project_path=None, route_id=chosen["route_id"])
            target = replies[2]["conversation_id"]
            if len(replies) == 3:
                return "send_task_message", dict(conversation_id=target, text="Read the brief")
            if len(replies) == 4:
                return "wait_task", dict(conversation_id=target)
            return "Reviewed " + replies[-1]["answer"]

        with page(plan) as home, page(worker) as second:
            self.tasks.factory = self.normal_factory
            self.tasks.vault = Mock()
            self.tasks.vault.read.return_value = "fixture-token"
            self.store.set("api_connections", {
                "test": dict(endpoint=home + "v1", format="chat_completions", tools=True,
                             name="Test controller", models=["local-home"]),
                "review": dict(endpoint=second + "v1", format="chat_completions", tools=False,
                               name="Test worker", models=["local-worker"]),
            })
            self.store.update(self.key, model=Model("api", "local-home", connection="test"))
            self.w.chat_changed(self.key)
            self.tasks.start(self.key, "Delegate the review and tell me what it says.")
            until(lambda: any(c.window for c in self.w.router.calls.values()) or not self.tasks.busy)
            approval = next((c for c in self.w.router.calls.values() if c.window), None)
            self.assertIsNotNone(approval, self.store.messages(self.key)[-1]["text"])
            self.assertEqual(work, [])
            key, = children(self.store)
            self.assertEqual(self.store.chat(key).model.connection, "review")
            self.assertFalse(self.store.chat(key).has_messages)
            approval.window.acceptButton.click()
            self.w.open_chat(self.other)
            until(lambda: not self.tasks.busy)
            self.assertEqual(self.store.messages(self.key)[-1]["text"], "Reviewed Independent result 4711")
            self.assertEqual(work, [[]])
            self.assertEqual(self.store.messages(key)[0]["text"], "Read the brief")
            self.assertEqual(self.store.messages(key)[-1]["text"], "Independent result 4711")
            self.assertEqual(self.store.chat(self.other).draft, "Keep my original draft")
            output = calls[-1]
            self.assertEqual(output[0]["id"], self.key)
            self.assertEqual(output[3]["status"], "accepted")
            self.assertFalse(output[3]["completed"])
            self.assertEqual(output[4]["status"], "complete")
            self.assertNotIn("fixture-token", str(output))

    def test_delegation_preserves_both_drafts_and_reports_real_result(self):
        self.start()
        self.store.update(self.key, draft="My next question")
        key = self.command("pm_create_task", title="Worker", project_path=None)["conversation_id"]
        self.store.update(key, model=Model("mock"), draft="Unsent text")
        self.tasks.factory = self.normal_factory
        request = self.command("pm_send_task_message", conversation_id=key, text="Read the brief", pending=True)
        self.assertFalse(self.store.chat(key).has_messages)
        request.window.acceptButton.click()
        receipt = self.run.pipe.requests[-1][1]["result"]
        self.assertFalse(receipt["completed"])
        self.assertEqual(receipt["status"], "accepted")
        self.assertFalse(self.tasks.running[key].control)
        self.assertFalse(self.tasks.running[key].chat.full)
        self.assertTrue(self.command("pm_overview")["running"])
        self.w.open_chat(self.other)
        until(lambda: key not in self.tasks.running)
        result = self.command("pm_task_status", conversation_id=key)
        self.assertEqual(result["status"], "complete")
        self.assertTrue(result["answer"])
        self.assertEqual(self.store.chat(key).draft, "Unsent text")
        self.assertEqual(self.store.chat(self.key).draft, "My next question")
        self.assertEqual(self.store.chat(self.other).draft, "Keep my original draft")
        self.assertEqual(self.store.messages(key)[0]["text"], "Read the brief")

    def test_report_uses_two_ids_and_never_discloses_password_or_path(self):
        job, old, new = (str(uuid4()) for _ in range(3))
        report = dict(id=old, text="first", code="", state="success", file="private", time=4, more=False)
        self.w.automations.records[job] = dict(id=job, enabled=False, unread=True, next=None,
            spec={"title": "Test", "schedule": {}, "secret": "separate"}, runs=[dict(report, id=new, text="second"), report])
        self.start()
        self.assertEqual(self.command("pm_list_automations")["automations"][0]["last_run_id"], new)
        read = self.command("pm_run_report", job_id=job, run_id=old)
        self.assertEqual(read["text"], "first")
        self.assertNotIn("file", read)
        self.assertNotIn("spec", read)
        self.command("pm_run_report", job_id=job, run_id=str(uuid4()), allow=False)
        self.command("pm_run_report", job_id=old, run_id=new, allow=False)

    def test_exact_stop_and_late_actions(self):
        self.start()
        dest = self.command("pm_create_task", title="Second", project_path=None)["conversation_id"]
        turn = self.tasks.start(dest, "Local test")
        self.command("pm_manage_task", action="stop", conversation_id=dest, run_id="expired",
                     title=None, allow=False)
        self.assertFalse(self.tasks.running[dest].stopping)
        reply = self.command("pm_manage_task", action="stop", conversation_id=dest, run_id=turn, title=None)
        self.assertTrue(reply["stop_requested"])
        self.assertFalse(reply["completed"])
        self.assertTrue(self.tasks.running[dest].stopping)
        self.assertFalse(self.run.stopping)

    def test_routes_use_only_local_metadata_and_invalidate_late_answers(self):
        self.start()
        self.tasks.service("models", {}, lambda *_: None)
        service = self.tasks.services[""]
        service.finish({"models": [{"id": "sample-main"}, {"id": "test@example.invalid"}]})
        self.tasks.service("claude_metadata", {}, lambda *_: None)
        service.finish({"connected": True, "models": [{"id": "sample-review"}]})
        self.store.set("acp_connections", {"fixture": {"name": "Demo", "metadata": {"models": [{"id": "sample-agent"}]}}})
        rows = self.command("pm_model_routes")["routes"]
        choices = {row["model"]: row["provider"] for row in rows}
        self.assertEqual(choices["sample-main"], "codex")
        self.assertEqual(choices["sample-review"], "claude")
        self.assertEqual(choices["sample-agent"], "acp")
        self.assertNotIn("@", str(choices))
        self.assertEqual(len(service.requests), 2)
        self.tasks.service("models", {}, lambda *_: None)
        self.tasks.forget_models("codex", "")
        service.finish({"models": [{"id": "stale-after-logout"}]})
        refreshed = self.command("pm_model_routes")["routes"]
        self.assertNotIn("sample-main", str(refreshed))
        self.assertNotIn("stale-after-logout", str(refreshed))
        self.assertEqual(len(service.requests), 3)

    def test_replayed_call_cannot_spawn_twice(self):
        self.start()
        event = dict(event="workspace_tool", name="pm_create_task", arguments=dict(title="No doubles", project_path=None),
                     request_id=self.run.turn, conversation_id=self.key, call_id=str(uuid4()), expires_at=time.time()+60)
        self.run.pipe.progress.emit(event)
        self.assertTrue(self.run.pipe.requests[-1][1]["success"])
        self.run.pipe.progress.emit(event)
        self.assertEqual(len(children(self.store)), 1)
        self.assertEqual(len([r for r in self.run.pipe.requests if r[0] == "workspace_tool_result"]), 1)

    def test_paired_messenger_command_preserves_draft_and_scope(self):
        from windows.chat_activity import activity_text
        self.store.update(self.key,full=True,draft="Unsent desktop text")
        grant=[True]
        self.tasks.start(self.key,"Use the first side window",preserve=True,authorized=lambda:grant[0],
                         from_paired_device=True)
        self.run=self.tasks.running[self.key]
        self.assertEqual(self.run.pipe.requests[-1][0],"agent_access")
        self.run.pipe.finish({"token":"isolated-test"})
        method,args,_=self.run.pipe.requests[-1]
        self.assertEqual(method,"process")
        self.assertTrue(args["pm_control"] and args["pm_paired_messengers"])
        self.assertNotIn("delegated_input",args)
        self.assertEqual(self.store.chat(self.key).draft,"Unsent desktop text")
        self.command("pm_overview", allow=False)
        self.assertTrue(self.run.remote_messenger_access())
        grant[0]=False
        self.assertFalse(self.run.remote_messenger_access())
        self.command("pm_open_messenger",service="whatsapp",number=1,allow=False)
        self.assertIn("18",activity_text({"entries":[{"kind":"pause","duration_ms":18000,"status":"inProgress"}]}))

    def test_background_input_does_not_gain_home_tools(self):
        args = self.start(preserve=True)
        self.assertNotIn("pm_control", args)
        self.assertFalse(self.run.control)
        self.command("pm_manage_task", action="rename", conversation_id=self.key, title="Other",
                     run_id=None, allow=False)
        self.assertNotEqual(self.store.chat(self.key).title, "Other")
