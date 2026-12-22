import AppKit
import Combine
import Foundation
import UniformTypeIdentifiers

enum WorkspaceSection: String {
    case chat, commands, overview, workspace, memory, goals, skills, github, images, files
    var libraryCollection: LibraryCollection? { LibraryCollection(rawValue: rawValue) }
    /// The library's pictures and files sent to chats.
    var attachmentLibrary: Bool { self == .images || self == .files }
}

struct PendingOperatorAction: Identifiable {
    let id = UUID()
    let text: String
    let conversationID: UUID
    let summary: String
}

struct PendingPersonaActivation: Identifiable {
    let id = UUID()
    let conversationID: UUID
    let provider: String
    let model: String
    let accessMode: String
    let workspaceRoot: String?
    let readinessHash: String
}

@MainActor
final class AppModel: ObservableObject {
    @Published var conversations: [Conversation] = []
    // Unsent panel launchers are UI drafts, not entries in the conversation list.
    @Published var provisionalPanelConversations: Set<UUID> = []
    @Published var selectedID: UUID? {
        didSet {
            if !initializing, oldValue != selectedID {
                dictation.stop(for: oldValue)
                projectWindows.projectChanged(self)
            }
            if !initializing {
                if let id = selectedID { _ = execution(for: id) }
                liveVoice.updateContext(app: self)
            }
            if !initializing, let oldValue, oldValue != selectedID { finishPanelDraft(oldValue) }
        }
    }
    @Published var section: WorkspaceSection = .chat {
        didSet { if !initializing, section != .chat { dictation.stop(for: selectedID) } }
    }
    @Published var composer = "" { didSet { if !initializing { dictation.composerChanged(conversationID: selectedID) }; draftChanged() } }
    @Published var composerRevision = 0
    @Published var bootstrap: JSONValue = .null
    let codexAccounts: CodexAccounts
    private var accountsObservation: AnyCancellable?
    var account: JSONValue { get { selectedCodexAccount.account } set { selectedCodexAccount.account = newValue } }
    var codexUsage: CodexUsageModel { selectedCodexAccount.usage }
    var presentedCodexAccount: CodexAccountConnection?
    let claudeAccount: ClaudeAccountModel
    var presentedUsageProvider = "codex"
    @Published var claudeAuthenticating = false
    @Published var claudeAuthenticationTerminal: WorkspaceTerminal?
    @Published var claudeAccountError: String?
    let externalAgents: ExternalAgents
    let apiConnections: ModelAPIConnections
    let studio: MediaStudio
    @Published var apiWebSessions: [UUID: String] = [:]
    let workspaceServices: WorkspaceServices
    @Published var workspaceDelegationEnabled: Set<UUID> = []
    let messengers: MessengerConnections
    let telegram: TelegramRemoteModel
    let duck: DesktopDuck
    let mobile: MobileRemoteModel
    let liveVoice: LiveVoiceModel
    let responseReader = ResponseReader()
    let dictation: DictationModel
    lazy var showMe = ShowMeStudio(app: self)
    let responseAttention: ResponseAttention
    let replyNotifications: ReplyNotifications
    let limitContinuations = LimitContinuations()
    let projectLayouts: ProjectLayouts
    let projectWindows: ProjectWindowMemory
    @Published var questionDestination: UUID?
    let clarificationDrafts = ClarificationDrafts()
    let chatFind = ChatFindModel()
    private var attentionObservation: AnyCancellable?
    let sidebarProjectOrder: SidebarProjectOrder
    let desktop: DesktopPresentation
    /// Copies of the pictures and files sent to chats, kept until the operator deletes them.
    let attachmentLibrary: AttachmentLibraryModel
    let browserSites = BrowserSites()
    let downloads: BrowserDownloads
    let bookmarks: ProjectBookmarks
    let appUpdate: AppUpdateMonitor
    let computerUse = ComputerUseController()
    let presentations = WorkspacePresentations()
    let conversationRouting = ConversationRouting()
    @Published var showSettings = false
    // Model settings belong to the originating composer even in a detached window.
    @Published var settingsConversationID: UUID?
    @Published var showFirstLaunch = false
    @Published var exitPrompt: WorkspaceExitPrompt?
    var discardUnsavedOnExit = false
    @Published var showLiveVoice = false {
        didSet { if oldValue != showLiveVoice { desktop.setVoiceVisible(showLiveVoice, app: self) } }
    }
    @Published var showAppUpdates = false
    @Published var showCodexUsage = false
    @Published var showCodexAccounts = false
    var codexAccountsConversationID: UUID?
    var models: [JSONValue] { get { selectedCodexAccount.models } set { selectedCodexAccount.models = newValue } }
    @Published var modelSelectionNotice: String?
    @Published var codexThreadStatus: JSONValue = .null
    @Published var loadingCodexThreadStatus = false
    @Published var idleStatus = "Готов"
    @Published var operationBusy = false
    var idleConnectionSweep: Task<Void, Never>?
    @Published var executions: [UUID: ConversationExecution] = [:]
    var connecting: Bool { get { selectedCodexAccount.connecting } set { selectedCodexAccount.connecting = newValue } }
    @Published var cloudConsent = false {
        didSet {
            guard !initializing, !restoringPreferences else { return }
            do {
                try savePreferences()
                invalidateSessionSpinePilot()
                if !cloudConsent { discardAgentGrants(); codexAccounts.clearUsage(); claudeAccount.clear(); liveVoice.stop() }
            }
            catch {
                restoringPreferences = true
                cloudConsent = oldValue
                restoringPreferences = false
                report(error)
            }
        }
    }
    @Published var personaEnabled = false {
        didSet {
            guard !initializing, !restoringPreferences else { return }
            do {
                try savePreferences()
                invalidateContextPreview()
                invalidateSessionSpinePilot()
            }
            catch {
                restoringPreferences = true
                personaEnabled = oldValue
                restoringPreferences = false
                report(error)
            }
        }
    }
    var loginPending: Bool { get { selectedCodexAccount.loginPending } set { selectedCodexAccount.loginPending = newValue } }
    @Published var error: String?
    @Published var historyPersistence = HistoryPersistenceState()
    @Published var showHistoryBackups = false
    let learningDefaults: UserDefaults
    @Published var homeChatID: UUID?
    @Published var homeControls = true
    @Published var homeDownloads = false
    @Published var learningRevision = 0
    private let learningKey: String
    @Published var searchProjectConversations: Bool {
        didSet {
            learningDefaults.set(searchProjectConversations, forKey: learningKey + ".archive")
            invalidateContextPreview()
        }
    }
    @Published var learningMode: LearningMode {
        didSet {
            learningDefaults.set(learningMode.rawValue, forKey: learningKey)
            contextPreview = nil
        }
    }
    @Published var settingsSection: NativeSettingsSection = .models {
        didSet { if settingsSection != .services { settingsConnection = nil } }
    }
    /// The connection whose page is open in Settings → Connections; nil shows the list.
    @Published var settingsConnection: ConnectionKind?
    @Published var historyBackupPreview: ChatBackupPreview?
    @Published var historyBackupItems: [ChatBackupSummary] = []
    @Published var historyBackupError: String?
    @Published var historyBackupNotice: String?
    @Published var showInspector = false
    let workspacePanels: WorkspacePanels
    var workspacePanel: WorkspacePanelModel { workspacePanels.activePanel }
    let github = GitHubModel()
    let privateBackup = PrivateBackupModel()
    @Published var showPrivateBackup = false
    @Published var privateBackupRestartRequired = false
    var quitAfterPrivateBackup = false
    @Published var inspectedMessageID: UUID?
    @Published var pendingAction: PendingOperatorAction?
    @Published var pendingPersonaActivation: PendingPersonaActivation?
    @Published var pendingAgentAccess: PendingAgentAccess?
    @Published var agentGrants: [UUID: AgentAccessGrant] = [:]
    @Published var rememberedAgentAccess: [RememberedAgentAccess] = []
    var restoringAgentAccess: [UUID: Task<AgentAccessGrant, Error>] = [:]
    @Published var computerUsePermissionIssue = false
    @Published var showWorkSessions = false
    @Published var showConversationHistory = false
    @Published var showAutomations = false
    let automations: AutomationCenter
    @Published var transcriptDestination: TranscriptDestination?
    @Published var inspectedWorkSessionID: String?
    @Published var showContextDesk = false
    @Published var showPersonaInspector = false
    @Published var showMemoryWorkshop = false
    @Published var skillAuthoring: SkillAuthoringModel?
    @Published var skillInspection: SkillInspectionModel?
    @Published var skillOutcome: SkillOutcomeModel?
    @Published var skillDecision: SkillDecisionModel?
    @Published var skillLifecycleApply: SkillLifecycleApplyModel?
    @Published var skillRestore: SkillRestoreModel?
    @Published var skillHistory: SkillHistoryModel?
    @Published var projectMemory: ProjectMemoryModel?
    @Published var memorySuggestion: MemorySuggestionModel?
    @Published var reviewedMemorySuggestions: Set<String> = []
    @Published var projectNoteSelections: [UUID: [ProjectNote]] = [:]
    @Published var skillTask: SkillTaskModel?
    @Published var preparedSkillTasks: [UUID: PreparedSkillTask] = [:]
    @Published var showTaskCriteria = false
    @Published var imagePreview: NativeImagePreview?
    @Published var pdfPreview: NativePDFPreview?
    @Published var loadingPDFPreview = false
    @Published var loadingImagePreview = false
    @Published private(set) var imageThumbnails: [String: NSImage] = [:]
    @Published var attachmentDropPreview: NativeAttachmentDropPreview?
    @Published var attachmentDropTarget: UUID?
    @Published var checkingAttachmentID: UUID?
    @Published var videoImports: [UUID: Task<Void, Never>] = [:]
    var loadingDroppedAttachments: Bool { checkingAttachmentID != nil || !videoImports.isEmpty }
    func checkingAttachments(_ id: UUID?) -> Bool {
        checkingAttachmentID != nil || id.flatMap { videoImports[$0] } != nil
    }
    func targetDrop(_ id: UUID?, active: Bool) {
        if active { attachmentDropTarget = id }
        else if attachmentDropTarget == id { attachmentDropTarget = nil }
    }
    @Published var contextPreview: NativeContextPreview?
    @Published var contextPreviewError: String?
    @Published private(set) var loadingContextPreview = false
    @Published private(set) var personaPreview: NativePersonaPreview?
    @Published private(set) var personaPreviewError: String?
    @Published private(set) var loadingPersonaPreview = false
    @Published private(set) var personaReadiness: NativePersonaReadiness?
    @Published private(set) var personaReadinessError: String?
    @Published private(set) var loadingPersonaReadiness = false
    @Published var workSessions: [NativeWorkSession] = []
    @Published var workSessionsTotal: Int?
    @Published var workSessionsNextCursor: JSONValue?
    @Published var workSessionsPath = ""
    @Published var workSessionsWarning: String?
    @Published var workSessionsActionError: String?
    @Published var loadingWorkSessions = false
    @Published var sessionSpinePreview: NativeSessionSpinePreview?
    @Published var loadingSessionSpinePreview = false
    @Published var sessionSpineReadiness: NativeSessionSpineActivationReadiness?
    @Published var sessionSpinePilotGrant: NativeSessionSpinePilotGrant?
    @Published var sessionSpineAcceptance: NativeSessionSpineAcceptanceRehearsal?
    @Published var sessionSpineAcceptanceGrant: NativeSessionSpineAcceptanceGrant?
    @Published var sessionSpineWriterPreview: NativeSessionSpineWriterPreview?
    @Published var sessionSpineWriterReceipt: NativeSessionSpineWriterReceipt?
    @Published var loadingSessionSpineWriter = false
    @Published var applyingSessionSpineWriter = false
    @Published var conversationSearch = ""
    @Published var showArchived = false
    @Published var workspaceStatus: JSONValue = .null
    @Published var filePreview: JSONValue = .null
    @Published var loadingWorkspace = false
    @Published var workspaceError: String?
    @Published var ollamaStatus: JSONValue = .null
    @Published private(set) var libraryPage: LibraryPage?
    @Published private(set) var libraryDetail: LibraryDetail?
    @Published private(set) var selectedLibraryID: String?
    @Published var libraryQuery = ""
    @Published var libraryFilter: LibraryFilter = .current
    @Published private(set) var loadingLibrary = false
    @Published private(set) var loadingLibraryDetail = false
    @Published private(set) var libraryError: String?
    @Published private(set) var libraryDetailError: String?
    @Published var memoryWorkshop: NativeMemoryWorkshop?
    @Published private(set) var loadingMemoryWorkshop = false
    @Published var memoryWorkshopError: String?
    @Published private(set) var learningCandidateID: String?
    @Published private(set) var learningReview: NativeLearningReview?
    @Published private(set) var learningPreview: NativeLearningPreview?
    @Published private(set) var learningResult: NativeLearningResult?
    @Published private(set) var learningReviewError: String?
    @Published private(set) var loadingLearningReview = false
    @Published private(set) var committingLearningReview = false
    @Published private(set) var learningReferenceIDs: [String] = []
    @Published var learningReferenceQuery = "" { didSet { invalidateLearningConfirmation() } }
    @Published var learningReason = "" { didSet { invalidateLearningConfirmation() } }
    let serviceClient: BridgeClient
    var localRestart: LocalRestart?
    var client: BridgeClient { selectedExecution?.client ?? serviceClient }
    let store: ChatStore
    let preferences: PreferenceStore
    private var started = false
    var initializing = true
    private var restoringPreferences = false
    var restoringDraft = false
    var dirtyDraft = false
    var draftSave: Task<Void, Never>?
    private var libraryRequest = UUID()
    private var libraryDetailRequest = UUID()
    private var memoryWorkshopRequest = UUID()
    private var learningReviewRequest = UUID()
    private var pendingLearningSelection: NativeLearningSelection?
    var workSessionsRequest = UUID()
    var sessionSpinePreviewRequest = UUID()
    private var contextPreviewRequest = UUID()
    private var personaPreviewRequest = UUID()
    private var personaReadinessRequest = UUID()

    init(configuration: LaunchConfiguration = .load(), historyStore: ChatStore? = nil,
         uiDefaults: UserDefaults = .standard, dictationSpeech: DictationRecognizing? = nil,
         telegram: TelegramRemoteModel? = nil, claudeAccount: ClaudeAccountModel? = nil,
         macVoice: MacVoiceConversation? = nil, desktop: DesktopPresentation? = nil,
         automationVault: AutomationStore? = nil, apiKeyReader: ModelAPIConnections.KeyReader? = nil) {
        self.claudeAccount = claudeAccount ?? ClaudeAccountModel()
        let modeKey = NativeUIPreference.key("projectLearning", stateDirectory: configuration.stateDirectory)
        learningKey = modeKey
        learningDefaults = uiDefaults
        let homePreference = NativeUIPreference.key("homeChat", stateDirectory: configuration.stateDirectory)
        homeChatID = uiDefaults.string(forKey: homePreference).flatMap(UUID.init(uuidString:))
        homeControls = uiDefaults.object(forKey: homePreference + ".control") as? Bool ?? true
        learningMode = LearningMode(rawValue: uiDefaults.string(forKey: modeKey) ?? "") ?? .review
        searchProjectConversations = uiDefaults.object(forKey: modeKey + ".archive") as? Bool ?? true
        appUpdate = AppUpdateMonitor(stateDirectory: configuration.stateDirectory, defaults: uiDefaults, automaticDefault: configuration.isPortable)
        bookmarks = ProjectBookmarks(directory: configuration.stateDirectory, defaults: uiDefaults)
        downloads = BrowserDownloads(directory: configuration.stateDirectory,
                                     memory: configuration.projectRoot.appendingPathComponent("proto_mind/data"), defaults: uiDefaults)
        projectLayouts = ProjectLayouts(directory: configuration.stateDirectory, defaults: uiDefaults)
        projectWindows = ProjectWindowMemory(directory: configuration.stateDirectory, defaults: uiDefaults)
        workspacePanels = WorkspacePanels(stateDirectory: configuration.stateDirectory, defaults: uiDefaults)
        externalAgents = ExternalAgents(configuration: configuration, defaults: uiDefaults)
        apiConnections = ModelAPIConnections(stateDirectory: configuration.stateDirectory, defaults: uiDefaults,
                                             readKey: apiKeyReader)
        studio = MediaStudio(configuration: configuration, defaults: uiDefaults)
        workspaceServices = WorkspaceServices(configuration: configuration, defaults: uiDefaults)
        messengers = MessengerConnections(profile: configuration.stateDirectory, temporary: configuration.isGuest)
        self.telegram = telegram ?? TelegramRemoteModel(profile: configuration.stateDirectory)
        duck = DesktopDuck(profile: configuration.stateDirectory, defaults: uiDefaults)
        self.mobile = MobileRemoteModel(profile: configuration.stateDirectory)
        self.desktop = desktop ?? DesktopPresentation(stateDirectory: configuration.stateDirectory, defaults: uiDefaults)
        liveVoice = LiveVoiceModel(stateDirectory: configuration.stateDirectory, defaults: uiDefaults, macVoice: macVoice)
        dictation = DictationModel(stateDirectory: configuration.stateDirectory, defaults: uiDefaults, speech: dictationSpeech)
        responseAttention = ResponseAttention(stateDirectory: configuration.stateDirectory, defaults: uiDefaults)
        replyNotifications = ReplyNotifications(stateDirectory: configuration.stateDirectory, defaults: uiDefaults)
        let library = AttachmentLibraryModel(stateDirectory: configuration.stateDirectory)
        attachmentLibrary = library
        AttachmentThumbnails.library = library.folder
        sidebarProjectOrder = SidebarProjectOrder(stateDirectory: configuration.stateDirectory, defaults: uiDefaults)
        automations = AutomationCenter(configuration, vault: automationVault)
        serviceClient = BridgeClient(configuration: configuration)
        codexAccounts = CodexAccounts(configuration: configuration, defaults: uiDefaults, mainClient: serviceClient)
        store = historyStore ?? ChatStore(directory: configuration.stateDirectory)
        preferences = PreferenceStore(directory: configuration.stateDirectory)
        do {
            try PrivateStateAccess.requireAvailable(configuration.projectRoot.appendingPathComponent("proto_mind/data"))
            try store.resumeProtectionIfNeeded()
            let archive = try store.load()
            conversations = archive.conversations
            selectedID = conversations.first { $0.id == archive.selectedID }?.id ?? conversations.first?.id
        } catch {
            self.error = error.localizedDescription
            historyPersistence = HistoryPersistenceState(failure: error.localizedDescription, requiresRecovery: store.writeBlocked)
        }
        do {
            try PrivateStateAccess.requireAvailable(configuration.projectRoot.appendingPathComponent("proto_mind/data"))
            let saved = try preferences.load()
            cloudConsent = saved.cloudProcessingAllowed
            personaEnabled = saved.personaEnabled
            rememberedAgentAccess = saved.cloudProcessingAllowed ? saved.rememberedAgentAccess : []
        }
        catch { self.error = error.localizedDescription }
        if conversations.isEmpty {
            var chat = Conversation()
            if configuration.isPortable { chat.provider = "codex"; chat.model = "" }
            conversations = [chat]
            selectedID = chat.id
        }
        composer = selected?.draft ?? ""
        duck.app = self
        studio.onMediaResult = { [weak duck] ready in
            if let duck, duck.present { duck.feedback(ready ? .happy : .error, audible: duck.sound == .chirp) }
        }
        serviceClient.onEvent = { [weak self] event in
            guard let self, let state = self.executions.values.first(where: { $0.requestID == event["request_id"].text }) else { return }
            self.receiveExecutionEvent(event, state: state)
        }
        if let id = selectedID { _ = execution(for: id) }
        presentations.reveal = { [weak self] in
            guard let self else { return }
            self.dictation.stop()
            self.desktop.revealMainContent()
        }
        for panel in [workspacePanels.upper, workspacePanels.lower] + self.desktop.companions.surfaces.map(\.panel) {
            panel.browserSites = browserSites
            panel.browserDownloads = downloads
        }
        if !historyPersistence.blocksSubmission { responseAttention.prune(conversations) }
        attentionObservation = responseAttention.objectWillChange.sink { [weak self] _ in self?.objectWillChange.send() }
        accountsObservation = codexAccounts.objectWillChange.sink { [weak self] in self?.objectWillChange.send() }
        for chat in conversations { _ = codexAccounts.connection(chat.codexAccountID) }
        initializing = false
        projectWindows.start(self)
        idleConnectionSweep = Task { @MainActor [weak self] in
            while !Task.isCancelled {
                do { try await Task.sleep(for: .seconds(60)) } catch { return }
                guard let self else { return }
                self.releaseIdleBridges()
            }
        }
    }

    func savePreferences() throws {
        guard !privateBackupRestartRequired else { throw NativeError.message(L10n.text("Перезапустите Proto-Mind после восстановления данных.")) }
        limitContinuations.revalidate(self)
        try preferences.save(NativePreferences(
            cloudProcessingAllowed: cloudConsent,
            personaEnabled: personaEnabled,
            rememberedAgentAccess: cloudConsent ? rememberedAgentAccess : []
        ))
    }

    var selected: Conversation? { conversations.first { $0.id == selectedID } }
    var listedConversations: [Conversation] {
        conversations.filter { !provisionalPanelConversations.contains($0.id) }
    }
    var visibleConversations: [Conversation] {
        let query = conversationSearch.trimmingCharacters(in: .whitespacesAndNewlines)
        return listedConversations.filter { chat in
            // An unused "New chat" is listed only while it is open; it reappears once it is used.
            chat.id != homeChatID && chat.archived == showArchived && (chat.id == selectedID || !chat.isUntouched)
                && (query.isEmpty || chat.title.localizedCaseInsensitiveContains(query)
                || chat.messages.contains { $0.searchableText.localizedCaseInsensitiveContains(query) })
        }.sorted { $0.updatedAt == $1.updatedAt ? $0.id.uuidString < $1.id.uuidString : $0.updatedAt > $1.updatedAt }
    }
    var messages: [ChatMessage] { selected?.messages ?? [] }
    var evidenceMessage: ChatMessage? {
        conversations.lazy.flatMap(\.messages).first { $0.id == inspectedMessageID } ?? messages.last { $0.role != "user" && !$0.isError }
    }
    var contextLabel: String {
        bootstrap["context_injection"].isNull ? L10n.text("Context: неизвестно") : bootstrap["context_injection"].flag ? L10n.text("Context: включён") : L10n.text("Context: выключен")
    }

    var contextRequestParameters: [String: JSONValue]? { selectedID.flatMap { contextRequestParameters(for: $0) } }
    func contextRequestParameters(for id: UUID) -> [String: JSONValue]? {
        guard let conversation = conversations.first(where: { $0.id == id }) else { return nil }
        let context = ConversationComposerContext(app: self, id: id)
        var params: [String: JSONValue] = [
            "text": .string(context.draft), "conversation_id": .string(conversation.id.uuidString),
            "provider": .string(conversation.provider), "model": .string(conversation.model),
            "reasoning_effort": .string(["codex", "claude", "acp"].contains(conversation.provider) ? conversation.reasoningEffort : ""),
            "history": .array(conversation.history), "files": .array(conversation.pendingFiles),
            "images": .array(conversation.pendingImages),
            "pdfs": .array(conversation.pendingPDFs),
            "project_memory": .array((projectNoteSelections[id] ?? []).map(\.selection)),
            "criteria": .array(conversation.pendingCriteria.map(JSONValue.string)),
            "auto_skills": .bool(LearningMode.supports(conversation.provider) && conversation.autoSkillsEnabled),
            "auto_project_recall": .bool(LearningMode.supports(conversation.provider) && conversation.autoProjectRecallEnabled),
            "project_recall_algorithm": .string(LearningMode.algorithm),
            "learning_mode": .string(learningMode.rawValue),
            "learning_enabled": .bool(conversation.memorySuggestionsEnabled),
            "memory_archive": memoryArchive(for: conversation),
            "local_skill_selection": .bool(true),
            "persona_enabled": .bool(personaEnabled && validProjectGrant(conversation) == nil && ["codex", "ollama"].contains(conversation.provider)),
            "cloud_consent": .bool(cloudConsent), "access_mode": .string(accessMode(conversation))
        ]
        if let path = conversation.workspacePath { params["workspace_root"] = .string(path) }
        if homeControlsAvailable(conversation) && !context.draft.hasPrefix("/") {
            params["pm_control"] = .bool(true)
            params["workspace_tools_version"] = .number(1)
            if conversation.provider == "api" { params["api_workspace_tools"] = .bool(apiWorkspaceToolsAllowed(conversation)) }
        }
        if let pendingSkillTask = preparedSkillTasks[id] { params["skill_task"] = pendingSkillTask.selection }
        if validProjectGrant(conversation) == nil {
            attachPersonalRoute(for: conversation, to: &params, preview: true)
        }
        if context.fullAccess, let grant = agentGrants[conversation.id] {
            params["access_token"] = .string(grant.token)
            params["workspace_tools_version"] = .number(1)
        }
        return params
    }

    var personaRequestParameters: [String: JSONValue]? {
        guard let conversation = selected else { return nil }
        var params: [String: JSONValue] = [
            "conversation_id": .string(conversation.id.uuidString),
            "provider": .string(conversation.provider),
            "model": .string(conversation.model),
            "cloud_consent": .bool(cloudConsent),
            "access_mode": .string(fullAccessEnabled ? "full_access" : "chat")
        ]
        if let path = conversation.workspacePath { params["workspace_root"] = .string(path) }
        if fullAccessEnabled, let grant = agentGrants[conversation.id] {
            params["access_token"] = .string(grant.token)
        }
        return params
    }

    func invalidateContextPreview() { loadingContextPreview = false; contextPreview = nil; contextPreviewError = nil; contextPreviewRequest = UUID() }

    func refreshContextPreview() async {
        guard !busy, await prepareSelectedAgentAccess() else { return }
        guard !busy, let conversationID = selectedID, let params = contextRequestParameters else { return }
        let request = UUID()
        contextPreviewRequest = request
        contextPreview = nil; contextPreviewError = nil; loadingContextPreview = true
        defer { if contextPreviewRequest == request { loadingContextPreview = false } }
        do {
            let value = try await turnClient.request("context_preview", params)
            guard contextPreviewRequest == request, selectedID == conversationID else { return }
            guard params == contextRequestParameters else {
                throw NativeError.message(L10n.text("Состав запроса изменился. Обновите локальный просмотр."))
            }
            let preview = try NativeContextPreview(value)
            if !preview.manifest["knowledge_context"]["project_recall"].isNull {
                let recall = try NativeProjectRecallReport(preview.manifest["knowledge_context"]["project_recall"])
                guard params["auto_project_recall"] == .bool(true), params["project_memory"]?.items.isEmpty == true,
                      recall.matches(conversation: conversationID, text: params["text"]!.text.trimmingCharacters(in: .whitespacesAndNewlines),
                                     workspace: params["workspace_root"]?.text, mode: params["access_mode"]!.text) else { throw NativeProjectRecallReport.error() }
            }
            contextPreview = preview
        } catch {
            if contextPreviewRequest == request && selectedID == conversationID { contextPreviewError = error.localizedDescription }
        }
    }

    func refreshPersonaPreview() async {
        guard !busy, await prepareSelectedAgentAccess() else { return }
        guard !busy, let conversationID = selectedID, let params = personaRequestParameters else { return }
        let request = UUID()
        personaPreviewRequest = request
        personaPreview = nil; personaPreviewError = nil; loadingPersonaPreview = true
        defer { if personaPreviewRequest == request { loadingPersonaPreview = false } }
        do {
            let value = try await turnClient.request("persona_preview", params)
            guard personaPreviewRequest == request, selectedID == conversationID else { return }
            guard params == personaRequestParameters else {
                throw NativeError.message(L10n.text("Провайдер, модель или доступ изменились. Обновите PersonaSnapshot."))
            }
            personaPreview = try NativePersonaPreview(value)
        } catch {
            if personaPreviewRequest == request && selectedID == conversationID {
                personaPreviewError = error.localizedDescription
            }
        }
    }

    func refreshPersonaReadiness() async {
        guard !busy, await prepareSelectedAgentAccess() else { return }
        guard !busy, let conversationID = selectedID, let params = personaRequestParameters else { return }
        let request = UUID()
        personaReadinessRequest = request
        personaReadiness = nil; personaReadinessError = nil; loadingPersonaReadiness = true
        defer { if personaReadinessRequest == request { loadingPersonaReadiness = false } }
        do {
            let value = try await turnClient.request("persona_readiness", params)
            guard personaReadinessRequest == request, selectedID == conversationID else { return }
            guard params == personaRequestParameters else {
                throw NativeError.message(L10n.text("Провайдер, модель или доступ изменились. Обновите readiness evidence."))
            }
            personaReadiness = try NativePersonaReadiness(value)
        } catch {
            if personaReadinessRequest == request && selectedID == conversationID {
                personaReadinessError = error.localizedDescription
            }
        }
    }

    func refreshPersonaInspector() async {
        await refreshPersonaPreview()
        await refreshPersonaReadiness()
    }

    func preparePersonaActivation() async -> Bool {
        guard !globalBusy, await prepareSelectedAgentAccess() else { return false }
        guard !globalBusy, !personaEnabled, let conversation = selected,
              ["codex", "ollama"].contains(conversation.provider),
              let params = personaRequestParameters else {
            report(NativeError.message(L10n.text("Brother Persona доступна только для выбранного Codex или Ollama диалога.")))
            return false
        }
        if conversation.provider == "codex" && conversation.model.isEmpty {
            report(NativeError.message(L10n.text("Сначала явно выберите модель Codex; значение аккаунта по умолчанию не создаёт проверяемый self-model.")))
            return false
        }
        let conversationID = conversation.id
        loadingPersonaReadiness = true
        defer { loadingPersonaReadiness = false }
        do {
            let readiness = try NativePersonaReadiness(await turnClient.request("persona_readiness", params))
            guard selectedID == conversationID, params == personaRequestParameters else {
                throw NativeError.message(L10n.text("Провайдер, модель или доступ изменились. Проверьте readiness заново."))
            }
            guard readiness.status == "READY", readiness.value["selected_adapter_ready"] == .bool(true) else {
                let reason = readiness.blockers.first?.text ?? L10n.text("выбранный adapter не готов")
                throw NativeError.message(L10n.format("Brother Persona не готова к включению: \(reason)"))
            }
            personaReadiness = readiness
            personaReadinessError = nil
            pendingPersonaActivation = PendingPersonaActivation(
                conversationID: conversationID,
                provider: conversation.provider,
                model: conversation.model,
                accessMode: fullAccessEnabled ? "full_access" : "chat",
                workspaceRoot: conversation.workspacePath,
                readinessHash: readiness.value["activation_fingerprint"].text
            )
            return true
        } catch {
            pendingPersonaActivation = nil
            report(error)
            return false
        }
    }

    func confirmPersonaActivation() async {
        guard !globalBusy, await prepareSelectedAgentAccess() else { return }
        guard !globalBusy, !personaEnabled, let pending = pendingPersonaActivation,
              pending.conversationID == selectedID, let conversation = selected,
              pending.provider == conversation.provider,
              pending.model == conversation.model,
              pending.accessMode == (fullAccessEnabled ? "full_access" : "chat"),
              pending.workspaceRoot == conversation.workspacePath,
              let params = personaRequestParameters else {
            pendingPersonaActivation = nil
            report(NativeError.message(L10n.text("Условия Persona activation изменились. Начните проверку заново.")))
            return
        }
        loadingPersonaReadiness = true
        defer { loadingPersonaReadiness = false }
        do {
            let readiness = try NativePersonaReadiness(await turnClient.request("persona_readiness", params))
            guard selectedID == pending.conversationID, params == personaRequestParameters,
                  readiness.status == "READY", readiness.value["selected_adapter_ready"] == .bool(true),
                  readiness.value["activation_fingerprint"].text == pending.readinessHash else {
                throw NativeError.message(L10n.text("Readiness evidence изменилось. Ничего не включено; проверьте заново."))
            }
            pendingPersonaActivation = nil
            personaReadiness = readiness
            personaEnabled = true
            guard personaEnabled else { return }
            error = nil
            status = "Brother Persona включена · gates будут повторно проверены при Send"
        } catch {
            pendingPersonaActivation = nil
            report(error)
        }
    }

    func cancelPersonaActivation() { pendingPersonaActivation = nil }

    func disablePersona() {
        pendingPersonaActivation = nil
        personaEnabled = false
        if !personaEnabled {
            error = nil
            status = "Brother Persona выключена · следующий ход использует legacy prompt"
        }
    }

    func inspectArtifacts(_ run: NativeWorkSession) async throws -> NativeArtifactDesk {
        let params = try artifactParameters(run)
        return try NativeArtifactDesk(await client.request("artifact_list", params), run: run)
    }

    func inspectArtifact(_ artifactID: String, run: NativeWorkSession) async throws -> NativeArtifactPreview {
        var params = try artifactParameters(run)
        params["artifact_id"] = .string(artifactID)
        return try NativeArtifactPreview(await client.request("artifact_preview", params), run: run, artifactID: artifactID)
    }

    func setPendingCriteria(_ values: [String], conversationID: UUID) throws {
        guard !operationBusy, !isRunning(conversationID),
              let index = conversations.firstIndex(where: { $0.id == conversationID }), !conversations[index].archived else {
            throw NativeError.message(L10n.text("Диалог изменился или занят. Критерии не сохранены."))
        }
        let items = try NativeTaskCriteria.validate(values)
        let previous = conversations[index].pendingCriteria
        conversations[index].pendingCriteria = items
        do {
            try saveHistory()
        } catch {
            conversations[index].pendingCriteria = previous
            throw error
        }
    }

    func previewManualReview(_ run: NativeWorkSession, selection: JSONValue) async throws -> NativeManualReviewPreview {
        var params = try artifactParameters(run)
        params["review"] = selection
        return try NativeManualReviewPreview(await client.request("review_preview", params), run: run, selection: selection)
    }

    func saveManualReview(_ run: NativeWorkSession, preview: NativeManualReviewPreview) async throws -> NativeWorkSession {
        guard preview.ready, preview.value["run_id"].text == run.id, preview.value["run_fingerprint"] == run.value["fingerprint"] else {
            throw NativeError.message(L10n.text("Сначала проверьте точную ручную оценку. Ничего не записано."))
        }
        var params = try artifactParameters(run)
        params["review"] = preview.selection
        params["preview_fingerprint"] = preview.value["preview_fingerprint"]
        params["confirmation"] = .string("RECORD OPERATOR REVIEW ONLY")
        busy = true
        defer { busy = false }
        let value = try await client.request("review_save", params)
        guard value["schema"].text == "proto_mind.native_review_saved.v1", value["no_execution"] == .bool(true),
              value["mutation"].text == "private_run_review_only", value["run"]["id"].text == run.id else {
            throw NativeError.message(L10n.text("Ответ записи не прошёл проверку. Обновите журнал перед повтором: оценка могла сохраниться."))
        }
        let updated = try NativeWorkSession(value["run"])
        if let index = workSessions.firstIndex(where: { $0.id == updated.id }) { workSessions[index] = updated }
        return updated
    }

    private func artifactParameters(_ run: NativeWorkSession) throws -> [String: JSONValue] {
        guard !busy, let selected, UUID(uuidString: run.value["conversation_id"].text) == selected.id else {
            throw NativeError.message(L10n.text("Дождитесь завершения запроса и откройте журнал выбранного диалога."))
        }
        var params: [String: JSONValue] = ["conversation_id": .string(selected.id.uuidString), "run": run.reference]
        if let path = selected.workspacePath { params["workspace_root"] = .string(path) }
        return params
    }
    var providerLabel: String {
        if selected?.provider == "detached" { return L10n.pick("Выберите модель", "Choose a model") }
        switch selected?.provider { case "acp": return externalAgents.find(selected?.acpConnectionID)?.name ?? "ACP"; case "claude": return "Claude"; case "api": return L10n.text("Модель через API"); case "codex": return L10n.text("Codex · облако"); case "mock": return L10n.text("Mock · локальный тест"); default: return L10n.text("Ollama · локально") }
    }
    var computerUseAvailable: Bool { bootstrap["agent"]["computer_use"]["available"].flag }
    var computerUseVersion: String { bootstrap["agent"]["computer_use"]["version"].text }
    var fullAccessLabel: String { computerUseAvailable ? L10n.text("Полный доступ + экран") : L10n.text("Полный доступ + интернет") }
    var fullAccessEnabled: Bool {
        guard let conversation = selected else { return false }
        return hasAgentAccessSelection(conversation)
    }

    func requestAgentAccess(conversationID: UUID? = nil, in source: WorkspacePresentations? = nil) {
        guard let id = conversationID ?? selectedID,
              let conversation = conversations.first(where: { $0.id == id }),
              !operationBusy, !isRunning(id), !conversation.archived, ["codex", "claude"].contains(conversation.provider), cloudConsent else {
            report(NativeError.message(L10n.pick("Выберите Codex или Claude и разрешите облачную обработку.", "Choose Codex or Claude and allow cloud processing."))); return
        }
        let request = PendingAgentAccess(conversationID: id, workspace: conversation.workspacePath, provider: conversation.provider)
        presentations.prepare(request.id, in: source ?? presentations.currentDestination)
        pendingAgentAccess = request
    }

    func confirmAgentAccess() async {
        guard !operationBusy, let request = pendingAgentAccess, !isRunning(request.conversationID),
              let conversation = conversations.first(where: { $0.id == request.conversationID }), !conversation.archived,
              request.workspace == conversation.workspacePath, cloudConsent, conversation.provider == request.provider, ["codex", "claude"].contains(request.provider) else {
            pendingAgentAccess = nil; return
        }
        pendingAgentAccess = nil; busy = true
        defer { busy = false }
        do {
            var params: [String: JSONValue] = ["conversation_id": .string(request.conversationID.uuidString),
                "mode": .string("full_access"), "cloud_consent": .bool(cloudConsent),
                "confirmation": .string("ALLOW FULL MAC ACCESS")]
            if let workspace = request.workspace { params["workspace_root"] = .string(workspace) }
            let result = try await execution(for: request.conversationID).client.request("agent_access", params)
            guard result["mode"].text == "full_access", !result["token"].text.isEmpty,
                  result["workspace_root"] == (request.workspace.map(JSONValue.string) ?? .null),
                  let current = conversations.first(where: { $0.id == request.conversationID }), request.workspace == current.workspacePath,
                  cloudConsent, current.provider == request.provider, !current.archived else { throw NativeError.message(L10n.text("Не удалось проверить разрешение агента.")) }
            invalidateSessionSpinePilot()
            executions[request.conversationID]?.projectGrant = nil
            pauseNextTasks(request.conversationID)
            agentGrants[request.conversationID] = AgentAccessGrant(token: result["token"].text, workspace: request.workspace,
                bridgeGeneration: execution(for: request.conversationID).client.connectionGeneration)
            let previous = rememberedAgentAccess
            rememberedAgentAccess.removeAll { $0.conversationID == request.conversationID }
            rememberedAgentAccess.append(RememberedAgentAccess(conversationID: request.conversationID, workspace: request.workspace))
            do { try savePreferences() }
            catch {
                rememberedAgentAccess = previous
                agentGrants.removeValue(forKey: request.conversationID)
                _ = try? await execution(for: request.conversationID).client.request("agent_access", ["conversation_id": .string(request.conversationID.uuidString), "mode": .string("chat")])
                throw error
            }
            invalidateContextPreview()
            error = nil
            status = request.provider == "codex" && computerUseAvailable
                ? L10n.text("Полный доступ, интернет и Computer Use включены для этого диалога")
                : L10n.text("Полный доступ и интернет включены; Computer Use недоступен")
        } catch { report(error) }
    }

    func disableAgentAccess(conversationID: UUID? = nil) async {
        guard let id = conversationID ?? selectedID, !operationBusy, !isRunning(id) else { return }
        let previous = rememberedAgentAccess
        rememberedAgentAccess.removeAll { $0.conversationID == id }
        do { try savePreferences() }
        catch { rememberedAgentAccess = previous; report(error); return }
        invalidateSessionSpinePilot()
        restoringAgentAccess.removeValue(forKey: id)?.cancel()
        agentGrants.removeValue(forKey: id)
        executions[id]?.projectGrant = nil
        pauseNextTasks(id)
        invalidateContextPreview()
        busy = true
        defer { busy = false }
        do {
            _ = try await execution(for: id).client.request("agent_access", ["conversation_id": .string(id.uuidString), "mode": .string("chat")])
            error = nil
            status = "Обычный чат · инструменты выключены"
        } catch { report(error) }
    }

    func openAutomationSettings() {
        guard let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Automation") else {
            report(NativeError.message(L10n.text("Не удалось открыть настройки Automation."))); return
        }
        NSWorkspace.shared.open(url)
    }

    func clearError() {
        error = nil
        computerUsePermissionIssue = false
    }

    func discardAgentGrants(for id: UUID? = nil, forgetSelection: Bool = true) {
        if let id { executions[id]?.preview.clear() }
        else { for state in executions.values { state.preview.clear() } }
        let ids = id.map { [$0] } ?? Array(Set(agentGrants.keys).union(rememberedAgentAccess.map(\.conversationID)).union(executions.keys))
        for id in ids {
            pauseNextTasks(id)
            if let state = executions[id], state.projectGrant != nil {
                state.projectGrant = nil
                Task { _ = try? await state.client.request("agent_access", ["conversation_id": .string(id.uuidString), "mode": .string("chat")]) }
            }
        }
        if forgetSelection {
            rememberedAgentAccess.removeAll { id == nil || $0.conversationID == id }
            if !initializing { do { try savePreferences() } catch { report(error) } }
        }
        pendingAgentAccess = nil
        for id in ids { restoringAgentAccess.removeValue(forKey: id)?.cancel() }
        for id in ids where agentGrants.removeValue(forKey: id) != nil {
            guard let state = executions[id] else { continue }
            Task {
                _ = try? await state.client.request("agent_access", ["conversation_id": .string(id.uuidString), "mode": .string("chat")])
            }
        }
    }

    func start() async {
        guard !started else { return }; started = true
        appUpdate.start()
        replyNotifications.start(app: self)
        do {
            try PrivateStateAccess.requireAvailable(client.configuration.stateDirectory)
            try PrivateStateAccess.requireAvailable(client.configuration.projectRoot.appendingPathComponent("proto_mind/data"))
        } catch {
            showPrivateBackup = true
            await privateBackup.refresh(app: self)
            report(error)
            return
        }
        showFirstLaunch = FirstLaunch.shouldPresent(serviceClient.configuration)
        Task { [weak self] in if let self { await self.automations.start(self) } }
        do {
            bootstrap = try await serviceClient.request("bootstrap"); status = "Готов"
            await refreshWorkSessions()
            if selected?.provider == "codex" {
                await refreshCodexThreadStatus()
                if cloudConsent { await refreshAccount() }
            }
        }
        catch { report(error) }
    }

    func refresh() async {
        do { bootstrap = try await serviceClient.request("bootstrap") }
        catch { report(error) }
        await refreshWorkSessions()
    }

    func showMessage(_ message: ChatMessage, in source: WorkspacePresentations? = nil) {
        presentations.prepare("inspector", in: source ?? presentations.currentDestination)
        inspectedMessageID = message.id; showInspector = true
    }

    func checkOllama() async {
        guard !busy else { return }
        do { ollamaStatus = try await client.request("ollama_status") }
        catch { report(error) }
    }

    func chooseWorkspace(in source: WorkspacePresentations? = nil) {
        guard !busy else { return }
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true; panel.canChooseFiles = false; panel.allowsMultipleSelection = false
        panel.prompt = L10n.pick("Подключить только для чтения", "Open for reading")
        panel.directoryURL = selected?.workspacePath.map { URL(fileURLWithPath: $0) } ?? client.configuration.projectRoot
        let conversationID = selectedID
        presentFilePicker(panel, in: source) { [weak self] response in
            guard response == .OK, let url = panel.url, let self, self.selectedID == conversationID else { return }
            Task { await self.bindWorkspace(url.path) }
        }
    }

    func bindWorkspace(_ path: String) async {
        guard !busy, !loadingWorkspace, let original = selected, !original.archived else { return }
        if original.id == homeChatID {
            newConversation()
            if selectedID != original.id { await bindWorkspace(path) }
            return
        }
        let id = original.id
        loadingWorkspace = true; workspaceError = nil
        defer { loadingWorkspace = false }
        do {
            let value = try await client.request("workspace_status", ["workspace_root": .string(path)])
            guard !operationBusy, !isRunning(id), let index = conversations.firstIndex(where: { $0.id == id && $0.workspacePath == original.workspacePath && !$0.archived }) else { return }
            invalidateSessionSpinePilot()
            setConversationWorkspace(value["root"].text, at: index)
            projectNoteSelections[id] = nil; projectMemory = nil; memorySuggestion = nil; invalidateContextPreview()
            preparedSkillTasks[id] = nil; skillTask = nil
            closeLearningReview()
            memoryWorkshop = nil
            discardAgentGrants(for: id)
            conversations[index].pendingFiles = []
            persist()
            if selectedID == id {
                resetWorkspaceView(); workspaceStatus = value; section = .chat; workspacePanel.showFiles()
                codexThreadStatus = .null
            }
        } catch { workspaceError = error.localizedDescription }
        loadingWorkspace = false
        if selectedID == id && workspaceError == nil {
            await refreshCodexThreadStatus()
        }
    }

    func attachPreview() {
        guard let chat = selected, let root = chat.workspacePath, !filePreview.isNull else { return }
        attachWorkspaceText(WorkspaceTextPreview(conversationID: chat.id, root: root, value: filePreview))
        workspaceError = workspacePanel.error
    }

    func removePendingFile(_ path: String) {
        guard canEditMessageAttachments, let index = conversations.firstIndex(where: { $0.id == selectedID }) else { return }
        conversations[index].pendingFiles.removeAll { $0["path"].text == path }
        persist()
    }

    var imageDestinationNotice: String { imageDestinationNotice(for: selectedID) }
    func imageDestinationNotice(for id: UUID?) -> String { imageDestination(for: id).notice }
    /// Where attached images go on Send; `ready` is false when they would not reach the model as things stand.
    func imageDestination(for id: UUID?) -> (notice: String, ready: Bool) {
        let selected = conversations.first { $0.id == id }
        switch selected?.provider {
        case "claude":
            guard cloudConsent else {
                return (L10n.text("Сейчас всё остаётся на Mac. Для отправки изображений в Claude разрешите облачную обработку; выбор файла сам по себе её не включает."), false)
            }
            // Every current Claude model accepts images; the bridge runs no vision preflight for Claude.
            return (L10n.text("После «Отправить» выбранные изображения уйдут в Claude вместе с сообщением и останутся в контексте этой сессии. До этого просмотр локальный."), true)
        case "codex":
            guard cloudConsent else {
                return (L10n.text("Сейчас всё остаётся на Mac. Для отправки изображений в OpenAI разрешите облачную обработку; выбор файла сам по себе её не включает."), false)
            }
            let selectedModel = codexAccount(for: id).models.first { selected?.model.isEmpty == false ? $0["id"].text == selected?.model : $0["default"].flag }
            guard selectedModel?["input_modalities"].items.contains(.string("image")) == true else {
                return (L10n.text("Каталог пока не подтверждает изображения для выбранной модели. Обновите модели или выберите совместимую; Send повторно проверит поддержку."), false)
            }
            return (L10n.text("После «Отправить» выбранные изображения уйдут в OpenAI вместе с сообщением. До этого просмотр локальный. В следующих запросах они не пересылаются автоматически."), true)
        case "api":
            guard cloudConsent, let chat = selected,
                  let connection = apiConnections.items.first(where: { $0.id == chat.apiConnectionID }) else {
                return (L10n.pick("Выберите подключение API и разрешите облачную обработку для отправки изображений.",
                                  "Select an API connection and allow cloud processing to send images."), false)
            }
            let host = URL(string: connection.endpoint)?.host ?? connection.name
            return (L10n.pick("При отправке снимки получит \(host). Модель должна поддерживать изображения. Просмотр локальный.",
                              "Sending shares these images with \(host). The model needs vision support. Previews stay local."), true)
        default:
            return (L10n.pick("Для изображений выберите Codex, Claude или API с поддержкой изображений.",
                              "For images choose Codex, Claude or a vision-capable API model."), false)
        }
    }

    func chooseImage(conversationID requestedID: UUID? = nil, in source: WorkspacePresentations? = nil) {
        guard let conversationID = requestedID ?? selectedID,
              canReceiveAttachments(for: conversationID) else { return }
        let destination = source ?? presentations.currentDestination
        let panel = NSOpenPanel()
        panel.canChooseDirectories = false; panel.canChooseFiles = true; panel.allowsMultipleSelection = false
        panel.allowedContentTypes = [.png, .jpeg]; panel.resolvesAliases = false
        panel.prompt = L10n.text("Прикрепить")
        panel.message = L10n.text("PNG или JPEG до 4 МиБ. Изображение прикрепится к сообщению и уйдёт в модель только вместе с ним.")
        let completion: (NSApplication.ModalResponse) -> Void = { [weak self] response in
            guard response == .OK, let url = panel.url, let self, (requestedID != nil || self.selectedID == conversationID) else { return }
            Task { await self.attachImageFile(url.path, conversationID: requestedID, in: destination) }
        }
        presentFilePicker(panel, in: destination, completion: completion)
    }

    /// `sent`: a picture of a sent message, which falls back to its library copy; a draft's picture never does.
    func previewImage(_ path: String, expectedSHA: String? = nil, canAttach: Bool = true, inWorkspacePanel: Bool = false, targetPanel: WorkspacePanelModel? = nil, conversationID requestedID: UUID? = nil, in source: WorkspacePresentations? = nil, sent: Bool = false) async {
        let panel = targetPanel ?? workspacePanel
        guard let conversationID = requestedID ?? selectedID, canEditAttachments(for: conversationID), !loadingImagePreview, !checkingAttachments(conversationID), !loadingPDFPreview,
              pdfPreview == nil, attachmentDropPreview == nil else { return }
        let destination = source ?? targetPanel?.presentations ?? presentations.currentDestination
        loadingImagePreview = true
        defer { loadingImagePreview = false }
        do {
            var params: [String: JSONValue] = ["path": .string(path)]
            if let expectedSHA { params["expected_sha256"] = .string(expectedSHA) }
            let result = try await execution(for: conversationID).client.request("image_preview", params)
            guard (requestedID != nil || selectedID == conversationID), canEditAttachments(for: conversationID) else { return }
            let preview = try NativeImagePreview(result, conversationID: conversationID, canAttach: canAttach, requiresSelectedConversation: requestedID == nil)
            guard preview.source.path == path, expectedSHA == nil || preview.source.sha256 == expectedSHA else {
                throw NativeError.message(L10n.text("Предпросмотр относится к другому изображению. Ничего не прикреплено."))
            }
            if imageThumbnails.count >= 12 { imageThumbnails.removeAll() }
            imageThumbnails[preview.source.sha256] = preview.thumbnail
            if inWorkspacePanel { panel.open(.image(preview)) }
            else { presentations.prepare(preview.id, in: destination); imagePreview = preview }
        } catch {
            // A sent picture whose original was moved, changed or deleted opens from the library copy.
            if sent, let expectedSHA, let preview = attachmentLibrary.imagePreview(expectedSHA, conversationID: conversationID) {
                if inWorkspacePanel { panel.open(.image(preview)) }
                else { presentations.prepare(preview.id, in: destination); imagePreview = preview }
            } else { reportAttachmentError(error, in: destination) }
        }
    }

    /// Attaches a chosen image without a confirmation sheet, which the operator found redundant:
    /// the composer shows the attachment and nothing is sent before Send.
    func attachImageFile(_ path: String, conversationID requestedID: UUID? = nil, in source: WorkspacePresentations? = nil) async {
        guard let conversationID = requestedID ?? selectedID, canEditAttachments(for: conversationID), !loadingImagePreview, !checkingAttachments(conversationID),
              !loadingPDFPreview, pdfPreview == nil, attachmentDropPreview == nil else { return }
        let destination = source ?? presentations.currentDestination
        loadingImagePreview = true
        defer { loadingImagePreview = false }
        do {
            let result = try await execution(for: conversationID).client.request("image_preview", ["path": .string(path)])
            guard (requestedID != nil || selectedID == conversationID), canEditAttachments(for: conversationID) else { return }
            let preview = try NativeImagePreview(result, conversationID: conversationID, canAttach: true, requiresSelectedConversation: requestedID == nil)
            guard preview.source.path == path else { throw NativeError.message(L10n.text("Предпросмотр относится к другому изображению. Ничего не прикреплено.")) }
            if imageThumbnails.count >= 12 { imageThumbnails.removeAll() }
            imageThumbnails[preview.source.sha256] = preview.thumbnail
            try attachImage(preview)
        } catch { reportAttachmentError(error, in: destination) }
    }

    func canAttachImage(_ preview: NativeImagePreview) -> Bool {
        preview.canAttach && (!preview.requiresSelectedConversation || selectedID == preview.conversationID)
            && canEditAttachments(for: preview.conversationID)
            && (preview.workspace == nil || conversations.contains { $0.id == preview.conversationID && $0.workspacePath == preview.workspace })
    }

    func attachImage(_ preview: NativeImagePreview) throws {
        guard canAttachImage(preview), let index = conversations.firstIndex(where: { $0.id == preview.conversationID }) else {
            throw NativeError.message(L10n.text("Диалог изменился или занят. Изображение не прикреплено."))
        }
        var next = conversations[index].pendingImages.filter { $0["path"].text != preview.source.path }
        next.append(preview.source.value)
        try updatePendingImages(next, index: index)
        if selectedID == preview.conversationID { section = .chat }
    }

    func removePendingImage(_ path: String) {
        guard canEditMessageAttachments, let index = conversations.firstIndex(where: { $0.id == selectedID }) else { return }
        do { try updatePendingImages(conversations[index].pendingImages.filter { $0["path"].text != path }, index: index) }
        catch { report(error) }
    }

    private func updatePendingImages(_ next: [JSONValue], index: Int) throws {
        try NativeImageAttachment.validate(next)
        let previous = conversations[index].pendingImages
        conversations[index].pendingImages = next
        do {
            try saveHistory()
        } catch {
            conversations[index].pendingImages = previous
            throw error
        }
    }

    var canReceiveAttachments: Bool {
        selected != nil && selected?.archived != true && canEditMessageAttachments
            && !checkingAttachments(selectedID) && !loadingImagePreview && !loadingPDFPreview
            && imagePreview == nil && pdfPreview == nil && attachmentDropPreview == nil
            && pendingAction == nil && pendingAgentAccess == nil
    }

    func receiveAttachmentDrop(_ providers: [NSItemProvider], conversationID: UUID? = nil, in source: WorkspacePresentations? = nil) -> Bool {
        guard let id = conversationID ?? selectedID, canReceiveAttachments(for: id),
              let conversation = conversations.first(where: { $0.id == id }) else { return false }
        let destination = source ?? presentations.currentDestination
        guard (1...NativeAttachmentDrop.maximumItems).contains(providers.count),
              providers.allSatisfy({ $0.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) }) else {
            reportAttachmentError(NativeError.message(L10n.text("Перетащите до 6 локальных файлов. Черновик не изменён.")), in: destination); return false
        }
        checkingAttachmentID = conversation.id
        Task {
            await finishAttachmentDrop(conversation, in: destination, requiresSelection: conversationID == nil) {
                var urls: [URL] = []
                for provider in providers { urls.append(try await NativeAttachmentDrop.loadURL(provider)) }
                return urls
            }
        }
        return true
    }

    func receiveAttachmentDrop(_ urls: [URL], conversationID: UUID? = nil, in source: WorkspacePresentations? = nil) -> Bool {
        guard let id = conversationID ?? selectedID, canReceiveAttachments(for: id), let conversation = conversations.first(where: { $0.id == id }) else { return false }
        let destination = source ?? presentations.currentDestination
        checkingAttachmentID = conversation.id
        Task { await finishAttachmentDrop(conversation, in: destination, requiresSelection: conversationID == nil) { urls } }
        return true
    }

    func previewDroppedAttachments(_ urls: [URL]) async {
        guard canReceiveAttachments, let conversation = selected else { return }
        checkingAttachmentID = conversation.id
        await finishAttachmentDrop(conversation, attach: false) { urls }
    }

    /// Dropped or chosen images and text files attach at once (the operator found the confirmation
    /// redundant; nothing is sent before Send). PDFs keep their page picker. `attach: false` only
    /// builds the read-only preview.
    private func finishAttachmentDrop(_ conversation: Conversation, in source: WorkspacePresentations? = nil, requiresSelection: Bool = true,
                                      attach: Bool = true, load: () async throws -> [URL]) async {
        let destination = source ?? presentations.currentDestination
        let client = execution(for: conversation.id).client
        defer { checkingAttachmentID = nil; targetDrop(conversation.id, active: false) }
        do {
            let urls = try NativeAttachmentDrop.selection(await load())
            if attach && urls.allSatisfy(ChatVideo.accepts) {
                guard !isRunning(conversation.id), !conversation.archived else { throw NativeError.message(ChatVideo.normalOnly) }
                importChatVideos(urls, for: conversation, in: destination)
                return
            }
            if urls.contains(where: { ShowMeClip.isMedia($0) && !ChatVideo.accepts($0) }) {
                guard urls.count == 1 else { throw NativeError.message(L10n.pick("Перетащите аудиозапись отдельно для Show Me.", "Drop audio separately for Show Me.")) }
                guard !requiresSelection || selectedID == conversation.id else { return }
                showMe.open(conversation.id, file: urls[0])
                return
            }
            if urls.contains(where: NativeAttachmentDrop.isPDF) {
                guard urls.count == 1 else { throw NativeError.message(L10n.text("Перетащите один PDF отдельно, чтобы выбрать страницы. Остальные файлы добавьте следующим действием; черновик не изменён.")) }
                let preview = try await readPDFPreview(urls[0].path, pages: [1], conversation: conversation, canAttach: true, requiresSelectedConversation: requiresSelection)
                guard !requiresSelection || selectedID == conversation.id else { return }
                presentations.prepare(preview.id, in: destination); pdfPreview = preview
                return
            }
            guard urls.filter(NativeAttachmentDrop.isImage).count <= 3,
                  urls.filter({ !NativeAttachmentDrop.isImage($0) && !ChatVideo.accepts($0) }).count <= 3 else {
                throw NativeError.message(L10n.text("Допускается до 3 изображений и 3 текстовых файлов. Черновик не изменён."))
            }
            var images: [NativeImagePreview] = [], files: [NativeDroppedFile] = [], videos: [ChatVideo] = []
            for url in urls {
                guard (!requiresSelection || selectedID == conversation.id), conversations.first(where: { $0.id == conversation.id })?.workspacePath == conversation.workspacePath, canEditAttachments(for: conversation.id) else { return }
                if ChatVideo.accepts(url) {
                    guard !isRunning(conversation.id) else {
                        throw NativeError.message(L10n.pick("Дождитесь завершения задачи, чтобы прикрепить видео.",
                                                           "Wait for the current task to finish before adding video."))
                    }
                    videos.append(try await ChatVideo.read(url))
                    try ChatVideo.validate(videos)
                } else if NativeAttachmentDrop.isImage(url) {
                    let value = try await client.request("image_preview", ["path": .string(url.path)])
                    let preview = try NativeImagePreview(value, conversationID: conversation.id, canAttach: true)
                    guard preview.source.path == url.path else { throw NativeError.message(L10n.text("Предпросмотр относится к другому изображению.")) }
                    images.append(preview)
                } else {
                    let path = try NativeAttachmentDrop.relativePath(url, workspace: conversation.workspacePath)
                    let value = try await client.request("workspace_read", ["workspace_root": .string(conversation.workspacePath ?? ""), "path": .string(path)])
                    files.append(try NativeDroppedFile(value, path: path))
                }
            }
            guard (!requiresSelection || selectedID == conversation.id), let current = conversations.first(where: { $0.id == conversation.id }), canEditAttachments(for: conversation.id) else { return }
            guard videos.isEmpty || (!isRunning(conversation.id) && ShowMeOrigin(current) == ShowMeOrigin(conversation)) else {
                throw NativeError.message(L10n.pick("Чат изменился. Добавьте видео заново.", "Chat changed. Reattach the videos."))
            }
            let preview = NativeAttachmentDropPreview(conversationID: conversation.id, workspace: conversation.workspacePath,
                                                      images: images, files: files, requiresSelectedConversation: requiresSelection, videos: videos)
            _ = try preview.merged(with: current)
            if attach {
                checkingAttachmentID = nil
                try attachDrop(preview)
            } else {
                presentations.prepare(preview.id, in: destination); attachmentDropPreview = preview
            }
        } catch {
            if !requiresSelection || selectedID == conversation.id { reportAttachmentError(error, in: destination) }
        }
    }

    func attachDrop(_ preview: NativeAttachmentDropPreview) throws {
        guard (!preview.requiresSelectedConversation || selectedID == preview.conversationID), canEditAttachments(for: preview.conversationID), checkingAttachmentID != preview.conversationID,
              let index = conversations.firstIndex(where: { $0.id == preview.conversationID }) else {
            throw NativeError.message(L10n.text("Диалог изменился или занят. Файлы не прикреплены."))
        }
        let previous = conversations[index]
        guard preview.videos.isEmpty || !isRunning(preview.conversationID) else { throw ChatVideo.changed }
        let next = try preview.merged(with: previous)
        conversations[index].pendingVideos = next.videos
        conversations[index].pendingImages = next.images
        conversations[index].pendingFiles = next.files
        do {
            try saveHistory()
        } catch {
            conversations[index] = previous
            throw error
        }
        if imageThumbnails.count + preview.images.count > 12 { imageThumbnails.removeAll() }
        for image in preview.images { imageThumbnails[image.source.sha256] = image.thumbnail }
        if selectedID == preview.conversationID { section = .chat }
    }

    var pdfDestinationNotice: String { pdfDestinationNotice(for: selectedID) }
    func pdfDestinationNotice(for id: UUID?) -> String {
        guard let selected = conversations.first(where: { $0.id == id && !$0.archived }) else {
            return L10n.pick("Чат недоступен. PDF остаётся на Mac.", "This chat is unavailable. The PDF stays on your Mac.")
        }
        let destination: String
        switch selected.provider {
        case "codex": destination = "OpenAI · Codex"
        case "acp": destination = "ACP · " + (externalAgents.find(selected.acpConnectionID)?.name ?? "CLI")
        case "claude": destination = "Anthropic · Claude"
        case "api":
            guard let connection = apiConnections.items.first(where: { $0.id == selected.apiConnectionID }) else {
                return L10n.pick("Для отправки текста выберите подключение API. Пока PDF остаётся на Mac.",
                                 "Choose an API connection to send the text. For now the PDF stays on your Mac.")
            }
            destination = "API · \(connection.name)"
        case "ollama": destination = L10n.pick("Ollama на этом Mac", "Ollama on this Mac")
        case "mock": return L10n.pick("Mock не анализирует PDF. Файл и текст останутся на Mac.",
                                       "Mock does not analyze PDFs. The file and its text stay on your Mac.")
        default: return L10n.pick("Проверьте выбор модели. PDF остаётся на Mac.", "Check your model selection. The PDF stays on your Mac.")
        }
        if selected.provider != "ollama" && !cloudConsent {
            return L10n.pick("Просмотр на Mac. Для отправки текста в \(destination) разрешите облачную обработку в настройках.",
                             "Previewed on this Mac. To send text to \(destination), allow cloud processing in Settings.")
        }
        return L10n.pick("При отправке \(destination) получит только текст выбранных страниц. Копия PDF может сохраниться в библиотеке ПМ на Mac.",
                         "On send, \(destination) receives only the selected pages’ text. PM may keep a copy of the PDF in the library on this Mac.")
    }

    func choosePDF(conversationID requestedID: UUID? = nil, in source: WorkspacePresentations? = nil) {
        guard let conversationID = requestedID ?? selectedID,
              canReceiveAttachments(for: conversationID) else { return }
        let destination = source ?? presentations.currentDestination
        let panel = NSOpenPanel()
        panel.canChooseDirectories = false; panel.canChooseFiles = true; panel.allowsMultipleSelection = false
        panel.allowedContentTypes = [.pdf]; panel.resolvesAliases = false
        panel.prompt = L10n.text("Выбрать страницы")
        panel.message = L10n.text("PDF с текстовым слоем до 8 МиБ. Локальный просмотр, без отправки.")
        let completion: (NSApplication.ModalResponse) -> Void = { [weak self] response in
            guard response == .OK, let url = panel.url, let self, (requestedID != nil || self.selectedID == conversationID) else { return }
            Task { await self.previewPDF(url.path, conversationID: requestedID, in: destination) }
        }
        presentFilePicker(panel, in: destination, completion: completion)
    }

    func readPDFPreview(_ path: String, pages: [Int], conversation: Conversation,
                                canAttach: Bool, expectedSHA: String? = nil, requiresSelectedConversation: Bool = true) async throws -> NativePDFPreview {
        let path = try NativeAttachmentDrop.localURL(URL(fileURLWithPath: path)).path
        var params: [String: JSONValue] = ["path": .string(path), "pages": .array(pages.map { .number(Double($0)) })]
        if let expectedSHA { params["expected_sha256"] = .string(expectedSHA) }
        let result = try await execution(for: conversation.id).client.request("pdf_preview", params)
        guard (!requiresSelectedConversation || selectedID == conversation.id), canEditAttachments(for: conversation.id),
              conversations.first(where: { $0.id == conversation.id })?.workspacePath == conversation.workspacePath else {
            throw NativeError.message(L10n.text("Диалог изменился или занят. PDF не прикреплён и не отправлен."))
        }
        let preview = try NativePDFPreview(result, conversationID: conversation.id, workspace: conversation.workspacePath, canAttach: canAttach, requiresSelectedConversation: requiresSelectedConversation)
        guard preview.source.path == path, preview.source.pages == pages,
              expectedSHA == nil || preview.source.sha256 == expectedSHA else {
            throw NativeError.message(L10n.text("Предпросмотр не соответствует выбранному PDF или страницам."))
        }
        return preview
    }

    func previewPDF(_ path: String, expected: JSONValue? = nil, canAttach: Bool = true, inWorkspacePanel: Bool = false, targetPanel: WorkspacePanelModel? = nil, conversationID requestedID: UUID? = nil, in source: WorkspacePresentations? = nil, sent: Bool = false) async {
        let panel = targetPanel ?? workspacePanel
        guard let id = requestedID ?? selectedID, canReceiveAttachments(for: id),
              let conversation = conversations.first(where: { $0.id == id }) else { return }
        let destination = source ?? targetPanel?.presentations ?? presentations.currentDestination
        loadingPDFPreview = true
        defer { loadingPDFPreview = false }
        do {
            let source = try expected.map(NativePDFAttachment.init)
            let preview = try await readPDFPreview(path, pages: source?.pages ?? [1], conversation: conversation,
                                                   canAttach: canAttach, expectedSHA: source?.sha256, requiresSelectedConversation: requestedID == nil)
            guard expected == nil || preview.source.value == expected else {
                throw NativeError.message(L10n.text("Текст выбранных страниц изменился. Уберите PDF и выберите его заново."))
            }
            guard requestedID != nil || selectedID == conversation.id else { return }
            if inWorkspacePanel { panel.open(.pdf(preview)) }
            else { presentations.prepare(preview.id, in: destination); pdfPreview = preview }
        } catch {
            // A sent PDF whose original is gone opens from the library copy in Quick Look.
            if sent, let sha = expected?["sha256"].text, let copy = attachmentLibrary.verifiedCopy(sha, kind: .pdf) {
                panel.open(.document(WorkspaceDocumentPreview(conversationID: conversation.id, url: copy, sha256: sha)))
            } else { reportAttachmentError(error, in: destination) }
        }
    }

    func reloadPDFPreview(_ preview: NativePDFPreview, pages: [Int]) async throws -> NativePDFPreview {
        guard (!preview.requiresSelectedConversation || selectedID == preview.conversationID), canEditAttachments(for: preview.conversationID), !loadingPDFPreview, preview.canAttach,
              let conversation = conversations.first(where: { $0.id == preview.conversationID }),
              conversation.id == preview.conversationID, conversation.workspacePath == preview.workspace,
              pdfPreview?.source.path == preview.source.path else {
            throw NativeError.message(L10n.text("Выбор PDF изменился или занят. Ничего не отправлено."))
        }
        loadingPDFPreview = true
        defer { loadingPDFPreview = false }
        return try await readPDFPreview(preview.source.path, pages: pages, conversation: conversation,
                                         canAttach: true, expectedSHA: preview.source.sha256, requiresSelectedConversation: preview.requiresSelectedConversation)
    }

    func attachPDF(_ preview: NativePDFPreview) throws {
        guard preview.canAttach, preview.hasText, (!preview.requiresSelectedConversation || selectedID == preview.conversationID), canEditAttachments(for: preview.conversationID), !loadingPDFPreview,
              !checkingAttachments(preview.conversationID), conversations.first(where: { $0.id == preview.conversationID })?.workspacePath == preview.workspace,
              let index = conversations.firstIndex(where: { $0.id == preview.conversationID }) else {
            throw NativeError.message(L10n.text("PDF не готов, диалог изменился или занят. Ничего не прикреплено."))
        }
        let next = conversations[index].pendingPDFs.filter { $0["path"].text != preview.source.path } + [preview.source.value]
        try updatePendingPDFs(next, index: index)
        if selectedID == preview.conversationID { section = .chat }
    }

    func removePendingPDF() {
        guard canEditMessageAttachments, let index = conversations.firstIndex(where: { $0.id == selectedID }) else { return }
        do { try updatePendingPDFs([], index: index) } catch { report(error) }
    }

    private func updatePendingPDFs(_ next: [JSONValue], index: Int) throws {
        try NativePDFAttachment.validate(next)
        let previous = conversations[index].pendingPDFs
        conversations[index].pendingPDFs = next
        do {
            try saveHistory()
        } catch { conversations[index].pendingPDFs = previous; throw error }
    }

    func resetWorkspaceView() { workspaceStatus = .null; filePreview = .null; workspaceError = nil }

    func showLibrary(_ collection: LibraryCollection) async {
        guard !operationBusy else { return }
        section = collection.section
        libraryQuery = ""; libraryFilter = .current
        libraryPage = nil
        await loadLibraryPage()
    }

    func loadLibraryPage(offset: Int = 0) async {
        guard !operationBusy, let collection = section.libraryCollection else { return }
        let request = UUID()
        libraryRequest = request; libraryDetailRequest = UUID()
        loadingLibrary = true; loadingLibraryDetail = false
        libraryError = nil; libraryDetailError = nil; libraryDetail = nil; selectedLibraryID = nil
        let query = libraryQuery, filter = libraryFilter
        defer { if libraryRequest == request { loadingLibrary = false } }
        do {
            let params: [String: JSONValue] = ["collection": .string(collection.rawValue),
                "query": .string(query), "filter": .string(filter.rawValue), "offset": .number(Double(offset))]
            let value = try await localKnowledgeResult(capability: "search", method: "capability_search",
                                                       legacyMethod: "library_list", params: params)
            let page = try LibraryPage.decode(value, for: collection)
            guard libraryRequest == request, section.libraryCollection == collection else { return }
            libraryPage = page
        } catch {
            guard libraryRequest == request, section.libraryCollection == collection else { return }
            libraryPage = nil; libraryError = error.localizedDescription
        }
    }

    func inspectLibrary(_ item: LibraryItem) async {
        guard !operationBusy, let collection = section.libraryCollection,
              libraryPage?.collection == collection, libraryPage?.items.contains(item) == true else { return }
        let request = UUID()
        libraryDetailRequest = request
        selectedLibraryID = item.id; libraryDetail = nil; libraryDetailError = nil; loadingLibraryDetail = true
        defer { if libraryDetailRequest == request { loadingLibraryDetail = false } }
        do {
            let params: [String: JSONValue] = ["collection": .string(collection.rawValue),
                "record_key": .string(item.id), "expected_sha256": .string(item.storeSha256)]
            let value = try await localKnowledgeResult(capability: "fetch", method: "capability_fetch",
                                                       legacyMethod: "library_inspect", params: params)
            let detail = try LibraryDetail.decode(value, for: collection, recordKey: item.id)
            guard libraryDetailRequest == request, selectedLibraryID == item.id,
                  section.libraryCollection == collection else { return }
            libraryDetail = detail
        } catch {
            guard libraryDetailRequest == request, section.libraryCollection == collection else { return }
            libraryDetailError = error.localizedDescription
        }
    }

    func openMemoryEvidence(recordID: String) async {
        guard !busy, !recordID.isEmpty, recordID.count <= 200 else { return }
        showInspector = false
        section = .memory
        libraryQuery = recordID
        libraryFilter = .all
        await loadLibraryPage()
        guard let page = libraryPage, page.collection == .memory else { return }
        let exact = page.items.filter { $0.recordId == recordID }
        guard exact.count == 1 else {
            libraryError = exact.isEmpty
                ? L10n.format("Запись \(recordID) больше не найдена в локальной памяти.")
                : L10n.format("ID \(recordID) неоднозначен между слоями памяти; выберите запись вручную.")
            return
        }
        await inspectLibrary(exact[0])
    }

    func openMemoryWorkshop() {
        guard !busy, selectedID != nil else { return }
        closeLearningReview()
        memoryWorkshop = nil
        memoryWorkshopError = nil
        showMemoryWorkshop = true
    }

    func refreshMemoryWorkshop() async {
        guard !busy, let conversation = selected else { return }
        let request = UUID()
        memoryWorkshopRequest = request
        loadingMemoryWorkshop = true
        memoryWorkshopError = nil
        defer { if memoryWorkshopRequest == request { loadingMemoryWorkshop = false } }
        do {
            var params: [String: JSONValue] = [
                "conversation_id": .string(conversation.id.uuidString),
            ]
            if let workspace = conversation.workspacePath {
                params["workspace_root"] = .string(workspace)
            }
            let value = try await client.request("memory_workshop", params)
            let report = try NativeMemoryWorkshop.decode(value, conversationId: conversation.id.uuidString)
            guard memoryWorkshopRequest == request, selectedID == conversation.id,
                  selected?.workspacePath == conversation.workspacePath else { return }
            memoryWorkshop = report
        } catch {
            guard memoryWorkshopRequest == request, selectedID == conversation.id else { return }
            memoryWorkshop = nil
            memoryWorkshopError = error.localizedDescription
        }
    }

    func prepareMemoryWorkshopCommand(_ command: String) {
        guard !command.isEmpty, !busy else { return }
        setComposer(command)
        showMemoryWorkshop = false
        section = .chat
    }

    var learningSelection: NativeLearningSelection? {
        guard let conversation = selected, !conversation.archived, let candidateID = learningCandidateID else { return nil }
        return NativeLearningSelection(conversationID: conversation.id, candidateID: candidateID,
            workspace: conversation.workspacePath, memoryIDs: learningReferenceIDs.sorted(),
            query: learningReferenceQuery, reason: learningReason)
    }

    func closeLearningReview() {
        guard !committingLearningReview else { return }
        learningReviewRequest = UUID()
        learningCandidateID = nil; learningReview = nil; learningResult = nil
        learningReviewError = nil; loadingLearningReview = false
        learningReferenceIDs = []; learningReferenceQuery = ""; learningReason = ""
        invalidateLearningConfirmation()
    }

    func invalidateLearningConfirmation() {
        learningPreview = nil
        pendingLearningSelection = nil
    }

    func openLearningReview(candidateID: String) async {
        guard !busy, !client.turnOutstanding, selected?.archived == false else { return }
        closeLearningReview()
        learningCandidateID = candidateID
        await refreshLearningReview()
    }

    func setLearningReference(_ id: String, selected: Bool) {
        guard !busy, !loadingLearningReview, learningReview?.proposal == nil,
              learningReview?.references.contains(where: { $0.recordId == id && $0.selectable }) == true else { return }
        var ids = Set(learningReferenceIDs)
        if selected { guard ids.count < 20 else { return }; ids.insert(id) }
        else { ids.remove(id) }
        learningReferenceIDs = ids.sorted()
        invalidateLearningConfirmation()
    }

    func refreshLearningReview(clearError: Bool = true) async {
        guard !busy, !client.turnOutstanding, let selection = learningSelection else { return }
        let request = UUID()
        learningReviewRequest = request
        loadingLearningReview = true
        invalidateLearningConfirmation()
        if clearError { learningReviewError = nil }
        defer { if learningReviewRequest == request { loadingLearningReview = false } }
        do {
            let value = try await client.request("memory_learning_review", selection.parameters)
            let review = try NativeLearningReview.decode(value, selection: selection)
            guard learningReviewRequest == request, learningSelection == selection else { return }
            learningReview = review
            if review.proposal != nil { learningReferenceIDs = review.requestedMemoryIds.sorted() }
        } catch {
            guard learningReviewRequest == request, learningSelection == selection else { return }
            learningReview = nil
            learningReviewError = error.localizedDescription
        }
    }

    func previewLearningOperation(_ operation: NativeLearningOperation) async {
        guard !busy, !client.turnOutstanding, !loadingLearningReview, let selection = learningSelection else { return }
        let request = UUID()
        learningReviewRequest = request
        loadingLearningReview = true
        learningReviewError = nil
        invalidateLearningConfirmation()
        defer { if learningReviewRequest == request { loadingLearningReview = false } }
        do {
            var params = selection.parameters
            params["operation"] = .string(operation.rawValue)
            let value = try await client.request("memory_learning_preview", params)
            let preview = try NativeLearningPreview.decode(value, selection: selection, operation: operation)
            guard learningReviewRequest == request, learningSelection == selection else { return }
            learningPreview = preview
            pendingLearningSelection = selection
        } catch {
            guard learningReviewRequest == request, learningSelection == selection else { return }
            learningReviewError = error.localizedDescription
        }
    }

    func confirmLearningOperation(token: String, acknowledgeGlobal: Bool) async {
        guard !globalBusy, !client.turnOutstanding, !loadingLearningReview,
              let selection = pendingLearningSelection, learningSelection == selection,
              let preview = learningPreview, preview.accepts(token: token, acknowledgeGlobal: acknowledgeGlobal) else { return }
        busy = true; committingLearningReview = true
        learningReviewError = nil
        invalidateLearningConfirmation()
        do {
            var params = selection.parameters
            params["operation"] = .string(preview.operation.rawValue)
            params["preview_fingerprint"] = .string(preview.previewFingerprint)
            params["confirmation_token"] = .string(token)
            params["acknowledge_global_memory"] = .bool(acknowledgeGlobal)
            let value = try await client.request("memory_learning_confirm", params)
            let result = try NativeLearningResult.decode(value, selection: selection, operation: preview.operation)
            if learningSelection == selection {
                learningResult = result
                status = result.memoryMutationPerformed ? "Один урок сохранён и проверен" : "Решение сохранено только до закрытия ядра"
            }
        } catch {
            if learningSelection == selection {
                learningReviewError = L10n.format("\(error.localizedDescription) Автоповтора нет. Проверьте текущую карточку и receipt перед новым действием.")
            }
        }
        busy = false; committingLearningReview = false
        // After an uncertain result, inspect only. Never retry a confirmation.
        if learningSelection == selection { await refreshLearningReview(clearError: false) }
    }

    private func localKnowledgeResult(capability: String, method: String, legacyMethod: String,
                                      params: [String: JSONValue]) async throws -> JSONValue {
        // Read-only library views can coexist with a running dialogue, including Home.
        let reader = serviceClient
        do {
            let envelope = try await reader.request(method, params)
            return try LocalKnowledgeEnvelope.structured(envelope, capability: capability)
        } catch {
            // A newer app bundle can still open against an older bridge during
            // a rolling local rebuild. Only method absence gets the old direct
            // read path; malformed envelopes and store errors remain visible.
            guard error.localizedDescription.contains("Unknown native bridge method") else { throw error }
            return try await reader.request(legacyMethod, params)
        }
    }

    func copy(_ text: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
    }

    func append(_ message: ChatMessage, to id: UUID) {
        guard let index = conversations.firstIndex(where: { $0.id == id }) else { return }
        conversations[index].messages.append(message)
        conversations[index].updatedAt = Date()
        responseAttention.record(message, conversationID: id)
        replyNotifications.replyArrived(message, in: conversations[index])
    }

    func report(_ error: Error) { self.error = error.localizedDescription; status = "Нужна проверка" }

}
