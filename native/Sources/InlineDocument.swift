import Foundation

/// A hint on a completed Markdown block only. The transcript remains plain text.
/// Never use a project file, user attachment or a browser URL as the container.
struct InlineDocument: Hashable {
    static let maxBytes = 192 * 1024
    let title: String
    let source: String

    static func requested(in info: String) -> Bool {
        let tag = info.split(maxSplits: 1, whereSeparator: \.isWhitespace).first?.lowercased()
        return tag == "pm-app" || tag == "interactive"
    }

    static func parse(info: String, source: String) -> Self? {
        guard !source.isEmpty, source.utf8.count <= maxBytes, !source.contains("\0") else { return nil }
        let content = source.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !content.isEmpty else { return nil }
        let parts = info.split(maxSplits: 1, whereSeparator: \.isWhitespace)
        let tag = parts.first?.lowercased() ?? ""
        let prefix = content.prefix(256).lowercased()
        let document = prefix.hasPrefix("<!doctype html") || prefix.hasPrefix("<html")
        switch tag {
        case "html", "htm":
            guard document || (prefix.hasPrefix("<") && content.range(of: "<script", options: .caseInsensitive) != nil) else { return nil }
        case "": guard document else { return nil }
        default: guard requested(in: info) else { return nil }
        }
        var name = parts.count == 2 ? String(parts[1]) : ""
        if name.isEmpty {
            let head = source.prefix(4096)
            if let start = head.range(of: "<title>", options: .caseInsensitive)?.upperBound,
               let end = head[start...].range(of: "</title>", options: .caseInsensitive)?.lowerBound {
                name = String(head[start..<end])
            }
        }
        let label = name.unicodeScalars.filter {
            !CharacterSet.controlCharacters.contains($0) && !$0.properties.isBidiControl
        }
        return Self(title: String(String(label).trimmingCharacters(in: .whitespacesAndNewlines).prefix(64)), source: source)
    }

    private static func resource(_ name: String) -> String? {
        guard let url = Bundle.main.url(forResource: name, withExtension: "html") else { return nil }
        return try? String(contentsOf: url, encoding: .utf8)
    }

    private static let template = resource("inline_app")
    private static let demo = resource("interactive_demo")

    static func example(language: String) -> Self? {
        guard let demo else { return nil }
        return Self(title: "Wave Lab", source: demo.replacingOccurrences(of: "__PM_LANG__", with: language == "ru" ? "ru" : "en"))
    }

    func isolatedHTML() -> String? {
        guard source.utf8.count <= Self.maxBytes, let template = Self.template,
              template.contains("__PM_SOURCE_B64__") else { return nil }
        return template.replacingOccurrences(of: "__PM_SOURCE_B64__", with: Data(source.utf8).base64EncodedString())
    }
}
