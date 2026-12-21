import Foundation
import SwiftUI

/// A local presentation preference. No conversation bodies, terminal commands,
/// full browsing URLs, grant tokens or document contents belong in this record.
@MainActor
final class ProjectLayouts: ObservableObject {
    struct Tab: Codable, Equatable {
        enum Kind: String, Codable { case chat, file, answer, browser, messenger, shell, studio }
        let id: UUID
        let kind: Kind
        var chat: UUID?
        var message: UUID?
        var value: String?
    }
    struct Panel: Codable, Equatable {
        let tabs: [Tab]
        let selected: UUID?
        let files, visible, expanded: Bool
        var filesChatID: UUID?
    }
    struct Layout: Codable, Equatable {
        let main: UUID
        let panels: [Panel]
        let placements: [DesktopCompanionWindows.Placement]
        let split, width, height: CGFloat
        let lowerEnabled, lowerActive: Bool
    }

    private let defaults: UserDefaults
    private let prefix: String
    @Published private(set) var restoring = false
    @Published private(set) var notice: String?
    private var clearNotice: Task<Void, Never>?

    init(directory: URL, defaults: UserDefaults) {
        self.defaults = defaults
        prefix = NativeUIPreference.key("projectLayout", stateDirectory: directory)
    }

    func key(_ path: String) -> String { prefix + "." + ChatHistoryFormat.hash(Data(path.utf8)) }
    func saved(_ path: String) -> Bool { defaults.data(forKey: key(path)) != nil }
    func remove(_ path: String) {
        guard !restoring else { return }
        defaults.removeObject(forKey: key(path))
        show(L10n.pick("Раскладка удалена", "Layout removed"))
    }
    private func show(_ value: String) {
        clearNotice?.cancel()
        notice = value
        clearNotice = Task { [weak self] in
            do { try await Task.sleep(for: .seconds(5)) } catch { return }
            self?.notice = nil
        }
    }

    private static func panels(_ app: AppModel) -> [WorkspacePanelModel] {
        [app.workspacePanels.upper, app.workspacePanels.lower] + app.desktop.companions.surfaces.map(\.panel)
    }

    static func origin(_ url: URL?) -> String? {
        guard let url, NativeBrowserURL.isWebURL(url),
              var site = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return nil }
        site.path = ""
        site.query = nil
        site.fragment = nil
        return site.string
    }

    private func snapshot(_ app: AppModel, path: String) -> Layout? {
        let chats = Set(app.listedConversations.filter { !$0.archived && $0.workspacePath == path }.map(\.id))
        guard let main = app.selectedID, chats.contains(main) else { return nil }
        func descriptor(_ item: WorkspacePanelTab) -> Tab? {
            func file(_ id: UUID, _ url: URL) -> Tab? {
                guard chats.contains(id), let local = try? NativeAttachmentDrop.localURL(url),
                      let relative = try? NativeAttachmentDrop.relativePath(local, workspace: path) else { return nil }
                return Tab(id: item.id, kind: .file, chat: id, value: relative)
            }
            switch item.content {
            case .conversation(let id): return chats.contains(id) ? Tab(id: item.id, kind: .chat, chat: id) : nil
            case .answer(let value):
                return chats.contains(value.conversationID) ? Tab(id: item.id, kind: .answer, chat: value.conversationID, message: value.messageID) : nil
            case .text(let value): return file(value.conversationID, value.url)
            case .document(let value): return file(value.conversationID, value.url)
            case .image(let value): return file(value.conversationID, URL(fileURLWithPath: value.source.path))
            case .pdf(let value): return file(value.conversationID, URL(fileURLWithPath: value.source.path))
            case .browser(let browser):
                if let service = browser.messenger { return Tab(id: item.id, kind: .messenger, value: service.rawValue) }
                if let owner = browser.bookmarkChatID, !chats.contains(owner) { return nil }
                return Tab(id: item.id, kind: .browser, chat: browser.bookmarkChatID, value: Self.origin(browser.currentURL))
            case .studio(let screen):
                // Restore only the destination. Prompts and orders stay out of layouts.
                return chats.contains(screen.id) ? Tab(id: item.id, kind: .studio, chat: screen.id) : nil
            case .terminal(let shell):
                guard let id = shell.conversationID, chats.contains(id) else { return nil }
                return Tab(id: item.id, kind: .shell, chat: id)
            }
        }
        let surfaces = Self.panels(app).map { panel in
            let files = panel.filesSelected && panel.selectedID == nil && (panel.filesChatID.map(chats.contains) ?? true)
            return Panel(tabs: panel.tabs.compactMap(descriptor), selected: panel.selectedID, files: files,
                         visible: panel.visible, expanded: panel.expanded, filesChatID: files ? panel.filesChatID : nil)
        }
        let panels = app.workspacePanels, companions = app.desktop.companions
        return Layout(main: main, panels: surfaces, placements: companions.placements, split: companions.topFraction,
                      width: panels.horizontalFraction, height: panels.verticalFraction, lowerEnabled: panels.lowerEnabled,
                      lowerActive: panels.active == .lower)
    }

    func save(_ app: AppModel, path: String) {
        guard !restoring, !app.privateBackupRestartRequired,
              let layout = snapshot(app, path: path), let data = try? JSONEncoder().encode(layout) else { return }
        let name = key(path)
        defaults.set(data, forKey: name)
        guard defaults.data(forKey: name) == data else { show(L10n.pick("Ошибка сохранения раскладки", "Could not save layout")); return }
        let skipped = zip(Self.panels(app), layout.panels).contains { $0.tabs.count != $1.tabs.count }
        show(skipped ? L10n.pick("Сохранены вкладки этого проекта. Остальные пропущены.", "Saved this project's tabs. Other tabs were skipped.")
                     : L10n.pick("Раскладка сохранена", "Layout saved"))
    }

    func restore(_ app: AppModel, path: String) async {
        guard !restoring, app.canNavigateConversations, !app.privateBackupRestartRequired,
              let bytes = defaults.data(forKey: key(path)), let layout = try? JSONDecoder().decode(Layout.self, from: bytes),
              layout.panels.count == 4, layout.placements.count == 2,
              layout.panels.allSatisfy({ $0.tabs.count <= WorkspacePanelModel.maximumTabs }) else { return }
        let panels = Self.panels(app)
        let start = app.selectedID
        let selection = panels.map(\.selectedID)
        let ids = panels.map { $0.tabs.map(\.id) }
        let positions = app.desktop.companions.placements
        func chat(_ id: UUID?) -> Conversation? {
            app.listedConversations.first { $0.id == id && !$0.archived && $0.workspacePath == path }
        }
        func unchanged() -> Bool {
            app.canNavigateConversations && !app.privateBackupRestartRequired && app.selectedID == start
                && selection == panels.map(\.selectedID) && ids == panels.map { $0.tabs.map(\.id) }
                && positions == app.desktop.companions.placements && !Task.isCancelled
        }
        guard let main = chat(layout.main) ?? app.listedConversations.first(where: { $0.workspacePath == path && !$0.archived }) else {
            show(L10n.pick("Чаты проекта недоступны", "Project chats unavailable")); return
        }
        restoring = true
        defer { restoring = false }
        // Prepare previews off the visible surfaces. A switch during a slow
        // read must not drop a file into the operator's newly selected chat.
        var previews: [UUID: WorkspacePanelTab.Content] = [:]
        for tab in layout.panels.flatMap(\.tabs) where tab.kind == .file {
            guard unchanged() else { break }
            guard let owner = chat(tab.chat), let name = tab.value, !name.hasPrefix("/"),
                  !name.split(separator: "/").contains("..") else { continue }
            let url = URL(fileURLWithPath: path).appendingPathComponent(name)
            let scratch = WorkspacePanelModel()
            await app.openWorkspaceFile(url, from: owner, in: scratch, requiresSelection: false)
            previews[tab.id] = scratch.selected?.content
        }
        guard unchanged(), chat(main.id) != nil, app.presentations.dismissAll() else {
            show(L10n.pick("Окна изменились. Раскладка не применена.", "Windows changed. Layout was not applied.")); return
        }
        app.conversationRouting.activate(nil)
        app.returnToConversation(main.id)
        guard app.selectedID == main.id else { return }
        let workspace = app.workspacePanels
        workspace.setLowerEnabled(layout.lowerEnabled)
        workspace.active = layout.lowerActive && layout.lowerEnabled ? .lower : .upper
        workspace.horizontalFraction = min(0.9, max(0.1, layout.width))
        workspace.verticalFraction = min(0.9, max(0.1, layout.height))
        var missing = main.id != layout.main
        for (panel, record) in zip(panels, layout.panels) {
            var order: [UUID] = [], selected: UUID?
            for tab in record.tabs {
                let restored = restore(tab, in: panel, owner: chat(tab.chat), preview: previews[tab.id], app: app, used: order)
                guard let restored else { missing = true; continue }
                order.append(restored)
                if record.selected == tab.id { selected = restored }
            }
            let files = record.files && record.selected == nil
            let validOwner = record.filesChatID == nil || chat(record.filesChatID) != nil
            if files && !validOwner { missing = true }
            panel.arrangeLayout(order, selected: selected, files: files && validOwner, filesChatID: record.filesChatID)
            panel.visible = record.visible
            panel.expanded = record.visible && record.expanded
        }
        app.desktop.companions.applyPlacements(layout.placements, fraction: layout.split)
        app.presentations.reveal()
        show(missing ? L10n.pick("Часть вкладок недоступна или нет свободных мест.", "Some tabs were unavailable or did not fit.")
                     : L10n.pick("Раскладка восстановлена", "Layout restored"))
    }

    private func restore(_ tab: Tab, in panel: WorkspacePanelModel, owner: Conversation?,
                         preview: WorkspacePanelTab.Content?, app: AppModel, used: [UUID]) -> UUID? {
        switch tab.kind {
        case .chat: return owner.flatMap { panel.open(.conversation($0.id)) }
        case .studio:
            guard let owner else { return nil }
            app.openStudioTab(in: panel, owner: owner.id, reveal: false)
            return panel.studioTab(for: owner.id)?.0
        case .answer:
            guard let owner, let message = owner.messages.first(where: { $0.id == tab.message && $0.role == "assistant" }) else { return nil }
            let document = ResponseDocument(text: message.text, conversationTitle: owner.displayTitle)
            return panel.open(.answer(WorkspaceAnswerPreview(conversationID: owner.id, messageID: message.id,
                                                             title: document.title, text: document.text, allowsInteractive: !message.isError)))
        case .file:
            guard owner != nil, let preview else { return nil }
            return panel.open(preview)
        case .shell:
            guard let owner, let path = owner.workspacePath else { return nil }
            if let existing = panel.tabs.first(where: { item in
                if case .terminal(let shell) = item.content {
                    return shell.conversationID == owner.id && shell.directory.path == path && !used.contains(item.id)
                }
                return false
            }) { return existing.id }
            return panel.open(.terminal(WorkspaceTerminal(directory: URL(fileURLWithPath: path), conversationID: owner.id)))
        case .messenger:
            guard let value = tab.value, let service = MessengerService(rawValue: value) else { return nil }
            app.openMessenger(service, in: panel)
            return panel.tabs.first { if case .browser(let b) = $0.content { return b.messenger == service }; return false }?.id
        case .browser:
            guard tab.chat == nil || owner != nil else { return nil }
            if let existing = panel.tabs.first(where: { item in
                guard case .browser(let browser) = item.content, browser.messenger == nil, browser.bookmarkChatID == tab.chat, !used.contains(item.id) else { return false }
                return item.id == tab.id || Self.origin(browser.currentURL) == tab.value
            }) { return existing.id }
            let url = tab.value.flatMap(URL.init(string:))
            guard tab.value == Self.origin(url), panel.tabs.count < WorkspacePanelModel.maximumTabs else { return nil }
            panel.openBrowser(url, bookmarkChat: tab.chat)
            return panel.selectedID
        }
    }
}

struct ProjectLayoutCommands: View {
    let app: AppModel
    @ObservedObject var layouts: ProjectLayouts
    let path: String
    var body: some View {
        if app.selected?.workspacePath == path {
            Button(L10n.pick("Сохранить раскладку", "Save layout"), systemImage: "rectangle.3.group") { layouts.save(app, path: path) }
                .disabled(layouts.restoring)
        }
        if layouts.saved(path) {
            Button(L10n.pick("Восстановить раскладку", "Restore layout"), systemImage: "arrow.counterclockwise") {
                Task { await layouts.restore(app, path: path) }
            }.disabled(layouts.restoring || !app.canNavigateConversations)
            Button(L10n.pick("Забыть раскладку", "Forget layout"), systemImage: "trash") { layouts.remove(path) }
                .disabled(layouts.restoring)
        }
    }
}

struct ProjectLayoutButton: View {
    let app: AppModel
    @ObservedObject var layouts: ProjectLayouts
    let path: String
    let hovered: Bool
    var body: some View {
        let saved = layouts.saved(path)
        if saved || (hovered && app.selected?.workspacePath == path) {
            let title = saved ? L10n.pick("Восстановить раскладку", "Restore layout") : L10n.pick("Сохранить раскладку", "Save layout")
            Button {
                if saved { Task { await layouts.restore(app, path: path) } }
                else { layouts.save(app, path: path) }
            } label: {
                Image(systemName: saved ? "rectangle.3.group.fill" : "rectangle.3.group")
                    .foregroundStyle(saved ? Color.teal : .secondary).frame(width: 22, height: 22).contentShape(Rectangle())
            }.buttonStyle(.plain).disabled(layouts.restoring || !app.canNavigateConversations)
                .help(title).accessibilityLabel(title)
        }
    }
}

struct ProjectLayoutStatus: View {
    @ObservedObject var layouts: ProjectLayouts
    var body: some View {
        if layouts.restoring {
            ProgressView().controlSize(.small).padding(6)
        } else if let notice = layouts.notice {
            Text(notice).font(.caption).foregroundStyle(.secondary).padding(.horizontal, 14).padding(.vertical, 6)
        }
    }
}
