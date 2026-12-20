"""Disposable first-party history, local search and opt-in prompt assembly."""

import json
import os
import sqlite3
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from proto_mind.config import ProtoMindConfig
from proto_mind.native_api import APITransport
from proto_mind.native_bridge import NativeBackend
from proto_mind.personal_archive import (
    MAX_RECALL_CHARS,
    PersonalArchive,
    recall_for_turn,
)
from proto_mind.private_state_gate import GENERATION_FILE
from proto_mind.tests.test_native import FakeSubscription


def line(node_id, parent, role, text, **fields):
    return dict(
        id=node_id,
        parent=parent,
        message=dict(
            author=dict(role=role),
            content=dict(content_type="text", parts=[text]),
            create_time=1735776000,
            **fields,
        ),
    )


def conversation(key="origin", **fields):
    nodes = [
        line("a", None, "user", "У старого маяка был деревянный дом. Visible raw source."),
        line("b", "a", "assistant", "Here is the assistant's invention: helipad."),
        line("c", "b", "tool", "toolresult"),
        line("d", "c", "user", "Keep this hidden", metadata={"is_hidden": True}),
        line("e", "d", "user", "pin code 15345"),
        line("f", "e", "user", "Не запоминай рассказ про комету"),
        line("g", "f", "assistant", "analysis fragment", channel="analysis"),
        line("h", "g", "user", "Сначала печатаю слово «квакша»."),
        line("alternative", "b", "user", "different timeline"),
    ]
    return dict(
        id=key,
        current_node="h",
        title="Synthetic private title",
        mapping={node["id"]: node for node in nodes},
        **fields,
    )


def for_route(provider="api"):
    return dict(
        conversation=str(uuid4()),
        provider=provider,
        model="fixture",
        connection=str(uuid4()) if provider == "api" else "",
    )


def request(route):
    params = dict(
        conversation_id=route["conversation"],
        text="Tell me about the lighthouse",
        personal_archive=route,
        provider=route["provider"],
        model=route["model"],
        cloud_consent=True,
    )
    if route["provider"] == "api":
        params.update(
            api_connection=dict(
                endpoint="https://api.openai.com/v1", key="fictional-key", format="responses"
            ),
            personal_api_connection_id=route["connection"],
        )
    return params


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pm-archive-test-")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.state = self.base / "state"
        self.state.mkdir(mode=0o700)
        self.root = self.base / "pm"
        self.folder = self.base / "sample"
        self.folder.mkdir()
        self.file = self.folder / "conversations.json"
        self.file.write_text(json.dumps([conversation()]))
        self.book = PersonalArchive(self.root, self.state)
        self.route = for_route()
        self.note = dict(
            category="story",
            content="A tower by the sea had a blue lamp.",
            topics=["маяк", "lighthouse"],
            refs=[sha256(b"origin\0a").hexdigest()],
        )

    def fill(self):
        return self.book.import_folder(self.folder, [self.note])

    def connected(self):
        return self.book.set_access(self.fill()["version"], self.route, True)

    def invoke(self, action, **kw):
        return self.book.dispatch("personal_archive_" + action, {"route": self.route, **kw})

    def files(self):
        return {
            str(p): (p.stat().st_mtime_ns, sha256(p.read_bytes()).digest())
            for p in self.base.rglob("*")
            if p.is_file()
        }

    def test_visible_branch_only_and_read_only_previews(self):
        invalid = conversation("cycle")
        invalid["mapping"]["a"]["parent"] = "a"
        self.file.write_text(
            json.dumps(
                [
                    conversation(),
                    conversation(),
                    invalid,
                    conversation("old", is_archived=True),
                    conversation("tmp", is_temporary=True),
                    conversation("private", is_do_not_remember=True),
                    conversation("work", project_id="p"),
                    conversation("readonly", is_read_only=True),
                    conversation("group", conversation_template_id="group", memory_scope="disabled"),
                ]
            )
        )
        before = self.files()
        self.assertFalse(self.invoke("status")["available"])
        self.assertEqual(self.book.search("mayak"), [])
        self.assertEqual(self.files(), before)
        status = self.fill()
        summary = status["summary"]
        self.assertEqual((summary["chats"], summary["user"], summary["assistant"]), (1, 2, 1))
        self.assertEqual((summary["duplicates"], summary["invalid_chats"]), (1, 1))
        self.assertEqual(summary["first"], "2025-01-02")
        self.assertEqual(status["connections"], 0)
        self.assertEqual(self.files()[str(self.file)], before[str(self.file)])
        saved = self.files()
        self.assertEqual(self.book.search("маяк, дом!")[0]["key"], self.note["refs"][0])
        self.assertEqual(self.book.search("helipad", author="user"), [])
        self.assertEqual(self.book.search("helipad")[0]["role"], "assistant")
        self.assertEqual(self.book.search("квакша")[0]["day"], "2025-01-02")
        for term in ("комет", "toolresult", "fragment", "timeline", "hidden", "15345", "''***"):
            self.assertFalse(self.book.search(term))
        self.assertFalse(self.book.selection(self.route, "маяк"))
        self.assertEqual(self.invoke("preview", query="маяк")["notes"][0]["note"], self.note["content"])
        self.assertEqual(
            self.invoke("search", reference=self.note["refs"][0])["results"][0]["role"], "user"
        )
        self.assertEqual(self.files(), saved)
        self.assertFalse((self.root / "proto_mind/data/working_memory.json").exists())
        self.assertFalse(any(self.state.iterdir()))
        self.assertNotIn(self.state, self.book.path.parents)
        if os.name == "posix":
            for path in (self.book.path.parent, self.book.path, *self.book.path.iterdir()):
                self.assertFalse(path.stat().st_mode & 0o077)

    def test_manifest_shards_import_once_and_reject_external_paths(self):
        shard = self.folder / "conversations-1.json"
        self.file.rename(shard)
        manifest = self.folder / "export_manifest.json"

        def write_manifest(name, delta=0):
            manifest.write_text(
                json.dumps(
                    {
                        "logical_files": {"conversations.json": {"files": [name], "shard_count": 1}},
                        "export_files": [{"path": name, "size_bytes": shard.stat().st_size + delta}],
                    }
                )
            )

        for name, delta in (("../outside", 0), (shard.name, 10), ("/tmp/chat.json", 0)):
            write_manifest(name, delta)
            with self.assertRaises(ValueError):
                self.fill()
            self.assertFalse(self.book.status()["available"])
        write_manifest(shard.name)
        status = self.invoke("import", folder=str(self.folder))
        self.assertFalse(status["notes"])
        with self.assertRaises(ValueError):
            self.invoke("import", folder=str(self.folder))
        with self.assertRaises(ValueError):
            self.invoke("access", version=status["version"], enabled=True)

    @unittest.skipUnless(os.name == "posix", "private file permissions")
    def test_links_tampering_and_permissions_fail_closed(self):
        other = self.file.rename(self.base / "outside")
        self.file.symlink_to(other)
        with self.assertRaises(ValueError):
            self.fill()
        self.file.unlink()
        other.rename(self.file)
        self.connected()
        file = next(self.book.path.glob("*.sqlite3"))
        file.chmod(0o644)
        with self.assertRaises(ValueError):
            self.book.status()
        file.chmod(0o600)
        with file.open("ab") as out:
            out.write(b"test")
        with self.assertRaises(ValueError):
            self.book.search("tower")
        self.assertFalse(self.recall())
        self.assertEqual(self.book.remove(self.book._revision(self.book._catalog()))["available"], False)
        self.assertTrue(self.file.exists())

    def test_note_revisions_and_citations(self):
        original = self.connected()
        first = original["notes"][0]

        def change(info, **values):
            return self.invoke("access", version=info["version"], **values)

        off = change(original, enabled=False, note=first["id"])
        with self.assertRaises(ValueError):
            change(original, enabled=True, note=first["id"])
        self.assertFalse(self.book.selection(self.route, "маяк"))
        edited = self.invoke(
            "edit_note",
            version=off["version"],
            note=first["id"],
            content="A copper lantern.",
            topics=["лантерна", "lantern"],
        )
        self.assertFalse(edited["notes"][0]["active"])
        self.assertEqual(edited["notes"][0]["sources"], first["sources"])
        current = change(edited, enabled=True, note=edited["notes"][0]["id"])
        self.assertTrue(self.book.selection(self.route, "lantern"))
        self.assertFalse(self.book.selection(self.route, "маяк"))
        created = self.invoke("note", version=current["version"], card=self.note)
        self.assertEqual(len(created["notes"]), 2)
        with self.assertRaises(ValueError):
            self.invoke("delete_note", version=created["version"], note=first["id"])
        removed = self.invoke("delete_note", version=created["version"], note=first["id"], confirm=True)
        self.assertFalse(self.book.selection(self.route, "маяк"))
        self.assertTrue(self.book.search("маяк"))
        self.assertEqual(len(list(self.book.path.glob("*.sqlite3"))), 1)
        disconnected = change(removed, enabled=False, disconnect_all=True)
        self.assertEqual(disconnected["connections"], 0)
        with self.assertRaises(ValueError):
            self.invoke("remove", version=removed["version"], confirm=True)
        self.invoke("remove", version=disconnected["version"], confirm=True)
        self.assertFalse(self.book.status()["available"])
        self.assertEqual(list(self.book.path.iterdir()), [])
        self.assertTrue(self.file.exists())

    def test_unsupported_evidence_or_secret_never_published(self):
        before = self.fill()
        files = self.files()
        for changes in (
            dict(refs=[sha256(b"origin\0b").hexdigest()]),
            dict(refs=["a" * 64]),
            dict(refs=[]),
            dict(content="password = sample"),
            dict(content="not@real.invalid"),
            dict(content="do not save this"),
            dict(topics=["\x00"]),
            dict(content="λ" * 421),
            dict(topics=[]),
            dict(refs=self.note["refs"] * 2),
        ):
            with self.assertRaises((ValueError, sqlite3.Error)):
                self.book.add(before["version"], {**self.note, **changes})
        self.assertEqual(self.files(), files)
        self.assertEqual(self.book.status(), before)

    def recall(self, *, params=None, account="", operator=False):
        return recall_for_turn(
            self.book,
            params if params is not None else request(self.route),
            self.route["conversation"],
            account,
            operator=operator,
        )

    def test_scope_is_one_chat_provider_profile_and_model(self):
        connected = self.connected()
        self.assertTrue(self.recall())
        self.assertFalse(self.recall(account="another-profile"))
        self.assertFalse(self.recall(operator=True))
        for k, v in dict(
            conversation=str(uuid4()), connection=str(uuid4()), model="different", provider="codex"
        ).items():
            route = {**self.route, k: v}
            self.assertFalse(self.recall(params=request(route)))
        for k in (
            "api_web",
            "workspace_root",
            "external_source",
            "delegated_input",
            "branch_from",
            "show_me",
            "api_workspace_tools",
            "access_token",
            "skill_task",
            "session_goal",
            "continuation",
            "files",
            "images",
            "pdfs",
            "project_memory",
            "queue_owner",
            "criteria",
            "access_mode",
            "model",
            "provider",
            "personal_api_connection_id",
        ):
            self.assertFalse(self.recall(params={**request(self.route), k: "different"}), k)
        self.assertFalse(self.recall(params={**request(self.route), "cloud_consent": False}))
        wrong = request(self.route)
        wrong["api_connection"]["endpoint"] = "https://fake.example.com/v1"
        self.assertFalse(self.recall(params=wrong))
        self.assertFalse(self.recall(params={**request(self.route), "text": "Не запоминай маяк"}))
        (self.state / GENERATION_FILE).write_bytes(b"new-restore")
        self.assertFalse(self.recall())
        with self.assertRaises(ValueError):
            self.book.set_access(connected["version"], self.route, True)

    def test_match_limits_disabled_cards_and_different_profile(self):
        notes = [
            {**self.note, "category": "style" if i < 2 else "story", "content": str(i) + "п" * 260}
            for i in range(10)
        ]
        status = self.book.import_folder(self.folder, notes)
        self.book.set_access(status["version"], self.route, True)
        chosen = self.recall()
        self.assertLessEqual(sum(len(n["note"]) for n in chosen), MAX_RECALL_CHARS)
        self.assertLessEqual(len(chosen), 5)
        self.assertGreater(len(chosen), 2)
        self.assertFalse(PersonalArchive(self.root, self.base / "new-state").status()["available"])
        self.assertFalse(PersonalArchive(self.root / "copy", self.state).status()["available"])
        self.assertEqual(len(self.book.selection(self.route, "plain hello")), 2)

    def test_bridge_prompts_only_include_intended_notes(self):
        backend = NativeBackend(self.root, self.state, subscription_factory=FakeSubscription)
        self.addCleanup(backend.close)
        self.fill()

        def call(name, **kw):
            return backend.dispatch(
                "personal_archive_" + name, {"route": self.route, **kw}, lambda _: None, "test"
            )

        status = call("status")
        self.assertFalse(status["enabled"])
        with self.assertRaisesRegex(ValueError, "private history") as e:
            call("note", version=status["version"], card={"content": "secret_line"})
        self.assertNotIn("secret_line", str(e.exception))
        results = []

        def process(params):
            row = backend.process(params, lambda _: None, str(uuid4()))
            results.append(row)
            return row.get("personal_note_count", 0)

        with (
            patch.object(
                ProtoMindConfig,
                "from_env",
                return_value=ProtoMindConfig(data_dir=self.root / "proto_mind/data"),
            ),
            patch.object(APITransport, "answer", return_value="done") as send,
        ):
            payload = request(self.route)
            self.assertEqual(process(payload), 0)
            status = call("access", version=status["version"], enabled=True)
            self.assertEqual(process(payload), 1)
            prompt = send.call_args.args[3]
            self.assertIn(self.note["content"], prompt)
            self.assertNotIn("Visible raw source", prompt)
            self.assertNotIn("Synthetic private title", prompt)
            self.assertNotIn("helipad", prompt)
            self.assertTrue(prompt.endswith(payload["text"]))
            self.assertEqual(process({**payload, "api_web": True}), 0)
            self.assertNotIn(self.note["content"], str(send.call_args))
            changed = {**self.route, "provider": "codex", "connection": ""}
            self.assertEqual(process(request(changed)), 0)
            call("access", version=status["version"], enabled=True, route=changed)
            self.assertEqual(process(request(changed)), 1)
            self.assertIn(self.note["content"], backend.subscription.calls[-1][0])
            self.assertEqual(process(payload), 0)
            self.assertNotIn(self.note["content"], str(send.call_args))
        self.assertNotIn(self.note["content"], json.dumps(results))
        for path in (*self.root.rglob("*"), *self.state.rglob("*")):
            if path.is_file():
                self.assertNotIn(self.note["content"].encode(), path.read_bytes())
                self.assertNotIn(b"Visible raw source", path.read_bytes())

    def test_matching_preview_and_automatic_learning_turn_without_spilling_to_backup(self):
        from proto_mind.native_private_backup import PrivateBackup

        backend = NativeBackend(self.root, self.state, subscription_factory=FakeSubscription)
        self.addCleanup(backend.close)
        self.connected()
        params = request(self.route)
        params.update(
            conversation_id=self.route["conversation"].upper(),
            learning_mode="automatic",
            auto_project_recall=True,
            learning_enabled=True,
            auto_skills=True,
            local_skill_selection=True,
            project_recall_algorithm="local_hybrid_vectors_v4",
            memory_archive={"enabled": True, "runs": []},
            project_memory=[],
            criteria=[],
            images=[],
            pdfs=[],
            persona_enabled=False,
            agent_contract_version=2,
            run_id=str(uuid4()),
        )
        preview = params.copy()
        preview["personal_preview_endpoint"] = preview.pop("api_connection")["endpoint"]
        with (
            patch.object(
                ProtoMindConfig,
                "from_env",
                return_value=ProtoMindConfig(data_dir=self.root / "proto_mind/data"),
            ),
            patch.object(APITransport, "answer", return_value="A synthetic message") as send,
        ):
            receipt = backend.preview_context(preview)
            self.assertEqual(receipt["personal_recall"][0]["note"], self.note["content"])
            self.assertNotIn(self.note["content"], str(receipt["manifest"]))
            self.assertFalse(send.called)
            result = backend.process(params, lambda _: None, str(uuid4()))
            self.assertEqual(result["personal_note_count"], 1)
            self.assertIn(self.note["content"], send.call_args.args[3])
            self.assertNotIn(self.note["content"], str(result))
            self.assertNotIn(
                self.note["content"],
                str(
                    backend.preview_context(
                        {**preview, "personal_preview_endpoint": "https://example.org"}
                    )
                ),
            )
        policy = PrivateBackup(self.root, self.state)
        for path in policy.inventory():
            data = policy.path(path).read_bytes()
            self.assertNotIn(self.note["content"].encode(), data)
            self.assertNotIn(b"Visible raw source", data)
        self.assertIn(self.book.path.parent, backend.protected_input_roots)

    def test_disconnected_after_selection_but_before_request(self):
        backend = NativeBackend(self.root, self.state, subscription_factory=FakeSubscription)
        self.addCleanup(backend.close)
        connected = self.connected()
        real = backend.personal_archive.selection

        def intercept(route, text):
            selected = real(route, text)
            if selected:
                self.book.set_access(connected["version"], route, False)
            return selected

        with (
            patch.object(
                ProtoMindConfig,
                "from_env",
                return_value=ProtoMindConfig(data_dir=self.root / "proto_mind/data"),
            ),
            patch.object(backend.personal_archive, "selection", side_effect=intercept),
            patch.object(APITransport, "answer", return_value="wrong") as send,
        ):
            with self.assertRaisesRegex(Exception, "Personal memory changed"):
                backend.process(request(self.route), lambda _: None, str(uuid4()))
            self.assertFalse(send.called)
            self.assertFalse(self.recall())

    def test_ollama_is_local_and_also_opt_in(self):
        from proto_mind.native_bridge import NativeOllamaReasoner

        backend = NativeBackend(self.root, self.state, subscription_factory=FakeSubscription)
        self.addCleanup(backend.close)
        self.route = for_route("ollama")
        self.connected()
        params = {**request(self.route), "cloud_consent": False}
        with (
            patch.object(
                ProtoMindConfig,
                "from_env",
                return_value=ProtoMindConfig(data_dir=self.root / "proto_mind/data"),
            ),
            patch.object(
                NativeOllamaReasoner, "_post", return_value={"message": {"content": "ok"}}
            ) as send,
        ):
            result = backend.process(params, lambda _: None, str(uuid4()))
            self.assertEqual(result["personal_note_count"], 1)
            self.assertIn(self.note["content"], str(send.call_args))
            self.assertNotIn("Visible raw source", str(send.call_args))

    def test_other_participants_projects_and_hidden_records_excluded(self):
        self.file.write_text(
            json.dumps(
                [
                    conversation(),
                    conversation("a", is_group_chat=True),
                    conversation("b", conversation_type="shared"),
                    conversation("c", participants=["p", "q"]),
                    conversation("d", gizmo_id="project"),
                    conversation("e", is_deleted=True),
                ]
            )
        )
        info = self.fill()
        self.assertEqual(info["summary"]["chats"], 1)
        self.assertEqual(info["summary"]["excluded_chats"], 5)

    def test_failed_save_leaves_no_unpublished_database(self):
        with patch.object(self.book, "_save", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.fill()
        self.assertFalse(self.book.status()["available"])
        self.assertFalse(list(self.book.path.iterdir()))
        before = self.connected()
        files = self.files()
        with patch.object(self.book, "_save", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.book.add(before["version"], {**self.note, "content": "New sentence."})
        self.assertEqual(files, self.files())
        self.assertTrue(self.recall())

    def test_search_russian_letters_and_tricky_input_are_data(self):
        row = conversation()
        row["mapping"]["h"]["message"]["content"]["parts"] = ["Ёлка и берёза на берегу"]
        self.file.write_text(json.dumps([row]))
        self.fill()
        self.assertEqual(len(self.book.search("елка береза")), 1)
        self.assertTrue(self.book.search('берёза " — *'))
        self.assertEqual(self.book.search('"/@()"!'), [])
        with self.assertRaises(ValueError):
            self.book.search("a" * 301)

    def test_legacy_catalog_migrates_only_on_change_and_keeps_grants(self):
        self.connected()
        old = json.loads(self.book.settings.read_bytes())
        del old["sharing"]
        old["schema"] = 1
        old.pop("personality", None)
        self.book.settings.write_text(json.dumps(old))
        files = self.files()
        first = self.book.status(self.route)
        self.assertFalse(first["shared"])
        self.assertTrue(first["enabled"])
        self.assertTrue(self.recall())
        self.assertEqual(files, self.files())
        result = self.invoke(
            "sharing", version=first["version"], enabled=True, api_ids=[self.route["connection"]]
        )
        self.assertTrue(result["enabled"])
        self.assertTrue(result["covered"])
        self.assertEqual(result["connections"], 1)
        with self.assertRaises(ValueError):
            self.invoke("sharing", version=first["version"], enabled=False)
        self.assertEqual(json.loads(self.book.settings.read_bytes())["schema"], 4)
        paused = self.invoke("sharing", version=result["version"], enabled=False)
        self.assertFalse(paused["shared"])
        self.assertTrue(paused["enabled"])

    def test_share_across_existing_and_future_chats_and_switch_models(self):
        original = self.fill()
        status = self.invoke(
            "sharing", version=original["version"], enabled=True, api_ids=[self.route["connection"]]
        )
        self.assertTrue(status["shared"])
        self.assertTrue(status["enabled"])
        self.assertEqual(status["connections"], 0)
        for route in (
            self.route,
            {**self.route, "conversation": str(uuid4()), "model": "another"},
            {**for_route("codex"), "model": ""},
            {**for_route("ollama"), "model": ""},
        ):
            self.assertTrue(self.book.selection(route, "маяк"))
        other_profile = for_route("api")
        self.assertFalse(self.book.selection(other_profile, "маяк"))
        self.assertFalse(self.book.status(other_profile)["covered"])
        self.assertFalse(self.recall(account="secondary"))
        self.assertFalse(self.recall(params={**request(self.route), "workspace_root": "/project"}))
        for changes in (
            dict(api_web=True),
            dict(api_workspace_tools=True),
            dict(delegated_input=True),
            dict(external_source="person"),
            dict(branch_from="branch"),
            dict(show_me=True),
            dict(personal_api_connection_id=other_profile["connection"]),
            dict(api_connection={"endpoint": "https://example.com/v1"}),
        ):
            self.assertFalse(self.recall(params={**request(self.route), **changes}))
        skip = self.invoke("access", version=status["version"], enabled=False)
        self.assertTrue(skip["excluded"])
        self.assertFalse(skip["enabled"])
        changed = {**self.route, "provider": "codex", "model": "", "connection": ""}
        next_instance = PersonalArchive(self.root, self.state)
        self.assertFalse(next_instance.selection(changed, "маяк"))
        self.assertTrue(next_instance.selection({**changed, "conversation": str(uuid4())}, "маяк"))
        paused = self.invoke("sharing", version=skip["version"], enabled=False)
        shared = self.invoke(
            "sharing", version=paused["version"], enabled=True, api_ids=[self.route["connection"]]
        )
        self.assertTrue(shared["excluded"])
        linked = self.invoke("access", version=shared["version"], enabled=True)
        self.assertEqual(linked["exceptions"], 0)
        self.assertTrue(next_instance.selection(changed, "маяк"))
        off = self.invoke("sharing", version=linked["version"], enabled=False)
        self.assertEqual(off["connections"], 0)
        self.assertFalse(next_instance.selection(changed, "маяк"))

    def test_local_codex_reader_binds_to_one_thread_no_silent_grant_or_writes(self):
        init = self.fill()
        thread = str(uuid4())
        with self.assertRaises(ValueError):
            self.book.read_for_thread(thread, "status")
        with self.assertRaises(ValueError):
            self.invoke("connect_reader", version=init["version"], thread=thread)
        status = self.book.set_reader(init["version"], thread)
        self.assertEqual(status["connections"], 0)
        self.assertTrue(status["reader_connected"])
        self.assertFalse(self.recall())
        saved = self.files()
        with self.assertRaises(ValueError):
            self.book.read_for_thread(str(uuid4()), "status")
        self.assertEqual(self.book.read_for_thread(thread, "status"), dict(chats=1, messages=3, notes=1))
        cards = self.book.read_for_thread(thread, "recall", "маяк")
        self.assertEqual(cards["notes"][0]["note"], self.note["content"])
        for term in ("", "ab", "password", "не запоминай маяк"):
            with self.assertRaises(ValueError):
                self.book.read_for_thread(thread, "source", term)
        self.assertFalse(self.book.read_for_thread(thread, "source", "helipad")["historical_excerpts"])
        self.assertIn("helipad", str(self.book.read_for_thread(thread, "conversation", "helipad")))
        row = self.book.read_for_thread(thread, "source", "маяк")["historical_excerpts"][0]
        self.assertEqual(set(row), {"day", "role", "excerpt"})
        self.assertEqual(row["role"], "user")
        self.assertLessEqual(len(row["excerpt"]), 320)
        self.assertEqual(saved, self.files())
        off = self.invoke(
            "access", version=status["version"], enabled=False, note=status["notes"][0]["id"]
        )
        self.assertFalse(self.book.read_for_thread(thread, "source", "маяк")["historical_excerpts"])
        self.assertFalse(self.book.read_for_thread(thread, "recall", "маяк")["notes"])
        self.invoke("disconnect_reader", version=off["version"], confirm=True)
        with self.assertRaises(ValueError):
            self.book.read_for_thread(thread, "status")

    def test_all_disconnect_and_profile_restore_revoke_both_paths(self):
        status = self.fill()
        thread = str(uuid4())
        for action in ("disconnect", "restore", "last_note"):
            linked = self.book.set_reader(status["version"], thread)
            both = self.invoke(
                "sharing", version=linked["version"], enabled=True, api_ids=[self.route["connection"]]
            )
            self.assertTrue(self.recall())
            self.assertTrue(self.book.read_for_thread(thread, "status"))
            if action == "disconnect":
                self.invoke("access", version=both["version"], enabled=False, disconnect_all=True)
            elif action == "last_note":
                self.invoke(
                    "delete_note", version=both["version"], note=both["notes"][0]["id"], confirm=True
                )
            else:
                (self.state / GENERATION_FILE).write_bytes(b"restored")
            status = self.book.status()
            self.assertFalse(status["shared"])
            self.assertFalse(status["reader_connected"])
            self.assertFalse(self.recall())
            with self.assertRaises(ValueError):
                self.book.read_for_thread(thread, "status")

    def test_bad_identity_never_enables_sharing(self):
        info = self.fill()
        original = self.files()
        for bad in (
            {"api_ids": ["malformed"]},
            {"api_ids": "x"},
            {"home": "unknown"},
            {"enabled": "true"},
            {"enabled": False, "api_ids": [str(uuid4())]},
            {"home": str(uuid4()).replace("-", "")[:14]},
        ):
            with self.assertRaises(ValueError):
                self.invoke("sharing", version=info["version"], **{"enabled": True, **bad})
        for route in (
            {**self.route, "model": ""},
            {**self.route, "provider": "acp"},
            {**for_route("ollama"), "model": "other:cloud"},
        ):
            with self.assertRaises(ValueError):
                self.book.status(route)
        self.assertEqual(original, self.files())

    def test_cli_does_not_log_or_disclose_other_threads(self):
        import subprocess
        import sys
        from shutil import copy2, copytree, ignore_patterns

        cli = self.root / "scripts/read_personal_memory.py"
        cli.parent.mkdir(parents=True)
        base = Path(__file__).resolve().parents[2]
        copy2(base / "scripts/read_personal_memory.py", cli)
        target = self.root / "proto_mind"
        copytree(
            base / "proto_mind", target, ignore=ignore_patterns("data", "exports", "__pycache__", "tests")
        )
        home = self.base / "home"
        state = home / "Library/Application Support/ProtoMindNative"
        state.mkdir(parents=True, mode=0o700)
        book = PersonalArchive(self.root, state)
        info = book.import_folder(self.folder, [self.note])
        thread = str(uuid4())
        book.set_reader(info["version"], thread)

        def run(thread, action, topic=""):
            return subprocess.run(
                [sys.executable, "-IB", str(cli), action],
                env={
                    **os.environ,
                    "HOME": str(home),
                    "USERPROFILE": str(home),
                    "CODEX_THREAD_ID": thread,
                },
                input=topic,
                capture_output=True,
                text=True,
                timeout=10,
            )

        saved = self.files()
        ok = run(thread, "recall", "lighthouse")
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertIn(self.note["content"], ok.stdout)
        self.assertNotIn("Visible raw source", ok.stdout)
        for denied in (
            run(str(uuid4()), "source", "lighthouse"),
            run("", "status"),
            run(thread, "invalid", "lighthouse"),
        ):
            self.assertNotEqual(denied.returncode, 0)
            self.assertFalse(denied.stdout)
            self.assertNotIn("lighthouse", denied.stderr)
        self.assertEqual(saved, self.files())

    def test_full_access_only_direct_linked_home_and_never_delegations(self):
        from proto_mind.native_agent import FULL_ACCESS_CONFIRMATION
        from proto_mind.tests.test_native_agent import FakeAgentSubscription

        backend = NativeBackend(self.root, self.state, subscription_factory=FakeAgentSubscription)
        self.addCleanup(backend.close)
        home = for_route("codex")
        self.route = home
        info = self.fill()
        granted = self.invoke("sharing", version=info["version"], enabled=True, home=home["conversation"])
        self.assertTrue(granted["full_access_home"])
        with patch.object(Path, "home", return_value=self.base):
            token = backend.dispatch(
                "agent_access",
                dict(
                    conversation_id=home["conversation"],
                    mode="full_access",
                    cloud_consent=True,
                    confirmation=FULL_ACCESS_CONFIRMATION,
                ),
                lambda _: None,
                "home-grant",
            )["token"]
        payload = {
            **request(home),
            "access_mode": "full_access",
            "access_token": token,
            "personal_home": True,
        }
        self.assertTrue(self.recall(params=payload))
        for changes in (
            dict(access_token=""),
            dict(personal_home=False),
            dict(delegated_input=True),
            dict(workspace_root=str(self.base)),
            dict(access_mode="project"),
            dict(files=["dummy"]),
            dict(personal_home=1),
        ):
            self.assertFalse(self.recall(params={**payload, **changes}))
        other = for_route("codex")
        self.assertFalse(
            recall_for_turn(
                self.book, {**payload, **request(other)}, other["conversation"], "", operator=False
            )
        )
        with patch.object(
            ProtoMindConfig,
            "from_env",
            return_value=ProtoMindConfig(data_dir=self.root / "proto_mind/data"),
        ):
            preview = backend.preview_context(payload)
            self.assertEqual(preview["personal_recall"][0]["note"], self.note["content"])
            result = backend.process(payload, lambda _: None, "home")
            self.assertEqual(result["personal_note_count"], 1)
            self.assertIn(self.note["content"], backend.subscription.calls[-1][0])
            self.assertNotIn(self.note["content"], str(result))
            self.invoke("access", version=granted["version"], enabled=False)
            self.assertNotIn("personal_recall", backend.preview_context(payload))
            result = backend.process(payload, lambda _: None, "without")
            self.assertNotIn("personal_note_count", result)
            self.assertNotIn(self.note["content"], backend.subscription.calls[-1][0])

    def test_home_turn_sends_only_selected_notes_and_never_attaches_them_to_task_calls(self):
        from proto_mind import native_codex as codex
        from proto_mind.native_agent import FULL_ACCESS_CONFIRMATION
        from proto_mind.tests.test_native_agent import AgentRPC

        calls = []
        handoffs = []
        replies = []
        target = str(uuid4())

        class Home(AgentRPC):
            def _send(self, reply):
                replies.append(reply)

        def local_rpc(*args, **kwargs):
            rpc = Home(*args, **kwargs)
            if rpc.full_access:
                calls.append(rpc)
                attrs = dict(threadId=rpc.thread_id, turnId="turn")
                call = dict(
                    attrs,
                    tool="pm_send_task_message",
                    arguments={"conversation_id": target, "text": "Check the lighthouse."},
                    callId="call",
                )
                rpc.events[:0] = [
                    dict(
                        method="item/started",
                        params=dict(
                            attrs, item=dict(call, id="call", type="dynamicToolCall", status="inProgress")
                        ),
                    ),
                    dict(method="proto_mind/workspace_call", params={"id": 123, "params": call}),
                    dict(
                        method="item/completed",
                        params=dict(
                            attrs, item=dict(call, id="call", type="dynamicToolCall", status="completed")
                        ),
                    ),
                ]
            return rpc

        backend = NativeBackend(
            self.root,
            self.state,
            subscription_factory=lambda path: codex.CodexSubscription(path, transport_factory=local_rpc),
        )
        self.addCleanup(backend.close)

        def emit(event):
            if event["event"] == "workspace_tool":
                handoffs.append(event)
                backend.workspace_tools.resolve(
                    dict(
                        request_id=event["request_id"],
                        call_id=event["call_id"],
                        success=True,
                        result={"accepted": True},
                        error="",
                    )
                )

        home = {**for_route("codex"), "model": "fixture-model"}
        self.route = home
        self.book.set_sharing(self.fill()["version"], True, home=home["conversation"])
        with (
            patch.object(Path, "home", return_value=self.base),
            patch.object(
                ProtoMindConfig,
                "from_env",
                return_value=ProtoMindConfig(data_dir=self.root / "proto_mind/data"),
            ),
            patch.object(codex.shutil, "which", return_value="/not-executed/codex"),
            patch.object(codex, "discover_computer_use", return_value={"available": False}),
        ):
            token = backend.dispatch(
                "agent_access",
                dict(
                    conversation_id=home["conversation"],
                    mode="full_access",
                    cloud_consent=True,
                    confirmation=FULL_ACCESS_CONFIRMATION,
                ),
                lambda _: None,
                "grant",
            )["token"]
            payload = {
                **request(home),
                "personal_home": True,
                "pm_control": True,
                "cloud_consent": True,
                "workspace_tools_version": 1,
                "agent_contract_version": 3,
                "access_token": token,
                "access_mode": "full_access",
                "run_id": str(uuid4()),
            }
            result = backend.process(payload, emit, "home-turn")
        self.assertEqual(len(calls), 1)
        self.assertEqual(result.get("personal_note_count"), 1)
        prompt = dict(calls[0].calls)["turn/start"]["input"]
        self.assertIn(self.note["content"], str(prompt))
        self.assertNotIn("Visible raw source", str(prompt))
        self.assertEqual([x["name"] for x in handoffs], ["pm_send_task_message"])
        self.assertNotIn(self.note["content"], str(handoffs))
        self.assertNotIn(self.note["content"], str(result))
        self.assertTrue(replies[0]["result"]["success"])

    def test_profile_reader_migrates_safely_and_can_return_to_the_original_thread(self):
        initial = self.fill()
        first, second = str(uuid4()), str(uuid4())
        self.book.set_reader(initial["version"], first)
        old = json.loads(self.book.settings.read_bytes())
        old["schema"] = 2
        old.pop("personality", None)
        del old["sharing"]["reader_profile"]
        self.book.settings.write_text(json.dumps(old))
        before = self.files()
        initial = self.book.status()
        self.assertTrue(initial["reader_connected"])
        self.assertFalse(initial["reader_profile"])
        self.assertTrue(self.book.read_for_thread(first, "status"))
        with self.assertRaises(ValueError):
            self.book.read_for_thread(second, "status")
        profile = self.base / "local-codex"
        other = self.base / "other-codex"
        profile.mkdir(mode=0o700)
        other.mkdir(mode=0o700)
        with patch.dict(os.environ, CODEX_HOME=str(profile), CODEX_THREAD_ID=second):
            with self.assertRaises(ValueError):
                self.book.share_reader_with_profile(initial["version"])
            with self.assertRaises(ValueError):
                self.invoke("share_reader", version=initial["version"], confirm=True)
        self.assertEqual(self.files(), before)
        with patch.dict(os.environ, CODEX_HOME=str(profile), CODEX_THREAD_ID=first):
            updated = self.book.share_reader_with_profile(initial["version"])
            self.assertTrue(updated["reader_profile"])
            self.assertEqual(json.loads(self.book.settings.read_bytes())["schema"], 4)
            self.assertNotIn(first, self.book.settings.read_text())
            self.assertNotIn(str(profile), self.book.settings.read_text())
            self.assertFalse(updated["shared"])
            snapshot = self.files()
            with self.assertRaises(ValueError):
                self.book.read_for_thread(second, "status")
            for identity in (first, second, str(uuid4())):
                with patch.dict(os.environ, CODEX_THREAD_ID=identity):
                    note = self.book.read_for_thread(identity, "recall", "lighthouse")["notes"]
                    self.assertEqual(note[0]["note"], self.note["content"])
                    self.assertTrue(
                        self.book.read_for_thread(identity, "source", "маяк")["historical_excerpts"]
                    )
            with patch.dict(os.environ, CODEX_HOME=str(other)):
                with self.assertRaises(ValueError):
                    self.book.read_for_thread(first, "status")
            with patch.dict(os.environ, CODEX_THREAD_ID=""):
                with self.assertRaises(ValueError):
                    self.book.read_for_thread(first, "status")
            self.assertEqual(snapshot, self.files())
            narrow = self.invoke("limit_reader", version=updated["version"], confirm=True)
            self.assertFalse(narrow["reader_profile"])
            self.assertTrue(narrow["reader_connected"])
            self.assertTrue(self.book.read_for_thread(first, "status"))
            with self.assertRaises(ValueError):
                self.book.read_for_thread(second, "status")
            updated = self.book.share_reader_with_profile(narrow["version"])
            self.invoke("disconnect_reader", version=updated["version"], confirm=True)
            with self.assertRaises(ValueError):
                self.book.read_for_thread(first, "status")

    def test_profile_grants_follow_ordinary_revocation(self):
        first = str(uuid4())
        init = self.fill()
        profile = self.base / "codex"
        profile.mkdir(mode=0o700)
        with patch.dict(os.environ, CODEX_HOME=str(profile), CODEX_THREAD_ID=first):
            for event in ("disable", "restore"):
                scoped = self.book.set_reader(init["version"], first)
                shared = self.book.share_reader_with_profile(scoped["version"])
                self.assertTrue(shared["reader_profile"])
                if event == "disable":
                    self.invoke("access", version=shared["version"], enabled=False, disconnect_all=True)
                else:
                    (self.state / GENERATION_FILE).write_bytes(b"new-profile")
                init = self.book.status()
                self.assertFalse(init["reader_profile"])
                with self.assertRaises(ValueError):
                    self.book.read_for_thread(first, "status")

    def test_ends_of_questions_inflection_and_short_prefixes(self):
        def note(content, topics):
            return {**self.note, "content": content, "topics": topics}

        flowers = [
            note("A flower on the invitation.", ["ромашка", "ромашки"]),
            note("The flower grew outside.", ["ромашка"]),
            note("The flower had white petals.", ["ромашка"]),
        ]
        others = [
            note("Memory of the coast.", ["память"]),
            note("A mention of maritime history.", ["мореплаватель"]),
        ]
        start = self.book.import_folder(self.folder, others + flowers)
        self.book.set_access(start["version"], self.route, True)
        for word in ["ромашку", "ромашках", "ромашке", "ромашки", "ромашкой", "ромашка"]:
            for first in [
                "Не уверен что память уже стала доступна давай проверим если ты что-нибудь помнишь про ",
                "море " * 1000 + "память о ",
            ]:
                query = first + word + "?"
                expected = self.invoke("preview", query=query)["notes"]
                self.assertEqual([n["note"] for n in expected], [c["content"] for c in flowers])
                self.assertEqual(expected, self.book.selection(self.route, query))
        self.assertEqual(self.book.selection(self.route, "Море"), [])
        self.assertEqual(self.book.selection(self.route, "не запоминай про ромашку"), [])
        with self.assertRaises(ValueError):
            self.invoke("preview", query="q" * 32_001)

    def test_profile_notes_survive_real_api_assembly_after_an_earlier_memory_denial(self):
        backend = NativeBackend(self.root, self.state, subscription_factory=FakeSubscription)
        self.addCleanup(backend.close)
        card = {**self.note, "topics": ["открытка"], "content": "The postcard depicts a red lighthouse."}
        ready = self.book.import_folder(self.folder, [card])
        enabled = self.book.set_sharing(ready["version"], True, api_ids=[self.route["connection"]])
        params = request(self.route)
        params.update(
            text="Сначала я просто пытался проверить как работает новая память. Помнишь что-нибудь про открытку?",
            history=[{"role": "assistant", "content": "I don't have any memory connected."}],
        )
        prompt = params["text"]
        preview_params = params.copy()
        preview_params["personal_preview_endpoint"] = preview_params.pop("api_connection")["endpoint"]
        with (
            patch.object(
                ProtoMindConfig,
                "from_env",
                return_value=ProtoMindConfig(data_dir=self.root / "proto_mind/data"),
            ),
            patch.object(APITransport, "answer", return_value="fixture result") as send,
        ):
            preview = backend.preview_context(preview_params)
            self.assertIn("personal memory is CONNECTED", str(preview["instruction_preview"]))
            self.assertNotIn(card["content"], str(preview["instruction_preview"]))
            self.assertEqual(preview["personal_recall"][0]["note"], card["content"])
            self.assertFalse(send.called)
            result = backend.process(params, lambda _: None, "personal")
            _, instructions, history, actual, _ = send.call_args.args
            self.assertEqual(history, params["history"])
            self.assertIn("personal memory is CONNECTED", instructions)
            self.assertNotIn("No relevant memory was selected for this turn.", instructions)
            self.assertNotIn(card["content"], instructions)
            self.assertIn(card["content"], actual)
            self.assertTrue(actual.endswith(prompt))
            self.assertEqual(result["personal_note_count"], 1)
            self.assertNotIn(card["content"], str(result))
            self.book.set_access(enabled["version"], self.route, False)
            no_notes = backend.preview_context(preview_params)
            self.assertNotIn("personal_recall", no_notes)
            self.assertNotIn("personal memory is CONNECTED", str(no_notes["instruction_preview"]))
            backend.process(params, lambda _: None, "disconnected")
            self.assertNotIn("personal memory is CONNECTED", str(send.call_args.args))
            self.assertNotIn(card["content"], str(send.call_args.args))

    def test_direct_address_uses_a_separate_phrase_with_original_evidence(self):
        from proto_mind.personal_archive import CONVERSATION_GUIDANCE, memory_block

        note = {**self.note, "content": "Ира предложила сделать для Миши открытку с маяком."}
        wording = "Ты предложила сделать для Миши открытку с маяком."
        state = self.book.import_folder(self.folder, [note])
        state = self.book.set_access(state["version"], self.route, True)
        thread = str(uuid4())
        state = self.book.set_reader(state["version"], thread)
        old_note = state["notes"][0]
        with self.book._reader(self.book._catalog()) as db:
            self.assertEqual(self.book._wordings(db), {})
        self.assertEqual(self.recall()[0]["note"], note["content"])
        changed = self.book.set_wordings(state["version"], {old_note["id"]: wording})
        self.assertEqual(changed["notes"], state["notes"])
        self.assertNotEqual(changed["version"], state["version"])
        self.assertTrue(self.book.status(self.route)["enabled"])
        files = self.files()
        recalled = self.recall()
        self.assertEqual(
            recalled,
            [
                dict(
                    note=wording,
                    day=old_note["sources"][0]["day"],
                    category="story",
                    addressed_to="current_user",
                )
            ],
        )
        self.assertEqual(recalled, self.invoke("preview", query="маяк")["notes"])
        self.assertEqual(recalled, self.book.read_for_thread(thread, "recall", "маяк")["notes"])
        self.assertNotIn(note["content"], memory_block(recalled))
        self.assertIn(CONVERSATION_GUIDANCE, memory_block(recalled))
        self.assertEqual(files, self.files())
        self.assertNotIn("Ира", self.book.search("", reference=note["refs"][0])[0]["text"])
        off = self.book.set_access(changed["version"], self.route, False, note=old_note["id"])
        self.assertFalse(self.recall())
        self.assertFalse(self.book.read_for_thread(thread, "recall", "маяк")["notes"])
        enabled = self.book.set_access(off["version"], self.route, True, note=old_note["id"])
        self.assertEqual(self.recall(), recalled)
        removed = self.book.set_wordings(enabled["version"], {old_note["id"]: None})
        self.assertEqual(removed["notes"], state["notes"])
        self.assertEqual(self.recall()[0]["note"], note["content"])
        self.assertNotIn("addressed_to", self.recall()[0])

    def test_rewording_is_atomic_and_does_not_outlive_the_original(self):
        info = self.connected()
        card = info["notes"][0]
        wording = "You proposed a blue lamp on the tower."
        before = self.files()
        for bad in (
            {},
            {card["id"]: "password = private"},
            {card["id"]: wording, "3" * 64: "extra"},
            {card["id"]: "a" * 421},
            {card["id"]: ""},
            {card["id"]: "<test>"},
        ):
            with self.assertRaises(ValueError):
                self.book.set_wordings(info["version"], bad)
        with patch.object(self.book, "_save", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.book.set_wordings(info["version"], {card["id"]: wording})
        self.assertEqual(before, self.files())
        state = self.book.set_wordings(info["version"], {card["id"]: wording})
        with self.assertRaises(ValueError):
            self.book.set_wordings(info["version"], {card["id"]: "Stale"})
        state = self.invoke(
            "edit_note",
            version=state["version"],
            note=card["id"],
            content=card["content"],
            topics=["tower", "lighthouse"],
        )
        self.assertEqual(self.recall()[0]["note"], wording)
        state = self.invoke(
            "edit_note",
            version=state["version"],
            note=card["id"],
            content="Different place.",
            topics=["lighthouse"],
        )
        self.assertEqual(self.recall()[0]["note"], "Different place.")
        with self.book._reader(self.book._catalog()) as db:
            self.assertEqual(self.book._wordings(db), {})
        updated = state["notes"][0]["id"]
        state = self.book.set_wordings(state["version"], {updated: "A new phrase."})
        self.invoke("delete_note", version=state["version"], note=updated, confirm=True)
        with self.book._reader(self.book._catalog()) as db:
            self.assertEqual(self.book._wordings(db), {})
            self.assertEqual(db.execute("pragma foreign_key_check").fetchall(), [])

    def test_api_addresses_the_user_and_preserves_other_people_and_history(self):
        from proto_mind.personal_archive import CONVERSATION_GUIDANCE

        backend = NativeBackend(self.root, self.state, subscription_factory=FakeSubscription)
        self.addCleanup(backend.close)
        entry = {
            **self.note,
            "content": "Аня предложила назвать маяк в честь Лены. Лена сказала «Я подумаю».",
        }
        phrase = "Ты предложила назвать маяк в честь Лены. Лена сказала «Я подумаю»."
        state = self.book.import_folder(self.folder, [entry])
        state = self.book.set_access(state["version"], self.route, True)
        state = self.book.set_wordings(state["version"], {state["notes"][0]["id"]: phrase})
        params = request(self.route)
        params["history"] = [{"role": "assistant", "content": "Аня предложила идею для Лены."}]
        with (
            patch.object(
                ProtoMindConfig,
                "from_env",
                return_value=ProtoMindConfig(data_dir=self.root / "proto_mind/data"),
            ),
            patch.object(APITransport, "answer", return_value="test answer") as send,
        ):
            result = backend.process(params, lambda _: None, "personal-turn")
            _, system, history, prompt, _ = send.call_args.args
            self.assertIn(CONVERSATION_GUIDANCE, system)
            self.assertNotIn(CONVERSATION_GUIDANCE, prompt)
            self.assertNotIn(phrase, system)
            self.assertIn(phrase, prompt)
            self.assertNotIn(entry["content"], prompt)
            self.assertEqual(history, params["history"])
            self.assertEqual(prompt.splitlines()[-1], params["text"])
            self.assertNotIn(phrase, str(result))
            self.assertNotIn(entry["content"], str(result))
            self.book.set_access(state["version"], self.route, False)
            backend.process(params, lambda _: None, "plain-turn")
            self.assertNotIn(CONVERSATION_GUIDANCE, str(send.call_args))
            self.assertNotIn(phrase, str(send.call_args))
