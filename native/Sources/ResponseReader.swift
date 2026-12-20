import SwiftUI
import NaturalLanguage

/// One Mac synthesizer for all chat surfaces. A reply is a text snapshot, never
/// a new turn, and the player has no provider, microphone or history dependency.
@MainActor
final class ResponseReader: ObservableObject {
    struct Target: Equatable {
        let chat: UUID
        let message: UUID
    }
    @Published private(set) var current: Target?
    @Published private(set) var issue: String?
    @Published private(set) var previewing = false
    private(set) var previewSpeaker: String?
    let livePreview = LiveVoicePreview()
    private let output: MacVoiceSpeaking
    private var token = UUID()
    private var parts: [String] = []
    private var index = 0
    private var locale = Locale.current
    private var speaker: String?

    private var envelope = (stamp: -100.0, strength: 0.0)
    var duckLevel: Double {
        guard current != nil else { return 0 }
        let elapsed = ProcessInfo.processInfo.systemUptime - envelope.stamp
        return envelope.strength * max(0, 1 - max(0, elapsed - 0.07) * 5)
    }
    init(output: MacVoiceSpeaking? = nil) {
        self.output = output ?? MacSpeechOutput()
        (self.output as? MacSpeechOutput)?.onWord = { [weak self] length in
            self?.envelope = (ProcessInfo.processInfo.systemUptime, min(1, 0.25 + Double(length) * 0.08))
        }
    }

    static func language(_ text: String, fallback: Locale) -> Locale {
        let sample = String(text.prefix(1200))
        guard sample.filter(\.isLetter).count >= 10 else { return fallback }
        let recognizer = NLLanguageRecognizer()
        recognizer.processString(sample)
        guard let best = recognizer.languageHypotheses(withMaximum: 1).first, best.value >= 0.55 else { return fallback }
        let locales: [NLLanguage: String] = [.russian: "ru-RU", .ukrainian: "uk-UA", .english: "en-US"]
        guard let id = locales[best.key], Locale(identifier: id).language.languageCode != fallback.language.languageCode else {
            return fallback
        }
        return Locale(identifier: id)
    }

    /// Split long replies at a natural boundary without dropping the tail.
    static func segments(_ text: String) -> [String] {
        var remaining = text[...], result: [String] = []
        while !remaining.isEmpty {
            let next = remaining.prefix(1200)
            var end = next.endIndex
            if end != remaining.endIndex {
                let tail = next.suffix(600)
                if let boundary = tail.lastIndex(where: { ".?!…\n".contains($0) }) ?? tail.lastIndex(where: \.isWhitespace) {
                    end = next.index(after: boundary)
                }
            }
            let part = remaining[..<end]
            if part.contains(where: { !$0.isWhitespace }) { result.append(String(part)) }
            remaining = remaining[end...]
        }
        return result
    }

    func toggle(_ target: Target, text: String, app: AppModel) {
        let stopping = current == target
        stop()
        guard !stopping else { return }
        guard !app.liveVoice.inCall, !app.dictation.active, !app.showMe.capturingAudio else {
            issue = L10n.pick("Сначала завершите запись или голосовой разговор.", "Finish recording or end the voice call first.")
            return
        }
        let body = MacVoiceConversation.readingText(text)
        parts = Self.segments(body)
        locale = Self.language(body, fallback: app.dictation.language.locale)
        speaker = app.liveVoice.speakerID(for: locale)
        current = target
        advance()
    }

    /// Audition the exact local voice without creating a message or opening the microphone.
    func preview(app: AppModel) {
        preview(app: app, speakerID: app.liveVoice.speakerID(for: app.dictation.language.locale) ?? "")
    }

    func preview(app: AppModel, speakerID: String) {
        let wasPreviewing = previewing && previewSpeaker == speakerID
        stop()
        guard !wasPreviewing, !app.liveVoice.inCall, !app.dictation.active, !app.showMe.capturingAudio else { return }
        let id = UUID()
        token = id
        let language = app.dictation.language.locale
        let text: String
        switch language.language.languageCode?.identifier {
        case "ru": text = "Привет! Я на связи. С чего начнём?"
        case "uk": text = "Привіт! Я на зв’язку. З чого почнемо?"
        default: text = "Hi, I'm here. Where should we start?"
        }
        previewSpeaker = speakerID
        previewing = true
        do {
            try output.speak(text, locale: language, identifier: speakerID.isEmpty ? nil : speakerID) { [weak self] in
                guard let self, self.token == id else { return }
                self.previewSpeaker = nil
                self.previewing = false
            }
        } catch { stop(); issue = error.localizedDescription }
    }

    func stopPreview() {
        if previewing { stop() }
    }

    private func advance() {
        guard current != nil, parts.indices.contains(index) else { stop(); return }
        let id = UUID()
        token = id
        let next = parts[index]
        index += 1
        do {
            try output.speak(next, locale: locale, identifier: speaker) { [weak self] in
                guard let self, self.token == id else { return }
                self.advance()
            }
        } catch {
            stop()
            issue = error.localizedDescription
        }
    }

    func stop() {
        token = UUID()
        if livePreview.current != nil || livePreview.issue != nil { livePreview.stop() }
        previewSpeaker = nil
        if current != nil || previewing { current = nil; previewing = false; output.stop() }
        parts = []
        index = 0
        if issue != nil { issue = nil }
    }
}

struct ReadResponseButton: View {
    let app: AppModel
    @ObservedObject var reader: ResponseReader
    let chatID: UUID
    let messageID: UUID
    let text: String

    var body: some View {
        let target = ResponseReader.Target(chat: chatID, message: messageID)
        let playing = reader.current == target
        let label = playing ? L10n.pick("Остановить чтение", "Stop reading") : L10n.pick("Прочитать вслух", "Read aloud")
        Button { reader.toggle(target, text: text, app: app) } label: {
            Image(systemName: playing ? "stop.circle.fill" : "speaker.wave.2")
                .foregroundStyle(playing ? PanelDesign.tint : .secondary)
                .frame(width: 24, height: 24).contentShape(Rectangle())
        }.help(label).accessibilityLabel(label).disabled(text.isEmpty)
    }
}

/// Always reachable even if the user scrolled away or closed the answer tab.
struct ResponseReaderStatus: View {
    @ObservedObject var reader: ResponseReader
    var body: some View {
        if reader.current != nil || reader.issue != nil {
            Button { reader.stop() } label: {
                HStack(spacing: 8) {
                    Image(systemName: reader.issue == nil ? "waveform" : "exclamationmark.circle")
                    Text(reader.issue ?? L10n.pick("Читаю ответ", "Reading aloud")).lineLimit(3)
                    Spacer(minLength: 2)
                    Image(systemName: reader.issue == nil ? "stop.circle.fill" : "xmark")
                }.font(.system(size: 12, weight: .medium)).padding(9)
                    .contentShape(Rectangle()).foregroundStyle(reader.issue == nil ? PanelDesign.tint : Color.orange)
            }.buttonStyle(.nativeHover).padding(.horizontal, 12).padding(.bottom, 4)
                .accessibilityHint(reader.issue == nil ? L10n.pick("Остановить чтение", "Stop reading") : L10n.pick("Закрыть", "Dismiss"))
        }
    }
}
