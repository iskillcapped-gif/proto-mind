import SwiftUI

struct ClaudeModelChoices: View {
    @ObservedObject var app: AppModel
    @ObservedObject var account: ClaudeAccountModel
    let conversationID: UUID?
    var effortTab: Bool = false
    var filter = ""
    let close: () -> Void
    @State private var custom = false
    @State private var customID = ""
    private var context: ConversationComposerContext { ConversationComposerContext(app: app, id: conversationID) }
    private var selection: String { context.conversation?.model ?? "" }
    private var option: ClaudeModelOption? { account.snapshot?.model(selection) }

    var body: some View {
        VStack(spacing: 3) {
            if effortTab {
                ModelEffortChoices(levels: (option?.efforts ?? []).filter { !$0.isEmpty },
                                   selected: context.conversation?.reasoningEffort ?? "") {
                    context.setEffort($0); close()
                }
            } else {
                ModelChoiceRow(title: L10n.text("Автоматически"), detail: account.snapshot?.model("").map { "\($0.title) · " + L10n.text("По умолчанию для аккаунта") }, selected: selection.isEmpty) {
                    context.setModel(""); close()
                }
                ForEach(visibleModels) { item in
                    ModelChoiceRow(title: item.title, detail: item.description == item.title ? nil : item.description, selected: item.matches(selection)) {
                        context.setModel(item.id); close()
                    }
                }
                if !selection.isEmpty, option == nil {
                    ModelChoiceRow(title: account.label(for: selection), detail: L10n.pick("Свой ID · доступность не подтверждена", "Custom ID · availability unconfirmed"), selected: true) { close() }
                }
                if account.snapshot?.models.isEmpty != false {
                    Text(account.refreshing ? L10n.text("Обновляю…") : L10n.pick("Каталог Claude пока недоступен. Проверьте подключение.", "Claude's catalog is unavailable. Check the connection."))
                        .font(.caption).foregroundStyle(.secondary).padding(8)
                } else if account.error != nil || account.snapshot?.modelsError.isEmpty == false {
                    Text(L10n.pick("Не удалось обновить каталог. Показаны последние данные.", "Could not refresh the catalog. Showing the last reading."))
                        .font(.caption).foregroundStyle(.secondary).padding(8)
                }
                if !filter.isEmpty && visibleModels.isEmpty {
                    Text(L10n.pick("Модель не найдена", "No matching model")).font(.callout).foregroundStyle(.secondary).padding(6)
                }
                Button { custom.toggle(); customID = selection } label: {
                    HStack { Text(L10n.pick("Указать ID модели…", "Enter a model ID…")); Spacer(); Image(systemName: custom ? "chevron.up" : "chevron.down") }
                        .font(.system(size: 12)).foregroundStyle(.secondary).padding(10).contentShape(Rectangle())
                }.buttonStyle(.nativeHover)
                if custom {
                    HStack {
                        TextField("claude-…", text: $customID).textFieldStyle(.roundedBorder).onSubmit(applyCustom)
                        Button(action: applyCustom) { Image(systemName: "checkmark") }.buttonStyle(.nativeHover).accessibilityLabel(L10n.pick("Выбрать модель", "Select model")).disabled(customID.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    }.padding(.horizontal, 8)
                }
            }
        }.task { await account.refresh(app: app) }
    }
    private func applyCustom() {
        let value = customID.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !value.isEmpty else { return }
        context.setModel(value); close()
    }
    private var visibleModels: [ClaudeModelOption] {
        (account.snapshot?.models ?? []).filter {
            !$0.isDefault && (filter.isEmpty || ($0.title + " " + $0.id).localizedStandardContains(filter))
        }
    }
}
