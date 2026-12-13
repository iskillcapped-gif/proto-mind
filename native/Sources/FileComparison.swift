import Foundation

/// A read-only comparison of recorded edits. Opening this view never reads
/// today's file, consults HEAD, or starts a provider request.
struct FileComparison: Identifiable {
    struct Line: Equatable {
        let number: Int?
        let text: String
    }
    struct Row {
        var before: Line?
        var after: Line?
        var context = false
        var gap = false
    }
    struct Section: Identifiable {
        let id: Int
        let rows: [Row]
    }

    let id = UUID()
    let path: String
    let title: String
    private(set) var sections: [Section] = []
    private(set) var aggregate = false
    private(set) var partial = false
    private(set) var editCount = 0

    init(path: String, receipt: JSONValue) {
        self.path = path
        title = CompletedFileChangesView.displayPath(path, root: receipt["workspace_root"].text)
        guard ["completed", "failed", "interrupted"].contains(receipt["status"].text) else { return }
        let edits = CompletedFileChanges.completedEdits(receipt).filter {
            CompletedFileChanges.changes($0).contains { $0["path"].text == path }
        }
        editCount = edits.count
        guard !edits.isEmpty else { return }
        let combined = receipt["file_comparisons"].items.filter { $0["path"].text == path }
        var remaining = 2_000
        if combined.count == 1, let item = combined.first, item["patch"].text.hasPrefix("@@ "),
           let section = Self.parse(item["patch"].text, step: 1, remaining: &remaining, partial: &partial) {
            sections = [section]
            aggregate = true
            partial = partial || item["partial"].flag
            return
        }

        partial = receipt["items_truncated"].flag && !receipt["file_changes_complete"].flag
        for (index, item) in edits.enumerated() {
            guard remaining > 0 else { partial = true; break }
            guard let patch = Self.patch(item, path: path, partial: &partial),
                  let section = Self.parse(patch, step: index + 1, remaining: &remaining, partial: &partial) else {
                partial = true
                continue
            }
            sections.append(section)
        }
    }

    private static func patch(_ item: JSONValue, path: String, partial: inout Bool) -> String? {
        let preview = item["diff_preview"].text
        guard !preview.isEmpty, preview.utf8.count <= 16_384 else { return nil }
        if !item["diff_parts"].isNull {
            let parts = item["diff_parts"].items.filter { $0["path"].text == path }
            guard parts.count == 1, let part = parts.first,
                  case .number(let offset) = part["offset"], case .number(let length) = part["bytes"],
                  let start = Int(exactly: offset), let count = Int(exactly: length) else { return nil }
            let bytes = Array(preview.utf8)
            guard start >= 0, count > 0, start <= bytes.count, count <= bytes.count - start,
                  let text = String(bytes: bytes[start..<(start + count)], encoding: .utf8) else { return nil }
            partial = partial || part["partial"].flag
            let kind = part["kind"].text
            if (kind == "add" || kind == "delete") && !text.hasPrefix("@@ ") && !text.hasPrefix("diff --git ") {
                let prefix = kind == "add" ? "+" : "-"
                let lines = text.split(separator: "\n", omittingEmptySubsequences: false)
                let body = lines.prefix(lines.count - (text.hasSuffix("\n") ? 1 : 0))
                let header = kind == "add" ? "@@ -0,0 +1,\(body.count) @@" : "@@ -1,\(body.count) +0,0 @@"
                return header + "\n" + body.map { prefix + $0 }.joined(separator: "\n")
            }
            return text
        }
        // Pre-index multi-file previews contain no reliable boundaries.
        guard CompletedFileChanges.changes(item).count == 1, item["change_count"].integer <= 1,
              !item["file_changes_truncated"].flag else { return nil }
        if !item["tool"].text.isEmpty, preview.hasPrefix("+ ") || preview.hasPrefix("- ") {
            // Legacy Claude previews contain the requested replacement only.
            partial = true
            return preview.split(separator: "\n", omittingEmptySubsequences: false).map { line -> String in
                guard line.hasPrefix("- ") || line.hasPrefix("+ ") else { return String(line) }
                return String(line.prefix(1)) + line.dropFirst(2)
            }.joined(separator: "\n")
        }
        return preview
    }

    private static func range(_ field: Substring, sign: Character) -> (Int, Int)? {
        guard field.first == sign else { return nil }
        let parts = field.dropFirst().split(separator: ",", omittingEmptySubsequences: false)
        guard (1...2).contains(parts.count), let start = Int(parts[0]), (0...999_999_999).contains(start),
              let length = parts.count == 1 ? 1 : Int(parts[1]), (0...9_999_999).contains(length) else { return nil }
        return (start, length)
    }

    private static func parse(_ patch: String, step: Int, remaining: inout Int, partial: inout Bool) -> Section? {
        guard patch.utf8.count <= 52_000, !patch.contains("\0") else { return nil }
        let lines = patch.split(separator: "\n", omittingEmptySubsequences: false)
        let hasHeader = lines.contains { $0.hasPrefix("@@ ") }
        var old = 0, new = 0, oldLeft = 0, newLeft = 0
        var rows: [Row] = [], removed: [Line] = [], inserted: [Line] = []
        var begun = false, changed = false
        func flush() {
            for i in 0..<max(removed.count, inserted.count) {
                rows.append(Row(before: i < removed.count ? removed[i] : nil, after: i < inserted.count ? inserted[i] : nil))
            }
            removed.removeAll(keepingCapacity: true)
            inserted.removeAll(keepingCapacity: true)
        }
        for (index, line) in lines.enumerated() {
            if line.isEmpty && index == lines.count - 1 { continue }
            if line == "[preview truncated]" { partial = true; break }
            if line == "\\ No newline at end of file" { continue }
            guard remaining > 0 else { partial = true; break }
            if line.hasPrefix("@@ ") {
                guard oldLeft == 0, newLeft == 0 else { partial = true; break }
                let fields = line.split(separator: " ", maxSplits: 4)
                guard fields.count >= 4, fields[3] == "@@",
                      let a = range(fields[1], sign: "-"), let b = range(fields[2], sign: "+") else {
                    partial = true
                    break
                }
                flush()
                if begun { rows.append(Row(gap: true)) }
                (old, oldLeft) = a
                (new, newLeft) = b
                begun = true
                continue
            }
            if hasHeader && !begun { continue }
            if !hasHeader {
                guard !line.hasPrefix("--- "), !line.hasPrefix("+++ ") else { return nil }
                partial = true
            }
            let text = String(line.dropFirst())
            switch line.first {
            case "-" where !hasHeader || oldLeft > 0:
                removed.append(Line(number: hasHeader ? old : nil, text: text))
                old += 1; oldLeft -= 1; changed = true
            case "+" where !hasHeader || newLeft > 0:
                inserted.append(Line(number: hasHeader ? new : nil, text: text))
                new += 1; newLeft -= 1; changed = true
            case " " where oldLeft > 0 && newLeft > 0:
                flush()
                rows.append(Row(before: Line(number: old, text: text), after: Line(number: new, text: text), context: true))
                old += 1; new += 1; oldLeft -= 1; newLeft -= 1
            default:
                return nil
            }
            remaining -= 1
        }
        if oldLeft != 0 || newLeft != 0 { partial = true }
        flush()
        return changed ? Section(id: step, rows: rows) : nil
    }
}
