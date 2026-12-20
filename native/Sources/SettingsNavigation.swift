import SwiftUI

/// Searches both languages even when somebody is trying to find the language switch.
enum SettingsDestination: Hashable, Identifiable {
    case page(NativeSettingsSection)
    case connection(ConnectionKind)
    var id: Self { self }
    var title: String {
        switch self {
        case .page(let section): return section.title
        case .connection(let kind): return kind.title
        }
    }
    var symbol: String {
        switch self {
        case .page(let section): return section.symbol
        case .connection(let kind): return kind.symbol
        }
    }
    private var keywords: String {
        switch self {
        case .page(.models): return "модели модель аккаунт account models model subscription подписка усилие effort reasoning глубина рассуждение codex chatgpt gpt astra ollama локальная local claude api ключ"
        case .page(.studio): return "медиа студия музыка генерация видео озвучка монтаж эффекты video audio speech music gemini lyria elevenlabs runway suno media studio"
        case .page(.voice): return "голос голосом голосовой выбор прослушать пример перебивать перебивание прервать voice speaker preview interrupt speaking речь диктовка команды команд модель для команд command model sol astra luna сол астра луна 6.2 6.3 5.6 тарифы бесплатно бесплатный мак mac free speech dictation gpt live microphone микрофон аудио audio key api ключ"
        case .page(.appearance): return "оформление appearance цвет оттенок тема палитра аватар color colour hue theme avatar язык language english русский английский панели transparency прозрачность панель окна windows куб cube уведомления notifications"
        case .page(.keyboard): return "клавиши сочетания keyboard shortcuts горячие хоткеи hotkeys"
        case .page(.learning): return "память учиться автоматически опыт обучение выводы знания навыки оценка заметки memory learning skills feedback review automatic remember experience"
        case .page(.persona): return "общение личность имя помощник обращение юмор инициатива тон возражения эмодзи воспоминание история характер персона personality persona shared identity humor tone name brother стиль память memory project skills навыки заметки контекст context"
        case .page(.services): return "подключения connections сервисы services integrations интеграции"
        case .page(.data): return "данные и копии диалоги экспорт архив резерв восстановление data storage conversations backups restore export folder папка профиль удалить аккаунт сброс очистить кэш журнал шифрование гость гостевое загрузки privacy delete remove accounts profile reset clean cache logs encrypt decrypt guest downloads"
        case .page(.advanced): return "дополнительно доступ настройки full access permissions mac control управление компьютером сессия sessions codex advanced build about version приложение версия обновить обновления релиз updates check release python"
        case .connection(.acp): return "внешний агент подписка подключение курсор грок гермес антигравити terminal cli acp cursor grok hermes antigravity opencode copilot kimi mistral vibe"
        case .connection(.claude): return "claude code anthropic опус opus sonnet подписка аккаунт"
        case .connection(.api): return "api key ключ модели models openai compatible сервер server"
        case .connection(.mcp): return "mcp services сервисы инструменты tools linear"
        case .connection(.github): return "git github репозитории repositories issues"
        case .connection(.iphone): return "телефон phone iphone remote tailscale айфон удалённо"
        case .connection(.telegramBot): return "telegram bot телеграм бот телефон phone удалённо"
        case .connection(.messengers): return "мессенджеры messengers telegram whatsapp телеграм вотсап"
        }
    }

    static func matches(_ query: String) -> [Self] {
        let terms = query.split(whereSeparator: \.isWhitespace)
        let pages = NativeSettingsSection.allCases.map(Self.page)
        guard !terms.isEmpty else { return pages }
        let entries = pages + ConnectionKind.allCases.map(Self.connection)
        return entries.filter { entry in
            let label = entry.title + " " + entry.keywords
            return terms.allSatisfy { label.localizedStandardContains(String($0)) }
        }.sorted { $0.title.localizedStandardContains(query) && !$1.title.localizedStandardContains(query) }
    }
}

struct SettingsNavigation: View {
    @ObservedObject var app: AppModel
    let compact: Bool
    @State private var query = ""

    private var search: some View {
        PanelSearch(prompt: L10n.pick("Найти настройку", "Find a setting"), query: $query)
            .onSubmit { if searching, let first = SettingsDestination.matches(query).first { go(first) } }
    }

    private var searching: Bool { !query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }

    private func go(_ destination: SettingsDestination) {
        switch destination {
        case .page(let section):
            app.settingsSection = section
            app.settingsConnection = nil
        case .connection(let kind):
            app.settingsSection = .services
            app.settingsConnection = kind
        }
        query = ""
    }

    var body: some View {
        if compact {
            VStack(spacing: 6) {
                HStack(spacing: 10) {
                    Menu {
                        ForEach(NativeSettingsSection.allCases) { section in
                            Button { go(.page(section)) } label: {
                                Label(section.title, systemImage: section == app.settingsSection ? "checkmark" : section.symbol)
                            }
                        }
                    } label: {
                        Label(L10n.pick("Разделы", "Sections"), systemImage: "sidebar.left")
                    }.menuStyle(.borderedButton).fixedSize()
                    search
                }
                if searching { results.frame(maxHeight: 150) }
            }.padding(.horizontal, 16).padding(.vertical, 10)
        } else {
            VStack(alignment: .leading, spacing: 12) {
                Text(L10n.text("Настройки")).font(.system(size: 18, weight: .semibold))
                    .padding(.leading, 7).padding(.top, 10)
                search
                results
                HStack(spacing: 8) {
                    CubeEmblem().frame(width: 21, height: 24)
                    VStack(alignment: .leading, spacing: 1) {
                        Text("Proto-Mind").font(.system(size: 12, weight: .medium))
                        Text(NativeSettingsView.versionText).font(.system(size: 11))
                    }
                }.foregroundStyle(.secondary).padding(6)
            }.padding(13).frame(width: 210)
                .workspaceBackground(NativeTheme.sidebar)
        }
    }

    private var results: some View {
        let items = SettingsDestination.matches(query)
        return ScrollView {
            VStack(alignment: .leading, spacing: 3) {
                if items.isEmpty {
                    Text(L10n.pick("Попробуйте другое слово", "Try another search"))
                        .font(.callout).foregroundStyle(.secondary).padding(7)
                }
                ForEach(items) { destination in
                    if !searching {
                        switch destination {
                        case .page(.models): group(L10n.pick("Помощник", "Assistant"))
                        case .page(.appearance): group(L10n.pick("Интерфейс", "Interface"))
                        case .page(.services): group(L10n.pick("Система", "System"))
                        default: EmptyView()
                        }
                    }
                    row(destination)
                }
            }.frame(maxWidth: .infinity, alignment: .leading)
        }.scrollBounceBehavior(.basedOnSize)
    }

    private func group(_ title: String) -> some View {
        Text(title).font(.system(size: 11, weight: .medium)).foregroundStyle(.secondary)
            .padding(.leading, 9).padding(.top, 9).padding(.bottom, 3)
    }

    private func row(_ destination: SettingsDestination) -> some View {
        let current: SettingsDestination = app.settingsConnection.map { .connection($0) } ?? .page(app.settingsSection)
        let selected = destination == (searching ? current : .page(app.settingsSection))
        return Button { go(destination) } label: {
            HStack(spacing: 10) {
                Image(systemName: destination.symbol).frame(width: 18)
                    .foregroundStyle(selected ? PanelDesign.tint : NativeTheme.accent.opacity(0.8))
                Text(destination.title).font(.system(size: 13, weight: selected ? .semibold : .regular))
                    .multilineTextAlignment(.leading)
            }.frame(maxWidth: .infinity, minHeight: 34, alignment: .leading).padding(.horizontal, 9)
                .background(selected ? PanelDesign.tint.opacity(0.13) : .clear, in: RoundedRectangle(cornerRadius: 9))
        }.buttonStyle(.nativeHover)
            .accessibilityAddTraits(selected ? .isSelected : [])
    }
}
