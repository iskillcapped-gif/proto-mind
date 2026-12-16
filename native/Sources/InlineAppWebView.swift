import SwiftUI
import WebKit

/// A separate disposable renderer, never a tab in the signed-in browser.
/// PM does not install a script message handler or grant file read access here.
@MainActor
final class InlineWebSession: NSObject, WKNavigationDelegate, WKUIDelegate {
    private final class Surface: WKWebView {
        override func menu(for event: NSEvent) -> NSMenu? { nil }
        override func draggingEntered(_ sender: NSDraggingInfo) -> NSDragOperation { [] }
        override func performDragOperation(_ sender: NSDraggingInfo) -> Bool { false }
    }

    private static let rules = """
        [{"trigger":{"url-filter":".*"},"action":{"type":"block"}},
         {"trigger":{"url-filter":"^about:"},"action":{"type":"ignore-previous-rules"}},
         {"trigger":{"url-filter":"^data:"},"action":{"type":"ignore-previous-rules"}}]
        """
    private var allowedInitialLoad = true
    private var active = true
    private var failure: (() -> Void)?

    func makeView() -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.preferences.javaScriptCanOpenWindowsAutomatically = false
        config.mediaTypesRequiringUserActionForPlayback = .all
        config.allowsAirPlayForMediaPlayback = false
        let view = Surface(frame: .zero, configuration: config)
        view.navigationDelegate = self
        view.uiDelegate = self
        view.allowsBackForwardNavigationGestures = false
        view.unregisterDraggedTypes()
        return view
    }

    func load(_ document: InlineDocument, in view: WKWebView, failed: @escaping () -> Void) {
        failure = failed
        WKContentRuleListStore.default().compileContentRuleList(
            forIdentifier: "ProtoMind.OfflinePreview.v1", encodedContentRuleList: Self.rules
        ) { [weak self, weak view] rules, _ in
            guard let self, self.active, let view else { return }
            guard let rules, let page = document.isolatedHTML() else { self.failure?(); return }
            view.configuration.userContentController.add(rules)
            view.loadHTMLString(page, baseURL: nil)
        }
    }

    func stop(_ view: WKWebView) {
        active = false
        failure = nil
        view.stopLoading()
        view.navigationDelegate = nil
        view.uiDelegate = nil
        view.loadHTMLString("", baseURL: nil)
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let url = action.request.url?.absoluteString
        guard active, let frame = action.targetFrame else { decisionHandler(.cancel); return }
        if frame.isMainFrame, allowedInitialLoad, url == "about:blank" {
            allowedInitialLoad = false
            decisionHandler(.allow)
        } else if !frame.isMainFrame, url == "about:srcdoc" {
            decisionHandler(.allow)
        } else {
            decisionHandler(.cancel)
        }
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? { nil }

    func webView(_ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin,
                 initiatedByFrame frame: WKFrameInfo, type: WKMediaCaptureType,
                 decisionHandler: @escaping (WKPermissionDecision) -> Void) { decisionHandler(.deny) }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) { completionHandler(nil) }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) { failure?() }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { failure?() }
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { failure?() }
}

struct InlineAppWebView: NSViewRepresentable {
    let document: InlineDocument
    let hidden: Bool
    let failed: () -> Void

    func makeCoordinator() -> InlineWebSession { InlineWebSession() }
    func makeNSView(context: Context) -> WKWebView {
        let view = context.coordinator.makeView()
        context.coordinator.load(document, in: view, failed: failed)
        return view
    }

    func updateNSView(_ view: WKWebView, context: Context) {
        if hidden, let responder = view.window?.firstResponder as? NSView,
           responder.isDescendant(of: view) { view.window?.makeFirstResponder(nil) }
        view.isHidden = hidden
    }
    static func dismantleNSView(_ view: WKWebView, coordinator: InlineWebSession) {
        coordinator.stop(view)
    }
}
