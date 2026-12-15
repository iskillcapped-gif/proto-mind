import AppKit
import SwiftUI

/// Directory events catch atomic replace. The file source catches in-place saves.
/// Both are released on tab change and only the workspace reader reopens content.
@MainActor
final class PreviewRefresh: ObservableObject {
    private var sources: [DispatchSourceFileSystemObject] = []
    private var pending: Task<Void, Never>?
    private var generation = UUID()
    @Published var warning = ""
    @Published var comparison: JSONValue?
    @Published var changedAttachment = false

    func stop() {
        generation = UUID()
        pending?.cancel(); pending = nil
        for source in sources { source.cancel() }
        sources.removeAll()
    }

    func watch(_ file: WorkspaceTextPreview, panel: WorkspacePanelModel, app: AppModel) {
        stop()
        let request = generation
        let parent = file.url.deletingLastPathComponent()
        for url in [parent, file.url] {
            let fd = open(url.path, O_EVTONLY | O_NOFOLLOW | O_CLOEXEC)
            guard fd >= 0 else { continue }
            let source = DispatchSource.makeFileSystemObjectSource(fileDescriptor: fd, eventMask: [.delete, .rename, .write, .revoke, .extend], queue: .main)
            source.setCancelHandler { Darwin.close(fd) }
            source.setEventHandler { [weak self, weak app, weak panel] in
                guard let self, let panel, let app, self.generation == request else { return }
                self.schedule(file, panel: panel, app: app)
            }
            sources.append(source)
            source.resume()
        }
        schedule(file, panel: panel, app: app)
    }

    private func schedule(_ file: WorkspaceTextPreview, panel: WorkspacePanelModel, app: AppModel) {
        pending?.cancel()
        let request = generation
        pending = Task { [weak self, weak app, weak panel] in
            do {
                try await Task.sleep(for: .milliseconds(280))
                guard let panel, let app, panel.visible, !app.privateBackupRestartRequired,
                      app.conversations.contains(where: { $0.id == file.conversationID && $0.workspacePath == file.root }) else { return }
                let update = try await app.serviceClient.request("workspace_file_update", [
                    "workspace_root": .string(file.root), "path": .string(file.path), "sha256": file.value["sha256"],
                    "preview": file.value["preview"], "truncated": file.value["truncated"]
                ])
                try Task.checkCancellation()
                guard let self, self.generation == request, panel.visible,
                      let owner = app.conversations.first(where: { $0.id == file.conversationID && $0.workspacePath == file.root }) else { return }
                self.warning = ""
                guard update["changed"].flag else { return }
                let next = try NativeDroppedFile(update["file"], path: file.path)
                let attached = owner.pendingFiles.contains { $0["path"].text == file.path && $0["sha256"] != next.value["sha256"] }
                guard panel.replaceCurrentPreview(file, with: next.value) else { return }
                self.comparison = update
                self.changedAttachment = attached
                if app.selectedID == owner.id && app.filePreview["path"].text == file.path && app.filePreview["sha256"] == file.value["sha256"] {
                    app.filePreview = next.value
                }
            } catch {
                if !Task.isCancelled, self?.generation == request {
                    self?.warning = L10n.pick("Не удалось перечитать файл. Оставлен старый просмотр.", "Could not reload. Showing the previous preview.")
                }
            }
        }
    }
}

struct PreviewComparison: View {
    let update: JSONValue
    @WorkspaceDismiss private var close
    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            HStack {
                PanelHeading(title: L10n.pick("Изменения в просмотре", "Preview changes"), symbol: "arrow.left.arrow.right", compact: true)
                Spacer()
                Button(action: close) { Image(systemName: "xmark") }.buttonStyle(.nativeHover)
            }
            Text(update["file"]["path"].text).lineLimit(1).truncationMode(.middle)
            if update["partial"].flag { Text(L10n.pick("Сравнение первых фрагментов", "Partial comparison")).foregroundStyle(.secondary) }
            ScrollView([.horizontal, .vertical]) {
                Text(verbatim: update["patch"].text.isEmpty ? L10n.pick("Байты изменились, видимый текст совпадает.", "File bytes changed. The preview text is identical.") : update["patch"].text)
                    .font(NativeTheme.codeFont).textSelection(.enabled)
            }.frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        }.padding(18).workspacePageSize(width: 650, height: 500)
    }
}
