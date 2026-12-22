"""Bilingual, preview-first local data controls. Only the desktop owner applies a plan."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QCheckBox

from windows.design import Background, MINT, SOFT, Sheet, box, button, clear, line, panel, scroll, text, warn
from windows.downloads import file_size
from windows.history_cipher import DB, encrypted
from windows.language import t
from windows.privacy import account_key, preview, sizes


def launch(guest=False, profile=None):
    root = Path(__file__).resolve().parents[1]
    bundled = root / "Proto-Mind.exe"
    args = [str(bundled)] if bundled.is_file() and Path(sys.executable).parent == root / "runtime" else [
        sys.executable, "-B", "-m", "windows"
    ]
    if guest:
        args.append("--guest")
    elif profile:
        args.extend(["--profile", str(profile)])
    return subprocess.Popen(args, cwd=root)


def guest(owner):
    try:
        launch(guest=True)
    except OSError as exc:
        warn(owner, exc)


class Review(Sheet):
    def __init__(self, parent, host, kind, provider="", account=""):
        titles = {
            "logs": t("Clear completed task logs", "Очистка журналов завершённых задач"),
            "backups": t("Clear private backups", "Очистка локальных резервных копий"),
            "reset": t("Reset Proto-Mind on this PC", "Сброс ПМ на этом ПК"),
            "profile": t("Remove a local profile", "Удаление локального профиля"),
            "copies": t("Clear attachment copies", "Очистка копий вложений"),
            "web": t("Clear browser data", "Очистка данных браузера"),
            "encrypt": t("Encrypt chat history", "Шифрование истории чатов"),
            "decrypt": t("Turn off encryption", "Отключение шифрования"),
        }
        super().__init__(parent, titles[kind], 590, 520)
        self.host = host
        self.plan = p = preview(host.store, kind, provider, account)
        self.confirm = self.chats = None
        count = t(f"Chats · {p.listed}   Messages · {p.messages}", f"Чатов — {p.listed} · Сообщений — {p.messages}")
        if kind == "profile":
            self.body.addWidget(text(p.name or ("Claude" if provider == "claude" else t("Main ChatGPT", "Основной ChatGPT")), 16, MINT, True, True))
            self.note(count)
            self.note(t("Removes local sign-in, profile files, session logs and provider backups for this account. Main provider slots remain available. Remote accounts and access on other devices are unchanged.",
                        "Будут удалены местный вход, файлы профиля, его журналы и копии провайдера. Основной слот останется доступным для входа. Аккаунт у провайдера и другие устройства не изменятся."))
            self.chats = QCheckBox(t("Also delete the chats assigned to this profile", "Удалить также привязанные к профилю чаты"))
            self.chats.setEnabled(bool(p.listed))
            self.body.addWidget(self.chats)
            self.impact = text("", 13, MINT, wrap=True)
            self.body.addWidget(self.impact)
            self.chats.toggled.connect(self.describe)
            self.describe()
            self.note(t("Other profiles and saved files stay. Shared memory, backups and exports may still include earlier data.",
                        "Другие профили и сохранённые файлы останутся. В общей памяти, копиях и экспортах могут сохраниться старые данные."))
        elif kind == "reset":
            self.note(count)
            amount = file_size(p.studio_bytes)
            self.note(t(f"Studio · {amount}. Local copies, results, jobs and settings will be deleted. Export work you want to keep outside PM.",
                        f"Студия · {amount}. Удалятся локальные копии, результаты, задания и настройки. Сохраните нужные работы вне ПМ."))
            self.note(t("Deletes all local PM sign-ins, keys, chats, drafts, memory, copies of attachments, activity, browser data, recordings inside PM, speech packs and settings. Cannot be undone.",
                        "Удалятся все местные входы ПМ, ключи, чаты, черновики, память, копии вложений, журналы, данные браузера, записи внутри ПМ, речевые пакеты и настройки. Это необратимо."))
            self.note(str(host.store.profile.root))
            self.note(t("Project folders, files saved outside PM, exports and accounts at providers remain. Export important chats first.",
                        "Папки проектов, файлы вне ПМ, экспорты и облачные аккаунты останутся. Сначала экспортируйте важные чаты."))
            self.confirm = self.field(t("Type RESET to confirm", "Введите RESET для подтверждения"))
        elif kind == "web":
            self.note(t("Clears local cookies, sessions, cache and recent addresses for the browser and all messengers. Sign in again on your next visit. Bookmarks and downloaded files remain.",
                        "Удалятся файлы cookie, входы в браузер и мессенджеры, кеш и недавние адреса. Потребуется войти заново. Закладки и скачанные файлы останутся."))
        elif kind == "copies":
            n, size = copies(host.store)
            self.note(t(f"{n} saved copies · {file_size(size)}", f"Копий — {n} · {file_size(size)}"))
            self.note(t("Removes retained attachments from the chat database. Original files, chat messages and file references remain.",
                        "Из базы чатов удалятся сохранённые копии вложений. Оригиналы, сообщения и ссылки на файлы сохранятся."))
        elif kind == "logs":
            n = len(p.records)
            self.note(t(f"Removes {n} completed task log files. Messages, receipts in chat, interrupted tasks and provider logs remain.",
                        f"Удалятся журналы завершённых задач — {n}. Сообщения, записи в чате, незаконченные задачи и журналы провайдеров останутся."))
        elif kind == "backups":
            self.note(t("Removes all PM private recovery archives. The current workspace, exported files and provider backups stay.",
                        "Удалятся все локальные резервные копии ПМ. Текущие чаты, экспорт и резервные копии провайдеров останутся."))
        elif kind == "encrypt":
            self.note(t("SQLCipher encrypts the workspace database including chats, drafts and retained attachments. Windows DPAPI protects the key for this Windows user. Keep a separate export for recovery if the key is lost.",
                        "SQLCipher зашифрует базу чатов с черновиками и сохранёнными вложениями. Ключ защитит Windows DPAPI для текущего пользователя. На случай потери ключа заранее сделайте отдельный экспорт."))
            self.note(t("Project files, exports, memory, browser data and provider logs are separate. This does not lock an open Windows session.",
                        "Файлы проектов, экспорты, память, данные браузера и журналы провайдеров хранятся отдельно. Открытый сеанс Windows не блокируется."))
        else:
            self.note(t("Chats, drafts and retained attachments will be stored in a readable SQLite database. The encrypted file is replaced after verification.",
                        "Чаты, черновики и копии вложений будут храниться в обычной базе SQLite. Зашифрованный файл заменится после проверки."))
        self.body.addStretch()
        self.note(t("All PM windows in this profile will close and reopen.", "Все окна ПМ этого профиля закроются и откроются заново."))
        self.buttons(t("Reset and restart", "Сбросить и перезапустить") if kind == "reset"
                     else t("Apply and restart", "Применить и перезапустить"), self.proceed)
        if self.confirm is not None:
            self.acceptButton.setEnabled(False)
            self.confirm.textChanged.connect(lambda s: self.acceptButton.setEnabled(s == "RESET"))

    def note(self, value):
        self.body.addWidget(text(value, 13, SOFT, wrap=True))

    def describe(self):
        self.impact.setText(
            t("Entire conversations, including messages from other models in those chats, will be deleted.",
              "Удалятся чаты целиком, включая ответы других моделей внутри них.")
            if self.chats.isChecked() else
            t("Chats stay offline with their drafts. Full access, sharing and queued tasks are cleared. Choose a model to resume.",
              "Чаты и черновики останутся в офлайн-режиме. Полный доступ, общий доступ и очередь сбросятся. Для продолжения выберите модель.")
        )

    def proceed(self):
        from dataclasses import replace
        from windows.providers import Connections

        host = self.host
        if self.confirm is not None and self.confirm.text() != "RESET":
            return
        if (host.closing or host.tasks.busy or getattr(getattr(host, "automations", None), "active", "") or host.downloads.running or host.voice_active()
                or any(c.process and c.process.poll() is None for c in host.findChildren(Connections))):
            warn(self, t("Finish tasks, sign-in, voice and downloads first.", "Завершите задачи, вход, разговор и загрузки."))
            return
        plan = replace(self.plan, delete_chats=bool(self.chats and self.chats.isChecked()))
        if preview(host.store, plan.kind, plan.provider, plan.account, plan.delete_chats) != plan:
            warn(self, t("Data changed. Review again.", "Данные изменились. Откройте проверку ещё раз."))
            return
        self.accept()
        def close():
            if host.closing:
                return
            host.maintenance = plan
            if not host.close():
                host.maintenance = None
        QTimer.singleShot(0, host, close)


def copies(store):
    return tuple(store.db.execute("SELECT count(*),coalesce(sum(length(content)),0) FROM file_copies").fetchone())


class DataCenter(Sheet):
    def __init__(self, parent, host):
        super().__init__(parent, t("Data center", "Управление данными"), 606, 670)
        self.host = host
        self.summary = text(t("Measuring local storage…", "Считаю объём данных…"), 14, MINT, True, True)
        self.body.addWidget(self.summary)
        content, self.items = panel(margin=(0, 2, 10, 2), gap=7)
        self.body.addWidget(scroll(content), 1)
        profile = host.store.profile
        Background(self, lambda: sizes(profile), self.display)

    def display(self, info, error):
        if error:
            self.summary.setText(error)
            return
        store = self.host.store
        clear(self.items)
        protected = encrypted(store.profile.root / DB)
        security = (t("Encrypted history", "История зашифрована") if protected else
                    t("Unencrypted history", "История без шифрования"))
        self.summary.setText(file_size(info["total"]) + "  ·  " + security)
        self.summary.setToolTip(str(store.profile.root))
        for title, n in (
            (t("Workspace database", "База данных ПМ"), info["database"]),
            (t("   Including attachment copies", "   Из них копий вложений"), copies(store)[1]),
            (t("Browser and messengers", "Браузер и мессенджеры"), info["web"]),
            (t("Task logs", "Журналы задач"), info["logs"]),
            (t("Provider data, session files and keys", "Профили, сеансы и ключи"), info["accounts"]),
            (t("Private backups", "Локальные резервные копии"), info["backups"]),
            (t("Studio", "Студия"), info["studio"]),
            (t("Core memory", "Базовая память"), info["memory"]),
            (t("Recordings and speech packs", "Записи и речевые пакеты"), info["recordings"] + info["speech"]),
        ):
            row = box(row=True)
            row.addWidget(text(title, 13, SOFT))
            row.addStretch()
            row.addWidget(text(file_size(n), 13))
            self.items.addLayout(row)
        self.items.addWidget(line())
        self.link("shield", t("Turn off history encryption…", "Отключить шифрование истории…") if protected
                  else t("Encrypt chat history…", "Зашифровать историю чатов…"),
                  lambda: Review(self, self.host, "decrypt" if protected else "encrypt").show())
        self.link("paperclip", t("Clear retained attachments…", "Очистить копии вложений…"),
                  lambda: Review(self, self.host, "copies").show())
        self.link("browser", t("Clear browser and messenger data…", "Очистить браузер и мессенджеры…"),
                  lambda: Review(self, self.host, "web").show())
        if info["logs"]:
            self.link("trash", t("Clear completed task logs…", "Очистить журналы завершённых задач…"),
                      lambda: Review(self, self.host, "logs").show())
        if info["backups"]:
            self.link("trash", t("Clear private backups…", "Очистить локальные резервные копии…"),
                      lambda: Review(self, self.host, "backups").show())
        self.items.addWidget(line())
        self.items.addWidget(text(t("Local profiles · review before removal", "Локальные профили · проверка перед удалением"), 14, bold=True))
        from windows.providers import account_labels
        options = [("codex", "", t("ChatGPT · Main", "ChatGPT · Основной")), ("claude", "", "Claude")]
        labels = account_labels(store)
        hidden = store.get("hidden_accounts", [])
        for uid in [*info["disk_accounts"], *(k for k in hidden if account_key(k))]:
            labels.setdefault(uid, t("ChatGPT · Unlisted · ", "ChatGPT · Вне списка · ") + uid[:8])
        for uid, label in labels.items():
            if uid in hidden:
                label += t(" · Hidden", " · Скрыт")
            options.append(("codex", uid, label))
        for provider, uid, name in options:
            self.link("trash", name + "…", lambda p=provider, k=uid: Review(self, self.host, "profile", p, k).show())
        self.items.addWidget(line())
        self.link("trash", t("Reset Proto-Mind on this PC…", "Сбросить ПМ на этом ПК…"),
                  lambda: Review(self, self.host, "reset").show())

    def link(self, icon, title, callback):
        self.items.addWidget(button(icon, title, callback, label="  " + title, style="nav", color=MINT, size=36))
