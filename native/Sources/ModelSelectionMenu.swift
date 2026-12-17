import AppKit
import SwiftUI

enum ModelSelectionPresentation {
    @MainActor static func localLabel(_ model: AppModel) -> String {
        if model.selected?.provider == "mock" { return L10n.text("Тестовый режим") }
        let selected = model.selected?.model ?? ""
        return selected.isEmpty ? model.providerLabel : selected
    }

    static func width(for label: String) -> CGFloat {
        min(220, ceil((label as NSString).size(withAttributes: [.font: NSFont.systemFont(ofSize: 12, weight: .medium)]).width) + 28)
    }
}

struct ModelSelectionMenu: View {
    @ObservedObject var model: AppModel
    @ObservedObject var claude: ClaudeAccountModel
    var conversationID: UUID? = nil
    private var context: ConversationComposerContext { ConversationComposerContext(app: model, id: conversationID ?? model.selectedID) }
    let openSettings: () -> Void
    @State private var open = false
    init(model: AppModel, conversationID: UUID? = nil, openSettings: @escaping () -> Void) {
        self.model = model; self.claude = model.claudeAccount; self.conversationID = conversationID; self.openSettings = openSettings
    }

    private var isCodex: Bool { context.conversation?.provider == "codex" }
    private var accountPrefix: String { isCodex && model.codexAccounts.items.count > 1 ? model.codexAccount(for: context.id).shortName + " · " : "" }
    private var title: String {
        isCodex ? "\(accountPrefix)\(context.modelLabel) · \(context.effortLabel)" : context.conversation?.provider == "claude"
            ? "\(localModelLabel) · \(ClaudeSelection.effortTitle(context.conversation?.reasoningEffort ?? ""))" : localModelLabel
    }
    private var styledTitle: Text {
        let override = context.conversation?.reasoningEffort ?? ""
        let persistent = override.isEmpty ? context.selectedModel?.defaultEffort == .persistent : override == "persistent"
        let effort = Text(" · \(context.effortLabel)").foregroundColor(persistent ? NativeTheme.persistentEffort : .secondary)
        let account = Text(accountPrefix).foregroundColor(.secondary)
        return isCodex
            ? Text("\(account)\(context.modelLabel)\(effort)")
            : context.conversation?.provider == "claude"
            ? Text("\(Text(localModelLabel))\(Text(" · " + ClaudeSelection.effortTitle(context.conversation?.reasoningEffort ?? "")).foregroundColor(.secondary))")
            : Text(localModelLabel)
    }

    var body: some View {
        Button { open.toggle() } label: {
            HStack(spacing: 5) {
                styledTitle.lineLimit(1).truncationMode(.middle)
                Image(systemName: "chevron.up").font(.system(size: 9, weight: .semibold))
            }.font(.system(size: 12, weight: .medium))
                .padding(.horizontal, 5)
                .frame(minWidth: 70, idealWidth: ModelSelectionPresentation.width(for: title), maxWidth: ModelSelectionPresentation.width(for: title), minHeight: 32)
                .contentShape(Rectangle())
        }.buttonStyle(.nativeHover).fixedSize(horizontal: false, vertical: true).help(title).disabled(context.busy)
            .accessibilityLabel(isCodex ? L10n.pick("Модель \(context.modelLabel), усилие \(context.effortLabel)", "Model \(context.modelLabel), effort \(context.effortLabel)") : L10n.pick("Модель \(localModelLabel)", "Model \(localModelLabel)"))
            .composerPopover(isPresented: $open, width: 346, trailing: true) {
                ModelSelectionChoices(model: model, conversationID: context.id, open: $open, openSettings: openSettings)
            }
            .task(id: context.conversation?.provider) {
                if context.conversation?.provider == "claude" { await claude.refresh(app: model) }
            }
    }

    private var localModelLabel: String { context.localLabel }
}

struct ModelSelectionChoices: View {
    @ObservedObject var model: AppModel
    @ObservedObject var claude: ClaudeAccountModel
    var conversationID: UUID? = nil
    private var context: ConversationComposerContext { ConversationComposerContext(app: model, id: conversationID ?? model.selectedID) }
    @Binding var open: Bool
    let openSettings: () -> Void
    @State private var effortTab: Bool
    @State private var sources: Bool
    @State private var accounts = false
    @Environment(\.workspacePresentations) private var presentations
    @State private var query = ""
    init(model: AppModel, conversationID: UUID? = nil, open: Binding<Bool>, effortTab: Bool = false,
         sources: Bool = false, openSettings: @escaping () -> Void) {
        self.model = model; self.claude = model.claudeAccount; self.conversationID = conversationID
        self._open = open; self.openSettings = openSettings
        _effortTab = State(initialValue: effortTab); _sources = State(initialValue: sources)
    }
    private var provider: String { context.conversation?.provider ?? "" }
    private var isCodex: Bool { provider == "codex" }
    private var selected: String { context.conversation?.model ?? "" }
    private var filter: String { query.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var connection: CodexAccountConnection { model.codexAccount(for: context.id) }
    private var external: ExternalAgent? { provider == "acp" ? model.externalAgents.find(context.conversation?.acpConnectionID) : nil }
    private var count: Int { isCodex ? context.models.count : external?.models.count ?? claude.snapshot?.models.count ?? 0 }
    private var currentName: String { isCodex ? context.modelLabel : context.localLabel }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if accounts, let id = context.id {
                accountPage(id)
            } else if sources, let id = context.id {
                Button { sources = false } label: {
                    Label(L10n.text("Источник модели"), systemImage: "chevron.left")
                        .font(.system(size: 14, weight: .semibold)).padding(.horizontal, 8).padding(.vertical, 6)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }.buttonStyle(.nativeHover).help(L10n.pick("Назад к моделям", "Back to models"))
                ConversationProviderChoices(app: model, connections: model.apiConnections, conversationID: id) { open = false }
            } else {
                header
                if isCodex, let id = context.id {
                    let current = model.codexAccount(for: id)
                    ComposerMenuRow(title: current.name, icon: "person.crop.circle",
                                    detail: current.account["email"].text.isEmpty ? nil : current.account["email"].text,
                                    forward: true) { accounts = true }
                        .background(PanelDesign.fill, in: RoundedRectangle(cornerRadius: 9))
                        .help(L10n.pick("Сменить аккаунт этого чата", "Switch account for this chat"))
                        .disabled(context.busy)
                        .task(id: current.id) {
                            if model.cloudConsent && current.account.isNull { await model.refreshAccount(current) }
                        }
                }
                if isCodex || provider == "claude" || external != nil {
                    if external?.efforts.isEmpty != true { ModelTabs(effort: $effortTab) }
                    if !effortTab && (count > 7 || !filter.isEmpty) {
                        PanelSearch(prompt: L10n.pick("Найти модель", "Find a model"), query: $query)
                    }
                }
                Group {
                    if isCodex { codexChoices }
                    else if provider == "claude" {
                        ClaudeModelChoices(app: model, account: claude, conversationID: context.id,
                                           effortTab: effortTab, filter: filter) { open = false }
                    } else if provider == "acp", let chat = context.conversation {
                        ExternalAgentChoices(app: model, chat: chat, connection: external, effort: effortTab, filter: filter) { open = false }
                    } else { otherChoices }
                }.disabled(context.busy)
                Divider().opacity(0.6)
                VStack(spacing: 1) {
                    if context.id != nil {
                        ComposerMenuRow(title: L10n.text("Источник модели"), icon: "square.stack.3d.up", forward: true) { sources = true }
                    }
                    if provider == "claude" {
                        ComposerMenuRow(title: L10n.pick("Подключение Claude…", "Claude connection…"), icon: "person.crop.circle") {
                            open = false
                            Task { @MainActor in await Task.yield(); model.settingsSection = .services; model.settingsConnection = .claude; openSettings() }
                        }
                    }
                    ComposerMenuRow(title: L10n.text("Настройки модели"), icon: "gearshape") {
                        open = false
                        Task { @MainActor in await Task.yield(); model.settingsSection = .models; openSettings() }
                    }
                }
            }
        }.padding(10)
    }

    private func accountPage(_ id: UUID) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Button { accounts = false } label: {
                Label(L10n.pick("Аккаунт этого чата", "Account for this chat"), systemImage: "chevron.left")
                    .font(.system(size: 14, weight: .semibold)).padding(8).frame(maxWidth: .infinity, alignment: .leading)
            }.buttonStyle(.nativeHover).help(L10n.pick("Назад к моделям", "Back to models"))
            ForEach(model.codexAccounts.items) { account in
                ComposerMenuRow(title: account.name, icon: "person.crop.circle", selected: connection === account,
                                detail: account.account["email"].text.isEmpty ? nil : account.account["email"].text) {
                    model.selectCodexAccount(account.accountID, conversationID: id)
                    open = false
                }.disabled(context.busy)
            }
            if model.codexAccounts.items.count > 1 {
                Text(L10n.pick("При смене аккаунта начнётся новая сессия с последними сообщениями чата. Модель и доступ к Mac нужно будет выбрать заново.",
                               "Switching accounts starts a new session with recent chat messages. Choose the model and Mac access again."))
                    .font(.system(size: 12)).foregroundStyle(.secondary).padding(8)
            }
            Divider()
            ComposerMenuRow(title: L10n.pick("Управлять аккаунтами…", "Manage accounts…"), icon: "person.2") {
                let destination = presentations
                open = false
                Task { @MainActor in
                    await Task.yield()
                    model.presentations.prepare("codexAccounts", in: destination ?? model.presentations)
                    model.codexAccountsConversationID = id
                    model.showCodexAccounts = true
                }
            }
        }
    }

    private var header: some View {
        HStack(spacing: 10) {
            PanelIcon(name: "sparkles", size: 32)
            VStack(alignment: .leading, spacing: 3) {
                Text(isCodex ? "ChatGPT" : context.providerLabel).font(.system(size: 14, weight: .semibold))
                Text(currentName).font(.system(size: 12)).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
            }
            Spacer(minLength: 2)
            if isCodex || provider == "claude" || provider == "ollama" {
                let busy = isCodex ? connection.connecting : provider == "claude" ? claude.refreshing || model.claudeAuthenticating : model.busy
                Button {
                    if isCodex {
                        let account = connection
                        Task { await model.refreshAccount(account) }
                    } else if provider == "claude" { Task { await claude.refresh(app: model, minimumInterval: 0) } }
                    else { Task { await model.checkOllama() } }
                } label: {
                    if busy { ProgressView().controlSize(.small) }
                    else { Image(systemName: "arrow.clockwise") }
                }.buttonStyle(.nativeHover).foregroundStyle(.secondary).disabled(busy)
                    .accessibilityLabel(L10n.text("Обновить доступные модели")).help(L10n.text("Обновить доступные модели"))
            }
        }.padding(.horizontal, 5).padding(.vertical, 4)
    }

    @ViewBuilder private var codexChoices: some View {
        if effortTab {
            ModelEffortChoices(levels: context.selectedModel?.efforts.map(\.rawValue) ?? [],
                               selected: context.conversation?.reasoningEffort ?? "",
                               defaultTitle: context.selectedModel?.defaultEffort?.title) {
                context.setEffort($0); open = false
            }
        } else {
            let visible = context.models.filter { filter.isEmpty || ($0.displayName + " " + $0.id).localizedStandardContains(filter) }
            VStack(spacing: 3) {
                ModelChoiceRow(title: L10n.text("Автоматически"),
                               detail: context.models.first(where: \.isDefault)?.displayName ?? L10n.text("По умолчанию для аккаунта"),
                               selected: selected.isEmpty) { context.setModel(""); open = false }
                ForEach(visible) { item in
                    ModelChoiceRow(title: item.displayName, selected: selected == item.id,
                                   acceptsImages: item.acceptsImages, acceptsAudio: item.acceptsAudio) {
                        context.setModel(item.id); open = false
                    }.help(item.id)
                }
                if !selected.isEmpty && context.selectedModel == nil {
                    SettingsNotice(text: L10n.format("\(selected) · недоступна")).padding(7)
                }
                if !filter.isEmpty && visible.isEmpty {
                    Text(L10n.pick("Модель не найдена", "No matching model")).font(.callout).foregroundStyle(.secondary).padding(6)
                } else if context.models.isEmpty && !connection.connecting {
                    Text(L10n.pick("Обновите список или проверьте вход в аккаунт.", "Refresh the list or check your sign-in."))
                        .font(.callout).foregroundStyle(.secondary).padding(6)
                }
            }
        }
    }

    @ViewBuilder private var otherChoices: some View {
        if provider == "ollama" {
            let names = model.ollamaStatus["models"].items.map(\.text).filter { !$0.isEmpty }
            ModelChoiceRow(title: L10n.text("Автоматически"), selected: selected.isEmpty) { context.setModel(""); open = false }
            ForEach(names, id: \.self) { name in
                ModelChoiceRow(title: name, selected: name == selected) { context.setModel(name); open = false }
            }
            if !selected.isEmpty && !names.contains(selected) {
                ModelChoiceRow(title: selected, selected: true) { open = false }
            }
            if names.isEmpty {
                Text(L10n.pick("Обновите список моделей на этом Mac.", "Refresh the list of models on this Mac."))
                    .font(.callout).foregroundStyle(.secondary).padding(6)
            }
        } else if provider == "api", let conversation = context.conversation {
            ForEach(model.apiConnections.items) { item in
                ModelChoiceRow(title: item.model, detail: item.name, selected: item.id == conversation.apiConnectionID) {
                    model.selectAPIConnection(item, conversationID: conversation.id); open = false
                }
            }
            if !model.apiConnections.items.contains(where: { $0.id == conversation.apiConnectionID }) {
                SettingsNotice(text: L10n.text("Выберите подключение")).padding(7)
            }
        } else {
            ModelChoiceRow(title: currentName, selected: true) { open = false }
        }
    }
}

struct CodexModelPicker: View {
    @ObservedObject var model: AppModel

    var body: some View {
        Picker(L10n.text("Модель Codex"), selection: Binding(get: { model.selected?.model ?? "" }, set: model.setModel)) {
            Text(L10n.text("По умолчанию для аккаунта")).tag("")
            ForEach(model.codexModels) { item in Text(item.displayName).tag(item.id) }
            if let selected = model.selected?.model, !selected.isEmpty, model.selectedCodexModel == nil {
                Text(L10n.format("\(selected) · недоступна")).tag(selected)
            }
        }.pickerStyle(.inline)
    }
}

struct CodexEffortPicker: View {
    @ObservedObject var model: AppModel

    var body: some View {
        Picker(L10n.text("Усилие рассуждения"), selection: Binding(get: { model.selected?.reasoningEffort ?? "" }, set: model.setReasoningEffort)) {
            Text(model.selectedCodexModel?.defaultEffort.map { L10n.format("По умолчанию · \($0.title)") } ?? L10n.text("По умолчанию")).tag("")
            ForEach(model.availableReasoningEfforts) { effort in
                Text(effort.title).foregroundColor(effort == .persistent ? NativeTheme.persistentEffort : nil).tag(effort.rawValue)
            }
            if let selected = model.selected?.reasoningEffort, !selected.isEmpty,
               !model.availableReasoningEfforts.contains(where: { $0.rawValue == selected }) {
                Text(L10n.format("\(selected) · недоступно")).tag(selected)
            }
        }.pickerStyle(.inline)
    }
}
