import Foundation

@MainActor
private final class FixtureSpeaker: MacVoiceSpeaking {
    var utterances: [String] = []
    var completion: (() -> Void)?
    var stops = 0

    func speak(_ text: String, locale: Locale, identifier: String?, finished: @escaping () -> Void) throws {
        utterances.append(text)
        completion = finished
    }

    func stop() { stops += 1; completion = nil }
}

extension NativeChecks {
    @MainActor
    static func macVoiceIntegration(fixture: URL, python: URL, root: URL) async throws {
        let state = root.appendingPathComponent("mac-voice")
        let suite = "mac-voice." + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let input = FixtureDictationSpeech(), output = FixtureSpeaker()
        let engine = MacVoiceConversation(speech: input, speaker: output, quietPeriod: .milliseconds(80))
        let configuration = LaunchConfiguration(projectRoot: fixture, python: python, stateDirectory: state)
        let app = AppModel(configuration: configuration, uiDefaults: defaults, macVoice: engine)
        defer { app.shutdown() }
        await app.start()
        app.setProvider("mock")
        app.setComposer("Do not send this draft")
        let voice = app.liveVoice
        try check(voice.mode == .mac && !voice.hasKey && !voice.inCall && input.starts == 0 && !app.cloudConsent,
                  "A fresh profile offers Mac voice without a key or microphone access at startup")
        try check(VoiceSendMode.standard.sendsAfterPause(fullAccess: false, api: false)
                  && !VoiceSendMode.standard.sendsAfterPause(fullAccess: true, api: false)
                  && !VoiceSendMode.standard.sendsAfterPause(fullAccess: false, api: true)
                  && VoiceSendMode.automatic.sendsAfterPause(fullAccess: true, api: true)
                  && !VoiceSendMode.manual.sendsAfterPause(fullAccess: false, api: false),
                  "The default asks before full access and metered API turns, with explicit overrides")
        voice.setMode(.live)
        try check(!voice.canStart(app: app), "GPT Live still requires a key and cloud consent")
        voice.setMode(.mac)
        app.setProvider("codex")
        try check(!voice.canStart(app: app), "Free speech does not grant cloud consent to the selected model")
        app.setProvider("mock")
        guard let id = app.selectedID else { throw NativeError.message("Missing voice fixture chat") }
        await voice.start(app: app)
        try check(voice.micListening && input.starts == 1 && engine.automatic && voice.connected,
                  "Mac voice uses the selected local provider without a Live session")
        voice.setMode(.live)
        try check(voice.mode == .mac, "Changing providers cannot turn an active Mac session into a billed call")
        let first = input.onText
        first?("do not send", false)
        voice.toggleMute()
        first?("too late", true)
        try await Task.sleep(for: .milliseconds(140))
        try check(engine.phase == .paused && engine.transcript.isEmpty && app.selected?.messages.isEmpty == true,
                  "Mute cancels the quiet timer and drops a late final transcript")
        voice.toggleMute()
        try await awaitVoiceCondition { voice.micListening }
        let current = input.onText
        current?("first draft", false)
        current?("final thought", false)
        try await awaitVoiceCondition { input.finishes == 1 }
        try check(!voice.micListening && engine.phase == .finishing, "Quiet speech closes capture and waits for the final recognition")
        current?("Say something short", true)
        current?("duplicated final", true)
        try await awaitVoiceCondition { engine.phase == .speaking || voice.error != nil }
        let messages = app.selected?.messages ?? []
        try check(messages.filter { $0.role == "user" }.map(\.text) == ["Say something short"] &&
                  output.utterances.count == 1 && !voice.micListening && voice.captions.count == 2,
                  "One finalized phrase produces one actual local turn and one spoken reply without hearing itself")
        try check(app.composer == "Do not send this draft" && !app.cloudConsent && !app.isRunning(id),
                  "Voice leaves the typed draft and cloud permissions unchanged")
        let finished = output.completion
        finished?()
        try await awaitVoiceCondition { voice.micListening }
        try check(input.starts == 3 && voice.inputLevel == 0, "After speaking, the microphone starts a new utterance")
        voice.stop()
        finished?()
        current?("late from the first call", true)
        try check(!voice.inCall && engine.phase == .idle && app.selected?.messages == messages,
                  "Hanging up suppresses late callbacks without repeating an accepted turn")
        voice.setSendMode(.manual)
        voice.setSpeaker("synthetic-voice")
        await voice.start(app: app)
        input.onText?("manual", false)
        try await Task.sleep(for: .milliseconds(135))
        try check(engine.phase == .listening && input.finishes == 1 && !engine.automatic,
                  "Manual speech tolerates a pause without submitting the transcript")
        input.onText?("manual review", true)
        try check(engine.phase == .review && engine.transcript == "manual review" && app.selected?.messages == messages,
                  "A system-finalized utterance still waits for a manual send")
        engine.send()
        try await awaitVoiceCondition { engine.phase == .speaking || voice.error != nil }
        try check(output.utterances.count == 2 && app.selected?.messages.last(where: { $0.role == "user" })?.text == "manual review",
                  "Review sends exactly the confirmed phrase")
        engine.skip()
        try await awaitVoiceCondition { voice.micListening }
        let late = input.onText
        let prior = app.selected?.messages
        app.newConversation()
        late?("old chat", true)
        try check(!voice.inCall && app.selectedID != id && app.selected?.messages.isEmpty == true &&
                  app.conversations.first(where: { $0.id == id })?.messages == prior,
                  "Switching chats ends a Mac session and a late utterance cannot jump to the new chat")
        app.setProvider("mock")
        await voice.start(app: app)
        app.conversations[app.conversations.firstIndex { $0.id == app.selectedID }!].model = "changed"
        input.onText?("wrong model", true)
        try check(!voice.inCall && voice.error != nil && app.selected?.messages.isEmpty == true,
                  "An in-flight change of model cancels the turn rather than routing it to a different model")
        let restart = LiveVoiceModel(stateDirectory: state, defaults: defaults)
        defer { restart.shutdown() }
        try check(restart.mode == .mac && restart.sendMode == .manual && restart.voiceIdentifier == "synthetic-voice"
                  && !restart.inCall && restart.captions.isEmpty, "Only voice preferences survive a restart")
        let ticks = String(repeating: "\u{60}", count: 3)
        let plain = MacVoiceConversation.speechText("## **Hello** [world](https://example.org)\n\(ticks)swift\nsecretCode\n\(ticks)\nNext")
        try check(plain.contains("Hello") && plain.contains("world") && plain.contains("Next") &&
                  !plain.contains("secretCode") && !plain.contains("https:") && !plain.contains("**"),
                  "Speech reads prose and avoids fenced source code, URLs and markdown punctuation")
    }
}
