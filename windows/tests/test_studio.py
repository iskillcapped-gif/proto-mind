"""The packaged Qt editor, native channel and real private bridge, offline only."""

import os
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEventLoop, Qt
from PySide6.QtWidgets import QApplication, QPushButton

from windows import language
from windows.shell import Desktop
from windows.storage import Model, Profile, Store
from windows.studio import storyboard
from windows.tests.qt_lifetime import dispose

DRAFT = (
    "Intro\n"
    + chr(96) * 3
    + 'pm-media\n{"items":[{"kind":"music","prompt":"Test <script>flag()</script>"}]}\n'
    + chr(96) * 3
)


class StudioWindow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not QApplication.instance():
            QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory(prefix="PM Studio ")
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
        self.service = self.host.studio
        self.addCleanup(language.use, language.current)
        language.use("ru")

    def close(self):
        for sheet in list(self.host.studio.tabs.values()):
            sheet.close()
        self.host.close()
        dispose(self.host)

    def wait(self, condition):
        end = time.monotonic() + 15
        while time.monotonic() < end:
            self.app.processEvents(QEventLoop.AllEvents, 25)
            if condition():
                return
            time.sleep(0.01)
        self.fail("Studio timeout")

    def js(self, source):
        result = []
        self.sheet.surface.page.runJavaScript(source, 0, result.append)
        self.wait(lambda: result)
        return result[0]

    def open(self, **kwargs):
        self.service.open(self.chat, self.key, **kwargs)
        self.sheet = self.service.editors[self.key]
        self.wait(lambda: self.key in self.service.drafts)
        self.wait(
            lambda: self.js(
                "typeof loaded!='undefined' && loaded && !!window.studioHost"
            )
        )

    def test_real_launcher_and_independent_side_studio_tabs(self):
        main, first, second = self.host.panes
        self.host.show_side(1, True)
        button = first.pages["home"].findChild(QPushButton, "studioLaunch")
        self.assertIsNotNone(button)
        button.click()
        self.sheet = one = first.current
        self.assertIs(one, self.service.tabs[self.key, 1])
        self.assertFalse(one.isWindow())
        self.assertTrue(first.full)
        self.wait(lambda: self.js("typeof loaded!=='undefined' && loaded"))
        self.assertEqual(self.js("page"), "home")
        self.assertEqual(self.js("document.querySelectorAll('[data-tool]').length"), 6)
        self.js("""
            document.querySelector('[data-tool=music]').click()
            const area=document.querySelector('textarea')
            area.value='First song'
            area.dispatchEvent(new Event('input',{bubbles:true}))
        """)
        self.wait(lambda: "First song" in str(self.service.desks.get(one.desk)))
        self.assertIs(first.new_page("studio"), one)
        self.assertEqual(self.js("page"), "music")
        self.sheet = two = second.new_page("studio")
        self.wait(lambda: self.js("typeof loaded!=='undefined' && loaded"))
        self.assertTrue(second.full)
        self.assertIs(two, second.current)
        self.assertEqual(self.js("page"), "home")
        self.assertEqual(self.js("go('avatar');draft.items[0].model"), "gwm_avatar")
        self.assertEqual(self.js("go('music');draft.items[0].prompt"), "")
        self.assertEqual(len(self.service.screens(self.key)), 2)
        self.assertIs(main.new_page("studio"), two)
        self.assertIs(main.current, self.chat)
        second.remove_page(two)
        self.assertEqual(self.service.screens(self.key), [one])
        self.sheet = one
        self.assertEqual(self.js("draft.items[0].prompt"), "First song")
        self.assertFalse(self.host.tasks.busy)

    def test_avatar_order_and_separate_alternates(self):
        self.open(page="avatar")
        self.assertTrue(
            self.js("""
          (()=>{
            const tr=draft.items[0]
            tr.prompt='The first presenter';tr.voice='clara'
            selectNarration(tr,'audio')
            const alt=blank('avatar','gwm_avatar')
            alt.prompt='Second';selectNarration(alt,'audio')
            selectNarration(tr,'text')
            if(tr.prompt!=='The first presenter'||tr.voice!=='clara'||'narration' in tr)return false
            go('music')
            draft.items[0].lyrics='First verse';paint()
            document.querySelector('[data-choice=instrumental]').click()
            if('lyrics' in draft.items[0])return false
            toEditor(draft.items[0])
            document.querySelector('[data-choice=vocals]').click()
            if(draft.items[0].lyrics!=='First verse')return false
            draft.items[0].lyrics='Second verse';paint()
            document.querySelector('[data-choice=instrumental]').click()
            go('music')
            document.querySelector('[data-choice=vocals]').click()
            return draft.items[0].lyrics==='First verse'
          })()
        """)
        )
        with patch("windows.studio.ask", return_value=False) as confirm:
            self.js("go('avatar');action('review',{plan:draft})")
            self.wait(lambda: confirm.called and not self.js("busy"))
            summary = confirm.call_args.args[2]
            self.assertIn("Runway", summary)
            self.assertIn("The first presenter", summary)
            self.assertNotIn("Second", summary)
            self.assertNotIn("verse", summary)
            self.assertFalse(self.service.running)
            self.assertFalse((self.store.profile.state / "studio-v1").exists())

    def test_shared_assets_stay_in_their_chat(self):
        self.open(page="video")
        self.js("""
            const area=document.querySelector('textarea')
            area.value='A moonlit harbor'
            area.dispatchEvent(new Event('input',{bubbles:true}))
            area.focus();area.selectionStart=area.selectionEnd=3
        """)
        self.service.shared(chat="other-chat", asset={"id": "other"})
        self.service.shared(
            chat=self.key, asset={"id": "shared", "kind": "image", "name": "Moon.jpg"}
        )
        self.wait(lambda: self.js("db.assets.length===1"))
        self.assertTrue(
            self.js("""
            db.assets[0].id==='shared' && draft.items[0].prompt==='A moonlit harbor' &&
            document.activeElement===document.querySelector('textarea') &&
            document.activeElement.selectionStart===3
        """)
        )
        self.service.shared(linked=["google"], route="google")
        self.wait(lambda: self.js("!!document.querySelector('[data-action=generate]')"))
        self.assertTrue(self.js("document.activeElement.selectionStart===3"))

    def test_draft_in_real_web_channel_and_brief(self):
        self.assertEqual(storyboard(DRAFT), "Intro")
        self.assertIsNone(storyboard(DRAFT.replace("music", "file:///")))
        self.open(assistant=DRAFT)
        self.assertTrue(self.sheet.surface.profile.isOffTheRecord())
        self.assertEqual(self.js("draft.items[0].kind"), "music")
        self.assertIn("<script>", self.js("document.querySelector('textarea').value"))
        self.assertFalse(self.js("!!window.flag"))
        self.assertEqual(
            self.js("JSON.stringify(Object.keys(db.routes).sort())"),
            '["eleven","google","runway","runway_mcp","suno"]',
        )
        self.js("go('accounts');")
        self.assertEqual(self.js("document.querySelectorAll('.info .card').length"), 5)
        self.js("go('director');post('brief',{text:'Short film'})")
        self.wait(lambda: self.store.chat(self.key).draft == "🎬 Студия · Short film")
        self.assertIs(self.service.editors[self.key], self.sheet)
        self.assertIsNone(self.host.expanded)
        self.assertEqual(self.store.chat(self.key).draft, "🎬 Студия · Short film")
        self.assertNotIn(self.key, self.host.tasks.running)

    def test_api_picture_and_web_are_scoped_to_the_selected_chat(self):
        import base64
        import io
        import json

        from PySide6.QtGui import QImage

        from windows.fixture import Handler, page

        calls = []
        original = Handler.do_POST

        def capture(handler):
            body = handler.rfile.read(int(handler.headers["Content-Length"]))
            calls.append(json.loads(body))
            incoming = handler.rfile
            handler.rfile = io.BytesIO(body)
            try:
                original(handler)
            finally:
                handler.rfile = incoming

        def plan(replies, local):
            if not replies:
                return "web_read", {"url": local}
            return (
                "Private address refused" if replies[-1].get("error") else "Unexpected"
            )

        src = self.store.profile.root.parent / "private-filename.png"
        photo = QImage(6, 4, QImage.Format_RGB32)
        photo.fill(0xFF4477BB)
        self.assertTrue(photo.save(str(src)))
        with patch.object(Handler, "do_POST", capture), page(plan) as base:
            self.store.set(
                "api_connections",
                dict(
                    fixture=dict(
                        endpoint=base + "v1", format="chat_completions", tools=False
                    )
                ),
            )
            self.store.update(
                self.key, model=Model("api", "vision", connection="fixture")
            )
            self.chat.toggle_web()
            self.host.attach(self.key, self.chat, [str(src)])
            self.wait(lambda: self.store.chat(self.key).attachments)
            self.host.tasks.start(self.key, "Check")
            self.wait(lambda: not self.host.tasks.busy)
            self.assertEqual(
                self.store.messages(self.key)[-1]["text"], "Private address refused"
            )
            self.assertEqual(len(calls), 2)
            self.assertEqual(
                [c["function"]["name"] for c in calls[0]["tools"]],
                ["pm_web_search", "pm_web_read"],
            )
            image = calls[0]["messages"][-1]["content"][-1]["image_url"]["url"]
            self.assertEqual(base64.b64decode(image.split(",")[1]), src.read_bytes())
            self.assertNotIn(src.name, json.dumps(calls))
            self.chat.toggle_web()
            self.assertNotIn(self.key, self.host.tasks.web_sessions)

    def test_stopping_or_changing_credentials_blocks_a_late_authorization(self):
        self.open()
        for stop in (True, False):
            tokens = {"studio.suno": "a", "studio.google": "b"}
            with (
                patch.object(self.service.vault, "read", side_effect=tokens.get),
                patch.object(self.service, "rpc") as rpc,
                patch.object(self.sheet, "reload"),
                patch("windows.studio.ask", return_value=True),
            ):
                self.service.start(self.key, ["suno", "google"], quote={})
                self.assertIn(self.key, self.service.running)
                self.assertEqual(rpc.call_args.args[1], "renew")
                complete = rpc.call_args.args[2]
                if stop:
                    self.service.stop(self.key, self.chat)
                else:
                    tokens["studio.google"] = "replaced"
                complete({"credential": "a"})
                self.assertNotIn(self.key, self.service.running)
                self.assertFalse(self.service.credentials_busy)
                rpc.assert_called_once()
                self.assertEqual(
                    self.service.notices[self.key]["status"],
                    "stopped" if stop else "review",
                )

    def test_render_updates_preserve_text_entry(self):
        self.open(page="video")
        result = self.js("""
          (()=>{
            studioEvent({type:'live',value:{progress:10}});
            const area=document.querySelector("textarea");
            area.focus();
            area.value="Make this scene blue";
            area.dispatchEvent(new Event("input",{bubbles:true}));
            area.selectionStart=area.selectionEnd=4;
            studioEvent({type:'live',value:{progress:64}});
            return area===document.activeElement && area.selectionStart===4 &&
              document.getElementById('jobPhase').textContent.includes('64%');
          })()
        """)
        self.assertTrue(result)

    def test_retake_excludes_pending_siblings(self):
        self.open(page="video")
        result = self.js("""
            (()=>{
              const job={plan:{ratio:'16:9',items:[
                {kind:'video',prompt:'kept'}, {kind:'speech',prompt:'unconfirmed'},
                {...draft.items[0],kind:'video',prompt:'selected'}, {kind:'effect',prompt:'pending'}
              ]},steps:[{asset:'clip'}, {}, {}, {remote:'known'}]};
              openJob(job,2);
              const single=draft.items.map(x=>x.asset||x.prompt);
              openJob(job,null);
              return JSON.stringify([single,draft.items.map(x=>x.asset||x.prompt)]);
            })()
        """)
        self.assertEqual(result, '[["clip","selected"],["clip"]]')

    def test_cancel_paid_quote_and_restore(self):
        self.open(page="video")
        with patch("windows.studio.ask", return_value=False) as confirm:
            self.js(
                "draft.items[0].prompt='rough';paint();action('review',{plan:draft})"
            )
            self.wait(lambda: confirm.called)
            self.assertIn("Google", confirm.call_args.args[2])
            self.assertFalse(self.service.running)
            self.assertFalse((self.store.profile.state / "studio-v1").exists())
        self.sheet.close()
        self.open()
        self.assertEqual(self.js("draft.items[0].prompt"), "rough")

    def test_local_export_after_closing(self):
        import wave

        src = self.store.profile.root.parent / "local.wav"
        with wave.open(str(src), "wb") as stream:
            stream.setparams((1, 2, 22050, 0, "NONE", ""))
            stream.writeframes(bytes(2 * 22050))
        self.open()
        with patch(
            "windows.studio.QFileDialog.getOpenFileName", return_value=(str(src), "")
        ):
            self.js("action('pick')")
            self.wait(lambda: self.js("!!draft.items[0].asset"))
        self.assertEqual(len(self.store.chats()), 1)
        self.js("action('review',{plan:draft})")
        self.wait(lambda: self.key in self.service.running)
        self.sheet.close()
        self.wait(lambda: self.key not in self.service.running)
        self.assertEqual(self.service.notices[self.key]["status"], "ready")
        self.assertFalse(self.chat.studio_badge.frame.isHidden())
        dest = src.with_name("Result.m4a")
        with patch(
            "windows.studio.QFileDialog.getSaveFileName", return_value=(str(dest), "")
        ):
            self.chat.studio_badge.preview(True)
            self.wait(lambda: dest.exists())
        self.assertGreater(dest.stat().st_size, 80)
