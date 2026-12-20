"""Public web and chat attachments on local fake endpoints. No paid calls."""

import base64
import io
import json
import socket
import tempfile
import threading
import unittest
from email.message import Message
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from proto_mind import native_public_web as web
from proto_mind.config import ProtoMindConfig
from proto_mind.native_api import APITransport
from proto_mind.native_bridge import NativeBackend
from proto_mind.native_images import ImageReader
from proto_mind.tests.test_native import FakeSubscription
from proto_mind.tests.test_native_api import APIFixture
from proto_mind.tests.test_native_images import png


class ChatVisionTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / "private-name.png"
        self.path.write_bytes(png())
        self.image = ImageReader(protected_roots=()).read(str(self.path))

    def test_api_direct_and_web_with_real_stream_both_formats(self):
        for format in ("responses", "chat_completions"):
            responses = format == "responses"
            events = (
                [
                    {"type": "response.output_text.delta", "delta": "blue"},
                    {
                        "type": "response.completed",
                        "response": {"status": "completed", "output": []},
                    },
                ]
                if responses
                else [
                    {
                        "choices": [
                            {"delta": {"content": "blue"}, "finish_reason": "stop"}
                        ]
                    },
                    b"[DONE]",
                ]
            )
            server = APIFixture(events)
            self.addCleanup(server.close)
            url = "data:image/png;base64," + base64.b64encode(self.image.data).decode()
            for allow in (False, True):
                transport = APITransport(
                    {
                        "endpoint": server.endpoint,
                        "key": "only-header",
                        "format": format,
                    },
                    images=[self.image],
                    web=allow,
                )
                self.assertEqual(
                    "blue",
                    transport.answer(
                        "vision", "system", [], "describe", lambda _: None
                    ),
                )
                payload = server.calls[-1][2]
                self.assertNotIn(self.path.name, json.dumps(payload))
                self.assertNotIn("only-header", json.dumps(payload))
                parts = payload["input" if responses else "messages"][-1]["content"]
                self.assertEqual(parts[0]["text"], "describe")
                self.assertEqual(
                    parts[1],
                    {"type": "input_image", "image_url": url}
                    if responses
                    else {"type": "image_url", "image_url": {"url": url}},
                )
                names = [t.get("function", t)["name"] for t in payload.get("tools", [])]
                self.assertEqual(
                    names, ["pm_web_search", "pm_web_read"] if allow else []
                )

    def test_bridge_image_plus_web_carries_bytes_only_within_this_turn(self):
        root = self.path.parent / "core"
        backend = NativeBackend(
            root, root / "state", subscription_factory=FakeSubscription
        )
        self.addCleanup(backend.close)
        params = dict(
            text="research",
            provider="api",
            model="fixture",
            conversation_id=str(uuid4()),
            api_connection={
                "endpoint": "https://api.example.com/v1",
                "key": "fixture-key",
                "format": "responses",
            },
            images=[self.image.metadata],
            api_web=True,
            cloud_consent=True,
        )
        self.assertTrue(backend.preview_context(params)["attachments_ready"])
        calls = []

        def exchange(transport, payload, responses, on_delta):
            calls.append(json.loads(json.dumps(payload)))
            if len(calls) == 1:
                return (
                    "",
                    [],
                    [dict(id="c", name="pm_web_search", arguments='{"query":"blue"}')],
                )
            return "result", [], []

        with (
            patch.object(
                ProtoMindConfig,
                "from_env",
                return_value=ProtoMindConfig(data_dir=root / "proto_mind/data"),
            ),
            patch("proto_mind.native_api_tools.exchange", side_effect=exchange),
            patch.object(
                web.PublicWeb, "call", return_value={"title": "sample"}
            ) as search,
        ):
            result = backend.process(params, lambda _: None, "vision")
            backend.process({**params, "images": []}, lambda _: None, "next")
            self.assertEqual(result["image_context"], [self.image.metadata])
            search.assert_called_once_with("pm_web_search", {"query": "blue"})
            self.assertIn("sample", calls[1]["input"][-1]["output"])
            self.assertNotIn("data:image", json.dumps(calls[2]))
            self.assertNotIn(self.path.name, json.dumps(calls))
            for path in root.rglob("*"):
                if path.is_file():
                    self.assertNotIn(b"data:image/", path.read_bytes())
                    self.assertNotIn(b"fixture-key", path.read_bytes())
            for extra in (
                {"cloud_consent": False},
                {"api_web": 1},
                {"delegated_input": True},
            ):
                with self.assertRaises(ValueError):
                    backend.process({**params, **extra}, lambda _: None, "unsafe")
            self.path.write_bytes(png(width=2))
            with self.assertRaises(ValueError):
                backend.process(params, lambda _: None, "changed")
            self.assertEqual(len(calls), 3)


class PublicReadTests(unittest.TestCase):
    def test_no_credential_private_or_rebinding_targets(self):
        for url in (
            "http://[::1]/",
            "http://169.254.169.254/",
            "http://127.0.0.1/",
            "http://10.0.0.1",
            "https://x@y/",
            "file:///etc/passwd",
            "ftp://x/",
            "https://example.org:5555/",
            "http://[::ffff:7f00:1]/",
            "http://[64:ff9b::7f00:1]",
        ):
            with self.assertRaises(ValueError):
                web.clean_url(url)
        with (
            patch.object(
                web.socket,
                "getaddrinfo",
                return_value=[
                    (socket.AF_INET, 1, 6, "", (a, 443))
                    for a in ("8.8.8.8", "192.168.1.1")
                ],
            ),
            patch.object(web.socket, "socket") as connect,
            self.assertRaises(ValueError),
        ):
            web._open("https://test.example/", 3)
        connect.assert_not_called()

    def test_redirect_and_size_limits(self):
        class Reply(io.BytesIO):
            headers = Message()
            status, length = 302, None

            def getheader(self, name, default=None):
                return "http://127.0.0.1" if name == "Location" else default

        for status in (302, 200):
            reply = Reply(b"01234567890")
            reply.status = status
            with (
                patch.object(
                    web, "_open", return_value=(io.BytesIO(), reply)
                ) as opened,
                self.assertRaises(ValueError),
            ):
                with web.public_stream("https://example.org", limit=10) as (
                    _,
                    _,
                    chunks,
                ):
                    list(chunks)
            self.assertEqual(opened.call_count, 1)
            self.assertTrue(reply.closed)

    def test_sources_strip_markup_and_scripts(self):
        data = b"<rss><channel><item><link>https://python.org</link><title>Python</title><description>&lt;script&gt;x&lt;/script&gt;Test</description></item></channel></rss>"
        result = web.search_results(data)["results"][0]
        self.assertEqual(
            result, {"title": "Python", "url": "https://python.org/", "snippet": "Test"}
        )
        with self.assertRaises(ValueError):
            web.search_results(b"<!DOCTYPE html><html/>")
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(ValueError):
            web.PublicWeb(cancel).call("pm_web_search", {"query": "q"})
