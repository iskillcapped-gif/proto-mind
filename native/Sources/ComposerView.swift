import AppKit
import SwiftUI

struct ComposerView: View {
    @ObservedObject var model: AppModel
    var conversationID: UUID? = nil
    var panel: WorkspacePanelModel? = nil
    var showInteractiveDemo: (() -> Void)? = nil
    @Environment(\.workspacePresentations) private var presentations
    private var context: ConversationComposerContext { ConversationComposerContext(app: model, id: conversationID ?? model.selectedID) }
    @Environment(\.desktopGlass) private var desktopGlass
    private func openSettings() { model.openSettings(in: presentations, conversationID: context.id) }
    @State private var optionsOpen = false
    @State private var editorDraft = ""
    @State private var editorRevision = 0
    @State private var attachmentsOpen = false
    @State private var starterSkillsOpen = false

    @State private var criteriaOpen = false
    @State private var contextOpen = false
    @State private var flowChat: FlowChatSelection?
    private var cannotSend: Bool { !context.canSend }
    private var sourceIsMain: Bool { conversationID == nil }
    private func submit() { guard let id = context.id else { return }; Task { await model.submit(conversationID: id) } }
    private func stop() { guard let id = context.id else { return }; Task { await model.stop(conversationID: id) } }
    private func chooseWorkspace() {
        if sourceIsMain { model.chooseWorkspace() }
        else if let id = context.id { model.choosePanelWorkspace(conversationID: id, in: panel) }
    }
    private func chooseAttachment(_ kind: PanelAttachmentKind) {
        if sourceIsMain {
            switch kind { case .image: model.chooseImage(); case .pdf: model.choosePDF(); case .file: model.showProjectFiles() }
        } else if let id = context.id { model.choosePanelAttachment(conversationID: id, in: panel, kind: kind) }
    }
    private func openMemory() { guard let id = context.id else { return }; Task { await model.openProjectMemory(conversationID: id, in: presentations) } }
    private func setting(_ key: WritableKeyPath<Conversation, Bool>) -> Binding<Bool> {
        Binding(get: { context.conversation?[keyPath: key] ?? true }, set: { context.set(key, $0) })
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            if context.conversation?.archived == true {
                HStack {
                    Label(L10n.text("Диалог в архиве"), systemImage: "archivebox")
                    Spacer()
                    Button(L10n.text("Вернуть к диалогам")) { if let id = context.id { model.archiveConversation(id, archived: false) } }
                }.font(.caption).foregroundStyle(.secondary)
            }
            if ["codex", "claude"].contains(context.conversation?.provider ?? "") && !model.cloudConsent {
                Button { model.settingsSection = .models; openSettings() } label: {
                    Label(context.conversation?.provider == "claude" ? L10n.pick("Подключите Claude в настройках, чтобы начать", "Connect Claude in Settings to get started") : L10n.text("Подключите ChatGPT в настройках, чтобы начать"), systemImage: "person.crop.circle.badge.plus")
                        .font(.system(size: 12)).foregroundStyle(NativeTheme.accent)
                }.buttonStyle(.nativeHover)
            }
            if context.conversation?.provider == "codex", let note = context.warning ?? (sourceIsMain ? model.modelSelectionNotice : nil) {
                Text(note).font(.system(size: 12)).foregroundStyle(.orange).padding(.horizontal, 4)
            }
            if let chat = context.conversation, !chat.archived {
                TaskFlowStrip(app: model, chat: chat, show: openFlow(chat.id))
            }
            if context.conversation?.draftContinuation != nil {
                HStack(spacing: 8) {
                    Label(L10n.text("Продолжение предыдущей задачи"), systemImage: "clock.arrow.circlepath")
                    Spacer()
                    Button(L10n.text("Отвязать")) { if let id = context.id, let index = model.conversations.firstIndex(where: { $0.id == id }) { model.conversations[index].draftContinuation = nil; model.persist() } }.disabled(context.busy)
                        .help(L10n.text("Оставить текст как самостоятельный новый запрос"))
                }.font(.caption).foregroundStyle(.secondary).padding(.horizontal, 6)
            }
            if let conversation = context.conversation, conversation.id != model.homeChatID, conversation.messages.isEmpty, !conversation.archived {
                ComposerProjectFolderButton(workspacePath: conversation.workspacePath) { chooseWorkspace() }
                    .disabled(context.busy || model.loadingWorkspace)
            }
            VStack(spacing: 0) {
                if let id = context.id, !(model.projectNoteSelections[id] ?? []).isEmpty { PendingProjectNotesView(model: model, conversationID: id) }
                if sourceIsMain && model.pendingSkillTask != nil { PendingSkillTaskView(model: model) }
                if context.conversation?.pendingImages.isEmpty == false { PendingImageAttachmentsView(model: model, conversationID: context.id) }
                if let id = context.id, let task = model.videoImports[id] {
                    HStack(spacing: 8) {
                        ProgressView().controlSize(.small)
                        Text(L10n.pick("Проверяю видео на Mac", "Checking video on this Mac")).font(.callout).foregroundStyle(.secondary)
                        Spacer()
                        Button(L10n.pick("Отмена", "Cancel")) { task.cancel() }.buttonStyle(.nativeHover)
                    }.padding(.horizontal, 14).padding(.top, 9)
                }
                if let chat = context.conversation, !chat.pendingVideos.isEmpty {
                    VStack(alignment: .leading, spacing: 4) {
                        ChatVideoStrip(videos: chat.pendingVideos, editable: !context.busy && !model.checkingAttachments(chat.id)) { item, remove in
                            model.editVideo(item, in: chat.id, remove: remove)
                        }
                        Text(ChatVideo.label(chat.pendingVideos)).monospacedDigit()
                            .foregroundStyle(ChatVideo.requests(chat.pendingVideos) > 1 ? Color.orange : Color.secondary)
                            .help(L10n.pick("При отправке Codex получит выборочные кадры и включённый звук. Каждый запрос расходует лимит.", "Sampled frames and enabled audio go to Codex when you send. Each request uses quota."))
                        if let notice = ChatVideo.notice(for: chat, cloud: model.cloudConsent, model: context.selectedModel) {
                            Text(notice).foregroundStyle(.orange)
                        }
                    }.font(.caption).padding(.horizontal, 14).padding(.top, 9)
                }
                if context.state?.waitingForAPIKey == true {
                    Label(L10n.pick("Жду доступа к Связке ключей. Запрос ещё не отправлен.",
                                    "Waiting for Keychain access. Request not sent yet."), systemImage: "key")
                        .font(.callout).foregroundStyle(.secondary)
                        .padding(.horizontal, 14).padding(.top, 9)
                }
                if let phase = context.state?.videoPhase {
                    HStack(spacing: 8) {
                        ProgressView().controlSize(.small)
                        Text(phase).font(.callout).monospacedDigit().foregroundStyle(.secondary)
                        Spacer()
                    }.padding(.horizontal, 14).padding(.top, 9)
                }
                if context.conversation?.pendingPDFs.isEmpty == false { PendingPDFAttachmentsView(model: model, conversationID: context.id) }
                if let files = context.conversation?.pendingFiles, !files.isEmpty { fileAttachments(files) }
                ZStack(alignment: .topLeading) {
                    if context.draft.isEmpty {
                        Text(context.canUpdate ? L10n.text("Уточнение к текущей задаче…") : L10n.text("Сообщение Proto-Mind…")).font(NativeTheme.messageFont).foregroundStyle(.secondary.opacity(0.7))
                            .padding(.horizontal, 17).padding(.top, 16)
                    }
                    NativeComposer(text: Binding(get: { sourceIsMain ? model.composer : editorDraft }, set: { value in
                                       editorDraft = value
                                       if context.id == model.selectedID { model.composer = value }
                                       else if let id = context.id { model.setConversationDraft(value, id: id, preservingContinuation: true) }
                                   }), revision: sourceIsMain ? model.composerRevision : editorRevision, enabled: context.conversation?.archived != true,
                                   focusOnRevision: sourceIsMain && model.transcriptDestination?.messageID == nil,
                                   onStop: { if model.dictation.active && model.dictation.conversationID == context.id { model.dictation.finish() }
                                       else if desktopGlass { model.desktop.collapse() } else if context.busy { stop() } },
                                   canDrop: context.canEditAttachments, onDrop: { urls in
                                       return model.receiveAttachmentDrop(urls, conversationID: sourceIsMain ? nil : context.id, in: presentations)
                                   },
                                   onDropHover: { model.targetDrop(context.id, active: $0) }, onDropError: { model.error = $0 }) { submit() }
                        .nativeEditorPointer()
                        .frame(height: min(160, max(66, CGFloat(context.draft.components(separatedBy: "\n").count) * 23 + 30)))
                }
                if model.dictation.displayConversationID == context.id { DictationStatusView(dictation: model.dictation) }
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 8) {
                        attachmentMenu
                        optionsButton
                        if let chat = context.conversation { ChatFlowButton(app: model, chat: chat, show: openFlow(chat.id)) }
                        if let chat = context.conversation, chat.provider == "api" { APIWebButton(app: model, chat: chat) }
                        if ["codex", "claude"].contains(context.conversation?.provider ?? "") { ComposerAccessMenu(model: model, conversationID: context.id) }
                        Spacer(minLength: 8)
                        ModelSelectionMenu(model: model, conversationID: context.id, openSettings: { openSettings() })
                        DictationButton(app: model, dictation: model.dictation, voice: model.liveVoice, conversationID: context.id)
                        sendButton
                    }
                    VStack(spacing: 8) {
                        HStack(spacing: 8) {
                            attachmentMenu
                            optionsButton
                        if let chat = context.conversation { ChatFlowButton(app: model, chat: chat, show: openFlow(chat.id)) }
                            if let chat = context.conversation, chat.provider == "api" { APIWebButton(app: model, chat: chat) }
                        if ["codex", "claude"].contains(context.conversation?.provider ?? "") { ComposerAccessMenu(model: model, conversationID: context.id, compact: true) }
                            Spacer(minLength: 4)
                        }
                        HStack(spacing: 8) {
                            Spacer(minLength: 0)
                            ModelSelectionMenu(model: model, conversationID: context.id, openSettings: { openSettings() })
                            DictationButton(app: model, dictation: model.dictation, voice: model.liveVoice, conversationID: context.id)
                            sendButton
                        }
                    }
                }.padding(.horizontal, 12).padding(.top, 4).padding(.bottom, 12)
                    // Cover the padding and the space between both rows, too.
                    .contentShape(Rectangle())
                    .nativeButtonPointer()
            }
            .background(NativeTheme.composer, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 20, style: .continuous).strokeBorder(PanelDesign.border).allowsHitTesting(false))
        }.frame(maxWidth: NativeTheme.columnWidth).frame(maxWidth: .infinity)
            .onAppear { editorDraft = context.draft; editorRevision += 1 }
            .onChange(of: context.draft) { _, value in
                if editorDraft != value { editorDraft = value; editorRevision += 1 }
            }
            .workspaceSheet(item: $flowChat) { selection in
                TaskFlowView(app: model, id: selection.id, close: { flowChat = nil })
            }
            .workspaceSheet(isPresented: $criteriaOpen) { TaskCriteriaView(model: model, conversationID: context.id) }
            .workspaceSheet(isPresented: $contextOpen) { ContextDeskView(model: model, conversationID: context.id) }
            .workspaceSheet(isPresented: $starterSkillsOpen) { StarterSkillsView(client: context.id.map { model.execution(for: $0).client } ?? model.client) }
    }

    private struct FlowChatSelection: Identifiable { let id: UUID }
    private func openFlow(_ id: UUID) -> Binding<Bool> {
        .init(get: { flowChat?.id == id }, set: { flowChat = $0 ? FlowChatSelection(id: id) : nil })
    }

    private var attachmentMenu: some View {
        Button { attachmentsOpen.toggle() } label: { Image(systemName: "plus").font(.system(size: 18)).frame(width: 28, height: 32) }
            .buttonStyle(.nativeHover).help(L10n.text("Добавить вложение")).accessibilityLabel(L10n.text("Добавить вложение"))
            .disabled(!context.canEditAttachments)
            .composerPopover(isPresented: $attachmentsOpen, width: 290) { attachmentChoices }
    }

    var attachmentChoices: some View {
        VStack(alignment: .leading, spacing: 2) {
            ComposerMenuRow(title: "Show Me", icon: "play.rectangle.on.rectangle",
                            detail: L10n.pick("Запись экрана, видео или звук", "Screen recording, video or audio")) {
                let id = context.id
                attachmentsOpen = false
                Task { @MainActor in await Task.yield(); model.showMe.open(id) }
            }
            ComposerMenuRow(title: L10n.pick("Медиастудия", "Media Studio"), icon: "movieclapper",
                            detail: L10n.pick("Видео, музыка, озвучка и монтаж", "Video, music, narration and editing")) {
                attachmentsOpen = false
                guard let id = context.id else { return }
                Task { @MainActor in await Task.yield(); model.openMediaStudio(id, in: presentations) }
            }
            if let showInteractiveDemo {
                ComposerMenuRow(title: L10n.pick("Интерактив", "Interactive demo"), icon: "waveform.path",
                                detail: L10n.pick("Попробуйте график прямо в чате", "Try a live chart in this chat")) {
                    attachmentsOpen = false
                    showInteractiveDemo()
                }
            }
            Divider().padding(.vertical, 4)
            attachment(L10n.text("Изображение…"), icon: "photo", action: { chooseAttachment(.image) })
            attachment(L10n.pick("Видео…", "Videos…"), icon: "film") {
                if let id = context.id { model.chooseVideos(id, in: presentations) }
            }.disabled(context.busy)
            attachment(L10n.text("Страницы PDF…"), icon: "doc.richtext", action: { chooseAttachment(.pdf) })
            attachment(L10n.text("Файл проекта…"), icon: "doc.text") { chooseAttachment(.file) }
            attachment(L10n.text("Заметка проекта…"), icon: "brain.head.profile") { openMemory() }
                .disabled(context.busy)
        }.padding(8)
    }

    private func attachment(_ title: String, icon: String, action: @escaping @MainActor () -> Void) -> some View {
        ComposerMenuRow(title: title, icon: icon) {
            attachmentsOpen = false
            Task { @MainActor in await Task.yield(); action() }
        }
    }

    private var optionsButton: some View {
        Button { optionsOpen.toggle() } label: {
            HStack(spacing: 3) {
                Image(systemName: "slider.horizontal.3")
                if let count = context.conversation?.pendingCriteria.count, count > 0 { Text("\(count)").font(.system(size: 10, weight: .medium)) }
            }.font(.system(size: 15)).frame(minWidth: 28, minHeight: 32)
        }.disabled(context.busy || context.conversation?.archived == true)
            .help(L10n.text("Контекст, критерии, память и навыки")).accessibilityLabel(L10n.text("Настройки запроса"))
            .composerPopover(isPresented: $optionsOpen, width: 324) { requestChoices }
    }

    var requestChoices: some View {
        VStack(alignment: .leading, spacing: 9) {
            Text(L10n.text("Настройки запроса")).font(.system(size: 15, weight: .semibold))
            Button { openOption { if sourceIsMain { model.showContextDesk = true } else { contextOpen = true } } } label: {
                option(L10n.text("Контекст запроса"), detail: L10n.text("Что увидит модель перед отправкой"), icon: "doc.text.magnifyingglass")
            }
            Button { openOption { criteriaOpen = true } } label: {
                option(L10n.text("Критерии результата"), detail: context.conversation?.pendingCriteria.isEmpty != false ? L10n.text("Как проверить, что задача решена") : L10n.format("Задано: \(context.conversation?.pendingCriteria.count ?? 0)"), icon: "checklist")
            }
            if LearningMode.supports(context.conversation?.provider ?? "") {
                Divider()
                Button { openOption { model.settingsSection = .learning; openSettings() } } label: {
                    HStack {
                        Label(L10n.pick("Память", "Memory"), systemImage: "brain")
                        Spacer()
                        Text(model.learningMode.title).foregroundStyle(.secondary)
                        Image(systemName: "chevron.right").font(.caption2)
                    }.contentShape(Rectangle())
                }
                DisclosureGroup(L10n.text("Навыки")) {
                    VStack(alignment: .leading, spacing: 10) {
                        Toggle(L10n.text("Подбирать автоматически"), isOn: setting(\.autoSkillsEnabled))
                        Text(L10n.pick("Локальный подбор без дополнительного запроса модели.", "Local matching with no extra model call.")).font(.caption).foregroundStyle(.secondary)
                        if sourceIsMain && model.pendingSkillTask != nil { Button(L10n.text("Убрать ручной выбор"), action: model.removeSkillTask) }
                        Button(L10n.text("Встроенный набор…")) { openOption { starterSkillsOpen = true } }
                        if sourceIsMain { Button(L10n.text("Личная библиотека…")) { openOption { Task { await model.showLibrary(.skills) } } } }
                    }.padding(.top, 10)
                }
                DisclosureGroup(L10n.text("Память проекта")) {
                    VStack(alignment: .leading, spacing: 10) {
                        Toggle(L10n.text("Вспоминать автоматически"), isOn: setting(\.autoProjectRecallEnabled))
                        Toggle(L10n.pick("Учиться в этом чате", "Learn from this chat"), isOn: setting(\.memorySuggestionsEnabled))
                        Text(model.learningMode.detail).font(.caption).foregroundStyle(.secondary)
                        Button(L10n.text("Заметки проекта…")) { openOption { openMemory() } }
                    }.padding(.top, 10)
                }
                Text(L10n.text("Выбор сохраняется для этого диалога. Заметки можно проверить в контексте запроса."))
                    .font(.caption).foregroundStyle(.secondary)
            }
        }.padding(14).font(.system(size: 13)).buttonStyle(.nativeHover)
            .toggleStyle(.switch).controlSize(.small).tint(PanelDesign.tint)
            .disclosureGroupStyle(NativeDisclosureStyle())
    }

    private func openOption(_ action: @escaping @MainActor () -> Void) {
        optionsOpen = false
        Task { @MainActor in await Task.yield(); action() }
    }

    private func option(_ title: String, detail: String, icon: String) -> some View {
        HStack(alignment: .top, spacing: 11) {
            PanelIcon(name: icon, size: 28)
            VStack(alignment: .leading, spacing: 4) {
                Text(title).font(.system(size: 13, weight: .medium))
                Text(detail).font(.system(size: 12)).foregroundStyle(.secondary)
            }
            Spacer(minLength: 0)
        }.padding(5).frame(maxWidth: .infinity, alignment: .leading)
    }

    /// While the task runs, a ring turns around this button: the one moving indicator of a
    /// running conversation, kept outside the scrolling transcript (see WorkingIndicators).
    private var sendButton: some View {
        sendOrStopButton.overlay { if context.state?.running == true { WorkingIndicator(size: 40) } }
    }

    @ViewBuilder private var sendOrStopButton: some View {
        if context.showsStop {
            Button { stop() } label: {
                Image(systemName: "stop.fill").font(.system(size: 12)).foregroundStyle(NativeTheme.canvas)
                    .frame(width: 32, height: 32).background(Color.primary, in: Circle())
            }.buttonStyle(.nativeHover).modifier(StopShortcut(find: model.chatFind, routing: model.conversationRouting, enabled: !desktopGlass && sourceIsMain))
                .help(L10n.text("Запросить остановку Codex. Локальные операции завершаются без прерывания; выполненные действия не откатываются."))
                .accessibilityLabel(L10n.text("Запросить остановку"))
        } else {
            Button { submit() } label: {
                Image(systemName: "arrow.up").font(.system(size: 16, weight: .semibold)).foregroundStyle(NativeTheme.canvas)
                    .frame(width: 32, height: 32).background(NativeTheme.accent.opacity(cannotSend ? 0.28 : 1), in: Circle())
            }.buttonStyle(.nativeHover).disabled(cannotSend).accessibilityLabel(context.busy ? L10n.text("Отправить уточнение") : L10n.text("Отправить сообщение"))
                .help(model.historyPersistence.blocksSubmission ? L10n.text("Сначала восстановите сохранение истории")
                      : context.busy ? (desktopGlass ? L10n.text("Добавить к текущей задаче · Return. Свернуть · Esc") : L10n.text("Добавить к текущей задаче · Return. Остановить · Esc")) : L10n.text("Отправить · Return"))
        }
    }

    private func fileAttachments(_ files: [JSONValue]) -> some View {
        ScrollView(.horizontal) {
            HStack(spacing: 6) {
                ForEach(Array(files.enumerated()), id: \.offset) { _, file in
                    HStack(spacing: 6) {
                        Image(systemName: "doc.text")
                        Text(URL(fileURLWithPath: file["path"].text).lastPathComponent).lineLimit(1)
                        Button { model.removeConversationAttachment(file["path"].text, kind: .file, conversationID: context.id) } label: { Image(systemName: "xmark") }
                            .buttonStyle(.nativeHover).disabled(!context.canEditAttachments).help(L10n.text("Убрать вложение"))
                    }.font(.system(size: 11)).padding(8).background(Color.primary.opacity(0.05), in: RoundedRectangle(cornerRadius: 8))
                        .help(file["path"].text + L10n.text(" · до 6 000 символов для следующего сообщения"))
                }
            }
        }.frame(height: 46).scrollIndicators(.hidden).padding(.horizontal, 12).padding(.top, 10)
    }
}

struct ComposerAccessMenu: View {
    @ObservedObject var model: AppModel
    var conversationID: UUID? = nil
    @Environment(\.workspacePresentations) private var presentations
    private var context: ConversationComposerContext { ConversationComposerContext(app: model, id: conversationID ?? model.selectedID) }
    var compact = false
    private var project: Bool { context.conversation.flatMap { model.validProjectGrant($0) } != nil }
    private var title: String {
        project ? L10n.pick("В проекте", "Project") : context.fullAccess ? L10n.text("Доступ к Mac") : L10n.text("Только чат")
    }
    @State private var open = false

    var body: some View {
        Button { open.toggle() } label: {
            HStack(spacing: 5) {
                Image(systemName: project ? "folder.badge.gearshape" : context.fullAccess ? "exclamationmark.shield" : "lock.shield")
                if !compact {
                    Text(title)
                    Image(systemName: "chevron.up").font(.system(size: 9, weight: .semibold))
                }
            }.font(.system(size: 12)).padding(.horizontal, compact ? 0 : 5).frame(minWidth: 28, minHeight: 32)
        }.buttonStyle(.nativeHover).fixedSize()
            .foregroundStyle(project ? PanelDesign.tint : context.fullAccess ? Color.orange : .secondary)
            .disabled(context.busy || context.conversation?.archived == true)
            .accessibilityLabel(project ? title : context.fullAccess ? L10n.text("Полный доступ к Mac включён") : L10n.text("Только чат, инструменты выключены"))
            .help(project ? L10n.pick("Разрешены правки проекта", "Project edits enabled") : context.fullAccess ? L10n.text("Полный доступ к Mac. Stop и Esc не откатывают изменения.") : L10n.text("Модель отвечает без инструментов. Доступ к Mac включается отдельно."))
            .composerPopover(isPresented: $open, width: 301) { accessChoices }
    }

    var accessChoices: some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack(spacing: 9) {
                PanelIcon(name: project ? "folder.badge.gearshape" : context.fullAccess ? "exclamationmark.shield" : "lock.shield",
                          size: 30, tint: context.fullAccess ? .orange : PanelDesign.tint)
                Text(title)
                    .font(.system(size: 13, weight: .semibold))
            }.padding(.horizontal, 6).padding(.top, 3)
            Group {
                if project {
                    Text(L10n.pick("Правки в папке проекта. Доступ к экрану выключен. Расширение прав по запросу.", "Project edits. No desktop control. Expanded access needs approval."))
                } else if context.fullAccess {
                    Text(context.conversation?.provider == "codex" && model.computerUseAvailable
                         ? L10n.text("Файлы, терминал, интернет и экран доступны")
                         : L10n.text("Файлы, терминал и интернет доступны"))
                } else {
                    Text(L10n.pick("Модель отвечает без управления Mac.", "The model replies without controlling your Mac."))
                }
            }.foregroundStyle(.secondary).font(.system(size: 12)).lineSpacing(2).padding(.horizontal, 7)
            Divider()
            if context.conversation?.provider == "codex", !project, let id = context.id {
                ComposerMenuRow(title: L10n.pick("Работать в проекте", "Work in project"), icon: "folder.badge.gearshape") {
                    open = false
                    Task { await model.enableProjectAccess(id) }
                }.disabled(!model.cloudConsent || context.conversation?.workspacePath == nil)
                Text(context.conversation?.workspacePath == nil
                    ? L10n.pick("Сначала выберите папку проекта.", "Choose a project folder first.")
                    : L10n.pick("Разрешить чтение и команды с записью в проекте до перезапуска. Без сети для команд и управления экраном. Расширение доступа по запросу.",
                                "Allow reading and project writes until restart. No command networking or desktop control. Additional access needs approval."))
                    .font(.caption).foregroundStyle(.secondary).padding(.horizontal, 7)
            }
            if context.fullAccess || project {
                ComposerMenuRow(title: project ? L10n.text("Только чат") : L10n.text("Выключить доступ к Mac"), icon: "lock.shield") {
                    let id = context.id
                    open = false; Task { await model.disableAgentAccess(conversationID: id) }
                }
            }
            if !context.fullAccess {
                ComposerMenuRow(title: L10n.text("Разрешить доступ к Mac…"), icon: "exclamationmark.shield", forward: true) {
                    let id = context.id
                    open = false
                    Task { @MainActor in await Task.yield(); model.requestAgentAccess(conversationID: id, in: presentations) }
                }
            }
        }.padding(10)
    }
}

/// Esc stops the running task from anywhere in the main window, except while the find bar is
/// open: there Esc closes the bar.
private struct StopShortcut: ViewModifier {
    @ObservedObject var find: ChatFindModel
    @ObservedObject var routing: ConversationRouting
    let enabled: Bool
    func body(content: Content) -> some View { content.keyboardShortcut(enabled && routing.destination == nil && !find.visible ? KeyboardShortcut.cancelAction : nil) }
}
