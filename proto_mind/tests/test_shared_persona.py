"""Offline contracts for one shared PM identity. Only fictional conversations."""

from __future__ import annotations

import json
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from proto_mind import native_codex
from proto_mind import shared_persona as p
from proto_mind.config import ProtoMindConfig
from proto_mind.native_acp import ACPTransport
from proto_mind.native_api import APITransport
from proto_mind.native_bridge import NativeBackend, NativeOllamaReasoner
from proto_mind.native_claude import ClaudeTransport
from proto_mind.native_claude_metadata import account_ref
from proto_mind.personal_archive import PersonalArchive, projection_for_turn
from proto_mind.private_state_gate import GENERATION_FILE
from proto_mind.tests.test_native import FakeRPC, FakeSubscription
from proto_mind.tests.test_personal_archive import for_route, request


def digest(text):
    return sha256(text.encode()).hexdigest()


def pair(question, reply, provider="api"):
    return (
        [dict(role="user", content=question), dict(role="assistant", content=reply)],
        [dict(provider=provider, question=digest(question), reply=digest(reply))],
    )


class PersonaTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="test-shared-persona-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "project"
        self.state = self.base / "state"
        self.state.mkdir(mode=0o700)
        self.book = PersonalArchive(self.root, self.state)
        self.route = for_route()
        self.codex = for_route("codex")
        self.entries = [
            ("story", "You said hello over a cup of tea.", ["beginnings", "знакомство"]),
            ("story", "You drew a silver bridge.", ["bridge", "мост"]),
            ("story", "You proposed a lighthouse. Lee drew it.", ["lighthouse", "маяк", "башня"]),
            ("story", "We discussed the golden lantern.", ["lantern", "фонарь"]),
            ("project", "The harbor is a drawing, not a completed town.", ["harbor", "гавань"]),
            ("style", "Informal greeting.", ["hello"]),
        ]
        mapping = {}
        cards = []
        for i, (category, body, topics) in enumerate(self.entries):
            key = f"id{i}"
            mapping[key] = {
                "parent": f"id{i - 1}" if i else None,
                "message": {
                    "author": {"role": "user"},
                    "create_time": 1577836800 + i * 31_622_400,
                    "content": {"content_type": "text", "parts": [f"source line {i}: a private example"]},
                },
            }
            cards.append(
                dict(category=category, content=body, topics=topics, refs=[digest("fiction\0" + key)])
            )
        folder = self.base / "input"
        folder.mkdir()
        (folder / "conversations.json").write_text(
            json.dumps([dict(id="fiction", title="Test only", mapping=mapping, current_node=key)])
        )
        original = self.book.import_folder(folder, cards)
        self.start = self.book.set_sharing(
            original["version"], True, api_ids=[self.route["connection"]], home=self.codex["conversation"]
        )
        self.first = self.start["notes"][0]["id"]
        self.lighthouse = self.start["notes"][2]["id"]
        self.profile = dict(
            p.defaults(), enabled=True, name="Finch", address="Robin", pins=[self.lighthouse, self.first]
        )
        self.ready = self.book.set_personality(self.start["version"], self.profile)
        config = patch.object(
            ProtoMindConfig,
            "from_env",
            return_value=ProtoMindConfig(data_dir=self.root / "proto_mind/data"),
        )
        config.start()
        self.addCleanup(config.stop)

    def make_backend(self, factory=FakeSubscription):
        b = NativeBackend(self.root, self.state, subscription_factory=factory)
        self.addCleanup(b.close)
        return b

    def project(self, q, route=None, history=None, resumed=False, **more):
        r = route or self.route
        payload = {**request(r), "text": q, **more}
        return projection_for_turn(
            self.book,
            payload,
            r["conversation"],
            "",
            operator=False,
            history=history or [],
            resumed=resumed,
        )

    def test_disabled_settings_and_legacy_v3_cannot_invent_a_persona(self):
        item = json.loads(self.book.settings.read_bytes())
        del item["personality"]
        item["schema"] = 3
        self.book.settings.write_text(json.dumps(item))
        before = self.book.settings.read_bytes()
        info = self.book.status(self.route)
        self.assertTrue(info["enabled"])
        self.assertFalse(info["personality"]["enabled"])
        self.assertIsNone(self.project("lighthouse").personality)
        self.assertEqual(before, self.book.settings.read_bytes())
        current = self.book.set_personality(info["version"], self.profile, self.route)
        self.assertTrue(current["enabled"])
        self.assertTrue(self.project("lighthouse").personality)
        self.assertEqual(json.loads(self.book.settings.read_bytes())["schema"], 4)
        with self.assertRaises(ValueError):
            self.book.set_personality(info["version"], self.profile)
        (self.state / GENERATION_FILE).write_bytes(b"restore")
        self.assertFalse(self.project("lighthouse").personality)

    def test_profile_is_not_an_instructions_or_permission_channel(self):
        for edits in (
            dict(name="name\nrole"),
            dict(address="11" * 8),
            dict(name="<system>"),
            dict(tone="bypass"),
            dict(enabled="true"),
            dict(handoff=1),
            dict(pins=[self.first, self.first]),
            dict(pins=["a" * 64]),
            dict(history="full"),
            dict(allowed=True),
        ):
            with self.assertRaises(ValueError):
                self.book.set_personality(self.ready["version"], {**self.profile, **edits})
        self.assertEqual(self.book.status(), self.ready)
        for flag in (
            dict(workspace_root="/work"),
            dict(delegated_input=True),
            dict(api_web=True),
            dict(cloud_consent=False),
            dict(skill_task={"name": "not allowed"}),
            dict(continuation="next"),
            dict(images=[1]),
            dict(access_token="uncertain"),
        ):
            self.assertIsNone(self.project("lighthouse", **flag).personality)
        self.assertIsNone(self.project("не запоминай про маяк").personality)
        self.book.set_access(self.ready["version"], self.route, False)
        self.assertFalse(self.project("lighthouse").notes)
        self.assertTrue(self.project("lighthouse", self.codex).personality)

    def test_plain_greeting_is_not_a_story_trigger(self):
        self.book.add(
            self.ready["version"],
            dict(
                content="An early train ride.",
                topics=["утро"],
                category="story",
                refs=[self.ready["notes"][0]["sources"][0]["key"]],
            ),
        )
        simple = self.project("Доброе утро!")
        self.assertEqual(simple.scene, "greeting")
        self.assertEqual(simple.selection, "none")
        self.assertNotIn("early train", str(simple.notes))
        scoped = self.project("Доброе утро, как там наш маяк?")
        self.assertEqual(scoped.selection, "topic")
        self.assertIn("lighthouse", str(scoped.notes))
        self.assertNotIn("early train", str(scoped.notes))

    def test_events_and_boundaries(self):
        self.assertEqual(
            self.project("Брат, как начиналась наша история и при чём тут башня?").selection, "origin"
        )
        start = self.project("С чего мы начинали?")
        self.assertEqual(start.notes[0]["note"], self.entries[0][1])
        self.assertEqual(start.since, "2020-01-01")
        first = self.project("When did we meet?")
        self.assertEqual(start.notes, first.notes)
        timeline = self.project("Расскажи нашу историю")
        self.assertEqual([t["note"] for t in timeline.notes[:3]], [self.entries[k][1] for k in (0, 2, 4)])
        self.assertEqual(self.project("Вспомни что-нибудь наше").notes[0]["note"], self.entries[2][1])
        self.assertFalse(
            [t for t in self.project("Помнишь что-нибудь о 1998 годе?").notes if t["category"] != "style"]
        )
        self.assertEqual(self.project("Кто ты?").scene, "identity")
        self.assertIn("earliest_available_date", start.context())
        self.assertNotIn("earliest_available_date", self.project("доброе утро").context())
        self.assertIn("second person", first.instructions())
        for text, scene in (
            ("Good morning", "greeting"),
            ("Не до шуток, мне тяжело", "support"),
            ("До завтра", "farewell"),
            ("Привет, исправь ошибку в проекте", "work"),
            ("Переведи слово маяк", "format"),
            ("Ты перепутал нас", "correction"),
        ):
            found = self.project(text)
            self.assertEqual(found.scene, scene)
            self.assertIn(p.SCENE_HINTS[scene], found.instructions())
            if scene in ("work", "format"):
                self.assertFalse(found.notes)
            if scene in ("support", "format", "work"):
                self.assertNotIn(p.TRAITS["humor"]["adaptive"], found.instructions())

    def test_reference_follows_user_topic_and_never_promotes_model_speculation(self):
        history, _ = pair("А помнишь нашу башню?", "I invented a new fact about an imaginary bridge.")
        answer = self.project("А кто это придумал?", history=history)
        self.assertEqual(answer.selection, "followup")
        self.assertEqual(answer.notes[0]["note"], self.entries[2][1])
        self.assertNotIn("imaginary bridge", str(answer.notes))
        self.assertNotIn("silver bridge", str(answer.notes))
        direct = self.project("А что про фонарь?", history=history)
        self.assertEqual(direct.selection, "topic")
        self.assertEqual(direct.notes[0]["note"], self.entries[3][1])
        self.assertEqual(self.project("Какая сегодня погода?", history=history).selection, "none")
        self.assertNotEqual(
            self.project("А ещё одну историю?", history=history).notes[0]["note"], self.entries[2][1]
        )
        self.book.set_personality(
            self.ready["version"], {**self.profile, "followups": False, "stories": "requested"}
        )
        self.assertNotIn(
            self.entries[2][1], str(self.project("А кто это придумал?", history=history).notes)
        )
        self.assertEqual(self.project("На берегу маяк").selection, "none")
        self.assertEqual(self.project("Помнишь про маяк?").selection, "topic")

    def test_pins_and_manual_moments_are_local_editable_and_reversible(self):
        card = dict(
            content="The team named our kite Zephyr.", category="story", topics=["kite", "zephyr"]
        )
        with self.assertRaises(ValueError):
            self.book.dispatch("personal_archive_moment", dict(card=card, version=self.ready["version"]))
        added = self.book.dispatch(
            "personal_archive_moment", dict(card=card, version=self.ready["version"], confirm=True)
        )
        row = added["notes"][-1]
        self.assertTrue(row["sources"][0]["manual"])
        self.assertTrue(self.book.search("zephyr"))
        self.assertEqual(self.project("zephyr").notes[0]["note"], card["content"])
        pinned = self.book.set_personality(added["version"], {**self.profile, "pins": [row["id"]]})
        self.assertIn("Zephyr", str(self.project("Вспомни что-нибудь наше").notes))
        off = self.book.set_access(pinned["version"], self.route, False, note=row["id"])
        self.assertNotIn("Zephyr", str(self.project("Вспомни что-нибудь наше").notes))
        cleared = self.book.dispatch(
            "personal_archive_delete_note", dict(version=off["version"], note=row["id"], confirm=True)
        )
        self.assertFalse(cleared["personality"]["pins"])
        self.assertFalse(self.book.search("zephyr"))
        self.assertEqual(cleared["summary"], self.start["summary"])
        self.assertTrue(self.book.search("example"))

    def test_per_chat_external_permissions_are_destination_bound(self):
        route = for_route()
        url = "https://other.example.invalid/v1"
        route["binding"] = digest(url)
        self.assertFalse(self.book.status(route)["enabled"])
        grant = self.book.set_access(self.ready["version"], route, True)
        self.assertTrue(grant["enabled"])
        self.assertFalse(grant["covered"])
        self.assertTrue(self.project("lighthouse", route, api_connection={"endpoint": url}).notes)
        self.assertFalse(self.project("lighthouse", route).notes)
        self.assertFalse(
            self.project(
                "lighthouse", {**route, "model": "other"}, api_connection={"endpoint": url}
            ).notes
        )
        self.assertFalse(
            self.project(
                "lighthouse",
                {**route, "binding": digest(url + "2")},
                api_connection={"endpoint": url + "2"},
            ).notes
        )
        for provider in ("claude", "acp"):
            ext = {**for_route("codex"), "provider": provider, "binding": digest(provider)}
            if provider == "acp":
                ext["connection"] = str(uuid4())
            self.assertFalse(self.book.status(ext)["enabled"])
            grant = self.book.set_access(grant["version"], ext, True)
            params = request(ext)
            params.update(
                personal_acp_connection_id=ext["connection"], acp_program={"digest": ext["binding"]}
            )

            def read(owner):
                return projection_for_turn(
                    self.book, params, ext["conversation"], "", operator=False, claude_ref=owner
                )

            self.assertTrue(read(ext["binding"]).notes)
            if provider == "claude":
                self.assertFalse(read(digest("other")).notes)
            else:
                params["acp_program"]["digest"] = digest("changed")
                self.assertFalse(read(ext["binding"]).notes)

    def test_switch_payload_is_short_verified_and_scoped_to_resumed_routes(self):
        history, trail = pair("Tell me about the lighthouse.", "The test sketch had a prism.")

        def selection(rows=history, proof=trail, linked=True):
            return self.project(
                "What about it?", self.codex, history=rows, resumed=linked, personal_turns=proof
            )

        active = selection()
        self.assertEqual(len(active.handoff), 1)
        self.assertIn("prism", active.context())
        self.assertNotIn("prism", str(active.preview()))
        self.assertNotIn("prism", active.instructions())
        self.assertFalse(selection(linked=False).handoff)
        self.assertFalse(selection(proof=[{**trail[0], "provider": "codex"}]).handoff)
        self.assertFalse(selection(proof=[{**trail[0], "question": "0" * 64}]).handoff)
        self.assertFalse(selection(rows=[]).handoff)
        secret, proof = pair("password 1234", "not stored")
        self.assertFalse(selection(secret, proof).handoff)
        rows, receipts = [], []
        for i in range(3):
            h, r = pair("a " * 200 + "end", str(i) + " hi " * 450)
            rows.extend(h)
            receipts.extend(r)
        limited = selection(rows, receipts)
        self.assertTrue(limited.handoff)
        self.assertLessEqual(sum(len(r["user"]) + len(r["assistant"]) for r in limited.handoff), p.BUDGET)
        self.book.set_personality(self.ready["version"], {**self.profile, "handoff": False})
        self.assertFalse(selection().handoff)

    def test_real_codex_rpc_api_and_back_uses_existing_session_and_only_the_missing_exchange(self):
        backend = self.make_backend(
            lambda path: native_codex.CodexSubscription(path, transport_factory=FakeRPC)
        )
        route = {**self.codex, "model": "fixture-model"}
        api = {**self.route, "conversation": route["conversation"]}
        start = {**request(route), "text": "Start here", "history": []}
        with patch.object(native_codex.shutil, "which", return_value="/unused/codex"):
            backend.process(start, lambda _: None, "first-turn")
            rpc = backend.subscription.rpc
            old = [
                dict(role="user", content="Start here"),
                dict(role="assistant", content="Hello operator."),
            ]
            msg = "I would like a lighthouse sketch"
            reply = "The new color is lavender."
            with patch.object(APITransport, "answer", return_value=reply) as send:
                result = backend.process(
                    {**request(api), "history": old, "text": msg}, lambda _: None, "in-between"
                )
                self.assertEqual(send.call_count, 1)
                self.assertIn(p.ROLE, send.call_args.args[1])
                self.assertIn("Finch", send.call_args.args[3])
                self.assertNotIn("Finch", send.call_args.args[1])
                self.assertEqual(result["personal_note_count"], 2)
                self.assertNotIn("Finch", str(result))
            newer, trail = pair(msg, reply)
            resumed = {**start, "history": old + newer, "personal_turns": trail, "text": "What about it?"}
            preview = backend.preview_context(resumed)
            self.assertEqual(preview["shared_persona"]["handoff_count"], 1)
            self.assertEqual(preview["personal_handoff"][0]["assistant"], reply)
            self.assertNotIn(reply, str(preview["manifest"]))
            rpc.reset_events()
            result = backend.process(resumed, lambda _: None, "return")
            self.assertEqual(result["shared_persona"]["handoff_count"], 1)
            self.assertNotIn(reply, str(result))
            inputs = [info["input"][0]["text"] for name, info in rpc.calls if name == "turn/start"]
            self.assertEqual(len(inputs), 2)
            self.assertIn(p.ROLE, inputs[-1])
            self.assertEqual(inputs[-1].count(reply), 1)
            self.assertNotIn("Hello operator.", inputs[-1])
            self.assertEqual(sum(name == "thread/resume" for name, _ in rpc.calls), 1)

    def test_identity_across_all_text_providers_with_no_live_requests(self):
        backend = self.make_backend()
        local = for_route("ollama")
        with patch.object(
            NativeOllamaReasoner, "_post", return_value={"message": {"content": "done"}}
        ) as send:
            result = backend.process(request(local), lambda _: None, "local")
            self.assertIn(p.ROLE, str(send.call_args))
            self.assertIn("Finch", str(send.call_args))
            self.assertEqual(result["shared_persona"]["scene"], "conversation")
        account = dict(
            connected=True,
            email="fixture@example.invalid",
            apiProvider="x",
            authMethod="local",
            subscriptionType="test",
        )
        claude = {**for_route("codex"), "provider": "claude", "binding": account_ref(account)}
        granted = self.book.set_access(self.ready["version"], claude, True)
        with (
            patch("proto_mind.native_bridge.claude_status", return_value=account),
            patch.object(ClaudeTransport, "answer", return_value="ok") as send,
        ):
            backend.process(request(claude), lambda _: None, "claude")
            self.assertIn(p.ROLE, send.call_args.args[3])
            self.assertNotIn("Finch", send.call_args.args[1])
            account["email"] = "other@example.invalid"
            backend.process(request(claude), lambda _: None, "wrong-account")
            self.assertNotIn("Finch", str(send.call_args))
        acp = {**for_route(), "provider": "acp", "binding": digest("program")}
        self.book.set_access(granted["version"], acp, True)
        with patch.object(ACPTransport, "answer", return_value="test agent") as send:
            params = {
                **request(acp),
                "personal_acp_connection_id": acp["connection"],
                "acp_program": {"digest": acp["binding"]},
            }
            backend.process(params, lambda _: None, "acp")
            self.assertIn(p.ROLE, send.call_args.args[3])
            self.assertIn("Finch", send.call_args.args[3])

    def test_personality_revoked_midturn_aborts_before_transport(self):
        backend = self.make_backend()
        read = backend.personal_archive.project

        def update(*args, **kwargs):
            first = read(*args, **kwargs)
            if first.personality:
                self.book.set_personality(self.ready["version"], {**self.profile, "enabled": False})
            return first

        with (
            patch.object(backend.personal_archive, "project", side_effect=update),
            patch.object(APITransport, "answer") as send,
        ):
            with self.assertRaisesRegex(Exception, "Personal memory changed"):
                backend.process(request(self.route), lambda _: None, "changing")
            self.assertEqual(send.call_count, 0)

    def test_preview_overrides_are_local_no_writes_or_identity_enrollment(self):
        before = self.book.settings.read_bytes()
        target = {**self.profile, "tone": "reserved", "name": "Other"}
        reply = self.book.dispatch(
            "personal_archive_preview",
            dict(query="А кто это придумал?", previous="Маяк", draft_profile=target),
        )
        self.assertEqual(reply["personality"]["name"], "Other")
        self.assertEqual(reply["personality"]["selection"], "followup")
        self.assertEqual(before, self.book.settings.read_bytes())
        self.assertEqual(self.book.status()["personality"], self.profile)

    def test_bulk_episodes_verify_sources_before_activation_and_keep_individual_bindings(self):
        extra = dict(
            content="A lantern painting was planned.",
            category="story",
            topics=["poster"],
            refs=[self.ready["notes"][1]["sources"][0]["key"]],
        )
        new_profile = {**self.profile, "pins": [digest(extra["content"])]}
        original = self.book.settings.read_bytes()
        with self.assertRaises(ValueError):
            self.book.add_reviewed(
                self.ready["version"],
                [extra, {**extra, "content": "Other", "refs": ["0" * 64]}],
                personality=new_profile,
            )
        with self.assertRaises(ValueError):
            self.book.add_reviewed(
                self.ready["version"], [extra], personality={**self.profile, "pins": ["c" * 64]}
            )
        self.assertEqual(original, self.book.settings.read_bytes())
        self.assertEqual(len(list(self.book.path.glob("*.sqlite3"))), 1)
        updated = self.book.add_reviewed(self.ready["version"], [extra], personality=new_profile)
        self.assertEqual(updated["personality"], new_profile)
        self.assertTrue(self.book.status(self.route)["enabled"])
        self.assertEqual(updated["notes"][:-1], self.ready["notes"])
        self.assertEqual(self.project("What about the poster?").notes[0]["note"], extra["content"])

    def test_direct_drafts_and_handoffs_never_embed_a_biography_in_output_instructions(self):
        for text in (
            "Напиши клиенту письмо про маяк",
            "Переведи «маяк»",
            "Draft an email about the lighthouse",
            "Ответь только цифрой",
            "Составь короткий ответ для клиента про мост",
        ):
            result = self.project(text)
            self.assertEqual(result.scene, "format", text)
            self.assertFalse(result.context())
            self.assertFalse(result.notes)
            self.assertNotIn("Finch", result.instructions())
        check = self.project("Как меня зовут?")
        self.assertEqual(check.scene, "identity")
        self.assertNotIn("lighthouse", str(check.notes))
        self.assertIn("Robin", check.context())

    def test_repeated_story_request_moves_on_and_does_not_look_past_a_change_of_subject(self):
        first, _ = pair("Вспомни что-нибудь наше", "Earlier answer.")
        second, _ = pair("А что еще?", "Another answer.")
        one = self.project("А что еще?", history=first)
        two = self.project("А еще?", history=first + second)
        self.assertEqual(one.selection, "another")
        self.assertEqual(two.selection, "another")
        self.assertNotEqual(one.notes[0]["note"], two.notes[0]["note"])
        unrelated, _ = pair("Переведи слово маяк", "lighthouse")
        self.assertEqual(self.project("А что дальше?", history=first + unrelated).selection, "none")

    def test_local_reader_respects_updated_profile_and_does_not_change_storage(self):
        thread = str(uuid4())
        self.book.set_reader(self.ready["version"], thread)
        saved = self.book.settings.read_bytes()
        result = self.book.read_for_thread(thread, "recall", "lighthouse")
        self.assertEqual(result["personality"]["name"], self.profile["name"])
        self.assertNotIn("pins", result["personality"])
        self.assertEqual(self.book.settings.read_bytes(), saved)

    def test_earliest_record_year_month_and_explicit_follow_up(self):
        for text in (
            "Когда мы впервые встретились?",
            "С чего мы начинали?",
            "А помнишь, как мы познакомились?",
        ):
            start = self.project(text)
            self.assertEqual(start.selection, "origin")
            self.assertTrue(start.notes[0]["day"].startswith("2020-01"))
        whole = self.project("Можешь нам рассказать свою историю?")
        self.assertEqual(whole.selection, "timeline")
        first = self.project("Что у нас было в январе 2020 года?")
        self.assertEqual(first.selection, "timeline")
        self.assertEqual(first.notes[0]["day"], "2020-01-01")
        prior, _ = pair("Что мы обсуждали в январе 2020 года?", "Earlier response")
        later = self.project("А в августе 2020?", history=prior)
        self.assertFalse([n for n in later.notes if n["category"] != "style"])
        self.assertEqual(self.project("А в январе 2021?", history=prior).selection, "timeline")
        self.assertEqual(self.project("А в январе 2021?").selection, "none")
        self.assertEqual(p.dates("in February 2022"), ({"2022"}, {"02"}))
        self.assertEqual(p.dates("Что было в мае 2025-го"), ({"2025"}, {"05"}))
        self.assertEqual(p.dates("May I ask?"), (set(), set()))
