"""Deterministic voice tests. Never access the microphone or a paid API."""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtMultimedia import QAudioFormat
from PySide6.QtWidgets import QApplication

from windows.audio import Convert, pcm_format
from windows.language_packs import PACKS, install
from windows.live import VOICES, Delegations, Live, parse_call, start
from windows.local_voice import Dictation, Echo, LocalVoice, spoken_markdown
from windows.shell import Desktop
from windows.storage import Model, Profile, Store


def command(name="send_task_message", args=None, cid="a"):
    if args is None:
        args = dict(conversation_id=str(uuid4()), text="Check this project")
    return dict(type="function_call", name=name, arguments=json.dumps(args), call_id=cid)


def event(kind, rid="resp", call=None):
    return dict(
        type="response.event",
        delegation_id="x",
        event=dict(
            type="response." + kind,
            response=dict(id=rid, output=[]),
            item=call if call is not None else command(),
        ),
    )


class AudioTests(unittest.TestCase):
    def test_bounds(self):
        for voice in VOICES:
            session = start(str(uuid4()), voice, "en")["session"]
            self.assertEqual(session["audio"]["output"]["voice"], voice)
            self.assertFalse(session["store"])
            self.assertEqual(session["audio"]["format"]["rate"], 24000)
        with self.assertRaises(ValueError):
            start("unknown", "unknown", "ru")
        with self.assertRaises(ValueError):
            parse_call(command("send_task_message", dict(conversation_id="other", text="x")))
        with self.assertRaises(ValueError):
            parse_call(command("list_projects", dict(folder="C")))
        with self.assertRaises(ValueError):
            parse_call(command("approve", {}))

    def test_completed_calls_only(self):
        batch = Delegations()
        self.assertFalse(batch.receive(event("created")))
        self.assertFalse(batch.receive(event("output_item.done")))
        with self.assertRaises(ValueError):
            batch.receive(event("output_item.done"))
        result = batch.receive(event("completed"))
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0][0], "a")
        with self.assertRaises(ValueError):
            batch.receive(event("completed"))
        with self.assertRaises(ValueError):
            batch.receive(event("created"))
        batch.receive(event("created", "b"))
        batch.receive(event("output_item.done", "b", command(cid="two")))
        self.assertFalse(batch.receive(event("cancelled", "b")))
        with self.assertRaises(ValueError):
            batch.receive(event("completed", "b"))

    def test_echo(self):
        sample = Echo("Я нашёл сайт и открыл отчёт. Дальше я посмотрю видео.")
        self.assertEqual(sample.extract("Я нашел сайт и открыл отчёт", True), "")
        self.assertEqual(
            sample.extract("Я нашел сайт и открыл отчёт подожди лучше письмо", True), "подожди лучше письмо"
        )
        self.assertEqual(sample.extract("стоп"), "стоп")
        self.assertEqual(sample.extract("подожди сначала письмо"), "подожди сначала письмо")
        self.assertEqual(Echo("Give me a moment").extract("me a moment"), "")
        self.assertEqual(Echo("Give me a moment").extract("wait"), "wait")
        self.assertEqual(Echo("Дивлюсь лист").extract("зачекай"), "зачекай")
        self.assertNotIn("example.invalid", spoken_markdown("See [link](https://example.invalid)"))
        self.assertNotIn("code()", spoken_markdown("~~~python\ncode()\n~~~"))

    def test_conversion(self):
        stereo = pcm_format(48000)
        stereo.setSampleFormat(QAudioFormat.Float)
        stereo.setChannelCount(2)
        codec = Convert(stereo, pcm_format(16000))
        total = sum(len(codec.feed(bytes(1199))) for _ in range(320))
        self.assertLess(abs(total - 32000), 180)
        other = Convert(pcm_format(24000), stereo)
        self.assertLess(abs(len(other.feed(bytes(48000))) - 384000), 400)
        direct = Convert(pcm_format(24000), pcm_format(24000))
        self.assertEqual(direct.feed(b"\x01"), b"")
        self.assertEqual(direct.feed(b"\x01\x02\x02"), b"\x01\x01\x02\x02")

    def test_language_requires_hash(self):
        with TemporaryDirectory() as base:
            root = Path(base).resolve()
            path = root / "unverified.zip"
            path.write_bytes(bytes(1000))
            for pack in PACKS.values():
                with self.assertRaises(ValueError):
                    install(root, pack, source=path)
                self.assertFalse(pack.available(root))
                self.assertFalse(pack.folder(root).exists())


class VoiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        d = TemporaryDirectory(prefix="PM voice ")
        self.addCleanup(d.cleanup)
        profile = Profile(Path(d.name).resolve() / "temp")
        profile.prepare()
        self.store = Store(profile)
        self.addCleanup(self.store.close)
        self.store.set("default_model", dict(provider="mock"))
        self.store.set("consent", True)
        self.host = Desktop(self.store, testing=True)
        self.addCleanup(self.close)
        self.host.start()
        self.key = self.host.active_chat()

    def close(self):
        self.host.close()
        self.host.deleteLater()
        QApplication.processEvents()

    def session(self):
        v = LocalVoice(self.host, self.key, self.host, "en", PACKS["en"])
        v.set_state("speaking")
        v.echo = Echo("Please tell me the next step.")
        v.level(0.8)
        self.addCleanup(v.close)
        return v

    def test_barge_in_and_stop(self):
        v = self.session()
        v.heard("tell me the", False)
        self.assertEqual(v.state, "speaking")
        v.heard("stop", False)
        self.assertTrue(v.interrupted)
        self.assertEqual(v.state, "listening")
        v.heard("stop", True)
        self.assertFalse(v.quiet.isActive())
        self.assertEqual(v.transcript, "")
        self.assertFalse(self.host.tasks.busy)

    def test_correction_and_manual_review(self):
        v = self.session()
        v.heard("please tell me the next step start with the invoices", True)
        self.assertTrue(v.interrupted)
        self.assertEqual(v.transcript, "start with the invoices")
        self.assertTrue(v.quiet.isActive())
        v.mute(True)
        self.assertFalse(v.quiet.isActive())
        v.mute(False)
        v.heard("from last month", True)
        self.assertEqual(v.transcript, "start with the invoices from last month")
        v.discard()
        self.assertFalse(v.quiet.isActive())
        v = self.session()
        v.heard("сто", True)
        self.assertFalse(v.automatic())
        self.assertFalse(v.quiet.isActive())

    def test_no_automatic_access_upgrade(self):
        self.store.update(self.key, model=Model("codex"))
        self.store.update(self.key, full=True)
        v = self.session()
        v.heard("check the website", True)
        self.assertFalse(v.automatic())
        self.assertFalse(v.quiet.isActive())
        self.store.update(self.key, full=False)
        v.send()
        self.assertTrue(v.closed)
        self.assertFalse(self.host.tasks.busy)

    def test_dictation_preserves_draft_across_pauses(self):
        view = self.host.active_view()
        self.store.update(self.key, draft="First.")
        local = Dictation(self.host, self.key, view, PACKS["en"])
        self.host.dictation = local
        local.spoken("second", False)
        local.spoken("second phrase", True)
        local.spoken("and", False)
        local.spoken("and more", True)
        expected = "First. second phrase and more"
        self.assertEqual(self.store.chat(self.key).draft, expected)
        other = self.host.new_chat()
        local.spoken("wrong chat", True)
        self.assertEqual(self.store.chat(self.key).draft, expected)
        self.assertEqual(self.store.chat(other).draft, "")
        self.assertTrue(local.closed)

    def test_live_target_and_repeated_delivery(self):
        live = Live(self.host, self.key, self.host)
        self.addCleanup(live.close)
        live.running = True
        live.send = lambda *_: None
        chosen = live.execute("list_tasks", {})["tasks"][0]["conversation_id"]
        self.assertEqual(chosen, self.key)
        self.store.update(self.key, draft="Keep my draft")
        with patch.object(self.host.tasks, "start", return_value="turn") as send:
            self.assertEqual(
                live.execute("send_task_message", dict(conversation_id=chosen, text="Please start"))[
                    "status"
                ],
                "queued",
            )
            send.assert_called_once_with(chosen, "Please start", preserve=True)
            self.store.update(chosen, model=Model("codex"))
            with self.assertRaises(ValueError):
                live.execute("send_task_message", dict(conversation_id=chosen, text="do more"))
            self.assertEqual(send.call_count, 1)
        self.assertEqual(self.store.chat(chosen).draft, "Keep my draft")
        live.close()
        with self.assertRaises(ValueError):
            live.execute("list_tasks", {})
