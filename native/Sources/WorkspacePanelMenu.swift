import SwiftUI

/// Submenus replace this list in place, so even narrow companion windows contain
/// the whole interaction instead of spawning another menu beside the window.
struct WorkspacePanelMenu: View {
    @ObservedObject var model: AppModel
    let panel: WorkspacePanelModel
    let activate: () -> Void
    let dismiss: () -> Void
    let chooseCLI: () -> Void
    @State private var page: Page = .root
    @State private var query = ""

    private enum Page { case root, conversations, messengers, cli }
    private var title: String {
        switch page {
        case .root: return L10n.text("Добавить вкладку")
        case .conversations: return L10n.pick("Открыть чат", "Open chat")
        case .messengers: return L10n.pick("Мессенджеры", "Messengers")
        case .cli: return L10n.pick("Инструменты CLI", "CLI tools")
        }
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 8) {
                if page != .root {
                    Button { page = .root; query = "" } label: { Image(systemName: "chevron.left") }
                        .buttonStyle(.nativeHover(minSize: 26)).accessibilityLabel(L10n.text("Назад"))
                }
                Text(title).font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(.secondary).accessibilityAddTraits(.isHeader)
            }.padding(.horizontal, page == .root ? 10 : 3).padding(.vertical, page == .root ? 7 : 3)
            Divider().padding(.bottom, 3)
            switch page {
            case .root:
                row(L10n.pick("Новый чат", "New chat"), "square.and.pencil") { model.newPanelConversation(in: panel) }
                branch(L10n.pick("Открыть чат", "Open chat"), icon: "clock", to: .conversations)
                Divider().padding(.vertical, 3)
                row(L10n.pick("Студия", "Studio"), "movieclapper", detail: L10n.pick("Видео, музыка и звук", "Video, music and sound")) {
                    model.openStudioTab(in: panel)
                }
                row(L10n.text("Браузер"), "globe") { panel.openBrowser() }
                branch(L10n.pick("Мессенджеры", "Messengers"), icon: "message", to: .messengers)
                row(L10n.text("Терминал"), "terminal") { panel.openTerminal(in: model) }
                branch(L10n.pick("Инструменты CLI", "CLI tools"), icon: "chevron.left.forwardslash.chevron.right", to: .cli)
                Divider().padding(.vertical, 4)
                row(L10n.text("Открыть файл…"), "doc") { model.chooseWorkspaceDocument(in: panel) }
                    .disabled(model.operationBusy)
                row(L10n.pick("Файлы проекта", "Project files"), "folder", detail: model.conversations.first(where: { $0.id == (panel.sourceConversationID ?? model.selectedID) })?.workspacePath.map { ($0 as NSString).lastPathComponent }) { model.showProjectFiles(in: panel) }
            case .conversations:
                let term = query.trimmingCharacters(in: .whitespacesAndNewlines)
                let chats = model.listedConversations.filter { !$0.archived &&
                    (term.isEmpty || $0.displayTitle.localizedStandardContains(term) ||
                        ($0.workspacePath as NSString?)?.lastPathComponent.localizedStandardContains(term) == true) }
                PanelSearch(prompt: L10n.pick("Чат или проект", "Chat or project"), query: $query)
                    .padding(.bottom, 4)
                if chats.isEmpty {
                    Text(term.isEmpty ? L10n.pick("Пока нет сохранённых чатов", "No saved chats yet")
                         : L10n.pick("Чатов не найдено", "No chats found")).font(.caption).foregroundStyle(.secondary).padding(10)
                }
                ForEach(chats.prefix(60)) { conversation in
                    row(conversation.displayTitle, "bubble.left", detail: conversation.workspacePath.map { ($0 as NSString).lastPathComponent }) {
                        panel.open(.conversation(conversation.id))
                    }
                }
                if chats.count > 60 {
                    Text(L10n.pick("Уточните поиск, чтобы увидеть другие чаты.", "Narrow your search to see more chats."))
                        .font(.caption).foregroundStyle(.secondary).padding(10)
                }
            case .messengers:
                ForEach(MessengerService.allCases) { service in
                    row(service.title, "message") { model.openMessenger(service, in: panel) }
                }
            case .cli:
                row("Claude Code", "terminal") {
                    if let path = TerminalLaunch.executable("claude") { panel.openTerminal(in: model, executable: path, arguments: []) }
                    else { panel.error = L10n.text("Claude Code не установлен. Установите CLI и войдите в свой аккаунт; затем откройте его здесь.") }
                }
                row(L10n.text("Выбрать исполняемый файл…"), "folder") { chooseCLI() }
            }
        }.padding(7)
    }

    private func row(_ title: String, _ icon: String, detail: String? = nil, action: @escaping () -> Void) -> some View {
        ComposerMenuRow(title: title, icon: icon, detail: detail) {
            dismiss()
            Task { @MainActor in await Task.yield(); activate(); action() }
        }
    }
    private func branch(_ title: String, icon: String, to next: Page) -> some View {
        ComposerMenuRow(title: title, icon: icon, forward: true) { page = next }
    }
}
