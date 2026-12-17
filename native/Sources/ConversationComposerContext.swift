import Foundation

@MainActor
struct ConversationComposerContext {
    let app: AppModel
    let id: UUID?
    var conversation: Conversation? { app.conversations.first { $0.id == id } }
    var state: ConversationExecution? { id.flatMap { app.executions[$0] } }
    var busy: Bool { app.operationBusy || state?.running == true }
    var draft: String { id == app.selectedID ? app.composer : conversation?.draft ?? "" }
    var hasAttachments: Bool { conversation.map { !$0.pendingFiles.isEmpty || !$0.pendingImages.isEmpty || !$0.pendingPDFs.isEmpty || !$0.pendingVideos.isEmpty } ?? false }
    var hasInput: Bool { !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || hasAttachments }
    var canUpdate: Bool { state.map(app.canUpdateTask) == true }
    var showsStop: Bool { state?.running == true && (state?.preparationID != nil || state?.flow.maintaining == true || !hasInput || !AppModel.updatableProviders.contains(conversation?.provider ?? "")) }
    var canEditAttachments: Bool {
        conversation?.archived == false && id.flatMap { app.videoImports[$0] } == nil && !app.operationBusy && (canUpdate || (state?.running != true && state?.client.turnOutstanding != true))
    }
    var canSend: Bool {
        hasInput && conversation?.provider != "detached" && conversation?.archived == false && !app.operationBusy && (!busy || canUpdate)
            && !app.historyPersistence.blocksSubmission && !app.store.writeBlocked
            && !app.checkingAttachments(id) && !app.loadingImagePreview && !app.loadingPDFPreview
            && app.imagePreview == nil && app.pdfPreview == nil && app.attachmentDropPreview == nil
    }
    var fullAccess: Bool { conversation.map(app.hasAgentAccessSelection) == true }
    var models: [CodexModelOption] { id.map { app.codexModels(for: $0) } ?? [] }
    var selectedModel: CodexModelOption? {
        guard let conversation else { return nil }
        return conversation.model.isEmpty ? models.first(where: \.isDefault) : models.first { $0.id == conversation.model }
    }
    var modelLabel: String { selectedModel?.displayName ?? (conversation?.model.isEmpty == false ? conversation!.model : "Codex") }
    var effortLabel: String {
        let value = conversation?.reasoningEffort ?? ""
        return value.isEmpty ? selectedModel?.defaultEffort?.title ?? L10n.text("Авто") : CodexReasoningEffort(rawValue: value)?.title ?? value
    }
    var providerLabel: String {
        switch conversation?.provider {
        case "detached": return L10n.pick("Выберите модель", "Choose a model")
        case "acp": return app.externalAgents.find(conversation?.acpConnectionID)?.name ?? "ACP"
        case "api": return L10n.text("Модель через API")
        case "codex": return L10n.text("Codex · облако")
        case "claude": return "Claude"
        case "mock": return L10n.text("Тестовый режим")
        default: return L10n.text("Ollama · локально")
        }
    }
    var localLabel: String {
        if let chat = conversation, chat.provider == "acp", let item = app.externalAgents.find(chat.acpConnectionID) {
            let name = item.models.first { $0["id"].text == chat.model }?["name"].text ?? chat.model
            let effort = item.efforts.first { $0["id"].text == chat.reasoningEffort }?["name"].text ?? chat.reasoningEffort
            return [item.name, name, effort].filter { !$0.isEmpty }.joined(separator: " · ")
        }
        if conversation?.provider == "claude" { return app.claudeAccount.label(for: conversation?.model ?? "") }
        return conversation?.provider == "mock" || conversation?.model.isEmpty != false ? providerLabel : conversation!.model
    }
    var warning: String? {
        guard conversation?.provider == "codex", !models.isEmpty else { return nil }
        if conversation?.model.isEmpty == false && selectedModel == nil { return L10n.text("Сохранённая модель недоступна в текущем каталоге. Выберите другую: автоматической подмены не будет.") }
        if let effort = conversation?.reasoningEffort, !effort.isEmpty, selectedModel?.efforts.contains(where: { $0.rawValue == effort }) != true {
            return L10n.text("Сохранённое усилие больше не поддерживается. Выберите доступное или сбросьте настройки.")
        }
        return nil
    }
    func setProvider(_ value: String) {
        guard let id else { return }
        if id == app.selectedID { app.setProvider(value) } else { app.configureConversation(id, provider: value) }
    }
    func resetSelection() {
        guard let id, conversation?.provider == "codex" else { return }
        if id == app.selectedID { app.resetCodexSelection() } else { app.configureConversation(id, model: "", effort: "") }
    }
    func setModel(_ value: String) {
        guard let id else { return }
        if id == app.selectedID { app.setModel(value) } else { app.configureConversation(id, model: value) }
    }
    func setEffort(_ value: String) {
        guard let id else { return }
        if id == app.selectedID { app.setReasoningEffort(value) } else { app.configureConversation(id, effort: value) }
    }
    func setDraft(_ value: String) { if let id { app.setConversationDraft(value, id: id) } }
    func set(_ key: WritableKeyPath<Conversation, Bool>, _ value: Bool) {
        guard !busy, let index = app.conversations.firstIndex(where: { $0.id == id }), !app.conversations[index].archived else { return }
        app.conversations[index][keyPath: key] = value
        app.invalidateContextPreview(); app.persist()
    }
}
