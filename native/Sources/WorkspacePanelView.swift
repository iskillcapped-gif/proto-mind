import AppKit
import SwiftUI

struct WorkspacePanelControls {
    let title: String
    let activate: () -> Void
}

struct WorkspacePanelView: View {
    @ObservedObject var model: AppModel
    @ObservedObject var panel: WorkspacePanelModel
    @Environment(\.desktopGlass) private var desktopGlass
    var width: CGFloat = 0
    var position: WorkspacePanelPosition = .upper
    var controls: WorkspacePanelControls? = nil
    @State private var hovered = false
    @State private var addingTab = false
    @State private var terminalToClose: UUID?
    @State private var confirmTerminalClose = false

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 5) {
                if !panel.tabs.isEmpty || panel.filesSelected {
                    Button {
                        activate()
                        model.showProjectFiles(in: panel)
                    } label: {
                        let selected = panel.selectedID == nil && panel.filesSelected
                        Image(systemName: selected ? "folder.fill" : "folder")
                            .foregroundStyle(selected ? PanelDesign.tint : .secondary)
                            .frame(width: 27, height: 28)
                            .background(selected ? PanelDesign.tint.opacity(0.11) : .clear, in: RoundedRectangle(cornerRadius: 8))
                            .contentShape(Rectangle())
                    }.buttonStyle(.nativeHover)
                        .help(L10n.text("Файлы проекта")).accessibilityLabel(L10n.text("Файлы проекта"))
                }
                if panel.tabs.isEmpty && !panel.filesSelected {
                    Text(controls?.title ?? position.title).font(.system(size: 11, weight: .medium)).foregroundStyle(.secondary)
                        .padding(.leading, 5)
                }
                ScrollViewReader { proxy in
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 4) {
                            ForEach(panel.tabs) { tab in
                                HStack(spacing: 6) {
                                    Button { activate(); panel.selectedID = tab.id } label: {
                                        HStack(spacing: 6) {
                                            Image(systemName: tab.symbol).foregroundStyle(panel.selectedID == tab.id ? PanelDesign.tint : .secondary)
                                            if case .browser(let browser) = tab.content {
                                                BrowserTabTitle(browser: browser, titleChanged: {})
                                            } else { Text(title(tab)).lineLimit(1) }
                                        }.frame(maxWidth: 170, minHeight: 26).contentShape(Rectangle())
                                    }
                                    Button { close(tab) } label: { Image(systemName: "xmark").font(.system(size: 9, weight: .semibold)).foregroundStyle(.secondary) }
                                        .buttonStyle(.nativeHover(minSize: 21))
                                        .help(L10n.text("Закрыть вкладку")).accessibilityLabel(L10n.pick("Закрыть вкладку \(title(tab))", "Close tab \(title(tab))"))
                                }.font(.system(size: 12, weight: panel.selectedID == tab.id ? .medium : .regular))
                                    .padding(.leading, 9).padding(.trailing, 5).padding(.vertical, 2)
                                    .background(panel.selectedID == tab.id ? PanelDesign.tint.opacity(0.11) : .clear, in: RoundedRectangle(cornerRadius: 8))
                                    .id(tab.id)
                            }
                        }
                    }.onChange(of: panel.selectedID) { _, id in
                        if let id { Task { @MainActor in await Task.yield(); proxy.scrollTo(id, anchor: .trailing) } }
                    }
                }
                Button { activate(); addingTab.toggle() } label: { Image(systemName: "plus").frame(width: 26, height: 28).contentShape(Rectangle()) }
                    .buttonStyle(.nativeHover)
                    .help(L10n.text("Добавить вкладку")).accessibilityLabel(L10n.text("Добавить вкладку · ") + (controls?.title ?? position.title))
                    .composerPopover(isPresented: $addingTab, width: 270, trailing: true, direction: .below) {
                        WorkspacePanelMenu(model: model, panel: panel, activate: activate, dismiss: { addingTab = false }, chooseCLI: chooseCLI)
                    }
                if controls == nil {
                    Button { model.workspacePanels.toggleExpansion(position) } label: {
                        Image(systemName: panel.expanded ? "arrow.down.right.and.arrow.up.left" : "arrow.up.left.and.arrow.down.right")
                            .frame(width: 26, height: 28).contentShape(Rectangle())
                    }.buttonStyle(.nativeHover).foregroundStyle(.secondary)
                        .help(panel.expanded ? L10n.text("Вернуть размер") : L10n.text("Развернуть до боковой колонки"))
                        .accessibilityLabel((panel.expanded ? L10n.pick("Свернуть панель · ", "Restore panel · ") : L10n.pick("Развернуть панель · ", "Expand panel · ")) + position.title)
                }
            }.padding(.horizontal, 9).frame(height: 40).workspacePanelHeader()
            Divider().opacity(0.5).workspacePanelHeader()
            if let error = panel.error {
                HStack(alignment: .top) {
                    Text(error).font(.system(size: 12)).textSelection(.enabled)
                    Spacer()
                    Button { panel.error = nil } label: { Image(systemName: "xmark") }
                        .buttonStyle(.nativeHover(minSize: 24)).accessibilityLabel(L10n.pick("Закрыть", "Close"))
                }.foregroundStyle(.orange).padding(12)
            }
            ZStack {
                if panel.selectedID == nil {
                    if panel.filesSelected { ProjectWorkspaceView(model: model, panel: panel) }
                    else { welcome }
                }
                ForEach(panel.tabs) { tab in
                    tabContent(tab)
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .opacity(panel.selectedID == tab.id ? 1 : 0)
                        .allowsHitTesting(panel.selectedID == tab.id).disabled(panel.selectedID != tab.id)
                        .accessibilityHidden(panel.selectedID != tab.id)
                }
            }.frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .background(desktopGlass ? (controls == nil ? NativeTheme.canvas.opacity(0.12) : Color.clear) : NativeTheme.canvas)
        .onChange(of: panel.selectedID) { old, _ in
            if let tab = panel.tabs.first(where: { $0.id == old }), case .conversation(let id) = tab.content { model.dictation.stop(for: id) }
            if model.conversationRouting.panel === panel { model.conversationRouting.objectWillChange.send() }
        }
        .workspaceMenuBoundary()
        .background(ConversationInteractionRegion(routing: model.conversationRouting, panel: panel, enabled: panel.visible))
        .overlay(alignment: position == .upper ? .bottomLeading : .topLeading) {
            if controls == nil {
            Button { model.workspacePanels.toggleExpansion(position) } label: {
                Image(systemName: "triangle.fill")
                    .font(.system(size: 12)).rotationEffect(.degrees(position == .upper ? (panel.expanded ? 45 : -135) : (panel.expanded ? 135 : -45)))
                    .foregroundStyle(.primary.opacity(0.75)).frame(width: 27, height: 27)
                    .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 8))
            }.buttonStyle(.plain).padding(4).opacity(hovered ? 1 : 0).allowsHitTesting(hovered)
                .help(panel.expanded ? L10n.text("Вернуть две панели") : L10n.text("Развернуть до боковой колонки"))
                .accessibilityLabel((panel.expanded ? L10n.text("Свернуть · ") : L10n.text("Развернуть · ")) + position.title)
                .accessibilityHidden(!hovered)
            }
        }.onHover { hovered = $0 }
        .workspaceConfirmationDialog(L10n.text("Закрыть терминал?"), isPresented: $confirmTerminalClose, titleVisibility: .visible) {
            Button(L10n.text("Закрыть терминал"), role: .destructive) { confirmTerminalClose = false; if let id = terminalToClose { panel.close(id) }; terminalToClose = nil }
            Button(L10n.text("Отмена"), role: .cancel) { confirmTerminalClose = false; terminalToClose = nil }
        } message: { Text(L10n.text("Это завершит терминальный сеанс этой вкладки. Задачи в диалогах PM продолжат работу.")) }
    }

    private func activate() {
        model.conversationRouting.activate(panel)
        if let controls { controls.activate() } else { model.workspacePanels.active = position }
    }

    private var welcome: some View {
        ViewThatFits(in: .vertical) {
            VStack(alignment: .leading, spacing: 16) {
                PanelHeading(title: L10n.pick("Открыть рядом", "Open alongside"), symbol: "rectangle.split.2x1", compact: true)
                VStack(spacing: 9) {
                    HStack(spacing: 9) { newChat; web }
                    HStack(spacing: 9) { files; terminal }
                    studioLaunch
                }
            }.frame(maxWidth: 370).padding(18)
            VStack(spacing: 5) {
                HStack(spacing: 5) { newChat; web; files; terminal }
                studioLaunch
            }.padding(8)
            ScrollView { studioLaunch; HStack(spacing: 5) { newChat; web; files; terminal } }.padding(6)
        }.frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private var studioLaunch: some View {
        Button { activate(); model.openStudioTab(in: panel) } label: {
            HStack(spacing: 12) {
                Image(systemName: "movieclapper").font(.system(size: 20, weight: .medium))
                Text(L10n.pick("Студия", "Studio")).font(.system(size: 14, weight: .semibold))
                Spacer(minLength: 3)
                Image(systemName: "arrow.up.right").font(.system(size: 13, weight: .semibold))
            }.padding(.horizontal, 17).frame(maxWidth: .infinity, minHeight: 46)
                .foregroundStyle(PanelDesign.tint)
                .background(LinearGradient(colors: [PanelDesign.tint.opacity(0.17), PanelDesign.tint.opacity(0.055)],
                                           startPoint: .leading, endPoint: .trailing), in: RoundedRectangle(cornerRadius: PanelDesign.radius))
                .overlay(RoundedRectangle(cornerRadius: PanelDesign.radius).stroke(PanelDesign.tint.opacity(0.24)))
                .contentShape(Rectangle())
        }.buttonStyle(.nativeHover(minSize: 0, cornerRadius: PanelDesign.radius))
            .help(L10n.pick("Аватар, видео, песни, озвучка и монтаж", "Avatar, video, songs, voiceover and editing"))
            .accessibilityIdentifier("studio.launch")
    }

    private var newChat: some View {
        launcher(L10n.pick("Чат", "Chat"), icon: "bubble.left.and.bubble.right") { model.newPanelConversation(in: panel) }
    }
    private var web: some View { launcher(L10n.text("Браузер"), icon: "globe") { panel.openBrowser() } }
    private var files: some View {
        launcher(L10n.pick("Файлы", "Files"), icon: "folder") { model.showProjectFiles(in: panel) }
    }
    private var terminal: some View { launcher(L10n.text("Терминал"), icon: "terminal") { panel.openTerminal(in: model) } }

    private func launcher(_ title: String, icon: String, action: @escaping () -> Void) -> some View {
        Button { activate(); action() } label: {
            VStack(spacing: 9) {
                Image(systemName: icon).font(.system(size: 18, weight: .medium)).foregroundStyle(PanelDesign.tint).frame(height: 22)
                Text(title).font(.system(size: 12, weight: .medium)).lineLimit(1).minimumScaleFactor(0.82)
            }.frame(maxWidth: .infinity).padding(.vertical, 13).panelCard(padding: 2)
                .contentShape(RoundedRectangle(cornerRadius: PanelDesign.radius))
        }.buttonStyle(.nativeHover(minSize: 0, cornerRadius: PanelDesign.radius))
    }

    @ViewBuilder private func tabContent(_ tab: WorkspacePanelTab) -> some View {
        switch tab.content {
        case .text(let file): WorkspaceTextView(model: model, panel: panel, file: file)
        case .image(let image): WorkspaceImageView(model: model, panel: panel, preview: image)
        case .pdf(let pdf): WorkspacePDFView(model: model, panel: panel, preview: pdf, tabID: tab.id).id(pdf.id)
        case .document(let document):
            VStack(spacing: 0) {
                HStack(spacing: 8) {
                    Text(document.url.lastPathComponent).font(.callout).lineLimit(1).truncationMode(.middle).help(document.url.path)
                    Spacer(minLength: 0)
                    if let root = model.conversations.first(where: { $0.id == document.conversationID })?.workspacePath,
                       (try? NativeAttachmentDrop.relativePath(document.url, workspace: root)) != nil {
                        Button {
                            model.openWorkspaceLink(document.url, in: panel, conversationID: document.conversationID)
                        } label: { Image(systemName: "arrow.clockwise") }
                            .disabled(model.operationBusy).help(L10n.text("Обновить файл")).accessibilityLabel(L10n.text("Обновить файл"))
                    }
                    Button { NSWorkspace.shared.activateFileViewerSelecting([document.url]) } label: { Image(systemName: "folder") }
                        .help(L10n.text("Показать в Finder")).accessibilityLabel(L10n.text("Показать в Finder"))
                }.panelToolbar()
                Divider().workspacePanelHeader()
                WorkspaceDocumentView(document: document).id(document.sha256)
            }
        case .browser(let browser): BrowserView(browser: browser, app: model, sourcePanel: panel)
        case .studio(let screen):
            StudioPage(screen: screen)
                .environment(\.workspaceInline, true)
                .environment(\.workspaceDismiss, { [weak panel, weak model, weak screen] in
                    if let panel, let screen { model?.showStudioBrief(in: panel, chat: screen.id) }
                })
        case .conversation(let id): ConversationPaneView(app: model, conversationID: id, panel: panel)
        case .terminal(let terminal): WorkspaceTerminalView(terminal: terminal)
        case .answer(let answer): WorkspaceAnswerView(model: model, panel: panel, answer: answer)
        }
    }

    private func title(_ tab: WorkspacePanelTab) -> String {
        if case .conversation(let id) = tab.content { return model.conversations.first { $0.id == id }?.displayTitle ?? L10n.text("Диалог") }
        if case .studio(let screen) = tab.content,
           panel.tabs.filter({ if case .studio = $0.content { return true }; return false }).count > 1,
           let chat = model.conversations.first(where: { $0.id == screen.id }) {
            return tab.title + " · " + chat.displayTitle
        }
        return tab.title
    }
    private func close(_ tab: WorkspacePanelTab) {
        if case .conversation(let id) = tab.content { model.dictation.stop(for: id) }
        if case .terminal(let terminal) = tab.content, terminal.running { terminalToClose = tab.id; confirmTerminalClose = true }
        else { panel.close(tab.id) }
    }
    private func chooseCLI() {
        activate()
        let directory = panel.workingDirectory(in: model)
        let conversationID = panel.sourceConversationID ?? model.selectedID
        let picker = NSOpenPanel()
        picker.canChooseDirectories = false; picker.allowsMultipleSelection = false; picker.prompt = L10n.text("Запустить CLI")
        model.presentFilePicker(picker, in: panel.presentations) { result in
            if result == .OK, let url = picker.url { panel.openTerminal(directory: directory, executable: url.path, arguments: [], conversationID: conversationID) }
        }
    }
}

private struct WorkspaceAnswerView: View {
    @ObservedObject var model: AppModel
    let panel: WorkspacePanelModel
    let answer: WorkspaceAnswerPreview
    @Environment(\.workspacePresentations) private var presentations
    @StateObject private var responseExport = ResponseExportModel()

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                Text(answer.title).font(.callout).lineLimit(1).help(answer.title)
                Spacer(minLength: 0)
                ResponseCopyButton { model.copy(answer.text) }
                ReadResponseButton(app: model, reader: model.responseReader, chatID: answer.conversationID,
                                   messageID: answer.messageID, text: answer.text)
                Button {
                    responseExport.save(ResponseDocument(text: answer.text, conversationTitle: answer.title), using: model, in: presentations)
                } label: { Image(systemName: "square.and.arrow.down").frame(width: 28, height: 28) }
                    .help(L10n.pick("Сохранить ответ…", "Save response…"))
                    .accessibilityLabel(L10n.pick("Сохранить ответ…", "Save response…"))
                Button(L10n.pick("К диалогу", "Go to conversation")) { model.select(answer.conversationID) }
            }.buttonStyle(.nativeHover).foregroundStyle(.secondary).padding(12).workspacePanelHeader()
            Divider().workspacePanelHeader()
            GeometryReader { bounds in
                ScrollViewReader { scroll in
                    ScrollView {
                        MessageMarkdownView(text: answer.text, copy: model.copy, openLink: { url in
                            model.openWorkspaceLink(url, in: panel, conversationID: answer.conversationID)
                        }, previewMode: answer.allowsInteractive ? .answer : .disabled)
                        .environment(\.inlineAppViewport, InlineAppViewport(height: bounds.size.height, scroll: scroll))
                        .id(answer.messageID).padding(24).frame(maxWidth: .infinity, alignment: .leading)
                        Color.clear.frame(height: 16)
                            .background(ResponseReadMarker(app: model, conversationID: answer.conversationID, messageID: answer.messageID))
                    }
                }
            }
        }.responseExportFeedback(responseExport)
    }
}

private struct BrowserTabTitle: View {
    @ObservedObject var browser: NativeBrowserTab
    var titleChanged: () -> Void
    var body: some View {
        Text(browser.title).lineLimit(1).help(browser.currentURL?.absoluteString ?? L10n.text("Новая страница"))
            .onChange(of: browser.title) { _, _ in titleChanged() }
    }
}

private struct WorkspaceTextView: View {
    @ObservedObject var model: AppModel
    let panel: WorkspacePanelModel
    let file: WorkspaceTextPreview
    @State private var showSource = false
    @StateObject private var refresh = PreviewRefresh()
    @State private var comparing = false
    private var markdown: Bool { ["md", "markdown"].contains(file.url.pathExtension.lowercased()) }
    private var canAttach: Bool { model.canAttachWorkspaceText(file) }
    private var owner: Conversation? {
        model.conversations.first { $0.id == file.conversationID && $0.workspacePath == file.root }
    }
    private var attached: Bool {
        owner?.pendingFiles.contains { $0["path"].text == file.path && $0["sha256"].text == file.value["sha256"].text } == true
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 10) {
                Text(file.path).font(.system(size: 12, weight: .medium)).lineLimit(1).truncationMode(.middle).help(file.url.path)
                Spacer(minLength: 0)
                if markdown {
                    Button { showSource.toggle() } label: {
                        Image(systemName: showSource ? "doc.richtext" : "chevron.left.forwardslash.chevron.right")
                    }.help(showSource ? L10n.text("Просмотр") : L10n.text("Исходник"))
                        .accessibilityLabel(showSource ? L10n.text("Просмотр") : L10n.text("Исходник"))
                }
                Button { model.openWorkspaceTextLink(file.url, from: file, in: panel) } label: {
                    Image(systemName: "arrow.clockwise")
                }.disabled(model.operationBusy).help(L10n.text("Обновить файл")).accessibilityLabel(L10n.text("Обновить файл"))
                Button { model.attachWorkspaceText(file, in: panel) } label: {
                    Image(systemName: attached ? "checkmark.circle.fill" : "paperclip")
                        .foregroundStyle(attached ? PanelDesign.tint : .primary)
                }.disabled(!canAttach || attached)
                    .help(attached ? L10n.pick("Прикреплено", "Attached") : L10n.text("Прикрепить к сообщению"))
                    .accessibilityLabel(attached ? L10n.pick("Прикреплено", "Attached") : L10n.text("Прикрепить файл к сообщению"))
                documentMenu(file.url, text: true)
            }.panelToolbar()
            Divider().workspacePanelHeader()
            if !refresh.warning.isEmpty {
                Text(refresh.warning).font(.caption).foregroundStyle(.orange).padding(6)
            } else if refresh.comparison != nil {
                HStack {
                    Text(refresh.changedAttachment && !attached
                        ? L10n.pick("Файл изменён · в черновике прежняя версия", "Changed · previous version still attached")
                        : L10n.pick("Файл обновлён", "File refreshed")).foregroundStyle(.secondary)
                    Spacer(minLength: 0)
                    Button(L10n.pick("Сравнить", "Compare")) { comparing = true }.buttonStyle(.nativeHover)
                    if refresh.changedAttachment && !attached && canAttach {
                        Button(L10n.pick("Заменить", "Replace")) { model.attachWorkspaceText(file, in: panel) }.buttonStyle(.nativeHover)
                    }
                }.font(.caption).padding(7)
            }
            if markdown && !showSource {
                ScrollView {
                    MessageMarkdownView(text: file.value["preview"].text, copy: model.copy, openLink: {
                        model.openWorkspaceTextLink($0, from: file, in: panel)
                    }).padding(24).frame(maxWidth: .infinity, alignment: .leading)
                }
            } else {
                ScrollView([.vertical, .horizontal]) {
                    Text(file.value["preview"].text).font(NativeTheme.codeFont).textSelection(.enabled)
                        .padding(20).frame(maxWidth: .infinity, alignment: .topLeading)
                }
            }
            if file.value["truncated"].flag {
                Text(L10n.text("Показаны первые 12 000 символов. Полный файл доступен через «Открыть»."))
                    .font(.caption).foregroundStyle(.secondary).padding(10)
            }
            if owner == nil || (file.requiresSelectedConversation && model.selectedID != file.conversationID) {
                Text(L10n.text("Файл открыт из другого диалога или папки.")).font(.caption).foregroundStyle(.secondary).padding(10)
            } else if let owner, !file.requiresSelectedConversation || attached {
                Label((attached ? L10n.pick("Прикреплено · ", "Attached · ") : L10n.pick("Чат · ", "Chat · ")) + owner.displayTitle,
                      systemImage: attached ? "checkmark.circle" : "bubble.left")
                    .lineLimit(1).font(.caption).foregroundStyle(.secondary).padding(10)
            }
        }.id(file.url.path)
            .onAppear { refresh.watch(file, panel: panel, app: model) }
            .onChange(of: file.value["sha256"]) { _, _ in refresh.watch(file, panel: panel, app: model) }
            .onDisappear { refresh.stop() }
            .workspaceSheet(isPresented: $comparing) { if let update = refresh.comparison { PreviewComparison(update: update) } }
    }
}

private struct WorkspaceImageView: View {
    @ObservedObject var model: AppModel
    let panel: WorkspacePanelModel
    let preview: NativeImagePreview
    @StateObject private var zoom = ImageZoomModel()
    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Text(preview.source.name).font(.callout).lineLimit(1).truncationMode(.middle).help(preview.source.name)
                Spacer()
                ImageZoomControls(zoom: zoom)
                if preview.canAttach {
                    Button {
                        do { try model.attachImage(preview) } catch { panel.error = error.localizedDescription }
                    } label: { Image(systemName: "paperclip") }
                        .disabled(!model.canAttachImage(preview))
                        .help(L10n.text("Прикрепить к сообщению")).accessibilityLabel(L10n.text("Прикрепить изображение к сообщению"))
                }
                documentMenu(URL(fileURLWithPath: preview.source.path))
            }.panelToolbar()
            Divider().workspacePanelHeader()
            ZoomableImage(preview: preview, zoom: zoom, inset: 20, label: L10n.format("Изображение \(preview.source.name)"))
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            Text("\(preview.source.value["width"].integer) × \(preview.source.value["height"].integer)")
                .font(.caption).foregroundStyle(.secondary).padding(10)
        }
    }
}

func documentMenu(_ url: URL, text: Bool = false) -> some View {
    Menu {
        Button(text ? L10n.text("Открыть в TextEdit") : L10n.text("Открыть в Просмотре")) {
            let application = URL(fileURLWithPath: text ? "/System/Applications/TextEdit.app" : "/System/Applications/Preview.app")
            NSWorkspace.shared.open([url], withApplicationAt: application, configuration: NSWorkspace.OpenConfiguration())
        }
        Button(L10n.pick("Скопировать полный путь", "Copy full path")) {
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(url.path, forType: .string)
        }
        Button(L10n.text("Показать в Finder")) { NSWorkspace.shared.activateFileViewerSelecting([url]) }
    } label: { Image(systemName: "arrow.up.right.square").frame(width: 27, height: 27) }
        .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize().help(L10n.text("Открыть") + " · " + url.lastPathComponent)
        .accessibilityLabel(L10n.pick("Открыть файл в другом приложении", "Open file in another app"))
}
