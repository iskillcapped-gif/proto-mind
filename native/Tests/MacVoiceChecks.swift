import AppKit

@MainActor
private final class FixtureSpeaker: MacVoiceSpeaking {
    var utterances: [String] = []
    var identifier: String?
    var completion: (() -> Void)?
    var stops = 0

    func speak(_ text: String, locale: Locale, identifier: String?, finished: @escaping () -> Void) throws {
        self.identifier = identifier
        utterances.append(text)
        completion = finished
    }

    func stop() { stops += 1; completion = nil }
}

extension NativeChecks {
    @MainActor
    static func localTaskCommands(project: URL, python: URL, root: URL) async throws {
        let state = root.appendingPathComponent("local-voice-control")
        let suite = "local-control." + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let input = FixtureDictationSpeech(), output = FixtureSpeaker()
        let engine = MacVoiceConversation(speech: input, speaker: output, quietPeriod: .milliseconds(100))
        let app = AppModel(configuration: LaunchConfiguration(projectRoot: project, python: python, stateDirectory: state),
                           uiDefaults: defaults, macVoice: engine)
        defer { app.shutdown() }
        await app.start()
        app.setProvider("codex")
        app.cloudConsent = true
        app.setAutoSkillsEnabled(false)
        app.setComposer("Text draft")
        let id = app.selectedID!
        let voice = app.liveVoice
        voice.setAllowsInterruption(false)
        voice.setMode(.mac)
        try check(SpokenTaskCommand.parse("Останови текущую задачу!") == .stop &&
                  SpokenTaskCommand.parse("Task status?") == .status &&
                  SpokenTaskCommand.parse("Зупини завдання.") == .stop &&
                  SpokenTaskCommand.parse("не останови задачу") == nil &&
                  SpokenTaskCommand.parse("stop") == nil,
                  "Only exact task commands are shortcuts. Stop alone never cancels a task")
        await voice.start(app: app)
        input.onText?("First task", true)
        try await awaitVoiceCondition { app.executions[id]?.updateTarget != nil && voice.micListening }
        try check(engine.working && app.composer == "Text draft", "A long voice turn listens for corrections without consuming the editor")
        input.onText?("Статус задачи?", true)
        try check(engine.phase == .speaking && app.messages.count == 1 && output.utterances.count == 1,
                  "Spoken status uses local task state without contacting the model")
        output.completion?()
        try await awaitVoiceCondition { voice.micListening }
        input.onText?("Include pricing", true)
        try await awaitVoiceCondition { app.messages.first?.taskUpdates?.first?.state == .accepted }
        try check(engine.phase == .speaking && app.messages.first?.taskUpdates?.first?.text == "Include pricing",
                  "An actual correction reaches the active provider through the voice channel")
        output.completion?()
        try await awaitVoiceCondition { voice.micListening }
        let finished = state.appendingPathComponent("finish-steering-" + id.uuidString.lowercased())
        input.onText?("Late correction", false)
        try Data().write(to: finished)
        try await awaitVoiceCondition { !app.isRunning(id) }
        input.onText?("Late correction", true)
        try check(app.messages.filter({ $0.role == "user" }).count == 1 && !app.isRunning(id),
                  "Finishing during dictation cannot convert a late correction into a new task")
        output.completion?()
        try await awaitVoiceCondition { output.utterances.last?.contains("Include pricing") == true }
        try check(engine.phase == .speaking, "A reply arriving during a spoken correction is kept and read back")
        voice.stop()
        try FileManager.default.removeItem(at: finished)
        _ = try await app.sendExternalTaskMessage("Second task", id: id)
        try await awaitVoiceCondition { app.executions[id]?.updateTarget != nil }
        voice.setSendMode(.manual)
        await voice.start(app: app)
        input.onText?("Stop the task.", true)
        try check(engine.phase == .review && app.isRunning(id), "Attach to a running task without bypassing manual confirmation")
        engine.send()
        try await awaitVoiceCondition { !app.isRunning(id) && engine.phase == .speaking }
        try check(voice.inCall && app.composer == "Text draft" && app.messages.filter({ $0.role == "user" }).count == 2,
                  "An explicit task stop leaves the conversation and unsent draft intact")
    }

    @MainActor
    static func macVoiceIntegration(fixture: URL, python: URL, root: URL) async throws {
        let state = root.appendingPathComponent("mac-voice")
        let suite = "mac-voice." + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let input = FixtureDictationSpeech(), output = FixtureSpeaker()
        let engine = MacVoiceConversation(speech: input, speaker: output, quietPeriod: .milliseconds(80))
        let configuration = LaunchConfiguration(projectRoot: fixture, python: python, stateDirectory: state)
        let desktop = DesktopPresentation(stateDirectory: state, defaults: defaults, presentsWindows: false, pointerLocation: nil)
        let app = AppModel(configuration: configuration, uiDefaults: defaults, macVoice: engine, desktop: desktop)
        let workspace = NSWindow(contentRect: NSRect(x: 50, y: 70, width: 940, height: 660),
                                 styleMask: [.titled, .closable, .resizable], backing: .buffered, defer: false)
        workspace.isReleasedWhenClosed = false
        desktop.attach(window: workspace, app: app)
        defer { app.shutdown(); workspace.close() }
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
        try check(voice.allowsInterruption && voice.liveSpeaker == .marin, "Fresh profiles allow interruptions and retain Live's default speaker")
        voice.setAllowsInterruption(false)
        await voice.start(app: app)
        try check(voice.micListening && input.starts == 1 && engine.automatic && voice.connected,
                  "Mac voice uses the selected local provider without a Live session")
        let generation = voice.generation
        app.showLiveVoice = true
        desktop.voicePanel?.performMiniaturize(nil)
        let core = desktop.corePanel
        let frame = workspace.frame
        core?.setFrameOrigin(NSPoint(x: 120, y: 230))
        desktop.coreMoved()
        try check(desktop.voiceFolded && core != nil && !app.showLiveVoice && frame == workspace.frame
                  && !desktop.enabled && voice.orbState == .listening,
                  "Minimizing voice in classic mode borrows a movable core without moving the main window")
        desktop.toggleWorkspace()
        try check(app.showLiveVoice && !desktop.voiceFolded && voice.generation == generation && input.starts == 1,
                  "The temporary orb restores the same session without a second microphone start")
        desktop.enable(animated: false)
        desktop.collapse(animated: false)
        let position = core?.frame
        desktop.voicePanel?.performClose(nil)
        try check(desktop.voiceFolded && !desktop.expanded && desktop.corePanel === core && position == core?.frame,
                  "Folding an active call replaces the existing cube in its exact position")
        voice.setMode(.live)
        try check(voice.mode == .mac, "Changing providers cannot turn an active Mac session into a billed call")
        let first = input.onText
        first?("do not send", false)
        voice.toggleMute()
        try check(desktop.voiceFolded && voice.orbState == .muted && !voice.micListening,
                  "Mute while folded updates the orb and stops listening")
        desktop.openVoice()
        try check(app.showLiveVoice && voice.generation == generation && voice.muted && !desktop.expanded,
                  "Voice expands independently of the workspace and stays muted")
        desktop.restoreWindow()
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
        app.showLiveVoice = false
        voice.stop()
        try check(!desktop.voiceFolded && !app.showLiveVoice && !desktop.enabled, "Hangup retires the temporary voice core")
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
        try playbackTranscriptChecks()
        try playbackInputChecks()
        try await macVoiceInterruptions(fixture: fixture, python: python, root: root)
    }

    private static func playbackTranscriptChecks() throws {
        var echo = PlaybackTranscript(reply: "Всё уже готово. Можно открывать второй файл!")
        try check(echo.userText("УЖЕ готово, можно открывать", final: false) == nil
                  && echo.userText("все уже ГОТОВО", final: true) == nil,
                  "Partial, middle and final speaker echoes are rejected regardless of case and punctuation")
        try check(echo.userText("Уже готово. Подожди!", final: false) == "Подожди!"
                  && echo.userText("Уже готово, подожди, мне нужен первый.", final: true) == "подожди, мне нужен первый.",
                  "The first words and original punctuation of a correction survive cumulative playback")
        var shared = PlaybackTranscript(reply: "I can show a summary.")
        try check(shared.userText("I want the whole report", final: false) == "I want the whole report",
                  "A single common word is not stripped as echoed speech")
        var tail = PlaybackTranscript(reply: "Зачекай, будь ласка.")
        let end = ContinuousClock.now
        tail.finished(now: end)
        try check(tail.userText("Зачекай", final: false, now: end + .milliseconds(100)) == nil,
                  "A trailing fragment is still echo just after playback ends")
        var repeated = PlaybackTranscript(reply: "Зачекай, будь ласка.")
        repeated.finished(now: end)
        try check(repeated.userText("Зачекай", final: true, now: end + .seconds(2)) == "Зачекай",
                  "The user can deliberately repeat a phrase after the reply")
        try check(PlaybackTranscript.onlyStopsPlayback("Стоп!") && PlaybackTranscript.onlyStopsPlayback("Подожди…")
                  && PlaybackTranscript.onlyStopsPlayback("Wait!") && PlaybackTranscript.onlyStopsPlayback("Зачекай")
                  && !PlaybackTranscript.onlyStopsPlayback("Нет") && !PlaybackTranscript.onlyStopsPlayback("Стоп, прочитай другое."),
                  "A standalone playback control differs from a correction")
        var spokenNumbers = PlaybackTranscript(reply: "Я нашёл двадцать две ошибки в третьей таблице. Давай их исправим.")
        let numeric = "Я нашел 22 ошибки в третьей таблице давай исправим"
        try check(spokenNumbers.userText("Я нашел 22 оши", final: false) == nil && !spokenNumbers.tentative
                  && spokenNumbers.userText(numeric, final: true) == nil
                  && spokenNumbers.userText(numeric + " А теперь проверь вторую.", final: false) == "А теперь проверь вторую.",
                  "Speech's numeric spelling, an unfinished word and a missing pronoun cannot resubmit the synthesized answer")
        var number = PlaybackTranscript(reply: "We have 3 tasks.", locale: Locale(identifier: "en-US"))
        try check(number.userText("We have three tasks", final: true) == nil, "Number spelling follows the active speech language")
        var novel = PlaybackTranscript(reply: "Я готовлю новый план.")
        try check(novel.userText("Пятница", final: false) == nil && novel.tentative
                  && novel.userText("Пятница", final: false, settled: true) == "Пятница",
                  "An unfamiliar single word can cut in after a short settling period")
        var mixed = PlaybackTranscript(reply: "Сегодня у нас три задачи. Начнём с проверки документов.")
        try check(mixed.userText("Сегодня три задачи проверки документов", final: true) == nil
                  && mixed.needsReview("100 проверки") && mixed.needsReview("100.")
                  && !mixed.needsReview("100 евро на поездку"),
                  "Gaps in overlapping speech and ambiguous numbers do not trigger an automatic turn")
    }

    private static func playbackInputChecks() throws {
        let gate = PlaybackInputGate()
        let chunk = Data(repeating: 7, count: 960), loud = Data(repeating: 15, count: 960)
        var delivered = Data()
        for _ in 0..<3 { gate.feed(loud, level: 0.71) { delivered.append($0) } }
        try check(delivered == loud + loud + loud && !gate.active,
                  "The input gate passes ordinary microphone input byte-for-byte")
        delivered = Data()
        gate.beginPlayback()
        for _ in 0..<20 { gate.feed(chunk, level: 0.26) { delivered.append($0) } }
        try check(delivered == Data(count: 14 * 960), "Only a 120 ms lead-in stays buffered while quiet playback is gated")
        gate.feed(loud, level: 0.70) { delivered.append($0) }
        try check(delivered == Data(count: 14 * 960) + Data(repeating: 7, count: 6 * 960) + loud,
                  "Onset passes the original quiet consonants once before the first voiced frame")
        delivered = Data()
        for _ in 0..<20 { gate.feed(chunk, level: 0.1) { delivered.append($0) } }
        gate.reset()
        delivered = Data()
        gate.feed(loud, level: 0.1) { delivered.append($0) }
        try check(delivered == loud && !gate.active, "Reset discards the buffered tail and never gates a later call")
    }

    @MainActor private static func macVoiceInterruptions(fixture: URL, python: URL, root: URL) async throws {
        let state = root.appendingPathComponent("mac-interrupt")
        let suite = "interrupt." + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let input = FixtureDictationSpeech(), output = FixtureSpeaker()
        let engine = MacVoiceConversation(speech: input, speaker: output, quietPeriod: .milliseconds(90))
        let app = AppModel(configuration: LaunchConfiguration(projectRoot: fixture, python: python, stateDirectory: state),
                           uiDefaults: defaults, macVoice: engine)
        defer { app.shutdown() }
        await app.start()
        app.setProvider("mock")
        let voice = app.liveVoice
        let ru = Locale(identifier: "ru-RU"), en = Locale(identifier: "en-US")
        voice.setSpeaker("old-selection")
        voice.setSpeaker("voice-ru", for: ru)
        voice.setSpeaker(nil, for: en)
        voice.setLiveSpeaker(.cedar)
        voice.setCommandModel(.astra)
        voice.setAllowsInterruption(false)
        let restart = LiveVoiceModel(stateDirectory: state, defaults: defaults)
        defer { restart.shutdown() }
        try check(restart.liveSpeaker == .cedar && restart.commandModel == .astra && !restart.allowsInterruption
                  && restart.speakerID(for: ru) == "voice-ru" && restart.speakerID(for: en) == nil
                  && restart.speakerID(for: Locale(identifier: "uk-UA")) == "old-selection",
                  "Live, per-language Mac voices, explicit default and interrupt preferences persist separately")
        try check(LiveSpeaker.allCases.count == 38 && Set(VoiceChoice.live.map(\.id)).count == 38
                  && LiveSpeaker.allCases.allSatisfy {
                    LiveVoiceProtocol.start(context: "test", voice: $0, commandModel: .sol)["session"]["audio"]["output"]["voice"].text == $0.rawValue
                  }, "Each built-in Live speaker maps to its session.start ID without opening a paid session")
        let previewOutput = FixtureSpeaker()
        let reader = ResponseReader(output: previewOutput)
        reader.preview(app: app)
        let previousPreview = previewOutput.completion
        reader.stopPreview()
        reader.preview(app: app)
        previousPreview?()
        try check(reader.previewing && previewOutput.identifier == "voice-ru" && !voice.inCall && input.starts == 0
                  && app.selected?.messages.isEmpty == true, "Voice preview uses local output only and ignores stale completions")
        previewOutput.completion?()
        try check(!reader.previewing, "Preview completion resets the listen button")
        reader.preview(app: app, speakerID: "alternative")
        let old = previewOutput.completion
        reader.preview(app: app, speakerID: "")
        old?()
        try check(previewOutput.identifier == nil && reader.previewSpeaker == "" && reader.previewing &&
                  voice.speakerID(for: app.dictation.language.locale) == "voice-ru",
                  "Auditioning another speaker and the system default never changes the saved voice")
        reader.preview(app: app, speakerID: "")
        try check(!reader.previewing && reader.previewSpeaker == nil, "A second click on the same preview stops playback")

        voice.setAllowsInterruption(true)
        await voice.start(app: app)
        voice.setLiveSpeaker(.ash)
        voice.setCommandModel(.sol)
        voice.setAllowsInterruption(false)
        voice.setSpeaker("new", for: ru)
        try check(voice.liveSpeaker == .cedar && voice.commandModel == .astra && voice.allowsInterruption && voice.speakerID(for: ru) == "voice-ru",
                  "Speaker, command model and interruption changes cannot retarget a running call")
        input.onText?("First question", true)
        try await awaitVoiceCondition { engine.monitoringReply }
        let firstReply = output.completion, monitor = input.onText, starts = input.starts
        let spoken = output.utterances.last ?? ""
        let stops = output.stops
        input.onLevel?(0.96)
        monitor?(spoken, false)
        try await Task.sleep(for: .milliseconds(130))
        try check(voice.micListening && engine.phase == .speaking && engine.transcript.isEmpty
                  && input.finishes == 0 && output.identifier == "voice-ru" && output.stops == stops,
                  "Loud sound and a recognized copy of the answer never interrupt or enqueue another request")
        monitor?(spoken + " Подожди!", false)
        try check(output.stops == stops + 1 && engine.phase == .listening && engine.transcript == "Подожди!"
                  && voice.micListening && starts == input.starts, "A correction immediately stops speech without restarting capture")
        monitor?(spoken + " Подожди, включи в план вторник.", false)
        try await awaitVoiceCondition { engine.phase == .finishing }
        monitor?(spoken + " Подожди, включи в план вторник.", true)
        monitor?("wrong duplicate", true)
        try await awaitVoiceCondition { engine.monitoringReply }
        firstReply?()
        try check(engine.phase == .speaking && output.utterances.count == 2 &&
                  app.selected?.messages.filter { $0.role == "user" }.map(\.text) == ["First question", "Подожди, включи в план вторник."],
                  "A correction reaches the chat once, without playback or a stale completion cutting off the next reply")
        let beforeMute = input.onText
        voice.toggleMute()
        beforeMute?("ignored while muted", true)
        try check(!engine.monitoringReply && !voice.micListening && engine.phase == .speaking && engine.transcript.isEmpty,
                  "Mute closes the interruption capture but keeps the reply playing")
        voice.toggleMute()
        try await awaitVoiceCondition { engine.monitoringReply }
        let sessionEnd = input.onText
        let priorStarts = input.starts
        sessionEnd?(output.utterances.last!, true)
        try await awaitVoiceCondition { engine.monitoringReply && input.starts > priorStarts }
        sessionEnd?("late result", true)
        try check(engine.phase == .speaking && engine.transcript.isEmpty && output.utterances.count == 2,
                  "An echo-only final renews listening during a long reply and ignores the previous recognizer")
        input.onText?("Стоп!", true)
        try await awaitVoiceCondition { engine.phase == .listening }
        try check(output.utterances.count == 2 && app.selected?.messages.filter { $0.role == "user" }.count == 2,
                  "A standalone stop during playback is local and does not spend another turn")
        input.onText?("Numeric interruption check", true)
        try await awaitVoiceCondition { engine.monitoringReply }
        input.onText?("100", false)
        try await awaitVoiceCondition { engine.phase == .finishing }
        input.onText?("100.", true)
        try check(engine.phase == .review && engine.transcript == "100." && output.utterances.count == 3,
                  "A possible misheard stop remains visible for review even after an automatic pause")
        engine.discard()
        try await awaitVoiceCondition { engine.phase == .listening }
        input.onText?("Check the output", true)
        try await awaitVoiceCondition { engine.monitoringReply }
        let heard = input.onText
        let answer = output.utterances.last!
        heard?("Distinct words", false)
        heard?(answer, false)
        try await Task.sleep(for: .milliseconds(150))
        try check(engine.transcript.isEmpty && engine.phase == .listening && output.utterances.count == 4,
                  "When the recognizer retracts a partial as playback the old pause timer cannot send it")
        voice.stop()

        voice.setSendMode(.manual)
        await voice.start(app: app)
        input.onText?("manual question", true)
        engine.send()
        try await awaitVoiceCondition { engine.monitoringReply }
        input.onText?("Please show Thursday instead", true)
        try check(engine.phase == .review && engine.transcript == "Please show Thursday instead" && output.utterances.count == 5,
                  "Interrupting in a manual chat still requires confirmation")
        engine.send()
        try await awaitVoiceCondition { engine.monitoringReply }
        input.onFailure?("test failure")
        try check(engine.phase == .speaking && !voice.micListening && voice.error == nil,
                  "An unavailable interruption microphone preserves playback and manual interruption")
        output.completion?()
        try await awaitVoiceCondition { engine.phase == .listening }
        input.onText?("finish naturally", true)
        engine.send()
        try await awaitVoiceCondition { engine.monitoringReply }
        let activeCount = input.starts
        output.completion?()
        try check(engine.phase == .listening && voice.micListening && activeCount == input.starts,
                  "Natural completion continues to listen without an audio device restart")
        let previous = input.onText
        voice.stop()
        previous?("old voice", true)
        try check(!voice.inCall && !engine.monitoringReply && engine.transcript.isEmpty && voice.outputLevel == 0,
                  "Hangup disarms playback and capture together")
        await voice.start(app: app)
        var arming: CheckedContinuation<Void, Never>?
        input.startHook = { await withCheckedContinuation { arming = $0 } }
        input.onText?("pause capture startup", true)
        engine.send()
        try await awaitVoiceCondition { arming != nil }
        let pending = input.onText
        let played = output.completion
        voice.stop()
        input.startHook = nil
        arming?.resume()
        await Task.yield()
        pending?("stale interrupted turn", true)
        played?()
        try check(!voice.inCall && !engine.armingMicrophone && !engine.monitoringReply && engine.phase == .idle,
                  "Hangup while arming cannot reopen the microphone or submit an old utterance")
    }
}
