"""Real offline Qt and Markdown checks. All data stays in a temporary profile."""
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from windows.inline_document import MAX_BYTES, InlineDocument, answer_parts, live_text
from windows.shell import Desktop
from windows.storage import Model, Profile, Store
from windows.tests.qt_lifetime import dispose


SAMPLE = "Intro\r\n```pm-app Счётчик\r\n<button>+1</button>\r\n```\r\nAfter"


class InlineBlocks(unittest.TestCase):
    def test_live_text_is_compact_but_not_executable(self):
        body = "Before\n```pm-app Example\n<button>+1</button>"
        self.assertIn("Preparing", live_text(body, "Preparing"))
        self.assertNotIn("<button>", live_text(body, "Preparing"))
        self.assertEqual(answer_parts(body), [body])
        nested = "````text\n" + body + "\n```\n````"
        self.assertEqual(live_text(nested, "Preparing"), nested)
        self.assertTrue(live_text(body + "\n```\nAfter", "Preparing").endswith("After"))

    def test_complete_fences_only(self):
        self.assertEqual(answer_parts(SAMPLE), ["Intro\r\n", InlineDocument("Счётчик", "<button>+1</button>"), "After"])
        self.assertIsInstance(answer_parts("~~~HTML\n<html><title>Lab</title></html>\n~~~")[0], InlineDocument)
        for value in (
            "```pm-app\n<input>", "~~~pm-app\n \n~~~", "```html\n<div>fragment</div>\n```",
            "````text\n```pm-app\n<input>\n```\n````", "```pm-app\n<input>\n~~~",
            "```pm-app\n" + "я" * (MAX_BYTES // 2 + 1) + "\n```",
        ):
            self.assertEqual(answer_parts(value), [value])

    def test_two_independent_cards_and_closed_script(self):
        payload = "</script></iframe><script>window.example=1</script>"
        first, second = answer_parts("```pm-app A\n" + payload + "\n```\n~~~pm-app B\n<input>\n~~~")
        self.assertEqual((first.title, second.title), ("A", "B"))
        self.assertNotIn(payload, first.isolated_html())
        self.assertIn('sandbox="allow-scripts"', first.isolated_html())
        self.assertNotIn("allow-same-origin", first.isolated_html())


class InlineChat(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not QApplication.instance():
            QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory(prefix="PM inline ")
        self.addCleanup(temp.cleanup)
        profile = Profile(Path(temp.name).resolve() / "temp")
        profile.prepare()
        self.store = Store(profile)
        self.addCleanup(self.store.close)
        self.store.set("default_model", dict(provider="mock"))
        self.store.set("consent", True)
        self.host = Desktop(self.store, testing=True)
        self.addCleanup(self.close)
        self.host.start()
        self.chat = self.host.active_view()
        self.key = self.chat.key

    def close(self):
        self.host.close()
        dispose(self.host)

    def wait_for(self, condition):
        end = time.monotonic() + 10
        while time.monotonic() < end:
            self.app.processEvents(QEventLoop.AllEvents, 20)
            if condition():
                return
            time.sleep(.01)
        self.fail("Preview did not become ready")

    def javascript(self, card, expression):
        page = card.surface.page
        self.wait_for(lambda: page.mainFrame().children() and not page.isLoading())
        result = []
        page.mainFrame().children()[0].runJavaScript(expression, 0, result.append)
        self.wait_for(lambda: result)
        return result[0]

    def test_demo_keeps_draft_and_releases_renderer(self):
        self.store.update(self.key, draft="keep my draft")
        self.chat.refresh(self.key)
        self.chat.show_example()
        card = self.chat.example
        self.assertTrue(card.surface.profile.isOffTheRecord())
        self.assertTrue(self.javascript(card, """
            (() => {
              const el=id=>document.getElementById(id);
              const before=el('result').getAttribute('d');
              el('frequency').value=5;
              el('frequency').dispatchEvent(new Event('input',{bubbles:true}));
              el('mix').click();
              return before!==el('result').getAttribute('d') && el('phase').disabled;
            })()
        """))
        self.assertTrue(self.javascript(card, """
            (() => {
              try { void parent.document; return false; } catch {}
              try { localStorage.setItem('key','value'); return false; } catch {}
              return window.origin==='null' && !window.RTCPeerConnection && !window.open;
            })()
        """))
        card.stop.click()
        self.assertIsNone(self.chat.example)
        self.assertIsNone(card.surface)
        self.assertEqual(self.store.messages(self.key), [])
        self.assertEqual(self.store.chat(self.key).draft, "keep my draft")
        self.assertFalse(self.host.tasks.busy)

    def test_real_answer_is_opt_in_and_retains_state_on_refresh(self):
        self.store.update(self.key, model=Model("ollama"))
        turn = self.store.begin(self.store.chat(self.key), SAMPLE)
        self.chat.refresh(self.key)
        self.assertFalse(self.chat.cards)  # The user's message is not executable.
        reply = "Intro\n```pm-app Counter\n<button onclick='this.innerText=42'>0</button>\n```\nAfter"
        self.store.finish(self.key, turn, "complete", reply)
        self.chat.refresh(self.key)
        card, = self.chat.cards.values()
        self.assertIsNone(card.surface)
        card.toggle.click()
        self.assertIn("onclick", card.code.toPlainText())
        self.assertIsNone(card.surface)
        card.toggle.click()
        card.play.click()
        self.assertEqual(self.javascript(card, "document.querySelector('button').click();document.body.innerText"), "42")
        card.expand.click()
        card.toggle.click()
        card.toggle.click()
        self.chat.last_rows = None
        self.chat.refresh(self.key)
        self.assertIs(next(iter(self.chat.cards.values())), card)
        self.assertEqual(self.javascript(card, "document.body.innerText"), "42")
        card.reset.click()
        self.assertEqual(self.javascript(card, "document.body.innerText"), "0")
        card.stop.click()
        self.assertIsNone(card.surface)
        card.play.click()
        self.chat.open(self.store.create(model=Model("mock")))
        self.assertFalse(self.chat.cards)
        self.assertIsNone(card.surface)
        self.chat.open(self.key)
        self.assertIsNone(next(iter(self.chat.cards.values())).surface)
        self.assertEqual(self.store.messages(self.key)[-1]["text"], reply)

    def test_offline_provider_round_trip_and_resource_isolation(self):
        from windows.providers import base_endpoint

        requests = []
        reply = ("Preview\n```pm-app Quantity\n"
                 "<button onclick='this.innerText=3'>1</button>\n"
                 "<img src='{origin}unexpected.png'>"
                 "<script>fetch('{origin}unexpected').catch(()=>document.body.dataset.offline='yes')</script>"
                 "\n```\nDone")

        class Fixture(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                requests.append(self.path)
                self.send_error(404)

            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append(request)
                body = reply.format(origin=origin)
                packet = {"choices": [{"delta": {"content": body}, "finish_reason": "stop"}]}
                data = ("data: " + json.dumps(packet) + "\n\ndata: [DONE]\n\n").encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
            origin = f"http://127.0.0.1:{server.server_port}/"
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                self.store.set("api_connections", {"qa": {
                    "endpoint": base_endpoint(origin + "v1/chat/completions", "chat_completions"),
                    "format": "chat_completions", "name": "Local QA", "models": ["test"], "tools": False,
                }})
                self.store.update(self.key, model=Model("api", model="test", connection="qa"))
                self.host.tasks.start(self.key, "Create an interactive quantity selector in chat")
                self.wait_for(lambda: not self.host.tasks.busy)
                row = self.store.messages(self.key)[-1]
                self.assertEqual(row["text"], reply.format(origin=origin))
                self.assertEqual(len(requests), 1)
                self.assertIn("```pm-app", requests[0]["messages"][0]["content"])
                card, = self.chat.cards.values()
                self.assertIsNone(card.surface)
                card.play.click()
                self.assertEqual(self.javascript(card, "document.body.dataset.offline"), "yes")
                self.assertEqual(self.javascript(card, "const b=document.querySelector('button');b.click();b.innerText"), "3")
                self.assertEqual(len(requests), 1)
                card.halt()
            finally:
                server.shutdown()
                thread.join(2)

    def test_clicking_a_preview_activates_docked_and_floating_panes(self):
        self.host.resize(1080, 800)
        self.host.show_side(1, True)
        pane = self.host.panes[1]
        pane.show_page(pane.chat)
        pane.chat.show_example()
        self.wait_for(lambda: pane.chat.example.isVisible())
        for target in (self.host, pane):
            if target is pane:
                self.host.undock(pane)
            QTest.qWait(80)
            self.host.focus_pane(self.host.panes[0])
            card = pane.chat.example
            position = card.mapTo(target, card.rect().center())
            QTest.mouseClick(target.windowHandle(), Qt.LeftButton, Qt.NoModifier, position)
            self.assertEqual(self.host.focus_index, 1)
        self.host.dock(pane)
        pane.chat.dismiss_example()
