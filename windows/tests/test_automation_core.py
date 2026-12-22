"""Contract tests also run in the macOS Python suite, with no personal profiles."""
from contextlib import contextmanager
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, MagicMock

from proto_mind.automation_intent import parse
from proto_mind.automation_schedule import Invalid, schedule, next_slot, civil
from proto_mind import automation_jobs as jobs, automation_sources as sources
from proto_mind.automations import transition
from proto_mind.native_bridge import NativeBackend

START = 1797531000


def spec(**overrides):
    return {"title": "Check for updates", "instruction": "Summarize only new entries",
            "schedule": {"kind": "interval", "minutes": 30, "zone": "UTC"}, **overrides}


class CalendarTests(unittest.TestCase):
    def test_compound_durations_and_calendar_days(self):
        for phrase, minutes in (
            ("Напомни через час и 10 минут", 70),
            ("Через 1 час 30 минут напомни о звонке", 90),
            ("Remind me in two hours and five minutes", 125),
            ("Remind me in a day, two hours and 15 minutes", 1575),
            ("Напомни через час с половиной", 90),
        ):
            rule = schedule(parse(phrase + " UTC", START)["schedule"])
            self.assertEqual(next_slot(rule, START), START + minutes * 60, phrase)
        for phrase in ("Проверяй почту каждые полтора часа", "Check every hour and 30 minutes"):
            self.assertEqual(parse(phrase, START)["schedule"]["minutes"], 90)
        rule = parse("Напомни через 2 дня в 9 утра по Киеву", START)["schedule"]
        self.assertEqual((rule["date"],rule["at"],rule["zone"]), ("2026-12-19","09:00","Europe/Kyiv"))
        rule = parse("Remind me in three days at 4 pm UTC", START)["schedule"]
        self.assertEqual((rule["date"],rule["at"]), ("2026-12-20","16:00"))
        for phrase in ("Напомни 2027-02-30 в 9:00", "Remind me tomorrow at 24:50",
                       "Напомни завтра в 13:99", "Покажи что было в понедельник"):
            self.assertEqual(parse(phrase, START), {}, phrase)

    def test_interval_coalesces_without_drift(self):
        rule = schedule(spec()["schedule"])
        self.assertEqual(next_slot(rule, START + 11 * 1800 + 200, previous=START), START + 12 * 1800)
        self.assertEqual(next_slot(rule, START), START + 1800)

    def test_week_and_zone(self):
        rule = schedule({"kind": "weekly", "days": [0, 4], "at": "09:10", "zone": "Europe/Kyiv"})
        then = next_slot(rule, START)
        first = civil(then, "Europe/Kyiv")
        self.assertEqual((first.weekday(), first.hour, first.minute), (4, 9, 10))
        self.assertEqual(civil(next_slot(rule, then), "Europe/Kyiv").weekday(), 0)

    def test_dst_fall_never_repeats_spring_still_runs(self):
        name = "America/New_York"
        for day, at, expected in [("2026-03-08", "02:30", "03:00"), ("2026-11-01", "01:30", "01:30")]:
            rule = schedule({"kind": "daily", "at": at, "zone": name})
            epoch = int(datetime.fromisoformat(day + "T00:00:00+00:00").timestamp())
            before = next_slot(rule, epoch)
            self.assertEqual(civil(before, name).strftime("%F %H:%M".replace("%F", "%Y-%m-%d")), day + " " + expected)
            self.assertNotEqual(civil(next_slot(rule, before), name).date(), civil(before, name).date())

    def test_invalid_rules(self):
        for rule in ({"kind": "interval", "minutes": True}, {"kind": "interval", "minutes": 0},
                     {"kind": "daily", "zone": "../outside", "at": "09:00"},
                     {"kind": "daily", "at": "24:00"}, {"kind": "weekly", "at": "09:00", "days": []}):
            self.assertRaises(Invalid, schedule, rule)

    def test_spoken_schedules(self):
        for phrase, kind, at, days in (
                ("Каждый рабочий день в девять утра показывай новости", "weekly", "09:00", list(range(5))),
                ("Раз в неделю по пятницам в восемь вечера проверяй почту", "weekly", "20:00", [4]),
                ("По выходным в одиннадцать напоминай позвонить", "weekly", "11:00", [5, 6]),
                ("Each weekday at eight pm check the report", "weekly", "20:00", list(range(5))),
                ("Each morning at seven check my mail", "daily", "07:00", None),
                ("Every Tuesday and Thursday at 9:30pm send me a digest", "weekly", "21:30", [1, 3])):
            rule = parse(phrase, START)["schedule"]
            self.assertEqual((rule["kind"], rule["at"], rule.get("days")), (kind, at, days), phrase)
        for phrase in ("Через полтора часа напомни о встрече", "Remind me in an hour and a half"):
            rule = parse(phrase, START)["schedule"]
            self.assertEqual(next_slot(rule, START), START + 90 * 60)
        self.assertEqual(parse("Проверяй почту каждые восемь часов", START)["schedule"]["minutes"], 480)
        for phrase in ("Брат, не проверяй почту каждый день", "Don't check tomorrow",
                       "Покажи изменения по рабочим будням", "Проверь weekdayhelper"):
            self.assertFalse(parse(phrase, START))

    def test_intents(self):
        self.assertEqual(parse("Брат, каждые два часа проверяй новые заказы на Freelancehunt", START)["schedule"]["minutes"], 120)
        self.assertEqual(parse("Брат, по будням в 9:00 проверяй почту", START)["schedule"]["days"], list(range(5)))
        self.assertEqual(parse("Every Friday at 6 pm check GitHub example/test", START)["schedule"]["at"], "18:00")
        self.assertEqual(parse("Завтра в 14:35 напомни мне об отчёте", START)["schedule"]["kind"], "once")
        self.assertTrue(parse("Remind me in ten minutes to read", START)["reminder"])
        self.assertFalse(parse("Как сделать, чтобы ПМ читал письма каждый день?", START))
        self.assertFalse(parse("Как дела?", START))
        self.assertFalse(parse("Check my mail", START))
        for msg in ("Покажи, что мы сделали сегодня", "Проверь в среде разработки", "Check today's traffic",
                    "Напиши, как мне проверить почту", "Проверь сегодня статистику сайта"):
            self.assertFalse(parse(msg, START), msg)
        for msg in ("Каждый понедельник, среду и пятницу в 10:25 проверяй сайты",
                    "Every Monday, Wednesday and Friday at 10:25 check the news"):
            plan = parse(msg, START)["schedule"]
            self.assertEqual((plan["kind"], plan["days"], plan["at"]), ("weekly", [0, 2, 4], "10:25"))
        for msg in ("Брат, через час напомни проверить почту", "Remind me in half an hour to check my email"):
            draft = parse(msg, START)
            self.assertEqual(draft["source"], "none")
            self.assertEqual(draft["schedule"]["kind"], "once")
            self.assertTrue(draft["reminder"])
        draft = parse("Брат, /auto собирай новости каждый день в 9 утра по Киеву", START)
        self.assertEqual(draft["schedule"]["zone"], "Europe/Kyiv")
        self.assertNotIn("/auto", draft["instruction"])


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / "project"
        self.folder.mkdir()
        self.backend = NativeBackend(self.root / "core", self.root / "state")
        self.addCleanup(self.backend.close)
        self.at = START

    def op(self, op, job=None, **kwargs):
        return transition(self.backend, dict(op=op, job=job, **kwargs), clock=lambda: self.at)

    def save(self, **kwargs):
        return self.op("save", spec=spec(**kwargs), consent=True)["job"]

    def execute(self, job, manual=False, **kwargs):
        for cmd in ("begin", "probe", "execute"):
            result = self.op(cmd, job, manual=manual, consent=True, **kwargs)
            job = result["job"]
            if not job["pending"]:
                break
        return job

    def test_no_codex_fallback_or_history_for_scheduled_checks(self):
        from proto_mind.native_codex import CodexSubscription, CodexConnectionError

        client = CodexSubscription(self.root / "codex")
        rpc = MagicMock(closed=False)
        client.rpc = rpc
        client.account_key = "operator"
        client.account = lambda: dict(connected=True)
        client.models = lambda: [dict(id="selected", default=True, default_reasoning_effort="", reasoning_efforts=[])]
        params = dict(conversation="example", logical_workspace=None, automation_owner="operator")
        rpc.request.return_value = dict(thread=dict(id="isolated"), cwd=str(client.workspace), model="fallback",
                                        approvalPolicy="never", instructionSources=[],
                                        sandbox=dict(type="readOnly", networkAccess=False))
        with self.assertRaises(CodexConnectionError):
            client.answer("test", "check only", "selected", lambda _: None, **params, history=[{"role": "user"}])
        rpc.request.assert_not_called()
        with self.assertRaisesRegex(CodexConnectionError, "scheduled model"):
            client.answer("test", "check only", "selected", lambda _: None, **params)
        rpc.request.assert_called_once()
        method, data = rpc.request.call_args.args
        self.assertEqual(method, "thread/start")
        self.assertIs(data["allowProviderModelFallback"], False)
        self.assertTrue(data["ephemeral"])
        self.assertNotIn("dynamicTools", data)
        self.assertEqual(data["sandbox"], "read-only")

    def test_changing_model_resets_dedup_but_retains_history_and_budget(self):
        first = jobs.specification(spec(provider="ollama", model="one"))
        job = jobs.edited(first, self.at, "owner", "")
        job.update(previous="old", fingerprint="old", seen=["A"], outputs=["x"], count=3, runs=[{"text": "old"}])
        saved = jobs.edited(dict(first, title="A new title"), self.at, "owner", "", job)
        self.assertEqual((saved["previous"], saved["seen"]), ("old", ["A"]))
        changed = jobs.edited(dict(first, model="two"), self.at, "owner", "", job)
        self.assertEqual((changed["previous"], changed["seen"], changed["fingerprint"], changed["outputs"]),
                         ("", [], "", []))
        self.assertEqual((changed["count"], changed["runs"]), (3, job["runs"]))

    def test_once_sleep_and_manual(self):
        rule = dict(kind="once", date="2026-12-21", at="09:00", zone="UTC")
        job = self.save(schedule=rule)
        self.assertRaises(Invalid, self.op, "begin", job)
        self.at = job["next"] + 500
        result = self.execute(job)
        self.assertEqual(result["runs"][0]["state"], "success")
        self.assertFalse(result["enabled"])
        self.assertIsNone(result["next"])
        self.assertRaises(Invalid, self.op, "resume", result)
        self.assertRaises(Invalid, self.save, schedule=rule)

    def test_no_catchup(self):
        job = self.save(catch_up=False)
        self.at += 1800*7 + 100
        result = self.execute(job)
        self.assertEqual(result["runs"][0]["state"], "missed")
        self.assertFalse(result["unread"])
        self.assertEqual(result["next"], START + 8*1800)

    def test_pause_control_and_history_bound(self):
        job = self.op("pause", self.save())["job"]
        self.assertRaises(Invalid, self.op, "begin", job)
        for i in range(33):
            job = self.execute(job, manual=True)
        self.assertFalse(job["enabled"])
        self.assertTrue(job["unread"])
        self.assertEqual(len(job["runs"]), jobs.HISTORY)
        self.assertFalse(self.op("ack", job)["job"]["unread"])
        self.assertEqual(self.op("resume", job)["job"]["next"], START + 1800)

    def test_commit_before_model_and_no_duplicate(self):
        job = self.op("begin", self.save(), manual=True)["job"]
        self.assertRaises(Invalid, self.op, "begin", job)
        self.assertRaises(Invalid, self.op, "execute", job)
        self.assertRaises(Invalid, self.op, "save", job, spec=spec())
        self.assertEqual(self.op("recover", job)["job"]["runs"][0]["state"], "stopped")
        working = self.op("probe", job)["job"]
        altered = {**working, "spec": {**working["spec"], "instruction": "changed"}}
        self.assertRaises(Invalid, self.op, "execute", altered)
        lost = self.op("recover", working)["job"]
        self.assertFalse(lost["enabled"])
        self.assertEqual(lost["runs"][0]["state"], "unknown")
        self.op("execute", working)
        self.assertRaises(Invalid, self.op, "execute", working)

    def test_preflight_file_and_unique_verified_report(self):
        file = self.folder / "news.md"
        file.write_text("hello", encoding="utf8")
        job = self.save(source="file", project=str(self.folder), target=file.name, action="report")
        self.at += 1800
        job = self.execute(job)
        report = Path(job["runs"][0]["file"])
        self.assertEqual(report.read_text().strip(), "hello")
        self.at += 1800
        job = self.execute(job)
        self.assertEqual(job["runs"][0]["state"], "same")
        file.write_text("changed", encoding="utf8")
        self.at += 1800
        job = self.execute(job)
        self.assertNotEqual(report, Path(job["runs"][0]["file"]))
        self.assertEqual(report.read_text().strip(), "hello")
        self.assertRaises(Invalid, self.save, source="file", project=str(self.folder), target="../news.md")

    def test_raw_feed_credits_only_complete_history_items_and_verified_reports_keep_full_batch(self):
        items = [f"Headline {i}\n" + "ф" * 1100 + f" end-{i}" for i in range(18)]
        xml = "<rss>" + "".join(
            f"<item><guid>{i}</guid><title>Headline {i}</title><description>{item.splitlines()[1]}</description></item>"
            for i, item in enumerate(items)) + "</rss>"
        with patch.object(sources, "download", return_value=(xml, "application/rss+xml", "")):
            job = self.save(source="web", target="https://example.org")
            job.pop("deferred", None)  # A v1 schedule from an earlier desktop.
            job = self.execute(job, manual=True)
            first = job["runs"][0]
            self.assertTrue(first["more"])
            self.assertEqual(first["text"].split("\n\n"), items[:10])
            self.assertEqual(len(job["seen"]), 10)
            job = self.execute(job, manual=True)
            self.assertEqual(job["runs"][0]["text"].split("\n\n"), items[10:])
            self.assertFalse(job["runs"][0]["more"])
            self.assertEqual(len(set(job["seen"])), 18)
            self.assertEqual(self.execute(job, manual=True)["runs"][0]["state"], "same")

            report = self.save(source="web", target="https://example.org", action="report", project=str(self.folder))
            report = self.execute(report, manual=True)
            self.assertEqual(Path(report["runs"][0]["file"]).read_text().strip().split("\n\n"), items)
            self.assertEqual(len(set(report["seen"])), 18)
            self.assertFalse(report["runs"][0]["more"])

    def test_freelancehunt_revisits_overflow_beyond_a_familiar_first_page(self):
        def row(i):
            return {"type": "project", "id": i,
                    "attributes": {"name": f"Item-{i}", "description": "x" * 1100 + f"-end-{i}"},
                    "links": {"self": {"web": f"https://freelancehunt.com/project/demo/{i}.html"}}}
        rows = [row(i) for i in range(29, -1, -1)]
        calls = []
        def fetch(url):
            second = "?page[number]=2" in url
            calls.append(2 if second else 1)
            return json.dumps({"data": rows[15:] if second else rows[:15],
                               "links": {"next": None if second else True}}), "", ""

        job = self.save(source="freelancehunt")
        job["seen"] = [sources.digest("0")]
        with patch.object(sources, "download", side_effect=fetch):
            delivered = []
            for i in range(5):
                job = self.execute(json.loads(json.dumps(job)), manual=True)
                run = job["runs"][0]
                if run["state"] == "same":
                    break
                self.assertEqual(run["state"], "success")
                for item in run["text"].split("\n\n"):
                    number = int(item.split(" ")[0].split("-")[1])
                    self.assertTrue(item.endswith(f"-end-{number}"))
                    delivered.append(number)
                self.assertEqual(len(job["seen"]), len(delivered) + 1)
                self.assertEqual(run["more"], bool(job["deferred"]))
                if i == 0:
                    self.assertTrue(job["deferred"])
                    self.assertTrue(set(job["deferred"]).isdisjoint(job["seen"]))
                    # A shifted page must not lose the tail or repeat the new first page.
                    rows.insert(0, row(30))
                    changed = self.op("save", job, spec=spec(source="freelancehunt", instruction="Change"))["job"]
                    self.assertEqual(changed["deferred"], [])
            self.assertEqual(job["runs"][0]["state"], "same")
            self.assertEqual(sorted(delivered), list(range(1, 31)))
            self.assertGreaterEqual(calls.count(2), 2)
            self.assertEqual(calls[-1], 1)

    def test_project_replacement(self):
        job = self.save(project=str(self.folder), action="report")
        self.folder.rename(self.root / "away")
        self.folder.mkdir()
        job = self.execute(job, manual=True)
        self.assertEqual(job["runs"][0]["code"], "folder")
        self.assertFalse(job["enabled"])
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_ollama_limit_and_quiet(self):
        job = self.save(provider="ollama", model="sample", limit=1)
        with patch("proto_mind.native_bridge.local_ollama_request", return_value={
                "done": True, "message": {"content": "[[PM_QUIET]]"}}) as send:
            job = self.execute(job, manual=True)
            self.assertFalse(job["unread"])
            self.assertEqual(job["runs"][0]["state"], "quiet")
            job = self.execute(job, manual=True)
            self.assertEqual(job["runs"][0]["state"], "budget")
            self.assertEqual(send.call_count, 1)
            self.at += 86400
            job = self.execute(job)
            self.assertEqual(send.call_count, 2)

    def test_no_unchanged_or_failed_fetch_charges(self):
        job = self.save(provider="ollama", model="sample", source="web", target="https://example.org")
        with patch("proto_mind.automation_sources.download", return_value=("<p>hello</p>", "text/html", "")), \
                patch("proto_mind.automation_models.run", return_value="word") as answer:
            job = self.execute(job, manual=True)
            self.at += 1800
            job = self.execute(job)
            self.assertEqual(job["count"], 1)
            answer.assert_called_once()
        with patch("proto_mind.automation_sources.download", side_effect=TimeoutError()):
            for _ in range(3):
                self.at += 1800
                job = self.execute(job)
            self.assertFalse(job["enabled"])
            self.assertEqual(job["count"], 1)

    def test_provider_uncertain_and_secret_redaction(self):
        job = self.save(provider="ollama", model="sample")
        with patch("proto_mind.automation_models.run", side_effect=TimeoutError("untrusted-error")):
            job = self.execute(job, manual=True)
        self.assertNotIn("untrusted-error", json.dumps(job))
        self.assertFalse(job["enabled"])
        self.assertEqual(job["runs"][0]["state"], "unknown")
        self.assertTrue(job["runs"][0]["charged"])
        self.assertRaises(Invalid, self.op, "begin", job)

    def test_api_no_tools_and_rebinding(self):
        api = dict(key="do-not-store", endpoint="https://example.org", format="responses")
        value = spec(provider="api", model="test", connection="id")
        job = self.op("save", spec=value, api=api, consent=True)["job"]
        self.assertNotIn(api["key"], json.dumps(job))
        self.assertRaises(Invalid, self.op, "save", spec=value, api=api, consent=False)
        with patch("proto_mind.native_api.APITransport.answer", return_value="demo") as answer:
            job = self.execute(job, manual=True, api=api)
            self.assertEqual(job["runs"][0]["text"], "demo")
            self.assertEqual(answer.call_args.args[2], [])
            job = self.execute(job, manual=True, api=dict(api, key="changed"))
            self.assertEqual(job["runs"][0]["code"], "account")
            answer.assert_called_once()

    def test_real_bridge_roundtrip(self):
        job = None
        for cmd in ("save", "begin", "probe", "execute"):
            result = self.backend.dispatch("automation", {"op": cmd, "spec": spec(), "manual": True, "job": job}, None, "id")
            job = json.loads(json.dumps(result))["job"]
        self.assertTrue(job["unread"])
        self.assertEqual(job["runs"][0]["state"], "success")


class SourceTests(unittest.TestCase):
    def test_untrusted_urls(self):
        for link in ("https://u:p@example.org", "https://localhost", "https://evil.local/test",
                     "https://example.com?api_key=p", "http://example.org", "https://example.org:8443"):
            self.assertRaises(Invalid, sources.web_url, link)
        with patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("127.0.0.1", 443))]), patch("socket.socket") as connect:
            self.assertRaises(Invalid, sources.download, "https://example.org")
            connect.assert_not_called()

    def test_feed_and_dedup(self):
        sample = sources._feed("<rss><channel><item><title>First</title><guid>1</guid></item></channel></rss>", "", [])
        self.assertIn("First", sample.text)
        again = sources._feed("<feed><entry><id>1</id><title>First</title></entry></feed>", "", sample.seen)
        self.assertTrue(again.empty)
        self.assertRaises(Invalid, sources._feed, "<!DOCTYPE rss><rss/>", "", [])
        self.assertEqual(sources.VisibleText("").plain("<p>item</p><script>hidden</script>"), "item")

    def test_freelancehunt_public_no_employer(self):
        value = {"data": [{"id": 7, "type": "project", "attributes": {"name": "Demo", "employer": "private"},
                           "links": {"self": {"web": "https://freelancehunt.com/project/demo/7.html"}}}]}
        with patch("proto_mind.automation_sources.download", return_value=(json.dumps(value), "", "")):
            sample = sources.freelancehunt([])
            self.assertNotIn("private", sample.text)
            self.assertTrue(sources.freelancehunt(sample.seen).empty)

    def test_inbox_examine_peek_and_uid(self):
        spec = dict(host="imap.example.org", target="test@example.org")
        box = MagicMock()
        box.login.return_value = box.select.return_value = ("OK", [])
        box.response.return_value = ("UIDVALIDITY", [b"42"])
        box.uid.side_effect = [("OK", [b"77"]), ("OK", [(b"77", b"Subject: test\r\n")]), ("OK", [b"77"])]
        @contextmanager
        def test_box(*args, **kwargs):
            yield box
        with patch("proto_mind.automation_sources._Inbox", test_box):
            sample = sources.mail_sample(spec, [], "secret")
            self.assertIn("Subject: test", sample.text)
            self.assertTrue(sources.mail_sample(spec, sample.seen, "secret").empty)
        box.select.assert_called_with("INBOX", readonly=True)
        self.assertIn("BODY.PEEK", box.uid.call_args_list[1].args[2])
        self.assertNotIn("secret", repr(sample))
