import Foundation
import SwiftUI

/// A presentation of the assistant's public text. Never an action or a grant.
/// Only a question immediately followed by a short, complete list qualifies.
struct ChoicePrompt: Equatable {
    let question: String
    let options: [String]

    init(question: String, options: [String]) {
        self.question = question
        self.options = options
    }

    init?(markdown: String) {
        guard markdown.utf8.count <= 16_384, markdown.contains("?") || markdown.contains("？"),
              !markdown.contains("```"), !markdown.contains("~~~"), !markdown.contains("]("),
              !markdown.contains("\0"), !markdown.contains("<") else { return nil }
        let lines = markdown.replacingOccurrences(of: "\r\n", with: "\n")
            .components(separatedBy: "\n").map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty }
        guard (3...12).contains(lines.count), !lines.contains(where: { $0.hasPrefix(">") }) else { return nil }
        var choices: [String] = []
        var first = 0
        var style = ""
        for (index, line) in lines.enumerated() {
            let field = line.prefix { !$0.isWhitespace }
            let numbered = field.count == 2 && "123456".contains(field.first ?? " ") && ".)".contains(field.last ?? " ")
            let bullet = ["-", "*", "•", "–", "—", "+"].contains(String(field))
            if !numbered && !bullet {
                guard choices.isEmpty else { return nil }
                continue
            }
            if choices.isEmpty { first = index; style = numbered ? String(field.suffix(1)) : String(field) }
            let expected = numbered ? String(choices.count + 1) + style : style
            let option = Self.plain(String(line.dropFirst(field.count)))
            guard String(field) == expected, !option.isEmpty, option.count <= 360, !option.hasPrefix("/"),
                  !option.hasPrefix("["), !option.hasPrefix(">"), !option.contains("://"),
                  !choices.contains(option), choices.count < 6 else { return nil }
            choices.append(option)
        }
        guard first > 0, choices.count >= 2 else { return nil }
        let title = Self.plain(lines[..<first].joined(separator: "\n"))
        guard title.count <= 2_000, title.hasSuffix("?") || title.hasSuffix("？") else { return nil }
        self.init(question: title, options: choices)
    }

    static func plain(_ text: String) -> String {
        let value = text.trimmingCharacters(in: .whitespacesAndNewlines)
        // Only remove an unambiguous outer bold span. Interior ** can be a glob.
        guard value.hasPrefix("**"), value.hasSuffix("**"), value.count > 4 else { return value }
        let inner = value.dropFirst(2).dropLast(2)
        guard let first = inner.first, let last = inner.last,
              !first.isWhitespace, !last.isWhitespace, !inner.contains("*"),
              !"/\\.".contains(first), !"/\\".contains(last) else { return value }
        return String(inner)
    }

    func repeats(_ structured: WorkspaceAgentQuestion) -> Bool {
        Self.plain(structured.text) == question &&
            (structured.options.isEmpty || structured.options.map(Self.plain) == options)
    }
}

/// Bound to one specific visible prompt, never to keyboard focus or the selected pane.
struct ChoiceTarget: Equatable {
    enum Origin: Equatable {
        case stream(request: String)
        case commentary(request: String, entry: String)
        case finished(message: UUID)
    }
    let chat: UUID
    let source: UUID
    let origin: Origin
    let prompt: ChoicePrompt
    let binding: String

    var hiddenEntry: String? {
        if case .commentary(_, let entry) = origin { return entry }
        return nil
    }
}

@MainActor
extension AppModel {
    func liveChoice(in state: ConversationExecution) -> ChoiceTarget? {
        guard state.running, !state.updatesStopped, state.updateTarget != nil, state.flow.approval == nil,
              let request = state.requestID, let source = state.sourceMessageID, state.currentQuestions.isEmpty,
              let chat = conversations.first(where: { $0.id == state.conversationID && !$0.archived }),
              let message = chat.messages.last, message.id == source, message.role == "user",
              Self.updatableProviders.contains(chat.provider) else { return nil }
        let origin: ChoiceTarget.Origin
        let entry = state.workLog["entries"].items.last
        let boundary = entry?["id"].text
        let value: String
        if !state.stream.isEmpty {
            guard !(message.taskUpdates ?? []).contains(where: {
                $0.anchor?.duringAnswer == true && $0.anchor?.afterID == boundary
            }) else { return nil }
            origin = .stream(request: request)
            value = state.stream
        } else {
            guard let entry, let boundary, !boundary.isEmpty, state.workLog["public_only"].flag,
                  state.workLog["stage"].text != "answering", entry["kind"].text == "commentary",
                  entry["status"].text == "completed", !boundary.hasPrefix("commentary:earlier-answer:"),
                  !(message.taskUpdates ?? []).contains(where: { $0.anchor?.afterID == boundary }) else { return nil }
            origin = .commentary(request: request, entry: boundary)
            value = entry["text"].text
        }
        guard let prompt = ChoicePrompt(markdown: value),
              !state.workspaceQuestions.contains(where: { $0.requestID == request && prompt.repeats($0) }) else { return nil }
        return ChoiceTarget(chat: chat.id, source: source, origin: origin, prompt: prompt, binding: workspaceToolBinding(chat))
    }

    func finishedChoice(in chat: Conversation, messageID: UUID) -> ChoiceTarget? {
        guard !isRunning(chat.id), chat.messages.last?.id == messageID else { return nil }
        return lastChoice(in: chat)
    }

    // Also used at the start of a new turn, when the UI has already entered
    // preparation. Closed echoes must not reclassify an unrelated request.
    func lastChoice(in chat: Conversation) -> ChoiceTarget? {
        guard !chat.archived, chat.pendingBranch == nil, let message = chat.messages.last,
              message.role == "assistant", !message.isError, message.recovered != true,
              let prompt = ChoicePrompt(markdown: message.text) else { return nil }
        let previous = chat.messages.dropLast().last.flatMap { $0.role == "user" ? $0.id : nil }
        let source = message.turnReference.flatMap { UUID(uuidString: $0["source_message_id"].text) } ?? previous
        if let source, chat.workspaceQuestions.contains(where: {
            $0.sourceMessageID == source && prompt.repeats($0)
        }) { return nil }
        return ChoiceTarget(chat: chat.id, source: source ?? message.id,
                            origin: .finished(message: message.id), prompt: prompt, binding: workspaceToolBinding(chat))
    }

    func replyToChoice(_ target: ChoiceTarget, text: String) async throws {
        let answer = text.trimmingCharacters(in: .whitespacesAndNewlines)
        let stale = NativeError.message(L10n.pick("Вопрос изменился или уже закрыт.", "This question changed or closed."))
        if answer.hasPrefix("/") {
            throw NativeError.message(L10n.pick("Для команды используйте основное поле.", "Use the main editor for commands."))
        }
        guard !answer.isEmpty, answer.count <= 4_000, !answer.contains("\0"),
              let chat = conversations.first(where: { $0.id == target.chat && !$0.archived }),
              workspaceToolBinding(chat) == target.binding else { throw stale }
        switch target.origin {
        case .commentary, .stream:
            guard let state = executions[target.chat], state.streamIsCurrent, liveChoice(in: state) == target else { throw stale }
            // Plain local text follows the same persisted, single-delivery queue as a typed correction.
            let result = try enqueueVoiceTaskUpdate(answer, execution: state)
            if state.homeToolsActive, let id = UUID(uuidString: result["update_id"].text) {
                state.messengerTurn.replyUpdates.insert(id)
            }
        case .finished(let message):
            guard finishedChoice(in: chat, messageID: message) == target else { throw stale }
            try await submitChoice(answer, in: chat, target: target)
        }
    }

    /// A finished response needs a new local turn. Never consume the ordinary
    /// editor's pending files, skill, continuation, or draft to send this answer.
    private func submitChoice(_ answer: String, in chat: Conversation, target: ChoiceTarget) async throws {
        let state = execution(for: chat.id)
        let unavailable = NativeError.message(L10n.pick("Ответ не отправлен. Проверьте чат и доступ.",
                                                        "Reply not sent. Check the chat and access."))
        guard !state.running, !state.client.turnOutstanding, !operationBusy, !historyPersistence.blocksSubmission,
              !store.writeBlocked, !privateBackupRestartRequired, !state.flow.maintaining else { throw unavailable }
        let launch = state.beginPreparation()
        func valid() -> Bool {
            guard executions[chat.id] === state, state.preparationID == launch, !operationBusy,
                  !historyPersistence.blocksSubmission, !store.writeBlocked,
                  let now = conversations.first(where: { $0.id == chat.id && !$0.archived }) else { return false }
            return now.messages.last == chat.messages.last && now.pendingBranch == nil && workspaceToolBinding(now) == target.binding
        }
        defer { state.finishPreparation(launch) }
        try await prepareConversationAccount(state)
        guard valid() else { throw unavailable }
        let info = try await state.client.request("describe", ["text": .string(answer)])
        guard valid(), !info["blocked"].flag, !info["operator"].flag, !info["requires_confirmation"].flag else { throw unavailable }
        try await ensureAgentAccess(for: state)
        guard valid() else { throw unavailable }
        try Task.checkCancellation()
        await perform(answer, execution: state, confirmed: false, operatorInput: false,
                      useDraft: false, localReply: true, authorized: valid)
        if conversations.first(where: { $0.id == chat.id })?.messages.last?.id == chat.messages.last?.id {
            throw unavailable
        }
    }
}
