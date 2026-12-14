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
                Text("GPT Live 1 · API").tag(VoiceMode.live)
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
                SettingsFooter(sendNotice + " " + L10n.pick("Язык общий с диктовкой. Если распознавание на устройстве недоступно, Apple может обрабатывать звук на своих серверах.",
                                                           "The language is shared with dictation. Apple may process audio on its servers if on-device recognition is unavailable."))
            }
        } else {
            Section {
                VoiceChoicePicker(choices: VoiceChoice.live, selected: voice.liveSpeaker.rawValue) { id in
                    if let choice = LiveSpeaker(rawValue: id) { voice.setLiveSpeaker(choice) }
                }.disabled(voice.inCall)
                Toggle(L10n.text("Разрешить обработку в OpenAI"), isOn: $model.cloudConsent).disabled(model.globalBusy)
            } header: { Text("GPT Live 1") } footer: {
                SettingsFooter(L10n.pick("Выбор голоса применяется со следующего разговора. Просмотр списка не запускает платный сеанс.",
                                         "The voice is set at the start of your next call. Browsing the list does not start a paid session."))
            }
            LiveVoiceKeySettings(voice: voice)
            Section {
                LabeledContent(L10n.pick("Голос", "Voice"), value: voice.liveSpeaker.name)
                LabeledContent(L10n.pick("Команды", "Commands"), value: "GPT-5.6 Luna")
                LabeledContent(L10n.pick("Работа над задачами", "Work on tasks"), value: L10n.pick("Модель и память задачи", "The task's model and memory"))
            } header: { Text(L10n.text("Использование API")) } footer: {
                SettingsFooter(L10n.text("GPT Live 1: $0,05 за минуту подключённого разговора. Обработка команд GPT-5.6 Luna оплачивается дополнительно по тарифу API. Подписка ChatGPT не оплачивает этот голосовой канал."))
            }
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
        VoiceChoicePicker(choices: choices, selected: selected) { id in
            reader.stopPreview()
            voice.setSpeaker(id.isEmpty ? nil : id, for: locale)
        }
        .task(id: L10n.language) { loadVoices() }
        .onChange(of: scenePhase) { _, state in
            if state == .active { loadVoices() }
        }
        .onDisappear { reader.stopPreview() }
        Button { reader.preview(app: app) } label: {
            Label(reader.previewing ? L10n.pick("Остановить пример", "Stop preview") : L10n.pick("Прослушать голос", "Preview voice"),
                  systemImage: reader.previewing ? "stop.circle.fill" : "play.circle.fill")
                .foregroundStyle(PanelDesign.tint)
        }.buttonStyle(.plain).disabled(dictation.active || app.showMe.capturingAudio)
        if let issue = reader.issue { SettingsNotice(text: issue, failed: true) }
    }
}
