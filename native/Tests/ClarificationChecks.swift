import Foundation
import SwiftUI

extension NativeChecks {
    @MainActor static func clarificationChecks(fixture: URL, python: URL, root: URL) async throws {
        let sample = """
        Я подготовил черновик для клиента. Как поступить?
        - Отправить согласованный вариант после проверки
        - Оставить в черновиках
        """
        let parsed = ChoicePrompt(markdown: sample)
        try check(parsed?.options.count == 2 && parsed?.question.hasSuffix("?") == true,
                  "A question and two Markdown replies become choices")
        try check(ChoicePrompt(markdown: "**Which file?**\r\n\r\n1. **PDF**\r\n2. Word")?.options == ["PDF", "Word"],
                  "Numbering, emphasis and CRLF are presentation, not part of an answer")
        let ordinary = ["Done.\n- A\n- B", "Which?\n- A", "Which?\n- A\n- A",
                        "Which?\n- A\n- B\nResult", "Examples?\n1. A\n3. B", "> Which?\n- A\n- B",
                        "Which?\n- /exit\n- B", "Which?\n- [link](https://example.org)\n- B",
                        "Which?\n- A\n- B\n- C\n- D\n- E\n- F\n- G", "Which?\n- A\n- " + String(repeating: "x", count: 361)]
        try check(ordinary.allSatisfy { ChoicePrompt(markdown: $0) == nil },
                  "Lists, quotes, commands and malformed choices stay ordinary text")
        let glob = "src/**/tests/**/*.py"
        try check(ChoicePrompt(markdown: "Files?\n- \(glob)\n- **/all/**")?.options == [glob, "**/all/**"] &&
                  ChoicePrompt.plain("a**b**c") == "a**b**c" && ChoicePrompt.plain("**PDF**") == "PDF",
                  "Literal recursive globs and internal asterisks survive the choice parser")
        let config = LaunchConfiguration(projectRoot: fixture, python: python,
                                         stateDirectory: root.appendingPathComponent("choice-cards"))
        let app = AppModel(configuration: config)
        defer { app.shutdown() }
        let id = app.selectedID!
        let slot = app.conversations.firstIndex { $0.id == id }!
        let user = ChatMessage(role: "user", text: "Help with this document.")
        app.cloudConsent = true
        app.conversations[slot].provider = "codex"
        app.conversations[slot].messages = [user]
        app.setComposer("Separate composer draft")
        let state = app.execution(for: id)
        state.requestID = "one"; state.sourceMessageID = user.id; state.running = true
        state.startedAt = Date(); state.updateTarget = UUID().uuidString
        state.stream = sample
        guard let target = app.liveChoice(in: state) else { throw NativeError.message("Missing live question") }
        let key = ClarificationDrafts.Key(chat: id, source: target.source, question: target.prompt.question)
        let drafts = app.clarificationDrafts
        try check(drafts.begin(key) == nil, "Opening a question never submits a default option")
        let oldOptions = ["Send", "Leave draft"]
        let newOptions = ["Send after review", "Leave draft"]
        drafts.select("Send", for: key, options: oldOptions)
        try check(drafts.selected(key, options: oldOptions) == "Send" && drafts.begin(key, options: newOptions) == nil,
                  "Options changing under a selected reply invalidate it before another click can send")
        drafts.reconcile(key, options: newOptions)
        try check(drafts[key].isEmpty, "Returning to the old list cannot resurrect a stale selection")
        drafts[key] = "Send"
        drafts.reconcile(key, options: newOptions)
        try check(drafts.selected(key, options: oldOptions) == nil && drafts.text(key, options: newOptions) == "Send",
                  "Manual text remains manual even when identical to an earlier option")
        let commentKey = ClarificationDrafts.Key(chat: id, source: target.source, question: key.question, commentary: "comment-a")
        drafts.select("Send", for: commentKey, options: oldOptions)
        try check(drafts[.init(chat: id, source: key.source, question: key.question, commentary: "comment-b")].isEmpty,
                  "Two separate comments in one turn cannot inherit the same choice")
        drafts[key] = "   Мой вариант   "
        try check(drafts.begin(key) == "Мой вариант" && drafts.begin(key) == nil, "Explicit answer can be submitted only once")
        drafts.finish(key, accepted: false)
        try check(drafts[key].contains("Мой вариант") && drafts[.init(chat: UUID(), source: key.source, question: key.question)].isEmpty,
                  "Unsent reply drafts stay local to their chat and question")
        state.requestID = "two"
        do { try await app.replyToChoice(target, text: "B"); try check(false, "A stale choice must not steer") }
        catch { try check(app.conversations[slot].messages.last?.taskUpdates == nil, "Expired choices never reach a new request") }
        state.requestID = "one"
        state.stream = ""
        let log = UUID().uuidString
        state.workLog = .object(["id": .string(log), "schema": .string("proto_mind.native_work_log.v1"),
            "public_only": .bool(true), "stage": .string("working"), "entries": .array([
                .object(["id": .string("commentary:123"), "kind": .string("commentary"), "text": .string(sample), "status": .string("completed")])
            ])])
        try check(app.liveChoice(in: state)?.hiddenEntry == "commentary:123", "Completed public commentary can ask a question")
        state.workspaceToolsAllowed = true
        let structured = WorkspaceAgentQuestion(requestID: "one", text: "Выбери формат для клиента?", options: ["PDF", "Word"])
        state.workspaceQuestions = [structured]
        try check(app.liveChoice(in: state) == nil, "A real workspace question takes precedence over inferred choices")
        if let path = LaunchConfiguration.argument("--clarification-gallery") {
            let directory = URL(fileURLWithPath: path, isDirectory: true)
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            let language = L10n.language
            defer { L10n.language = language }
            L10n.language = .russian
            drafts[key] = ""
            try await galleryRender(TextQuestionCard(model: app, target: target).padding(16), size: .init(width: 724, height: 292),
                                    dark: true, to: directory.appendingPathComponent("question.png"))
            drafts.select(target.prompt.options[0], for: key, options: target.prompt.options)
            try await galleryRender(TextQuestionCard(model: app, target: target).padding(12), size: .init(width: 332, height: 420),
                                    dark: true, to: directory.appendingPathComponent("selected.png"))
            try await galleryRender(WorkspaceAgentQuestionsView(model: app, state: state).padding(12), size: .init(width: 380, height: 318),
                                    dark: false, to: directory.appendingPathComponent("structured.png"))
        }
        state.workspaceQuestions = []
        state.stream = sample
        state.homeToolsActive = true
        var duplicate = WorkspaceAgentQuestion(requestID: "one", text: target.prompt.question,
                                               options: target.prompt.options, answer: "Already sent", sourceMessageID: user.id)
        state.workspaceQuestions = [duplicate]
        try check(app.liveChoice(in: state) == nil, "An answered tool prompt takes precedence over its live text echo")
        state.workspaceQuestions = []
        let newer = Conversation()
        app.conversations.append(newer)
        app.selectedID = newer.id
        try await app.replyToChoice(target, text: " Только PDF ")
        let update = app.conversations[slot].messages.last?.taskUpdates?.last
        try check(update?.text == "Только PDF" && update?.anchor?.duringAnswer == true &&
                  app.conversations[slot].draft == "Separate composer draft" && app.conversations.last?.messages.isEmpty == true &&
                  app.liveChoice(in: state) == nil, "An explicit live choice steers its own turn once and preserves drafts after navigation")
        try check(state.messengerTurn.requiresReview && state.messengerTurn.operatorUpdates.isEmpty,
                  "An inline correction does not grant permission to send a message")
        state.clearTurn()
        app.selectedID = id
        app.conversations[slot].provider = "mock"
        app.conversations[slot].messages = [user, ChatMessage(role: "assistant", text: sample)]
        app.setComposer("keep this draft")
        let last = app.conversations[slot].messages.last!.id
        var after = app.conversations[slot]
        after.workspaceQuestions = [duplicate]
        let saved = try JSONDecoder().decode(Conversation.self, from: JSONEncoder().encode(after))
        try check(app.finishedChoice(in: saved, messageID: last) == nil,
                  "A tool answer echoed by the final text stays closed across a history round trip")
        duplicate.answer = nil
        duplicate.sourceMessageID = UUID()
        after.workspaceQuestions = [duplicate]
        try check(app.finishedChoice(in: after, messageID: last) != nil,
                  "An old pending question cannot suppress a later identical question")
        after.workspaceQuestions = [WorkspaceAgentQuestion(requestID: "one", text: target.prompt.question,
                                                          options: ["PDF", "Word"], sourceMessageID: user.id)]
        try check(app.finishedChoice(in: after, messageID: last) != nil,
                  "Matching the title alone cannot suppress different options")
        after.workspaceQuestions = [WorkspaceAgentQuestion(requestID: "old", text: target.prompt.question, options: [])]
        let legacy = try JSONDecoder().decode(Conversation.self, from: JSONEncoder().encode(after))
        try check(legacy.workspaceQuestions.first?.sourceMessageID == nil && app.finishedChoice(in: legacy, messageID: last) != nil,
                  "Older unbound questions remain readable without guessing their source")
        try check(app.lastChoice(in: saved) == nil && app.lastChoice(in: legacy) != nil,
                  "An answered echo cannot classify the next direct instruction as a question reply")
        guard let final = app.finishedChoice(in: app.conversations[slot], messageID: last) else {
            throw NativeError.message("Missing final question")
        }
        try check(final.source == target.source, "The saved response keeps the live question's draft identity")
        let count = app.conversations[slot].messages.count
        try await app.replyToChoice(final, text: "Use PDF and Word")
        let rows = app.conversations[slot].messages
        try check(rows.count == count + 2 && rows[count].text == "Use PDF and Word" && rows.last?.role == "assistant" &&
                  app.conversations[slot].draft == "keep this draft" && app.composer == "keep this draft",
                  "Finished question sends one independent local reply through the mock bridge")
        do { try await app.replyToChoice(final, text: "again"); try check(false, "Must not repeat a closed reply") }
        catch { try check(app.conversations[slot].messages.count == rows.count, "Past chat questions are inert") }
    }
}
