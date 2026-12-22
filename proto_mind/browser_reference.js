// Shared by isolated WebKit and Qt WebEngine worlds. Only explicit page
// handoffs may narrow the capture to the user's current selection.
((limit, preferSelection) => {
    const excluded = 'script,style,noscript,template,input,textarea,select,[contenteditable]:not([contenteditable="false"]),[hidden],[inert],[aria-hidden="true"]' +
        (preferSelection ? ',button' : '');
    const selection = preferSelection && window.getSelection();
    const range = selection && !selection.isCollapsed && selection.rangeCount ? selection.getRangeAt(0) : null;
    const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT);
    let visible = new WeakMap();
    const shown = element => {
        if (visible.has(element)) return visible.get(element);
        const chain = [];
        let ok = true;
        for (let e=element; e; e=e.parentElement) {
            if (visible.has(e)) { ok = visible.get(e); break; }
            chain.push(e);
            const style = getComputedStyle(e);
            if (style.display === 'none' || style.opacity === '0' || ['hidden','collapse'].includes(style.visibility)) {
                ok=false;
                break;
            }
        }
        for (const e of chain) visible.set(e,ok);
        return ok;
    };
    let text = '', node, visited = 0, truncated = false;
    while ((node = walker.nextNode())) {
        if (++visited > 25000) { truncated = true; break; }
        const element = node.parentElement;
        if (!element || element.closest(excluded) || (range && !range.intersectsNode(node))) continue;
        if (!shown(element) || !element.getClientRects().length) continue;
        let part = node.textContent || '';
        if (range) {
            const start = node === range.startContainer ? range.startOffset : 0;
            const end = node === range.endContainer ? range.endOffset : part.length;
            part = part.slice(start, end);
        }
        part = part.replace(/\s+/g, ' ').trim();
        if (!part) continue;
        text += (text ? '\n' : '') + part;
        if (text.length > limit) { truncated = true; break; }
    }
    // Avoid ending a capture with half an emoji at the UTF-16 boundary.
    const clip = (s, n) => s.slice(0,n).replace(/[\uD800-\uDBFF]$/, "");
    const page = {url: location.href, title: clip(document.title,200), text: clip(text,limit), selection: !!range, truncated};
    if (preferSelection) return page;

    // Used only by the isolated inspection world. A page handoff never reads
    // menus. Do not expose the current selection or arbitrary option payloads.
    const menus = new WeakMap();
    let remaining = 8192, labels = 96;
    const label = option => option.label.replace(/\s+/g, ' ').trim();
    const available = option => !option.closest('[disabled],[hidden],[inert],[aria-hidden=true],[aria-disabled=true]')
        && !option.matches(':disabled') && shown(option);
    const sensitive = el => /password|passcode|secret|cvv|credit.card|one.time.code|access.token|api.key/i.test(
        [el.id, el.name, el.autocomplete, el.getAttribute('aria-label')].join(' '));
    page.menus = {
        inspect(el) {
            if (sensitive(el) || el.matches(':disabled') || !shown(el)) return {options: []};
            const options = [], observed = new Map();
            const count = el.options.length;
            // Retain references in this snapshot only. Bound both inspection
            // work and the combined size of the public option lists.
            if (count > remaining) return {options, options_truncated: true};
            remaining -= count;
            menus.set(el, observed);
            for (const option of el.options) {
                if (!available(option)) continue;
                const name = label(option), value = option.value;
                observed.set(option, {name, value});
                if (options.length >= 32 || labels <= 0) continue;
                const row = {label: clip(name, 100)};
                if (name.length > 100) row.truncated = true;
                if (/^[A-Za-z0-9_.-]{1,32}$/.test(value) && !/token|secret|password|key|^[a-f0-9]{20,}$/i.test(value)) {
                    row.value = value;
                }
                options.push(row);
                labels--;
            }
            return {options, options_truncated: options.length < observed.size};
        },
        choose(el, text) {
            visible = new WeakMap(); // CSS may have changed since the inspection.
            const observed = menus.get(el);
            if (!observed || !text || el.options.length > 8192 || sensitive(el) || el.matches(':disabled') ||
                !shown(el)) return false;
            let original;
            for (const [option, previous] of observed) {
                if (previous.value !== text && previous.name !== text) continue;
                if (original) return false;
                original = option;
            }
            if (!original) return false;
            let match;
            for (const option of el.options) {
                if (option.value !== text && label(option) !== text) continue;
                if (!available(option)) continue;
                const previous = observed.get(option);
                if (match || !previous || previous.name !== label(option) || previous.value !== option.value) return false;
                match = option;
            }
            if (match !== original) return false;
            el.selectedIndex = match.index;
            return true;
        }
    };
    return page;
})
