"""Lazy imports keep Chromium, PDF and terminal runtimes off the chat startup path."""

from windows.language import t


def create_page(pane, kind, *, key=None, **kw):
    key = key or pane.chat.key
    if kind == "files":
        from windows.files import FilePage

        if not pane.host.store.chat(key).workspace:
            pane.host.pick_folder(pane.index)
            key = pane.chat.key
        if not pane.host.store.chat(key).workspace:
            return
        return FilePage(pane, key, **kw)
    if kind == "browser":
        from windows.browser import Browser

        return Browser(pane, key=key, **kw)
    if kind == "messengers":
        from windows.browser import Messengers

        return Messengers(pane)
    if kind == "terminal":
        from windows.terminal import Terminal

        return Terminal(pane, key)
    raise ValueError(t("Unknown window type", "Неизвестный тип окна"))
