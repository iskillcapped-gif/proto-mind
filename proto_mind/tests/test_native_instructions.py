"""Local Native instruction inspection without provider calls or store writes."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from proto_mind import native_bridge as bridge
from proto_mind.config import ProtoMindConfig
from proto_mind.models import MemoryRecord
from proto_mind.native_agent import AGENT_INSTRUCTIONS
from proto_mind.native_codex import CHAT_DEVELOPER_INSTRUCTIONS
from proto_mind.native_instructions import (
    NativeInstructionError,
    build_instruction_receipt,
    build_instruction_preview,
    claude_session_contract,
    claude_system_text,
    legacy_subscription_instructions,
    prepare_local_instructions,
    validate_instruction_receipt,
    validate_instruction_preview,
)
from proto_mind.observer import Observer
from proto_mind.persona_activation import PersonaTurnActivation
from proto_mind.persona_engine import PersonaRuntimeContext
from proto_mind.reasoners.ollama_reasoner import OllamaReasoner
from proto_mind.tests.test_native import FakeSubscription


class NativeInstructionContractTests(unittest.TestCase):
    def setUp(self):
        self.observer = Observer().analyze("What do you remember about my response preference?")
        self.memory = MemoryRecord(
            id="instruction-memory-1",
            content="The operator prefers evidence before conclusions.",
            type="preference",
            importance=0.9,
            source="operator",
            tags=["memory", "response_style", "preference"],
        )

    def prepared(self, provider="codex", *, activation=None):
        return prepare_local_instructions(
            provider,
            self.observer,
            [self.memory],
            ["State uncertainty explicitly."],
            persona_activation=activation,
        )

    def test_codex_chat_preview_contains_exact_two_local_layers_and_hashes(self):
        prepared = self.prepared()
        self.assertIn("```pm-app", prepared.text)
        preview = build_instruction_preview(
            provider="codex",
            mode="chat",
            operator=False,
            prepared=prepared,
            developer_instructions=CHAT_DEVELOPER_INSTRUCTIONS,
            selected_memory=[self.memory],
            correction_hints=["State uncertainty explicitly."],
            retrieval_performed=True,
        )

        self.assertIs(validate_instruction_preview(preview), preview)
        self.assertEqual([item["id"] for item in preview["layers"]], ["base_instructions", "developer_instructions"])
        self.assertEqual(preview["layers"][0]["text"], prepared.text)
        self.assertEqual(preview["layers"][1]["text"], CHAT_DEVELOPER_INSTRUCTIONS)
        self.assertEqual(preview["layers"][0]["sha256"], hashlib.sha256(prepared.text.encode()).hexdigest())
        self.assertEqual(preview["persona_state"], "legacy")
        self.assertFalse(preview["provider_owned_instructions"]["available_to_proto_mind"])
        self.assertFalse(preview["private_reasoning_included"])

    def test_full_mac_and_ollama_project_their_actual_distinct_placements(self):
        codex = build_instruction_preview(
            provider="codex",
            mode="full_access",
            operator=False,
            prepared=self.prepared(),
            developer_instructions=AGENT_INSTRUCTIONS,
            selected_memory=[self.memory],
            correction_hints=["State uncertainty explicitly."],
            retrieval_performed=True,
        )
        ollama_prepared = self.prepared("ollama")
        ollama = build_instruction_preview(
            provider="ollama",
            mode="chat",
            operator=False,
            prepared=ollama_prepared,
            developer_instructions=None,
            selected_memory=[self.memory],
            correction_hints=["State uncertainty explicitly."],
            retrieval_performed=True,
        )

        self.assertEqual(codex["layers"][1]["source"], "full_mac_static_contract")
        self.assertEqual(codex["layers"][1]["text"], AGENT_INSTRUCTIONS)
        self.assertEqual([item["placement"] for item in ollama["layers"]], ["ollama_system_message"])
        expected = OllamaReasoner(ProtoMindConfig())._build_system_prompt(
            self.observer, [self.memory], ["State uncertainty explicitly."],
        )
        self.assertEqual(ollama["layers"][0]["text"], expected)

    def test_operator_and_mock_routes_have_no_fabricated_instruction_layer(self):
        operator = build_instruction_preview(
            provider="codex", mode="full_access", operator=True,
            prepared=None, developer_instructions=None,
        )
        mock = build_instruction_preview(
            provider="mock", mode="chat", operator=False,
            prepared=None, developer_instructions=None,
        )

        for preview in (operator, mock):
            self.assertEqual(preview["layers"], [])
            self.assertEqual(preview["persona_state"], "bypassed")
            self.assertFalse(preview["recomputed_on_send"])
            self.assertTrue(preview["no_model_call"] and preview["no_store_write"])

    def test_persona_projection_is_labelled_brother_without_persistence(self):
        with tempfile.TemporaryDirectory(prefix="instruction-persona-") as temporary:
            root = Path(temporary) / "project"
            activation = PersonaTurnActivation(
                project_root=root.resolve(),
                runtime=PersonaRuntimeContext(
                    provider="codex_subscription",
                    model="fixture-model",
                    access_mode="chat",
                    workspace_id="unbound",
                    workspace_label="unbound",
                    network_state="disabled",
                ),
                context_injection_state="default_disabled",
                readiness_hash="a" * 64,
            )
            preview = build_instruction_preview(
                provider="codex",
                mode="chat",
                operator=False,
                prepared=self.prepared(activation=activation),
                developer_instructions=CHAT_DEVELOPER_INSTRUCTIONS,
                selected_memory=[self.memory],
                correction_hints=["State uncertainty explicitly."],
                retrieval_performed=True,
            )

            self.assertEqual(preview["persona_state"], "brother")
            self.assertIn("```pm-app", preview["layers"][0]["text"])
            self.assertEqual(preview["layers"][0]["source"], "brother_persona_current_projection")
            self.assertIn("Proto-Mind Persona Context v1", preview["layers"][0]["text"])
            self.assertFalse(root.exists())

    def test_projection_refuses_text_hash_shape_and_canonical_material_tampering(self):
        preview = build_instruction_preview(
            provider="codex",
            mode="chat",
            operator=False,
            prepared=self.prepared(),
            developer_instructions=CHAT_DEVELOPER_INSTRUCTIONS,
            selected_memory=[self.memory],
            correction_hints=["State uncertainty explicitly."],
            retrieval_performed=True,
        )
        mutations = (
            ("layer text", lambda row: row["layers"][0].__setitem__("text", "changed")),
            ("layer hash", lambda row: row["layers"][0].__setitem__("sha256", "0" * 64)),
            ("provider boundary", lambda row: row["provider_owned_instructions"].__setitem__("included", True)),
            ("projection hash", lambda row: row.__setitem__("projection_hash", "0" * 64)),
            ("material", lambda row: row.__setitem__("hash_material", "{}")),
        )
        for label, mutate in mutations:
            changed = deepcopy(preview)
            mutate(changed)
            with self.subTest(label=label), self.assertRaises(NativeInstructionError):
                validate_instruction_preview(changed)

    def test_legacy_codex_builder_remains_byte_compatible(self):
        raw = OllamaReasoner(ProtoMindConfig())._build_system_prompt(
            self.observer, [self.memory], ["State uncertainty explicitly."],
        )
        self.assertEqual(self.prepared().text, legacy_subscription_instructions(raw))

    def test_claude_system_prompt_is_session_stable_and_turn_context_is_separate(self):
        first = self.prepared("claude")
        later = prepare_local_instructions("claude", Observer().analyze("Fix the failing parser test."), [], [])
        self.assertEqual(first.system_text, later.system_text)
        self.assertEqual(first.system_text, claude_system_text(full_access=False, workspace_tools=False))
        self.assertNotIn("Observer interpretation", first.system_text)
        self.assertIn("```pm-app", first.turn_context)
        self.assertNotIn("```pm-app", first.system_text)
        self.assertIn("query_type: memory_inventory", first.turn_context)
        self.assertIn("query_type: new_question", later.turn_context)
        self.assertIn(self.memory.content, first.turn_context)
        self.assertNotIn(self.memory.content, later.turn_context)
        # The inspected layer still carries every PM-authored part in the familiar order.
        static = OllamaReasoner.STATIC_PROMPT
        self.assertEqual(first.text, static + first.turn_context + first.system_text[len(static):])
        self.assertNotEqual(claude_session_contract(full_access=False, workspace_tools=False),
                            claude_session_contract(full_access=True, workspace_tools=True))

    def test_one_very_long_memory_record_is_bounded_for_every_provider(self):
        record = MemoryRecord(id="long-memory", content="Мы решили использовать SQLite. " + "x" * 30_000,
                              type="decision", importance=0.9, source="operator", tags=["decision"])
        for provider, mode in [("codex", "chat"), ("api", "chat"), ("ollama", "chat"),
                               ("claude", "chat"), ("claude", "full_access")]:
            with self.subTest(provider=provider, mode=mode):
                prepared = prepare_local_instructions(provider, self.observer, [record], [],
                    claude_full_access=mode == "full_access", claude_workspace_tools=mode == "full_access")
                receipt = build_instruction_receipt(provider=provider, mode=mode, prepared=prepared,
                    developer_instructions=CHAT_DEVELOPER_INSTRUCTIONS if provider == "codex" else None,
                    selected_memory=[record], correction_hints=[])
                self.assertEqual(receipt["layer_count"], 2 if provider == "codex" else 1)
                self.assertIn("[Memory record truncated; do not infer the omitted part.]", prepared.text)
                self.assertNotIn("[Local context truncated", prepared.text)
                if provider == "claude":
                    self.assertIn("truncated", prepared.turn_context)
                    self.assertNotIn("truncated", prepared.system_text)
        # The whole-context bound remains a safety net for other oversized sections.
        hints = ["Check " + "y" * 6000] * 5
        for provider in ["api", "claude"]:
            with self.subTest(provider=provider, section="hints"):
                prepared = prepare_local_instructions(provider, self.observer, [], hints)
                build_instruction_receipt(provider=provider, mode="chat", prepared=prepared,
                                          developer_instructions=None, selected_memory=[], correction_hints=hints)
                self.assertIn("[Local context truncated; do not infer omitted facts.]", prepared.text)

    def test_instruction_receipt_matches_projection_without_storing_instruction_content(self):
        prepared = self.prepared()
        preview = build_instruction_preview(
            provider="codex",
            mode="chat",
            operator=False,
            prepared=prepared,
            developer_instructions=CHAT_DEVELOPER_INSTRUCTIONS,
            selected_memory=[self.memory],
            correction_hints=["State uncertainty explicitly."],
            retrieval_performed=True,
        )
        receipt = build_instruction_receipt(
            provider="codex",
            mode="chat",
            prepared=prepared,
            developer_instructions=CHAT_DEVELOPER_INSTRUCTIONS,
            selected_memory=[self.memory],
            correction_hints=["State uncertainty explicitly."],
        )

        self.assertIs(validate_instruction_receipt(receipt), receipt)
        self.assertTrue(receipt["content_free"] and receipt["assembled_for_provider_call"])
        self.assertFalse(receipt["instruction_text_stored"] or receipt["provider_delivery_verified"])
        self.assertEqual(receipt["selected_memory_ids"], [self.memory.id])
        self.assertEqual(
            [item["sha256"] for item in receipt["layers"]],
            [item["sha256"] for item in preview["layers"]],
        )
        serialized = json.dumps(receipt, ensure_ascii=False)
        self.assertNotIn(self.memory.content, serialized)
        self.assertNotIn("State uncertainty explicitly.", serialized)
        self.assertNotIn(CHAT_DEVELOPER_INSTRUCTIONS, serialized)
        self.assertTrue(all("text" not in layer for layer in receipt["layers"]))

    def test_instruction_receipt_refuses_tampering_and_non_provider_routes(self):
        receipt = build_instruction_receipt(
            provider="codex",
            mode="full_access",
            prepared=self.prepared(),
            developer_instructions=AGENT_INSTRUCTIONS,
            selected_memory=[self.memory],
            correction_hints=["State uncertainty explicitly."],
        )
        mutations = (
            ("stored text", lambda row: row["layers"][0].__setitem__("text", "hidden")),
            ("layer count", lambda row: row.__setitem__("layer_count", 1)),
            ("delivery claim", lambda row: row.__setitem__("provider_delivery_verified", True)),
            ("private reasoning", lambda row: row.__setitem__("private_reasoning_included", True)),
            ("receipt hash", lambda row: row.__setitem__("receipt_hash", "0" * 64)),
            ("material", lambda row: row.__setitem__("hash_material", "{}")),
        )
        for label, mutate in mutations:
            changed = deepcopy(receipt)
            mutate(changed)
            with self.subTest(label=label), self.assertRaises(NativeInstructionError):
                validate_instruction_receipt(changed)
        with self.assertRaisesRegex(NativeInstructionError, "real supported provider"):
            build_instruction_receipt(
                provider="mock",
                mode="chat",
                prepared=self.prepared(),
                developer_instructions=None,
            )

    def test_actual_ollama_reasoner_receipt_matches_sent_system_message(self):
        reasoner = bridge.NativeOllamaReasoner(ProtoMindConfig(), [])
        with patch.object(
            bridge,
            "local_ollama_request",
            return_value={"message": {"content": "Local answer."}},
        ) as request:
            answer = reasoner.respond(
                "Current question",
                [self.memory],
                self.observer,
                ["State uncertainty explicitly."],
            )

        receipt = reasoner.last_instruction_receipt
        system_message = request.call_args.args[2]["messages"][0]["content"]
        self.assertEqual(answer, "Local answer.")
        self.assertIs(validate_instruction_receipt(receipt), receipt)
        self.assertEqual(receipt["provider"], "ollama")
        self.assertEqual(receipt["mode"], "chat")
        self.assertEqual(receipt["layer_count"], 1)
        self.assertEqual(
            receipt["layers"][0]["sha256"],
            hashlib.sha256(system_message.encode()).hexdigest(),
        )
        serialized = json.dumps(receipt, ensure_ascii=False)
        self.assertNotIn(self.memory.content, serialized)
        self.assertNotIn("State uncertainty explicitly.", serialized)


class NativeInstructionBridgeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="instruction-bridge-")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.root = self.base / "project"
        self.state = self.base / "private"
        self.data = self.root / "proto_mind/data"
        self.data.mkdir(parents=True)
        self.memory = MemoryRecord(
            id="bridge-memory-1",
            content="The operator prefers evidence before conclusions.",
            type="preference",
            importance=1.0,
            source="operator",
            tags=["memory", "response_style", "preference"],
        )
        (self.data / "persistent_memory.json").write_text(
            json.dumps([self.memory.to_dict()]), encoding="utf-8",
        )
        self.backend = bridge.NativeBackend(self.root, self.state, subscription_factory=FakeSubscription)
        self.addCleanup(self.backend.close)
        config = patch.object(ProtoMindConfig, "from_env", return_value=ProtoMindConfig(data_dir=self.data))
        config.start()
        self.addCleanup(config.stop)

    def files(self):
        return {
            str(path.relative_to(self.base)): path.read_bytes()
            for path in self.base.rglob("*") if path.is_file()
        }

    def test_context_preview_runs_only_read_only_core_retrieval_and_never_contacts_provider(self):
        conversation = str(uuid4())
        coordinator = self.backend._coordinator(conversation)
        coordinator.pending_correction_hints = ["Carry this verified correction once."]
        before = self.files()

        result = self.backend.preview_context({
            "text": "What do you remember about my response preference?",
            "conversation_id": conversation,
            "provider": "codex",
            "model": "fixture-model",
            "cloud_consent": False,
            "persona_enabled": False,
            "history": [],
        })

        preview = result["instruction_preview"]
        self.assertTrue(preview["read_only_retrieval_performed"])
        self.assertEqual(preview["selected_memory_ids"], [self.memory.id])
        self.assertIn(self.memory.content, preview["layers"][0]["text"])
        self.assertIn("Carry this verified correction once.", preview["layers"][0]["text"])
        self.assertEqual(result["manifest"]["recall"], "read_only_current_projection_recomputed_at_send")
        self.assertEqual(self.backend.subscription.calls, [])
        self.assertFalse(self.state.exists())
        self.assertEqual(before, self.files())

    def test_preview_and_send_apply_the_same_project_scope(self):
        conversation = str(uuid4())
        params = {"text":"Мы решили использовать SQLite для хранения памяти.",
                  "conversation_id":conversation, "provider":"codex", "cloud_consent":True,
                  "workspace_root":str(self.root)}
        saved = self.backend.process(params, lambda _:None, "scope-save")
        query = {**params, "text":"Что используем сейчас для хранения памяти?"}
        before = self.files()
        preview = self.backend.preview_context(query)["instruction_preview"]
        self.assertEqual(before, self.files())
        sent = self.backend.process(query, lambda _:None, "scope-recall")
        self.assertEqual(preview["selected_memory_ids"], sent["work_session"]["instruction_receipt"]["selected_memory_ids"])
        self.assertIn("SQLite", preview["layers"][0]["text"])
        unbound = self.backend.preview_context({**query, "workspace_root":""})["instruction_preview"]
        self.assertNotIn("SQLite", unbound["layers"][0]["text"])

    def test_actual_send_persists_only_content_free_instruction_receipt(self):
        conversation = str(uuid4())
        coordinator = self.backend._coordinator(conversation)
        coordinator.pending_correction_hints = ["Carry this verified correction once."]

        result = self.backend.process({
            "text": "What do you remember about my response preference?",
            "conversation_id": conversation,
            "run_id": str(uuid4()),
            "provider": "codex",
            "model": "fixture-model",
            "cloud_consent": True,
            "persona_enabled": False,
            "history": [],
        }, lambda _: None, "instruction-receipt")

        receipt = result["work_session"]["instruction_receipt"]
        self.assertIs(validate_instruction_receipt(receipt), receipt)
        self.assertEqual(receipt["selected_memory_ids"], [self.memory.id])
        self.assertEqual(receipt["correction_hint_count"], 1)
        self.assertEqual(
            receipt["layers"][0]["sha256"],
            hashlib.sha256(self.backend.subscription.calls[0][1].encode()).hexdigest(),
        )
        self.assertEqual(
            receipt["layers"][1]["sha256"],
            hashlib.sha256(CHAT_DEVELOPER_INSTRUCTIONS.encode()).hexdigest(),
        )
        stored = json.loads(
            (self.state / "work_sessions" / f"{result['work_session']['id']}.json").read_text()
        )["instruction_receipt"]
        stored_receipt = json.dumps(stored, ensure_ascii=False)
        self.assertNotIn(self.memory.content, stored_receipt)
        self.assertNotIn("Carry this verified correction once.", stored_receipt)
        self.assertNotIn(CHAT_DEVELOPER_INSTRUCTIONS, stored_receipt)


if __name__ == "__main__":
    unittest.main()
