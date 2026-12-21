"""No network, real conversations never opened."""

import unittest
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace

from windows.releases import select_release, write_verified
from windows.workflows import changed_files, checked_file, conversation_markdown


def server_row(version, body=b"hello", suffix=""):
    asset = dict(
        name=f"Proto-Mind-{version}-Windows-x64-Setup.exe",
        size=len(body),
        state="uploaded",
        digest="sha256:" + sha256(body).hexdigest(),
        browser_download_url="https://example.invalid/file",
    )
    return dict(tag_name="v" + version + suffix, assets=[asset], draft=False)


class WorkflowTests(unittest.TestCase):
    def test_check_disabled_while_lookup_was_running(self):
        from unittest.mock import Mock, patch
        from windows.releases import Updates

        ui = SimpleNamespace(closing=False, checking=False, store={"check_updates": True}, present_update=Mock())
        with patch("windows.releases.Background") as fetch:
            Updates.check_update(ui)
        ui.store["check_updates"] = False
        fetch.call_args.args[-1](select_release([server_row("1.1.1")], current="1.0.0"), None)
        self.assertFalse(ui.checking)
        ui.present_update.assert_not_called()

    def test_transport_adds_the_path_only_once(self):
        from windows.providers import base_endpoint

        base = "http://127.0.0.1:60211/api/v1"
        self.assertEqual(base_endpoint(base + "/", "responses"), base)
        self.assertEqual(base_endpoint(base + "/responses", "responses"), base)
        self.assertEqual(base_endpoint(base + "/chat/completions/", "chat_completions"), base)
        with self.assertRaises(ValueError):
            base_endpoint(base + "/responses", "chat_completions")

    def test_release_is_windows_only(self):
        wrong = server_row("2.0.0")
        wrong["assets"][0]["name"] = "Proto-Mind-2.0.0-arm64.dmg"
        corrupt = server_row("3.0.0")
        corrupt["assets"][0]["digest"] = "foo"
        incomplete = server_row("3.1.0")
        incomplete["assets"][0]["state"] = "starter"
        rows = [
            wrong,
            corrupt,
            incomplete,
            server_row("3.1.1", body=b""),
            server_row("0.9.0"),
            dict(server_row("4.0.0"), draft=True),
            server_row("6.6.6", suffix="/bad"),
            server_row("0.79.0"),
        ]
        self.assertIsNone(select_release(rows, current="0.79.0"))
        rows.extend(
            [server_row("0.80.0", suffix="-beta"), server_row("0.80.0"), server_row("0.80.0", suffix="-beta")]
        )
        release = select_release(rows, current="0.79.0")
        self.assertEqual(release.tag, "v0.80.0")
        self.assertEqual(
            release.url,
            "https://github.com/iskillcapped-gif/proto-mind/releases/download/v0.80.0/"
            "Proto-Mind-0.80.0-Windows-x64-Setup.exe",
        )

    def test_integrity_before_save(self):
        release = select_release([server_row("1.1.1")], current="1.0.0")
        with TemporaryDirectory() as d:
            path = Path(d) / "setup.exe"
            stop = Event()
            for b in (b"world", b"!", b"too long"):
                with self.assertRaises(ValueError):
                    write_verified(BytesIO(b), release, path, stop)
                self.assertFalse(path.exists())
            stop.set()
            with self.assertRaises(InterruptedError):
                write_verified(BytesIO(b"hello"), release, path, stop)
            stop.clear()
            write_verified(BytesIO(b"hello"), release, path, stop)
            self.assertEqual(path.read_bytes(), b"hello")
            path.write_bytes(b"another file")
            with self.assertRaises(FileExistsError):
                write_verified(BytesIO(b"hello"), release, path, stop)
            self.assertEqual(path.read_bytes(), b"another file")
            self.assertEqual(list(Path(d).iterdir()), [path])

    def test_relative_only(self):
        with TemporaryDirectory() as d:
            chat = SimpleNamespace(workspace=d)
            self.assertEqual(checked_file(chat, str(Path(d) / "foo.md") + ":27"), "foo.md")
            for bad in (
                "../other.txt",
                "//host/f",
                "x.txt:stream",
                "foo/../../a",
                "",
                str(Path(d).parent / "other.txt"),
            ):
                with self.assertRaises(ValueError, msg=bad):
                    checked_file(chat, bad)

    def test_partial_file_data(self):
        def row(path, **kw):
            return dict(status="completed", file_changes=[dict(path=path, **kw)])

        counts = changed_files(
            dict(
                early_file_changes=[row("one", additions=3, deletions=1)],
                items=[
                    row("two"),
                    row("one", additions=1, deletions=2),
                    row("two", additions=4, deletions=2),
                ],
            )
        )
        self.assertEqual(counts, {"one": [4, 3], "two": None})

    def test_export_excludes_metadata(self):
        chat = SimpleNamespace(title="Chat", workspace="SECRET")
        rows = [dict(role="user", text="Visible", pending=0, detail="SECRET")]
        md = conversation_markdown(chat, rows)
        self.assertIn("Visible", md)
        self.assertNotIn("SECRET", md)
