// Invoked synchronously in an isolated WebKit / Chromium content world.
// Only the native host schedules the next step, after checking the owning
// turn, its live permission and the selected tab. No background send timer.
(req => {
    "use strict";
    const wa = req.service === "whatsapp";
    const site = wa ? "https://web.whatsapp.com" : "https://web.telegram.org";
    const fail = error => ({error});
    const wait = status => ({pending:true, status});
    const visible = e => {
        if (!e?.isConnected || !e.getClientRects().length || e.closest('[hidden],[inert],[aria-hidden="true"]')) return false;
        const style = getComputedStyle(e);
        const rect = e.getBoundingClientRect();
        return rect.width > 0 && rect.height > 0 && style.visibility !== "hidden" &&
            style.display !== "none" && style.opacity !== "0";
    };
    const all = (root, selector) => root ? Array.from(root.querySelectorAll(selector)).filter(visible) : [];
    function find(root, selectors) {
        for (const sel of selectors) {
            const e = all(root,sel)[0];
            if (e) return e;
        }
        return null;
    }
    const normalized = text => String(text || "").replace(/\u00a0/g," ").replace(/[\u200b\ufeff]/g,"")
        .replace(/\r\n?/g,"\n").trim().normalize("NFC");
    const label = text => normalized(text).replace(/\s+/g," ").slice(0,256);
    const same = (a,b) => label(a).toLowerCase() === label(b).toLowerCase();
    const ownText = element => {
        if (!element) return "";
        const copy = element.cloneNode(true);
        for (const node of copy.querySelectorAll("script,style,button,svg,time,.MessageMeta,.message-time,.reactions,.time,.reply,.quoted-msg,[hidden],[aria-hidden=true]")) node.remove();
        for (const img of copy.querySelectorAll("img")) img.replaceWith(img.alt || "");
        for (const br of copy.querySelectorAll("br")) br.replaceWith("\n");
        for (const div of copy.querySelectorAll("div,p")) if (div.nextSibling) div.append("\n");
        return normalized(copy.textContent);
    };
    const title = e => label(e?.getAttribute("title") || ownText(e));
    const fieldText = el => normalized(el?.isContentEditable ? el.innerText : el?.value);
    const editable = e => visible(e) && !e.disabled && !e.readOnly &&
        (e.isContentEditable || e.matches('textarea,input[type="search"],input[type="text"],input:not([type])'));
    const hit = node => {
        if (!visible(node) || node.disabled || node.closest('[aria-disabled="true"]')) return false;
        const r = node.getBoundingClientRect();
        const x = (Math.max(0,r.left)+Math.min(innerWidth,r.right))/2;
        const y = (Math.max(0,r.top)+Math.min(innerHeight,r.bottom))/2;
        const e = document.elementFromPoint(x,y);
        return e && (e === node || node.contains(e));
    };
    // Insert into the site's visible editor only. Do not touch the OS
    // clipboard, synthesize a global Return, or choose a fallback field.
    function insert(el, text, replaceSearch=false) {
        if (!editable(el) || (!replaceSearch && fieldText(el))) return false;
        el.focus({preventScroll:true});
        if (document.activeElement !== el) return false;
        if (el.isContentEditable) {
            const range = document.createRange(), selection = getSelection();
            range.selectNodeContents(el);
            selection.removeAllRanges();
            selection.addRange(range);
            document.execCommand(text ? "insertText" : "delete", false, text || null);
        } else {
            const prototype = el.tagName === "INPUT" ? HTMLInputElement.prototype : HTMLTextAreaElement.prototype;
            Object.getOwnPropertyDescriptor(prototype,"value").set.call(el,text);
            el.dispatchEvent(new InputEvent("input",{bubbles:true,inputType:"insertText",data:text}));
        }
        return fieldText(el) === normalized(text);
    }
    if (window !== top || location.origin !== site || location.username || location.password ||
        !["telegram","whatsapp"].includes(req.service)) return fail("wrong_origin");
    if (!["chats","read","send"].includes(req.action)) return fail("bad_action");
    let session = globalThis.__pmMessenger;
    if (!session || session.handle !== req.handle) {
        if (req.poll || req.action === "send") return fail("stale_dialog");
        session = globalThis.__pmMessenger = {handle:req.handle};
    }
    if (!req.poll) {
        if (session.op?.id === req.operation) return fail("duplicate");
        session.op = {id:req.operation, started:performance.now()};
    }
    const op = session.op;
    if (!op || op.id !== req.operation) return fail("stale_dialog");
    const elapsed = performance.now()-op.started;
    const left = find(document,wa ? ["#side","#pane-side"] : ["#LeftColumn","#column-left",".LeftColumn"]);
    const middle = find(document,wa ? ["#main"] :
        ["#MiddleColumn","#column-center .chat.active","#column-center .chat.tabs-tab.active","#column-center"]);
    if (!middle && !left && find(document,['[data-testid="qrcode"]','[data-ref] canvas','[data-testid="link-device-qr-code"]',
        '#auth-pages','.Auth','.auth-form','.auth-qr-form'])) return fail("sign_in_required");
    const header = find(middle,wa ? ["header"] : [".MiddleHeader",".chat-info-wrapper",".chat-info-container",".topbar"]);
    const heading = find(header,wa ? ['[data-testid="conversation-info-header-chat-title"]','[data-testid="conversation-info-header"] [title]','span[dir="auto"][title]','span[dir="auto"]'] :
        ['[data-testid="chat-header-info"] .fullName','.ChatInfo .fullName','.fullName','.peer-title','.chat-title']);
    const name = title(heading);
    const dialog = () => {
        if (!name || !heading || !middle) return null;
        // Prefer a peer marker from the header. Web clients sometimes reuse
        // the very same heading node when switching between two contacts.
        const node = header?.querySelector("[data-chat-id],[data-peer-id]") || middle;
        let key = node.getAttribute("data-chat-id") || node.getAttribute("data-peer-id") || "";
        if (wa && !key) {
            const bubble = middle.querySelector(".message-in,.message-out");
            const id = (bubble?.closest("[data-id]") || bubble?.querySelector("[data-id]"))?.getAttribute("data-id");
            key = id?.match(/^(?:true|false)_([^_]+)_/)?.[1] || "";
        }
        return {name, heading, key, path:location.pathname + location.hash};
    };
    function rows() {
        const seen = new Set(), list = [];
        const container = wa ? (document.getElementById("pane-side") || left) : left;
        for (const entry of all(container,wa ?
            '[role="row"],[role="listitem"],[data-testid="cell-frame-container"]' :
            '.Chat.chat-item-clickable,.Chat, .chatlist-chat, .chatlist [data-peer-id], .search-results .ListItem')) {
            const nameElement = find(entry,wa ? ['[data-testid="cell-frame-title"] span[title]','span[dir="auto"][title]','span[title]'] :
                ['.fullName','.peer-title','.chat-title']);
            if (!nameElement || seen.has(nameElement)) continue;
            seen.add(nameElement);
            const titleText = title(nameElement);
            if (!titleText) continue;
            const count = find(entry,['[data-testid="icon-unread-count"]','.unread-count','.ChatBadge','.badge-unread',
                '[aria-label*="unread" i]','[aria-label*="непрочит" i]','[aria-label*="непрочитан" i]']);
            const unread = (count?.getAttribute("aria-label") || count?.innerText || "").match(/\d+/)?.[0];
            const control = find(entry,wa ? ['[data-testid="cell-frame-container"]','[role="gridcell"] [role="button"]'] :
                ['.ListItem-button','a[href]']) || entry;
            list.push({name:titleText,unread:unread ? Number(unread) : count ? true : null,control});
            if (list.length >= 160) break;
        }
        return list;
    }
    function records() {
        const box = wa ? (find(middle,['[data-testid="conversation-panel-messages"]','[role="application"]']) || middle) :
            (find(middle,[".MessageList",".bubbles-inner",".bubbles"]) || middle);
        const nodes = all(box,wa ? ".message-in,.message-out" :
            '.Message[data-message-id],.Message.message-list-item,.bubble[data-mid],[data-testid="message"][data-message-id]');
        const messages = [];
        for (const el of nodes.slice(-180)) {
            if (el.parentElement?.closest('.message-in,.message-out,.Message[data-message-id],.bubble[data-mid]')) continue;
            const body = find(el,wa ? ['[data-testid="msg-text"]','[data-pre-plain-text] .selectable-text','.selectable-text.copyable-text'] :
                [".text-content",".message-text",".translatable-message",".message"]);
            if (!body || body.closest("footer,[contenteditable=true]")) continue;
            const text = ownText(body);
            if (!text) continue;
            const out = el.matches('.message-out,.own,.is-out,.outgoing');
            const id = el.getAttribute("data-message-id") || el.getAttribute("data-mid") ||
                el.closest("[data-id]")?.getAttribute("data-id") || el.querySelector("[data-id]")?.getAttribute("data-id");
            messages.push({el,id,out,text});
        }
        return messages;
    }
    if (req.action !== "send") {
        session.dialog = null;
        const target = req.action === "chats" ? req.query : req.chat;
        if (!left && !middle) return wait("sign_in_or_loading");
        if (!left && middle && !op.back && (req.action === "chats" || (target && !same(name,target)))) {
            const back = find(header,['button[aria-label="Back" i]','button[aria-label="Назад"]',
                '.back-button button','.btn-icon.btn-back']);
            if (hit(back)) { op.back=true; back.click(); return wait("opening_list"); }
        }
        if (!op.selected && target) {
            const entries = rows();
            const exact = entries.filter(e => same(e.name, target));
            if (req.action === "read" && exact.length > 1) return fail("ambiguous_recipient");
            const current = req.action === "read" && name && same(name,target);
            const found = req.action === "read" ? exact : entries.filter(e=>e.name.toLowerCase().includes(label(target).toLowerCase()));
            if (!current && !found.length && !op.search) {
                const input = find(left,wa ? [
                    '[data-testid="chat-list-search"] [contenteditable=true]',
                    '[contenteditable=true][role=textbox]','input[type=search]'] :
                    ['.SearchInput input','#telegram-search-input','.input-search input','input[type=search]']);
                if (!input) return wait("chat_not_found");
                if (fieldText(input) && fieldText(input) !== session.search && !same(fieldText(input),target)) return fail("search_in_use");
                if (!same(fieldText(input),target) && !insert(input,target,true)) return fail("search_unavailable");
                session.search = fieldText(input);
                op.search = true;
                return wait("searching");
            }
            if (op.search && elapsed < 450) return wait("searching");
            if (req.action === "chats") {
                if (!found.length && elapsed < 2200) return wait("searching");
                return {chats:found.slice(0,40).map(({name,unread})=>({name,unread})),partial:true};
            }
            if (!current && !found.length) return elapsed < 2700 ? wait("searching") : fail("chat_not_found");
            if (!current) {
                const el = exact[0].control;
                el.scrollIntoView({block:"nearest",inline:"nearest",behavior:"instant"});
                if (!hit(el)) return fail("covered_control");
                op.selected = true;
                op.clicked = performance.now();
                el.click();
                return wait("opening_chat");
            }
        }
        if (req.action === "chats") {
            if (!left) return wait("chat_list_unavailable");
            const entries = rows();
            if (!entries.length && elapsed < 1900) return wait("loading_chats");
            return {chats:entries.slice(0,40).map(({name,unread})=>({name,unread})),partial:true};
        }
        const selected = dialog();
        if (!selected || (target && !same(name,target)) || (op.selected && performance.now()-op.clicked < 520))
            return wait("opening_chat");
        const result = {recipient:name,dialog_id:req.operation,partial:true};
        if (req.limit > 0) {
            const data = records();
            if (!data.length && elapsed < 2800) return wait("loading_messages");
            const items = [];
            let budget = 18000;
            for (const msg of data.slice(-req.limit).reverse()) {
                if (!budget) break;
                const text = msg.text.slice(0,Math.min(4096,budget));
                budget-=text.length;
                const sender = find(msg.el,['.sender-title','.sender-name','.peer-title','.message-title']);
                const meta = msg.el.querySelector("[data-pre-plain-text]")?.getAttribute("data-pre-plain-text");
                const who = msg.out ? "self" : (title(sender) || label(meta?.replace(/^\[[^\]]*\]\s*/,"").replace(/:\s*$/,"")));
                const time=label(meta?.match(/^\[([^\]]+)\]/)?.[1] || msg.el.querySelector("time")?.dateTime ||
                    msg.el.querySelector(".time,.message-time")?.innerText).slice(0,64);
                items.unshift({direction:msg.out?"outgoing":"incoming", sender:who || null,
                    time:time || null, text, truncated:text.length!==msg.text.length});
            }
            result.messages=items;
            result.scope="Loaded text only, oldest to newest. Empty results do not prove an empty chat.";
        }
        session.dialog = {...selected, id:req.operation};
        return result;
    }

    // Selection and sending are separate. Consume the ticket before touching
    // the editor. A changed document, recipient, draft or overlay stops the send.
    if (!req.poll) {
        op.target = session.dialog;
        session.dialog = null;
        if (!op.target || op.target.id !== req.dialog_id || op.target.name !== req.recipient) return fail("stale_dialog");
    }
    const current = dialog();
    const target = op.target;
    if (!target || !current || current.heading !== target.heading || (target.key && current.key !== target.key) ||
        current.path !== target.path || current.name !== target.name || req.recipient !== target.name) {
        return fail(op.pressed ? "delivery_unknown" : "recipient_changed");
    }
    const composer = find(middle,wa ? ["footer"] : [".Composer",".chat-input",".input-message-container"]);
    const editor = find(composer,wa ? ['[contenteditable=true][role=textbox]','[contenteditable=true][data-lexical-editor=true]'] :
        ['#editable-message-text[contenteditable=true]', '.input-message-input[contenteditable=true]',
         '.message-input-wrapper [contenteditable=true]','[contenteditable=true][role=textbox]','textarea']);
    if (op.pressed) {
        const added=records().find(m=>m.out && m.text===normalized(req.text) && !op.before.has(m.id || m.el)
            && (m.id || !op.hadMatchingText));
        if (added && (added.el.matches(".failed,.is-error") || added.el.querySelector('[data-icon="msg-error"],[data-testid="msg-error"]')))
            return fail("delivery_unknown");
        if (added && editor && !fieldText(editor))
            return {status:"outgoing_visible",recipient:name,delivery_confirmed:false};
        return wait("delivery_unknown");
    }
    if (!editable(editor) || !req.text?.trim() || req.text.length > 4096) return fail("composer_unavailable");
    if (find(composer,['[data-testid="quoted-message"]','[data-testid="reply-panel"]','.reply-wrapper:not(.hide)',
        '.ComposerEmbeddedMessage','.reply-preview','.composer-embedded-message','.editing-message',
        '.has-paid-stars','.paid','.btn-send-stars-badge','.input-message-placeholder-stars',
        '.is-editing','.is-forwarding','[data-testid="media-preview"]'])) return fail("composer_busy");
    if (!op.wrote) {
        if (fieldText(editor) || editor.querySelector("img,video,audio,[data-mention]")) return fail("existing_draft");
        if (!hit(editor)) return fail("covered_control");
        op.wrote = true;
        op.editor = editor;
        if (!insert(editor,req.text)) return fail("check_draft");
        return wait("draft_prepared");
    }
    if (op.editor !== editor || fieldText(editor) !== normalized(req.text)) return fail("check_draft");
    // The glyph is frequently aria-hidden while its parent is the action.
    const icons = wa ?
        '[data-icon="send"],[data-testid="send"],[data-icon="send-filled"],button[aria-label="Send" i],button[aria-label="Отправить"],button[aria-label="Надіслати"]' :
        'button.main-button.send,button[data-testid="composer-main-button"].send,.btn-send.is-send,.btn-send.send';
    const button = Array.from(composer.querySelectorAll(icons))
        .map(icon=>icon.closest('button,[role=button],.btn-send')).find(e=>visible(e) && hit(e));
    if (!button || !composer.contains(button) || !hit(button)) return wait("check_draft");
    if (button.matches(".paid,.has-paid-stars,.schedule,.edit,.forward,.stop,.record,.record-video,.recording,.voice-recording,.not-ready") ||
        /schedule|edit message|запланир|изменить сообщение/i.test(button.getAttribute("aria-label") || "")) return fail("check_draft");
    const outgoing = records().filter(m=>m.out);
    op.before = new Set(outgoing.map(m=>m.id || m.el));
    op.hadMatchingText = outgoing.some(m=>m.text===normalized(req.text));
    op.pressed = true;
    button.click();
    return wait("delivery_unknown");
})
