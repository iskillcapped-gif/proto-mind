"""Chromium powered browser panels. Suggestions stay on this PC."""

from __future__ import annotations

from functools import lru_cache
from urllib.parse import quote_plus, urlsplit, urlunsplit
from uuid import uuid4

from PySide6.QtCore import (
    QStringListModel,
    Qt,
    QTimer,
    QUrl,
)
from PySide6.QtGui import QColor, QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWebEngineCore import (
    QWebEnginePage,
    QWebEngineProfile,
    QWebEngineSettings,
)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QCompleter,
    QLineEdit,
    QMenu,
    QProgressBar,
    QWidget,
)
from shiboken6 import isValid

from windows.design import (
    GHOST,
    GOLD,
    MINT,
    SOFT,
    TEXT,
    action,
    ask,
    box,
    button,
    icon,
    panel,
    pop,
    text,
)
from windows.language import t

SITES = {
    "Telegram": "https://web.telegram.org/",
    "WhatsApp": "https://web.whatsapp.com/",
    "Discord": "https://discord.com/app",
    "Slack": "https://app.slack.com/",
}


def url_for(raw, *, literal=False):
    raw = raw.strip()
    if not raw or len(raw) > 4096 or any(ord(c) < 32 for c in raw):
        raise ValueError(t("Enter a valid web address.", "Введите корректный адрес."))
    if not literal and not raw.lower().startswith(("https://", "http://")):
        first = raw.split("/")[0]
        local = first.split(":")[0] in ("localhost", "127.0.0.1", "[::1]") or first.startswith("[::1]")
        if "://" in raw or ":" in first and not local and not first.rsplit(":", 1)[-1].isdigit():
            raise ValueError(
                t("Only HTTP and HTTPS pages are supported.", "Поддерживаются только HTTP и HTTPS.")
            )
        if not local and ("." not in first or " " in raw):
            return "https://www.google.com/search?q=" + quote_plus(raw)
        raw = ("http://" if local else "https://") + raw
    u = QUrl(raw, QUrl.StrictMode)
    if not u.isValid() or u.scheme() not in ("https", "http") or not u.host() or u.userInfo() or "\\" in raw:
        raise ValueError(
            t("Use an HTTP(S) URL without credentials.", "Используйте HTTP(S) без логина и пароля в адресе.")
        )
    return u.toString()


@lru_cache(maxsize=2)
def page_reader(*, selection):
    from windows.bridge import ROOT
    reader = (ROOT / "proto_mind" / "browser_reference.js").read_text("utf-8")
    return "(\n" + reader + "\n)" + ("(12000,true)" if selection else "(35000,false)")


def public_address(url):
    u = urlsplit(url)
    return (
        urlunsplit((u.scheme, u.netloc, u.path, "", ""))
        if u.scheme in {"http", "https"} and u.hostname and not u.username and not u.password
        else ""
    )


def public_title(page):
    # Chromium uses the address without its scheme for an untitled document,
    # and the window caption can already be truncated.
    title = page.windowTitle()
    parts = urlsplit(page.last_url)
    if (parts.query or parts.fragment) and parts.hostname and parts.hostname.casefold() in title.casefold():
        return public_address(page.last_url)[:200]
    return title[:200]


class BrowserSession:
    def __init__(self, host, name, persistent=True):
        self.host = host
        folder = host.store.profile.root / "web" / name
        if persistent:
            folder.mkdir(parents=True, exist_ok=True)
            self.profile = QWebEngineProfile("proto-" + name, host)
            self.profile.setPersistentStoragePath(str(folder / "storage"))
            self.profile.setCachePath(str(folder / "cache"))
            self.profile.setHttpCacheMaximumSize(128 * 1024 * 1024)
        else:
            self.profile = QWebEngineProfile(host)
        self.profile.setPersistentPermissionsPolicy(
            QWebEngineProfile.PersistentPermissionsPolicy.AskEveryTime
        )
        self.profile.downloadRequested.connect(self.download)
        self.private = not persistent

    def download(self, item):
        self.host.downloads.receive(item, private=self.private)


class GuardedPage(QWebEnginePage):
    def acceptNavigationRequest(self, url, kind, mainFrame):
        return (
            url.scheme() in ("http", "https")
            or url.toString() == "about:blank"
            or not mainFrame
            and url.scheme() in ("data", "blob", "about")
        )


class Messengers(QWidget):
    def __init__(self, pane):
        super().__init__()
        self.setWindowTitle(t("Messengers", "Мессенджеры"))
        l = box(self, margin=12, gap=7)
        l.addStretch()
        for service, url in SITES.items():
            b = button(
                "telegram" if service == "Telegram" else "chats",
                service,
                lambda url=url, service=service: pane.new_page("browser", url=url, service=service),
                label="   " + service,
                style="nav",
                size=39,
                color=MINT,
            )
            l.addWidget(b)
        l.addWidget(
            text(
                t("Web versions · separate profiles", "Веб-версии · отдельные профили"), 12, GHOST, wrap=True
            )
        )
        l.addStretch()


class Browser(QWidget):
    def __init__(self, pane, url="", service="", owner="", private=False, key=None):
        super().__init__()
        self.pane, self.host = pane, pane.host
        self.uid = str(uuid4())
        self.owner = owner
        self.key = key or pane.chat.key
        self.project = self.host.store.chat(self.key).project
        self.scope = self.project or "personal"
        self.share = ""
        self.private = private or bool(owner)
        self.service = service
        self.snapshot = ""
        self.last_url = ""
        self.revision = 0
        self.loading = False
        self.allow_agent = False
        name = ("isolated-" + self.uid) if self.private else service if service in SITES else "web"
        if name not in self.host.web_profiles:
            self.host.web_profiles[name] = BrowserSession(self.host, name, not self.private)
        self.session = self.host.web_profiles[name]
        self.setWindowTitle(service or t("Browser", "Браузер"))
        self.setMinimumSize(224, 100)
        l = box(self, gap=2, margin=(1, 0, 1, 1))
        self.buttons, bar = panel(row=True, gap=1, margin=(4, 0, 4, 4))
        l.addWidget(self.buttons)
        self.back = button("prev", t("Back", "Назад"), lambda: self.view.back(), size=26, pixels=14)
        self.forward = button("next", t("Forward", "Вперёд"), lambda: self.view.forward(), size=26, pixels=14)
        self.reload = button(
            "refresh",
            t("Reload or stop", "Обновить или остановить"),
            lambda: self.view.stop() if self.loading else self.view.reload(),
            size=26,
            pixels=15,
        )
        for ctrl in (self.back, self.forward, self.reload):
            bar.addWidget(ctrl)
        self.address = QLineEdit()
        self.address.setObjectName("filter")
        self.address.setPlaceholderText(t("Search or enter address", "Поиск или адрес"))
        self.address.setAccessibleName(t("Address", "Адрес"))
        self.address.setMinimumWidth(55)
        self.address.returnPressed.connect(self.navigate)
        self.address.setClearButtonEnabled(True)
        bar.addWidget(self.address, 1)
        self.star = button(
            "star", t("Save bookmark", "Сохранить закладку"), self.bookmark, size=24, pixels=15
        )
        self.star.hide()
        bar.addWidget(self.star)
        self.download_button = button("download", t("Downloads", "Загрузки"),
                                      lambda: self.host.downloads.show(self, self.key), size=25)
        bar.addWidget(self.download_button)
        self.host.downloads.changed.connect(self.show_download_activity)
        self.show_download_activity()
        self.more = button("more", t("Browser options", "Меню браузера"), self.menu, size=25)
        bar.addWidget(self.more)
        self.indicator = button(
            "shield",
            t("Stop sharing with this task", "Отключить доступ задачи"),
            self.revoke,
            size=25,
            color=GOLD,
        )
        bar.addWidget(self.indicator)
        self.shared_state()
        self.host.tasks.completed.connect(self.ended)
        self.suggestions = QStringListModel()
        self.completer = QCompleter(self.suggestions, self)
        self.completer.setCaseSensitivity(Qt.CaseInsensitive)
        self.completer.setFilterMode(Qt.MatchContains)
        self.completer.setMaxVisibleItems(6)
        self.address.setCompleter(self.completer)
        self.fill_suggestions()
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setStyleSheet("QProgressBar {min-height:2px;max-height:2px;}")
        self.progress.hide()
        l.addWidget(self.progress)
        self.view = QWebEngineView()
        self.engine = GuardedPage(self.session.profile, self.view)
        self.engine.setBackgroundColor(QColor("#14171b"))
        self.view.setPage(self.engine)
        settings = self.engine.settings()
        for atr in (
            "LocalContentCanAccessFileUrls",
            "LocalContentCanAccessRemoteUrls",
            "JavascriptCanAccessClipboard",
            "JavascriptCanPaste",
            "ScreenCaptureEnabled",
            "AllowRunningInsecureContent",
        ):
            settings.setAttribute(getattr(QWebEngineSettings.WebAttribute, atr), False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.FullScreenSupportEnabled, True)
        self.engine.fullScreenRequested.connect(self.fullscreen)
        self.engine.newWindowRequested.connect(self.new_tab)
        self.engine.permissionRequested.connect(self.permission)
        self.engine.certificateError.connect(lambda err: err.rejectCertificate())
        self.engine.loadProgress.connect(self.progress.setValue)
        self.engine.loadStarted.connect(self.starting)
        self.engine.loadFinished.connect(self.finished)
        self.engine.titleChanged.connect(
            lambda title: self.setWindowTitle(title[:140] or service or t("Browser", "Браузер"))
        )
        self.engine.urlChanged.connect(self.location)
        self.engine.renderProcessTerminated.connect(
            lambda *_: self.host.toast(
                t(
                    "Web page closed unexpectedly. Reload to continue.",
                    "Процесс страницы остановился. Обновите её вручную.",
                ),
                self,
            )
        )
        self.message = text("", 13, SOFT, False, True)
        self.message.setAlignment(Qt.AlignCenter)
        l.addWidget(self.message)
        self.message.hide()
        self.home, body = panel(gap=11, margin=18)
        l.addWidget(self.home, 1)
        body.addStretch()
        title = text(t("Browse the web", "Браузер"), 20, TEXT, True)
        title.setAlignment(Qt.AlignCenter)
        body.addWidget(title)
        for site, to in [
            ("OpenAI", "https://openai.com/"),
            ("GitHub", "https://github.com/"),
            ("VIRENCORE", "https://virencore.com/"),
        ]:
            body.addWidget(
                button("browser", site, lambda to=to: self.go(to), label="  " + site, style="nav", color=MINT)
            )
        body.addStretch()
        l.addWidget(self.view, 1)
        self.view.hide()
        self.shortcut = QShortcut(QKeySequence("Ctrl+L"), self)
        self.shortcut.setContext(Qt.WidgetWithChildrenShortcut)
        self.shortcut.activated.connect(self.focus_address)
        if url:
            self.go(url)
        else:
            QTimer.singleShot(20, self, self.focus_address)

    def set_header(self, visible):
        self.buttons.setVisible(visible or self.address.hasFocus() or self.completer.popup().isVisible())

    def focus_address(self):
        self.buttons.show()
        self.address.setFocus()
        self.address.selectAll()

    def fullscreen(self, request):
        if self.pane.index and request.toggleOn() != self.pane.full:
            self.host.expand(self.pane)
        request.accept()

    def fill_suggestions(self):
        bookmarks = self.bookmarks()
        urls = (
            []
            if self.private or self.service or not self.host.store.get("history_suggestions", True)
            else self.host.store.get("addresses." + self.scope, [])
        )
        self.suggestions.setStringList(list(dict.fromkeys(bookmarks + urls)))

        url = public_address(self.last_url)
        self.star.setVisible(bool(url) and not self.service and not self.private)
        self.star.setIcon(icon("star", GOLD if url in bookmarks else SOFT, 15))
        self.star.setToolTip(
            t("Remove bookmark", "Убрать закладку")
            if url in bookmarks
            else t("Bookmark for this project", "В закладки проекта")
        )
        self.star.setAccessibleName(self.star.toolTip())

    def bookmarks(self):
        if self.private or self.service:
            return []
        return self.host.store.get("bookmarks." + self.scope, [])

    def bookmark(self):
        if self.private or self.service:
            return
        url = public_address(self.last_url)
        if not url:
            return
        urls = self.bookmarks()
        self.host.store.set(
            "bookmarks." + self.scope, [v for v in urls if v != url] if url in urls else [url] + urls
        )
        for pane in self.host.panes:
            for page in pane.pages.values():
                if isinstance(page, Browser) and page.scope == self.scope:
                    page.fill_suggestions()

    def new_tab(self, req):
        if not req.isUserInitiated():
            return
        if req.requestedUrl().scheme() not in ("http", "https", "about", ""):
            return
        page = self.pane.new_page(
            "browser", key=self.key, service=self.service, private=self.private, owner=self.owner
        )
        if page:
            page.view.show()
            page.home.hide()
            req.openIn(page.engine)

    def permission(self, request):
        if self.private or not self.isVisible():
            request.deny()
            return
        name = request.permissionType().name
        if name in ("DesktopVideoCapture", "DesktopAudioVideoCapture", "ClipboardReadWrite", "Unsupported"):
            request.deny()
            return
        if ask(
            self, t("Allow this website?", "Дать доступ сайту?"), request.origin().toString() + "\n" + name
        ):
            request.grant()
        else:
            request.deny()

    def navigate(self):
        try:
            self.go(url_for(self.address.text()))
            self.view.setFocus()
        except ValueError as exc:
            self.host.toast(str(exc), self)

    def go(self, url):
        target = url_for(url, literal=True)
        self.home.hide()
        self.view.show()
        self.view.setUrl(QUrl(target))

    def starting(self):
        self.revision += 1
        self.loading = True
        self.snapshot = ""
        self.progress.show()
        self.message.hide()
        self.reload.setIcon(icon("close"))

    def finished(self, ok):
        self.loading = False
        self.progress.hide()
        self.reload.setIcon(icon("refresh"))
        if not ok:
            self.message.setText(t("Couldn’t load this page.", "Не удалось загрузить страницу."))
            self.message.show()
        site = public_address(self.last_url)
        if (
            ok
            and not self.service
            and not self.private
            and site
            and self.host.store.get("history_suggestions", True)
        ):
            # No search terms, fragments, login callbacks or path tokens in suggestions.
            parsed = urlsplit(site)
            site = parsed.scheme + "://" + parsed.netloc + "/"
            if site not in self.host.store.get("addresses." + self.scope, [])[:1]:
                self.host.store.set(
                    "addresses." + self.scope,
                    list(dict.fromkeys([site] + self.host.store.get("addresses." + self.scope, [])))[:150],
                )
            self.fill_suggestions()

    def location(self, u):
        self.snapshot = ""
        self.last_url = u.toString()
        self.fill_suggestions()
        self.address.setText(self.last_url)
        self.address.setCursorPosition(0)
        self.back.setEnabled(self.view.history().canGoBack())
        self.forward.setEnabled(self.view.history().canGoForward())

    def show_download_activity(self):
        count = len(self.host.downloads.running)
        self.download_button.setIcon(icon("download", MINT if count else SOFT))
        self.download_button.setToolTip(t("Downloads", "Загрузки") + (f" · {count}" if count else ""))

    def menu(self):
        m = QMenu(self)
        url = public_address(self.last_url)
        urls = self.bookmarks()
        if url:
            if not (self.private or self.service):
                action(
                    m,
                    "book",
                    t("Remove bookmark", "Убрать закладку") if url in urls else t("Bookmark", "В закладки"),
                    self.bookmark,
                )
            action(
                m,
                "detach",
                t("Open in default browser", "Открыть во внешнем браузере"),
                lambda: QDesktopServices.openUrl(QUrl(self.last_url)),
            )
            action(
                m,
                "copy",
                t("Copy URL", "Копировать адрес"),
                lambda: QApplication.clipboard().setText(self.last_url),
            )
        action(
            m,
            "plus",
            t("New tab", "Новая вкладка"),
            lambda: self.pane.new_page("browser", key=self.key, private=self.private),
        )
        action(
            m,
            "shield",
            t("Private tab", "Приватная вкладка"),
            lambda: self.pane.new_page("browser", key=self.key, private=True),
        )
        if self.share or self.owner:
            action(
                m,
                "close",
                t("Stop sharing with assistant", "Отключить доступ помощника"),
                self.revoke,
                color=GOLD,
            )
        else:
            runs = [
                r
                for r in self.host.tasks.running.values()
                if not r.stopping
                and (
                    r.chat.full
                    or r.chat.model.provider == "api"
                    and self.host.store.get("api_connections", {})
                    .get(r.chat.model.connection, {})
                    .get("tools")
                )
            ]
            if runs:
                sub = m.addMenu(t("Share tab with task", "Дать задаче доступ к вкладке"))
                for run in runs:
                    action(
                        sub,
                        "link",
                        self.host.store.chat(run.chat.id).title[:80],
                        lambda run=run: self.share_with(run),
                    )
        if urls:
            m.addSeparator()
            for item in urls[:16]:
                action(m, "book", item[:45], lambda row=item: self.go(row))
        pop(self.more, m, False, True)

    def shared_state(self):
        self.indicator.setVisible(bool(self.owner or self.share))

    def share_with(self, run):
        if ask(
            self,
            t("Share this tab for the current task?", "Дать доступ к вкладке на время задачи?"),
            self.host.store.chat(run.chat.id).title
            + "\n\n"
            + t(
                "The assistant can see pages, screenshots and signed-in content in this tab. Confirm interactions separately.",
                "Модель сможет читать страницы и снимки этой вкладки, включая личные данные. Действия потребуют отдельного подтверждения.",
            ),
        ):
            if self.host.tasks.running.get(run.chat.id) is run and not run.stopping:
                self.share = run.turn
                self.shared_state()

    def ended(self, key, turn, status):
        if self.owner == turn or self.share == turn:
            self.revoke()

    def revoke(self):
        for run in list(self.host.tasks.running.values()):
            if run.preview and run.preview.source == self.uid:
                self.host.tasks.show_preview(run, None)
        self.share = self.owner = self.snapshot = ""
        self.shared_state()

    def shutdown(self):
        self.revoke()
        self.view.stop()
        self.engine.deleteLater()
        if self.private:
            session = self.host.web_profiles.pop("isolated-" + self.uid, None)
            if session:
                self.engine.destroyed.connect(
                    lambda *_: session.profile.deleteLater() if isValid(session.profile) else None
                )
