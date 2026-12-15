import Foundation

extension AppModel {
    func codexLive(_ id: UUID, action: String, fields: [String: JSONValue] = [:]) async {
        guard let state = executions[id], state.running, let request = state.requestID, let token = state.updateTarget,
              let active = state.flow.activeLink, !state.flow.cancelled else { return }
        let approving = action == "approval"
        guard approving ? !state.flow.deciding : state.flow.pending.isEmpty else { return }
        var params = fields
        params["action"] = .string(action)
        let actionID = UUID()
        params["action_id"] = .string(actionID.uuidString)
        if action == "ask" {
            state.flow.clearQuestion()
            state.flow.questionID = actionID
            state.flow.questionLink = active
            state.flow.questionOwner = state.flow.accountProof
        }
        func acceptsReply() -> Bool {
            guard executions[id] === state, cloudConsent, let chat = conversations.first(where: { $0.id == id }) else { return false }
            return state.flow.acceptsQuestion(actionID, in: chat)
        }
        params["cloud_consent"] = .bool(cloudConsent)
        params["conversation_id"] = .string(id.uuidString)
        params["request_id"] = .string(request)
        params["token"] = .string(token)
        if approving { state.flow.deciding = true }
        else { state.flow.pending = action; state.flow.summary = "" }
        defer {
            if state.flow.questionID == actionID { state.flow.questionID = nil }
            if state.requestID == request && state.flow.activeLink == active {
                if approving && state.flow.approval?["challenge"] == fields["challenge"] { state.flow.deciding = false }
                if !approving { state.flow.pending = "" }
            }
        }
        do {
            let reply = try await state.client.request("codex_live", params)
            if action == "ask" {
                // A sample is independent of the main turn. It can finish slightly later.
                if acceptsReply() {
                    state.flow.separateAnswer = reply["text"].text + (reply["truncated"].flag ? "\n…" : "")
                }
                return
            }
            guard executions[id] === state, state.requestID == request, state.flow.activeLink == active,
                  state.updateTarget == token, !state.flow.cancelled else { return }
            switch action {
            case "switch":
                guard reply["status"].text == "applied" else { throw NativeError.message("Codex did not confirm the switch.") }
                let name = state.flow.models.first { $0.id == reply["model"].text }?.displayName ?? reply["model"].text
                let effort = CodexReasoningEffort(rawValue: reply["effort"].text)?.title ?? reply["effort"].text
                state.flow.applied = [name, effort].filter { !$0.isEmpty }.joined(separator: " · ")
                state.flow.rerouted = ""
            case "terminals": state.flow.terminals = reply
            default: break
            }
        } catch {
            if action == "ask" ? acceptsReply() : (state.requestID == request && state.flow.activeLink == active) {
                state.flow.summary = error.localizedDescription
            }
        }
    }

    /// Exclusive on this conversation's bridge. Keep the account and window
    /// that originated the operation even if the user changes selection.
    func codexAction(_ id: UUID, action: String, link: CodexTurnLink? = nil,
                     fields: [String: JSONValue] = [:], isolated: Bool = false) async {
        guard let chat = conversations.first(where: { $0.id == id && !$0.archived && $0.provider == "codex" }),
              !operationBusy, !isRunning(id), !store.writeBlocked, !historyPersistence.blocksSubmission else { return }
        let state = execution(for: id)
        guard !state.client.turnOutstanding, !state.flow.maintaining, !state.sendingUpdate else { return }
        let label = L10n.pick("Проверьте исходный аккаунт и папку.", "Check the original account and folder.")
        if action != "review" && link?.matches(chat) != true { state.flow.summary = label; return }
        let source = chat.missingCodexAnswer
        state.flow.maintaining = true; state.flow.summary = ""; state.flow.cancelled = false
        pauseNextTasks(id)
        state.running = true
        state.status = action == "review" ? L10n.pick("Проверяю изменения", "Reviewing changes")
            : action == "compact" ? L10n.pick("Сжимаю контекст", "Compacting context") : "Codex"
        defer {
            state.flow.maintaining = false; state.requestID = nil; state.running = false
            state.status = L10n.text("Готов")
        }
        do {
            try requireConversationAccount(chat)
            var params = link?.fields(id) ?? [:]
            params.merge(fields) { value, _ in value }
            params["action"] = .string(action)
            params["cloud_consent"] = .bool(cloudConsent)
            if action == "review" {
                params["model"] = .string(chat.model)
                if let path = chat.workspacePath { params["workspace_root"] = .string(path) }
            }
            let result = try await state.client.request("codex_manage", params, onID: { state.requestID = $0 })
            guard executions[id] === state, let index = conversations.firstIndex(where: { $0.id == id && !$0.archived }),
                  chat.codexAccountID == conversations[index].codexAccountID, chat.workspacePath == conversations[index].workspacePath,
                  action == "review" || (UUID(uuidString: result["conversation_id"].text) == id
                    && UUID(uuidString: result["run_id"].text) == link?.runID && result["mode"].text == link?.mode)
            else { throw NativeError.message(label) }
            switch action {
            case "branch":
                guard result["status"].text == "completed", let link else {
                    throw NativeError.message(L10n.pick("Ветка доступна только от завершённого хода.", "Only completed turns can be branched."))
                }
                try await openCodexBranch(chat, link: link, isolated: isolated)
            case "recover":
                guard let source, let link, source.codexLink == link, conversations[index].missingCodexAnswer?.id == source.id,
                      result["status"].text == "recovered", !result["text"].text.isEmpty,
                      result["input_sha256"].text == NativeTurnReceipt.hash(source.text) else {
                    state.flow.summary = L10n.pick("Завершённого ответа для этого запроса нет. Повтор не запускался.",
                                                  "No completed answer for this request. Nothing was retried.")
                    return
                }
                append(ChatMessage(role: "assistant", text: result["text"].text, raw: result["text"].text,
                                   codexLink: link, codexUsage: result["usage"].isNull ? nil : result["usage"], recovered: true), to: id)
                conversations[index].pendingBranch = nil
                guard persist() else { throw NativeError.message(L10n.text("История не сохранена")) }
                state.flow.summary = L10n.pick("Ответ восстановлен. Проверьте изменения отдельно.", "Reply restored. Check file changes separately.")
            case "compact":
                guard result["status"].text == "compacted", let link else { throw NativeError.message("Compaction not confirmed.") }
                state.flow.compacted = link.runID
                if let m = conversations[index].messages.lastIndex(where: { $0.codexLink == link }) {
                    conversations[index].messages[m].codexUsage = nil
                    conversations[index].messages[m].codexCompacted = true
                    persist()
                }
                state.flow.summary = L10n.pick("Контекст сжат. Оценка обновится после ответа.", "Compacted. Usage updates after the next reply.")
            case "review":
                guard result["status"].text == "reviewed" else { throw NativeError.message("Review not confirmed.") }
                state.flow.review = result["text"].text
                state.flow.reviewWorkspace = chat.workspacePath
                state.flow.reviewAccountID = chat.codexAccountID
                state.flow.summary = L10n.pick("Ревью готово", "Review ready")
            case "goal_set", "goal_clear", "goal_get":
                if let link, !result["goal"].isNull {
                    let goal = ChatGoal(link: link, objective: result["goal"]["objective"].text,
                                       budget: result["goal"]["budget"].integer, paused: action == "goal_get")
                    guard goal.isValid else { throw NativeError.message("Invalid goal.") }
                    if action != "goal_get" || chat.sessionGoal?.objective != goal.objective { conversations[index].sessionGoal = goal }
                } else { conversations[index].sessionGoal = nil }
                guard persist() else { throw NativeError.message(L10n.text("История не сохранена")) }
            default: break
            }
        } catch { state.flow.summary = error.localizedDescription }
    }

    func toggleSessionGoal(_ id: UUID) {
        guard let index = conversations.firstIndex(where: { $0.id == id }), !isRunning(id),
              let goal = conversations[index].sessionGoal, !goal.exhausted else { return }
        conversations[index].sessionGoal?.paused.toggle()
        pauseNextTasks(id)
        if !persist() { conversations[index].sessionGoal = goal }
    }

    private func openCodexBranch(_ parent: Conversation, link: CodexTurnLink, isolated: Bool) async throws {
        let noSpace = NativeError.message(L10n.pick("Закройте одну из вкладок бокового окна.", "Close a side window tab first."))
        let companion = desktop.companions.surfaces.first { surface in
            guard surface.panel.tabs.count < WorkspacePanelModel.maximumTabs else { return false }
            if case .conversation(let visible) = surface.panel.selected?.content { return visible != parent.id }
            return true
        }
        let panel: WorkspacePanelModel
        if desktop.enabled, let companion { panel = companion.panel }
        else { panel = workspacePanels.upper }
        guard panel.tabs.count < WorkspacePanelModel.maximumTabs else { throw noSpace }
        var chat = Conversation()
        chat.provider = "codex"; chat.model = parent.model; chat.reasoningEffort = parent.reasoningEffort
        chat.codexAccountID = parent.codexAccountID; chat.workspacePath = parent.workspacePath
        chat.autoSkillsEnabled = parent.autoSkillsEnabled; chat.autoProjectRecallEnabled = parent.autoProjectRecallEnabled
        chat.memorySuggestionsEnabled = parent.memorySuggestionsEnabled
        if isolated {
            guard let folder = parent.workspacePath else { throw NativeError.message("Choose a Git project.") }
            let result = try await serviceClient.request("workspace_worktree", ["workspace_root": .string(folder)])
            guard result["path"].text.hasPrefix("/"), !result["branch"].text.isEmpty else { throw NativeError.message("Git worktree not confirmed.") }
            chat.workspacePath = result["path"].text
        }
        guard conversations.contains(where: { $0.id == parent.id && link.matches($0) && !$0.archived }) else { throw CancellationError() }
        chat.pendingBranch = ChatBranch(parent: parent.id, link: link, title: parent.displayTitle, destination: chat.workspacePath, isolated: isolated)
        provisionalPanelConversations.insert(chat.id)
        conversations.insert(chat, at: 0)
        panel.onConversationClosed = { [weak self] id in self?.finishPanelDraft(id) }
        guard panel.open(.conversation(chat.id)) != nil else {
            provisionalPanelConversations.remove(chat.id); conversations.removeAll { $0.id == chat.id }
            throw noSpace
        }
        if let companion, companion.panel === panel {
            if !companion.visible { desktop.companions.toggle(companion.id) }
            desktop.revealWorkspace()
        } else { workspacePanels.show(.upper) }
    }
}


extension AppModel {
    func detachPendingBranch(_ id: UUID) {
        guard let index = conversations.firstIndex(where: { $0.id == id }), !isRunning(id) else { return }
        conversations[index].pendingBranch = nil
        executions[id]?.flow.summary = ""
        persist()
    }
}
