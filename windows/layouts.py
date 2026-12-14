"""Project layouts. Position is local; only an explicit restore opens pages."""

from __future__ import annotations

from windows.design import t
from windows.panes import fit_rect


def geometry(host):
    value = {}
    for splitter, key in (
        (host.base, "base_sizes"),
        (host.workspace, "workspace_sizes"),
        (host.right, "side_sizes"),
    ):
        sizes = splitter.sizes()
        value[key] = sizes if len(sizes) == 2 and all(v > 0 for v in sizes) else host.store.get(key)
    if not host.isMaximized() and not host.isMinimized():
        value["main"] = list(host.geometry().getRect())
    value["sides"] = [
        dict(
            shown=p.shown,
            detached=p.detached,
            large=p.full and p.detached,
            rect=list(p.geometry().getRect()) if p.detached and not p.isMinimized() else None,
        )
        for p in host.panes[1:]
    ]
    return value


def restore_geometry(host, layout):
    if host.expanded:
        host.expanded.full = False
        host.expanded = None
    if layout.get("main") and not host.isMaximized() and not host.isMinimized():
        host.setGeometry(fit_rect(layout["main"], host.geometry(), framed=True))
    for p, state in zip(host.panes[1:], layout["sides"]):
        p.shown = state["shown"]
        if state["detached"]:
            if not p.detached:
                host.undock(p, restoring=True)
            p.full = state["large"]
            if state["rect"]:
                p.setGeometry(fit_rect(state["rect"], p.geometry(), framed=True))
        elif p.detached:
            host.dock(p)
    host.sync()
    for splitter, key in (
        (host.base, "base_sizes"),
        (host.workspace, "workspace_sizes"),
        (host.right, "side_sizes"),
    ):
        if layout.get(key):
            splitter.setSizes(layout[key])
    host.apply_preferences()
    if not host.active_pane().shown:
        host.focus_pane(host.panes[0])


def content(pane):
    item = pane.current
    kind = getattr(item, "kind", "chat")
    data = dict(kind=kind)
    if kind == "browser":
        # Do not retain private tabs, searches, agent pages or messenger room URLs.
        from windows.browser import public_address

        if item.service:
            data["service"] = item.service
        elif not (item.private or item.owner or item.share):
            url = public_address(item.last_url)
            if url and url in item.bookmarks():
                data["bookmark"] = url
    elif kind == "files":
        data.update(directory=item.dir, path=item.selection)
    elif kind == "terminal":
        # Never launch a command or session on a layout change.
        data["kind"] = "home" if pane.index else "chat"
    key = getattr(item, "key", pane.chat.key)
    data["chat"] = key
    data["project"] = pane.host.store.chat(key).project
    return data


def open_content(host, pane, item):
    key = item["chat"]
    try:
        chat = host.store.chat(key)
    except KeyError:
        chat = None
    project = item["project"]
    if project:
        host.store.verify_project(project)
    if not chat or chat.archived or chat.project != project:
        chat = next((c for c in host.store.chats() if c.project == project), None)
        key = chat.id if chat else host.store.create(project)
    kind = item["kind"]
    if kind == "chat":
        pane.open_chat(key)
        return
    if kind == "home":
        return pane.show_page(pane.pages["home"])
    if kind == "files":
        for page in pane.pages.values():
            if (
                getattr(page, "kind", "") == "files"
                and page.key == key
                and page.dir == item["directory"]
                and page.selection == item.get("path", "")
            ):
                return pane.show_page(page)
        page = pane.new_page("files", key=key, path=item.get("path"))
        if page and not item.get("path") and item["directory"]:
            page.dir = item["directory"]
            page.load(None)
    elif kind == "messengers":
        pane.new_page("messengers", key=key)
    elif kind == "browser":
        from windows.browser import SITES, public_address

        site = item.get("service", "")
        if site:
            url = SITES[site]
        else:
            url = item.get("bookmark", "")
            if url not in host.store.get("bookmarks." + (project or "personal"), []):
                url = ""
        for page in pane.pages.values():
            if (
                getattr(page, "kind", "") == "browser"
                and not (page.private or page.owner or page.share)
                and page.service == site
                and page.project == project
                and (site or public_address(page.last_url) == url)
            ):
                return pane.show_page(page)
        pane.new_page("browser", key=key, url=url, service=site)


class Layouts:
    def remember_layout(self, project):
        primary = self.store.chat(self.panes[0].chat.key)
        if primary.project != project:
            return self.toast(
                t(
                    "Open this project in the main chat before saving its layout.",
                    "Сначала откройте проект в основном чате.",
                )
            )
        self.store.verify_project(project)
        pages = [content(p) if p.shown else None for p in self.panes]
        self.store.set(
            "layout." + project, dict(windows=geometry(self), pages=pages, focused=self.focus_index)
        )
        self.toast(
            t(
                "Layout saved. Only bookmarked addresses will reopen.",
                "Раскладка сохранена. Откроются только адреса из закладок.",
            )
        )

    def restore_layout(self, project):
        spec = self.store.get("layout." + project)
        if not spec:
            return
        self.store.verify_project(project)
        self.cube.hold()
        restore_geometry(self, spec["windows"])
        for pane, item in zip(self.panes, spec["pages"]):
            if not item:
                continue
            try:
                open_content(self, pane, item)
            except (ValueError, OSError, KeyError):
                self.toast(
                    t(
                        "A folder is unavailable. Other windows have been restored.",
                        "Одна из папок недоступна. Остальные окна восстановлены.",
                    )
                )
        current = self.panes[spec["focused"]]
        self.focus_pane(current if current.shown else self.panes[0])
        self.schedule_layout()

    def project_selected(self, key):
        if not self.store.get("remember_positions", True):
            return
        new = self.store.chat(key).project
        old = self.store.chat(self.panes[0].chat.key).project
        if new == old:
            return
        if old:
            self.store.set("positions." + old, geometry(self))
        saved = self.store.get("positions." + new) if new else None
        if saved and not self.modal_active():
            restore_geometry(self, saved)
