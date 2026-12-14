"""Desktop feature integrations."""

from windows.activity import BackgroundWork
from windows.agent import Workspace, inbox, pending_note
from windows.files import Attachments
from windows.github import GitHub
from windows.layouts import Layouts
from windows.media import Media, Review
from windows.releases import Updates
from windows.settings import Settings
from windows.voice import Voices
from windows.workflows import Workflows


class Features(Attachments, Updates, Workflows, Media, Voices, BackgroundWork, Layouts):
    def settings(self, parent, section="general", on_close=None, *, chat_key=None):
        d = Settings(parent, self, section, chat_key=chat_key)
        if on_close:
            d.finished.connect(lambda *_: on_close())
        d.show()
        return d

    def github(self, key, parent):
        GitHub(parent, self, key).show()

    def install_features(self):
        from windows.remote import Companion
        from windows.telegram import Telegram

        self.companion = Companion(self)
        self.telegram = Telegram(self)
        self.web_profiles = {}
        self.router = Workspace(self)
        self.install_media()
        self.install_voice()
        self.install_tray()

    def review_attention(self, key, parent):
        note = pending_note(self.store, key)
        if note and note[0] == "repair":
            if key not in self.tasks.running:
                Review(parent, self, key).show()
            return
        inbox(self, key, parent)

    def can_exit(self):
        return all(
            page.can_close()
            for pane in self.panes
            for page in pane.pages.values()
            if hasattr(page, "can_close")
        )

    def finish_features(self):
        self.companion.stop()
        self.telegram.stop()
        if self.tray:
            self.tray.hide()
        self.tasks.renewals.close()
        self.stop_voice()
        self.router.close()
        self.clear_clipboard_files()

    def workspace_call(self, run, event):
        self.router.receive(run, event)
