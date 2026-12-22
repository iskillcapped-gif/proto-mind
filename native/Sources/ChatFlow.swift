import Foundation

struct CodexTurnLink: Codable, Equatable {
    let runID: UUID
    let accountID: UUID?
    let workspace: String?
    let mode: String

    func fields(_ conversation: UUID) -> [String: JSONValue] {
        var values: [String: JSONValue] = [
            "conversation_id": .string(conversation.uuidString), "run_id": .string(runID.uuidString), "mode": .string(mode)
        ]
        if let workspace { values["workspace_root"] = .string(workspace) }
        return values
    }

    func matches(_ chat: Conversation) -> Bool {
        chat.provider == "codex" && chat.codexAccountID == accountID && chat.workspacePath == workspace
            && chat.codexSessionResetPending != true
    }
}

struct ChatBranch: Codable, Equatable {
    let parent: UUID
    let link: CodexTurnLink
    let title: String
    let destination: String?
    let isolated: Bool
}

struct NextTask: Identifiable, Codable, Equatable {
    static let limit = 32
    var id = UUID()
    var text: String
    static func valid(_ text: String) -> Bool {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return !trimmed.isEmpty && !trimmed.hasPrefix("/") && text.unicodeScalars.count <= 20000 && !text.contains("\0")
    }
}

struct ChatGoal: Codable, Equatable {
    let link: CodexTurnLink
    let objective: String
    let budget: Int
    var spent = 0
    var seconds = 0
    var paused = false
    var exhausted: Bool { spent >= budget }
    var isValid: Bool {
        !objective.isEmpty && objective.unicodeScalars.count <= 2000 && (100...1_000_000_000).contains(budget)
            && spent >= 0 && spent < 1_000_000_000_000_000 && seconds >= 0 && seconds < 1_000_000_000_000
    }
}

extension Conversation {
    var missingCodexAnswer: ChatMessage? {
        guard let user = messages.last(where: { $0.role == "user" }),
              let link = user.codexLink, link.matches(self),
              !messages.contains(where: { $0.role == "assistant" && $0.codexLink == link }) else { return nil }
        return user
    }

    func latestCodexMessage(_ mode: String) -> ChatMessage? {
        guard provider == "codex", codexSessionResetPending != true else { return nil }
        return messages.last { msg in
            msg.role == "assistant" && msg.codexLink?.mode == mode && msg.codexLink?.matches(self) == true
        }
    }
}

/// Only the texts of queued tasks survive a restart. Authorization, the
/// current steering target, approval challenges and temporary replies don't.
struct ChatFlow {
    var lease: String? {
        didSet {
            leaseID = UUID()
            awaitingDelivery = nil
        }
    }
    private(set) var leaseID = UUID()
    // This hand-off belongs to a single completed message, not the next
    // execution that happens to use the same chat and account.
    var awaitingDelivery: (source: UUID, next: NextTask)?
    var capabilities: Set<String> = []
    var models: [CodexModelOption] = []
    var activeLink: CodexTurnLink?
    var context: JSONValue?
    var approval: JSONValue?
    var deciding = false
    var applied = ""
    var rerouted = ""
    var pending = ""
    var separateAnswer = ""
    var questionID: UUID?
    var questionLink: CodexTurnLink?
    var questionOwner: String?
    var reviewWorkspace: String?
    var reviewAccountID: UUID?
    var summary = ""
    var terminals: JSONValue?
    var review = ""
    var compacted: UUID?
    var cancelled = false
    var maintaining = false
    var operationID: UUID?
    var accountProof: String?
    var queueProof: String?

    mutating func begin(_ link: CodexTurnLink?) {
        endTurn()
        activeLink = link
        context = nil
        cancelled = false
        summary = ""
        if let source = questionLink,
           link == nil || source.mode != link?.mode || source.workspace != link?.workspace || source.accountID != link?.accountID {
            clearQuestion()
        }
        accountProof = nil
    }

    mutating func clearQuestion() {
        questionID = nil; questionLink = nil; questionOwner = nil; separateAnswer = ""
    }

    func acceptsQuestion(_ action: UUID, in chat: Conversation) -> Bool {
        !cancelled && !chat.archived && questionID == action && questionLink?.matches(chat) == true
            && (accountProof == nil || questionOwner == nil || questionOwner == accountProof)
    }

    mutating func endTurn() {
        approval = nil
        deciding = false
        activeLink = nil
        applied = ""; rerouted = ""; pending = ""
        models = []; capabilities = []
        terminals = nil
    }

    mutating func receive(_ event: JSONValue) {
        guard let link = activeLink else { return }
        switch event["event"].text {
        case "codex_controls":
            guard UUID(uuidString: event["run_id"].text) == link.runID, event["mode"].text == link.mode else { return }
            capabilities = Set(event["capabilities"].items.map(\.text))
            models = event["models"].items.compactMap(CodexModelOption.init)
            if NativeTurnReceipt.isHash(event["account_ref"].text) { accountProof = event["account_ref"].text }
            if let questionOwner, accountProof != questionOwner { clearQuestion() }
        case "codex_context":
            if case .number = event["usage"]["used"] { context = event["usage"] }
        case "codex_rerouted": rerouted = event["model"].text
        case "codex_approval":
            guard link.mode == "project", UUID(uuidString: event["challenge"].text) != nil else { return }
            approval = event; deciding = false
        case "codex_approval_closed":
            approval = nil; deciding = false
            if !event["reason"].text.isEmpty { summary = event["reason"].text }
        default: break
        }
    }
}

extension AppModel {
    func validProjectGrant(_ chat: Conversation) -> AgentAccessGrant? {
        guard cloudConsent, chat.provider == "codex", chat.workspacePath != nil,
              let state = executions[chat.id], state.client.connected, let grant = state.projectGrant,
              grant.workspace == chat.workspacePath, grant.bridgeGeneration == state.client.connectionGeneration else { return nil }
        return grant
    }

    func accessMode(_ chat: Conversation) -> String {
        if validProjectGrant(chat) != nil { return "project" }
        return hasAgentAccessSelection(chat) ? "full_access" : "chat"
    }

    func exhaustedGoal(_ chat: Conversation) -> Bool {
        guard let goal = chat.sessionGoal else { return false }
        return goal.exhausted && goal.link.matches(chat) && goal.link.mode == accessMode(chat)
    }

    func enableProjectAccess(_ id: UUID) async {
        guard let chat = conversations.first(where: { $0.id == id }), let workspace = chat.workspacePath,
              !chat.archived, !operationBusy, !isRunning(id), cloudConsent, chat.provider == "codex" else { return }
        let state = execution(for: id)
        operationBusy = true
        defer { operationBusy = false }
        do {
            try await prepareConversationAccount(state)
            let granted = try await state.client.request("agent_access", [
                "conversation_id": .string(id.uuidString), "mode": .string("project"),
                "cloud_consent": .bool(true), "confirmation": .string("ALLOW PROJECT EDITS"),
                "workspace_root": .string(workspace)
            ])
            agentGrants[id] = nil
            restoringAgentAccess.removeValue(forKey: id)?.cancel()
            rememberedAgentAccess.removeAll { $0.conversationID == id }
            try savePreferences()
            guard let current = conversations.first(where: { $0.id == id && !$0.archived }),
                  executions[id] === state, current.workspacePath == workspace,
                  current.codexAccountID == chat.codexAccountID, current.provider == "codex", cloudConsent,
                  granted["mode"].text == "project", granted["workspace_root"].text == workspace,
                  !granted["token"].text.isEmpty else { throw CancellationError() }
            pauseNextTasks(id)
            state.projectGrant = AgentAccessGrant(token: granted["token"].text, workspace: workspace, bridgeGeneration: state.client.connectionGeneration)
            invalidateContextPreview()
            state.status = L10n.pick("Правки в проекте включены", "Project edits enabled")
        } catch { report(error) }
    }

    func queueScope(_ chat: Conversation) -> String {
        let account = chat.provider == "claude" ? claudeAccount.snapshot?.accountRef ?? ""
            : chat.provider == "codex" ? codexAccounts.connection(chat.codexAccountID).account["email"].text : ""
        let values = [workspaceToolBinding(chat), accessMode(chat), chat.reasoningEffort, account,
                      String(cloudConsent), String(chat.apiWorkspaceToolsEnabled), chat.apiWorkspaceGeneration ?? "",
                      String(personaEnabled), String(chat.autoProjectRecallEnabled), String(chat.autoSkillsEnabled)]
        return ChatHistoryFormat.hash((try? JSONEncoder().encode(values)) ?? Data())
    }

    func pauseNextTasks(_ id: UUID) {
        guard let state = executions[id], state.flow.lease != nil else { return }
        state.flow.lease = nil
        state.flow.queueProof = nil
    }

    @discardableResult
    func updateQueue(_ id: UUID, _ transform: (inout [NextTask]) -> Void) -> Bool {
        guard let index = conversations.firstIndex(where: { $0.id == id && !$0.archived }),
              !historyPersistence.blocksSubmission, !store.writeBlocked else { return false }
        let old = conversations[index].nextTasks
        var tasks = old
        transform(&tasks)
        guard tasks.count <= NextTask.limit, tasks.allSatisfy({ NextTask.valid($0.text) }) else { return false }
        conversations[index].nextTasks = tasks
        guard persist() else { conversations[index].nextTasks = old; return false }
        if tasks.isEmpty { pauseNextTasks(id) }
        return true
    }

    func queueNext(_ id: UUID) {
        let context = ConversationComposerContext(app: self, id: id)
        let text = context.draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let state = executions[id], state.running, !state.flow.maintaining, !state.flow.cancelled,
              let chat = context.conversation, !context.hasAttachments, chat.pendingCriteria.isEmpty,
              chat.draftContinuation == nil, preparedSkillTasks[id] == nil, (projectNoteSelections[id] ?? []).isEmpty,
              NextTask.valid(text), chat.nextTasks.count < NextTask.limit else { return }
        dictation.stop(for: id)
        context.setDraft("")
        guard updateQueue(id, { $0.append(NextTask(text: text)) }) else {
            context.setDraft(text)
            return
        }
        if chat.nextTasks.isEmpty {
            state.flow.lease = queueScope(chat)
            state.flow.queueProof = state.flow.accountProof
        }
    }

    func resumeNextTasks(_ id: UUID) {
        guard let chat = conversations.first(where: { $0.id == id && !$0.archived }),
              !chat.nextTasks.isEmpty, !operationBusy, !historyPersistence.blocksSubmission, !store.writeBlocked else { return }
        let state = execution(for: id)
        guard !state.flow.maintaining, !state.sendingUpdate || state.running else { return }
        state.flow.lease = queueScope(chat)
        state.flow.queueProof = state.flow.accountProof
        if !state.running { Task { await runNextTask(state) } }
    }

    func advanceAfterDelivery(_ state: ConversationExecution, source: UUID) {
        let id = state.conversationID
        guard executions[id] === state, !state.running, state.flow.lease != nil else { return }
        guard let chat = conversations.first(where: { $0.id == id }), let next = chat.nextTasks.first,
              let message = chat.messages.first(where: { $0.id == source }),
              state.flow.awaitingDelivery.map({ $0.source == source && $0.next == next }) ?? true
        else { pauseNextTasks(id); return }
        if state.sendingUpdate {
            state.flow.awaitingDelivery = (source, next)
            return
        }
        state.flow.awaitingDelivery = nil
        guard (message.taskUpdates ?? []).allSatisfy({ $0.state == .accepted }) else {
            pauseNextTasks(id)
            return
        }
        let leaseID = state.flow.leaseID
        Task { @MainActor in
            guard executions[id] === state, !state.running, state.flow.leaseID == leaseID else { return }
            guard conversations.first(where: { $0.id == id })?.nextTasks.first == next else {
                pauseNextTasks(id)
                return
            }
            await runNextTask(state)
        }
    }

    func runNextTask(_ state: ConversationExecution) async {
        let id = state.conversationID
        guard executions[id] === state, let lease = state.flow.lease, !state.running else { return }
        let leaseID = state.flow.leaseID
        func eligible(_ chat: Conversation) -> Bool {
            !operationBusy && !state.sendingUpdate && !state.client.turnOutstanding && !chat.archived
                && state.flow.leaseID == leaseID && state.flow.lease == lease && queueScope(chat) == lease && !historyPersistence.blocksSubmission
                && !store.writeBlocked && (cloudConsent || !["api", "codex", "claude", "acp"].contains(chat.provider))
                && !exhaustedGoal(chat)
        }
        guard let chat = conversations.first(where: { $0.id == id }), eligible(chat),
              let first = chat.nextTasks.first else { pauseNextTasks(id); return }
        let launch = state.beginPreparation()
        do {
            try await prepareConversationAccount(state)
            guard state.preparationID == launch else { return }
            let description = try await state.client.request("describe", ["text": .string(first.text)])
            guard !description["blocked"].flag, !description["operator"].flag, !description["requires_confirmation"].flag else {
                throw NativeError.message(L10n.pick("Команду ядра нужно отправить вручную.", "Send core commands manually."))
            }
            guard state.preparationID == launch else { return }
            try await ensureAgentAccess(for: state)
            guard state.preparationID == launch, executions[id] === state else { return }
            guard let current = conversations.first(where: { $0.id == id }), eligible(current),
                  current.nextTasks.first == first else { throw CancellationError() }
            await perform(first.text, execution: state, confirmed: false, operatorInput: false, useDraft: false, queued: first)
        } catch {
            guard state.preparationID == launch else { return }
            state.finishPreparation(launch); pauseNextTasks(id)
            state.flow.summary = error is CancellationError ? L10n.pick("Очередь приостановлена", "Queue paused") : error.localizedDescription
        }
    }
}
