import AppKit
import WebKit

/// Get the actual sandboxed frame in a disposable test renderer only. The
/// production renderer never registers a handler for messages from JavaScript.
@MainActor private final class PreviewProbe: NSObject, WKScriptMessageHandler {
    var frame: WKFrameInfo?
    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        if !message.frameInfo.isMainFrame { frame = message.frameInfo }
    }
}

extension NativeChecks {
    @MainActor
    static func inlineAppChecks() async throws {
        let sample = "Intro\r\n```pm-app Счётчик\r\n<button>+1</button>\r\n```\r\nAfter"
        let parsed = MarkdownBlock.parse(sample, allowsInteractive: true)
        try check(InlineDocument.requested(in: "PM-APP График") && !InlineDocument.requested(in: "text pm-app")
                  && !InlineDocument.requested(in: "html"), "Streaming feedback is limited to dedicated interactive fences")
        try check(parsed.count == 3 && parsed[0].content == "Intro" && parsed[2].content == "After"
                  && parsed[1].interactive == InlineDocument(title: "Счётчик", source: "<button>+1</button>"),
                  "A finished inline app preserves surrounding Markdown and the original source")
        try check(MarkdownBlock.parse(sample).allSatisfy { $0.interactive == nil },
                  "Live responses, work logs and file previews do not offer to execute code")
        for value in ["```pm-app\n<input>", "~~~pm-app\n \n~~~", "```html\n<div>fragment</div>\n```",
                      "````text\n```pm-app\n<input>\n```\n````", "```pm-app\n<input>\n~~~",
                      "```pm-app\n" + String(repeating: "я", count: InlineDocument.maxBytes / 2 + 1) + "\n```"] {
            try check(MarkdownBlock.parse(value, allowsInteractive: true).allSatisfy { $0.interactive == nil },
                      "Plain, nested, incomplete or oversized examples remain code")
        }
        let html = "~~~HTML\n<!doctype html><title>Wave</title><script>let x = 'hi'</script>\n~~~"
        try check(MarkdownBlock.parse(html, allowsInteractive: true).first?.interactive?.title == "Wave",
                  "Ordinary fenced HTML documents also get a preview")
        guard let example = InlineDocument.example(language: "ru"), let page = example.isolatedHTML() else {
            throw NativeError.message("Inline resources missing")
        }
        try check(!page.contains("Синтез волн") && page.contains("sandbox=\"allow-scripts\"")
                  && !page.contains("allow-same-origin") && !page.contains("__PM_SOURCE_B64__"),
                  "Only encoded payloads enter the packaged document")
        _ = NSApplication.shared
        let owner = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 610, height: 318), styleMask: .borderless,
                             backing: .buffered, defer: false)
        let session = InlineWebSession()
        let view = session.makeView()
        owner.contentView = view
        defer { session.stop(view); owner.orderOut(nil) }
        let probe = PreviewProbe()
        let controller = view.configuration.userContentController
        controller.add(probe, name: "testOnly")
        // WebKit also injects the script into the frame's initial about:blank.
        // Only the loaded example can provide a rendered trace and its controls.
        controller.addUserScript(WKUserScript(source: """
            if (document.getElementById('result')?.getAttribute('d') &&
                document.getElementById('frequency') && document.getElementById('mix')) {
                webkit.messageHandlers.testOnly.postMessage('ready');
            }
            """, injectionTime: .atDocumentEnd, forMainFrameOnly: false))
        var failed = false
        session.load(example, in: view) { failed = true }
        for _ in 0..<200 where probe.frame == nil && !failed { try await Task.sleep(for: .milliseconds(50)) }
        guard let frame = probe.frame, !failed else { throw NativeError.message("Offline demo did not start") }
        let response = try await view.callAsyncJavaScript("""
            const el = id => document.getElementById(id);
            const before = el('result').getAttribute('d');
            el('frequency').value = 5;
            el('frequency').dispatchEvent(new Event('input', {bubbles:true}));
            const changed = before !== el('result').getAttribute('d');
            el('mix').click();
            return changed && el('hz').textContent === '5.0 Гц' && el('phase').disabled;
            """, arguments: [:], in: frame, contentWorld: .page)
        try check(response as? Bool == true, "A slider and button update the visible SVG in real WebKit")
        let isolated = try await view.callAsyncJavaScript("""
            try { void parent.document; return false; } catch {}
            try { localStorage.setItem('example','one'); return false; } catch {}
            try { await fetch('data:text/plain,denied'); return false; } catch {}
            return !window.RTCPeerConnection && !window.open && window.origin === 'null';
            """, arguments: [:], in: frame, contentWorld: .page)
        try check(!view.configuration.websiteDataStore.isPersistent && isolated as? Bool == true,
                  "Preview cannot read its parent, keep storage, fetch resources or create a popup")
    }
}
