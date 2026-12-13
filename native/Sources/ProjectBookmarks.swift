import SwiftUI

// An explicit preference, separate from transient visit history, restored
// layouts, chat archives and the model's context. No implicit network requests.
@MainActor
final class ProjectBookmarks: ObservableObject {
    struct Scope: Equatable {
        let key: String
        let title: String

        init(_ chat: Conversation) {
            if let root = chat.workspacePath {
                key = "project." + ChatHistoryFormat.hash(Data(root.utf8))
                title = (root as NSString).lastPathComponent
            } else {
                key = "chat." + chat.id.uuidString
                title = L10n.pick("Этот чат", "This chat")
            }
        }
    }
    struct Entry: Identifiable, Codable, Equatable {
        let url: URL
        var title: String
        var id: URL { url }
    }

    static let capacity = 100
    private let defaults: UserDefaults
    private let prefix: String
    @Published private(set) var revision: UInt = 0

    init(directory: URL, defaults: UserDefaults) {
        self.defaults = defaults
        prefix = NativeUIPreference.key("bookmarks", stateDirectory: directory) + "."
    }

    /// Query strings and fragments can contain credentials, private searches or
    /// temporary signatures. Preserve a YouTube video identifier, never its tracking data.
    static func address(_ url: URL?) -> URL? {
        guard let url, NativeBrowserURL.isWebURL(url), url.absoluteString.utf8.count <= 8192,
              var parts = URLComponents(url: url, resolvingAgainstBaseURL: false),
              let host = parts.host?.lowercased(), !host.isEmpty else { return nil }
        let video = ["www.youtube.com", "m.youtube.com", "youtube.com"].contains(host) && parts.path == "/watch"
            ? parts.queryItems?.first(where: { $0.name == "v" })?.value : nil
        parts.host = host
        parts.query = nil
        parts.fragment = nil
        if parts.path == "/" { parts.path = "" }
        if let video, video.range(of: #"^[a-zA-Z0-9_-]{11}\z"#, options: .regularExpression) != nil {
            parts.queryItems = [URLQueryItem(name: "v", value: video)]
        }
        guard let address = parts.url, address.absoluteString.utf8.count <= 2048 else { return nil }
        return address
    }

    private static func title(_ value: String, for url: URL) -> String {
        let text = String(value.prefix(160)).components(separatedBy: .controlCharacters)
            .joined(separator: " ").trimmingCharacters(in: .whitespacesAndNewlines)
        return text.isEmpty ? (url.host ?? url.absoluteString) : text
    }

    func entries(_ scope: Scope) -> [Entry] {
        guard let data = defaults.data(forKey: prefix + scope.key), data.count <= 512 * 1024,
              let items = try? JSONDecoder().decode([Entry].self, from: data) else { return [] }
        var seen = Set<URL>()
        return items.prefix(Self.capacity).compactMap { item in
            guard Self.address(item.url) == item.url, seen.insert(item.url).inserted else { return nil }
            return Entry(url: item.url, title: Self.title(item.title, for: item.url))
        }
    }

    @discardableResult
    func save(_ url: URL, title: String, in scope: Scope) -> Bool {
        guard let url = Self.address(url) else { return false }
        var list = entries(scope)
        let item = Entry(url: url, title: Self.title(title, for: url))
        if let i = list.firstIndex(where: { $0.url == url }) { list[i] = item }
        else if list.count < Self.capacity { list.insert(item, at: 0) }
        else { return false }
        return store(list, in: scope)
    }

    @discardableResult
    func remove(_ item: Entry, in scope: Scope) -> Bool {
        let list = entries(scope).filter { $0.id != item.id }
        return store(list, in: scope)
    }

    private func store(_ items: [Entry], in scope: Scope) -> Bool {
        let key = prefix + scope.key
        if items.isEmpty { defaults.removeObject(forKey: key) }
        else {
            guard let data = try? JSONEncoder().encode(items), data.count <= 512 * 1024 else { return false }
            defaults.set(data, forKey: key)
        }
        guard entries(scope) == items else { return false }
        revision &+= 1
        return true
    }
}

struct BookmarkButton: View {
    @ObservedObject var store: ProjectBookmarks
    let scope: ProjectBookmarks.Scope
    let address: URL?
    let action: () -> Void
    var body: some View {
        let current = ProjectBookmarks.address(address)
        let marked = current != nil && store.entries(scope).contains { $0.url == current }
        let label = L10n.pick("Закладки · ", "Bookmarks · ") + scope.title
        Button(action: action) {
            Image(systemName: marked ? "star.fill" : "star")
                .foregroundStyle(marked ? PanelDesign.tint : Color.secondary)
        }.help(label).accessibilityLabel(label)
    }
}

struct BookmarkShelf: View {
    @ObservedObject var store: ProjectBookmarks
    let scope: ProjectBookmarks.Scope
    let page: URL?
    let title: String
    let open: (URL) -> Void
    let close: () -> Void
    @State private var editing: URL?
    @State private var name = ""
    @State private var failed = false
    @State private var shelfHeight: CGFloat = 120
    @FocusState private var focused: Bool

    var body: some View {
        let items = store.entries(scope)
        let address = ProjectBookmarks.address(page)
        ScrollView {
            VStack(alignment: .leading, spacing: 6) {
                HStack {
                    Image(systemName: "star.fill").foregroundStyle(PanelDesign.tint)
                    Text(L10n.pick("Закладки", "Bookmarks")).fontWeight(.semibold)
                    Text(scope.title).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
                    Spacer(minLength: 2)
                    Button(action: close) { Image(systemName: "xmark") }.accessibilityLabel(L10n.pick("Закрыть", "Close"))
                }.font(.system(size: 13))
                if let address, !items.contains(where: { $0.url == address }) {
                    Button {
                        failed = !store.save(address, title: title, in: scope)
                    } label: {
                        Label(L10n.pick("Добавить эту страницу", "Bookmark this page"), systemImage: "plus")
                            .frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 3).contentShape(Rectangle())
                    }.foregroundStyle(PanelDesign.tint).disabled(items.count >= ProjectBookmarks.capacity)
                    if items.count >= ProjectBookmarks.capacity {
                        Text(L10n.pick("Сохранено 100 закладок. Удалите одну, чтобы добавить новую.",
                                       "100 bookmarks saved. Remove one to add another.")).font(.caption)
                    } else {
                        Text(verbatim: address.absoluteString).font(.caption).foregroundStyle(.secondary)
                            .lineLimit(2).truncationMode(.middle).help(address.absoluteString)
                    }
                } else if page != nil && address == nil {
                    Text(L10n.pick("Этот адрес нельзя сохранить.", "This address can’t be saved.")).font(.caption)
                }
                if failed { Text(L10n.pick("Не удалось сохранить изменения.", "Could not save changes.")).foregroundStyle(.orange) }
                if !items.isEmpty { Divider() }
                if items.isEmpty && address == nil {
                    Text(L10n.pick("Откройте сайт и добавьте первую закладку.", "Open a site to add your first bookmark."))
                        .foregroundStyle(.secondary).padding(.vertical, 6)
                }
                ForEach(items) { item in row(item, marked: address == item.url) }
            }.font(.system(size: 12.5)).padding(12).buttonStyle(.nativeHover(minSize: 23))
                .onGeometryChange(for: CGFloat.self) { ceil($0.size.height) } action: { shelfHeight = $0 }
        }.scrollBounceBehavior(.basedOnSize)
            .frame(maxWidth: 390, maxHeight: min(380, shelfHeight))
            .background(NativeTheme.canvas, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(PanelDesign.border))
            .shadow(color: .black.opacity(0.18), radius: 12, y: 4)
            .padding(.horizontal, 9).padding(.top, 3)
            .onExitCommand { if editing != nil { editing = nil } else { close() } }
    }

    @ViewBuilder private func row(_ item: ProjectBookmarks.Entry, marked: Bool) -> some View {
        HStack(spacing: 4) {
            if editing == item.url {
                TextField(L10n.pick("Название", "Name"), text: $name)
                    .focused($focused).workspaceChromeField($focused)
                    .onSubmit { rename(item) }
                Button { rename(item) } label: { Image(systemName: "checkmark") }
                    .accessibilityLabel(L10n.pick("Сохранить", "Save"))
                Button { editing = nil } label: { Image(systemName: "xmark") }
                    .accessibilityLabel(L10n.pick("Отмена", "Cancel"))
            } else {
                Button { open(item.url) } label: {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(verbatim: item.title).lineLimit(1).foregroundStyle(marked ? PanelDesign.tint : .primary)
                        Text(verbatim: item.url.absoluteString).lineLimit(1).truncationMode(.middle).font(.caption).foregroundStyle(.secondary)
                    }.frame(maxWidth: .infinity, alignment: .leading).contentShape(Rectangle())
                }.help(item.url.absoluteString)
                Button { editing = item.url; name = item.title; focused = true } label: { Image(systemName: "pencil") }
                    .accessibilityLabel(L10n.pick("Переименовать", "Rename"))
                Button { failed = !store.remove(item, in: scope) } label: { Image(systemName: "trash") }
                    .accessibilityLabel(L10n.pick("Удалить закладку", "Remove bookmark"))
            }
        }.frame(minHeight: 38)
    }

    private func rename(_ item: ProjectBookmarks.Entry) {
        guard store.entries(scope).contains(where: { $0.id == item.id }) else { editing = nil; return }
        failed = !store.save(item.url, title: name, in: scope)
        if !failed { editing = nil }
    }
}
