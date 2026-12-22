import AppKit
import Foundation

// Main-actor transitions for this domain; stored state remains in AppModel.
extension AppModel {
    func submit(_ supplied: String? = nil) async {
        if supplied == nil { dictation.stop(for: selectedID) }
        guard let conversationID = selectedID else { return }
        await submit(conversationID: conversationID, supplied: supplied)
    }

    func submit(conversationID: UUID, supplied: String? = nil, detectSchedule: Bool = true) async {
        if supplied == nil { dictation.stop(for: conversationID) }
        guard let conversation = conversations.first(where: { $0.id == conversationID }) else { return }
        let videos = conversation.pendingVideos
        if !videos.isEmpty, supplied != nil || isRunning(conversationID) || conversation.provider != "codex"
            || !cloudConsent || conversation.pendingBranch != nil {
            report(NativeError.message(ChatVideo.notice(for: conversation, cloud: cloudConsent,
                                                       busy: isRunning(conversationID)) ?? ChatVideo.normalOnly))
            return
        }
        let videoMode = accessMode(conversation)
        let hasAttachments = !videos.isEmpty || !conversation.pendingFiles.isEmpty || !conversation.pendingImages.isEmpty || !conversation.pendingPDFs.isEmpty
        let draftText = (supplied ?? conversation.draft).trimmingCharacters(in: .whitespacesAndNewlines)
        let text = draftText.isEmpty && hasAttachments
            ? (videos.isEmpty ? (isRunning(conversationID) ? L10n.text("Учти вложения в текущей задаче.") : L10n.text("Посмотри вложения."))
                               : L10n.pick("Разбери видео. Отметь важные моменты с таймкодами.", "Analyze the videos and highlight key moments with timestamps.")) : draftText
        if isRunning(conversationID) {
            if !text.isEmpty && !checkingAttachments(conversationID) && !loadingImagePreview && !loadingPDFPreview
                && imagePreview == nil && pdfPreview == nil && attachmentDropPreview == nil {
                await enqueueTaskUpdate(text, conversationID: conversationID)
            }
            return
        }
        guard !text.isEmpty, !operationBusy, !checkingAttachments(conversationID), !loadingImagePreview, !loadingPDFPreview,
              imagePreview == nil, pdfPreview == nil, attachmentDropPreview == nil,
              !conversation.archived else { return }
        guard !historyPersistence.blocksSubmission, !store.writeBlocked else {
            if selectedID == conversationID && composer.isEmpty { setComposer(text, preservingContinuation: true) }
            execution(for: conversationID).status = "Сначала восстановите сохранение истории"
            return
        }
        if let branch = conversation.pendingBranch,
           (branch.link.accountID != conversation.codexAccountID || branch.destination != conversation.workspacePath
            || conversation.provider != "codex" || branch.link.mode != accessMode(conversation)) {
            execution(for: conversationID).flow.summary = L10n.pick("Выберите исходный аккаунт, папку и режим доступа для ветки.", "Select the original account, folder and access mode to branch.")
            return
        }
        if detectSchedule && supplied == nil && !hasAttachments && conversation.pendingBranch == nil &&
            AutomationCenter.mightSchedule(text) {
            let surface = presentations.currentDestination
            if await automations.propose(text, in: conversation, app: self, surface: surface) { return }
            guard conversations.first(where: { $0.id == conversationID }) == conversation,
                  !isRunning(conversationID), !operationBusy else { return }
        }
        guard beginPanelConversation(conversationID, text: text) else { return }
        let state = execution(for: conversationID)
        let launch = state.beginPreparation()
        do {
            try await prepareConversationAccount(state)
            guard state.preparationID == launch else { return }
            let description = try await state.client.request("describe", ["text": .string(text)])
            guard state.preparationID == launch else { return }
            guard !description["blocked"].flag else { throw NativeError.message(description["notice"].text) }
            if !videos.isEmpty && description["operator"].flag { throw NativeError.message(ChatVideo.normalOnly) }
            if description["operator"].flag && executions.values.contains(where: { $0 !== state && $0.running }) {
                throw NativeError.message(L10n.text("Дождитесь завершения задач перед выполнением команды ядра."))
            }
            if description["requires_confirmation"].flag {
                let summary = description["steps"].items.map { L10n.format("\($0["command"].text)\nИзменяет: \($0["mutates"].text) · риск: \($0["risk"].text)") }.joined(separator: "\n\n")
                pendingAction = PendingOperatorAction(text: text, conversationID: conversationID, summary: summary)
                state.finishPreparation(launch)
                return
            }
            func validateVideos() throws {
                guard !videos.isEmpty else { return }
                guard state.preparationID == launch, executions[conversationID] === state,
                      let now = conversations.first(where: { $0.id == conversationID && !$0.archived }),
                      cloudConsent, now.pendingBranch == nil, ShowMeOrigin(now) == ShowMeOrigin(conversation),
                      now.pendingVideos == videos, accessMode(now) == videoMode,
                      now.pendingImages == conversation.pendingImages, now.pendingPDFs == conversation.pendingPDFs,
                      now.pendingFiles == conversation.pendingFiles else {
                    throw NativeError.message(L10n.pick("Чат, доступ или вложения изменились. Проверьте черновик.",
                                                       "Chat, permissions or attachments changed. Check your draft."))
                }
            }
            var batch: ChatVideoBatch?
            defer { batch?.remove() }
            if !videos.isEmpty {
                try validateVideos()
                state.videoPhase = L10n.pick("Проверяю поддержку видео", "Checking model inputs")
                let client = codexAccounts.connection(conversation.codexAccountID).client
                let models = try await client.request("models")["models"].items.compactMap(CodexModelOption.init)
                try validateVideos()
                let selected = models.first { conversation.model.isEmpty ? $0.isDefault : $0.id == conversation.model }
                guard let selected else { throw NativeError.message(ChatVideo.visionRequired) }
                if let problem = ChatVideo.notice(for: conversation, cloud: cloudConsent, model: selected) {
                    throw NativeError.message(problem)
                }
                let profile = state.client.configuration.stateDirectory
                state.videoPhase = L10n.pick("Проверяю видео на Mac", "Checking video on this Mac")
                let task = Task { [weak state] in
                    try await ChatVideoBatch.prepare(videos, state: profile, conversation: conversationID, mode: videoMode) { [weak state] part, total in
                        guard let state, state.preparationID == launch else { return }
                        state.videoPhase = L10n.pick("Готовлю видео · \(part)/\(total)", "Preparing video · \(part)/\(total)")
                    }
                }
                state.videoPreparation = task
                defer { if state.preparationID == launch { state.videoPreparation = nil } }
                batch = try await withTaskCancellationHandler(operation: { try await task.value }, onCancel: { task.cancel() })
                try validateVideos()
                state.videoPhase = L10n.pick("Передаю видео в Codex", "Sending video to Codex")
            }
            if !description["operator"].flag { try await ensureAgentAccess(for: state) }
            guard state.preparationID == launch else { return }
            try Task.checkCancellation()
            try validateVideos()
            await perform(text, execution: state, confirmed: false, operatorInput: description["operator"].flag, videoBatch: batch)
        } catch {
            guard state.preparationID == launch else { return }
            state.finishPreparation(launch)
            if selectedID == conversationID { report(error) }
            else { append(ChatMessage(role: "report", text: error.localizedDescription, isError: true), to: conversationID); persist() }
        }
    }

    func confirmPending() async {
        guard !globalBusy, let action = pendingAction else { return }
        guard !historyPersistence.blocksSubmission, !store.writeBlocked else {
            status = "Сначала восстановите сохранение истории"
            return
        }
        pendingAction = nil
        let state = execution(for: action.conversationID)
        state.running = true
        await perform(action.text, execution: state, confirmed: true, operatorInput: true)
    }

    /// Keep the turn in preparation until macOS answers. Stop invalidates this
    /// particular launch before any message, attachment or queue entry is consumed.
    private func prepareAPIRequest(_ origin: Conversation, state: ConversationExecution,
                                   authorized: () -> Bool) async -> JSONValue? {
        let id = origin.id
        let launch = state.preparationID ?? state.beginPreparation()
        let binding = workspaceToolBinding(origin)
        let controls = homeControlsAvailable(origin)
        do {
            guard cloudConsent else {
                throw NativeError.message(L10n.pick("Для запроса к API разрешите облачную обработку в настройках.",
                                                     "Enable cloud processing in Settings to send API requests."))
            }
            state.waitingForAPIKey = true
            state.status = L10n.pick("Жду доступа к Связке ключей", "Waiting for Keychain access")
            let parameters = try await apiConnections.parameters(for: origin.apiConnectionID)
            guard executions[id] === state, state.preparationID == launch else { return nil }
            guard authorized(), cloudConsent, !operationBusy, !historyPersistence.blocksSubmission, !store.writeBlocked,
                  let now = conversations.first(where: { $0.id == id && !$0.archived }),
                  workspaceToolBinding(now) == binding, homeControlsAvailable(now) == controls,
                  now.messages == origin.messages, now.pendingFiles == origin.pendingFiles,
                  now.pendingImages == origin.pendingImages, now.pendingPDFs == origin.pendingPDFs,
                  now.pendingVideos == origin.pendingVideos, now.pendingCriteria == origin.pendingCriteria,
                  now.draftContinuation == origin.draftContinuation else {
                throw NativeError.message(L10n.pick("Чат или доступ изменился. Запрос не отправлен.",
                                                     "Chat or access changed. Request not sent."))
            }
            return parameters
        } catch {
            guard executions[id] === state, state.preparationID == launch else { return nil }
            state.finishPreparation(launch)
            pauseNextTasks(id)
            state.status = L10n.pick("Запрос не отправлен", "Request not sent")
            state.flow.summary = error.localizedDescription
            if selectedID == id { report(error) }
            return nil
        }
    }

    func perform(_ text: String, execution state: ConversationExecution, confirmed: Bool, operatorInput: Bool, useDraft: Bool = true, showMe: ShowMeTurn? = nil, queued: NextTask? = nil, delegatedBy: String? = nil, videoBatch: ChatVideoBatch? = nil,
                 pairedAuthorization: (() -> Bool)? = nil, localReply: Bool = false, expectedClaudeAccount: String? = nil,
                 authorized: () -> Bool = { true }) async {
        var api: JSONValue?
        if !operatorInput, let origin = conversations.first(where: { $0.id == state.conversationID && $0.provider == "api" }) {
            guard let prepared = await prepareAPIRequest(origin, state: state, authorized: authorized) else { return }
            api = prepared
        }
        let launch = state.takePreparation()
        defer { if videoBatch != nil && (state.activeRunID == nil || state.activeRunID == launch) { state.videoPhase = nil } }
        let conversationID = state.conversationID
        guard let index = conversations.firstIndex(where: { $0.id == conversationID }) else { state.running = false; return }
        if conversations[index].provider == "detached" {
            state.running = false
            report(NativeError.message(L10n.pick("Выберите модель для этого чата.", "Choose a model for this chat.")))
            return
        }
        if conversations[index].provider == "claude", claudeAuthenticating {
            state.running = false
            report(NativeError.message(L10n.pick("Завершите вход в Claude перед запуском задачи.", "Finish signing in to Claude before starting a task.")))
            return
        }
        // Core/operator mutations block other work while retaining their original session.
        if operatorInput { operationBusy = true }
        defer { if operatorInput { operationBusy = false } }
        let providerClient = state.client
        let project = !operatorInput && showMe == nil ? validProjectGrant(conversations[index]) : nil
        let usePersona = !operatorInput && project == nil && personaEnabled && ["codex", "ollama"].contains(conversations[index].provider)
        invalidateSessionSpinePilot()
        let conversation = conversations[index]
        let history = conversation.history
        let files = operatorInput || !useDraft ? [] : conversation.pendingFiles
        let images = operatorInput || !useDraft ? [] : conversation.pendingImages
        let pdfs = operatorInput || !useDraft ? [] : conversation.pendingPDFs
        let criteria = operatorInput || !useDraft ? [] : conversation.pendingCriteria
        let projectNotes = operatorInput || !useDraft ? [] : projectNoteSelections[conversationID] ?? []
        let skillTask = operatorInput || !useDraft ? nil : preparedSkillTasks[conversationID]
        let policy = learningMode
        let learningProvider = LearningMode.supports(conversation.provider)
        let automaticSkills = !operatorInput && learningProvider && conversation.autoSkillsEnabled && skillTask == nil
        let automaticRecall = !operatorInput && learningProvider && conversation.autoProjectRecallEnabled && projectNotes.isEmpty
        let archive = learningProvider && !operatorInput ? memoryArchive(for: conversation) : nil
        let suggestMemory = !operatorInput && conversation.provider == "codex" && conversation.memorySuggestionsEnabled && conversation.workspacePath != nil
        let grant = project == nil && showMe?.repair != false && !operatorInput && cloudConsent && ["codex", "claude"].contains(conversation.provider)
            && state.client.connected && agentGrants[conversationID]?.workspace == conversation.workspacePath
            ? agentGrants[conversationID] : nil
        let mode = project != nil ? "project" : grant == nil ? "chat" : "full_access"
        let videos = operatorInput || !useDraft ? [] : conversation.pendingVideos
        guard videos == (videoBatch?.videos ?? []), videoBatch == nil || (videoBatch?.mode == mode && showMe == nil && cloudConsent) else {
            state.running = false
            report(NativeError.message(L10n.pick("Доступ изменился. Проверьте вложения.", "Access changed. Check your attachments.")))
            return
        }
        let requestedRunID = operatorInput ? nil : UUID()
        let link = conversation.provider == "codex" ? requestedRunID.map {
            CodexTurnLink(runID: $0, accountID: conversation.codexAccountID, workspace: conversation.workspacePath, mode: mode)
        } : nil
        if let branch = conversation.pendingBranch,
           (link == nil || delegatedBy != nil || branch.link.accountID != conversation.codexAccountID ||
            branch.destination != conversation.workspacePath || branch.link.mode != mode || showMe != nil) {
            state.status = L10n.pick("Проверьте условия создания ветки", "Check branch settings")
            pauseNextTasks(conversationID); state.running = false
            return
        }
        if let queued {
            guard queued == conversation.nextTasks.first, state.flow.lease == queueScope(conversation) else {
                pauseNextTasks(conversationID); state.running = false; return
            }
            conversations[index].nextTasks.removeFirst()
        }
        let queueProof = queued == nil ? nil : state.flow.queueProof
        state.flow.begin(link)
        let reviewedRecall = (selectedID == conversationID ? contextPreview : nil).flatMap { try? NativeProjectRecallReport($0.manifest["knowledge_context"]["project_recall"]) }
        let expectedProjectSnapshot = automaticRecall && reviewedRecall?.matches(conversation: conversationID, text: text,
            workspace: conversation.workspacePath, mode: mode) == true
            ? reviewedRecall?.value["source_snapshot_hash"] : nil
        let continuation = operatorInput || !useDraft ? nil : conversation.draftContinuation
        let userMessage = ChatMessage(role: "user", text: text, operatorInput: operatorInput, fileContext: files, imageContext: images, pdfContext: pdfs, videoContext: videoBatch?.videos, codexLink: link)
        conversations[index].messages.append(userMessage)
        if !operatorInput && useDraft {
            conversations[index].pendingFiles = []; conversations[index].pendingImages = []; conversations[index].pendingPDFs = []; conversations[index].pendingVideos = []
        }
        if conversation.id != homeChatID && conversations[index].title == "Новый диалог" {
            conversations[index].title = String(AppModel.delegatedTaskBody(text).split(whereSeparator: \.isWhitespace).joined(separator: " ").prefix(54))
        }
        conversations[index].updatedAt = Date()
        // The editor stays live while the initial request is being prepared.
        // Clear only the submitted text, never a newer draft typed meanwhile.
        if useDraft && selectedID == conversationID {
            if composer.trimmingCharacters(in: .whitespacesAndNewlines) == text { setComposer("") }
            section = .chat
        } else if useDraft && conversations[index].draft.trimmingCharacters(in: .whitespacesAndNewlines) == text {
            conversations[index].draft = ""; conversations[index].draftContinuation = nil
        }
        state.workspaceQuestions = conversation.workspaceQuestions
        state.workspaceCreatedTasks = []
        // Preserving the desktop draft is independent of who sent the request.
        // Only an authenticated direct PM Remote turn may use this narrower route.
        let home = !operatorInput && project == nil && delegatedBy == nil && homeControlsAvailable(conversation)
            && cloudConsent && conversation.pendingBranch == nil
        let paired = home && !useDraft && queued == nil && showMe == nil && videoBatch == nil
            && grant != nil && pairedAuthorization?() == true
        let control = home && (useDraft || localReply || queued != nil || paired)
        state.remoteMessengerAccess = paired ? pairedAuthorization : nil
        let broad = grant != nil || conversation.provider == "api" && apiWorkspaceToolsAllowed(conversation)
        state.homeToolsActive = control
        state.homeOnly = control && !broad
        state.messengerTurn.initialReply = control && (localReply || (useDraft && lastChoice(in: conversation) != nil))
        state.workspaceToolCalls = []
        state.workspaceToolsAllowed = !operatorInput && (control || broad)
        state.workspaceToolBinding = workspaceToolBinding(conversation)
        state.resetStream(); state.agentItems = []; state.agentReceipt = .null; state.workLog = .null; state.autoSkillsReport = nil
        state.startedAt = Date()
        state.status = project != nil ? L10n.pick("Работаю в проекте", "Working in the project") : grant == nil ? "Proto-Mind думает" : "Агент подключается · полный доступ + интернет"
        guard persist() else {
            // The provider has not been called. Restore the draft and attachments;
            // a local save failure must not create a failed or duplicate turn.
            conversations[index] = conversation
            if useDraft && selectedID == conversationID {
                restoreComposer()
                if composer.isEmpty { setComposer(text, preservingContinuation: true) }
            }
            pauseNextTasks(conversationID); state.flow.endTurn(); state.running = false; state.startedAt = nil
            return
        }
        // persist() includes provisional chats once they have a message.
        if showMe != nil { provisionalPanelConversations.remove(conversationID) }
        attachmentLibrary.capture(libraryCandidates(images: images, pdfs: pdfs, files: files, conversation: conversation,
                                                    messageID: userMessage.id, sentAt: userMessage.createdAt))
        state.sourceMessageID = !operatorInput && Self.updatableProviders.contains(conversation.provider) ? userMessage.id : nil
        state.updateTarget = nil; state.updatesStopped = false
        var success = false
        do {
            var params: [String: JSONValue] = [
                "text": .string(text), "conversation_id": .string(conversationID.uuidString),
                "provider": .string(conversation.provider), "model": .string(conversation.model),
                "reasoning_effort": .string(["codex", "claude", "acp"].contains(conversation.provider) ? conversation.reasoningEffort : ""),
                "cloud_consent": .bool(cloudConsent), "history": .array(history),
                "persona_enabled": .bool(usePersona),
            ]
            if conversation.id == homeChatID, duck.present, !operatorInput, delegatedBy == nil {
                params["duck_companion"] = .bool(true)
            }
            if useDraft || localReply, !operatorInput, !providerClient.configuration.isGuest, queued == nil, delegatedBy == nil,
               grant == nil || conversation.id == homeChatID && conversation.provider == "codex",
               project == nil, showMe == nil, videoBatch == nil, skillTask == nil,
               files.isEmpty, images.isEmpty, pdfs.isEmpty, projectNotes.isEmpty, criteria.isEmpty, continuation == nil {
                attachPersonalRoute(for: conversation, to: &params)
            }
            if control {
                params["pm_control"] = .bool(true)
                if paired { params["pm_paired_messengers"] = .bool(true) }
                params["workspace_tools_version"] = .number(1)
            }
            if conversation.provider == "acp" && !operatorInput {
                params["acp_program"] = try externalAgents.approved(conversation.acpConnectionID)
            }
            if conversation.provider == "api" && !operatorInput {
                guard let api else { throw CancellationError() }
                params["api_connection"] = api
                if (useDraft || localReply) && delegatedBy == nil && queued == nil && apiWebEnabled(conversation) {
                    params["api_web"] = .bool(true)
                }
                if apiWorkspaceToolsAllowed(conversation) {
                    params["api_workspace_tools"] = .bool(true)
                    params["workspace_tools_version"] = .number(1)
                }
            }
            if let showMe {
                guard showMe.repair == (grant != nil), state.showMeTurn === showMe else { throw ShowMeClip.invalid }
                params["show_me"] = showMe.packet.ref
            }
            if let videoBatch { params["show_me"] = videoBatch.ref }
            if confirmed { params["confirmed_text"] = .string(text) }
            if let requestedRunID {
                params["run_id"] = .string(requestedRunID.uuidString)
                params["criteria"] = .array(criteria.map(JSONValue.string))
                params["images"] = .array(images)
                params["pdfs"] = .array(pdfs)
                params["project_memory"] = .array(projectNotes.map(\.selection))
                params["auto_skills"] = .bool(automaticSkills)
                params["local_skill_selection"] = .bool(true)
                params["auto_project_recall"] = .bool(automaticRecall)
                params["project_recall_algorithm"] = .string(LearningMode.algorithm)
                params["learning_mode"] = .string(policy.rawValue)
                if let archive { params["memory_archive"] = archive }
                params["learning_enabled"] = .bool(conversation.memorySuggestionsEnabled && delegatedBy == nil)
                if delegatedBy != nil { params["delegated_input"] = .bool(true) }
                params["agent_contract_version"] = .number(grant == nil ? 2 : 3)
                params["memory_suggestions"] = .bool(false)
                if let expectedProjectSnapshot, !expectedProjectSnapshot.isNull { params["expected_project_snapshot"] = expectedProjectSnapshot }
                if let skillTask { params["skill_task"] = skillTask.selection }
                if let root = conversation.workspacePath { params["workspace_root"] = .string(root) }
                if let continuation { params["continuation"] = continuation }
            }
            if let link {
                if let branch = conversation.pendingBranch { params["branch_from"] = .object(branch.link.fields(branch.parent)) }
                if let delegatedBy { params["external_source"] = .string(delegatedBy) }
                if let goal = conversation.sessionGoal, goal.link.matches(conversation), goal.link.mode == link.mode,
                   !goal.exhausted, !goal.paused, delegatedBy == nil {
                    params["session_goal"] = .string(goal.objective)
                    params["session_goal_run_id"] = .string(goal.link.runID.uuidString)
                }
                if let queueProof { params["expected_codex_account"] = .string(queueProof) }
            }
            if !operatorInput, conversation.provider == "claude" {
                params["queue_owner"] = .bool(true)
                if let expectedClaudeAccount {
                    params["expected_claude_account"] = .string(expectedClaudeAccount)
                } else if queued != nil, let ref = queueProof ?? claudeAccount.snapshot?.accountRef, !ref.isEmpty {
                    params["expected_claude_account"] = .string(ref)
                }
            }
            if let project {
                params["access_mode"] = .string("project")
                params["access_token"] = .string(project.token)
            } else if let grant {
                params["workspace_tools_version"] = .number(1)
                if conversation.provider == "codex" { params["live_preview"] = .bool(true) }
                params["access_mode"] = .string("full_access")
                params["access_token"] = .string(grant.token)
                if let workspace = grant.workspace { params["workspace_root"] = .string(workspace) }
            }
            if !files.isEmpty, let root = conversation.workspacePath {
                params["workspace_root"] = .string(root)
                params["files"] = .array(files)
            }
            let result = try await providerClient.request("process", params, id: launch, onID: { state.requestID = $0 })
            if let mediaRef = videoBatch?.ref ?? showMe?.packet.ref, result["show_me"] != mediaRef {
                throw NativeError.message(L10n.pick("Ответ не подтвердил вложение. Проверьте журнал перед повтором.", "Media receipt missing. Check the log before retrying."))
            }
            if usePersona {
                state.personaReceipt = try NativePersonaTurnReceipt(result["persona_activation"])
            } else if !result["persona_activation"].isNull {
                throw NativeError.message(L10n.text("Ядро вернуло Persona receipt без активированного opt-in."))
            }
            let evidence = result["cognitive_turn"]
            try checkKnowledgeMetadata(result["knowledge_context"])
            let returnedNotes = result["knowledge_context"]["project_memory"].items
            if automaticRecall {
                let report = try NativeProjectRecallReport(result["knowledge_context"]["project_recall"], notes: returnedNotes, run: result["work_session"])
                guard report.matches(conversation: conversationID, text: text, workspace: conversation.workspacePath,
                                     mode: mode),
                      expectedProjectSnapshot == nil || expectedProjectSnapshot?.isNull == true || report.value["source_snapshot_hash"] == expectedProjectSnapshot,
                      result["knowledge_context"] == result["work_session"]["context_manifest"]["knowledge_context"] else { throw NativeProjectRecallReport.error() }
            } else {
                guard result["knowledge_context"]["project_recall"].isNull,
                      returnedNotes.count == projectNotes.count, zip(returnedNotes, projectNotes).allSatisfy({ row, note in
                    row["id"] == note.raw["id"] && row["record_hash"] == note.raw["record_hash"]
                }) else { throw projectMemoryError() }
            }
            guard result["knowledge_context"]["skill_task"] == (skillTask?.reference ?? .null) else { throw skillTaskError() }
            if automaticSkills {
                let report = try NativeAutoSkillsReport(result["auto_skills"], run: result["work_session"])
                // Native asks the core for the local keyword match (`local_skill_selection`), so its
                // local states are a completed selection too.
                guard ["selected", "no_match", "local_selected", "local_no_match", "empty", "unavailable"].contains(report.state),
                      report.matches(conversation: conversationID, text: text, workspace: conversation.workspacePath,
                                     mode: mode) else { throw NativeAutoSkillsReport.error() }
                state.autoSkillsReport = report
            } else if !result["auto_skills"].isNull { throw NativeAutoSkillsReport.error() }
            let raw = result["text"].text
            let body = result["exit_requested"].flag ? L10n.text("Сессия ядра завершена. История диалога сохранена локально.") : evidence.isNull ? raw : evidence["response"].text
            var notices = result["notices"].items.map(\.text)
            let personalCount = result["personal_note_count"].integer
            if (1...5).contains(personalCount) {
                notices.append(L10n.pick("Из архива ChatGPT подобрано заметок: \(personalCount)",
                                         "Notes selected from ChatGPT history: \(personalCount)"))
            }
            var suggestions: JSONValue?
            if !result["memory_suggestions"].isNull {
                do {
                    guard suggestMemory else { throw memorySuggestionError() }
                    let report = try MemorySuggestionsReport(result["memory_suggestions"], text: text, run: result["work_session"])
                    guard UUID(uuidString: report.source["conversation_id"].text) == conversationID,
                          ProjectMemoryScope(conversationID: conversationID, workspace: conversation.workspacePath ?? "").matches(report.source["workspace"]) else { throw memorySuggestionError() }
                    if report.value["state"] == .string("unavailable") { notices.append(L10n.text("Предложения памяти недоступны: проверьте папку, настройки и заметки. Ответ сохранён; автоматической записи памяти не было.")) }
                    if !report.items.isEmpty { suggestions = report.value }
                } catch { notices.append(L10n.text("Предложения памяти не прошли проверку источника. Ответ сохранён без карточек; ничего не записано в заметки проекта.")) }
            }
            if !result["envelope_warning"].text.isEmpty { notices.append(result["envelope_warning"].text) }
            try NativeImageAttachment.validate(result["image_context"].items)
            guard images.isEmpty || result["image_context"] == .array(images) else {
                throw NativeError.message(L10n.text("Результат не подтвердил выбранные изображения. Запрос не повторялся; проверьте журнал работы."))
            }
            try NativePDFAttachment.validate(result["pdf_context"].items)
            guard pdfs.isEmpty || result["pdf_context"] == .array(pdfs) else {
                throw NativeError.message(L10n.text("Результат не подтвердил выбранные страницы PDF. Запрос не повторялся; проверьте журнал работы."))
            }
            var turnReference: JSONValue?
            if !operatorInput && ["codex", "ollama", "api", "claude", "acp"].contains(conversation.provider) {
                let run = try NativeWorkSession(result["work_session"])
                guard run.id == requestedRunID?.uuidString.lowercased(), let receipt = run.turnReceipt else {
                    throw NativeError.message(L10n.text("Завершённый ответ не содержит проверяемую квитанцию связи с запуском. Запрос не повторялся."))
                }
                turnReference = try NativeTurnReference.make(
                    receipt: receipt.value, source: userMessage, conversation: conversationID, response: raw
                )
            } else if !result["work_session"]["turn_receipt"].isNull {
                throw NativeError.message(L10n.text("Квитанция связи появилась на неподдерживаемом маршруте. Ответ не сохранён и запрос не повторялся."))
            }
            let message = ChatMessage(role: result["operator"].flag ? "report" : "assistant", text: body,
                                      raw: raw, evidence: evidence, notices: notices,
                                      personalTurn: result["shared_persona"].isNull ? nil : true,
                                      fileContext: result["workspace_context"].items,
                                      imageContext: result["image_context"].items,
                                      pdfContext: result["pdf_context"].items,
                                      agentRun: result["agent_run"].isNull ? nil : result["agent_run"],
                                      workLog: result["work_log"].isNull ? nil : result["work_log"],
                                      autoSkills: state.autoSkillsReport?.value,
                                      knowledgeContext: result["knowledge_context"].isNull ? nil : result["knowledge_context"],
                                      memorySuggestions: suggestions, memorySuggestionSourceID: suggestions == nil ? nil : userMessage.id,
                                      turnReference: turnReference,
                                      learningOffer: result["learning"]["state"].text == "review" && policy == .review ? true : nil,
                                      codexLink: link,
                                      codexUsage: link == nil ? nil : state.flow.context,
                                      codexApplied: state.flow.applied.isEmpty ? nil : state.flow.applied)
            append(message, to: conversationID)
            showMe?.responseID = message.id
            if !operatorInput, useDraft, let current = conversations.firstIndex(where: { $0.id == conversationID }) {
                conversations[current].pendingCriteria = []
                projectNoteSelections[conversationID] = nil
                preparedSkillTasks[conversationID] = nil
            }
            if selectedID == conversationID {
                inspectedMessageID = message.id
                if !result["provider_thread"].isNull { codexThreadStatus = .null }
            }
            success = !operatorInput && !body.isEmpty && !result["exit_requested"].flag
            state.status = "Готов"
        } catch {
            if let current = conversations.firstIndex(where: { $0.id == conversationID }),
               let failed = conversations[current].messages.firstIndex(where: { $0.id == userMessage.id }) {
                conversations[current].messages[failed].isError = true
            }
            let caution = grant == nil && project == nil && !apiWorkspaceToolsAllowed(conversation) ? "" : L10n.text("\nДействия могли уже изменить файлы. Проверьте журнал и результат перед повтором; автоматического отката нет.")
            let detail = error.localizedDescription
            let reason = conversation.provider == "acp" && detail.hasPrefix("ACP: ") ? ExternalAgents.message(String(detail.dropFirst(5))) : detail
            let failure = ChatMessage(role: "report", text: reason + caution, isError: true,
                               agentRun: state.agentReceipt.isNull ? nil : state.agentReceipt,
                               workLog: state.workLog.isNull ? nil : state.workLog, autoSkills: state.autoSkillsReport?.value,
                               limitResetsAt: (error as? ClaudeLimitError)?.resetsAt,
                               limitOrigin: conversation.provider == "claude" && Self.claudeLimitPrefixes.contains(where: error.localizedDescription.hasPrefix)
                                   ? ClaudeLimitOrigin(workspace: conversation.workspacePath, accountRef: state.flow.accountProof) : nil)
            append(failure, to: conversationID)
            showMe?.errorID = failure.id
            if grant != nil { discardAgentGrants(for: conversationID, forgetSelection: false) }
            if useDraft, let current = conversations.firstIndex(where: { $0.id == conversationID }),
               conversations[current].pendingFiles.isEmpty, conversations[current].pendingImages.isEmpty,
               conversations[current].pendingPDFs.isEmpty, conversations[current].pendingVideos.isEmpty,
               conversations[current].draft.isEmpty || conversations[current].draft == conversation.draft {
                // Restore the failed request's selection without adding its files
                // to a different message the user has started drafting meanwhile.
                conversations[current].pendingFiles = files
                conversations[current].pendingImages = images
                conversations[current].pendingPDFs = pdfs
                conversations[current].pendingVideos = videos
            }
            if useDraft, let current = conversations.firstIndex(where: { $0.id == conversationID }), conversations[current].draft.isEmpty {
                conversations[current].draftContinuation = continuation
                if selectedID == conversationID { setComposer(text, preservingContinuation: true) }
                else { conversations[current].draft = text }
            }
            state.status = "Запрос не завершён"
        }
        if let current = conversations.firstIndex(where: { $0.id == conversationID }) {
            if success || !state.flow.capabilities.isEmpty { conversations[current].pendingBranch = nil }
            if let link, delegatedBy == nil, var goal = conversations[current].sessionGoal, goal.link.matches(conversation),
               goal.link.mode == link.mode, !goal.paused && !goal.exhausted {
                if let tokens = state.flow.context?["turn_tokens"].integer, tokens > 0 {
                    goal.spent += tokens
                    goal.seconds += max(0, Int(Date().timeIntervalSince(state.startedAt ?? Date())))
                } else { goal.paused = true }
                if !success || goal.exhausted || state.flow.cancelled { goal.paused = true }
                conversations[current].sessionGoal = goal
                if goal.paused { pauseNextTasks(conversationID) }
            }
            let missingOwner = ["claude", "codex"].contains(conversation.provider) && state.flow.accountProof == nil
            if !success || missingOwner || state.flow.cancelled || conversations[current].nextTasks.isEmpty {
                pauseNextTasks(conversationID)
            } else if let proof = state.flow.accountProof { state.flow.queueProof = proof }
        }
        closeTaskUpdateQueue(execution: state)
        stopWorkspaceTools(for: state)
        if showMe?.repair == true { discardAgentGrants(for: conversationID, forgetSelection: false) }
        let cancelledForDuck = state.flow.cancelled
        state.clearTurn()
        releaseIdleBridges()
        let saved = persist()
        if !operatorInput { duck.finished(id: conversationID, success: saved && success, cancelled: cancelledForDuck) }
        if !saved { pauseNextTasks(conversationID) }
        else if state.flow.lease != nil { advanceAfterDelivery(state, source: userMessage.id) }
        showMe?.saved = saved
        telegram.taskEnded(app: self, id: conversationID, source: userMessage.id, saved: saved)
        if selectedID == conversationID {
            await refreshCodexThreadStatus()
            if selectedID == conversationID { await refresh() }
        }
    }

    func stop() async {
        guard let id = selectedID else { return }
        await stop(conversationID: id)
    }

    func stop(conversationID: UUID) async {
        guard let state = executions[conversationID], let run = state.activeRunID else { return }
        do { _ = try await requestStop(state, run: run) }
        catch { if selectedID == conversationID && state.activeRunID == run { report(error) } }
    }

    @discardableResult
    func requestStop(_ state: ConversationExecution, run: String) async throws -> JSONValue {
        guard executions[state.conversationID] === state, state.activeRunID == run else { throw CancellationError() }
        state.flow.cancelled = true; pauseNextTasks(state.conversationID)
        if state.preparationID == run {
            state.finishPreparation(run)
            state.status = L10n.pick("Остановлено до отправки", "Stopped before sending")
            return .string(state.status)
        }
        stopWorkspaceTools(for: state)
        closeTaskUpdateQueue(execution: state)
        persist()
        do {
            let result = try await state.client.request("cancel", ["request_id": .string(run)])
            guard result["cancel_requested"].flag else {
                throw NativeError.message(L10n.pick("Остановка не подтверждена. Проверьте результат задачи.",
                                                    "Stop was not confirmed. Check the task result."))
            }
            let notice = result["notice"]
            if executions[state.conversationID] === state, state.activeRunID == run { state.status = notice.text }
            return notice
        } catch {
            // Permit another Stop for this run only. Never reopen tool access or resume the queue.
            if executions[state.conversationID] === state, state.activeRunID == run {
                state.flow.cancelled = false
                state.status = error.localizedDescription
            }
            throw error
        }
    }
}
