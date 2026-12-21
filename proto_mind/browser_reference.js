// Shared by isolated WebKit and Qt WebEngine worlds. Only explicit page
// handoffs may narrow the capture to the user's current selection.
((limit, preferSelection) => {
    const excluded = 'script,style,noscript,template,input,textarea,select,[contenteditable]:not([contenteditable="false"]),[hidden],[inert],[aria-hidden="true"]' +
        (preferSelection ? ',button' : '');
    const selection = preferSelection && window.getSelection();
    const range = selection && !selection.isCollapsed && selection.rangeCount ? selection.getRangeAt(0) : null;
    const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT);
    const visible = new WeakMap();
    const shown = element => {
        if (visible.has(element)) return visible.get(element);
        const chain = [];
        let ok = true;
        for (let e=element; e; e=e.parentElement) {
            if (visible.has(e)) { ok = visible.get(e); break; }
            chain.push(e);
            const style = getComputedStyle(e);
            if (style.display === 'none' || style.opacity === '0' || style.visibility === 'hidden') {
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
    return {url: location.href, title: clip(document.title,200), text: clip(text,limit), selection: !!range, truncated};
})
