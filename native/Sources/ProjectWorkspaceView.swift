import AppKit
import SwiftUI

struct ProjectWorkspaceView: View {
    @ObservedObject var model: AppModel
    @ObservedObject var panel: WorkspacePanelModel
    @ObservedObject var files: WorkspaceFileBrowser
    @FocusState private var searchFocused: Bool

    init(model: AppModel, panel: WorkspacePanelModel) {
        self.model = model
        self.panel = panel
        self.files = panel.files
    }

    private var chat: Conversation? { model.filesConversation(in: panel) }
    private var origin: WorkspaceFileBrowser.Location? { WorkspaceFileBrowser.Location(chat) }
    private var canChoose: Bool {
        guard !model.operationBusy, let chat, !chat.archived else { return false }
        return !model.isRunning(chat.id)
    }
    private func chooseFolder() {
        guard let chat else { return }
        model.choosePanelWorkspace(conversationID: chat.id, in: panel)
    }
    private func navigate(_ path: String? = nil) {
        let source = origin
        Task {
            guard panel.visible, panel.selectedID == nil, origin == source else { return }
            panel.fileOpenID = nil
            await model.refreshWorkspace(in: panel, path: path)
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 9) {
                Image(systemName: "folder").foregroundStyle(PanelDesign.tint)
                VStack(alignment: .leading, spacing: 2) {
                    Text(chat?.workspacePath.map { URL(fileURLWithPath: $0).lastPathComponent } ?? L10n.text("Файлы проекта"))
                        .font(.system(size: 14, weight: .medium)).lineLimit(1).truncationMode(.middle)
                        .help(chat?.workspacePath ?? "")
                    if let chat, panel.filesChatID != nil {
                        Text(chat.displayTitle).lineLimit(1).font(.caption).foregroundStyle(.secondary)
                    }
                }
                Spacer(minLength: 0)
                if files.loading { ProgressView().controlSize(.small) }
                Button { navigate() } label: { Image(systemName: "arrow.clockwise") }
                    .disabled(model.operationBusy || files.loading || origin == nil)
                    .help(L10n.text("Обновить файлы")).accessibilityLabel(L10n.text("Обновить файлы"))
                Menu {
                    Button(L10n.text("Открыть файл…")) { model.chooseWorkspaceDocument(in: panel) }.disabled(chat == nil)
                    if let origin {
                        Button(L10n.text("Показать в Finder")) {
                            NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: origin.root).appendingPathComponent(files.directory)])
                        }
                    }
                    Button(L10n.text("Выбрать папку…"), action: chooseFolder).disabled(!canChoose)
                } label: { Image(systemName: "ellipsis") }
                    .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize().disabled(model.operationBusy)
                    .accessibilityLabel(L10n.text("Действия с файлами"))
            }.panelToolbar()
            Divider().workspacePanelHeader()
            if let error = files.error, files.location == origin {
                Text(error).font(.callout).foregroundStyle(.orange).textSelection(.enabled).padding(14)
            }
            if chat == nil {
                Text(L10n.pick("Исходный чат недоступен. Откройте файлы из другого чата.",
                               "The original chat is unavailable. Open files from another chat."))
                    .foregroundStyle(.secondary).padding(16)
            } else if let origin {
                if files.location == origin { listing(origin) }
            } else {
                ScrollView { VStack(spacing: 14) {
                    PanelIcon(name: "folder", size: 46)
                    Text(L10n.text("Файлы рядом с разговором")).font(.headline)
                    Text(L10n.text("Выберите папку, чтобы читать документы и код.\nФайлы попадут в запрос только после прикрепления."))
                        .font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.center)
                    Button(L10n.text("Выбрать папку…"), action: chooseFolder).buttonStyle(PanelActionStyle(prominent: true)).disabled(!canChoose)
                    Button(L10n.text("Открыть изображение или PDF…")) { model.chooseWorkspaceDocument(in: panel) }.disabled(model.operationBusy)
                }.frame(maxWidth: 370).padding(20).frame(maxWidth: .infinity) }.scrollBounceBehavior(.basedOnSize)
            }
        }
        .task(id: origin) { if panel.visible { await model.refreshWorkspace(in: panel) } }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading).workspaceBackground(NativeTheme.canvas)
    }

    @ViewBuilder private func listing(_ source: WorkspaceFileBrowser.Location) -> some View {
        let entries = files.entries
        HStack(spacing: 9) {
            Button { navigate((files.directory as NSString).deletingLastPathComponent) } label: { Image(systemName: "chevron.left") }
                .disabled(files.directory.isEmpty || model.operationBusy || files.loading)
                .help(L10n.text("Родительская папка")).accessibilityLabel(L10n.text("Родительская папка"))
            HStack(spacing: 7) {
                Image(systemName: "magnifyingglass").foregroundStyle(.secondary).accessibilityHidden(true)
                TextField(L10n.pick("Поиск в папке и подпапках", "Search folder and subfolders"), text: $files.filter).textFieldStyle(.plain)
                    .task(id: files.filter) { await files.search(model.serviceClient, location: source) }
                    .focused($searchFocused).workspaceChromeField($searchFocused)
                    .onSubmit { searchFocused = false }.onExitCommand { searchFocused = false }
                if !files.filter.isEmpty {
                    Button { files.filter = ""; searchFocused = true } label: { Image(systemName: "xmark.circle.fill") }
                        .buttonStyle(.nativeHover(minSize: 20)).accessibilityLabel(L10n.text("Очистить фильтр файлов"))
                }
            }.panelField(focused: searchFocused).onTapGesture { searchFocused = true }
        }.panelToolbar()
        if !files.directory.isEmpty {
            let parts = files.directory.split(separator: "/").map(String.init)
            HStack(spacing: 4) {
                Button { navigate("") } label: { Image(systemName: "folder") }
                    .help(source.root).accessibilityLabel(L10n.pick("Корень проекта", "Project root"))
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 3) {
                        ForEach(parts.indices, id: \.self) { i in
                            Image(systemName: "chevron.right").font(.system(size: 9)).foregroundStyle(.tertiary)
                            Button(parts[i]) { navigate(parts[...i].joined(separator: "/")) }
                                .disabled(i == parts.endIndex - 1)
                        }
                    }
                }.defaultScrollAnchor(.trailing)
            }.font(.caption).buttonStyle(.nativeHover(minSize: 22))
                .disabled(model.operationBusy || files.loading)
                .padding(.horizontal, 14).padding(.bottom, 6).workspacePanelHeader()
        }
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 2) {
                ForEach(Array(entries.enumerated()), id: \.offset) { _, entry in
                    let path = entry["path"].text
                    let url = URL(fileURLWithPath: source.root).appendingPathComponent(path)
                    Button { Task { await model.openWorkspaceEntry(entry, in: panel, origin: source) } } label: {
                        HStack(spacing: 10) {
                            Image(systemName: symbol(entry)).foregroundStyle(entry["directory"].flag ? PanelDesign.tint : .secondary).frame(width: 18)
                            Text(files.searchResult != nil ? path : entry["name"].text).lineLimit(1).truncationMode(.middle)
                            Spacer(minLength: 4)
                            if entry["directory"].flag {
                                Image(systemName: "chevron.right").font(.caption2).foregroundStyle(.secondary)
                            } else if !entry["size_bytes"].isNull {
                                Text(ByteCountFormatter.string(fromByteCount: Int64(entry["size_bytes"].integer), countStyle: .file))
                                    .font(.caption).monospacedDigit().foregroundStyle(.secondary).fixedSize()
                            }
                        }.font(.system(size: 13)).padding(10).contentShape(Rectangle())
                    }.buttonStyle(.nativeHover).disabled(files.loading || model.operationBusy).help(path)
                        .contextMenu {
                            Button(L10n.pick("Скопировать путь в проекте", "Copy relative path")) { model.copy(path) }
                            Button(L10n.pick("Скопировать полный путь", "Copy full path")) { model.copy(url.path) }
                            Button(L10n.text("Показать в Finder")) { NSWorkspace.shared.activateFileViewerSelecting([url]) }
                        }
                }
                if entries.isEmpty && !files.loading && files.error == nil {
                    Text(files.filter.isEmpty ? L10n.text("В этой папке нет доступных файлов.") : L10n.text("Ничего не найдено."))
                        .font(.callout).foregroundStyle(.secondary).padding(14)
                }
            }.padding(6)
        }.id(files.directory)
        if let search = files.searchResult {
            if search["partial"].flag {
                Text(L10n.pick("Показана часть совпадений. Откройте вложенную папку, чтобы сузить поиск.",
                               "Some results are hidden. Open a subfolder to narrow the search."))
                    .font(.caption).foregroundStyle(.secondary).padding(10)
            }
        } else if files.listing["partial"].flag {
            Text(L10n.text("Показаны первые 400 файлов. Откройте вложенную папку, чтобы сузить список."))
                .font(.caption).foregroundStyle(.secondary).padding(12)
        }
    }

    private func symbol(_ entry: JSONValue) -> String {
        if entry["directory"].flag { return "folder.fill" }
        switch URL(fileURLWithPath: entry["path"].text).pathExtension.lowercased() {
        case "png", "jpg", "jpeg", "heic", "gif", "webp": return "photo"
        case "swift", "js", "py", "go", "c", "cpp", "rs", "tsx", "ts": return "chevron.left.forwardslash.chevron.right"
        case "md", "markdown", "txt": return "text.alignleft"
        case "pdf", "docx": return "doc.richtext"
        case "xlsx": return "tablecells"
        case "pptx": return "rectangle.on.rectangle"
        default: return "doc.text"
        }
    }
}
