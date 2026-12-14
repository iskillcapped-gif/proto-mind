import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from PySide6.QtWidgets import QApplication

from windows.storage import Model, Profile, Store
from windows.tasks import Tasks
from windows.tests.qt_lifetime import dispose


class RenewalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.profile = Profile(self.root / "profile")
        self.profile.prepare()
        self.store = Store(self.profile)
        self.addCleanup(self.store.close)
        self.store.set("consent", True)
        folder = self.root / "Studio"
        folder.mkdir()
        self.key = self.store.create(self.store.project(folder), Model("claude", "opus", "max"))
        self.tasks = Tasks(self.store)
        self.addCleanup(dispose, self.tasks)
        self.addCleanup(self.tasks.close)
        self.tasks.service = Mock()
        self.tasks.start = Mock()
        self.renewals = self.tasks.renewals
        self.metadata = dict(connected=True, account_ref="b" * 64, windows=[dict(remaining_percent=100)])
        self.turn = self.store.begin(self.store.chat(self.key), "Review")
        self.store.finish(
            self.key,
            self.turn,
            "failed",
            "Limit reached",
            dict(resets_at=time.time() + 200, claude_account="b" * 64),
        )

    def arm(self):
        self.renewals.toggle(self.key, self.turn)
        ticket = self.renewals.pending[self.key]
        ticket.after = 0
        self.renewals.poll()
        self.renewals.poll()
        self.tasks.service.assert_called_once()
        return self.tasks.service.call_args.args[2]

    def test_preserves_draft_sends_once(self):
        self.renewals.poll()
        self.tasks.service.assert_not_called()
        callback = self.arm()
        self.store.update(self.key, draft="Do not send me", attachments=[{"kind": "images", "spec": {}}])
        callback(self.metadata, None)
        callback(self.metadata, None)
        self.tasks.start.assert_called_once()
        call = self.tasks.start.call_args
        self.assertEqual(call.args[0], self.key)
        self.assertEqual(call.kwargs, dict(preserve=True, expected_claude_account="b" * 64))
        self.assertEqual(self.store.chat(self.key).draft, "Do not send me")

    def test_settings_toggled_back_still_cancel(self):
        callback = self.arm()
        self.store.update(self.key, full=True)
        self.store.update(self.key, full=False)
        callback(self.metadata, None)
        self.tasks.start.assert_not_called()
        self.assertFalse(self.renewals.pending)

    def test_cancel_in_flight(self):
        callback = self.arm()
        self.renewals.cancel(self.key)
        callback(self.metadata, None)
        self.tasks.start.assert_not_called()

    def test_different_account(self):
        callback = self.arm()
        callback(dict(self.metadata, account_ref="a" * 64), None)
        self.tasks.start.assert_not_called()
        self.assertFalse(self.renewals.pending)

    def test_new_message_prevents_scheduled_task(self):
        callback = self.arm()
        self.store.begin(self.store.chat(self.key), "Updated request")
        callback(self.metadata, None)
        self.tasks.start.assert_not_called()

    def test_latest_exhausted_limit_wins(self):
        callback = self.arm()
        future = time.time() + 3600
        callback(
            dict(
                self.metadata,
                windows=[
                    dict(resets_at=future + i, remaining_percent=q) for i, q in [(9, 0), (0, 0), (99, 2)]
                ],
            ),
            None,
        )
        self.tasks.start.assert_not_called()
        self.assertEqual(self.renewals.pending[self.key].after, future + 69)

    def test_exit_clears_authority(self):
        callback = self.arm()
        self.tasks.close()
        callback(self.metadata, None)
        self.tasks.start.assert_not_called()
        self.assertFalse(self.renewals.pending)
