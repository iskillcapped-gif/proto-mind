import SwiftUI

struct LocalDataSettings: View {
    @ObservedObject var app: AppModel
    @ObservedObject var accounts: CodexAccounts
    @State private var catalog: LocalDataCatalog?
    @State private var refreshID = UUID()
    @State private var review: LocalAction?
    @State private var notice: String?

    init(app: AppModel) { self.app = app; self.accounts = app.codexAccounts }
    private var guest: Bool { app.serviceClient.configuration.isGuest }
    private var protected: Bool { app.store.protection.active }

    var body: some View {
        Section {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    Text(guest ? L10n.pick("Временный профиль", "Temporary profile") : L10n.pick("На этом Mac", "On this Mac"))
                        .font(.headline)
                    Spacer()
                    if let catalog {
                        Text((catalog.limited ? "≈ " : "") + BrowserDownload.display(catalog.total))
                            .monospacedDigit().font(.headline)
                    } else { ProgressView().controlSize(.small) }
                    Button { refreshID = UUID() } label: { Image(systemName: "arrow.clockwise") }
                        .help(L10n.text("Обновить")).accessibilityLabel(L10n.text("Обновить"))
                }
                if let catalog {
                    meter(catalog)
                    Text(L10n.pick("Оценка по файлам ПМ. Данные WebKit, сами загрузки и проекты в объём не входят.",
                                   "Estimated PM file sizes. Excludes WebKit data, downloaded files and projects."))
                        .font(.caption).foregroundStyle(.secondary)
                }
                if let notice { Label(notice, systemImage: "checkmark.circle").foregroundStyle(PanelDesign.tint) }
            }
            .padding(.vertical, 4)
            .task(id: refreshID) {
                let config = app.serviceClient.configuration
                let result = await Task.detached(priority: .utility) { LocalDataCatalog.scan(config) }.value
                if !Task.isCancelled { catalog = result }
            }
            .workspaceSheet(item: $review) { action in
                LocalDataReview(app: app, action: action) {
                    refreshID = UUID()
                    notice = L10n.pick("Готово", "Done")
                }
            }
            if !guest {
                SettingsRow(title: protected ? L10n.pick("История зашифрована", "History encrypted") : L10n.pick("История без шифрования", "Unencrypted history"),
                            detail: L10n.pick("Сообщения, черновики и снимки истории", "Messages, drafts and history snapshots") + " · " + size(catalog?.history),
                            symbol: protected ? "lock.shield" : "lock.open", symbolColor: protected ? PanelDesign.tint : .secondary) {
                    Button(protected ? L10n.pick("Расшифровать…", "Decrypt…") : L10n.pick("Зашифровать…", "Encrypt…")) {
                        review = .protect(!protected)
                    }
                }
                SettingsRow(title: LocalAction.guest.title,
                            detail: L10n.pick("Отдельный профиль до выхода из гостевого окна", "A separate profile until the guest session ends"),
                            symbol: LocalAction.guest.symbol) {
                    Button(L10n.pick("Открыть…", "Open…")) { review = .guest }
                }
            }
            SettingsRow(title: L10n.pick("Файлы из браузера", "Browser files"),
                        detail: L10n.pick("Включая загрузки из веб-мессенджеров", "Includes web messenger downloads"),
                        symbol: "arrow.down.circle") {
                BrowserDownloadButton(downloads: app.downloads, app: app, labeled: true)
            }
        } header: { Text(L10n.pick("Локальные данные", "Local data")) }

        Section {
            clean(.attachments, L10n.pick("Вложения в библиотеке", "Saved attachment copies"), catalog?.attachments)
            clean(.logs, L10n.pick("Журналы задач", "Task logs"), catalog?.logs)
            clean(.checkpoints, L10n.pick("Снимки истории", "History snapshots"), catalog?.checkpoints)
            clean(.copies, L10n.pick("Копии для восстановления", "Recovery copies"), catalog?.copies)
            SettingsRow(title: L10n.pick("Браузер и мессенджеры", "Browser and messengers"),
                        detail: L10n.pick("Вкладки, кэш, входы на сайтах и подсказки", "Tabs, cache, website sessions and suggestions"), symbol: "globe") {
                Button(L10n.pick("Очистить…", "Clear…")) { review = .web }
            }
        } header: { Text(L10n.pick("Освободить место", "Free up space")) }
        footer: { Text(L10n.pick("Перед удалением можно проверить, что изменится.", "Review what changes before anything is deleted.")) }

        if !guest {
            Section {
                ForEach(accounts.items) { connection in
                    profile(.codex(connection.accountID), label: "ChatGPT · " + (connection.label == "Основной" || connection.label == "Main" ? L10n.pick("Основной", "Main") : connection.label))
                }
                if let catalog {
                    ForEach(catalog.extraAccounts.filter { id in !accounts.items.contains { $0.accountID == id } }, id: \.self) { id in
                        profile(.codex(id), label: L10n.pick("ChatGPT вне списка · ", "Unlisted ChatGPT · ") + id.uuidString.prefix(8))
                    }
                }
                profile(.claude, label: "Claude")
            } header: { Text(L10n.pick("Локальные профили", "Local profiles")) }
            footer: { Text(L10n.pick("Удаление с этого Mac не закрывает аккаунт у провайдера. Диалоги можно сохранить.",
                                     "Removal from this Mac leaves the provider account intact. You can keep your conversations.")) }
            Section {
                SettingsRow(title: L10n.pick("Вернуться к первому запуску", "Start over"),
                            detail: L10n.pick("После подтверждения ПМ удалит свои данные этого профиля.", "After confirmation PM deletes this profile’s local data."),
                            symbol: "arrow.counterclockwise.circle", symbolColor: .orange) {
                    Button(L10n.pick("Сбросить ПМ…", "Reset PM…"), role: .destructive) { review = .reset }
                }
            }
        }
    }

    private func profile(_ login: LocalLogin, label: String) -> some View {
        let count = app.currentHistoryArchive.conversations.filter { $0.listedInDataReview && login.owns($0) }.count
        return SettingsRow(title: label,
                           detail: L10n.pick("Чатов  \(count)", "Chats  \(count)") + " · " + size(catalog.map { $0.accounts[login.id] ?? 0 }),
                           symbol: "person.crop.circle") {
            Button(L10n.pick("Удалить…", "Remove…")) { review = .login(login, label) }
                .accessibilityLabel(L10n.pick("Удалить профиль ", "Remove profile ") + label)
        }
    }

    private func size(_ value: Int64?) -> String { value.map(BrowserDownload.display) ?? "…" }

    private func clean(_ action: LocalAction, _ name: String, _ bytes: Int64?) -> some View {
        SettingsRow(title: name, detail: size(bytes), symbol: action.symbol) {
            Button(L10n.pick("Очистить…", "Clear…")) { review = action }.disabled(bytes == nil || bytes == 0)
                .accessibilityLabel(action.title)
        }
    }

    private func meter(_ c: LocalDataCatalog) -> some View {
        let data: [(String, Int64, Color)] = [
            (L10n.pick("Диалоги", "Chats"), c.history, PanelDesign.tint),
            (L10n.pick("Профили", "Profiles"), c.accounts.values.reduce(0, +), Color.blue),
            (L10n.pick("Память", "Memory"), c.memory, Color.purple),
            (L10n.pick("Студия", "Studio"), c.studio, Color.indigo),
            (L10n.pick("Копии и журналы", "Copies and logs"), c.logs + c.checkpoints + c.copies + c.attachments, Color.orange)
        ]
        return VStack(alignment: .leading, spacing: 10) {
            GeometryReader { geometry in
                HStack(spacing: 0) {
                    ForEach(data.indices, id: \.self) { index in
                        data[index].2.frame(width: geometry.size.width * CGFloat(data[index].1) / CGFloat(max(1, c.total)))
                    }
                }
            }.frame(height: 7).background(.quaternary).clipShape(Capsule()).accessibilityHidden(true)
            PanelWrap(spacing: 12) {
                ForEach(data.indices, id: \.self) { index in
                    HStack(spacing: 5) {
                        Circle().fill(data[index].2).frame(width: 7, height: 7)
                        Text(data[index].0 + " " + BrowserDownload.display(data[index].1)).foregroundStyle(.secondary)
                    }.font(.caption)
                }
            }
        }
    }
}
