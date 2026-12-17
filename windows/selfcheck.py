"""Installer smoke test. Only deterministic synthetic data and temporary local files."""

import json
import os
import sys
import time
import traceback
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop

from windows import VERSION, language
from windows.shell import Desktop
from windows.storage import Model, Profile, Store


def check_claude_session(state):
    """Exercise post-login session reads in the packaged runtime, without a real account."""
    from proto_mind.native_claude_sessions import ClaudeSessionPlan, invalidate_login

    chat = str(uuid4())
    account = {"email": "fixture@example.invalid", "authMethod": "oauth"}

    def plan(history):
        return ClaudeSessionPlan(
            state, chat, account=account, workspace=None, full_access=False, tools=False, history=history
        )

    invalidate_login(state)
    first = plan([])
    leaf = str(uuid4())
    with first.lease():
        first.complete(first.session_id, "Synthetic answer", leaf)
    transcript = state / "claude-profile" / "projects" / "fixture" / (first.session_id + ".jsonl")
    transcript.parent.mkdir(parents=True, exist_ok=True)
    transcript.write_text("{}\n", encoding="utf-8")
    history = [{"role": "assistant", "content": "Synthetic answer"}]
    reopened = plan(history)
    assert reopened.resumed and reopened.session_id == first.session_id and reopened.resume_at == leaf
    invalidate_login(state)
    assert not plan(history).resumed


def run(app, out):
    out.mkdir(parents=True, exist_ok=True)
    errors = []
    previous = sys.excepthook

    def failure(*error):
        errors.append("".join(traceback.format_exception(*error)))

    sys.excepthook = failure

    def pump(seconds=0.12, until=None):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents(QEventLoop.AllEvents, 20)
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            if errors:
                raise RuntimeError(errors[0])
            if until and until():
                return
            time.sleep(0.008)
        if until and not until():
            raise TimeoutError("Windows UI timeout")

    def snap(widget, name):
        pump()
        if not widget.grab().save(str(out / (name + ".png"))):
            raise RuntimeError("Could not save test frame")

    try:
        language.use("en")
        with TemporaryDirectory(prefix="PM Desktop ", ignore_cleanup_errors=True) as folder:
            base = Path(folder).resolve()
            check_claude_session(base / "Claude session")
            profile = Profile(base / "Offline")
            profile.prepare()
            s = Store(profile)
            s.set("default_model", {"provider": "mock"})
            window = Desktop(s, testing=True)
            window.start()
            window.resize(1360, 820)
            pump()
            snap(window, "welcome")
            schedules = window.automations
            center = schedules.show(window)
            snap(center, "automations")
            schedules.propose(window.active_chat(), "Every Friday at 5 pm check GitHub example/project", window)
            snap(center.editor, "automation-schedule")
            center.editor.reject()
            center.reject()
            pump()
            assert not schedules.records and not window.tasks.running
            if sys.platform == "win32":
                # Use a local, synthetic source and DPAPI in the disposable profile.
                # This also exercises the shipped Python bridge, with no network calls.
                schedules.start()
                project = base / "Scheduled project"
                project.mkdir()
                (project / "metrics.csv").write_text("visits,downloads\n10,2", encoding="utf-8")
                saved = []
                schedules.save(None, dict(
                    title="Daily metrics", instruction="Check the saved metrics", source="file",
                    project=str(project), target="metrics.csv", provider="none", action="report",
                    schedule=dict(kind="daily", zone="Europe/Kyiv", at="09:00")),
                    "", lambda job, error: saved.append((job, error)))
                pump(25, lambda: bool(saved))
                job, issue = saved[0]
                assert job and not issue, issue
                schedules.start_run(job["id"], manual=True)
                pump(25, lambda: not schedules.active)
                job = schedules.records[job["id"]]
                assert job["runs"][0]["state"] == "success", job["runs"][0]["code"]
                assert Path(job["runs"][0]["file"]).read_text().strip().endswith("10,2")
                journal = schedules.show(window, job["id"])
                snap(journal.detail, "automation-result")
                journal.detail.reject()
                journal.reject()
                schedules.control(job["id"], "delete")
                pump()
            settings = window.settings(window)
            for i, (name, *_) in enumerate(settings.pages):
                settings.tabs.setCurrentRow(i)
                pump(0.05)
                if name in ("providers", "voice", "windows"):
                    snap(settings, name)
                if name == "privacy":
                    from windows.data_center import DataCenter, Review
                    center = DataCenter(settings, window)
                    center.show()
                    pump(10, lambda: center.items.count() > 0)
                    snap(center, "data-center")
                    for kind in ("reset", "encrypt", "copies", "web", "profile"):
                        review = Review(center, window, kind, "codex" if kind == "profile" else "")
                        review.show()
                        pump(0.05)
                        if kind == "reset":
                            assert not review.acceptButton.isEnabled()
                            review.confirm.setText("RESET")
                            assert review.acceptButton.isEnabled()
                        review.reject()
                    center.reject()
                    pump()
                if name == "voice":
                    preferences = settings.created["voice"].widget()
                    if os.name == "nt" and os.environ.get("PM_TEST_CAPTURE") == "1":
                        assert preferences.preview.choices, "No Windows text-to-speech choices"
                    preferences.choose("live")
                    snap(settings, "voice-live")
                    preferences.choose("local")
                    sources = settings.created["providers"].widget()
                    preferences.consent.click()
                    assert sources.consent.isChecked() and s.get("consent")
                    sources.consent.click()
                    assert not preferences.consent.isChecked() and not s.get("consent")
            settings.accept()
            pump()
            from windows.voice import VoicePanel

            display = VoicePanel(window, window.active_chat(), demo=True)
            window.voice = display
            display.show()
            display.show_phase("listening")
            display.orb.meter(0.4)
            snap(display, "voice-call")
            display.append("pm", "Ready for your next project.")
            display.show_phase("speaking")
            snap(display, "voice-reply")
            display.collapse()
            pump()
            cube = window.cube
            expand, mic, end = cube.call_controls
            assert mic.isEnabled() and mic.accessibleName()
            assert not display.orb.animate.isActive() and not display.isVisible()
            assert cube.folded is display and cube.isVisible() and not cube.enabled_mode
            assert all(c.isVisible() for c in cube.call_controls)
            snap(cube, "voice-cube")
            expand.click()
            assert display.isVisible() and not cube.isVisible() and window.voice is display
            window.toggle_cube()
            at = cube.pos()
            display.reject()
            assert cube.folded is display and cube.pos() == at and not display.isVisible()
            window.voice_for(display.key, window)
            assert cube.folded is None and cube.isVisible() and display.isVisible() and display.transcript
            display.collapse()
            display.failure("Test disconnect")
            assert display.isVisible() and cube.folded is None and display.phase == "error"
            display.show_phase("listening")
            display.collapse()
            window.toggle_cube()
            assert cube.isVisible() and not cube.enabled_mode and end.isVisible()
            end.click()
            assert window.voice is None and not cube.isVisible() and cube.folded is None
            pump()
            from windows.clip import wave_bytes
            from windows.media import MediaPreview

            audio = base / "Sample.wav"
            audio.write_bytes(wave_bytes(bytes(32000)))
            preview = MediaPreview(window, window.active_chat(), window)
            preview.show()
            preview.probe(audio)
            pump(20, lambda: preview.prepared is not None)
            assert preview.prepared["end"] == 1000 and preview.audio.isChecked()
            snap(preview, "clip")
            preview.reject()
            pump()
            from PySide6.QtWidgets import QPushButton
            from windows.fixture import make_video
            from windows.video_view import Player
            view = window.active_view()
            a, b = base / "Prototype A.avi", base / "Prototype B.avi"
            make_video(a, audio=True)
            make_video(b, frames=185, fps=1)
            window.attach(view.key, view, [str(a), str(b)])
            pump(45, lambda: view.key not in window.tasks.importing_videos)
            assert len(s.chat(view.key).attachments) == 2
            controls = lambda: view.videos.itemAt(0).widget().findChildren(QPushButton)
            next(c for c in controls() if c.toolTip() == "Exclude audio").click()
            pump()
            assert not s.chat(view.key).attachments[0]["spec"]["sound"]
            snap(view, "chat-videos")
            next(c for c in controls() if "Prototype A" in c.toolTip()).click()
            pump(25, lambda: view.findChild(Player) and view.findChild(Player).player.duration() > 0)
            player = view.findChild(Player)
            assert player.audio.isMuted()
            player.reject()
            pump()
            for _ in range(2):
                next(c for c in controls() if c.toolTip() == "Remove video").click()
                pump()
            assert not s.chat(view.key).attachments
            keys = []
            for name, task in [("Northstar Studio", "Review a proposal"), ("VIRENCORE", "Plan a website")]:
                project = base / name
                project.mkdir()
                key = window.new_chat(s.project(project))
                keys.append(key)
                view = window.active_view()
                if name == "Northstar Studio":
                    s.set("plan." + key, dict(criteria=["One page", "Use euros"]))
                    from hashlib import sha256

                    from windows.files import attach_result

                    document = project / "Brief.md"
                    raw = b"Northstar Studio\nLaunch plan"
                    document.write_bytes(raw)
                    s.set("keep_attachments", True)
                    attach_result(
                        window,
                        key,
                        document,
                        dict(path=document.name, characters=len(raw), sha256=sha256(raw).hexdigest()),
                        view,
                    )
                view.input.setPlainText(task)
                view.submit.click()
            pump(45, lambda: not window.tasks.busy)
            assert all(s.messages(k)[-1]["status"] == "complete" for k in keys)
            from windows.shelf import entries

            pump(5, lambda: entries(s)[0]["retained"])
            shelf = window.attachment_library(keys[0], window)
            snap(shelf, "attachments")
            assert shelf.selected()["name"] == "Brief.md"
            shelf.reject()
            pump()
            import shutil

            from proto_mind.native_images import ImageReader
            from windows.pictures import Picture, Thumbnail

            pic = base / "Пример.png"
            shutil.copyfile(out / "welcome.png", pic)
            image_data = ImageReader(protected_roots=()).preview(str(pic))
            view = window.active_view()
            attach_result(window, view.key, pic, image_data, view)
            thumb = view.findChild(Thumbnail)
            assert thumb
            pump(5, lambda: thumb.picture is not None)
            thumb.click()
            viewer = view.findChild(Picture)
            pump(5, lambda: viewer.canvas.pix is not None)
            viewer.canvas.zoom(2)
            assert not viewer.canvas.fitted
            viewer.canvas.fit()
            snap(viewer, "image")
            viewer.reject()
            view.remove(0)
            pump()
            from windows.phone_view import Phone, show_pairing

            assert not show_pairing("protomind-remote://pair#synthetic").isNull()
            phone = Phone(window, window)
            phone.show()
            snap(phone, "phone")
            assert phone.list.count() == 2 and not window.companion.active
            phone.reject()
            from windows.bot_view import BotPanel

            bot = BotPanel(window, window)
            bot.show()
            snap(bot, "bot")
            assert not bot.enabled.isEnabled() and not window.telegram.active
            bot.reject()
            from windows.history import export_archive, read_archive
            from windows.history_view import Preview

            assert export_archive(profile, base / "Chat export") == 2
            transfer = Preview(window, window, read_archive(base / "Chat export"))
            transfer.show()
            snap(transfer, "import")
            transfer.reject()
            pump()
            window.show_side(1, True)
            window.show_side(2, True)
            window.focus_pane(window.panes[0])
            window.remember_layout(s.chat(keys[1]).project)
            window.show_side(2, False)
            assert not window.panes[2].shown
            window.restore_layout(s.chat(keys[1]).project)
            assert window.panes[2].shown
            window.open_chat(keys[0], 1)
            view = window.active_view()
            view.input.setPlainText("Draft in window 1")
            window.panes[2].new_page("chat")
            assert not window.active_view().input.toPlainText()
            assert s.chat(keys[0]).draft == "Draft in window 1"
            if window.toast_widget and window.toast_widget.isVisible():
                window.toast_widget.hide()
            snap(window, "workspace")
            search = window.panes[1].chat.findbar
            assert search.view.key == keys[0]
            search.reveal()
            search.query.setText("Review a proposal")
            try:
                pump(5, lambda: bool(search.matches))
            except TimeoutError as exc:
                raise AssertionError(
                    (search.isHidden(), search.count.text(), search.token, search.view.key == keys[0])
                ) from exc
            assert len(search.matches) >= 1 and search.active is not None
            # A late scroll callback and dock resize must not close the search.
            search.view.scrolled(search.view.view.verticalScrollBar().maximum())
            search.view.grew()
            window.expand(window.panes[1])
            pump()
            window.expand(window.panes[1])
            pump()
            assert search.isVisible() and search.active is not None
            search.view.bottom()
            assert search.isHidden() and search.active is None
            assert not s.get("plan." + keys[0])
            journal = window.panes[1].chat.journal()
            pump(5, lambda: bool(journal.records))
            assert len(journal.records[0]["success_criteria"]["items"]) == 2
            snap(journal, "journal")
            journal.accept()
            pump()
            from windows.comparison import compare

            diff = compare(window, "app/views.py", [("@@ -1 +1 @@\n-before\n+after", False)])
            pump()
            diff.accept()
            pump()
            s.update(keys[1], unread=True)
            center = window.show_tasks()
            assert center and len(center.signature) > 0
            snap(center, "tasks")
            center.reject()
            pump()
            window.panes[1].new_page("files", key=keys[0])
            pump(0.5)
            assert window.panes[1].current.kind == "files"
            window.panes[1].show_page(window.panes[1].chat)
            if sys.platform == "win32":
                if os.environ.get("PM_TEST_CAPTURE") == "1":
                    # Use ONLY a disposable fixture window. Never sample the desktop in tests.
                    from windows.fixture import (
                        input_fixture,
                        replay_fixture,
                        user_capture_fixture,
                    )

                    replay_fixture(pump, base)
                    input_fixture(pump)
                    user_capture_fixture(pump, base)
                terminal = window.panes[2].new_page("terminal", key=keys[1])
                pump(20, lambda: "PS" in terminal.console.toPlainText())
                terminal.write("Write-Output (7 * 89)\r")
                pump(15, lambda: "623" in terminal.console.toPlainText())
                terminal.write("exit\r")
                pump(15, lambda: terminal.closed.is_set())
                window.panes[2].remove_page(terminal)
            window.panes[2].show_page(window.panes[2].chat)
            pane = window.panes[2]
            if sys.platform == "win32" or os.environ.get("PM_TEST_WEB") == "1":
                from windows.fixture import page

                with page() as url:
                    browser = pane.new_page("browser", url=url, private=True)
                    pump(20, lambda: browser.engine.title() == "Northstar Studio" and not browser.loading)
                    snap(window, "browser")
                    from unittest.mock import patch
                    from windows.downloads import DownloadSheet
                    for case in ("file", "blob", "attachment", "cancel"):
                        dest = base / (case + ".md")
                        with patch("windows.downloads.QFileDialog.getSaveFileName",
                                   return_value=("" if case == "cancel" else str(dest), "")) as choose:
                            browser.engine.runJavaScript("""(() => {
                                const a = document.createElement('a');
                                a.href = 'CASE' === 'blob' ? URL.createObjectURL(new Blob(['# Local download']))
                                    : ('CASE' === 'attachment' ? '/attachment.md' : '/file.md');
                                if ('CASE' !== 'attachment') a.download = 'review.md';
                                document.body.appendChild(a); a.click(); a.remove();
                            })()""".replace("CASE", case))
                            pump(12, lambda: choose.called and not window.downloads.running)
                            assert choose.call_count == 1
                            if case == "cancel":
                                assert not dest.exists()
                            else:
                                assert dest.read_bytes() == b"# Local download"
                                assert window.downloads.rows[0]["status"] == "done"
                    assert not s.get("downloads")
                    slow = base / "slow.txt"
                    with patch("windows.downloads.QFileDialog.getSaveFileName", return_value=(str(slow), "")):
                        browser.engine.runJavaScript("""(() => {
                            const a = document.createElement('a');
                            a.href = '/slow.txt'; a.download = 'slow.txt';
                            document.body.appendChild(a); a.click(); a.remove();
                        })()""")
                        pump(12, lambda: any(it.receivedBytes() > 0 for it in window.downloads.running.values()))
                        transfer = next(iter(window.downloads.running))
                        window.downloads.cancel(transfer)
                        pump(8, lambda: not window.downloads.running)
                        assert window.downloads.rows[0]["status"] == "cancelled"
                        assert not slow.exists()
                    downloads = DownloadSheet(window.downloads, window, keys[0])
                    downloads.show()
                    snap(downloads, "downloads")
                    original = [s.chat(k) for k in keys]
                    sent = [len(s.messages(k)) for k in keys]
                    s.update(keys[0], draft="Keep this")
                    assert downloads.recipient.currentData() == keys[0]
                    downloads.use(base / "blob.md", "chat")
                    assert s.chat(keys[0]).draft == "Keep this\n\n«blob.md»\n# Local download"
                    assert s.chat(keys[1]).draft == original[1].draft
                    downloads.recipient.setCurrentIndex(downloads.recipient.findData(keys[1]))
                    downloads.use(base / "file.md", "chat")
                    assert s.chat(keys[1]).draft.endswith("«file.md»\n# Local download")
                    assert [len(s.messages(k)) for k in keys] == sent
                    for chat in original:
                        assert s.chat(chat.id).workspace == chat.workspace
                        s.update(chat.id, draft=chat.draft)
                        window.chat_changed(chat.id)
                    downloads.reject()
                    window.downloads.clear()
                    assert (base / "file.md").exists()
                    browser.bookmark()
                    assert not browser.bookmarks()
                    pane.remove_page(browser)
                    saved = pane.new_page("browser", url=url + "?token=exclude#fragment", key=keys[0])
                    pump(20, lambda: saved.engine.title() == "Northstar Studio" and not saved.loading)
                    saved.bookmark()
                    assert saved.bookmarks() == [url], saved.bookmarks()
                    retained = base / "saved.md"
                    with patch("windows.downloads.QFileDialog.getSaveFileName",
                               return_value=(str(retained), "")) as choose:
                        saved.engine.runJavaScript("""(() => {
                            const a = document.createElement('a');
                            a.href = '/file.md'; a.download = 'saved.md';
                            document.body.appendChild(a); a.click(); a.remove();
                        })()""")
                        pump(12, lambda: choose.called and not window.downloads.running)
                    assert retained.read_bytes() == b"# Local download"
                    rows = s.get("downloads")
                    assert len(rows) == 1 and rows[0]["path"] == str(retained)
                    assert "token=exclude" not in str(rows) and "url" not in rows[0]
                    saved.download_button.click()
                    pump()
                    shelf = next(w for w in saved.findChildren(DownloadSheet) if w.isVisible())
                    assert shelf.recipient.currentData() == keys[0]
                    shelf.reject()
                    window.downloads.clear()
                    assert retained.exists() and not s.get("downloads")
                    unrelated = pane.new_page("browser", key=keys[1])
                    assert not unrelated.bookmarks() and not unrelated.suggestions.stringList()
                    pane.remove_page(unrelated)
                    pane.remove_page(saved)
                    pump(0.25)
                    pane.show_page(pane.chat)
                    from windows.providers import base_endpoint

                    s.set(
                        "api_connections",
                        dict(
                            sample=dict(
                                endpoint=base_endpoint(url + "v1/chat/completions", "chat_completions"),
                                format="chat_completions",
                                name="Local QA",
                                models=["desktop-test"],
                                tools=True,
                            )
                        ),
                    )
                    s.set("consent", True)
                    key = keys[1]
                    s.update(key, model=Model("api", model="desktop-test", connection="sample"))
                    window.open_chat(key, 0)
                    viewer = window.panes[0].chat.preview
                    observations = []

                    def collect_preview(owner):
                        if owner != key:
                            return
                        item = viewer.current()
                        if item and item.marker:
                            assert item.image and not item.image.isNull()
                            assert all(0 <= v <= 1 for v in item.marker)
                            observations.append(item.action)
                            if item.action == "click":
                                assert viewer.isVisible()
                                assert viewer.grab().save(str(out / "browser-preview.png"))

                    window.tasks.previewChanged.connect(collect_preview)
                    window.tasks.start(key, "Try our test page")
                    pump(35, lambda: not window.tasks.busy)
                    window.tasks.previewChanged.disconnect(collect_preview)
                    msg = s.messages(key)[-1]
                    assert msg["status"] == "complete" and msg["text"] == "Browser verified", msg["text"][
                        :500
                    ]
                    assert "click" in observations and "fill" in observations, observations
                    assert viewer.current() is None and viewer.isHidden()
                    pane = next(p for p in window.panes[1:] if getattr(p.current, "kind", "") == "browser")
                    assert (
                        pane.current.kind == "browser"
                        and not pane.current.owner
                        and pane.current.engine.title() == "Got it"
                    )
                    snap(window, "browser-task")
                    pane.remove_page(pane.current)
                    pane.show_page(pane.chat)
                    s.set("consent", False)
                    s.update(key, model=Model("mock"))
            window.expand(pane)
            assert not window.panes[0].isVisible()
            window.expand(pane)
            window.undock(pane)
            pump()
            assert pane.isWindow() and pane.isVisible()
            window.toggle_cube()
            pump()
            assert window.cube.isVisible()
            window.cube.hold()
            pump()
            assert window.isVisible() and pane.isVisible()
            window.toggle_cube()
            window.dock(pane)
            pump()
            assert not pane.isWindow() and pane.isVisible()
            if sys.platform == "win32" or os.environ.get("PM_TEST_WEB") == "1":
                from windows.__main__ import maintenance
                from windows.data_center import Review
                assert (profile.root / "web").exists()
                review = Review(window, window, "web")
                review.show()
                pump()
                review.acceptButton.click()
                pump(5, lambda: window.maintenance is not None and window.closing)
                maintenance(window, s)
                assert not (profile.root / "web").exists()
                assert (base / "saved.md").read_bytes() == b"# Local download"
            else:
                window.close()
            s.close()
            pump()
            s = Store(profile)
            assert s.chat(keys[0]).draft == "Draft in window 1"
            assert len(s.chats()) == 2
            s.close()
            # A coordinator never exists in the customer's state until first opened.
            from windows.external_agents import AgentSetup
            from windows.home import rename
            dedicated = Profile(base / "Coordinator")
            dedicated.prepare()
            home_store = Store(dedicated)
            desk = Desktop(home_store, testing=True)
            desk.start()
            desk.resize(1200, 760)
            pump()
            assert not home_store.home_id()
            desk.sidebar.home_button.click()
            pump()
            first = home_store.home_id()
            assert first and desk.active_chat() == first and desk.active_view().home.isVisible()
            snap(desk, "home")
            rename(desk, first, "Nova")
            desk.new_chat()
            desk.open_home()
            assert desk.active_chat() == first and home_store.chat(first).title == "Nova"
            desk.resize(670, 512)
            snap(desk, "home-small")
            setup = AgentSetup(desk, desk, lambda: None)
            setup.show()
            snap(setup, "external-agents")
            setup.reject()
            desk.close()
            pump()
            home_store.close()
            home_store = Store(dedicated)
            assert home_store.home("Pulse") == first
            home_store.close()
            # Fresh profile on a Russian PC, with no account or network service.
            # Exercise update entry points with a fixture that is never downloaded.
            language.use("ru")
            from windows.design import Sheet
            from windows.releases import Release

            clean = Profile(base / "Пустой профиль")
            clean.prepare()
            fresh = Store(clean)
            russian = Desktop(fresh, testing=True)
            russian.start()
            pump()
            assert not fresh.get("consent", False) and not fresh.chats()
            assert not russian.sidebar.updateButton.isVisible()
            snap(russian, "start-ru")
            russian.present_update(Release("1.2.3", "v1.2.3", "sample.exe", "f" * 64, 500))
            pump()
            assert russian.sidebar.updateButton.isVisible()
            assert not russian.panes[0].update_button.isVisible()
            russian.toggle_sidebar()
            pump()
            launch = russian.panes[0].update_button
            assert launch.isVisible() and launch.text().strip() == "Обновить"
            launch.click()
            pump()
            update = next(w for w in russian.findChildren(Sheet) if w.isVisible())
            assert update.windowTitle() == "Обновить Proto-Mind"
            update.reject()
            pump()
            russian.present_update(None)
            assert not launch.isVisible()
            russian.toggle_sidebar()
            pref = russian.settings(russian, "voice")
            snap(pref, "voice-ru")
            pref.accept()
            pump()
            from PySide6.QtWidgets import QPushButton

            from windows.providers import Picker
            from windows.settings import Settings

            view = russian.active_view()
            current = view.key
            initial = fresh.chat(current).model
            connect = next(
                b
                for b in view.start.findChildren(QPushButton)
                if b.isVisible() and b.text().strip() == "Подключить ИИ"
            )
            connect.click()
            pump()
            opened = next(w for w in view.findChildren(Settings) if w.isVisible())
            models = opened.created["providers"].widget()
            assert not models.use_source.isVisible()
            models.source.setCurrentIndex(models.source.count() - 1)
            pump()
            assert models.use_source.isVisible()
            models.use_source.click()
            pump()
            selector = next(w for w in view.findChildren(Picker) if w.isVisible())
            assert selector.origin.currentData()[0] == "mock" and fresh.chat(current).model == initial
            selector.configure()
            pump()
            nested = next(w for w in selector.findChildren(Settings) if w.isVisible())
            models = nested.created["providers"].widget()
            assert models.source.currentData()[0] == "mock"
            models.use_source.click()
            pump()
            assert len([w for w in view.findChildren(Picker) if w.isVisible()]) == 1
            assert selector.acceptButton.isEnabled()
            selector.acceptButton.click()
            pump()
            assert fresh.chat(current).model == Model("mock") and not fresh.chats()
            assert not fresh.get("consent", False)
            from windows.flow_view import FlowSheet

            view.input.setPlainText("Проверь содержание статьи")
            view.submit.click()
            assert current in russian.tasks.running
            view.input.setPlainText("Предложи два варианта заголовка")
            view.next_button.click()
            flow = russian.tasks.flow
            flow.pause(current)
            assert flow.queue(current)[0]["text"] == "Предложи два варианта заголовка"
            pump(30, lambda: not russian.tasks.busy)
            assert len(fresh.messages(current)) == 2
            view.flow_button.click()
            pump()
            sheet = next(w for w in view.findChildren(FlowSheet) if w.isVisible())
            snap(sheet, "queue-ru")
            sheet.reject()
            pump()
            flow.resume(current)
            pump(30, lambda: not russian.tasks.busy)
            assert len(fresh.messages(current)) == 4 and not flow.queue(current)
            assert all(row["status"] == "complete" for row in fresh.messages(current))
            assert not errors, errors
            # Exercise the real confirmation -> close -> flush -> maintenance flow, without
            # launching a desktop pointed at the operator's default profile.
            from windows.__main__ import maintenance
            from windows.history_cipher import DB, encrypted
            from windows.data_center import Review
            outside = base / "Saved outside PM.txt"
            outside.write_text("untouched")
            actions = ["reset"]
            if os.name == "nt":
                # Real Windows DPAPI and the installed sqlite driver, not a fixture vault.
                actions.insert(0, "encrypt")
            for kind in actions:
                review = Review(russian, russian, kind)
                review.show()
                pump()
                if kind == "reset":
                    assert review.plan.listed == 1 and review.plan.messages == 4
                    assert not review.acceptButton.isEnabled()
                    review.confirm.setText("RESET")
                    snap(review, "reset-ru")
                assert review.acceptButton.isEnabled()
                review.acceptButton.click()
                pump(5, lambda: russian.maintenance is not None and russian.closing)
                maintenance(russian, fresh)
                fresh.close()
                clean.prepare()
                fresh = Store(clean)
                if kind == "encrypt":
                    assert encrypted(clean.root / DB)
                    assert len(fresh.messages(current)) == 4
                    russian = Desktop(fresh, testing=True)
                    russian.start()
                    pump()
                else:
                    assert not encrypted(clean.root / DB) and not fresh.chats()
                    assert not fresh.get("consent", False)
                    assert outside.read_text() == "untouched"
                    fresh.close()
            assert not errors, errors
        (out / "check.json").write_text(json.dumps(dict(version=VERSION, plugin=app.platformName(), ok=True)))
        return 0
    except BaseException:
        (out / "failure.txt").write_text(traceback.format_exc() + "\n" + "\n".join(errors), encoding="utf-8")
        return 1
    finally:
        sys.excepthook = previous
