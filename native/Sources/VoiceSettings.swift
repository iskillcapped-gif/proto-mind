import SwiftUI

struct VoiceSettings: View {
    @ObservedObject var model: AppModel
    @ObservedObject var voice: LiveVoiceModel
    @ObservedObject var dictation: DictationModel
    var body: some View {
        Section {
            Picker(L10n.pick("Режим разговора", "Conversation mode"),
                   selection: Binding(get: { voice.mode }, set: voice.setMode)) {
                Text(L10n.pick("Голос Mac · бесплатно", "Mac voice · free")).tag(VoiceMode.mac)
                Text("GPT Live 1.2 · API").tag(VoiceMode.live)
            }.labelsHidden().pickerStyle(.segmented).disabled(voice.inCall)
        } header: { Text(L10n.text("Голосовой разговор")) } footer: {
            if voice.inCall {
                SettingsFooter(L10n.text("Сначала завершите голосовой разговор."))
            } else if voice.mode == .mac {
                SettingsFooter(L10n.pick("Mac распознаёт речь и читает ответ. Ключ голосового API не нужен. В чат отправляется текст. Действуют лимиты и тарифы выбранной модели. Для локальной работы выберите Ollama.",
                                         "Your Mac transcribes your voice and reads the reply. No voice API key is needed. Text goes to the chat. The selected model’s limits and rates still apply. Choose Ollama for a local model."))
            } else {
                SettingsFooter(L10n.text("Кнопка голосовой волны рядом с «Меню» сразу начинает разговор. После запуска приложения голос остаётся выключенным."))
            }
        }
        if voice.mode == .mac {
            Section {
                DictationSettings(dictation: dictation).disabled(voice.inCall)
                MacSpeakerSettings(app: model, voice: voice, reader: model.responseReader, dictation: dictation)
                    .id(dictation.language).disabled(voice.inCall)
                Toggle(isOn: Binding(get: { voice.allowsInterruption }, set: voice.setAllowsInterruption)) {
                    Text(L10n.pick("Перебивать голосом", "Interrupt by speaking"))
                    Text(L10n.pick("Во время ответа микрофон остаётся включён. Начните говорить, чтобы перебить.",
                                   "The microphone stays on during replies. Speak to interrupt."))
                        .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }.disabled(voice.inCall)
                Picker(L10n.pick("Отправка", "Send"), selection: Binding(get: { voice.sendMode }, set: voice.setSendMode)) {
                    ForEach(VoiceSendMode.allCases, id: \.self) { Text($0.title).tag($0) }
                }.disabled(voice.inCall)
                if let chat = model.selected, !["mock", "ollama"].contains(chat.provider) {
                    Toggle(L10n.pick("Разрешить облачную обработку", "Allow cloud processing"), isOn: $model.cloudConsent)
                        .disabled(model.globalBusy)
                }
            } header: { Text(L10n.pick("Разговор в текущем чате", "Talk in the current chat")) } footer: {
                SettingsFooter(sendNotice + " " + L10n.pick("Скажите «Статус задачи» или «Останови задачу». В Codex и Claude можно уточнить задачу на ходу. Завершение разговора оставит задачу в чате.",
                                                           "Say “Task status” or “Stop the task”. You can also correct Codex and Claude tasks as they run. Hanging up leaves the task running.") + " " + L10n.pick("Язык общий с диктовкой. Если распознавание на устройстве недоступно, Apple может обрабатывать звук на своих серверах.",
                                                           "The language is shared with dictation. Apple may process audio on its servers if on-device recognition is unavailable."))
            }
        } else {
            Section {
                LiveSpeakerSettings(app: model, voice: voice, dictation: dictation, preview: model.responseReader.livePreview)
                    .disabled(voice.inCall)
                LiveSoundOption(voice: voice)
                Text(L10n.pick("Только на один звонок. Микрофон и команды работают, ответы остаются в расшифровке. Оплата Live не меняется.",
                               "For one call only. The mic and commands still work. Replies stay in the transcript. Live charges still apply."))
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                Toggle(L10n.pick("Только звук", "Audio only"),
                       isOn: Binding(get: { voice.audioOnly }, set: voice.setAudioOnly))
                    .disabled(voice.inCall).accessibilityIdentifier("voice.audioOnly")
                Text(voice.audioOnly ?
                    L10n.pick("WebSocket для сетей без WebRTC. Показ экрана будет недоступен.",
                              "WebSocket for networks without WebRTC. Screen sharing is unavailable.") :
                    L10n.pick("Показ выключен при старте. Нажмите на глаз в разговоре, выберите окно или экран и проверьте область. Записи на диск нет.",
                              "Sharing starts off. Select the eye in a call, choose a window or screen and review the region. No recording is saved."))
                    .font(.callout).foregroundStyle(.secondary)
                Toggle(L10n.text("Разрешить обработку в OpenAI"), isOn: $model.cloudConsent).disabled(model.globalBusy)
            } header: { Text("GPT Live 1.2") } footer: {
                SettingsFooter(L10n.pick("Выбор голоса применяется со следующего разговора. Просмотр списка не запускает платный сеанс.",
                                         "The voice is set at the start of your next call. Browsing the list does not start a paid session."))
            }
            LiveVoiceKeySettings(voice: voice)
            LiveCommandSettings(voice: voice)
        }
        Section {
            if voice.mode == .live {
                DictationSettings(dictation: dictation)
            } else {
                LabeledContent(L10n.text("Язык"), value: dictation.language.title)
            }
        } header: { Text(L10n.text("Диктовка")) } footer: {
            SettingsFooter(L10n.text("Микрофон в поле сообщения набирает текст. Отправляете его вы; API-ключ и лимиты ChatGPT для диктовки не нужны.")
                + (voice.mode == .live ? " " + L10n.text("Распознавание выполняет Apple: на устройстве, если язык поддерживает этот режим, иначе — на серверах Apple. Аудиозапись в Proto-Mind не сохраняется.") : ""))
        }
    }

    private var sendNotice: String {
        switch voice.sendMode {
        case .standard:
            return L10n.pick("После паузы реплика отправляется сама. При полном доступе к Mac или в чате через API нажмите «Отправить».",
                             "Messages are sent after a pause. In full access or API chats, press Send.")
        case .manual:
            return L10n.pick("Реплика уйдёт в чат только по кнопке «Отправить».",
                             "Messages go to the chat only when you press Send.")
        case .automatic:
            return L10n.pick("После паузы любая распознанная речь может запустить задачу, в том числе с полным доступом к Mac или через платный API.",
                             "After a pause, any recognized speech can start a task, including with full Mac access or a paid API.")
        }
    }
}

struct LiveCommandSettings: View {
    @ObservedObject var voice: LiveVoiceModel

    var body: some View {
        Section {
            LabeledContent(L10n.pick("Голос", "Voice"),
                           value: voice.liveSpeaker.name + L10n.pick(" · $0,05/мин", " · $0.05/min"))
            if !voice.audioOnly {
                LabeledContent(L10n.pick("Голос с экраном", "Voice with screen"),
                               value: L10n.pick("$0,07/мин", "$0.07/min"))
                Text(L10n.pick("WebRTC при подключении учитывает первые 15 секунд. Модель команд может получить до 8 кадров за запрос, в том числе сразу после остановки показа. Эти входные токены оплачиваются отдельно.",
                               "WebRTC initialization includes the first 15 seconds. The command model can receive up to 8 frames per request, even briefly after stopping. These input tokens are billed separately."))
                    .foregroundStyle(.secondary).font(.callout)
            }
            Picker(L10n.pick("Модель для команд", "Command model"),
                   selection: Binding(get: { voice.commandModel }, set: voice.setCommandModel)) {
                ForEach(LiveCommandModel.allCases, id: \.self) { model in
                    Text(model.title).tag(model)
                }
            }
            .pickerStyle(.menu)
            .disabled(voice.inCall)
            .accessibilityIdentifier("voice.commandModel")
            LabeledContent(L10n.pick("За 1 млн токенов", "Per 1M tokens"), value: voice.commandModel.rateLabel)
                .foregroundStyle(.secondary).font(.callout)
            LabeledContent(L10n.pick("Работа над задачами", "Work on tasks"),
                           value: L10n.pick("Модель и память чата", "Chat model and memory"))
        } header: { Text(L10n.text("Использование API")) } footer: {
            SettingsFooter(L10n.pick(
                "Выбор действует со следующего звонка. Голос и команды оплачиваются через API отдельно от подписки ChatGPT. Базовые тарифы без кэша на декабрь 2026 года.",
                "Your choice takes effect on the next call. Voice and commands are billed through the API separately from ChatGPT. Standard rates exclude caching (December 2026)."))
        }
    }
}

private struct MacSpeakerSettings: View {
    let app: AppModel
    @ObservedObject var voice: LiveVoiceModel
    @ObservedObject var reader: ResponseReader
    @ObservedObject var dictation: DictationModel
    @State private var choices: [VoiceChoice] = []
    @Environment(\.scenePhase) private var scenePhase

    private var locale: Locale { dictation.language.locale }

    private func loadVoices() {
        choices = VoiceChoice.mac(MacSpeechOutput.voices(for: locale), locale: locale, chosen: voice.speakerID(for: locale))
    }

    var body: some View {
        let chosen = voice.speakerID(for: locale)
        let selected = choices.contains { $0.id == chosen } ? chosen ?? "" : ""
        VoiceChoicePicker(choices: choices, selected: selected, playing: reader.previewSpeaker,
                          disabled: dictation.active || app.showMe.capturingAudio,
                          audition: { reader.preview(app: app, speakerID: $0) }) { id in
            reader.stopPreview()
            voice.setSpeaker(id.isEmpty ? nil : id, for: locale)
        }
        .task(id: L10n.language) { loadVoices() }
        .onChange(of: scenePhase) { _, state in
            if state == .active { loadVoices() }
        }
        .onDisappear { reader.stopPreview() }
        if let issue = reader.issue { SettingsNotice(text: issue, failed: true) }
    }
}

private struct LiveSpeakerSettings: View {
    @ObservedObject var app: AppModel
    @ObservedObject var voice: LiveVoiceModel
    @ObservedObject var dictation: DictationModel
    @ObservedObject var preview: LiveVoicePreview
    @State private var pending: VoiceSampleRequest?

    private func request(_ id: String) -> VoiceSampleRequest {
        VoiceSampleRequest(LiveSpeaker(rawValue: id) ?? voice.liveSpeaker, locale: dictation.language.locale)
    }

    private func play(_ id: String) {
        let item = request(id)
        if preview.current != id, preview.source(for: item, app: app) == .api, voice.hasKey && app.cloudConsent {
            preview.stop()
            pending = item
        } else { preview.play(item, app: app) }
    }

    var body: some View {
        VoiceChoicePicker(choices: VoiceChoice.live, selected: voice.liveSpeaker.rawValue,
                          playing: preview.current, loading: preview.loading,
                          disabled: dictation.active || app.showMe.capturingAudio,
                          needsAPI: { preview.source(for: request($0), app: app) == .api }, audition: play) { id in
            preview.stop()
            if let choice = LiveSpeaker(rawValue: id) { voice.setLiveSpeaker(choice) }
        }
        .onChange(of: dictation.language) { _, _ in pending = nil; preview.stop() }
        .onChange(of: app.cloudConsent) { _, allowed in if !allowed { pending = nil; preview.stop() } }
        .onDisappear { pending = nil; preview.stop() }
        .alert(L10n.pick("Создать пример через платный API?", "Generate a paid API preview?"),
               isPresented: Binding(get: { pending != nil }, set: { if !$0 { pending = nil } }), presenting: pending) { item in
            Button(L10n.pick("Создать пример", "Generate preview")) { preview.play(item, app: app, confirmed: true) }
            Button(L10n.pick("Отмена", "Cancel"), role: .cancel) {}
        } message: { item in
            Text(item.voice.name + " · " + L10n.pick(
                "Один короткий сеанс GPT Live 1.2 по тарифу API, до 10 секунд. Только тестовая фраза, без микрофона и доступа к чатам. Повторное прослушивание готовой записи бесплатно.",
                "One short GPT Live 1.2 session at API rates, up to 10 seconds. Only a sample phrase, no microphone or chats. Replay the generated clip for free."))
        }
        if let issue = preview.issue { SettingsNotice(text: issue, failed: true) }
        Text(L10n.pick("▶ — готовая запись OpenAI или уже созданный пример. ▶ API — платная генерация только после подтверждения.",
                       "▶ plays an OpenAI sample or a saved preview. ▶ API generates a paid preview only after confirmation."))
            .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
    }
}
