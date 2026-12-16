import CryptoKit
import SwiftUI

/// Dismissing the walkthrough is UI state, never consent or an account credential.
enum FirstLaunch {
    static func key(for configuration: LaunchConfiguration) -> String {
        let digest = SHA256.hash(data: Data(configuration.stateDirectory.standardizedFileURL.path.utf8))
            .map { String(format: "%02x", $0) }.joined()
        return "firstLaunch.v1." + digest
    }

    static func shouldPresent(_ configuration: LaunchConfiguration, defaults: UserDefaults = .standard) -> Bool {
        let key = key(for: configuration)
        return (configuration.isPortable || defaults.bool(forKey: "reset." + key)) && !defaults.bool(forKey: key)
    }

    static func dismiss(_ configuration: LaunchConfiguration, defaults: UserDefaults = .standard) {
        defaults.set(true, forKey: key(for: configuration))
        defaults.removeObject(forKey: "reset." + key(for: configuration))
    }
}

struct FirstLaunchView: View {
    @ObservedObject var model: AppModel
    private var ready: Bool { !model.bootstrap.isNull && model.account["connected"].flag && !model.models.isEmpty && model.cloudConsent }

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            HStack(spacing: 14) {
                CubeEmblem().frame(width: 44, height: 50)
                VStack(alignment: .leading, spacing: 4) {
                    Text(L10n.text("Добро пожаловать в Proto-Mind")).font(.system(size: 22, weight: .semibold))
                    Text(L10n.pick("Подключите ChatGPT или выберите другой сервис позже в настройках.",
                                   "Connect ChatGPT now or choose another provider later in Settings."))
                        .font(.callout).foregroundStyle(.secondary)
                }
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    InterfaceLanguagePicker(configuration: model.serviceClient.configuration)
                    VStack(alignment: .leading, spacing: 8) {
                        Label(model.bootstrap.isNull ? L10n.text("Проверяем локальное ядро…") : L10n.text("Локальное ядро готово"),
                              systemImage: model.bootstrap.isNull ? "circle.dotted" : "checkmark.circle")
                            .font(.headline)
                        Text(L10n.text("Диалоги и память сохраняются на этом Mac. У каждого пользователя — свой профиль; замена приложения при обновлении его не удаляет."))
                            .foregroundStyle(.secondary)
                        if model.bootstrap.isNull {
                            Button(L10n.text("Повторить проверку")) { Task { await model.refresh() } }.disabled(model.globalBusy)
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading).panelCard()
                    VStack(alignment: .leading, spacing: 10) {
                        Label(L10n.text("Ваш аккаунт ChatGPT"), systemImage: model.account["connected"].flag ? "checkmark.circle" : "person.crop.circle")
                            .font(.headline)
                        Text(L10n.pick("Для работы через подписку ChatGPT нужен аккаунт с доступом к Codex. API-ключ не требуется.", "Use a ChatGPT account with Codex access. No API key is required for this subscription."))
                            .foregroundStyle(.secondary)
                        if model.account["connected"].flag {
                            Text(model.account["email"].text + " · " + model.account["plan"].text)
                                .textSelection(.enabled)
                            Text(model.models.isEmpty ? L10n.text("Пока не удалось получить доступные модели. Проверьте вход ещё раз.") : L10n.text("Доступные модели получены."))
                                .font(.callout).foregroundStyle(.secondary)
                        }
                        PanelWrap {
                            Button(model.account["connected"].flag ? L10n.text("Другой аккаунт…") : L10n.text("Войти через ChatGPT…")) {
                                Task { await model.login() }
                            }
                            Button(L10n.text("Проверить вход")) { Task { await model.refreshAccount() } }
                            if model.connecting { ProgressView().controlSize(.small) }
                        }.disabled(model.globalBusy || model.connecting)
                        if model.loginPending {
                            Text(L10n.text("Завершите вход в браузере и вернитесь сюда. Если окно не обновилось, нажмите «Проверить вход»."))
                                .font(.callout).foregroundStyle(.secondary)
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading).panelCard()
                    VStack(alignment: .leading, spacing: 8) {
                        Toggle(L10n.text("Разрешить облачную обработку"), isOn: $model.cloudConsent).disabled(model.globalBusy)
                        Text(L10n.text("При отправке задачи сообщения, выбранная память и вложения передаются OpenAI. Вход в аккаунт сам по себе этого разрешения не даёт."))
                            .font(.callout).foregroundStyle(.secondary)
                    }.toggleStyle(.switch).panelCard()
                    VStack(alignment: .leading, spacing: 8) {
                        Text(L10n.pick("Другие возможности", "More options")).font(.headline)
                        Text(L10n.text("Голос подключается в настройках с вашим OpenAI API-ключом и отдельной оплатой API. Доступ к файлам и Mac включается в диалоге."))
                        if !model.computerUseAvailable {
                            Text(L10n.text("Для управления экраном дополнительно нужен подписанный сервис Computer Use из Codex Desktop. Без него доступны чат и работа с файлами и командами при разрешённом доступе к Mac."))
                        }
                        Text(L10n.pick("В разделе «Модели» можно выбрать Claude, локальную модель Ollama или подключение по API.", "In Models you can choose Claude, a local Ollama model or an API connection."))
                    }.font(.callout).foregroundStyle(.secondary)
                    if let error = model.error {
                        Label(error, systemImage: "exclamationmark.circle").foregroundStyle(.orange).textSelection(.enabled)
                    }
                }.frame(maxWidth: .infinity, alignment: .leading)
            }
            HStack {
                Button(L10n.text("Настрою позже")) { model.showFirstLaunch = false }
                Spacer()
                Button(L10n.text("Начать работу")) { model.showFirstLaunch = false }
                    .buttonStyle(PanelActionStyle(prominent: true)).disabled(!ready || model.connecting)
            }
        }.buttonStyle(PanelActionStyle()).tint(PanelDesign.tint).padding(24).workspacePageSize(width: 650, height: 730)
    }
}
