import SwiftUI

/// This index lives for one PM process, shared by its browser panels. Keep only
/// origins, never page titles, paths, search terms, sign-in tokens or cookies.
@MainActor
final class BrowserSites {
    private(set) var recent: [URL] = []
    static let capacity = 40

    func visited(_ page: URL) {
        guard NativeBrowserURL.isWebURL(page), var parts = URLComponents(url: page, resolvingAgainstBaseURL: false),
              let host = parts.host, host.utf8.count <= 253 else { return }
        parts.host = host.lowercased()
        parts.path = ""; parts.query = nil; parts.fragment = nil
        guard let origin = parts.url else { return }
        recent.removeAll { $0 == origin }
        recent.insert(origin, at: 0)
        if recent.count > Self.capacity { recent.removeLast() }
    }

    func clear() { recent.removeAll() }
}

struct BrowserSuggestion: Identifiable, Equatable {
    enum Kind { case typed, recent, shortcut, search, bookmark }
    let url: URL
    let label: String
    let kind: Kind
    var id: URL { url }
    var icon: String {
        switch kind {
        case .bookmark: return "star.fill"
        case .typed: return "arrow.right"
        case .search: return "magnifyingglass"
        case .recent: return "clock"
        case .shortcut: return "globe"
        }
    }

    private static let shortcuts = ["github.com", "chatgpt.com", "openai.com", "claude.ai",
                                    "youtube.com", "google.com", "wikipedia.org", "virencore.com"]
        .compactMap { URL(string: "https://" + $0) }

    /// No network autocomplete. Construct an explicit search row only for plain
    /// words. A malformed URL, file path or credential is never reinterpreted as a query.
    static func options(for input: String, recent: [URL], bookmarks: [ProjectBookmarks.Entry] = []) -> [Self] {
        let raw = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard raw.utf8.count <= 8192, !raw.unicodeScalars.contains(where: CharacterSet.controlCharacters.contains) else { return [] }
        let lower = raw.lowercased()
        var term = lower
        for prefix in ["https://", "http://", "www."] where term.hasPrefix(prefix) { term.removeFirst(prefix.count) }
        var rows: [Self] = []
        let hostLike = raw.contains(".") || raw.contains(":") || raw.contains("/") || lower == "localhost" || raw.contains("?")
        if hostLike, let url = try? NativeBrowserURL.parse(raw) {
            rows.append(Self(url: url, label: raw, kind: .typed))
        }
        if !term.isEmpty || raw.isEmpty {
            for entry in bookmarks where rows.count < 5 {
                guard term.isEmpty || entry.title.localizedCaseInsensitiveContains(term)
                        || entry.url.absoluteString.lowercased().contains(term),
                      !lower.hasPrefix("http://") || entry.url.scheme == "http",
                      !lower.hasPrefix("https://") || entry.url.scheme == "https",
                      !rows.contains(where: { $0.url == entry.url }) else { continue }
                rows.append(Self(url: entry.url, label: entry.title + " · " + (entry.url.host ?? ""), kind: .bookmark))
            }
            for (kind, sites) in [(Kind.recent, recent), (.shortcut, raw.isEmpty ? [] : shortcuts)] {
                for url in sites {
                    guard rows.count < 5, let host = url.host?.lowercased(),
                          term.isEmpty || host.hasPrefix(term) || host.hasPrefix("www." + term)
                            || (!hostLike && host.contains(term)),
                          !lower.hasPrefix("http://") || url.scheme == "http",
                          !lower.hasPrefix("https://") || url.scheme == "https",
                          !rows.contains(where: { $0.url == url }) else { continue }
                    let label = url.scheme == "https" ? String(url.absoluteString.dropFirst(8)) : url.absoluteString
                    rows.append(Self(url: url, label: label, kind: kind))
                }
            }
        }
        let plain = !raw.isEmpty && raw.count <= 256 && raw.allSatisfy { $0.isLetter || $0.isNumber || " -'".contains($0) }
        if plain && !hostLike {
            var search = URLComponents(string: "https://duckduckgo.com/")!
            search.queryItems = [URLQueryItem(name: "q", value: raw)]
            if let url = search.url {
                rows.append(Self(url: url, label: L10n.pick("Искать в DuckDuckGo · ", "Search DuckDuckGo · ") + raw, kind: .search))
            }
        }
        return rows
    }

    static func move(_ index: Int?, by step: Int, count: Int) -> Int? {
        guard count > 0 else { return nil }
        return ((index ?? (step < 0 ? 0 : -1)) + step + count) % count
    }
}

struct BrowserSuggestionsView: View {
    let rows: [BrowserSuggestion]
    let selection: Int?
    let choose: (BrowserSuggestion) -> Void
    let clear: () -> Void

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                VStack(spacing: 2) {
                    ForEach(Array(rows.enumerated()), id: \.element.id) { i, row in
                        Button { choose(row) } label: {
                            HStack(spacing: 10) {
                                Image(systemName: row.icon).foregroundStyle(PanelDesign.tint)
                                    .frame(width: 16).accessibilityHidden(true)
                                Text(verbatim: row.label).lineLimit(1).truncationMode(.middle)
                                Spacer(minLength: 0)
                                if i == selection { Image(systemName: "return").font(.caption).foregroundStyle(.secondary) }
                            }.font(.system(size: 13)).padding(.horizontal, 10).frame(minHeight: 32)
                                .background(selection == i ? PanelDesign.tint.opacity(0.15) : .clear, in: RoundedRectangle(cornerRadius: 7))
                                .contentShape(Rectangle())
                        }.buttonStyle(.nativeHover).id(i)
                            .accessibilityAddTraits(selection == i ? .isSelected : [])
                    }
                    if rows.contains(where: { $0.kind == .recent }) {
                        Divider().padding(.horizontal, 6)
                        Button(L10n.pick("Очистить недавние сайты", "Clear recent sites"), action: clear)
                            .font(.caption).buttonStyle(.plain).foregroundStyle(.secondary).frame(height: 24).nativeButtonPointer()
                    }
                }.padding(5)
            }.scrollBounceBehavior(.basedOnSize)
                .frame(maxHeight: CGFloat(rows.count * 34 + (rows.contains { $0.kind == .recent } ? 39 : 10)))
                .background(NativeTheme.canvas, in: RoundedRectangle(cornerRadius: 12))
                .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(PanelDesign.border))
                .shadow(color: .black.opacity(0.16), radius: 10, y: 4)
                .onChange(of: selection) { _, value in if let value { proxy.scrollTo(value) } }
        }.padding(.horizontal, 10).padding(.top, 3).frame(maxWidth: 570, alignment: .top)
    }
}
