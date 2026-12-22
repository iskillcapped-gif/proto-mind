import SwiftUI

extension LocalAction {
    var title: String {
        switch self {
        case .login: return L10n.pick("Удалить профиль с Mac", "Remove profile from this Mac")
        case .reset: return L10n.pick("Сбросить Proto-Mind", "Reset Proto-Mind")
        case .protect(let on): return on ? L10n.pick("Зашифровать историю", "Encrypt history")
                                         : L10n.pick("Расшифровать историю", "Decrypt history")
        case .guest: return L10n.pick("Гостевое окно", "Guest window")
        case .checkpoints: return L10n.pick("Очистить снимки истории", "Clear history snapshots")
        case .attachments: return L10n.pick("Удалить копии вложений", "Remove attachment copies")
        case .copies: return L10n.pick("Удалить резервные копии", "Delete recovery copies")
        case .logs: return L10n.pick("Очистить журналы задач", "Clear task logs")
        case .web: return L10n.pick("Очистить данные сайтов", "Clear website data")
        }
    }
    var symbol: String {
        switch self {
        case .login: return "person.crop.circle.badge.minus"
        case .reset: return "arrow.counterclockwise.circle"
        case .protect(let on): return on ? "lock.shield" : "lock.open"
        case .guest: return "person.crop.circle.dashed"
        case .checkpoints: return "clock.arrow.circlepath"
        case .attachments: return "paperclip"
        case .copies: return "externaldrive"
        case .logs: return "text.book.closed"
        case .web: return "globe"
        }
    }
    var impactText: String {
        switch self {
        case .login:
            return L10n.pick("ПМ удалит локальные данные входа, настройки и резервные копии CLI этого профиля. В сохранённых чатах очистится очередь, отключатся полный доступ и управление с iPhone и через Telegram.",
                             "PM removes this local sign-in, settings and its CLI backup files. Retained chats lose queued tasks, full access, iPhone and Telegram sharing.")
        case .reset:
            return L10n.pick("Будут удалены чаты, черновики, память, навыки, журналы, встроенные копии, локальные входы, данные сайтов, настройки ПМ, список загрузок, ключи ПМ и привязки устройств этого профиля. ПМ откроется как при первом запуске.",
                             "Deletes this profile’s chats, drafts, memory, skills, logs, internal copies, local logins, website data, PM settings, download list, PM keys and paired devices. PM will open at first launch.")
        case .protect(let on):
            return on ? L10n.pick("ПМ зашифрует сообщения, черновики и снимки истории на этом Mac. Ключ хранится в Связке ключей. Для открытия истории понадобится исходный ключ.",
                                  "Encrypts messages, drafts and local history snapshots on this Mac. You need the original key in Keychain to open this history.")
            : L10n.pick("ПМ сохранит сообщения, черновики и снимки истории в открытом виде. Ключ останется в Связке ключей для старых копий.",
                        "PM will store messages, drafts and history snapshots as plain text. The key stays in Keychain for older copies.")
        case .guest:
            return L10n.pick("Откроется отдельное окно со своей историей, памятью и входами. Выберите «Завершить сеанс» или выйдите через ⌘Q в гостевом окне, чтобы удалить его временный профиль.",
                             "Opens a separate window with its own chats, memory and logins. Choose End session or press ⌘Q in the guest window to remove the temporary profile.")
        case .checkpoints:
            return L10n.pick("ПМ удалит встроенные снимки диалогов, включая копии до восстановления. Откатиться к ним больше не получится.",
                             "Removes internal chat snapshots, including pre-recovery copies. You can no longer undo changes with those snapshots.")
        case .attachments:
            return L10n.pick("Удалятся локальные копии отправленных файлов из библиотеки. Если оригинал перемещён, старое вложение может больше не открыться.",
                             "Removes copies of sent files from the library. If you moved the original, an older attachment might stop opening.")
        case .copies:
            return L10n.pick("Будут удалены локальные копии окна и данных, созданные для отката при восстановлении. Копии незавершённых восстановлений защищены.",
                             "Removes internal recovery copies of your window and data. Incomplete restores are protected.")
        case .logs:
            return L10n.pick("Исчезнут детали успешно завершённых задач. Из истории нельзя будет открыть их журнал и проверить ход по нему.",
                             "Deletes the logs for completed tasks. You will no longer be able to open those logs or verify turns using them.")
        case .web:
            return L10n.pick("Закроются вкладки браузера и мессенджеров ПМ. Исчезнут подсказки посещённых сайтов, кэш и локальные сеансы Telegram Web и WhatsApp Web. Сохраните текст открытых форм до очистки.",
                             "Closes PM browser and messenger tabs and removes recent sites, cache and local Telegram Web and WhatsApp Web sessions. Save open forms first.")
        }
    }
    var scope: String {
        switch self {
        case .login:
            return L10n.pick("Остальные профили и аккаунт у провайдера сохранятся. Общая память, копии вложений, полные резервные копии и экспорты могут содержать старые данные.",
                             "Other profiles and the provider account stay. Shared memory, attachment copies, full backups and exports may contain older data.")
        case .reset:
            return L10n.pick("Проекты, файлы в «Загрузках», экспорты и облачные аккаунты сохранятся. После удаления ключа старые зашифрованные копии нельзя будет открыть. Сохраните нужные диалоги отдельно до сброса.",
                             "Project files, downloaded files, exports and cloud accounts stay. You cannot open old encrypted copies after the key is removed. Export any chats you want to keep first.")
        case .protect:
            return L10n.pick("Индекс истории, записи провайдеров, память, вложения, журналы, экспорты и ранее созданные полные копии не меняются. Не закрывайте ПМ до завершения операции.",
                             "The index, provider records, memory, attachments, logs, exports and earlier full backups are unchanged. Keep your Keychain accessible and let the operation finish.")
        case .guest:
            return L10n.pick("Гость работает в вашей учётной записи macOS. Ему доступны файлы Mac в пределах прав системы. Скачанные файлы, изменения проектов и записи у провайдеров останутся. При аварийном выходе возможны остатки временных данных.",
                             "The guest runs under your macOS user and can access files as permitted by the system. Downloads, project changes and provider records stay. A crash may leave temporary data behind.")
        case .web: return L10n.pick("Safari, внешние браузеры, загрузки и переписка в облаке сохранятся.", "Safari, external browsers, downloads and cloud messages stay.")
        case .logs: return L10n.pick("Останутся чаты и записи с ошибками или неизвестным результатом.", "Chats, failed and uncertain runs stay.")
        default: return L10n.pick("Текущие диалоги, оригиналы файлов и экспорты сохранятся.", "Current chats, original files and exports stay.")
        }
    }
}

struct LocalDataReview: View {
    @ObservedObject var app: AppModel
    let action: LocalAction
    var finished: () -> Void = {}
    @WorkspaceDismiss private var dismiss
    @State private var impact: LocalImpact?
    @State private var deleteChats = false
    @State private var confirmation = ""
    @State private var progress = false
    @State private var failure: String?

    private var canApply: Bool {
        guard let impact, !progress, failure == nil else { return false }
        switch action {
        case .reset: return confirmation == "RESET"
        case .copies, .logs, .attachments, .checkpoints: return !impact.files.isEmpty
        default: return true
        }
    }
    private var applyLabel: String {
        if action.restart { return L10n.pick("Удалить и перезапустить", "Delete and restart") }
        if action == .guest { return L10n.pick("Открыть окно", "Open window") }
        if case .protect = action { return action.title }
        return L10n.pick("Очистить", "Clear")
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 15) {
            PanelHeading(title: action.title, symbol: action.symbol, compact: true,
                         color: action.destructive ? .orange : PanelDesign.tint)
            ScrollView {
                VStack(alignment: .leading, spacing: 13) {
                    if case .login(_, let name) = action { Text(name).font(.headline).textSelection(.enabled) }
                    Text(action.impactText).lineSpacing(3)
                    if let impact { details(impact) }
                    else if failure == nil { ProgressView().controlSize(.small) }
                    Text(action.scope).foregroundStyle(.secondary).lineSpacing(3)
                    if action.restart {
                        Label(L10n.pick("Окна этого профиля закроются. ПМ перезапустится.", "This profile’s windows will close and PM will restart."),
                              systemImage: "arrow.clockwise")
                    }
                    if action == .reset {
                        Text(L10n.pick("Чтобы удалить данные, введите RESET", "To delete your data, type RESET"))
                            .fontWeight(.medium)
                        TextField("RESET", text: $confirmation).textFieldStyle(.roundedBorder)
                            .autocorrectionDisabled()
                    }
                    if let failure { Text(failure).foregroundStyle(.orange).textSelection(.enabled) }
                }.frame(maxWidth: .infinity, alignment: .leading).disabled(progress)
            }
            Divider()
            HStack {
                if progress { ProgressView().controlSize(.small) }
                if failure != nil {
                    Button(L10n.pick("Проверить ещё раз", "Review again")) { Task { await reload() } }
                        .disabled(progress)
                }
                Spacer()
                Button(L10n.text("Отмена")) { dismiss() }.keyboardShortcut(.cancelAction).disabled(progress)
                Button(applyLabel, role: action.destructive ? .destructive : nil) {
                    Task { await apply() }
                }.buttonStyle(.borderedProminent).tint(action.destructive ? Color.red : PanelDesign.tint)
                    .disabled(!canApply)
            }
        }.padding(22).workspacePageSize(width: 535, height: action.restart ? 565 : 390)
            .interactiveDismissDisabled(progress).task { await reload() }
    }

    @ViewBuilder private func details(_ info: LocalImpact) -> some View {
        if action != .guest {
            VStack(alignment: .leading, spacing: 8) {
                switch action {
                case .login, .reset, .protect:
                    Text(L10n.pick("Чатов  \(info.listed)    Сообщений  \(info.messages)",
                                   "Chats  \(info.listed)    Messages  \(info.messages)")).fontWeight(.medium)
                    if action.restart {
                        Text(L10n.pick("В очереди  \(info.queued)    С полным доступом  \(info.grants)",
                                       "Queued  \(info.queued)    Full access  \(info.grants)")).foregroundStyle(.secondary)
                    }
                    if action == .reset {
                        let size = ByteCountFormatter.string(fromByteCount: info.studioBytes, countStyle: .file)
                        let amount = (info.studioEstimateLimited ? L10n.pick("не менее ", "at least ") : "") + size
                        Text(L10n.pick("Студия · \(amount). Удалятся локальные копии, результаты, задания и настройки. Сохраните нужные работы вне ПМ.",
                                       "Studio · \(amount). Local copies, results, jobs and settings will be deleted. Export work you want to keep outside PM."))
                            .foregroundStyle(.orange)
                    }
                    if case .login = action, info.listed > 0 {
                        ForEach(Array(info.names.enumerated()), id: \.offset) { _, name in
                            Text("•  " + name).lineLimit(1).foregroundStyle(.secondary)
                        }
                        if info.listed > info.names.count { Text("+ \(info.listed - info.names.count)") }
                        Divider()
                        Picker(L10n.pick("Диалоги", "Conversations"), selection: $deleteChats) {
                            Text(L10n.pick("Оставить чаты и выбрать модель позже", "Keep offline until I choose a model")).tag(false)
                            Text(L10n.pick("Удалить эти чаты и их журналы", "Delete these chats and their logs")).tag(true)
                        }.pickerStyle(.radioGroup).labelsHidden()
                    }
                case .web:
                    Text(L10n.pick("Вкладок  \(info.files.count)    Недавних сайтов  \(info.sites)",
                                   "Tabs  \(info.files.count)    Recent sites  \(info.sites)"))
                case .guest: EmptyView()
                default:
                    Text(info.files.isEmpty ? L10n.pick("Нет подходящих данных для очистки.", "Nothing eligible for cleanup.")
                         : L10n.pick("Объектов для удаления  \(info.files.count)", "Items to remove  \(info.files.count)"))
                }
            }
            .monospacedDigit().frame(maxWidth: .infinity, alignment: .leading)
            .padding(14).background(.primary.opacity(0.055), in: RoundedRectangle(cornerRadius: 12))
        }
    }

    @MainActor private func reload() async {
        deleteChats = false; confirmation = ""; failure = nil; impact = nil
        do { impact = try await LocalImpact.preview(action, app: app) }
        catch { failure = error.localizedDescription }
    }

    @MainActor private func apply() async {
        guard let impact, canApply else { return }
        progress = true
        defer { progress = false }
        do {
            try await app.performLocal(action, impact: impact, deleteChats: deleteChats, confirmation: confirmation)
            if !action.restart { finished(); dismiss() }
        } catch { failure = error.localizedDescription }
    }
}
