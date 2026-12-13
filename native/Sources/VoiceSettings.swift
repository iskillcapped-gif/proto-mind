import SwiftUI
import AVFoundation

struct VoiceSettings: View {
    @ObservedObject var model: AppModel
    @ObservedObject var voice: LiveVoiceModel
    @ObservedObject var dictation: DictationModel
    @State private var speakers: [AVSpeechSynthesisVoice] = []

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
                Picker(L10n.pick("Голос", "Voice"), selection: Binding(get: {
                    speakers.contains { $0.identifier == voice.voiceIdentifier } ? voice.voiceIdentifier ?? "" : ""
                }, set: { voice.setSpeaker($0.isEmpty ? nil : $0) })) {
                    Text(L10n.pick("Системный", "System default")).tag("")
                    ForEach(speakers, id: \.identifier) { option in
                        Text(option.name + " · " + option.language + (option.quality == .enhanced ? " +" : "")).tag(option.identifier)
                    }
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
            }.task(id: dictation.language) {
                speakers = MacSpeechOutput.voices(for: dictation.language.locale)
            }
        } else {
            Section {
                Toggle(L10n.text("Разрешить обработку в OpenAI"), isOn: $model.cloudConsent).disabled(model.globalBusy)
            }
            LiveVoiceKeySettings(voice: voice)
            Section {
                LabeledContent(L10n.pick("Голос", "Voice"), value: "GPT Live 1")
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
