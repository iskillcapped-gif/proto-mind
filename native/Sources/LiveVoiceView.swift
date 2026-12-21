import SwiftUI

extension AppModel {
    /// Every voice entry uses the same one-click path. An existing call only reveals its controls.
    func presentLiveVoice(openSettings: () -> Void) {
        if liveVoice.inCall {
            if showLiveVoice { desktop.setVoiceVisible(true, app: self) }
            else { showLiveVoice = true }
            return
        }
        dictation.stop()
        guard liveVoice.canStart(app: self) else {
            showLiveVoice = false
            settingsSection = .voice
            openSettings()
            return
        }
        showLiveVoice = true
        let chat = selectedID, mode = liveVoice.mode
        Task {
            guard showLiveVoice, liveVoice.mode == mode, mode != .mac || chat == selectedID else { return }
            await liveVoice.start(app: self)
        }
    }
}

struct LiveVoiceButton: View {
    @ObservedObject var app: AppModel
    @ObservedObject var voice: LiveVoiceModel
    private func openSettings() { app.openSettings() }

    var body: some View {
        Button { app.presentLiveVoice(openSettings: { openSettings() }) } label: {
            Image(systemName: voice.repliesMuted ? "speaker.slash.fill" : voice.inCall ? "waveform.circle.fill" : "waveform")
                .font(.system(size: 16, weight: .regular))
                .foregroundStyle(voice.repliesMuted ? Color.orange : voice.inCall ? NativeTheme.accent : .secondary)
                .frame(width: 28, height: 28)
        }.buttonStyle(.nativeHover)
            .contextMenu { LiveSoundOption(voice: voice) }
            .help(voice.repliesMuted ? voice.silentLabel : voice.connected ? L10n.text("Голосовой разговор подключён") : voice.inCall ? L10n.text("Подключение голосового разговора") : L10n.text("Поговорить с Proto-Mind"))
            .accessibilityLabel(L10n.text("Голос Proto-Mind"))
    }
}

extension LiveVoiceModel {
    var orbState: VoiceOrb.State {
        if error != nil { return .error }
        if !inCall { return .ready }
        if !connected { return .connecting }
        if mode == .live {
            return liveReplyPlaying ? .speaking : muted ? .muted : .listening
        }
        switch mac.phase {
        case .speaking: return .speaking
        case .waiting, .finishing: return .thinking
        case .paused: return .muted
        case .review: return .review
        case .listening: return .listening
        default: return .connecting
        }
    }

    var replySoundAction: String {
        repliesMuted ? L10n.pick("Включить звук ответов", "Unmute replies")
                     : L10n.pick("Выключить звук ответов", "Mute replies")
    }

    var replySoundOption: String {
        inCall ? L10n.pick("Ответы без звука", "Mute spoken replies")
               : L10n.pick("Следующий звонок без звука", "Mute replies for the next call")
    }

    var silentLabel: String {
        inCall ? L10n.pick("Ответы без звука", "Replies muted") : replySoundOption
    }

    var replySymbol: String { repliesMuted ? "speaker.slash.fill" : "speaker.wave.2.fill" }

    var muteAction: String {
        muted ? L10n.text("Включить микрофон") : L10n.pick("Выключить микрофон", "Mute microphone")
    }
}

/// A one-call choice, shared by the menu and settings. Toggling it never starts a call.
struct LiveSoundOption: View {
    @ObservedObject var voice: LiveVoiceModel
    var body: some View {
        if voice.mode == .live {
            Toggle(voice.replySoundOption, isOn: Binding(get: { voice.repliesMuted }, set: voice.setRepliesMuted))
                .disabled(voice.phase == .closing)
                .accessibilityIdentifier("voice.silentChoice")
        }
    }
}

struct LiveVoiceView: View {
    @ObservedObject var app: AppModel
    @ObservedObject var voice: LiveVoiceModel
    @ObservedObject private var screen: LiveScreenShare
    @ObservedObject private var character: DesktopDuck
    @ObservedObject private var desktop: DesktopPresentation
    init(app: AppModel, voice: LiveVoiceModel) {
        self.app = app
        self.voice = voice
        self.screen = voice.screen
        self.character = app.duck
        self.desktop = app.desktop
    }
    @State private var history = false
    @State private var localName = ""
    @Environment(\.accessibilityReduceTransparency) private var opaque
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private var orb: VoiceOrb.State { voice.orbState }
    private var draft: String { voice.mode == .mac && voice.inCall ? voice.mac.transcript : "" }
    private var canShowHistory: Bool { !voice.captions.isEmpty || !draft.isEmpty }
    private var showingHistory: Bool { history && canShowHistory && (screen.stage == .off || screen.sharing) }
    private var speaker: String { voice.mode == .live ? voice.liveSpeaker.name : localName }
    private var context: String {
        voice.contextTitle.isEmpty ? app.selected?.displayTitle ?? L10n.text("Новый диалог") : voice.contextTitle
    }

    var body: some View {
        VStack(spacing: 0) {
            header
            if showingHistory {
                VoiceTranscript(captions: voice.captions, draft: draft)
                    .padding(.top, 15).padding(.bottom, 12)
            } else if screen.stage != .off {
                LiveScreenCard(screen: screen)
            } else {
                ZStack {
                    if character.onDesktop && !desktop.enabled && app.showLiveVoice {
                        DuckSurface(compact: false, russian: L10n.language.rawValue == "ru", sample: { character.sample() })
                            .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
                            .padding(.horizontal, 12).padding(.vertical, 6)
                    } else {
                        VoiceOrb(state: orb, levels: voice.levels, visible: app.showLiveVoice).equatable()
                    }
                    DesktopWindowDragArea().accessibilityHidden(true)
                }.frame(maxWidth: .infinity, maxHeight: .infinity).layoutPriority(0)
            }
            VStack(spacing: 9) {
                if !showingHistory && screen.stage != .preview {
                    Text(voice.statusLabel)
                        .font(.system(size: 23, weight: .medium, design: .rounded)).tracking(0.15)
                        .lineLimit(1).minimumScaleFactor(0.72)
                        .contentTransition(.opacity)
                }
                if let error = voice.error {
                    ScrollView {
                        Text(error).foregroundStyle(orb.accent).textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .center)
                    }.scrollBounceBehavior(.basedOnSize).frame(height: 75)
                } else if !draft.isEmpty {
                    draftControls
                } else if voice.mode == .mac && voice.mac.phase == .speaking {
                    interruptionControls
                } else {
                    Text(screen.sharing || screen.stage == .preview ? hint : (showingHistory ? voice.statusLabel : hint))
                        .lineLimit(2).minimumScaleFactor(0.9).foregroundStyle(.white.opacity(0.74))
                        .frame(maxWidth: .infinity, minHeight: 21)
                }
                if voice.connected && !voice.action.isEmpty {
                    Text(voice.action).font(.system(size: 12)).foregroundStyle(orb.accent)
                        .lineLimit(2).help(voice.action).textSelection(.enabled)
                }
            }.font(.system(size: 14)).multilineTextAlignment(.center).lineSpacing(2).layoutPriority(1)
            controls.padding(.top, screen.stage == .off ? 19 : 10).padding(.bottom, 12)
            Text(footer).font(.system(size: 11.5)).multilineTextAlignment(.center).lineSpacing(2)
                .foregroundStyle(.white.opacity(0.64)).fixedSize(horizontal: false, vertical: true)
        }
        .foregroundStyle(.white).padding(.horizontal, 21).padding(.top, 33).padding(.bottom, 19)
        .frame(minWidth: 350, idealWidth: 410, maxWidth: .infinity, minHeight: 440, idealHeight: 545, maxHeight: .infinity)
        .background {
            ZStack {
                Color(red: 0.026, green: 0.043, blue: 0.083).opacity(opaque ? 1 : 0.93)
                RadialGradient(colors: [orb.accent.opacity(0.105), .clear], center: UnitPoint(x: 0.43, y: 0.39),
                               startRadius: 8, endRadius: 264)
                LinearGradient(colors: [.white.opacity(0.055), .clear, .black.opacity(0.16)], startPoint: .topLeading, endPoint: .bottomTrailing)
            }.allowsHitTesting(false)
        }
        .environment(\.colorScheme, .dark)
        .onChange(of: voice.generation) { _, _ in if voice.phase == .connecting { history = false } }
        .onChange(of: voice.mode) { _, _ in history = false }
        .task(id: localVoiceKey) { localName = resolveLocalName() }
    }

    private var localVoiceKey: String {
        let locale = app.dictation.language.locale
        return voice.mode.rawValue + locale.identifier + (voice.speakerID(for: locale) ?? "")
    }

    private func resolveLocalName() -> String {
        guard voice.mode == .mac else { return "" }
        let locale = app.dictation.language.locale
        let voiceID = voice.speakerID(for: locale)
        let choices = VoiceChoice.mac(MacSpeechOutput.voices(for: locale), locale: locale, chosen: voiceID)
        return choices.first(where: { $0.id == voiceID && !$0.id.isEmpty })?.name ?? choices.first?.detail ?? ""
    }

    private var header: some View {
        HStack(spacing: 8) {
            VStack(alignment: .leading, spacing: 5) {
                HStack(spacing: 7) {
                    Image(systemName: "waveform").foregroundStyle(orb.accent).accessibilityHidden(true)
                    Text(voice.mode.title).fontWeight(.semibold)
                    if voice.repliesMuted {
                        Text(L10n.pick("Без звука", "Muted replies")).foregroundStyle(.orange)
                    } else if !speaker.isEmpty { Text(speaker).foregroundStyle(.white.opacity(0.66)) }
                }.font(.system(size: 14)).lineLimit(1)
                Label(context, systemImage: "bubble.left").labelStyle(.titleAndIcon)
                    .foregroundStyle(.white.opacity(0.58)).font(.system(size: 12)).lineLimit(1)
                    .help(context)
            }.overlay(DesktopWindowDragArea().accessibilityHidden(true))
            DesktopWindowDragArea().frame(minWidth: 1, maxWidth: .infinity).layoutPriority(-1).accessibilityHidden(true)
            if let started = voice.startedAt, voice.inCall {
                TimelineView(.periodic(from: started, by: 1)) { frame in
                    let seconds = max(0, Int(frame.date.timeIntervalSince(started)))
                    Text(String(format: "%02d:%02d", seconds / 60, seconds % 60))
                        .font(.system(size: 12, weight: .medium).monospacedDigit()).foregroundStyle(.white.opacity(0.8))
                }.fixedSize()
            }
            if character.tablet == nil {
                VoiceDisc(character.walking ? "bird.fill" : "bird",
                          character.walking ? L10n.pick("Завершить прогулку", "End Duck’s walk") :
                            L10n.pick("Отпустить Уточку гулять", "Let Duck roam"),
                          size: 31, color: character.walking ? .yellow : nil) {
                    character.setWalking(!character.walking)
                }.accessibilityIdentifier("duck.voice.walk")
            }
            VoiceDisc("gearshape", L10n.text("Настройки голоса"), size: 31) {
                app.showLiveVoice = false
                app.settingsSection = .voice
                app.openSettings()
            }
            VoiceDisc("chevron.down", L10n.text("Свернуть разговор"), size: 31) { app.showLiveVoice = false }
        }.frame(height: 40)
    }

    private var draftControls: some View {
        VStack(spacing: 10) {
            if !showingHistory {
                Button { history = true } label: {
                    Text(draft).lineLimit(3).truncationMode(.head).frame(maxWidth: .infinity)
                        .contentShape(Rectangle())
                }.buttonStyle(.plain).help(L10n.pick("Показать всю реплику", "Show the full message"))
            }
            HStack(spacing: 12) {
                Button { voice.mac.discard() } label: {
                    Label(L10n.pick("Заново", "Start over"), systemImage: "arrow.counterclockwise")
                        .padding(.horizontal, 15).frame(height: 32)
                        .background(.white.opacity(0.1), in: Capsule())
                }
                Button { voice.mac.send() } label: {
                    Label(L10n.pick("Отправить", "Send"), systemImage: "arrow.up")
                        .padding(.horizontal, 15).frame(height: 32)
                        .foregroundStyle(.black).background(orb.accent, in: Capsule())
                }
            }.buttonStyle(.plain).font(.system(size: 13, weight: .medium))
                .disabled(voice.mac.phase == .finishing)
        }
    }

    private var interruptionControls: some View {
        HStack(spacing: 10) {
            if voice.micListening {
                Label(L10n.pick("Можно говорить", "Speak to interrupt"), systemImage: "mic.fill")
                    .foregroundStyle(orb.accent)
            } else if voice.mac.armingMicrophone {
                Label(L10n.pick("Включаю микрофон", "Starting mic"), systemImage: "mic")
                    .foregroundStyle(.white.opacity(0.68))
            } else {
                Label(L10n.text("Микрофон выключен"), systemImage: "mic.slash")
                    .foregroundStyle(.white.opacity(0.68))
            }
            Button { voice.mac.skip() } label: {
                Label(L10n.pick("Перебить", "Interrupt"), systemImage: "forward.end.fill")
                    .padding(.horizontal, 13).frame(height: 30)
                    .background(.white.opacity(0.10), in: Capsule())
            }.buttonStyle(.plain)
        }.font(.system(size: 12, weight: .medium)).lineLimit(1).minimumScaleFactor(0.82)
    }

    private var controls: some View {
        HStack(spacing: voice.mode == .live && !voice.audioOnly ? 12 : 20) {
            if voice.inCall {
                if voice.mode == .live, !voice.audioOnly {
                    VoiceDisc(screen.sharing ? "stop.fill" : screen.stage == .off ? "eye" : "xmark",
                              screen.actionLabel, size: 48, color: screen.sharing ? .orange : nil) {
                        history = false
                        voice.screenControl()
                    }.disabled(!voice.connected || !screen.available).accessibilityIdentifier("voice.screen")
                }
                VoiceDisc(voice.muted ? "mic.slash.fill" : "mic.fill", voice.muteAction, size: 48,
                          color: voice.muted ? .white : nil) { voice.toggleMute() }
                    .disabled(!voice.connected)
                VoiceDisc("phone.down.fill", L10n.text("Завершить"), size: 59,
                          color: Color(red: 1, green: 0.32, blue: 0.36)) { voice.stop() }
                    .disabled(voice.phase == .closing)
                if voice.mode == .live {
                    VoiceDisc(voice.replySymbol, voice.replySoundAction, size: 48,
                              color: voice.repliesMuted ? .orange : nil) { voice.toggleReplies() }
                        .disabled(voice.phase == .closing)
                        .accessibilityIdentifier("voice.replySound")
                }
            } else {
                let allowed = voice.canStart(app: app)
                Button { app.presentLiveVoice { app.openSettings() } } label: {
                    Label(allowed ? L10n.text("Начать разговор") : L10n.text("Настройки голоса"),
                          systemImage: allowed ? "waveform" : "gearshape")
                        .font(.system(size: 15, weight: .semibold))
                        .foregroundStyle(Color(red: 0.025, green: 0.05, blue: 0.09))
                        .padding(.horizontal, 23).frame(height: 48).background(.white, in: Capsule())
                }.buttonStyle(.plain).disabled(app.operationBusy)
            }
            if voice.inCall || canShowHistory {
                let hint = showingHistory ? L10n.pick("Скрыть расшифровку", "Hide transcript") : L10n.pick("Показать расшифровку", "Show transcript")
                VoiceDisc("text.bubble", hint, size: 48, color: showingHistory ? orb.accent : nil) {
                    history.toggle()
                }.disabled(!canShowHistory || (screen.stage != .off && !screen.sharing))
            }
        }.animation(reduceMotion ? nil : .easeInOut(duration: 0.16), value: voice.muted)
    }

    private var hint: String {
        if !voice.inCall {
            if !voice.canStart(app: app) { return L10n.pick("Проверьте настройки подключения.", "Check your connection settings.") }
            return voice.mode == .mac
                ? L10n.pick("Говорите с моделью выбранного чата.", "Talk to the model in your current chat.")
                : L10n.pick("Обсудите проект или дайте задачу.", "Discuss a project or assign a task.")
        }
        if screen.sharing {
            if voice.muted { return L10n.pick("Микрофон выключен. Показ продолжается.", "Microphone muted. Sharing continues.") }
            return screen.stage == .starting ? L10n.pick("Жду отправки первых кадров", "Waiting for the first frames")
                : L10n.pick("\(screen.sourceTitle) · GPT Live получает изображение", "\(screen.sourceTitle) · Sharing with GPT Live")
        }
        if screen.stage == .preview {
            return L10n.pick("OpenAI получит изображение. До 8 кадров могут попасть в каждую команду, в том числе сразу после остановки.",
                             "OpenAI receives video. Each command may include up to 8 frames, even just after stopping.")
        }
        if let notice = screen.notice { return notice }
        if voice.muted { return L10n.pick("Включите микрофон, чтобы продолжить.", "Unmute to continue.") }
        if voice.mode == .live {
            if voice.repliesMuted {
                if let last = voice.captions.last, last.role == "Proto-Mind" {
                    return String(last.text.suffix(88))
                }
                return L10n.pick("Говорите как обычно. Ответы видны в расшифровке.",
                                 "Speak as usual. Read the replies in the transcript.")
            }
            return screen.available ? L10n.pick("Нажмите на глаз, чтобы показать окно или экран.", "Select the eye to share a window or display.")
                : L10n.pick("Можно свернуть окно и продолжать разговор.", "You can minimize the window and keep talking.")
        }
        switch voice.mac.phase {
        case .waiting: return L10n.pick("Отправляю запрос в чат…", "Sending the request to the chat…")
        case .listening where voice.mac.working:
            return L10n.pick("Скажите «Статус задачи», «Останови задачу» или уточните задание.",
                             "Say “Task status”, “Stop the task”, or give a correction.")
        case .listening: return voice.mac.automatic
            ? L10n.pick("Отправлю реплику после паузы.", "I’ll send your message after a pause.")
            : L10n.pick("Для отправки нажмите «Отправить».", "Press Send to submit your message.")
        default: return L10n.pick("Готовлю микрофон…", "Preparing the microphone…")
        }
    }

    private var footer: String {
        if voice.mode == .mac {
            return L10n.pick("Голос Mac бесплатный. Действуют условия модели чата.",
                             "Mac voice is free. Your chat model’s rates and limits apply.")
        }
        if voice.inCall {
            if screen.stage == .preview || screen.sharing {
                return L10n.pick("$0,07/мин с показом · без системного звука\nКоманды и обработка кадров оплачиваются отдельно.",
                                 "$0.07/min with video · no system audio\nCommand model usage, including images, is separate.")
            }
            return L10n.pick("Команды через \(voice.commandModel.title) · Оплата по API\nЗвук получает OpenAI. Задачи продолжатся после звонка.",
                             "Commands via \(voice.commandModel.title) · API rates apply\nAudio goes to OpenAI. Tasks continue after the call.")
        }
        return L10n.pick("Звук передаётся OpenAI. $0,05/мин и команды через \(voice.commandModel.title) оплачиваются отдельно от подписки ChatGPT.",
                         "Audio goes to OpenAI. $0.05/min and commands via \(voice.commandModel.title) are billed separately from ChatGPT.")
    }
}

/// Settings → Voice: the OpenAI key for voice conversations, kept in this Mac's Keychain.
struct LiveVoiceKeySettings: View {
    @ObservedObject var voice: LiveVoiceModel
    @State private var key = ""
    @State private var message: String?
    @State private var failed = false
    @State private var replacing = false

    var body: some View {
        Section {
            if voice.hasKey && !replacing {
                SettingsRow(title: L10n.text("API-ключ сохранён"), detail: L10n.pick("Хранится в Связке ключей этого Mac", "Kept in this Mac's Keychain"), symbol: "key.fill") {
                    SettingsMoreMenu {
                        Button(L10n.pick("Заменить ключ…", "Replace key…")) { replacing = true; key = ""; message = nil }
                        Divider()
                        Button(L10n.text("Удалить"), role: .destructive) {
                            do { try voice.removeKey(); message = L10n.text("Ключ удалён с этого Mac."); failed = false }
                            catch { message = error.localizedDescription; failed = true }
                        }
                    }.disabled(voice.inCall)
                }
            } else {
                SecureField(L10n.text("API-ключ OpenAI"), text: $key, prompt: Text(voice.hasKey ? L10n.text("Новый ключ для замены") : L10n.text("API-ключ OpenAI")))
                    .textFieldStyle(.roundedBorder).labelsHidden().disabled(voice.inCall).accessibilityLabel(L10n.text("API-ключ OpenAI"))
                HStack {
                    Link(L10n.text("Открыть API-ключи OpenAI"), destination: URL(string: "https://platform.openai.com/api-keys")!)
                    Spacer()
                    if replacing { Button(L10n.text("Отмена")) { replacing = false; key = "" } }
                    Button(L10n.text("Сохранить ключ")) {
                        do { try voice.saveKey(key); key = ""; replacing = false; message = nil; failed = false }
                        catch { message = error.localizedDescription; failed = true }
                    }.buttonStyle(.borderedProminent).disabled(key.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || voice.inCall)
                }
            }
            if let message { SettingsNotice(text: message, failed: failed) }
        } header: { Text(L10n.pick("Ключ OpenAI API", "OpenAI API key")) } footer: {
            SettingsFooter(L10n.text("Ключ хранится на этом Mac, отдельно от истории и резервных копий. Разговор включается только по кнопке; после запуска приложения микрофон выключен.")
                           + " " + L10n.text("Во время разговора OpenAI получает звук, названия проектов и результаты запрошенных задач.")
                           + " " + L10n.text("Реплики разговора видны до следующего звонка. Поручения и уточнения сохраняются в истории соответствующих задач; аудиозапись на диск не ведётся."))
        }
    }
}
