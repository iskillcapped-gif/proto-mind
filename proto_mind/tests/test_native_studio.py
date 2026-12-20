"""Synthetic media, mocked vendor responses and a real loopback OAuth callback. No cloud calls."""

import base64
import copy
import hashlib
import http.client
import json
import math
import struct
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from proto_mind import native_studio as core
from proto_mind import studio_catalog as catalog
from proto_mind import studio_login as login
from proto_mind import studio_mcp as mcp
from proto_mind import studio_render as render
from proto_mind import studio_services as services


def plan(*items, ratio="16:9"):
    return {"items": list(items), "ratio": ratio}


def track(model, **kwargs):
    return {
        "kind": catalog.MODELS[model]["kind"],
        "prompt": "Twilight",
        "model": model,
        **kwargs,
    }


def speech_file(path):
    with wave.open(str(path), "wb") as stream:
        stream.setparams((1, 2, 22050, 0, "NONE", ""))
        stream.writeframes(
            b"".join(
                struct.pack("<h", round(4200 * math.sin(i * 0.12)))
                for i in range(22050)
            )
        )
    return path


def tiny_clip(path):
    av = render._av()
    with av.open(str(path), mode="w", format="mp4") as container:
        video = container.add_stream("mpeg4", rate=12)
        video.width, video.height = 96, 64
        for i in range(12):
            frame = av.VideoFrame(96, 64, "yuv420p")
            for p, level in zip(frame.planes, [40 + i * 10, 140, 110]):
                p.update(bytes([level]) * p.buffer_size)
            frame.pts = i
            container.mux(video.encode(frame))
        container.mux(video.encode())
    return path


class Plans(unittest.TestCase):
    def test_direction_is_scoped_to_a_media_brief(self):
        for lang in ("Студия", "Studio"):
            self.assertEqual(
                catalog.direction_for(f"🎬 {lang} · Test"), catalog.DIRECTOR
            )
        for text in (
            "Пульс, создай короткий трейлер",
            "Generate a video of a river",
            "Сделай мне музыку",
        ):
            self.assertIn("pm-media", catalog.direction_for(text))
        for text in (
            "Что это за видео?",
            "Create a music player",
            "сделай видео через ffmpeg",
            "describe a song",
        ):
            self.assertEqual(catalog.direction_for(text), "")

    def test_drafts_only_take_text_and_media_kinds(self):
        item = dict(kind="music", prompt="No vocals", duration=12)

        def fenced(data):
            return (
                "Narrative\n"
                + chr(96) * 3
                + "pm-media\n"
                + json.dumps(plan(data))
                + "\n"
                + chr(96) * 3
            )

        draft = catalog.draft_from_text(fenced(item), {"music": "suno_song"})
        self.assertEqual(draft["items"][0]["model"], "suno_song")
        self.assertEqual(draft["items"][0]["duration"], 15)
        for key in (
            "asset",
            "command",
            "model",
            "path",
            "api_key",
            "reference",
            "voice",
            "url",
        ):
            with self.assertRaises(ValueError, msg=key):
                catalog.draft_from_text(fenced({**item, key: str(uuid4())}))
        for data in (
            plan(),
            plan(*[item] * 13),
            plan(track("veo", duration=5)),
            plan(track("omni", duration=True)),
            plan(track("seedance", offset=5)),
            plan(track("flash", voice="bad/voice")),
            plan(track("fx", prompt="")),
            plan(track("fx", level=150)),
            plan(track("gen45", resolution="4K")),
        ):
            with self.assertRaises(ValueError, msg=str(data)):
                catalog.validate_plan(data)

    def test_known_contracts_all_models(self):
        for key, model in catalog.MODELS.items():
            item = catalog.validate_plan(plan(track(key)))["items"][0]
            with self.subTest(key=key):
                self.assertEqual(model["kind"], item["kind"])
                self.assertIn(model["route"], catalog.PROVIDERS)
                self.assertIn(catalog.estimate(item)["unit"], ("USD", "credits"))
                self.assertEqual(item, catalog.validate_plan(plan(item))["items"][0])
        self.assertEqual(catalog.estimate(track("seedance", duration=5))["value"], 1.5)

    def test_defaults_and_pure_reads(self):
        with tempfile.TemporaryDirectory() as temp:
            backend = SimpleNamespace(
                closing=threading.Event(), state_dir=Path(temp).resolve()
            )

            def request(op, **fields):
                return core.dispatch(
                    backend,
                    dict(chat=str(uuid4()), op=op, **fields),
                    lambda _: None,
                    "id",
                )

            self.assertIn("models", request("catalog"))
            self.assertFalse(request("state")["jobs"])
            self.assertFalse(list(backend.state_dir.iterdir()))
            request("defaults", defaults={"video": "gen45"})
            self.assertEqual(request("state")["defaults"]["video"], "gen45")
            with self.assertRaises(ValueError):
                request("defaults", defaults={"video": "suno_song"})
            self.assertEqual(request("state")["defaults"]["video"], "gen45")


class Jobs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.profile = self.root / "profile"
        self.profile.mkdir()
        self.chat = str(uuid4())
        self.events = []
        self.studio = core.Studio(
            self.profile,
            self.chat,
            emit=lambda arg: self.events.append(copy.deepcopy(arg)),
        )

    def require_av(self):
        try:
            render._av()
        except ValueError:
            self.skipTest("Media wheel not installed")

    def test_wrong_chat_expired_changed_no_credentials(self):
        self.assertFalse((self.profile / core.ROOT).exists())
        q = self.studio.quote(plan(track("omni"), track("fx")), ru=True)
        self.assertEqual(q["routes"], ["eleven", "google"])
        self.assertIn("Twilight", q["review"])
        self.assertFalse((self.profile / core.ROOT).exists())
        foreign = core.Studio(self.profile, str(uuid4()))
        altered = copy.deepcopy(q)
        altered["plan"]["items"][1]["prompt"] = "something else"
        with patch.object(services, "create") as submit:
            for studio, request, keys in [
                (foreign, q, {}),
                (self.studio, altered, {}),
                (self.studio, q, {"eleven": "x"}),
            ]:
                with self.assertRaises(ValueError):
                    studio.run(request, keys)
            with patch.object(time, "time", return_value=q["created"] + 1802):
                with self.assertRaises(ValueError):
                    self.studio.run(q, {"eleven": "x", "google": "x"})
            submit.assert_not_called()

    def test_import_verification_and_replay(self):
        self.require_av()
        audio = speech_file(self.root / "input.wav")
        asset = self.studio.import_file(str(audio))
        q = self.studio.quote(plan({"kind": "music", "asset": asset["id"]}))
        self.assertFalse(q["routes"])
        with patch.object(services, "create") as create:
            job = self.studio.run(json.loads(json.dumps(q)), {})
            self.assertEqual(job["status"], "ready", job)
            self.assertEqual(self.studio.resolve(job["output"])[1]["kind"], "audio")
            self.assertTrue(audio.is_file())
            with self.assertRaises(ValueError):
                self.studio.run(q, {})
            create.assert_not_called()
        foreign = core.Studio(self.profile, str(uuid4()))
        with self.assertRaises(ValueError):
            foreign.resolve(asset["id"])
        path, _ = self.studio.resolve(asset["id"])
        with path.open("r+b") as file:
            file.write(b"FAKE")
        with self.assertRaises(ValueError):
            self.studio.resolve(asset["id"])
        for value in ("..", str(uuid4()) + "/x", "", 99, None):
            with self.assertRaises(ValueError):
                self.studio.resolve(value)

    def test_two_clips_and_sound_real_mix(self):
        self.require_av()
        clip = self.studio.import_file(str(tiny_clip(self.root / "one.mp4")))
        sound = self.studio.import_file(str(speech_file(self.root / "score.wav")))
        shot = {"asset": clip["id"], "kind": "video"}
        music = {"asset": sound["id"], "kind": "music", "offset": 1}
        q = self.studio.quote(plan(shot, shot, music, ratio="9:16"))
        job = self.studio.run(q, {})
        self.assertEqual(job["status"], "ready", job)
        path, meta = self.studio.resolve(job["output"])
        self.assertTrue(meta["audio"])
        self.assertEqual((meta["width"], meta["height"]), (720, 1280))
        self.assertAlmostEqual(meta["duration"], 2, delta=0.05)
        with render._open(path) as file:
            self.assertEqual(len(list(file.decode(video=0))), 48)
        with render._open(path) as file:
            frames = list(file.decode(audio=0))
            self.assertTrue(frames)
            self.assertFalse(any(bytes(frames[1].planes[0])[:400]))
            self.assertTrue(any(bytes(frames[-5].planes[0])[:400]))
        with self.assertRaises(ValueError):
            self.studio.quote(plan(shot, music))
        self.assertEqual(self.studio.state()["jobs"][0]["id"], job["id"])

    def test_uncertain_post_is_never_replayed_or_logged(self):
        q = self.studio.quote(plan(track("gen45")))
        with patch.object(
            services, "create", side_effect=OSError("secret-value")
        ) as create:
            job = self.studio.run(q, {"runway": "secret-value"})
            self.assertEqual(job["status"], "review")
            self.assertEqual(self.studio.recover(q["id"], {})["status"], "review")
            with self.assertRaises(ValueError):
                self.studio.run(q, {"runway": "secret-value"})
            self.assertEqual(create.call_count, 1)
            self.assertNotIn(
                "secret-value", json.dumps([self.studio.state(), self.events])
            )
            self.assertTrue(
                any(e["job"]["steps"][0]["status"] == "sending" for e in self.events)
            )

    def test_failure_keeps_clips_and_check_only_finishes_known_job(self):
        self.require_av()
        audio = speech_file(self.root / "test.wav").read_bytes()
        clip = tiny_clip(self.root / "test.mp4").read_bytes()
        q = self.studio.quote(plan(track("flash"), track("gen45")))
        responses = [
            {"bytes": audio},
            {
                "remote": "ticket-1",
                "url": "https://example.org/temporary?secret=hidden",
            },
        ]
        keys = {"eleven": "private", "runway": "private"}
        with (
            patch.object(services, "create", side_effect=responses) as submit,
            patch.object(core, "public_stream", side_effect=OSError("hidden")),
        ):
            job = self.studio.run(q, keys)
            self.assertEqual(job["status"], "review")
            self.assertEqual(len(self.studio.state()["assets"]), 1)
            self.assertEqual(
                self.studio.state()["jobs"][0]["resume_routes"], ["runway"]
            )
            with patch.object(
                services, "lookup", return_value={"bytes": clip}
            ) as lookup:
                checked = self.studio.recover(job["id"], {"runway": "private"})
                self.assertEqual(checked["status"], "ready", checked)
                self.assertEqual(lookup.call_args.args[2], "ticket-1")
            self.assertEqual(submit.call_count, 2)
        self.assertNotIn("hidden", json.dumps([self.events, self.studio.state()]))
        self.assertNotIn("private", json.dumps(self.studio.state()))
        with self.assertRaises(ValueError):
            self.studio.recover(job["id"], keys)

    def test_stop_wakes_blocked_audio_request_without_replay(self):
        q = self.studio.quote(plan(track("multilingual"), track("fx")))
        released = threading.Event()
        with patch.object(http.client, "HTTPSConnection") as channel:
            conn = channel.return_value
            conn.sock.shutdown.side_effect = lambda *_: released.set()

            def block():
                self.studio.stop.set()
                self.assertTrue(released.wait(1.5))
                raise OSError("connection closed")

            conn.getresponse.side_effect = block
            job = self.studio.run(q, {"eleven": "fake"})
            self.assertTrue(released.is_set())
            self.assertEqual(job["status"], "stopped")
            self.assertEqual(job["steps"][0]["status"], "review")
            self.assertEqual(job["steps"][1]["status"], "waiting")
            self.assertEqual(conn.request.call_count, 1)
            self.studio.stop.clear()
            self.studio.recover(job["id"], {"eleven": "fake"})
            self.assertEqual(conn.request.call_count, 1)

    def test_cancel_after_submission(self):
        q = self.studio.quote(plan(track("gen45"), track("omni")))

        def stop(*args, **kwargs):
            self.studio.stop.set()
            return {"remote": "known"}

        with patch.object(services, "create", side_effect=stop) as submit:
            job = self.studio.run(q, {"runway": "x", "google": "y"})
            self.assertEqual(job["status"], "stopped")
            self.assertEqual(submit.call_count, 1)
            self.assertEqual(job["steps"][0]["remote"], "known")
            self.assertEqual(job["steps"][1]["status"], "waiting")


class ServiceContracts(unittest.TestCase):
    def dispatch(self, key, **kwargs):
        item = catalog.validate_plan(plan(track(key, **kwargs)))["items"][0]
        return services.create(
            item,
            "9:16",
            "test-only",
            ("image/png", b"reference") if "reference" in kwargs else None,
        )

    def test_google_reference_and_music(self):
        sample = {
            "id": "offer",
            "status": "completed",
            "steps": [
                {
                    "type": "model_output",
                    "content": [
                        {"type": "video", "data": base64.b64encode(b"clip").decode()}
                    ],
                }
            ],
        }
        with patch.object(services, "_request", return_value=sample) as call:
            self.assertEqual(
                self.dispatch("omni", reference=str(uuid4()))["bytes"], b"clip"
            )
            route, _, path, fields = call.call_args.args
            self.assertEqual((route, path), ("google", "/v1beta/interactions"))
            self.assertEqual(fields["response_format"]["duration"], "6s")
            self.assertEqual(fields["response_format"]["aspect_ratio"], "9:16")
            self.assertEqual(fields["input"][0]["mime_type"], "image/png")
            self.assertEqual(fields["input"][1]["text"], "Twilight")
            self.dispatch("lyria")
            self.assertIn("Instrumental", call.call_args.args[3]["input"])
            self.assertEqual(call.call_args.args[3]["model"], "lyria-4")
        with self.assertRaises(services.Uncertain):
            services._google({"id": "job/unsafe"})
        self.assertEqual(
            services._google({"id": "G-2", "status": "in_progress"}), {"remote": "G-2"}
        )

    def test_runway_and_eleven(self):
        with patch.object(services, "_request", return_value={"id": "r5"}) as call:
            self.assertEqual(self.dispatch("seedance"), {"remote": "r5"})
            self.assertEqual(call.call_args.args[2], "/v1/text_to_video")
            self.assertEqual(call.call_args.args[3]["ratio"], "720:1280")
            self.dispatch("gen45", reference=str(uuid4()))
            self.assertIn("promptImage", call.call_args.args[3])
            call.return_value = {
                "id": "r5",
                "status": "SUCCEEDED",
                "output": ["https://example.com/f.mp4"],
            }
            answer = services.lookup(track("gen45"), "fake", "r5")
            self.assertEqual(call.call_args.args[2], "/v1/tasks/r5")
            self.assertEqual(answer["url"], "https://example.com/f.mp4")
            for key in ("veo", "seedance_el"):
                self.dispatch(key)
                self.assertEqual(call.call_args.args[2], "/v1/flows/video")
                self.assertTrue(call.call_args.args[3]["generate_audio"])
            call.return_value = b"audio"
            for key in ("multilingual", "flash", "fx", "eleven_music"):
                self.assertEqual(self.dispatch(key), {"bytes": b"audio"})
                self.assertTrue(call.call_args.kwargs["audio"])
                self.assertEqual(
                    call.call_args.args[3]["model_id"], catalog.MODELS[key]["model"]
                )
            self.assertEqual(call.call_args.args[3]["music_length_ms"], 30000)
            call.return_value = {
                "voices": [
                    {"name": "Local", "voice_id": "abc123"},
                    {"name": "Invalid", "voice_id": "../"},
                ]
            }
            self.assertEqual(
                services.voices("fake"), [{"id": "abc123", "name": "Local"}]
            )
        with self.assertRaises(services.Uncertain):
            services.lookup(track("gen45"), "fake", "../create")

    def test_key_is_scoped_and_no_error_body(self):
        with patch.object(http.client, "HTTPSConnection") as connection:
            client = connection.return_value
            response = client.getresponse.return_value.__enter__.return_value
            response.status = 401
            response.read.return_value = b"bad key: private-value"
            for route, header in (
                ("google", "x-goog-api-key"),
                ("eleven", "xi-api-key"),
                ("runway", "Authorization"),
            ):
                with self.assertRaises(services.Refused) as error:
                    services._request(
                        route, "private-value", "/v1/test", {"prompt": "sample"}
                    )
                self.assertEqual(connection.call_args.args[0], services._HOST[route])
                self.assertIn("private-value", client.request.call_args.args[3][header])
                self.assertNotIn("private-value", str(error.exception))
            self.assertEqual(client.request.call_count, 3)
            response.read.assert_not_called()

    def test_mcp_schema_matching_and_lookup(self):
        music = catalog.validate_plan(plan(track("suno_song")))["items"][0]
        schema = {
            "name": "suno_create_song",
            "inputSchema": {
                "required": ["prompt"],
                "properties": {
                    "prompt": {"type": "string"},
                    "instrumental": {"type": "boolean"},
                    "count": {"type": "integer"},
                },
            },
        }
        name, args = mcp.select([schema], "suno", music, "16:9")
        self.assertEqual(name, "suno_create_song")
        self.assertEqual(args, {"prompt": "Twilight", "instrumental": True, "count": 1})
        with self.assertRaises(services.Refused):
            mcp.select([schema], "suno", music, None, "key")
        schema["inputSchema"]["required"].append("unknown_required")
        with self.assertRaises(services.Refused):
            mcp.select([schema], "suno", music, "16:9")
        movie = catalog.validate_plan(plan(track("runway_auto")))["items"][0]
        name, args = mcp.select(
            [
                {
                    "name": "generate_video",
                    "inputSchema": {
                        "properties": {
                            "prompt": {},
                            "aspect_ratio": {"enum": ["9:16", "16:9"]},
                            "duration_seconds": {"type": "number"},
                        }
                    },
                }
            ],
            "runway_mcp",
            movie,
            "9:16",
        )
        self.assertEqual(
            (name, args["duration_seconds"], args["aspect_ratio"]),
            ("generate_video", 5, "9:16"),
        )
        self.assertEqual(
            mcp.extract(
                {
                    "content": [
                        {"type": "text", "text": "[song](https://suno.com/song/take-1)"}
                    ]
                },
                "suno",
            ),
            {"remote": "take-1", "library": "https://suno.com/song/take-1"},
        )
        self.assertEqual(
            mcp.extract(
                {
                    "structuredContent": {
                        "taskId": "one",
                        "status": "running",
                        "videoUrl": "https://example.com/a.mp4",
                    }
                },
                "runway_mcp",
            ),
            {"remote": "one"},
        )
        with self.assertRaises(services.Uncertain):
            mcp.extract({"content": [{"type": "text", "text": "Try again."}]}, "suno")


class AccountTests(unittest.TestCase):
    def test_loopback_wrong_state_ignored_and_refresh(self):
        for route in login.OAUTH:
            with self.subTest(route=route):
                flow, codes, threads = {}, [], []

                def simulate_browser(url):
                    query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
                    flow.update(query)
                    redirect = urlsplit(query["redirect_uri"])

                    def callback():
                        for state in ["wrong", query["state"]]:
                            connection = http.client.HTTPConnection(
                                redirect.hostname, redirect.port, timeout=4
                            )
                            connection.request(
                                "GET", redirect.path + "?code=temporary&state=" + state
                            )
                            response = connection.getresponse()
                            response.read()
                            codes.append(response.status)
                            connection.close()

                    thread = threading.Thread(target=callback, daemon=True)
                    thread.start()
                    threads.append(thread)
                    return True

                def token(url, fields, form=False):
                    if "register" in url:
                        self.assertEqual(fields["token_endpoint_auth_method"], "none")
                        return {"client_id": "public"}
                    self.assertTrue(form)
                    self.assertEqual(fields["resource"], login.OAUTH[route]["resource"])
                    if fields.get("grant_type") == "refresh_token":
                        return {"access_token": "next", "expires_in": 1800}
                    expected = (
                        base64.urlsafe_b64encode(
                            hashlib.sha256(fields["code_verifier"].encode()).digest()
                        )
                        .decode()
                        .rstrip("=")
                    )
                    self.assertEqual(flow["code_challenge"], expected)
                    self.assertEqual(flow["code_challenge_method"], "S256")
                    self.assertEqual(fields["code"], "temporary")
                    return {
                        "access_token": "first",
                        "expires_in": 80,
                        "refresh_token": "refresh",
                    }

                with patch.object(login, "_post", side_effect=token):
                    raw = login.login(route, launch=simulate_browser)
                    threads[0].join(3)
                    self.assertEqual(codes, [400, 200])
                    self.assertEqual(login.access(route, raw), "first")
                    renewed = login.renewed(route, raw)
                    self.assertEqual(login.access(route, renewed), "next")
                    other = next(r for r in login.OAUTH if r != route)
                    with self.assertRaises(ValueError):
                        login.access(other, renewed)
