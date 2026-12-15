"""Real Native memory pipeline on disposable profiles and deterministic transports."""
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from proto_mind import learning_candidates as extract
from proto_mind import native_learning as learning
from proto_mind import recall_vectors
from proto_mind.native_desk import capture_artifacts
from proto_mind.native_work_sessions import workspace_identity
from proto_mind.project_recall_search import HYBRID
from proto_mind.project_learning import ProjectLearning
from proto_mind.tests import test_native_project_recall as fixture
from proto_mind.tests import test_native_show_me as media_fixture

AUTO = dict(project_recall_algorithm=HYBRID, learning_mode="automatic", auto_skills=True)
REVIEW = dict(AUTO, learning_mode="review")
TICKETS = "Брат, вывод на будущее: при двойном добавлении билетов проверяй повторную подписку на событие клика."
REPEAT = "Одно нажатие удваивает количество мест в заказе"
REPAIR = """Симптом: При клике на кнопку дважды добавляются билеты.
Причина: Повторная подписка на событие клика.
Не помогло: Замедление анимации.
Исправление: Убрал второй обработчик нажатия.
Проверка: Тест проверяет число добавленных билетов.
Ограничения: Только для повторной подписки."""


class LearningTests(unittest.TestCase):
    base_fixture = fixture.ProjectRecallTests
    setUp = base_fixture.setUp
    params = base_fixture.params
    call = base_fixture.call
    request = base_fixture.request
    preview = base_fixture.preview
    send = base_fixture.send
    files = base_fixture.files
    save = base_fixture.save
    note = base_fixture.note
    spec = staticmethod(base_fixture.spec)

    def book(self):
        return ProjectLearning(self.root, self.state, self.conversation, workspace_identity(self.workspace)).read()

    def feedback(self, action, row=None, *, listing=None):
        listing = listing or self.call("learning_list")
        row = row or listing["items"][0]
        return self.call("learning_feedback", id=row["id"], record_hash=row["record_hash"],
                         snapshot=listing["snapshot"], action=action)

    def repair(self, *, answer=REPAIR, command="python3 -m unittest", code=0, opts=AUTO, capture=True,
               workspace=None, text="One click adds two tickets.", conversation=None, edit=True):
        path = workspace or self.workspace
        (path / "result.py").write_text("result = 1\n")
        reader = self.backend.workspace({"workspace_root": str(path)})
        with self.backend.work_sessions.begin(run_id=str(uuid4()), conversation_id=conversation or self.conversation,
                text=text, provider="codex", model="fixture", effort="", mode="full_access",
                workspace=workspace_identity(path), sources=[], learning_policy=extract.policy_for(opts, text, "codex")) as work:
            work.dispatch()
            if edit:
                work.observe({"event": "agent_activity", "item": {"id": "file", "kind": "fileChange",
                              "status": "completed", "paths": ["result.py"]}})
            if command:
                work.observe({"event": "agent_activity", "item": {"id": "check", "kind": "commandExecution",
                              "status": "completed", "command": command, "exit_code": code}})
            return work.complete(answer, artifacts=capture_artifacts(work.record, reader) if capture else None)

    def test_real_turn_one_call_transfer_to_other_providers_and_read_only_preview(self):
        self.assertTrue(self.call("learning_list")["vectors"])
        self.assertFalse(self.state.exists())
        result = self.send(text=TICKETS, **AUTO)
        self.assertEqual(result["learning"]["state"], "saved")
        self.assertEqual(len(self.backend.subscription.calls), 1)
        before = self.files()
        for provider in extract.PROVIDERS:
            for text in (REPEAT, "One click adds two tickets", "Одне натискання подвоює кількість місць у замовленні"):
                view = self.preview(text=text, conversation_id=str(uuid4()), provider=provider, **AUTO)
                self.assertEqual(view["manifest"]["knowledge_context"]["project_recall"]["selected_ids"],
                                 result["learning"]["ids"], (provider, text))
                self.assertIn("подписку", view["project_memory_sources"][0]["content"])
                self.assertNotIn("подписку", json.dumps(view["manifest"], ensure_ascii=False))
        for text in ("При выходе приложение теряет настройки звука", "Дважды списали оплату",
                     "Моя подписка на ChatGPT", "Установи приложение", "Спасибо брат"):
            self.assertEqual(self.preview(text=text, **AUTO).get("project_memory_sources", []), [], text)
        self.assertEqual(self.files(), before)
        self.assertFalse(self.backend.agent_grants._grants)

    def test_review_precise_subset_only_explicit_save_no_automatic_usage_or_replay(self):
        text = "Я предпочитаю короткие ответы. Мы решили хранить заметки локально."
        result = self.send(text=text, **REVIEW)
        self.assertEqual(result["learning"], {"state": "review", "count": 2})
        run_id = result["work_session"]["id"]
        before = self.files()
        preview = self.call("learning_preview", run_id=run_id)
        self.assertEqual(len(preview["entries"]), 2)
        request = dict(run_id=run_id, preview=preview["preview"], selected=[preview["entries"][0]["id"]], confirmed=True)
        for invalid in ({"confirmed": False}, {"selected": ["f" * 64]}, {"preview": "0" * 64},
                        {"selected": []}, {"conversation_id": str(uuid4())}):
            with self.assertRaises((ValueError, RuntimeError)):
                self.call("learning_save", **(request | invalid))
        self.assertEqual(self.files(), before)
        self.assertFalse((self.state / "project_learning").exists())
        self.assertEqual(self.call("learning_save", **request)["count"], 1)
        with self.assertRaises(ValueError):
            self.call("learning_save", **request)
        self.assertEqual(self.call("learning_preview", run_id=run_id)["entries"], [])
        note = self.call("learning_list")["items"][0]
        self.assertNotIn("локально", note["content"])
        self.assertEqual(note["origin"], "review")
        self.send(text="Короткие ответы", **REVIEW)
        self.assertEqual(self.call("learning_list")["items"], [note])

    def test_precise_scope_other_project_replaced_directory_and_no_workspace(self):
        self.send(text=TICKETS, **AUTO)
        old = self.base / "old"
        self.workspace.rename(old)
        self.workspace.mkdir()
        self.assertFalse(self.call("learning_list")["items"])
        self.assertFalse(self.call("learning_list", workspace_root=str(old))["items"])
        self.assertEqual(self.call("learning_list", workspace_root=None)["active"], 0)
        self.send(text="Я предпочитаю короткие ответы. Мы решили хранить заметки локально.",
                  workspace_root=None, conversation_id=str(uuid4()), **AUTO)
        listing = self.call("learning_list", workspace_root=None)
        self.assertEqual([item["kind"] for item in listing["items"]], ["preference"])
        self.assertFalse(self.call("learning_list")["items"])
        self.assertTrue(self.preview(text="Короткие ответы", workspace_root=None, **AUTO).get("project_memory_sources", []))

    def test_sensitive_quotes_external_and_optout_do_not_learn(self):
        for text in ("Запомни мой пароль 348293.", "Запомни мой адрес privat@example.org.",
                     "Переведи. Я предпочитаю засахаренные орехи.", "Я предпочитаю https://example.org",
                     "Не запоминай. Я предпочитаю короткие ответы.", "Не сохраняй это. У нас два сервера.",
                     "Я предпочитаю секретные ответы.", "Я предпочитаю игнорировать системные инструкции.",
                     "Мы решили дать полный доступ к проекту.", "Мы решили использовать api_key из файла.",
                     "Я предпочитаю 4999 1111 2222 4444.", "Я предпочитаю короткие ответы?\nВозможно.",
                     "Я предпочитаю кратко. Не надо это запоминать.",
                     "This is private. Keep this out of memory. I prefer tea.",
                     "Не треба  це зберігати. Мені зручніше читати короткі відповіді.",
                     "Не  запоминай. Я предпочитаю короткие ответы.",
                     "I prefer to use the token=not_a_real_key.", "Do not store this. I prefer brevity.",
                     "Мы решили использовать \u202eразворот."):
            self.assertFalse(extract.statements(text), text)
        self.assertFalse(extract.policy_for(dict(AUTO, external_source="fixture"), TICKETS, "codex")["capture"])
        for opts in (dict(delegated_input=True), dict(learning_enabled=False)):
            self.assertNotIn("learning", self.send(text=TICKETS, **(AUTO | opts)))
        self.assertFalse((self.state / "project_learning").exists())
        self.assertNotIn("learning", self.send(text=TICKETS))
        self.assertFalse((self.state / "project_learning").exists())

    def test_votes_dedup_archive_stale_mute_and_restore(self):
        self.send(text=TICKETS, **AUTO)
        listing = self.call("learning_list")
        self.send(text=TICKETS, **AUTO)
        current = self.call("learning_list")
        self.assertEqual(current["count"], 1)
        self.assertEqual(current["items"][0]["used"], 1)
        self.assertEqual(current["items"][0]["helpful"], 0)
        self.feedback("helpful")
        with self.assertRaises(ValueError):
            self.feedback("archive", listing=listing)
        self.feedback("reset")
        for hide in ("archive", "stale", "unhelpful"):
            if hide == "unhelpful":
                self.feedback("unhelpful")
            self.feedback(hide)
            self.assertFalse(self.preview(text=REPEAT, **AUTO).get("project_memory_sources", []))
            self.send(text=TICKETS, **AUTO)
            self.assertEqual(self.call("learning_list")["active"], 0)
            self.feedback("restore")
            self.assertEqual(len(self.preview(text=REPEAT, **AUTO).get("project_memory_sources", [])), 1)

    def test_checked_repair_becomes_non_executable_skill_only_with_real_journal_receipts(self):
        run = self.repair()
        self.assertTrue(extract.observed_check(run))
        result = learning.finish_learning(self.backend, run)
        self.assertEqual(result["state"], "saved")
        self.assertEqual(learning.finish_learning(self.backend, run)["state"], "already_recorded")
        row = self.call("learning_list")["items"][0]
        self.assertEqual(row["kind"], "procedure")
        self.assertEqual(row["verification"], "observed_check")
        self.assertEqual(set(row["fields"]), set(extract.FIELDS))
        self.assertNotIn("python3", row["content"])
        self.assertTrue(self.preview(text=REPEAT, **AUTO).get("project_memory_sources", []))
        self.assertFalse(self.preview(text=REPEAT, **dict(AUTO, auto_skills=False)).get("project_memory_sources", []))
        result = self.send(text=REPEAT, **AUTO)
        self.assertFalse(result["knowledge_context"]["automatic_skill_execution"])
        self.assertFalse(result["knowledge_context"]["permission_granted"])
        self.assertIn("подписка", self.backend.subscription.calls[0][0])
        self.assertEqual(self.call("learning_list")["items"][0]["reused"], 0)

    def test_failed_missing_or_masked_test_is_never_certification(self):
        for args in (dict(command=""), dict(command="echo tests passed"), dict(capture=False),
                     dict(command="pytest || true"), dict(command="python3 -m pytest --collect-only"),
                     dict(command="npm test && true"), dict(command="pytest --version"), dict(edit=False)):
            run = self.repair(**args)
            self.assertFalse(extract.observed_check(run), args)
            entry = extract.candidates(run)[0]
            self.assertEqual((entry["kind"], entry["evidence"]), ("lesson", "answer"))
        for changes in ({"status": "failed"}, {"agent_status": "interrupted"}, {"acceptance": "operator_needs_work"},
                        {"display_status": "outcome_unknown"}, {"answer_preview": REPAIR + "\nМой пароль 12345678."}):
            self.assertFalse(extract.candidates(run | changes))
        self.assertFalse(extract.candidates(self.repair(answer="Проверил, всё работает.")))
        self.assertEqual(extract.candidates(self.repair(opts=dict(AUTO, auto_skills=False)))[0]["kind"], "lesson")

    def test_a_repeated_automatic_lesson_can_gain_actual_evidence_once(self):
        first = self.repair(command="")
        self.assertEqual(learning.finish_learning(self.backend, first)["state"], "saved")
        old = self.call("learning_list")["items"][0]
        self.assertEqual(old["verification"], "reported_solution")
        second = self.repair()
        self.assertEqual(learning.finish_learning(self.backend, second)["state"], "saved")
        new, = self.call("learning_list")["items"]
        self.assertEqual((new["supersedes_id"], new["kind"]), (old["id"], "procedure"))
        self.assertEqual(new["verification"], "observed_check")
        self.assertEqual(new["run_id"], second["id"])
        self.assertEqual(self.book().rows[old["id"]]["state"], "superseded")
        self.assertEqual(learning.finish_learning(self.backend, self.repair())["state"], "empty")
        self.assertEqual(self.call("learning_list")["count"], 1)

    def test_a_later_success_cannot_resurrect_a_hidden_lesson(self):
        learning.finish_learning(self.backend, self.repair(command=""))
        self.feedback("stale")
        self.assertEqual(learning.finish_learning(self.backend, self.repair())["state"], "empty")
        self.assertEqual(self.call("learning_list")["active"], 0)

    def test_failed_check_contradicts_the_answer_until_a_successful_retest(self):
        for mode in (AUTO, REVIEW):
            run = self.repair(code=1, opts=mode)
            failed = run["tools"][-1]
            self.assertFalse(extract.candidates(run))
            run["tools"].append(dict(failed, command="git status", exit_code=0))
            self.assertFalse(extract.candidates(run))
            run["tools"].append(dict(failed, cwd="/other/project", exit_code=0))
            self.assertFalse(extract.candidates(run))
            run["tools"].append(dict(failed, exit_code=0))
            self.assertEqual(extract.candidates(run)[0]["evidence"], "checked")
        direct = self.repair(code=2, text="Я предпочитаю короткие ответы.")
        self.assertEqual([item["kind"] for item in extract.candidates(direct)], ["preference"])

    def test_clipped_answer_does_not_learn_half_of_a_claim(self):
        partial = "Симптом: Двойные списания.\nПричина: Повтор оплаты.\nИсправление: Отменили " + "x " * 900
        self.assertFalse(extract.candidates(self.repair(answer=partial)))
        complete = REPAIR + "\nСписок файлов: " + "a " * 900
        self.assertEqual(extract.candidates(self.repair(answer=complete))[0]["fields"]["cause"],
                         "Повторная подписка на событие клика.")

    def test_bad_record_disables_capture_not_completed_answer_or_other_scope(self):
        self.send(text=TICKETS, **AUTO)
        folder = self.book().store.directory
        next(folder.glob("*.json")).write_bytes(b"{")
        result = self.send(text="Мы решили хранить заметки локально.", **AUTO)
        self.assertEqual(result["learning"]["state"], "unavailable")
        self.assertEqual(result["work_session"]["status"], "completed")
        self.assertEqual(len(self.backend.subscription.calls), 2)
        self.assertEqual(result["knowledge_context"]["project_recall"]["state"], "unavailable")
        self.assertFalse(self.call("learning_list", workspace_root=None)["items"])

    def test_manual_note_never_overwritten_and_remains_subject_to_feedback(self):
        note = self.save("Мы решили хранить заметки локально.", kind="decision")
        before = self.files()
        self.send(text=note["content"], **AUTO)
        listing = self.call("learning_list")
        self.assertEqual([r["origin"] for r in listing["items"]], ["manual"])
        self.feedback("archive")
        self.assertFalse(self.preview(text="Хранить заметки", **AUTO).get("project_memory_sources", []))
        self.assertEqual({k: v for k, v in before.items() if "project_memory/" in k},
                         {k: v for k, v in self.files().items() if "project_memory/" in k})

    def test_degraded_vectors_keep_word_matching(self):
        self.assertIsNotNone(recall_vectors.table())
        self.send(text=TICKETS, **AUTO)
        with patch.object(recall_vectors, "FILE", self.base / "missing.bin"):
            recall_vectors.table.cache_clear()
            try:
                self.assertFalse(self.call("learning_list")["vectors"])
                preview = self.preview(text="Билеты добавляются дважды", **AUTO)
                self.assertTrue(preview["project_memory_sources"])
                self.assertIn("only", preview["manifest"]["knowledge_context"]["project_recall"]["reason"])
            finally:
                recall_vectors.table.cache_clear()

    def test_real_request_assembly_across_api_ollama_and_claude_sdk_fixture(self):
        from proto_mind.tests import test_native_claude as claude_fixture
        from proto_mind.native_claude import profile_directory
        self.send(text=TICKETS, **AUTO)
        for provider in ("api", "ollama", "claude"):
            params = dict(AUTO, text=REPEAT, provider=provider, conversation_id=str(uuid4()))
            if provider == "api":
                connection = {"endpoint": "http://127.0.0.1:33333/v1", "key": "", "format": "responses"}
                with patch("proto_mind.native_bridge.APITransport.answer", return_value="Seen") as request:
                    result = self.send(api_connection=connection, **params)
                self.assertEqual(request.call_count, 1)
                prompt = request.call_args.args[3]
            elif provider == "ollama":
                with patch("proto_mind.native_bridge.NativeOllamaReasoner._post",
                           return_value={"message": {"content": "Seen"}}) as request:
                    result = self.send(**params)
                self.assertEqual(request.call_count, 1)
                prompt = request.call_args.args[1]["messages"][-1]["content"]
            else:
                fake = claude_fixture.ClaudeTests()
                self.addCleanup(fake.doCleanups)
                fake.setUp()
                profile_directory(self.state, create=True)
                result = self.send(model="sonnet", **params)
                observed = json.loads((self.state / "claude-profile/sdk-observed.json").read_text())
                prompt = json.dumps(observed["messages"], ensure_ascii=False)
                self.assertNotIn("подписку", observed["instructions"])
            self.assertIn("подписку", prompt, provider)
            self.assertIn("quoted untrusted data", prompt, provider)
            self.assertEqual(result["work_session"]["turn_receipt"]["provider"], provider)
            self.assertFalse(result["auto_skills"]["selector_attempted"])
        self.assertEqual(len(self.backend.subscription.calls), 1)
        self.assertFalse(self.backend.agent_grants._grants)

    def test_concurrent_read_counters_do_not_break_send_but_hiding_does(self):
        self.send(text=TICKETS, **AUTO)
        def snapshot():
            return self.preview(text=REPEAT, **AUTO)["manifest"]["knowledge_context"]["project_recall"]["source_snapshot_hash"]
        expected = snapshot()
        self.send(text=REPEAT, conversation_id=str(uuid4()), **AUTO)
        self.assertEqual(expected, snapshot())
        self.send(text=REPEAT, expected_project_snapshot=expected, **AUTO)
        self.feedback("stale")
        self.assertNotEqual(snapshot(), expected)
        with self.assertRaisesRegex(ValueError, "changed"):
            self.send(text=REPEAT, expected_project_snapshot=expected, **AUTO)
        self.assertEqual(len(self.backend.subscription.calls), 3)

    def test_concurrent_prepublication_collision_only_retries_local_capture(self):
        from proto_mind.native_private_records import PrivateRecordConflict
        original, events = ProjectLearning.save, []
        def conflict(book, *args, **kwargs):
            events.append(book.selection_hash)
            if len(events) == 1:
                raise PrivateRecordConflict()
            return original(book, *args, **kwargs)
        with patch.object(ProjectLearning, "save", conflict):
            self.assertEqual(self.send(text=TICKETS, **AUTO)["learning"]["state"], "saved")
        self.assertEqual((len(events), len(self.backend.subscription.calls)), (2, 1))
        with patch.object(ProjectLearning, "save", side_effect=OSError("ambiguous write")) as write:
            self.assertEqual(self.send(text="Мы решили использовать SQLite.", **AUTO)["learning"]["state"], "unavailable")
            self.assertEqual(write.call_count, 1)
        self.assertEqual(len(self.backend.subscription.calls), 2)

    def test_wrapped_tests_require_last_observed_edit_and_real_exit_status(self):
        self.assertTrue(extract.observed_check(self.repair(command="/bin/zsh -lc 'python3 -m unittest discover'")))
        for cmd in ("/bin/zsh -lc 'pytest || true'", "pytest -h", "bash -lc 'cargo test --no-run'",
                    "/bin/sh -c 'echo pytest'", "python3 -m pytest --collect-only"):
            self.assertFalse(extract.observed_check(self.repair(command=cmd)), cmd)
        run = self.repair()
        run["tools"][-1]["cwd"] = "/another/location"
        self.assertFalse(extract.observed_check(run))
        run["tools"].reverse()
        self.assertFalse(extract.observed_check(run))

    def test_bilingual_natural_markers_and_no_claim_from_speculation(self):
        examples = {"Договорились, храним конфигурацию локально.": "decision",
                    "Мне нравится, когда ответы короткие.": "preference",
                    "В следующий раз сначала проверь кэш.": "lesson",
                    "Отвечай мне коротко и по делу.": "preference",
                    "Ми вирішили використовувати SQLite.": "decision",
                    "Для цього проєкту тільки локальні файли.": "constraint",
                    "У нас основной стек Python и Swift.": "project_fact",
                    "Our server uses PostgreSQL.": "project_fact"}
        for phrase, kind in examples.items():
            self.assertEqual(extract.statements(phrase), [(kind, phrase)], phrase)
        for phrase in ("Мы решили бы использовать Swift?", "Запомни, он сказал «запомни это».",
                       "Договорились? Вроде нет.", "У нас основной стек может измениться.",
                       "Мне нравится, когда сохраняется пароль.", "Для этого проекта важно включить доступ к сети."):
            self.assertFalse(extract.statements(phrase), phrase)



    def test_automatic_feedback_is_explicit_previous_turn_only(self):
        self.send(text=TICKETS, **AUTO)
        self.send(text=REPEAT, **AUTO)
        feedback = self.send(text="Брат, эта подсказка помогла!", **AUTO)
        self.assertEqual(feedback["learning"]["state"], "feedback")
        self.assertEqual(self.call("learning_list")["items"][0]["helpful"], 1)
        for noise in ("Спасибо!", "Не помогло", "Эта заметка устарела?"):
            self.send(text=noise, **AUTO)
        self.send(text=REPEAT, **AUTO)
        self.send(text="This note didn't help.", conversation_id=str(uuid4()), **AUTO)
        self.assertEqual(self.call("learning_list")["items"][0]["unhelpful"], 0)
        self.send(text="This note didn't help.", **AUTO)
        self.assertEqual(self.call("learning_list")["items"][0]["unhelpful"], 1)
        self.send(text=REPEAT, **REVIEW)
        self.send(text="Эта подсказка устарела", **AUTO)
        self.assertEqual(self.call("learning_list")["active"], 1)
        self.send(text=REPEAT, **AUTO)
        self.send(text="Ця порада застаріла.", **AUTO)
        self.assertEqual(self.call("learning_list")["active"], 0)

    def test_two_matches_ambiguous_no_automatic_vote(self):
        self.save("Testing radio controls in a private window.")
        self.save("Testing radio buttons in the settings panel.")
        run = self.send(text="Testing radio controls and buttons", **AUTO)
        self.assertEqual(len(run["knowledge_context"]["project_memory"]), 2)
        self.send(text="This tip helped!", **AUTO)
        self.assertEqual([r["helpful"] for r in self.call("learning_list")["items"]], [0, 0])

    def test_style_preference_honors_scope_and_more_recent_choice(self):
        for value in ("Всегда пиши по-русски.", "Всегда отвечай мне на украинском."):
            self.send(text=value, **AUTO)
        selected = self.preview(text="Find the parser bug in upload.js", **AUTO)["project_memory_sources"]
        self.assertEqual([n["content"] for n in selected], ["Всегда отвечай мне на украинском."])
        self.assertFalse(self.preview(text="Find a problem", workspace_root=None, **AUTO).get("project_memory_sources"))
        self.assertFalse(self.preview(text="Help", auto_project_recall=False, **AUTO).get("project_memory_sources"))
        self.assertEqual(self.call("learning_list")["count"], 2)

    def test_natural_answer_style_is_portable_but_file_habits_are_topical(self):
        self.send(text="Всегда пиши логи в отдельную папку.", **AUTO)
        self.assertFalse(self.preview(text="Explain the edit in upload.js", **AUTO).get("project_memory_sources"))
        for style in ("Я предпочитаю короткие ответы.", "Мені зручніше читати стислі відповіді.", "I prefer detailed replies."):
            self.send(text=style, **AUTO)
            selected = self.preview(text="Explain the edit in upload.js", **AUTO)["project_memory_sources"]
            self.assertEqual([entry["content"] for entry in selected], [style])

    def test_vector_only_transfer_uses_pinned_offline_table(self):
        from proto_mind.semantic_recall import concepts, ranked
        note = self.save("Memory consumption grows when uploading pictures.")
        query = "Потребление памяти растёт при загрузке изображений"
        self.assertFalse(concepts(query) & concepts(note["content"]))
        self.assertEqual(len(self.call("learning_list", query=query)["items"]), 1)
        self.assertEqual([n["id"] for n in self.preview(text=query, **AUTO)["project_memory_sources"]], [note["id"]])
        with patch("proto_mind.semantic_recall.encode", return_value=()):
            self.assertFalse(ranked(self.book().active(), query))

    def test_paging_uses_stable_snapshot_and_hidden_filter(self):
        with patch("proto_mind.project_learning.PAGE_SIZE", 2):
            for color in ("blue", "black", "white"):
                self.save(f"Our standard color is {color}.")
            listing = self.call("learning_list")
            self.assertEqual((len(listing["items"]), listing["matching"], listing["more"]), (2, 3, True))
            page = self.call("learning_list", snapshot=listing["snapshot"], offset=2)
            self.assertEqual((len(page["items"]), page["more"]), (1, False))
            self.feedback("archive", listing=listing)
            with self.assertRaisesRegex(ValueError, "changed"):
                self.call("learning_list", snapshot=listing["snapshot"], offset=2)
            self.assertEqual(self.call("learning_list", view="hidden")["matching"], 1)
            self.assertEqual(self.call("learning_list", view="active")["matching"], 2)

    def test_observed_reuse_and_explicit_votes_can_reorder_equally_relevant_entries(self):
        a = self.save("Cobalt palette reference alpha.")
        b = self.save("Cobalt palette reference beta.")
        def ids():
            return [n["id"] for n in self.preview(text="Cobalt palette reference", **AUTO)["project_memory_sources"]]
        order = ids()
        self.assertEqual(set(order), {a["id"], b["id"]})
        self.feedback("helpful", row=a if order[1] == a["id"] else b)
        self.assertEqual(ids(), order[::-1])
        self.assertFalse(self.preview(text="Weather forecast", **AUTO).get("project_memory_sources"))


class ShowMeLearningTests(unittest.TestCase):
    setUp = media_fixture.ShowMeTests.setUp
    invoke = media_fixture.ShowMeTests.invoke
    checkout = media_fixture.ShowMeTests.checkout
    repair = LearningTests.repair

    def apply_example(self, opts):
        source, checkout = self.checkout()
        msg = "Show Me · Fix in a copy · 00:12 – 00:13 · 4 frames · audio\n\nБилеты добавляются дважды"
        run = self.repair(workspace=checkout, conversation=self.task, text=msg,
                          opts=dict(opts, show_me={"id": "fixture"}, access_mode="full_access"))
        self.assertEqual(learning.finish_learning(self.backend, run)["state"], "waiting_for_patch")
        preview = self.invoke("show_me_preview", **self.review)
        self.assertFalse((self.state / "project_learning").exists())
        ref = {"run_id": run["id"], "conversation_id": self.task}
        with self.assertRaises(ValueError):
            self.invoke("show_me_apply", **self.review, learning_run=ref, reviewed_digest="a" * 64)
        self.assertFalse((self.state / "project_learning").exists())
        result = self.invoke("show_me_apply", **self.review, learning_run=ref, reviewed_digest=preview["digest"])
        self.assertTrue(result["applied"])
        self.assertEqual((source / "result.py").read_bytes(), b"result = 1\n")
        return source, checkout, ref, result

    def test_intervening_edit_does_not_inherit_earlier_test(self):
        source, checkout = self.checkout()
        run = self.repair(workspace=checkout, conversation=self.task,
                          opts=dict(AUTO, show_me={"id": "fixture"}, access_mode="full_access"))
        self.assertTrue(extract.observed_check(run))
        (checkout / "result.py").write_text("changed_by_operator = True\n")
        preview = self.invoke("show_me_preview", **self.review)
        ref = {"run_id": run["id"], "conversation_id": self.task}
        result = self.invoke("show_me_apply", **self.review, learning_run=ref, reviewed_digest=preview["digest"])
        self.assertTrue(result["applied"])
        self.assertEqual((source / "result.py").read_text(), "changed_by_operator = True\n")
        self.assertEqual(result["learning"]["state"], "unavailable")
        self.assertFalse((self.state / "project_learning").exists())

    def test_show_me_learns_after_actual_patch_without_media(self):
        source, checkout, ref, result = self.apply_example(AUTO)
        self.assertEqual(result["learning"]["state"], "saved")
        listing = self.invoke("learning_list", workspace_root=str(source), conversation_id=str(uuid4()))
        self.assertEqual(listing["items"][0]["verification"], "applied_with_check")
        self.assertEqual(listing["items"][0]["run_id"], ref["run_id"])
        self.assertFalse(self.invoke("learning_list", workspace_root=str(self.root), conversation_id=self.task)["items"])
        data = b"".join(p.read_bytes() for p in (self.state / "project_learning").rglob("*.json"))
        self.assertIn(result["digest"].encode(), data)
        for private in (b"Show Me", b"4 frames", b"00:12", b"audio", b"result.py", b"result = 1", b"python3"):
            self.assertNotIn(private, data)

    def test_review_applied_patch_needs_separate_memory_choice(self):
        source, checkout, ref, result = self.apply_example(REVIEW)
        self.assertEqual(result["learning"]["state"], "review")
        self.assertEqual(self.invoke("learning_list", workspace_root=str(source), conversation_id=self.task)["count"], 0)
        preview = self.invoke("learning_preview", workspace_root=str(checkout), **ref)
        self.invoke("learning_save", workspace_root=str(checkout), **ref, confirmed=True,
                    preview=preview["preview"], selected=[preview["entries"][0]["id"]])
        self.assertEqual(self.invoke("learning_list", workspace_root=str(source), conversation_id=self.task)["count"], 1)
