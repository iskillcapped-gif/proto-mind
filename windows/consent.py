"""The Models and Voice tabs edit the same permission, including while both are open."""

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QCheckBox

from windows.design import warn
from windows.language import t


class CloudSwitch(QCheckBox):
    def __init__(self, host):
        super().__init__(t("Allow cloud processing", "Разрешить облачную обработку"))
        self.host = host
        self.setChecked(bool(host.store.get("consent", False)))
        self.toggled.connect(self.apply)
        host.tasks.cloudChanged.connect(self.sync)
        self.setToolTip(
            t(
                "Turning off also revokes full access and remote grants for cloud chats.",
                "При отключении снимается полный и удалённый доступ к облачным чатам.",
            )
        )

    def sync(self, enabled):
        with QSignalBlocker(self):
            self.setChecked(enabled)

    def apply(self, enabled):
        host = self.host
        if not enabled and (host.tasks.running or host.voice_active()):
            self.sync(True)
            warn(
                self,
                t(
                    "Finish the active tasks and voice call first.",
                    "Сначала завершите активные задачи и голосовой вызов.",
                ),
            )
            return
        host.store.set("consent", enabled)
        if not enabled:
            host.clear_usage()
            for key in list(host.tasks.renewals.pending):
                host.tasks.renewals.cancel(key)
        host.tasks.cloudChanged.emit(enabled)
        host.refresh_visible()
