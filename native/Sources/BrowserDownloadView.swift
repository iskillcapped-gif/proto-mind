import AppKit
import SwiftUI

struct BrowserDownloadButton: View {
    @ObservedObject var downloads: BrowserDownloads
    let app: AppModel
    var panel: WorkspacePanelModel?
    var chat: UUID?
    var labeled = false
    @State private var show = false
    @State private var recipient: UUID?
    var body: some View {
        Button {
            recipient = chat ?? app.selectedID
            show = true
        } label: {
            HStack {
                Image(systemName: downloads.busy ? "arrow.down.circle.fill" : "arrow.down.circle")
                    .foregroundStyle(downloads.busy || downloads.notice != nil ? PanelDesign.tint : Color.secondary)
                if labeled { Text(L10n.pick("Загрузки", "Downloads")) }
                if downloads.busy { Text("\(downloads.count)").font(.caption.monospacedDigit()) }
            }
        }
        .help(downloads.notice ?? L10n.pick("Загрузки", "Downloads"))
        .accessibilityLabel(L10n.pick("Загрузки", "Downloads"))
        .workspaceSheet(isPresented: $show) {
            BrowserDownloadView(downloads: downloads, app: app, panel: panel, recipient: recipient)
        }
    }
}

struct BrowserDownloadView: View {
    @ObservedObject var downloads: BrowserDownloads
    @ObservedObject var app: AppModel
    var panel: WorkspacePanelModel?
    @State var recipient: UUID?
    @State private var confirm = false
    @State private var problem: String?
    @WorkspaceDismiss private var dismiss
    @Environment(\.workspacePresentations) private var presentations

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                PanelHeading(title: L10n.pick("Загрузки", "Downloads"), symbol: "arrow.down.circle", compact: true)
                Spacer()
                Button(L10n.pick("Очистить список", "Clear list")) { confirm = true }
                    .disabled(!downloads.rows.contains { $0.status != .receiving })
            }
            Text(L10n.pick("Последние 100 загрузок браузера и мессенджеров. Очистка списка сохранит файлы.",
                           "Up to 100 browser and messenger downloads. Clearing the list keeps the files."))
                .font(.callout).foregroundStyle(.secondary)
            Picker(L10n.pick("В черновик", "Add to draft"), selection: $recipient) {
                Text(L10n.pick("Выберите чат", "Select chat")).tag(UUID?.none)
                ForEach(app.conversations.filter { !$0.archived }) { chat in
                    Text(chat.displayTitle).tag(Optional(chat.id))
                }
            }
            if let issue = problem ?? downloads.notice { Text(issue).foregroundStyle(.orange).font(.callout) }
            if downloads.rows.isEmpty {
                ContentUnavailableView(L10n.pick("Пока нет загрузок", "No downloads yet"), systemImage: "tray")
            } else {
                ScrollView {
                    LazyVStack(spacing: 6) { ForEach(downloads.rows) { file in row(file) } }
                }
            }
            HStack {
                Spacer()
                Button(L10n.pick("Готово", "Done")) { dismiss() }.keyboardShortcut(.cancelAction)
            }
        }
        .workspaceConfirmationDialog(L10n.pick("Очистить список загрузок?", "Clear the download list?"),
                            isPresented: $confirm, titleVisibility: .visible) {
            Button(L10n.pick("Очистить список", "Clear list")) {
                confirm = false
                problem = nil
                downloads.clear()
            }
            Button(L10n.text("Отмена"), role: .cancel) { confirm = false }
        } message: {
            Text(L10n.pick("Скачанные файлы и текущие загрузки сохранятся.",
                           "Saved files and active downloads will stay."))
        }
        .padding(22).workspacePageSize(width: 620, height: 510)
    }

    private func icon(_ symbol: String, _ title: String, _ run: @escaping () -> Void) -> some View {
        Button(action: run) { Image(systemName: symbol).frame(width: 24, height: 26).contentShape(Rectangle()) }
            .buttonStyle(.plain).help(title).accessibilityLabel(title)
    }
    private func row(_ file: BrowserDownload) -> some View {
        HStack(spacing: 10) {
            Image(systemName: file.status == .finished ? "doc" : "arrow.down.circle")
                .foregroundStyle(file.status == .receiving ? PanelDesign.tint : Color.secondary)
            VStack(alignment: .leading, spacing: 4) {
                Text(file.file.lastPathComponent).lineLimit(1).truncationMode(.middle).help(file.file.path)
                HStack {
                    Text(file.date.formatted(date: .abbreviated, time: .shortened))
                    switch file.status {
                    case .receiving:
                        Text(BrowserDownload.display(file.bytes) + (file.expected > 0 ? " / " + BrowserDownload.display(file.expected) : ""))
                    case .cancelled: Text(L10n.pick("Отменено", "Cancelled"))
                    case .interrupted: Text(L10n.pick("Прервано", "Interrupted"))
                    case .finished: Text(BrowserDownload.display(file.bytes))
                    }
                }.font(.caption).foregroundStyle(.secondary).lineLimit(1)
                if file.status == .receiving {
                    ProgressView(value: file.expected > 0 ? min(1, Double(file.bytes) / Double(file.expected)) : nil)
                        .progressViewStyle(.linear).tint(PanelDesign.tint)
                }
            }
            Spacer(minLength: 0)
            if file.status == .receiving {
                icon("xmark.circle", L10n.pick("Отменить загрузку", "Cancel download")) { downloads.cancel(file.id) }
            } else if file.status == .finished {
                if file.canOpen {
                    icon("arrow.up.forward.square", L10n.pick("Открыть файл", "Open file")) {
                        if !file.available || !NSWorkspace.shared.open(file.file) { missing() }
                    }
                }
                icon("folder", L10n.pick("Показать в Finder", "Show in Finder")) {
                    guard file.available else { missing(); return }
                    NSWorkspace.shared.activateFileViewerSelecting([file.file])
                }
                icon("paperclip", L10n.pick("Добавить в черновик", "Add to draft")) {
                    use(file)
                }.disabled(recipient == nil).foregroundStyle(PanelDesign.tint)
            }
        }.padding(12).background(.primary.opacity(0.05), in: RoundedRectangle(cornerRadius: 12))
    }
    private func missing() { problem = L10n.pick("Файл перемещён или недоступен.", "File moved or unavailable.") }

    private func use(_ file: BrowserDownload) {
        guard file.available else { missing(); return }
        guard let id = recipient else { return }
        do {
            try app.useDownload(file.file, in: id, source: presentations)
            dismiss()
            if let panel, let tab = panel.tabs.first(where: {
                if case .conversation(let key) = $0.content { return id == key }; return false
            }) { panel.selectedID = tab.id }
            else if !app.allWorkspacePanels.contains(where: {
                if case .conversation(let key) = $0.selected?.content { return id == key }; return false
            }) { app.select(id) }
        } catch { problem = error.localizedDescription }
    }
}

extension AppModel {
    func useDownload(_ url: URL, in id: UUID, source: WorkspacePresentations? = nil) throws {
        guard canReceiveAttachments(for: id), !operationBusy, !privateBackupRestartRequired,
              !historyPersistence.blocksSubmission, !store.writeBlocked,
              let chat = conversations.first(where: { $0.id == id && !$0.archived }) else {
            throw NativeError.message(L10n.pick("Выберите доступный чат.", "Choose an available chat."))
        }
        if NativeAttachmentDrop.isImage(url) || NativeAttachmentDrop.isPDF(url) || ShowMeClip.isMedia(url)
            || (try? NativeAttachmentDrop.relativePath(url, workspace: chat.workspacePath)) != nil {
            if receiveAttachmentDrop([url], conversationID: id, in: source) { return }
        }
        // External text remains a visible draft. Never silently grant access to Downloads.
        if ["txt", "md", "log", "csv", "json"].contains(url.pathExtension.lowercased()),
           let data = try? ChatHistoryFiles.read(url, limit: 80_001), let body = String(data: data, encoding: .utf8),
           !body.contains("\0"), !body.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            let text = (chat.draft.isEmpty ? "" : chat.draft + "\n\n") + "«" + url.lastPathComponent + "»\n" + body
            if text.unicodeScalars.count <= 20_000 {
                setConversationDraft(text, id: id)
                flushDraft()
                if historyPersistence.blocksSubmission {
                    throw NativeError.message(L10n.pick("Текст в черновике. Сохранение недоступно.", "Draft changed. Saving is unavailable."))
                }
                return
            }
        }
        throw NativeError.message(L10n.pick("Выберите изображение, PDF, запись или короткий текст. Большие текстовые файлы сохраняйте в папку проекта.",
                                             "Choose an image, PDF, recording or short text. Save larger text files inside the project."))
    }
}
