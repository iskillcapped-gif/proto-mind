import Foundation

extension NativeChecks {
    static func comparisonReceipt(patch: String, aggregate: Bool = true) -> JSONValue {
        let file = "Sources/Workspace.swift"
        let row: JSONValue = .object(["id": .string("tool"), "kind": .string("fileChange"), "status": .string("completed"),
                                     "diff_preview": .string(patch), "paths": .array([.string(file)])])
        return .object(["status": .string("completed"), "items": .array([row]),
                        "file_comparisons": aggregate ? .array([.object(["path": .string(file), "patch": .string(patch)])]) : .null])
    }

    static var galleryPatch: String {
        """
        @@ -12,6 +12,7 @@
         struct Workspace {
             let name: String
        -    let size = 320
        +    let width = 420
        +    let height = 680

        -    var title: String { "Project" }
        +    var title: String { name }
         }
        @@ -30,3 +31,4 @@
         func restore() {
        -    open()
        +    restoreWindowFrame()
        +    showExistingTabs()
         }
        """.replacingOccurrences(of: "\n\n", with: "\n \n")
    }

    static func fileComparisons() throws {
        let file = "Sources/Workspace.swift"
        let example = FileComparison(path: file, receipt: comparisonReceipt(patch: galleryPatch))
        let rows = example.sections.first?.rows ?? []
        try check(example.aggregate && !example.partial && rows.count == 12 && rows[2].before?.number == 14
                  && rows[2].after?.text == "    let width = 420" && rows[3].before == nil
                  && rows[7].gap && rows.last?.after?.number == 34, "Two unified hunks align replacements, insertions and original line numbers")
        let multi = """
        @@ -7,1 +7,1 @@
        --- source
        +++ source
        """
        let one = FileComparison(path: file, receipt: comparisonReceipt(patch: multi, aggregate: false))
        try check(!one.aggregate && !one.partial && one.sections.first?.rows.first?.after?.text == "++ source",
                  "Content that looks like a Git file header remains source text inside a hunk")
        let a = "@@ -1 +1 @@\n-чужой\n+🚀", b = "@@ -1 +1 @@\n-before\n+after"
        let offset = a.utf8.count + 1
        func item(_ id: String, status: String = "completed", start: Int? = nil, mark: Bool = false) -> JSONValue {
            var row: [String: JSONValue] = ["id": .string(id), "status": .string(status), "kind": .string("fileChange"),
                                             "paths": .array([.string("A"), .string("B")]), "diff_preview": .string(a + "\n" + b)]
            if let start {
                row["diff_parts"] = .array([.object(["path": .string("B"), "offset": .number(Double(start)),
                                                     "bytes": .number(Double(b.utf8.count)), "partial": .bool(mark)])])
            }
            return .object(row)
        }
        func receipt(_ rows: [JSONValue], aggregate: Bool = false) -> JSONValue {
            .object(["status": .string("interrupted"), "items": .array(rows),
                     "file_comparisons": aggregate ? .array([.object(["path": .string("B"), "patch": .string(b)])]) : .null])
        }
        let items = [item("x", status: "inProgress"), item("x", start: offset), item("y", start: offset, mark: true),
                     item("z", start: offset), item("z", status: "failed")]
        let steps = FileComparison(path: "B", receipt: receipt(items))
        try check(steps.partial && steps.sections.count == 2 && steps.sections.first?.rows.first?.before?.text == "before"
                  && steps.sections.last?.id == 2, "Per-edit comparison uses UTF-8 ranges, skips failed updates and flags incomplete previews")
        try check(FileComparison(path: "A", receipt: receipt(items)).sections.isEmpty
                  && FileComparison(path: "B", receipt: receipt([item("old")])).sections.isEmpty
                  && FileComparison(path: "B", receipt: receipt([item("bad", start: -1), item("bad2", start: Int.max)])).sections.isEmpty,
                  "Legacy multi-file edits and invalid ranges never borrow a neighbour's patch")
        let result = FileComparison(path: "B", receipt: receipt(items, aggregate: true))
        try check(result.aggregate && !result.partial && result.sections.count == 1 && result.editCount == 2,
                  "A recorded whole-turn comparison wins over intermediate previews")
        try check(FileComparison(path: "unknown", receipt: receipt(items, aggregate: true)).sections.isEmpty,
                  "Only completed tool paths may display a comparison")
        let fragment = FileComparison(path: file, receipt: comparisonReceipt(patch: "@@ -1,2 +1,3 @@\n-old\n+new\n[preview truncated]"))
        try check(fragment.partial && fragment.sections.first?.rows.first?.after?.text == "new",
                  "Truncated hunks are labelled and the preview marker is not a line of code")
        let legacy = FileComparison(path: file, receipt: comparisonReceipt(patch: "-earlier\n+later", aggregate: false))
        try check(legacy.partial && legacy.sections.first?.rows.first?.before?.number == nil,
                  "Old replacements without hunk coordinates never imply original line numbers")
        let long = "@@ -0,0 +1,3000 @@\n" + String(repeating: "+new\n", count: 3000)
        let capped = FileComparison(path: file, receipt: comparisonReceipt(patch: long))
        try check(capped.partial && capped.sections.first?.rows.count == 2000, "A large comparison stays bounded and signals the omitted tail")
    }
}
