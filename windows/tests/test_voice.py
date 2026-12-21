"""Deterministic voice tests. Never access the microphone or a paid API."""

import base64
import io
import json
import os
import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtMultimedia import QAudioFormat
from PySide6.QtWidgets import QApplication

from windows.audio import Convert, pcm_format
from windows.language_packs import PACKS, install
from windows.live import COMMAND_MODELS, VOICES, Delegations, Live, parse_call, selected_command_model, start
from windows.local_voice import Dictation, Echo, LocalVoice, spoken_markdown
from windows.shell import Desktop
from windows.storage import Model, Profile, Store
from windows.privacy import cleanup_temporary_profile
from windows.tests.qt_lifetime import dispose
from windows.tests.test_tasks import steer_receipt, until
from windows.voice import VoicePanel
from windows.voice_preferences import VoicePreferences
from windows.voice_preview import (
    SILENCE,
    LivePreview,
    decode_example,
    preview_request,
    public_examples,
)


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
    def test_auditions_have_no_user_audio_tools_or_chat(self):
        examples = public_examples()
        self.assertEqual(len(examples), 15)
        self.assertEqual(len(set(examples.values())), 15)
        self.assertTrue(set(examples) <= set(VOICES))
        for name in VOICES:
            session = preview_request(name, "ru")["session"]
            self.assertEqual(session["audio"]["output"]["voice"], name)
            self.assertEqual(set(session), {"model", "store", "input", "audio"})
            self.assertFalse(session["store"])
            self.assertEqual([m["role"] for m in session["input"]], ["developer"])
            self.assertIn("Привет!", session["input"][0]["content"][0]["text"])
        self.assertEqual(SILENCE["type"], "session.input_audio.append")
        self.assertEqual(base64.b64decode(SILENCE["audio"]), bytes(2400))
        self.assertNotIn("event_id", SILENCE)
        with self.assertRaises(ValueError):
            preview_request("unknown", "en")

    def test_audition_decoder_and_limits(self):
        data = io.BytesIO()
        with wave.open(data, "wb") as wav:
            wav.setparams((1, 2, 16000, 16000, "NONE", "NONE"))
            wav.writeframes(b"\x00\x01" * 16000)
        samples = decode_example(data.getvalue())
        self.assertLess(abs(len(samples) - 48000), 100)
        with self.assertRaises(ValueError):
            decode_example(bytes(1_000_000))

    def test_bounds(self):
        for voice in VOICES:
            session = start(str(uuid4()), voice, "en", "gpt-6.2-sol")["session"]
            self.assertEqual(session["audio"]["output"]["voice"], voice)
            self.assertFalse(session["store"])
            self.assertEqual(session["audio"]["format"]["rate"], 24000)
        with self.assertRaises(ValueError):
            start("unknown", "unknown", "ru", "gpt-6.2-sol")
        with self.assertRaises(ValueError):
            parse_call(command("send_task_message", dict(conversation_id="other", text="x")))
        with self.assertRaises(ValueError):
            parse_call(command("list_projects", dict(folder="C")))
        with self.assertRaises(ValueError):
            parse_call(command("approve", {}))

    def test_command_routes(self):
        choices = {"gpt-6.2-sol", "gpt-6.3-astra", "gpt-6-luna", "gpt-5.6-luna"}
        self.assertEqual(set(COMMAND_MODELS), choices)
        for model in choices:
            live = start(str(uuid4()), "quartz", "ru", model)["session"]
            self.assertEqual(live["model"], "gpt-live-1.2")
            self.assertEqual(live["audio"]["output"]["voice"], "quartz")
            backend = live["delegation"]["responses"]
            self.assertEqual(backend["model"], model)
            self.assertFalse(backend["parallel_tool_calls"])
            self.assertEqual(backend["tool_choice"], "auto")
            self.assertIn("list_tasks", [tool["name"] for tool in backend["tools"]])
        with self.assertRaises(ValueError):
            start(str(uuid4()), "quartz", "ru", "unknown")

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
        self.addCleanup(cleanup_temporary_profile, d)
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
        from windows.__main__ import release_web_profiles
        from shiboken6 import isValid
        profiles = [s.profile for s in self.host.web_profiles.values()]
        self.host.close()
        release_web_profiles(self.host)
        self.assertTrue(all(not isValid(p) for p in profiles))
        dispose(self.host)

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

    def test_command_picker_and_call_are_independent_of_chat(self):
        self.store.set("voice.mode", "live")
        self.store.set("voice.live", "quartz")
        initial = self.store.chat(self.key).model
        with (
            patch.object(self.host.tasks.vault, "has", return_value=False),
            patch.object(self.host.tasks.vault, "read") as read,
            patch("windows.live.QWebSocket") as socket,
        ):
            view = VoicePreferences(self.host)
            self.addCleanup(view.deleteLater)
            self.assertIsNone(self.store.get("voice.commandModel"))
            self.assertEqual(view.commands.currentData(), "gpt-5.6-luna")
            for model, price in (("gpt-6-luna", "50"), ("gpt-6.3-astra", "$40"), ("gpt-6.2-sol", "$10")):
                view.commands.setCurrentIndex(view.commands.findData(model))
                self.assertEqual(selected_command_model(self.store), model)
                self.assertIn(price, view.rate.text())
            restored = VoicePreferences(self.host)
            self.addCleanup(restored.deleteLater)
            self.assertEqual(restored.commands.currentData(), "gpt-6.2-sol")
            self.assertEqual(restored.speakers.currentData(), "quartz")
            self.assertEqual(self.store.chat(self.key).model, initial)
            self.assertTrue(self.store.get("consent"))
            read.assert_not_called()
            socket.assert_not_called()
        panel = self.host.voice = VoicePanel(self.host, self.key, demo=True)
        try:
            self.assertIn("GPT-6.2 Sol", panel.footer.text())
            view.commands.setCurrentIndex(view.commands.findData("gpt-6.3-astra"))
            self.assertEqual(view.commands.currentData(), "gpt-6.2-sol")
            self.assertEqual(selected_command_model(self.store), "gpt-6.2-sol")
            with patch("windows.voice.Live") as live:
                panel.demo = False
                panel.begin()
                live.return_value.connect.assert_called_once_with("quartz", panel.lang, "gpt-6.2-sol")
        finally:
            panel.close()
        self.store.set("voice.commandModel", ["unexpected"])
        self.assertEqual(selected_command_model(self.store), "gpt-5.6-luna")

    def test_unavailable_command_model_ends_call_without_retry(self):
        live = Live(self.host, self.key, self.host)
        self.addCleanup(live.close)
        with (
            patch.object(self.host.tasks.vault, "read", return_value="fixture"),
            patch.object(live.audio, "start"),
            patch.object(live.mic, "start"),
            patch.object(live.ws, "open") as open_socket,
        ):
            errors = []
            live.failed.connect(errors.append)
            live.connect("quartz", "en", "gpt-6.3-astra")
            self.assertEqual(live.initial["session"]["delegation"]["responses"]["model"], "gpt-6.3-astra")
            live.running = True
            failure = event("failed")
            failure["event"]["response"]["error"] = {"code": "model_not_found", "message": "private"}
            live.receive(json.dumps(failure))
            self.assertEqual(len(errors), 1)
            self.assertIn("GPT-6.3 Astra", errors[0])
            self.assertNotIn("private", errors[0])
            self.assertTrue(live.closed)
            open_socket.assert_not_called()

    def test_audition_requires_explicit_consent_and_replay_is_local(self):
        preview = LivePreview(self.host, self.host)
        self.addCleanup(preview.stop)
        voice = next(name for name in VOICES if name not in preview.public)
        with (
            patch.object(self.host.tasks.vault, "read") as secret,
            patch("windows.voice_preview.QWebSocket") as websocket,
        ):
            preview.play(voice, "en")
            self.assertIsNone(preview.active)
            self.store.set("consent", False)
            preview.play(voice, "en", confirmed=True)
            self.assertIsNone(preview.active)
            self.host.voice_samples[(voice, "en")] = bytes(9000)
            self.assertFalse(preview.billable(voice, "en"))
            self.assertTrue(preview.billable(voice, "uk"))
            with patch.object(preview, "listen") as listen:
                preview.play(voice, "en")
                listen.assert_called_once_with(bytes(9000))
                self.host.dictation = object()
                try:
                    preview.play(voice, "en")
                    self.assertIsNone(preview.active)
                    listen.assert_called_once()
                finally:
                    self.host.dictation = None
            websocket.assert_not_called()
            secret.assert_not_called()
        self.assertFalse(self.host.tasks.busy)

    def test_call_uses_one_cube_in_classic_and_floating_modes(self):
        cube = self.host.cube
        self.host.tasks.start(self.key, "Keep going")
        for floating in (False, True):
            if floating:
                cube.enter()
            panel = self.host.voice = VoicePanel(self.host, self.key, demo=True)
            panel.channel = channel = self.session()
            channel.phase.connect(panel.show_phase)
            channel.set_state("listening")
            panel.show()
            panel.shrink.click()
            self.assertIs(cube.folded, panel)
            self.assertTrue(cube.isVisible())
            self.assertFalse(panel.isVisible())
            expand, mic, end = cube.call_controls
            self.assertTrue(all(b.isVisible() for b in cube.call_controls))
            mic.click()
            self.assertEqual(panel.phase, "paused")
            self.assertTrue(channel.muted)
            mic.click()
            self.assertFalse(channel.muted)
            expand.click()
            self.assertIsNone(cube.folded)
            self.assertTrue(panel.isVisible())
            self.assertEqual(cube.isVisible(), floating)
            self.assertFalse(channel.closed)
            panel.reject()
            self.assertIs(cube.folded, panel)
            end.click()
            self.assertTrue(channel.closed)
            self.assertIsNone(self.host.voice)
            self.assertIsNone(cube.folded)
            self.assertEqual(cube.isVisible(), floating)
            self.assertTrue(self.host.tasks.busy)
        cube.leave()
        until(lambda: not self.host.tasks.busy)
        self.assertEqual(self.store.messages(self.key)[-1]["status"], "complete")

    def test_folded_error_surfaces_and_releases_temporary_cube(self):
        panel = self.host.voice = VoicePanel(self.host, self.key, demo=True)
        panel.show()
        panel.collapse()
        self.assertFalse(self.host.cube.call_controls[1].isEnabled())
        panel.failure("Audio device offline")
        self.assertTrue(panel.isVisible())
        self.assertFalse(self.host.cube.isVisible())
        self.assertIsNone(self.host.cube.folded)
        self.assertEqual(panel.detail.text(), "Audio device offline")
        panel.close()

    def test_live_webrtc_payload_and_audio_only_opt_out(self):
        from windows.live_rtc import create_body
        text = "v=0\r\nm=audio 9 RTP\r\nm=video 9 RTP\r\na=rtpmap:99 H264/90000\r\nm=application 9 DTLS\r\n"
        params = start(self.key, "quartz", "ru", "gpt-6.2-sol")
        body = create_body(params, text)
        self.assertEqual(set(body), {"session", "transport"})
        self.assertEqual(body["transport"], dict(type="webrtc", sdp=text))
        self.assertEqual(body["session"]["audio"], {"output": {"voice": "quartz"}})
        self.assertEqual(body["session"]["delegation"], params["session"]["delegation"])
        self.assertIn("format", params["session"]["audio"])
        with self.assertRaises(ValueError):
            create_body(params, text.replace("H264", "VP8"))
        settings = VoicePreferences(self.host)
        self.addCleanup(settings.deleteLater)
        self.assertFalse(settings.audio_only.isChecked())
        settings.audio_only.setChecked(True)
        self.assertTrue(self.store.get("voice.audioOnly"))
        live = Live(self.host, self.key, self.host)
        self.addCleanup(live.close)
        with (patch.object(self.host.tasks.vault, "read", return_value="fixture"),
              patch.object(live.audio, "start"), patch.object(live.mic, "start"),
              patch.object(live.ws, "open") as socket, patch("windows.live.LiveRTC") as peer):
            live.connect("quartz", "ru", "gpt-6.2-sol")
            socket.assert_not_called()
            live.uplink(b"\x00" * 960)
            socket.assert_called_once()
            peer.assert_not_called()

    def test_live_screen_is_local_until_confirmation_then_cube_stops_without_hangup(self):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QColor, QImage, QPainter
        from unittest.mock import Mock

        self.store.set("voice.mode", "live")
        panel = self.host.voice = VoicePanel(self.host, self.key, demo=True)
        panel.channel = Mock(running=True, closed=False)
        panel.show()
        panel.show_phase("listening")
        card = panel.screen_card

        def gallery(name):
            folder = os.getenv("PM_SCREEN_GALLERY")
            if folder:
                self.app.processEvents()
                target = Path(folder)
                target.mkdir(exist_ok=True, parents=True)
                self.assertTrue(panel.grab().save(str(target / (name + ".png"))))

        sample = QImage(640, 360, QImage.Format_RGB32)
        sample.fill(QColor("#182438"))
        paint = QPainter(sample)
        for i in range(1, 10):
            height = (i % 4 + 1) * 14 + i * 9
            paint.fillRect(132+i*33, 244-height, 20, height, QColor("#52e1ca"))
        paint.end()
        try:
            self.assertFalse(panel.eye.isEnabled())
            card.feedback(dict(op="video", available=True))
            self.assertTrue(panel.eye.isEnabled())
            with patch("windows.live_screen.QWindowCapture.capturableWindows", return_value=[]):
                panel.eye.click()
            self.assertEqual(card.stage, "choosing")
            self.assertIsNone(card.source)
            card.choice.setCurrentIndex(0)
            card.accept(sample)
            card.preview.region = QRectF(.25, .25, .5, .5)
            card.refresh()
            gallery("windows-preview")
            self.assertEqual(card.stage, "preview")
            panel.channel.share.assert_not_called()
            panel.channel.frame.assert_not_called()
            card.go.click()
            token = card.token
            card.accept(sample)
            panel.channel.share.assert_called_once_with(token)
            jpg, submitted = panel.channel.frame.call_args.args
            decoded = QImage.fromData(jpg)
            self.assertEqual((decoded.width(), decoded.height(), submitted), (320, 180, token))
            self.assertEqual(card.stage, "starting")
            card.feedback(dict(op="sharing", id=token))
            self.assertEqual(card.stage, "live")
            gallery("windows-live")
            self.assertFalse(self.store.chat(self.key).attachments)
            panel.collapse()
            self.assertTrue(self.host.cube.stop_video.isVisible())
            if folder := os.getenv("PM_SCREEN_GALLERY"):
                self.app.processEvents()
                self.host.cube.grab().save(str(Path(folder)/"windows-cube.png"))
            self.host.cube.stop_video.click()
            self.assertIsNone(card.token)
            panel.channel.share.assert_called_with(None)
            panel.channel.close.assert_not_called()
            card.feedback(dict(op="sharing", id=token))
            card.accept(sample)
            self.assertEqual(panel.channel.frame.call_count, 1)
            self.assertTrue(card.preview.frame.isNull())
            self.assertFalse(self.host.cube.stop_video.isVisible())
            self.assertFalse(self.store.chat(self.key).attachments)
            self.assertFalse(self.store.chat(self.key).has_messages)
            self.assertFalse((self.store.profile.root / "clipboard").exists())
            panel.restore()
            with patch("windows.live_screen.QWindowCapture.capturableWindows", return_value=[]):
                panel.eye.click()
            card.accept(sample)
            panel.collapse()
            self.assertEqual(card.stage, "off")
            self.assertEqual(panel.channel.frame.call_count, 1)
        finally:
            panel.close()

    def test_live_rtc_one_offer_only_and_no_charge_before_mic(self):
        from windows.live_rtc import LiveRTC, PEER
        from unittest.mock import Mock
        from PySide6.QtNetwork import QNetworkRequest

        live = Live(self.host, self.key, self.host)
        self.addCleanup(live.close)
        with (patch.object(self.host.tasks.vault, "read", return_value="fixture"),
              patch.object(live.audio, "start"), patch.object(live.mic, "start"),
              patch.object(live.ws, "open") as socket, patch("windows.live.LiveRTC") as factory):
            live.connect("quartz", "ru", "gpt-6.2-sol")
            factory.return_value.begin.assert_not_called()
            live.uplink(bytes(960))
            live.uplink(bytes(960))
            factory.return_value.begin.assert_called_once_with("fixture", live.initial)
            socket.assert_not_called()
        if not os.getenv("PM_LIVE_PEER_CHECK"):
            return
        self.assertTrue(PEER.is_file())
        rtc = LiveRTC()
        errors = []
        rtc.failure.connect(errors.append)
        reply = Mock()
        reply.attribute.return_value = 403
        with patch.object(rtc.network, "post", return_value=reply) as post:
            rtc.begin("private-fixture", start(self.key, "quartz", "ru", "gpt-6.2-sol"))
            until(lambda: post.called or bool(errors), timeout=15)
            self.assertFalse(errors)
            post.assert_called_once()
            request, data = post.call_args.args
            self.assertEqual(request.url().toString(), "https://api.openai.com/v1/live/sessions")
            self.assertEqual(request.attribute(QNetworkRequest.RedirectPolicyAttribute),
                             QNetworkRequest.ManualRedirectPolicy)
            self.assertIn("H264/90000", json.loads(data)["transport"]["sdp"])
            self.assertNotIn(b"private-fixture", data)
            self.assertNotIn("private-fixture", str(rtc.peer.arguments()))
            rtc.answered()
            self.assertEqual(len(errors), 1)
            self.assertIn("403", errors[0])
            post.assert_called_once()

    def test_screen_pause_disconnect_and_invalid_crop(self):
        from windows.live_screen import Selection, interrupts_capture
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QImage

        for code in (2, 4, 6, 7):
            self.assertTrue(interrupts_capture(0x02B1, code))
        self.assertTrue(interrupts_capture(0x0218, 4))
        self.assertFalse(interrupts_capture(0x000F, 7))
        frame = QImage(400, 300, QImage.Format_RGB32)
        region = Selection()
        self.addCleanup(region.deleteLater)
        region.region = QRectF(.49, .49, .0001, .0001)
        with self.assertRaises(ValueError):
            region.selected(frame)

    def test_local_preview_reselection_lost_source_and_revocation(self):
        from PySide6.QtGui import QImage
        from PySide6.QtMultimedia import QVideoFrame, QVideoSink
        from unittest.mock import Mock, call

        self.store.set("voice.mode", "live")
        panel = self.host.voice = VoicePanel(self.host, self.key, demo=True)
        self.addCleanup(panel.close)
        panel.channel = Mock(running=True, closed=False)
        card = panel.screen_card
        card.feedback(dict(op="video", available=True))
        panel.show_phase("listening")
        picture = QImage(1800, 1200, QImage.Format_RGB32)
        picture.fill(0xFF449977)
        source_a, source_b = Mock(), Mock()
        source_a.description.return_value = "First"
        source_b.description.return_value = "Second"
        with (patch("windows.live_screen.QWindowCapture") as capture,
              patch("windows.live_screen.QMediaCaptureSession"),
              patch("windows.live_screen.watch_session") as watch,
              patch("windows.live_screen.QVideoSink", side_effect=lambda _: QVideoSink())):
            capture.capturableWindows.return_value = [source_a, source_b]
            capture.side_effect = lambda session: Mock()
            card.toggle()
            card.select(0)
            first = card.source
            card.sink.setVideoFrame(QVideoFrame(picture))
            card.sample()
            self.assertEqual(card.stage, "preview")
            self.assertEqual(card.preview.frame.height(), 720)
            card.select(1)
            first.stop.assert_called_once()
            card.lost(first)
            self.assertTrue(card.preview.frame.isNull())
            card.confirm()
            panel.channel.share.assert_not_called()
            card.sink.setVideoFrame(QVideoFrame(picture))
            card.sample()
            card.confirm()
            card.feedback(dict(op="sharing", id=card.token))
            panel.mute()
            card.sample()
            self.assertEqual(card.stage, "live")
            self.assertEqual(panel.channel.frame.call_count, 1)
            source_b.isValid.return_value = False
            card.sample()
            self.assertEqual(card.stage, "off")
            self.assertTrue(card.preview.frame.isNull())
            panel.channel.share.assert_called_with(None)
            self.assertEqual([item.args[1] for item in watch.call_args_list], [True, False, True, False])
            card.toggle()
            card.select(0)
            card.sink.setVideoFrame(QVideoFrame(picture))
            card.sample()
            card.confirm()
            self.store.set("consent", False)
            card.sample()
            self.assertFalse(card.timer.isActive())
            self.assertEqual(card.stage, "off")
            self.assertEqual(panel.channel.frame.call_count, 1)
            self.assertEqual(panel.channel.share.call_args_list[-1], call(None))
            panel.channel.close.assert_not_called()

    @unittest.skipUnless(os.getenv("PM_LIVE_PEER_CHECK"), "needs prepared WebRTC runtime")
    def test_voice_qt_call_and_video_reach_the_offline_peer(self):
        import subprocess
        import sys
        from unittest.mock import Mock
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QImage
        from windows.live_rtc import PEER, LiveRTC

        self.store.set("voice.mode", "live")
        panel = self.host.voice = VoicePanel(self.host, self.key, demo=True)
        self.addCleanup(panel.close)
        live = panel.channel = Live(self.host, self.key, panel)
        live.video.connect(panel.screen_card.feedback)
        errors, sound, captions, packets = [], [], [], []
        live.failed.connect(errors.append)
        live.caption.connect(lambda role, delta, _: captions.append(delta))
        rtc = LiveRTC()
        self.addCleanup(rtc.abort)
        rtc.packet.connect(lambda msg: packets.append(json.loads(msg)))
        reply = Mock()
        reply.attribute.return_value = 201
        with (patch.object(self.host.tasks.vault, "read", return_value="test-only"),
              patch.object(live.audio, "start"), patch.object(live.audio, "push", side_effect=sound.append),
              patch.object(live.mic, "start"), patch("windows.live.LiveRTC", return_value=rtc),
              patch.object(rtc.network, "post", return_value=reply) as post,
              subprocess.Popen([sys.executable, "-I", "-B", "-u", str(PEER.parents[1]/"scripts/test_live_peer.py"),
                                "--answer"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as server):
            try:
                live.connect("quartz", "ru", "gpt-6.2-sol")
                live.uplink(bytes(960))
                until(lambda: post.called or bool(errors), timeout=10)
                self.assertFalse(errors)
                offer = json.loads(post.call_args.args[1])["transport"]
                server.stdin.write(json.dumps(offer).encode() + b"\n")
                server.stdin.close()
                answer = server.stdout.readline(256_000)
                reply.readAll.return_value = answer
                reply.bytesAvailable.return_value = len(answer)
                rtc.answered()
                until(lambda: live.running or bool(errors), timeout=10)
                self.assertFalse(errors)
                card = panel.screen_card
                self.assertTrue(card.allowed())
                with patch("windows.live_screen.QWindowCapture.capturableWindows", return_value=[]):
                    card.toggle()
                image = QImage(640, 360, QImage.Format_RGB32)
                image.fill(0xFF33AAFF)
                card.accept(image)
                card.preview.region = QRectF(.25, .25, .5, .5)
                card.confirm()
                from PySide6.QtTest import QTest
                for i in range(50):
                    live.uplink((b"\x00\x1f" * 10 + b"\x00\xe1" * 10) * 24)
                    if i % 5 == 0:
                        card.accept(image)
                    QTest.qWait(20)
                until(lambda: card.stage == "live" and captions and sound, timeout=4)
                self.assertEqual(set(captions), {"320x180"})
                self.assertTrue(all(len(block) == 960 for block in sound))
                card.stop()
                live.close()
                until(lambda: packets[-1]["type"] == "session.closed", timeout=4)
                usage = packets[-1]["usage"]
                self.assertGreater(usage["mic"], 0)
                self.assertGreater(usage["images"], 0)
                self.assertEqual((usage["visible"], usage["hidden"]), (1, 1))
                self.assertFalse(errors)
                self.assertEqual(server.wait(4), 0)
                post.assert_called_once()
            finally:
                if server.poll() is None:
                    server.kill()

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

    def test_live_browser_snapshot_is_scoped_to_the_listed_document(self):
        from PySide6.QtCore import QUrl
        from windows.browser import GuardedPage

        live = Live(self.host, self.key, self.host)
        self.addCleanup(live.close)
        live.running = True
        live.send = lambda *_: None
        live.execute("list_tasks", {})
        url = "https://example.invalid/notes?private=HIDDEN_QUERY#hidden"
        markup = """<h1>Visible title</h1><p>Every day check mail</p>
            <textarea>FORM_SENTINEL</textarea><div contenteditable>EDIT_SENTINEL</div>
            <section style="opacity:0"><span>HIDDEN_SENTINEL</span></section>"""
        with patch.object(GuardedPage, "acceptNavigationRequest", lambda _,u,*a: u.scheme() in ("data","about")):
            page = self.host.panes[1].new_page("browser", key=self.key)
            def load():
                done = []
                page.engine.loadFinished.connect(done.append)
                page.engine.setHtml(markup, QUrl(url))
                until(lambda: done and not page.loading)
                self.assertTrue(done[-1])
            load()
            found = live.execute("list_browser_pages", {})["pages"]
            self.assertEqual(found[0]["url"], "https://example.invalid/notes")
            self.assertNotIn("HIDDEN_QUERY", str(found))
            args = dict(browser_id=page.uid, conversation_id=self.key, text="Summarize")
            live.pending_id = "test"
            replies = []
            with patch("windows.live.ask", return_value=True), patch.object(self.host.tasks, "start", return_value="turn") as send:
                load()
                with self.assertRaises(ValueError):
                    live.send_page(args, "test", replies.append)
                send.assert_not_called()
                live.execute("list_browser_pages", {})
                live.send_page(args, "test", replies.append)
                until(lambda: replies)
                self.assertEqual(replies[0]["status"], "queued")
                prompt = send.call_args.args[1]
                self.assertIn("Visible title", prompt)
                self.assertIn("> Every day check mail", prompt)
                self.assertNotIn("SENTINEL", prompt)
                self.assertNotIn("HIDDEN_QUERY", prompt)
                send.assert_called_once()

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

    def test_local_controls_a_running_task_and_handles_late_correction(self):
        v = self.session()
        v.echo = None
        v.set_state("listening")
        self.store.update(self.key, draft="untouched")
        with patch.object(v.speaker, "say") as say:
            v.heard("First task", True)
            v.send()
            run = self.host.tasks.running[self.key]
            self.assertEqual(run.turn, v.turn)
            self.assertEqual(v.state, "listening")
            v.heard("Task status?", True)
            v.send()
            say.assert_called_with("The task is running.")
            v.reply_done()
            v.echo = None
            run.steering = str(uuid4())
            with patch.object(run.pipe, "request", side_effect=self.reply_to_steer) as rpc:
                v.heard("Keep it short", True)
                v.send()
            self.assertEqual(rpc.call_args.args[1]["request_id"], run.turn)
            self.assertEqual(rpc.call_args.args[1]["text"], "Keep it short")
            self.assertEqual(self.store.chat(self.key).draft, "untouched")
            v.reply_done()
            v.echo = None
            v.heard("Add the date", False)
            until(lambda: not self.host.tasks.busy)
            self.assertTrue(v.waiting_answer)
            v.heard("Add the date", True)
            v.send()
            self.assertFalse(self.host.tasks.busy)
            self.assertIn("wasn't sent", say.call_args.args[0])
            v.reply_done()
            self.assertIn("First task", say.call_args.args[0])
            self.assertFalse(v.waiting_answer)
            self.assertEqual(self.store.chat(self.key).draft, "untouched")

    @staticmethod
    def reply_to_steer(method, payload, callback):
        if method != "steer":
            raise AssertionError("Unexpected RPC")
        callback(steer_receipt(payload), None)

    def test_free_speech_attach_and_cancel(self):
        tasks = self.host.tasks
        tasks.start(self.key, "Independent work")
        v = self.session()
        v.echo = None
        v.policy = "manual"
        v.set_state("listening")
        v.heard("Останови задачу!", True)
        v.send(False)
        self.assertFalse(tasks.running[self.key].stopping)
        with patch.object(v.speaker, "say") as say:
            v.send()
            say.assert_called_with("Cancellation requested.")
            self.assertTrue(tasks.running[self.key].stopping)
            until(lambda: not tasks.busy)
            self.assertFalse(v.closed)

    def test_silent_live_keeps_input_transcripts_and_real_mock_tasks(self):
        signal = b"\x01\x0f" * 720
        for audio_only in (False, True):
            self.store.set("voice.audioOnly", audio_only)
            self.store.update(self.key, draft="still mine")
            live = Live(self.host, self.key, self.host)
            self.addCleanup(live.close)
            sent, captions, phases = [], [], []
            live.send = sent.append
            live.caption.connect(lambda role, delta, _, sink=captions: sink.append((role, delta)))
            live.phase.connect(phases.append)
            with (
                patch.object(self.host.tasks.vault, "read", return_value="fixture"),
                patch.object(live.mic, "start"),
                patch.object(live.ws, "open") as socket,
                patch("windows.live.LiveRTC") as rtc,
                patch.object(live.audio, "start") as speaker,
                patch.object(live.audio, "push") as output,
            ):
                self.assertTrue(live.set_replies_muted(True))
                live.connect("quartz", "en", "gpt-6.2-sol")
                self.assertEqual(live.initial["session"]["audio"]["output"]["voice"], "quartz")
                self.assertEqual(live.initial["session"]["delegation"]["responses"]["model"], "gpt-6.2-sol")
                live.uplink(signal)
                self.assertEqual(socket.call_count, int(audio_only))
                self.assertEqual(rtc.return_value.begin.call_count, int(not audio_only))
                live.receive(json.dumps({"type": "session.started"}))
                self.assertEqual(phases[-1], "listening")
                self.assertFalse(live.opening)
                self.assertEqual(sent, [])
                live.uplink(signal)
                self.assertEqual(sent[-1]["type"], "session.input_audio.append")
                self.assertFalse(live.mic.muted)
                packet = json.dumps(dict(type="session.output_audio.delta", delta=base64.b64encode(signal).decode()))
                live.receive(packet)
                live.playing(0.9)
                speaker.assert_not_called()
                output.assert_not_called()
                self.assertEqual(phases[-1], "listening")
                live.receive(json.dumps(dict(type="session.input_transcript.delta", delta="Do it")))
                live.receive(json.dumps(dict(type="session.output_transcript.delta", delta="Done")))
                self.assertEqual(captions, [("me", "Do it"), ("pm", "Done")])
                live.execute("list_tasks", {})
                request = command(args=dict(conversation_id=self.key, text="Silent test"))
                for kind in ("created", "output_item.done", "completed"):
                    live.receive(json.dumps(event(kind, call=request)))
                self.assertTrue(self.host.tasks.busy)
                until(lambda call=live: not self.host.tasks.busy and not call.busy)
                self.assertEqual(self.store.messages(self.key)[-1]["status"], "complete")
                self.assertEqual(self.store.chat(self.key).draft, "still mine")
                self.assertTrue(any(p.get("type") == "response.item.create" for p in sent))
                self.assertTrue(live.set_replies_muted(False))
                speaker.assert_called_once()
                output.assert_not_called()
                live.receive(packet)
                output.assert_called_once_with(signal)
                live.audio.backlog.extend(signal)
                live.audio.audible = True
                live.mute(True)
                live.set_replies_muted(True)
                self.assertFalse(live.audio.backlog)
                self.assertFalse(live.audio.audible)
                self.assertTrue(live.mic.muted)
                self.assertEqual(phases[-1], "paused")
                live.receive(packet)
                self.assertEqual(output.call_count, 1)
                live.mute(False)
                self.assertTrue(live.replies_muted)
                self.assertEqual(phases[-1], "listening")
                self.assertFalse(live.closed)
                speaker.side_effect = ValueError("Speaker unavailable")
                self.assertFalse(live.set_replies_muted(False))
                self.assertTrue(live.replies_muted and live.running)
                self.assertFalse(live.muted)
                live.close()

    def test_live_speaker_panel_and_cube_share_only_one_call(self):
        from PySide6.QtWidgets import QMenu

        self.store.set("voice.mode", "live")
        self.store.set("voice.live", "quartz")
        self.host.duck.set_style("duck")
        settings = VoicePreferences(self.host)
        self.addCleanup(settings.deleteLater)
        settings.quiet_once.setChecked(True)
        self.assertTrue(self.host.quiet_next_live)
        menu = QMenu()
        self.addCleanup(menu.deleteLater)
        self.host.reply_sound_action(menu)
        self.assertTrue(menu.actions()[0].isChecked())
        cube = self.host.cube
        with patch.object(self.host.tasks.vault, "has", return_value=True), patch.object(VoicePanel, "begin"):
            self.host.voice_for(self.key, self.host)
            QApplication.processEvents()
            panel = self.host.voice
            panel.demo = True
            self.assertFalse(self.host.quiet_next_live)
            self.assertTrue(panel.replies_muted)
            live = panel.channel = Live(self.host, self.key, panel)
            live.set_replies_muted(True)
            live.running = True
            live.send = lambda *_: None
            live.phase.connect(panel.show_phase)
            panel.show_phase("listening")
            self.assertTrue(panel.reply_button.isVisible())
            self.assertNotEqual(panel.mic.accessibleName(), panel.reply_button.accessibleName())
            panel.append("pm", "Silent reply")
            self.assertIn("Silent reply", panel.detail.text())
            self.assertTrue(panel.log.isEnabled())
            panel.collapse()
            self.assertTrue(cube.reply_sound.isVisible())
            self.assertEqual(cube.reply_sound.toolTip(), panel.reply_button.accessibleName())
            for other in cube.call_controls:
                self.assertFalse(cube.reply_sound.geometry().intersects(other.geometry()))
                self.assertTrue(cube.rect().contains(other.geometry()))
            self.assertTrue(cube.rect().contains(cube.reply_sound.geometry()))
            cube.reply_sound.click()
            self.assertFalse(panel.replies_muted or live.replies_muted or panel.muted)
            live.playing(0.8)
            self.assertEqual(panel.phase, "speaking")
            cube.reply_sound.click()
            self.assertEqual(panel.phase, "listening")
            self.assertEqual(self.host.duck.sample()["mood"], "listening")
            cube.call_controls[1].click()
            self.assertTrue(panel.muted and panel.replies_muted)
            cube.call_controls[0].click()
            self.assertTrue(panel.isVisible() and not cube.reply_sound.isVisible())
            panel.reply_button.click()
            self.assertFalse(panel.replies_muted)
            self.assertTrue(panel.muted)
            panel.reply_button.click()
            panel.close()
            self.assertEqual(self.store.get("voice.live"), "quartz")
            self.host.voice_for(self.key, self.host)
            self.host.voice.demo = True
            self.assertFalse(self.host.voice.replies_muted)
            self.host.voice.close()
        self.store.set("voice.mode", "local")
        local = self.host.voice = VoicePanel(self.host, self.key, demo=True)
        self.assertIsNone(local.reply_button)
        local.close()

    def test_live_start_steer_status_cancel_and_end(self):
        live = Live(self.host, self.key, self.host)
        self.addCleanup(live.close)
        live.running = True
        live.send = lambda *_: None
        live.execute("list_tasks", {})
        self.store.update(self.key, draft="kept")
        args = dict(conversation_id=self.key)
        created = live.execute("send_task_message", dict(**args, text="New task"))
        run = self.host.tasks.running[self.key]
        self.assertEqual(created["turn"], run.turn)
        self.assertEqual(live.execute("task_status", args)["status"], "running")
        run.steering = str(uuid4())
        with patch.object(run.pipe, "request", side_effect=self.reply_to_steer):
            updated = live.execute("send_task_message", dict(**args, text="Correction"))
        self.assertEqual(updated["turn"], run.turn)
        self.assertEqual(live.execute("stop_task", args)["status"], "cancellation_requested")
        self.assertTrue(run.stopping)
        until(lambda: not self.host.tasks.busy)
        self.assertEqual(self.store.chat(self.key).draft, "kept")
        live.execute("list_tasks", {})
        live.execute("send_task_message", dict(**args, text="Background work"))
        live.close()
        self.assertTrue(self.host.tasks.busy)
        until(lambda: not self.host.tasks.busy)
        self.assertEqual(self.store.messages(self.key)[-1]["status"], "complete")
