import SwiftUI
import WebKit
import AVFoundation

#if os(iOS)
import UIKit
#endif

/// Local artwork only. Keep the paired-device frame free of locomotion,
/// window coordinates, action identities and timing.
struct DuckStride: Equatable {
    var stride = 0.0
    var pace = 0.0
    var flight = 0.0
    var face = 0.0
    var ride = 0.0
    var fields: String {
        guard stride.isFinite, pace.isFinite, flight.isFinite, face.isFinite, ride.isFinite else { return "" }
        return ",stride:\(stride),pace:\(pace),flight:\(flight),face:\(face),ride:\(ride)"
    }
}

/// A single read-only renderer is bundled on all platforms. This page has no
/// native message handler or navigation, and cannot make requests of its own.
@MainActor
final class DuckWebDriver: NSObject, WKNavigationDelegate {
    private(set) weak var web: WKWebView?
    private var running = false
    private var writing = false
    private var tick: Timer?
    private var loaded = false
    private var last: DuckFrame?
    var stride: (() -> DuckStride)?
    private var lastStride: DuckStride?
    private var hidden = false
    private var sleepSince: TimeInterval?
    private(set) var parked = false
    private var slowTimer = false
    private var compact = false
    private var russian = false
    private var reduced = false
    private var failures = 0
    private var sample: (@MainActor () -> DuckFrame)?
    private var onFailure: (() -> Void)?
    private static let markup: String? = {
        guard let path = Bundle.main.url(forResource: "duck", withExtension: "html") else { return nil }
        return try? String(contentsOf: path, encoding: .utf8)
    }()

    func make(compact: Bool) -> WKWebView {
        self.compact = compact
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.preferences.javaScriptCanOpenWindowsAutomatically = false
        config.userContentController.addUserScript(WKUserScript(
            source: "globalThis.pmDuckCompact = \(compact ? "true" : "false")",
            injectionTime: .atDocumentStart, forMainFrameOnly: true))
        let view = WKWebView(frame: .zero, configuration: config)
        web = view
        view.navigationDelegate = self
        view.allowsLinkPreview = false
        view.underPageBackgroundColor = .clear
        #if os(macOS)
        // The macOS WebKit background is independent of the DOM canvas.
        // Probe both KVC setter spellings before touching this optional preference.
        if compact && (view.responds(to: NSSelectorFromString("setDrawsBackground:")) ||
                       view.responds(to: NSSelectorFromString("_setDrawsBackground:"))) {
            view.setValue(false, forKey: "drawsBackground")
        }
        #else
        view.isOpaque = false
        view.backgroundColor = .clear
        view.isUserInteractionEnabled = false
        // Only the artwork goes under the notch and Home indicator. SwiftUI
        // lays out the native controls inside the device's safe area.
        view.scrollView.contentInsetAdjustmentBehavior = .never
        view.scrollView.isScrollEnabled = false
        view.scrollView.backgroundColor = .clear
        #endif
        if let markup = Self.markup { view.loadHTMLString(markup, baseURL: nil) }
        return view
    }

    func update(russian: Bool, reduced: Bool, sample: @escaping @MainActor () -> DuckFrame, onFailure: @escaping () -> Void) {
        if self.russian != russian || self.reduced != reduced { last = nil }
        self.russian = russian; self.reduced = reduced
        self.sample = sample; self.onFailure = onFailure
        guard !running else { return }
        guard Self.markup != nil else { DispatchQueue.main.async { onFailure() }; return }
        running = true
        pace(slow: false)
    }
    private func pace(slow: Bool) {
        guard tick == nil || slowTimer != slow else { return }
        tick?.invalidate()
        slowTimer = slow
        let timer = Timer(timeInterval: slow ? 0.14 : (1.0 / 24), repeats: true) { [weak self] timer in
            MainActor.assumeIsolated {
                guard let self else { timer.invalidate(); return }
                self.refresh()
            }
        }
        timer.tolerance = slow ? 0.021 : 0.008
        RunLoop.main.add(timer, forMode: .common)
        tick = timer
    }
    private func refresh() {
        guard let web, let sample, loaded, !writing else { return }
        #if os(macOS)
        let offscreen = web.isHiddenOrHasHiddenAncestor || web.window?.isVisible != true || web.window?.isMiniaturized == true
        #else
        let offscreen = web.window == nil || web.window?.windowScene?.activationState != .foregroundActive
        #endif
        if offscreen && hidden { return }
        let value = offscreen ? DuckFrame() : sample()
        guard value.valid else { return }
        let now = ProcessInfo.processInfo.systemUptime
        // Let the tuck-in animation settle, then retain the final frame. The
        // pointer/voice readback still wakes it without an input permission.
        if !offscreen && value.mood == .sleeping &&
            (compact || reduced || ProcessInfo.processInfo.isLowPowerModeEnabled) {
            if sleepSince == nil { sleepSince = now }
        } else { sleepSince = nil }
        let nextParked = sleepSince.map { now - $0 > 3.2 } ?? false
        pace(slow: offscreen || nextParked)
        if parked && nextParked && !hidden && last?.hat == value.hat { return }
        let motion = offscreen || nextParked ? nil : stride?()
        guard last != value || motion != lastStride || offscreen != hidden || nextParked != parked else { return }
        lastStride = motion
        hidden = offscreen
        parked = nextParked
        let paused = offscreen || nextParked
        last = value
        guard let data = try? JSONEncoder().encode(value), let json = String(data: data, encoding: .utf8) else { return }
        // Only validated numbers, booleans and the closed mood enum cross this boundary.
        let script = "window.PMDuck.receive(Object.assign(\(json),{russian:\(russian),reduced:\(reduced),paused:\(paused)\(motion?.fields ?? "")}))"
        writing = true
        web.evaluateJavaScript(script) { [weak self] _, error in
            guard let self else { return }
            self.writing = false
            if error != nil && self.running { self.fail() }
        }
    }

    private func fail() {
        guard running else { return }
        stop()
        onFailure?()
    }
    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        loaded = true; last = nil; sleepSince = nil; hidden = false; parked = false; refresh()
    }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { fail() }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) { fail() }
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        guard running, failures < 1, let markup = Self.markup else { fail(); return }
        failures += 1; loaded = false; writing = false
        webView.loadHTMLString(markup, baseURL: nil)
    }
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        let local = action.request.url?.absoluteString == "about:blank" && action.targetFrame?.isMainFrame == true
        decisionHandler(local ? .allow : .cancel)
    }
    func stop() {
        running = false; loaded = false; tick?.invalidate(); tick = nil; sample = nil; stride = nil
        web?.navigationDelegate = nil; web?.stopLoading()
    }
    deinit { tick?.invalidate() }
}

#if os(macOS)
private typealias DuckRepresentable = NSViewRepresentable
#else
private typealias DuckRepresentable = UIViewRepresentable
#endif

private struct DuckWebSurface: DuckRepresentable {
    let compact: Bool
    let russian: Bool
    let sample: @MainActor () -> DuckFrame
    let failure: () -> Void
    @Environment(\.accessibilityReduceMotion) private var reduced
    func makeCoordinator() -> DuckWebDriver { DuckWebDriver() }
    #if os(macOS)
    func makeNSView(context: Context) -> WKWebView { context.coordinator.make(compact: compact) }
    func updateNSView(_ view: WKWebView, context: Context) {
        context.coordinator.update(russian: russian, reduced: reduced, sample: sample, onFailure: failure)
    }
    static func dismantleNSView(_ view: WKWebView, coordinator: DuckWebDriver) { coordinator.stop() }
    #else
    func makeUIView(context: Context) -> WKWebView { context.coordinator.make(compact: compact) }
    func updateUIView(_ view: WKWebView, context: Context) {
        context.coordinator.update(russian: russian, reduced: reduced, sample: sample, onFailure: failure)
    }
    static func dismantleUIView(_ view: WKWebView, coordinator: DuckWebDriver) { coordinator.stop() }
    #endif
}

struct DuckSurface: View {
    let compact: Bool
    let russian: Bool
    let sample: @MainActor () -> DuckFrame
    @State private var fallback = false
    var body: some View {
        Group {
            if fallback {
                Text("🦆").font(.system(size: compact ? 48 : 96))
            } else {
                DuckWebSurface(compact: compact, russian: russian, sample: sample, failure: { fallback = true })
                    .allowsHitTesting(false).accessibilityHidden(true)
            }
        }
    }
}

/// Never opens a microphone, contacts a provider or reads a chat by itself.
@MainActor
final class DuckVoice: NSObject, AVSpeechSynthesizerDelegate {
    private var speech: AVSpeechSynthesizer?
    private var sound: AVAudioPlayer?
    private var generation = UUID()
    private var lastWord: TimeInterval = 0
    private var started: TimeInterval = 0
    private var pending: Task<Void, Never>?
    private var utterance: AVSpeechUtterance?
    var speaking: Bool { speech?.isSpeaking == true }
    var audible: Bool { speaking || sound?.isPlaying == true }
    var level: Double {
        let now = ProcessInfo.processInfo.systemUptime
        if let sound, sound.isPlaying {
            sound.updateMeters()
            return min(1, pow(10, Double(sound.peakPower(forChannel: 0)) / 20) * 3)
        }
        guard speaking else { return 0 }
        return min(1, (now - lastWord < 0.18 ? 0.62 : 0.25) + 0.23 * sin((now-started)*29))
    }
    func stop() {
        generation = UUID(); pending?.cancel(); pending = nil
        utterance = nil
        if speech?.isSpeaking == true { speech?.stopSpeaking(at: .immediate) }
        sound?.stop()
    }

    func play(_ mood: DuckMood, mode: DuckSound, russian: Bool, reply: String? = nil) {
        stop()
        guard mode != .silent else { return }
        let current = generation
        let text: String
        if let reply, !reply.isEmpty { text = String(reply.prefix(1200)) }
        else {
            switch mood {
            case .night: text = russian ? "Брат… Мы же договорились спать." : "Bro, we agreed to go to bed."
            case .sleeping: text = russian ? "Спокойной ночи." : "Good night."
            case .waiting: text = russian ? "Нужен твой ответ." : "I need your input."
            case .error, .limit: text = russian ? "Загляни в чат." : "Please check the chat."
            case .idle: text = russian ? "Я тут." : "I'm here."
            default: text = russian ? "Ответ готов." : "Your reply is ready."
            }
        }
        pending = Task { [weak self] in
            if mood == .night { try? await Task.sleep(for: .milliseconds(2460)) }
            guard let self, !Task.isCancelled, generation == current else { return }
            if mode == .chirp {
                guard let file = Bundle.main.url(forResource: "duck-chirp", withExtension: "wav"),
                      let audio = try? AVAudioPlayer(contentsOf: file) else { return }
                audio.enableRate = true; audio.rate = mood == .night || mood == .sleeping ? 0.77 : 1
                audio.volume = mood == .night ? 0.24 : 0.46; audio.isMeteringEnabled = true
                sound = audio; audio.play()
            } else {
                let speaker = speech ?? AVSpeechSynthesizer()
                speech = speaker; speaker.delegate = self
                let item = AVSpeechUtterance(string: text)
                item.voice = AVSpeechSynthesisVoice(language: russian ? "ru-RU" : "en-US")
                item.volume = mood == .night ? 0.37 : 0.75
                item.rate = mood == .night ? 0.42 : 0.50
                started = ProcessInfo.processInfo.systemUptime; utterance = item
                speaker.speak(item)
            }
        }
    }
    nonisolated func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, willSpeakRangeOfSpeechString range: NSRange,
                                       utterance: AVSpeechUtterance) {
        Task { @MainActor [weak self] in
            guard self?.utterance === utterance else { return }
            self?.lastWord = ProcessInfo.processInfo.systemUptime
        }
    }
}
