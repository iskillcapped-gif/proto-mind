"""End-to-end, offline Codex turns with per-conversation chat video evidence."""
from __future__ import annotations

import base64
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4
import wave

from proto_mind import native_bridge, native_codex
from proto_mind.config import ProtoMindConfig
from proto_mind.native_agent import FULL_ACCESS_CONFIRMATION, PROJECT_CONFIRMATION
from proto_mind.native_chat_videos import VIDEO_SCHEMA, MAX_VIDEO_MS, binding, groups, intervals
from proto_mind.native_show_me import ShowMe
from proto_mind.tests.test_native import FakeRPC


class ChatVideoTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.state = self.root / "state"
        self.packets = self.state / "ShowMePackets"
        self.packets.mkdir(parents=True)
        self.chat = str(uuid4())
        self.events = []
        self.rpcs = []
        test = self

        class ClipRPC(FakeRPC):
            def __init__(self, *args, full_access=False, project=False, computer_use=None):
                super().__init__(*args)
                self.agent_mode = "project" if project else "full_access" if full_access else "chat"
                self.computer_use_tools = set()
                self.model_data[0]["inputModalities"] = ["text", "image", "audio"]
                test.rpcs.append(self)

            def request(self, method, params=None, **kwargs):
                if method == "thread/start":
                    self.thread_id = str(uuid4())
                    self.reset_events()
                data = super().request(method, params, **kwargs)
                if method == "thread/start" and self.agent_mode != "chat":
                    if self.agent_mode == "project":
                        data.update(sandbox=dict(type="workspaceWrite", networkAccess=False, writableRoots=[],
                                                 excludeTmpdirEnvVar=True, excludeSlashTmp=True),
                                    approvalPolicy="on-request", approvalsReviewer="user")
                    else:
                        data.update(sandbox=dict(type="dangerFullAccess"))
                return data

        self.enterContext(patch.object(native_codex, "find_codex_executable", return_value="/test/codex"))
        self.enterContext(patch.object(ProtoMindConfig, "from_env", return_value=ProtoMindConfig(
            data_dir=self.root / "pm/proto_mind/data")))
        self.backend = native_bridge.NativeBackend(
            self.root / "pm", self.state, subscription_factory=lambda s: native_codex.CodexSubscription(
                s, transport_factory=ClipRPC))
        self.addCleanup(self.backend.close)

    def batch(self, durations, audio=(), mode="chat"):
        batch = str(uuid4())
        clips = []
        for i, duration in enumerate(durations):
            parts = []
            for j, (start, end) in enumerate(intervals(duration)):
                row = dict(version=1, conversation=self.chat, mode=mode, start=start, end=end, replay=False,
                           video=binding(batch, len(durations), i, duration, j),
                           frames=[dict(ms=start, jpeg=base64.b64encode(b"\xff\xd8\xff" + bytes([i, j]) + b"\xff\xd9").decode())])
                if i in audio:
                    out = io.BytesIO()
                    with wave.open(out, "wb") as stream:
                        stream.setparams((1, 2, 16000, 0, "NONE", ""))
                        stream.writeframes(bytes([i+1]) * ((end-start) * 32))
                    row["audio"] = base64.b64encode(out.getvalue()).decode()
                raw = json.dumps(row).encode()
                packet = str(uuid4())
                (self.packets / (packet + ".json")).write_bytes(raw)
                parts.append(dict(id=packet, sha256=hashlib.sha256(raw).hexdigest()))
            clips.append(dict(duration=duration, sound=i in audio, parts=parts))
        return dict(schema=VIDEO_SCHEMA, id=batch, clips=clips, requests=len(groups(durations)))

    def send(self, batch, **changes):
        params = dict(conversation_id=self.chat, text="Compare these videos", cloud_consent=True, provider="codex",
                      model="fixture-model", show_me=batch)
        return self.backend.dispatch("process", {**params, **changes}, self.events.append, str(uuid4()))

    def calls(self, method):
        return [p for r in self.rpcs for m, p in r.calls if m == method]

    def test_multiple_videos_one_request_mute_and_timestamps(self):
        ref = self.batch([200, 300, 450], audio=(0, 2))
        result = self.send(ref)
        self.assertEqual(result["show_me"], ref)
        turn, = self.calls("turn/start")
        items = turn["input"]
        self.assertEqual([r["text"] for r in items if r["type"] == "text" and r["text"].startswith("Video ")
                          and " · " in r["text"]], [f"Video {i} · 0.000 s" for i in [1, 2, 3]])
        self.assertEqual(len([r for r in items if r["type"] == "image"]), 3)
        sound, = [r["url"] for r in items if r["type"] == "audio"]
        with wave.open(io.BytesIO(base64.b64decode(sound.split(",")[1]))) as wav:
            self.assertEqual(wav.readframes(16000), b"\x01"*6400 + b"\x03"*14400)
        self.assertNotIn(ref["id"], str(turn))
        self.assertNotIn("base64,", str(result))

    def test_interval_limits_and_tail(self):
        for ms in [1, 180000, 180001, 360001, MAX_VIDEO_MS]:
            spans = intervals(ms)
            self.assertEqual(spans[0][0], 0)
            self.assertEqual(spans[-1][1], ms)
            self.assertTrue(all(0 < b-a <= 180000 for a, b in spans))
            self.assertTrue(all(a[1] == b[0] for a, b in zip(spans, spans[1:])))
        for invalid in [[], [True], [1]*7, [0], [MAX_VIDEO_MS, 1]]:
            with self.assertRaises(ValueError):
                groups(invalid)

    def test_long_video_private_observations_and_one_durable_turn(self):
        ref = self.batch([360001, 1000])
        result = self.send(ref)
        self.assertEqual(result["show_me"], ref)
        threads = self.calls("thread/start")
        self.assertEqual([s["ephemeral"] for s in threads], [True, True, False])
        self.assertTrue(all(s["sandbox"] == "read-only" and "dynamicTools" not in s for s in threads))
        turns = self.calls("turn/start")
        self.assertEqual(len(turns), 3)
        self.assertIn("Earlier groups", str(turns[-1]))
        self.assertEqual(str(turns[-1]).count("Hello operator."), 2)
        self.assertIn("Video 1 · 240.000 s", str(turns[-1]))
        self.assertIn("Video 2 · 0.000 s", str(turns[-1]))
        self.assertEqual([e["index"] for e in self.events if e["event"] == "video_progress"], [1, 2, 3])
        self.assertEqual("".join(e["delta"] for e in self.events if e["event"] == "answer_delta"), "Hello operator.")

    def test_reordering_tampering_and_show_me_cross_use_fail_before_send(self):
        batch = self.batch([180001, 180001])
        item = batch["clips"][0]["parts"][0]
        with self.assertRaises(ValueError):
            ShowMe.read(self.state, item, conversation=self.chat, mode="chat")
        batch["clips"].reverse()
        with self.assertRaises(ValueError):
            self.send(batch)
        batch["clips"].reverse()
        with self.assertRaises(ValueError):
            self.send(batch, conversation_id=str(uuid4()))
        with self.assertRaises(ValueError):
            self.send(batch, provider="claude")
        with self.assertRaises(ValueError):
            self.send(batch, cloud_consent=False)
        with self.assertRaises(ValueError):
            self.send({**batch, "requests": 1})
        with self.assertRaises(ValueError):
            self.send(batch, text="/help")
        last = batch["clips"][-1]["parts"][-1]["id"]
        (self.packets / (last + ".json")).write_bytes(b"{}")
        with self.assertRaises(ValueError):
            self.send(batch)
        self.assertFalse(self.calls("turn/start"))

    def test_no_hidden_model_switch_no_dropped_audio(self):
        rpc = self.backend.subscription.connect()
        batch = self.batch([1000], audio=(0,))
        for modalities, reason in [(["text"], "image input"), (["text", "image"], "audio input")]:
            rpc.model_data[0]["inputModalities"] = modalities
            with self.assertRaisesRegex(ValueError, reason):
                self.send(batch)
        self.assertFalse(self.calls("turn/start"))

    @patch.object(native_codex, "discover_computer_use", return_value={})
    def test_only_final_pass_uses_granted_access(self, _):
        workspace = self.root / "work"
        workspace.mkdir()
        for mode, confirmation in [("project", PROJECT_CONFIRMATION), ("full_access", FULL_ACCESS_CONFIRMATION)]:
            with self.subTest(mode=mode):
                self.chat = str(uuid4())
                grant = self.backend.dispatch("agent_access", dict(
                    conversation_id=self.chat, mode=mode, workspace_root=str(workspace),
                    confirmation=confirmation, cloud_consent=True), lambda _: None, str(uuid4()))
                batch = self.batch([180001], mode=mode)
                result = self.send(batch, workspace_root=str(workspace), access_mode=mode,
                                   access_token=grant["token"], agent_contract_version=3,
                                   **({"workspace_tools_version": 1} if mode == "full_access" else {}))
                self.assertEqual(result["show_me"], batch)
                first, final = self.calls("thread/start")[-2:]
                self.assertTrue(first["ephemeral"])
                self.assertEqual(first["sandbox"], "read-only")
                self.assertNotIn("dynamicTools", first)
                self.assertEqual(final["cwd"], str(workspace))
                self.assertFalse(final["ephemeral"])
                self.assertIn("Earlier groups", str(self.calls("turn/start")[-1]))

    def test_no_partial_answer_or_retry_if_first_observation_fails(self):
        batch = self.batch([180001])
        rpc = self.backend.subscription.connect()
        with patch.object(rpc, "next_event", side_effect=native_codex.CodexConnectionError("stream closed")):
            with self.assertRaisesRegex(native_codex.CodexConnectionError, "No automatic retry"):
                self.send(batch)
        self.assertEqual(len(self.calls("turn/start")), 1)
        self.assertFalse(any(e["event"] == "answer_delta" for e in self.events))
        self.assertEqual(len(self.calls("turn/interrupt")), 1)

    def test_six_videos_two_hours_all_groups_reach_one_answer(self):
        ref = self.batch([3600000, 1800000, 900000, 540000, 180000, 180000])
        self.assertEqual(ref["requests"], 40)
        self.send(ref)
        calls = self.calls("turn/start")
        self.assertEqual(len(calls), 40)
        self.assertEqual(len([s for s in self.calls("thread/start") if not s["ephemeral"]]), 1)
        final = json.dumps(calls[-1]["input"], ensure_ascii=False)
        self.assertEqual(final.count("Hello operator."), 39)
        self.assertIn("Video 6 · 0.000 s", final)

    def test_stop_while_waiting_for_remote_id_interrupts_once(self):
        batch = self.batch([180001])
        rpc = self.backend.subscription.connect()
        send = rpc.request

        def stop(method, *args, **kwargs):
            if method == "turn/start":
                self.backend.cancel(self.backend.active_request)
            return send(method, *args, **kwargs)

        with patch.object(rpc, "request", side_effect=stop):
            with self.assertRaises(native_codex.TurnCancelled):
                self.send(batch)
        self.assertEqual(len(self.calls("turn/start")), 1)
        self.assertEqual(self.calls("turn/interrupt"), [{"threadId": rpc.thread_id, "turnId": "turn"}])

    def test_stop_before_second_part_never_resends(self):
        batch = self.batch([180001])
        notify = self.events.append

        def stop(event):
            notify(event)
            if event["event"] == "video_progress" and event["index"] == 2:
                self.backend.cancel(event["request_id"])

        self.events = type("Sink", (), {"append": staticmethod(stop)})()
        with self.assertRaises(native_codex.TurnCancelled):
            self.send(batch)
        self.assertEqual(len(self.calls("turn/start")), 1)
