import Foundation
import Combine

/// A file list belongs to one panel. Opening a preview does not discard its
/// directory or filter. A different chat or root must never inherit either.
@MainActor
final class WorkspaceFileBrowser: ObservableObject {
    struct Location: Equatable {
        let conversationID: UUID
        let root: String

        init?(_ conversation: Conversation?) {
            guard let conversation, let root = conversation.workspacePath else { return nil }
            self.conversationID = conversation.id
            self.root = root
        }
    }

    @Published private(set) var location: Location?
    @Published private(set) var listing: JSONValue = .null
    @Published private(set) var error: String?
    @Published private(set) var loading = false
    @Published var filter = "" { didSet { if filter != oldValue { searchResult = nil; searchTicket = nil } } }
    @Published private(set) var searchResult: JSONValue?
    private var searchTicket: UUID?
    private var requestID: UUID?
    var directory: String {
        let raw = listing["directory"].text
        return raw == "." ? "" : raw
    }
    var entries: [JSONValue] {
        if let searchResult { return searchResult["entries"].items }
        return listing["entries"].items.filter {
            var chars = $0["name"].text.lowercased().makeIterator()
            for c in filter.lowercased() {
                while true {
                    guard let next = chars.next() else { return false }
                    if next == c { break }
                }
            }
            return true
        }
    }

    func search(_ client: BridgeClient, location source: Location) async {
        let query = filter.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !query.isEmpty, source == location, query.unicodeScalars.count <= 160 else { return }
        let ticket = UUID(), path = directory
        searchTicket = ticket
        do {
            try await Task.sleep(for: .milliseconds(230))
            let result = try await client.request("workspace_search", ["workspace_root": .string(source.root),
                "path": .string(path), "query": .string(query)])
            guard !Task.isCancelled, ticket == searchTicket, source == location,
                  path == directory, result["root"].text == source.root, result["query"].text == query,
                  result["directory"].text == (path.isEmpty ? "." : path) else { return }
            searchResult = result
        } catch {
            if !Task.isCancelled && searchTicket == ticket { self.error = error.localizedDescription }
        }
    }

    func reset(_ next: Location? = nil) {
        searchTicket = nil; searchResult = nil
        requestID = nil
        location = next
        loading = false
        error = nil
        filter = ""
        listing = .null
    }

    func load(_ origin: Location, path: String? = nil,
              current: () -> Bool, read: (String) async throws -> JSONValue) async {
        guard current() else { return }
        if origin != location { reset(origin) }
        let id = UUID(), next = path ?? directory
        requestID = id
        error = nil
        loading = true
        defer { if requestID == id { requestID = nil; loading = false } }
        do {
            let result = try await read(next)
            guard requestID == id, current(), !Task.isCancelled else { return }
            guard result["root"].text == origin.root, result["directory"].text == (next.isEmpty ? "." : next) else {
                throw NativeError.message(L10n.pick("Ответ относится к другой папке.", "The response is for a different folder."))
            }
            if directory != next { filter = "" }
            listing = result
        } catch {
            if requestID == id, current(), !Task.isCancelled { self.error = error.localizedDescription }
        }
    }
}

extension AppModel {
    func filesConversation(in panel: WorkspacePanelModel) -> Conversation? {
        let id = panel.filesChatID ?? selectedID
        return conversations.first { $0.id == id }
    }

    func refreshWorkspace(in panel: WorkspacePanelModel, path: String? = nil) async {
        guard let origin = WorkspaceFileBrowser.Location(filesConversation(in: panel)) else {
            panel.files.reset()
            return
        }
        await panel.files.load(origin, path: path, current: {
            WorkspaceFileBrowser.Location(self.filesConversation(in: panel)) == origin
        }) { directory in
            try await self.serviceClient.request("workspace_list", [
                "workspace_root": .string(origin.root), "path": .string(directory)
            ])
        }
    }

    func openWorkspaceEntry(_ entry: JSONValue, in targetPanel: WorkspacePanelModel? = nil,
                            origin: WorkspaceFileBrowser.Location? = nil) async {
        let panel = targetPanel ?? workspacePanel
        guard let chat = filesConversation(in: panel), let root = chat.workspacePath else { return }
        if let origin {
            guard panel.visible, panel.selectedID == nil, panel.filesSelected,
                  origin == WorkspaceFileBrowser.Location(chat), panel.files.location == origin else { return }
        }
        if entry["directory"].flag {
            panel.fileOpenID = nil
            await refreshWorkspace(in: panel, path: entry["path"].text)
            return
        }
        await openWorkspaceFile(URL(fileURLWithPath: root).appendingPathComponent(entry["path"].text),
                                from: chat, in: panel, requiresSelection: panel.filesChatID == nil)
    }
}
