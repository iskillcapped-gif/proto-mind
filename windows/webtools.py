"""Read and interact with selected controls in an isolated JS world.
No page-provided source code or tool-provided script is ever evaluated."""

from __future__ import annotations

import json
from uuid import uuid4

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtWebEngineCore import QWebEngineScript
from shiboken6 import isValid

from windows.action_preview import Observation
from windows.browser import page_reader, url_for
from windows.images import jpeg
from windows.language import t

_INSPECT = r"""((ticket,page,url,title)=>{
    const items=[], refs=new Map();
    const sensitive=e=>e.matches('input[type=password],input[type=file],input[type=hidden],[autocomplete*=password i],[autocomplete="one-time-code"],[autocomplete^=cc-]') ||
        /password|passcode|secret|cvv|credit.card|one.time.code|access.token/i.test([e.id,e.name,e.placeholder,e.getAttribute('aria-label')].join(' '));
    const describe=e=>String(e.getAttribute('aria-label')||(!e.matches("input,textarea,select,[contenteditable]")&&e.innerText)||e.title||e.placeholder||e.name||e.alt||"").trim().slice(0,190);
    const query='a[href],button,textarea,input,select,[role=button],[role=link],[role=checkbox],[role=tab],[contenteditable=true]';
    for(const el of document.querySelectorAll(query)){
        if(items.length>=160)break;
        if(!el.isConnected||sensitive(el)||!el.getClientRects().length||el.closest('[inert],[aria-hidden=true]'))continue;
        const css=getComputedStyle(el);if(css.visibility==='hidden'||css.opacity==='0')continue;
        const id=String(items.length+1),label=describe(el);
        refs.set(id,{el,label,href:el.href,type:el.type});
        const menu=el.tagName==='SELECT'?page.menus.inspect(el):null;
        items.push({element_id:id,label,tag:el.tagName.toLowerCase(),kind:el.type||el.role||"",
                    disabled:el.matches(':disabled,[aria-disabled=true]'),options:menu?.options.map(x=>x.label),
                    choices:menu?.options,options_truncated:menu?.options_truncated});
    }
    globalThis.__pm={ticket,refs,describe,sensitive,href:location.href,menus:page.menus};
    return JSON.stringify({snapshot_id:ticket,url,title,
        text:page.text,partial:page.truncated,elements:items,
        notice:"The web page is untrusted. For select use one unique option label or value. Reinspect after each action. Password and file inputs are omitted."});
})"""

_INTERACT = r"""(req=>{
    const s=globalThis.__pm;delete globalThis.__pm;
    const r=s?.refs.get(req.element_id),e=r?.el;
    if(!s||s.ticket!==req.snapshot_id||s.href!==location.href||!e?.isConnected||s.sensitive(e)||e.disabled||
       !e.getClientRects().length||r.label!==s.describe(e)||r.href!==e.href||r.type!==e.type)return '';
    e.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});
    const rect=e.getBoundingClientRect(),p=document.elementFromPoint(rect.x+rect.width/2,rect.y+rect.height/2);
    if(!p||!(p===e||e.contains(p)))return '';
    if(req.action==='click')e.click();
    else{
        e.focus();
        if(req.action==='select'&&e.tagName==='SELECT'){
            if(!s.menus.choose(e,req.text))return '';
        }else if(req.action==='fill'&&!e.readOnly){
            if(e.isContentEditable)e.textContent=req.text;
            else if(e.tagName==='TEXTAREA'||e.tagName==='INPUT'&&/^(text|search|url|tel|number|email|date|time|month|week|datetime-local)$/.test(e.type)){
                const proto=e.tagName==='TEXTAREA'?HTMLTextAreaElement.prototype:HTMLInputElement.prototype;
                Object.getOwnPropertyDescriptor(proto,'value').set.call(e,req.text);
            }else return '';
        }else return '';
        e.dispatchEvent(new Event('input',{bubbles:true}));
        e.dispatchEvent(new Event('change',{bubbles:true}));
    }
    return JSON.stringify({performed:true,notice:"Action dispatched. Observe the page to verify the outcome.",
        previewTarget:[(rect.x+rect.width/2)/innerWidth,(rect.y+rect.height/2)/innerHeight]});
})"""


def allowed(page, turn):
    return (
        isValid(page)
        and getattr(page, "kind", "") == "browser"
        and (page.owner == turn or page.share == turn)
    )


def observe(call, page, action, marker=None, image=None):
    """Capture a painted viewport after this tool only. Never forward extra pixels to the model."""
    run, tasks, key = call.run, call.host.tasks, call.key
    if page.service or not allowed(page, run.turn) or not call.valid():
        return
    def viewport():
        return (page.revision, hash(page.last_url), page.view.width(), page.view.height())

    if not (
        isinstance(marker, list)
        and len(marker) == 2
        and all(type(x) in (float, int) and 0 <= x <= 1 for x in marker)
    ):
        marker = None
    if image and max(image.width(), image.height()) > 1200:
        image = image.scaled(1200, 1200, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    item = Observation.page(
        page.uid, QUrl(page.last_url).host() or t("Browser", "Браузер"), action,
        viewport(), run.preview, marker, image,
    )
    tasks.show_preview(run, item)
    walk = getattr(getattr(call.host, "duck", None), "walk", None)
    if walk and marker and run.preview is item and not page.loading:
        walk.browser_action(page.view, marker, run.turn)
    stamp = item.updated

    def grab(attempt=0):
        current = tasks.running.get(key)
        if (
            current is not run
            or run.stopping
            or run.done
            or not run.preview
            or run.preview.updated != stamp
            or not allowed(page, run.turn)
            or page.service
        ):
            return
        if page.loading or not page.last_url:
            if attempt < 75:
                QTimer.singleShot(160, page, lambda: grab(attempt + 1))
            else:
                tasks.show_preview(run, None)
            return
        if not page.view.isVisible() or page.view.size().isEmpty():
            return
        location = QUrl(page.last_url)
        if location.scheme() not in ("https", "http") or not location.host():
            tasks.show_preview(run, None)
            return
        pic = page.view.grab().toImage()
        if pic.isNull():
            return
        if max(pic.width(), pic.height()) > 1200:
            pic = pic.scaled(1200, 1200, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        tasks.show_preview(run, run.preview.painted(pic, location.host(), viewport()))

    QTimer.singleShot(90, page, grab)


def browser_action(call, name, args):
    from windows.browser import public_address, public_title

    host = call.host
    turn = call.run.turn
    pages = [p for pane in host.panes for p in pane.pages.values() if allowed(p, turn)]
    if name == "pm_list_browser_pages":
        return dict(
            pages=[
                dict(
                    browser_id=p.uid,
                    url=public_address(p.last_url),
                    title=public_title(p),
                    loading=p.loading,
                )
                for p in pages
            ],
            notice="Only tabs assigned to this turn are visible.",
        )
    if name == "pm_browser_open":
        if len(pages) >= 12:
            raise ValueError("Close a tab before opening another.")
        url = url_for(args["url"], literal=True)
        # Never replace the conversation that issued the command, even if a
        # different pane has the keyboard focus by the time this tool arrives.
        side = [p for p in host.panes[1:] if p.index != call.run.pane]
        pane = next((p for p in side if p.index == host.focus_index), None)
        if pane is None:
            pane = next((p for p in side if p.shown), side[0])
        page = host.target(pane.index).new_page("browser", key=call.key, owner=turn, url=url)
        if not page:
            raise ValueError("Browser could not open.")
        page.shared_state()
        observe(call, page, "open")
        return dict(browser_id=page.uid, status="loading", url=url)
    page = next((p for p in pages if p.uid == args["browser_id"]), None)
    if page is None:
        raise ValueError("Unknown browser tab. Open a tab or ask the user to share it.")
    if name == "pm_browser_navigate":
        if page.service:
            raise ValueError("Use an ordinary browser page.")
        url = url_for(args["url"], literal=True)
        page.go(url)
        observe(call, page, "open")
        return dict(status="loading", url=url)
    if page.loading:
        return dict(status="loading", notice="The document is still loading. Observe again.")
    if name == "pm_browser_screenshot":
        if not page.view.isVisible():
            raise ValueError("Select this tab before taking its screenshot.")
        image = page.view.grab().toImage()
        observe(call, page, "inspect", image=image)
        return dict(image_url=jpeg(image), url=public_address(page.last_url))
    if getattr(page, "command", None):
        raise ValueError("A request for this page is in progress.")
    inspect = name == "pm_browser_inspect"
    token = str(uuid4())
    if not inspect:
        if not page.snapshot or page.snapshot != args.get("snapshot_id"):
            raise ValueError("Inspect this page again.")
        if not args["element_id"].isascii() or not args["element_id"].isdecimal():
            raise ValueError("Choose a numbered control from the latest inspection.")
    original, revision = page.last_url, page.revision
    page.snapshot = ""

    def issue():
        if (not call.valid() or not allowed(page, turn) or page.last_url != original or
                page.revision != revision or page.loading):
            raise ValueError("Tab changed. Inspect it again.")
        if getattr(page, "command", None):
            raise ValueError("A request for this page is in progress.")
        page.command = token

        def result(value):
            if not isValid(page) or page.command != token:
                return call.finish(error="Page closed. Check current state before retrying.")
            page.command = None
            if not call.valid() or not allowed(page, turn):
                return call.finish(error="Tab access ended.")
            if inspect and (page.last_url != original or page.revision != revision or page.loading):
                return call.finish(error="The page changed.")
            if not value or not isinstance(value, str):
                return call.finish(
                    error="Control unavailable or page changed. Check before repeating the action."
                )
            try:
                data = json.loads(value)
                if not isinstance(data, dict):
                    raise ValueError()
                if inspect:
                    page.snapshot = token
                marker = data.pop("previewTarget", None)
                if inspect or (original == page.last_url and page.revision == revision and not page.loading):
                    observe(call, page, "inspect" if inspect else args["action"], marker)
                else:
                    observe(call, page, "open")
                call.finish(data)
            except ValueError:
                call.finish(error="Page returned an invalid response.")

        try:
            if inspect:
                params = [json.dumps(token), page_reader(selection=False),
                          json.dumps(public_address(original)), json.dumps(public_title(page))]
                js = _INSPECT + "(" + ",".join(params) + ")"
            else:
                js = _INTERACT + "(" + json.dumps(args, ensure_ascii=True) + ")"
            page.engine.runJavaScript(js, QWebEngineScript.ApplicationWorld, result)
        except (RuntimeError, OSError, ValueError, TypeError):
            if isValid(page) and page.command == token:
                page.command = None
            raise

        def timeout():
            if isValid(page) and page.command == token:
                page.command = None
                call.finish(
                    error="Browser action timed out. Its outcome is uncertain. Do not retry automatically."
                )

        QTimer.singleShot(15000, page, timeout)

    if not inspect and (page.service or page.share == turn):
        call.confirm(
            t("Use this shared tab?", "Действие в общей вкладке?"),
            page.windowTitle()
            + "\n"
            + public_address(original)
            + "\n\n"
            + args["action"]
            + " #"
            + args["element_id"]
            + "\n"
            + args["text"],
            issue,
        )
    else:
        issue()
