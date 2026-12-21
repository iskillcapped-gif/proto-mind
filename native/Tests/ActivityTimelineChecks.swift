import AppKit
import SwiftUI

extension NativeChecks {
    @MainActor
    static func activityTimelineChecks(_ app: AppModel) async throws {
        func tool(_ id: String) -> JSONValue {
            .object(["kind": .string("tool"), "id": .string("tool:" + id), "tool_id": .string(id),
                     "tool_kind": .string("commandExecution"), "status": .string("completed")])
        }
        func log(_ entries: [JSONValue], id: String = "sample") -> JSONValue {
            .object(["id": .string(id), "schema": .string("proto_mind.native_work_log.v1"),
                     "public_only": .bool(true), "entries": .array(entries), "status": .string("running")])
        }
        let first: JSONValue = .object(["id": .string("commentary:start"), "kind": .string("commentary"),
            "text": .string("Проверю, где редактор передаёт управление панели кнопок.")])
        let before = [first, tool("1"), tool("2")]
        let submitted = TaskUpdateAnchor(log: log(before), streaming: false)
        var change = TaskUpdate(text: "И проверь ещё узкое боковое окно 😌", state: .sending, anchor: submitted)
        let other = TaskUpdate(text: "Оставь размер кнопок прежним", state: .accepted, anchor: submitted)
        let after = before + [tool("3")]
        let final = TaskUpdate(text: "Теперь остановись", state: .unknown, anchor: TaskUpdateAnchor(log: log(after), streaming: false))
        let all = [change, other, final]
        let sections = WorkTimelinePresentation.sections(after, updates: all)
        try check(sections.map { $0.entries.count } == [1, 2, 0, 0, 1, 0] && sections.compactMap(\.update) == all,
                  "A correction splits adjacent tools at submission, including two corrections at one boundary")
        change.state = .accepted
        let settled = WorkTimelinePresentation.sections(after, updates: [change])
        try check(settled.map(\.id) == [sections[0].id, sections[1].id, sections[2].id, sections[4].id],
                  "The acknowledgement cannot move or duplicate a correction")
        let evicted = WorkTimelinePresentation.sections([tool("97"), tool("98")], updates: all)
        try check(evicted.prefix(3).compactMap(\.update) == all && evicted.last?.entries.count == 2,
                  "Earlier submissions precede the retained tail of a rolling work log")
        let interrupted = TaskUpdate(text: "Уточнение в ответе", state: .queued,
                                     anchor: TaskUpdateAnchor(log: log(before), streaming: true))
        let replaced: JSONValue = .object(["id": .string("commentary:earlier-answer:1"), "kind": .string("commentary")])
        let reset = before + [replaced, tool("3")]
        try check(TaskUpdatePlacement.streamBoundary([other, interrupted], log: log(before), streaming: true) == 1
                  && WorkTimelinePresentation.sections(reset, updates: [interrupted])[3].update == interrupted,
                  "A correction during streaming follows the draft and its archived earlier-answer row")
        var request = ChatMessage(role: "user", text: "Проверь панель", taskUpdates: all)
        let response = ChatMessage(role: "assistant", text: "Готово", workLog: log(after))
        let loaded = try JSONDecoder().decode([ChatMessage].self, from: JSONEncoder().encode([request, response]))
        let active = TaskUpdatePlacement(messages: [request], visible: 0..<1, activeSource: request.id)
        let saved = TaskUpdatePlacement(messages: loaded, visible: 0..<2, activeSource: nil)
        let paged = TaskUpdatePlacement(messages: loaded, visible: 1..<2, activeSource: nil)
        try check(active.original.isEmpty && active.live == all && saved.original.isEmpty && saved.inline[response.id] == all
                  && paged.inline == saved.inline, "One projection per correction in live, reloaded and paginated transcripts")
        var unrelated = response
        unrelated.turnReference = .object(["source_message_id": .string(UUID().uuidString)])
        let mismatch = TaskUpdatePlacement(messages: [request, unrelated], visible: 0..<2, activeSource: nil)
        try check(mismatch.inline.isEmpty && mismatch.original[request.id] == all, "Unrelated turns cannot acquire an update")
        request.taskUpdates = [TaskUpdate(text: "Old archive")]
        let legacy = TaskUpdatePlacement(messages: [request, response], visible: 0..<2, activeSource: nil)
        try check(legacy.original[request.id] == request.taskUpdates && legacy.inline.isEmpty, "No invented positions in older dialogs")
        let plan: JSONValue = .object(["kind": .string("plan"), "steps": .array([
            .object(["step": .string("Done"), "status": .string("completed")]),
            .object(["step": .string("Check the toolbar"), "status": .string("inProgress")])])])
        let pause: JSONValue = .object(["id":.string("pause:one"), "kind":.string("pause"),
                                        "status":.string("inProgress"), "duration_ms":.number(18_000)])
        try check(WorkTimelinePresentation.latestStatus(log([pause]), items: [])?.contains("18") == true,
                  "An interruptible Codex pause displays the requested duration")
        try check(WorkTimelinePresentation.latestStatus(log([plan]), items: []) == "Check the toolbar",
                  "Show the active public plan step when available")
        let tasks: [JSONValue] = [
            .object(["id": .string("1"), "kind": .string("commandExecution"), "status": .string("completed"),
                     "command": .string("rg -n 'cursor' native/Sources")]),
            .object(["id": .string("2"), "kind": .string("commandExecution"), "status": .string("completed"),
                     "activity": .object(["ru": .string("Чтение ComposerView.swift"), "en": .string("Reading ComposerView.swift")])]),
            .object(["id": .string("3"), "kind": .string("commandExecution"), "status": .string("inProgress"),
                     "activity": .object(["ru": .string("Запускаю тесты · macOS"), "en": .string("Running tests · macOS")])])]
        let priorLanguage = L10n.language
        defer { L10n.language = priorLanguage }
        for language in [InterfaceLanguage.russian, .english] {
            L10n.language = language
            try check(WorkTimelinePresentation.latestStatus(log(after), items: tasks) == L10n.pick("Запускаю тесты · macOS", "Running tests · macOS")
                      && WorkTimelinePresentation.caption(tasks[0], live: true) == nil
                      && WorkTimelinePresentation.caption(tasks[2], live: false) == nil, "Localized status, no command dump or stale running text")
        }
        L10n.language = .russian
        try await composerCursorChecks(app)
        if let location = LaunchConfiguration.argument("--timeline-gallery") {
            let directory = URL(fileURLWithPath: location, isDirectory: true)
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            let result: JSONValue = .object(["id": .string("commentary:next"), "kind": .string("commentary"),
                "text": .string("Нашёл причину. В узком окне кнопки переходят на второй ряд. Проверю оба ряда и промежутки между кнопками.")])
            let running: JSONValue = .object(["id": .string("tool:3"), "tool_id": .string("3"), "kind": .string("tool"),
                "tool_kind": .string("commandExecution"), "status": .string("inProgress")])
            let view = WorkTimelineView(log: log(before + [result, running]), agentReceipt: .null, toolItems: tasks, live: true,
                                        startedAt: Date().addingTimeInterval(-25), updates: [change])
            for (width, dark) in [(730, true), (354, false)] {
                try await galleryRender(view.padding(24), size: NSSize(width: width, height: dark ? 390 : 525), dark: dark,
                                        to: directory.appendingPathComponent("timeline-\(width).png"))
            }
        }
    }
}
