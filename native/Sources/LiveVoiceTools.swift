import Foundation

extension AppModel {
    var liveVoiceProjects: [String] {
        Array(Set(listedConversations.filter { !$0.archived }.compactMap(\.workspacePath))).sorted()
    }

    func liveVoiceTaskStatus(_ id: UUID) throws -> JSONValue {
        guard let conversation = conversations.first(where: { $0.id == id && !$0.archived }) else {
            throw NativeError.message(L10n.text("Диалог не найден или находится в архиве."))
        }
        let state = executions[id]
        let (status, answer) = conversation.taskResult(running: state?.running == true)
        return .object(["conversation_id": .string(id.uuidString), "title": .string(conversation.title),
            "status": .string(status), "access": .string(accessMode(conversation)),
            "project_path": conversation.workspacePath.map(JSONValue.string) ?? .null,
            "provider": .string(conversation.provider), "model": .string(conversation.model),
            "answer": .string(String((answer?.text ?? "").prefix(6000))),
            "answer_partial": .bool((answer?.text.count ?? 0) > 6000),
            "updates": .array((conversation.messages.last { $0.role == "user" }?.taskUpdates ?? []).map {
                .object(["id": .string($0.id.uuidString), "state": .string($0.state.rawValue)])
            })])
    }

    func executeLiveVoiceCall(_ call: LiveVoiceCall, session: UUID) async throws -> JSONValue {
        guard session == liveVoice.generation, !Task.isCancelled else { throw CancellationError() }
        guard cloudConsent, !privateBackupRestartRequired, !operationBusy else {
            throw NativeError.message(L10n.text("Сейчас управление задачами недоступно. Проверьте настройки и восстановление данных."))
        }
        try PrivateStateAccess.requireAvailable(serviceClient.configuration.stateDirectory)
        let args = call.arguments
        switch call.name {
        case "draft_automation":
            let text = args["text"].text
            guard (1...4000).contains(text.trimmingCharacters(in: .whitespacesAndNewlines).count),
                  automations.editor == nil, automations.blocked.isEmpty else { throw AutomationError("busy") }
            let shown = await automations.propose(text, in: selected, app: self,
                surface: presentations.currentDestination, voice: true, force: true,
                authorized: { session == self.liveVoice.generation })
            guard session == liveVoice.generation, shown, automations.editor != nil else { throw AutomationError("invalid") }
            return .object(["status": .string("draft_open"), "enabled": .bool(false)])
        case "list_projects":
            return .object(["status": .string("ok"), "projects": .array(liveVoiceProjects.map {
                .object(["name": .string(URL(fileURLWithPath: $0).lastPathComponent), "path": .string($0)])
            })])
        case "list_tasks":
            let recent = listedConversations.filter { !$0.archived }.sorted { $0.updatedAt > $1.updatedAt }
            let included = recent.filter { isRunning($0.id) || $0.id == selectedID }
                + recent.filter { !isRunning($0.id) && $0.id != selectedID }.prefix(60)
            let rows: [JSONValue] = included.map { conversation in
                .object(["id": .string(conversation.id.uuidString), "title": .string(conversation.title),
                    "project_path": conversation.workspacePath.map(JSONValue.string) ?? .null,
                    "running": .bool(isRunning(conversation.id)), "access": .string(accessMode(conversation))])
            }
            return .object(["status": .string("ok"), "selected_id": selectedID.map { .string($0.uuidString) } ?? .null,
                "tasks": .array(rows), "partial": .bool(included.count < recent.count)])
        case "open_task":
            let id = try voiceConversationID(args)
            guard canNavigateConversations else { throw NativeError.message(L10n.text("Дождитесь завершения выбора вложений или восстановления данных.")) }
            select(id)
            guard selectedID == id, !historyPersistence.blocksSubmission else { throw NativeError.message(L10n.text("Не удалось сохранить переключение диалога.")) }
            return try liveVoiceTaskStatus(id)
        case "create_task":
            guard canNavigateConversations, !historyPersistence.blocksSubmission, !store.writeBlocked else { throw NativeError.message(L10n.text("Сейчас нельзя создать новый диалог.")) }
            let path = args["project_path"].isNull ? nil : args["project_path"].text
            guard path == nil || liveVoiceProjects.contains(path!) else {
                throw NativeError.message(L10n.text("Эта папка ещё не открыта в Proto-Mind. Выберите её через «Открыть проект», затем повторите команду."))
            }
            let title = args["title"].text.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !title.isEmpty, title.count <= 160 else { throw NativeError.message(L10n.text("Нужно короткое название задачи.")) }
            flushDraft()
            guard !historyPersistence.blocksSubmission else { throw NativeError.message(L10n.text("Черновик не сохранён. Новый диалог не создан.")) }
            var conversation = Conversation()
            conversation.title = title; conversation.workspacePath = path
            conversation.provider = selected?.provider ?? "codex"; conversation.model = selected?.model ?? ""
            conversation.reasoningEffort = selected?.reasoningEffort ?? ""
            conversation.codexAccountID = selected?.codexAccountID
            conversation.apiConnectionID = selected?.apiConnectionID; conversation.acpConnectionID = selected?.acpConnectionID
            conversations.insert(conversation, at: 0)
            guard persist() else { conversations.removeAll { $0.id == conversation.id }; throw NativeError.message(L10n.text("Не удалось сохранить новый диалог.")) }
            select(conversation.id)
            return try liveVoiceTaskStatus(conversation.id)
        case "task_status": return try liveVoiceTaskStatus(voiceConversationID(args))
        case "stop_task":
            let id = try voiceConversationID(args)
            guard let state = executions[id], let request = state.activeRunID else {
                throw NativeError.message(L10n.text("У этой задачи нет активного запроса для остановки."))
            }
            let notice = try await requestStop(state, run: request)
            return .object(["status": .string("cancellation_requested"), "notice": notice, "conversation_id": .string(id.uuidString)])
        case "send_task_message":
            let id = try voiceConversationID(args)
            if !isRunning(id), await automations.propose(args["text"].text, in: conversations.first { $0.id == id },
                    app: self, surface: presentations.currentDestination, voice: true,
                    authorized: { session == self.liveVoice.generation }) {
                return .object(["status": .string(automations.editor != nil ? "draft_open" : "needs_attention"), "enabled": .bool(false)])
            }
            guard session == liveVoice.generation else { throw CancellationError() }
            return try await sendLiveVoiceTaskMessage(args["text"].text, id: id, session: session)
        case "list_browser_pages":
            liveVoice.listedPages.removeAll()
            return .object(["pages": .array(browserPages.compactMap { item in
                let tab = item.browser
                guard let url = tab.currentURL, !tab.webView.isLoading, tab.webView.url == url else { return nil }
                liveVoice.listedPages[tab.id] = (tab.navigationRevision, url)
                return .object(["browser_id": .string(tab.id.uuidString), "title": .string(tab.inventoryTitle),
                    "url": .string(tab.inventoryAddress),
                    "selected": .bool(item.panel.selected.map { if case .browser(let browser) = $0.content { return browser === item.browser }; return false } ?? false)])
            })])
        case "send_browser_page":
            let id = try voiceConversationID(args)
            guard let browserID = UUID(uuidString: args["browser_id"].text),
                  let listed = liveVoice.listedPages[browserID],
                  let browser = browserPages.first(where: { $0.browser.id == browserID })?.browser,
                  browser.navigationRevision == listed.revision, browser.webView.url == listed.address else {
                throw NativeError.message(L10n.pick("Страница изменилась или закрыта. Обновите список вкладок.", "The page changed or closed. List the tabs again."))
            }
            let binding = conversations.first(where: { $0.id == id }).map(workspaceToolBinding)
            let run = executions[id]?.activeRunID
            let snapshot = try await browser.capturePage()
            guard session == liveVoice.generation, !Task.isCancelled, cloudConsent, !operationBusy, !privateBackupRestartRequired,
                  browser.navigationRevision == listed.revision, snapshot.url == listed.address,
                  browserPages.contains(where: { $0.browser === browser }),
                  binding == conversations.first(where: { $0.id == id }).map(workspaceToolBinding),
                  run == executions[id]?.activeRunID,
                  conversations.contains(where: { $0.id == id && !$0.archived }) else {
                throw NativeError.message(L10n.pick("Условия отправки изменились. Страница не отправлена.", "The destination changed. The page was not sent."))
            }
            let message = try snapshot.message(instruction: args["text"].text, messenger: browser.messenger)
            return try await sendLiveVoiceTaskMessage(message, id: id, session: session)
        default: throw NativeError.message(L10n.text("Неизвестная голосовая команда."))
        }
    }

    /// Explicit voice input carries its own context and never consumes the editor.
    private func sendLiveVoiceTaskMessage(_ supplied: String, id: UUID, session: UUID) async throws -> JSONValue {
        try await sendExternalTaskMessage(supplied, id: id, authorized: { [weak self] in
            self?.liveVoice.generation == session && self?.cloudConsent == true
        }, finished: { [weak self] result in
            self?.liveVoice.taskFinished(id, session: session, result: result)
        })
    }

    /// Voice and paired remote input use the same execution and never consume an editor draft.
    func sendExternalTaskMessage(_ supplied: String, id: UUID, macVoice: Bool = false, delegatedBy: String? = nil,
                                 fromPairedDevice: Bool = false, expectedClaudeAccount: String? = nil,
                                 authorized: @escaping () -> Bool = { true },
                                 finished: ((JSONValue) -> Void)? = nil) async throws -> JSONValue {
        let text = supplied.trimmingCharacters(in: .whitespacesAndNewlines)
        guard authorized(), !text.isEmpty, text.unicodeScalars.count <= 20_000, !text.contains("\0"),
              !historyPersistence.blocksSubmission, !store.writeBlocked else { throw NativeError.message(L10n.text("Сообщение пустое, слишком большое или история требует восстановления.")) }
        let state = execution(for: id)
        if let expectedClaudeAccount {
            guard !state.running, NativeTurnReceipt.isHash(expectedClaudeAccount),
                  conversations.contains(where: { $0.id == id && $0.provider == "claude" }) else { throw CancellationError() }
        }
        if state.running {
            if delegatedBy != nil && conversations.first(where: { $0.id == id })?.provider == "codex" {
                throw NativeError.message(L10n.pick("Чат занят. Повторите передачу после ответа.", "Wait for the receiving chat to finish before delegating."))
            }
            guard !macVoice else { throw NativeError.message(L10n.pick("Этот чат уже занят.", "This chat is already busy.")) }
            return try enqueueVoiceTaskUpdate(text, execution: state,
                                              pairedAuthorization: fromPairedDevice ? authorized : nil)
        }
        func permitted() -> Bool {
            guard authorized(), !operationBusy, let chat = conversations.first(where: { $0.id == id && !$0.archived }) else { return false }
            return cloudConsent || (macVoice && (chat.provider == "ollama" || chat.provider == "mock"))
        }
        let launch = state.beginPreparation()
        do {
            try await prepareConversationAccount(state)
            guard state.preparationID == launch, authorized() else { throw CancellationError() }
            let description = try await state.client.request("describe", ["text": .string(text)])
            guard !description["blocked"].flag, !description["operator"].flag, !description["requires_confirmation"].flag else {
                throw NativeError.message(L10n.text("Команды изменения самого ядра выполняются через текстовый интерфейс с его подтверждениями."))
            }
            guard state.preparationID == launch, authorized() else { throw CancellationError() }
            try await ensureAgentAccess(for: state)
            try Task.checkCancellation()
            guard state.preparationID == launch else { throw CancellationError() }
            guard permitted() else {
                throw NativeError.message(L10n.text("Условия запуска изменились. Задача не запускалась."))
            }
            let lastMessageBefore = conversations.first { $0.id == id }?.messages.last?.id
            Task { @MainActor in
                guard state.preparationID == launch, permitted() else {
                    state.finishPreparation(launch)
                    finished?(.object(["status": .string("needs_attention"), "answer": .string("")]))
                    return
                }
                await perform(text, execution: state, confirmed: false, operatorInput: false, useDraft: false,
                              delegatedBy: delegatedBy, pairedAuthorization: fromPairedDevice ? authorized : nil,
                              expectedClaudeAccount: expectedClaudeAccount,
                              authorized: permitted)
                if var result = try? liveVoiceTaskStatus(id) {
                    if conversations.first(where: { $0.id == id })?.messages.last?.id == lastMessageBefore {
                        result = .object(["status": .string("needs_attention"), "answer": .string(L10n.text("Запрос не удалось сохранить или запустить. Проверьте сообщение об ошибке в приложении."))])
                    }
                    finished?(result)
                } else {
                    finished?(.object(["status": .string("needs_attention"), "answer": .string("")]))
                }
            }
            return .object(["status": .string("preparing"), "conversation_id": .string(id.uuidString), "completed": .bool(false)])
        } catch { state.finishPreparation(launch); throw error }
    }

    private func voiceConversationID(_ args: JSONValue) throws -> UUID {
        guard let id = UUID(uuidString: args["conversation_id"].text),
              conversations.contains(where: { $0.id == id && !$0.archived }) else { throw NativeError.message(L10n.text("Не найден точный диалог для этой команды.")) }
        return id
    }
}

extension Conversation {
    /// An interrupted user turn has no result, even if a previous turn succeeded.
    func taskResult(running: Bool) -> (String, ChatMessage?) {
        if running { return ("running", nil) }
        guard let latest = messages.last(where: { ["user", "assistant", "report"].contains($0.role) }) else {
            return ("idle", nil)
        }
        if latest.role == "user" { return ("needs_attention", nil) }
        return (latest.isError ? "needs_attention" : "response_received", latest)
    }
}
