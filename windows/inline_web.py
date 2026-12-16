"""Disposable WebEngine surface for a single offline, sandboxed answer."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWebEngineCore import (
    QWebEnginePage,
    QWebEngineProfile,
    QWebEngineSettings,
    QWebEngineUrlRequestInfo,
    QWebEngineUrlRequestInterceptor,
)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QFrame, QVBoxLayout


class LocalResources(QWebEngineUrlRequestInterceptor):
    def interceptRequest(self, info):
        resource = QWebEngineUrlRequestInfo.ResourceType
        kind, url = info.resourceType(), info.requestUrl()
        if kind == resource.ResourceTypeMainFrame and url.scheme() == "data":
            return  # setHtml. Page navigation also requires the one-shot initial load.
        if kind == resource.ResourceTypeSubFrame and url.toString() == "about:srcdoc":
            return
        if kind in (resource.ResourceTypeImage, resource.ResourceTypeFontResource) and url.scheme() == "data":
            return
        info.block(True)


class LocalPage(QWebEnginePage):
    initial = True

    def acceptNavigationRequest(self, url, kind, main):
        if main and self.initial and url.scheme() == "data":
            self.initial = False
            return True
        return not main and url.toString() == "about:srcdoc"

    def createWindow(self, *_):
        return None

    def chooseFiles(self, *_):
        return []

    def javaScriptAlert(self, *_):
        pass

    def javaScriptConfirm(self, *_):
        return False

    def javaScriptPrompt(self, *_):
        return False, ""

    def javaScriptConsoleMessage(self, *_):
        # Do not send output from a generated document to the desktop log.
        pass


class PreviewSurface(QFrame):
    failed = Signal()

    def __init__(self, html, parent):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        # QObject deletes children in order. The view owns the page and must
        # be destroyed before the off-the-record profile it uses.
        self.view = QWebEngineView(self)
        self.profile = QWebEngineProfile(self)
        self.profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.NoCache)
        self.profile.setPersistentPermissionsPolicy(
            QWebEngineProfile.PersistentPermissionsPolicy.AskEveryTime
        )
        self.interceptor = LocalResources(self.profile)
        self.profile.setUrlRequestInterceptor(self.interceptor)
        self.profile.downloadRequested.connect(lambda item: item.cancel())
        self.page = LocalPage(self.profile, self.view)
        self.page.permissionRequested.connect(lambda request: request.deny())
        self.page.registerProtocolHandlerRequested.connect(lambda request: request.reject())
        self.page.fileSystemAccessRequested.connect(lambda request: request.reject())
        self.page.renderProcessTerminated.connect(lambda *_: self.failed.emit())
        self.page.loadFinished.connect(self.loaded)
        settings = self.page.settings()
        for option in (
            "JavascriptCanOpenWindows", "JavascriptCanAccessClipboard", "JavascriptCanPaste",
            "LocalContentCanAccessRemoteUrls", "LocalContentCanAccessFileUrls", "LocalStorageEnabled",
            "HyperlinkAuditingEnabled", "ScreenCaptureEnabled", "PluginsEnabled", "FullScreenSupportEnabled",
            "AllowRunningInsecureContent", "AllowGeolocationOnInsecureOrigins", "DnsPrefetchEnabled",
            "AutoLoadIconsForPage", "AllowWindowActivationFromJavaScript", "FocusOnNavigationEnabled",
            "PdfViewerEnabled", "NavigateOnDropEnabled", "ErrorPageEnabled",
        ):
            settings.setAttribute(getattr(QWebEngineSettings.WebAttribute, option), False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, True)
        settings.setUnknownUrlSchemePolicy(QWebEngineSettings.UnknownUrlSchemePolicy.DisallowUnknownUrlSchemes)
        self.view.setPage(self.page)
        self.view.setContextMenuPolicy(Qt.NoContextMenu)
        self.view.setAcceptDrops(False)
        self.view.setFocusPolicy(Qt.ClickFocus)
        layout.addWidget(self.view)
        self.view.setHtml(html)

    def loaded(self, success):
        if not success:
            self.failed.emit()
