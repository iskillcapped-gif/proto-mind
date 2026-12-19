import SwiftUI

extension AppModel {
    /// Invalidate expanded source views after a visibility or profile change.
    /// Do not re-hash transcripts on each streaming token or draft edit.
    func learningVisibility(_ scope: LearningScope) -> Int {
        var hash = Hasher()
        hash.combine(scope.id)
        hash.combine(scope.path)
        hash.combine(scope.account)
        hash.combine(learningRevision)
        hash.combine(learningMode.rawValue)
        hash.combine(searchProjectConversations)
        for chat in conversations where !chat.archived && chat.memorySuggestionsEnabled && chat.codexAccountID == scope.account {
            hash.combine(chat.id)
            hash.combine(chat.workspacePath)
            hash.combine(chat.messages.count)
            hash.combine(chat.messages.last?.turnReference?["run_id"].text)
        }
        return hash.finalize()
    }

    /// The owning process knows what remains visible in the unlocked archive.
    /// Never give the bridge a transcript, an encryption key or a database path.
    func memoryArchive(for target: Conversation) -> JSONValue {
        let enabled = searchProjectConversations && learningMode == .automatic && target.workspacePath != nil
            && target.memorySuggestionsEnabled && !target.archived
        var runs: [(Date, String, JSONValue)] = []
        for chat in conversations where !chat.archived && chat.codexAccountID == target.codexAccountID
            && chat.memorySuggestionsEnabled && (chat.workspacePath == nil) == (target.workspacePath == nil) {
            let id = chat.id.uuidString.lowercased()
            // Worktree membership belongs to the backend. Prioritize the actual
            // folder while retaining the IDs needed for its linked checkouts.
            let sameFolder = chat.workspacePath == target.workspacePath
            for index in chat.messages.indices.reversed() where index > 0 {
                let reply = chat.messages[index]
                guard let ref = reply.turnReference, !reply.isError, reply.role == "assistant",
                      ref["conversation_id"].text == id,
                      !ref["turn_receipt_hash"].text.isEmpty else { continue }
                if let link = reply.codexLink, link.accountID != target.codexAccountID { continue }
                let original = chat.messages[index - 1]
                // The receipt and full response are validated on insertion and
                // load. Recheck the editable side before sharing its ID.
                guard original.role == "user", !original.isError, original.operatorInput != true,
                      original.id.uuidString.lowercased() == ref["source_message_id"].text,
                      ref["input_sha256"].text == NativeTurnReceipt.hash(original.text) else { continue }
                var proof: [JSONValue] = [.string(id), ref["run_id"], ref["turn_receipt_hash"]]
                if !sameFolder { proof.append(.bool(false)) }
                runs.append((sameFolder ? reply.createdAt : .distantPast, ref["run_id"].text, .array(proof)))
            }
        }
        runs.sort { $0.0 == $1.0 ? $0.1 < $1.1 : $0.0 > $1.0 }
        return .object(["enabled": .bool(enabled), "runs": .array(runs.prefix(4096).map { $0.2 })])
    }

    func learningRequest(_ method: String, _ params: [String: JSONValue], scope: LearningScope) async throws -> JSONValue {
        guard let chat = conversations.first(where: { $0.id == scope.id }),
              chat.workspacePath == scope.path, chat.codexAccountID == scope.account else { throw projectMemoryError() }
        let client = codexAccounts.connection(scope.account).client
        var request = params
        request["memory_archive"] = memoryArchive(for: chat)
        let value = try await client.request(method, request)
        if method == "learning_feedback" || method == "learning_save" {
            // A confirmed local write remains a success if a parallel turn
            // finishes while the bridge is returning its receipt.
            learningRevision &+= 1
            invalidateContextPreview()
            return value
        }
        try Task.checkCancellation()
        guard let current = conversations.first(where: { $0.id == scope.id }),
              current.workspacePath == scope.path, current.codexAccountID == scope.account,
              request["memory_archive"] == memoryArchive(for: current) else { throw projectMemoryError() }
        return value
    }

    /// Resolve again on tap, never navigate by a search hit or by the currently selected chat.
    func memoryDestination(_ source: JSONValue, scope: LearningScope) -> TranscriptDestination? {
        guard let owner = conversations.first(where: { $0.id == scope.id }),
              owner.workspacePath == scope.path, owner.codexAccountID == scope.account,
              let id = UUID(uuidString: source["conversation_id"].text),
              let chat = conversations.first(where: { $0.id == id }), !chat.archived,
              chat.memorySuggestionsEnabled, chat.codexAccountID == scope.account,
              let index = chat.messages.firstIndex(where: { $0.turnReference?["run_id"] == source["run_id"] }),
              index > 0, let raw = chat.messages[index].turnReference, let ref = try? NativeTurnReference(raw),
              raw["input_sha256"] == source["input_sha256"],
              ref.matches(source: chat.messages[index - 1], assistant: chat.messages[index], conversation: id)
        else { return nil }
        let reply = chat.messages[index]
        if let link = reply.codexLink, link.accountID != scope.account { return nil }
        let userStatement = source["verification"].text == "captured_statement"
        return TranscriptDestination(conversationID: id, messageID: userStatement ? chat.messages[index - 1].id : reply.id)
    }
}

func learningDate(_ item: JSONValue) -> String {
    let text = item["saved_at"].text
    if let date = try? Date(text, strategy: Date.ISO8601FormatStyle(includingFractionalSeconds: true)) {
        return date.formatted(date: .abbreviated, time: .shortened)
    }
    return String(text.prefix(10))
}

func learningStatus(_ item: JSONValue) -> String {
    switch item["temporal"].text {
    case "previous": L10n.pick("Прежнее решение", "Earlier version")
    case "exception": L10n.pick("Разовое исключение", "One-off exception")
    case "ambiguous": L10n.pick("Есть расхождение", "Unresolved choice")
    case "historical": L10n.pick("Фрагмент разговора", "Conversation excerpt")
    default:
        switch item["facet"].text {
        case "goal": L10n.pick("Цель", "Goal")
        case "reason": L10n.pick("Обоснование", "Rationale")
        default: ProjectNote.title(item["kind"].text)
        }
    }
}

private func connectionTitle(_ value: String) -> String {
    switch value {
    case "local_models": L10n.pick("Для выбора локальной модели стоит учесть устройство. Совместимость ещё нужно проверить.",
                                  "Consider this device when choosing a local model. Compatibility is unverified.")
    case "checked_context": L10n.pick("Результат проверки может быть применим и здесь.", "This check may apply here too.")
    case "constraint": L10n.pick("Это условие могло повлиять на решение.", "This constraint may have shaped the decision.")
    default: L10n.pick("Эти записи могут объяснять общий выбор.", "These statements may explain the same choice.")
    }
}

struct LearningSourceList: View {
    @ObservedObject var app: AppModel
    let scope: LearningScope
    let item: JSONValue
    var inExplanation = false
    @Environment(\.workspacePresentations) private var presentations
    @State private var missing = false

    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            ForEach(Array(item["sources"].items.enumerated()), id: \.offset) { _, row in
                sourceCard(row, showExcerpt: inExplanation || row["relation"].text == "previous")
            }
            ForEach(Array(item["connections"].items.enumerated()), id: \.offset) { _, row in
                Label(L10n.pick("Гипотеза ПМ", "PM hypothesis"), systemImage: "point.3.connected.trianglepath.dotted")
                    .fontWeight(.medium).foregroundStyle(.orange)
                Text(connectionTitle(row["connection"].text)).fixedSize(horizontal: false, vertical: true)
                if !inExplanation { sourceCard(row) }
            }
            if missing {
                Text(L10n.pick("Исходное сообщение больше недоступно.", "The original message is no longer available."))
                    .foregroundStyle(.secondary)
            }
        }.font(.caption)
    }

    private func sourceCard(_ row: JSONValue, showExcerpt: Bool = true) -> some View {
        let previous = row["relation"].text == "previous"
        let evidence = row["run_id"].text.isEmpty ? L10n.pick("Записано вручную", "Manual note") : learningEvidence(row["verification"].text)
        return VStack(alignment: .leading, spacing: 5) {
            let prefix = previous ? L10n.pick("Раньше · ", "Earlier · ")
                : inExplanation ? L10n.pick("В запросе · ", "Included · ") : ""
            Text(prefix + evidence + "  ·  " + learningDate(row))
                .foregroundStyle(.secondary)
            if inExplanation && !previous && row["temporal"].text != "current" {
                Text(learningStatus(row)).fontWeight(.medium)
            }
            if showExcerpt {
                Text(row["excerpt"].text).lineLimit(5).fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
            }
            if !row["run_id"].text.isEmpty {
                Button {
                    guard app.canNavigateConversations, let target = app.memoryDestination(row, scope: scope) else {
                        missing = true; return
                    }
                    presentations?.dismissAll()
                    app.returnToConversation(target.conversationID, messageID: target.messageID)
                } label: {
                    Label(L10n.pick("К сообщению", "Open message"), systemImage: "arrow.up.forward")
                        .contentShape(Rectangle())
                }.buttonStyle(.plain).foregroundStyle(Color.accentColor)
            }
        }.padding(10).frame(maxWidth: .infinity, alignment: .leading)
            .background(Color.primary.opacity(0.045), in: RoundedRectangle(cornerRadius: 10))
    }
}

struct LearningExplanation: View {
    @ObservedObject var app: AppModel
    let scope: LearningScope
    let runID: String
    @State private var open = false
    @State private var data: JSONValue = .null
    @State private var failed = false

    var body: some View {
        DisclosureGroup(isExpanded: $open) {
            VStack(alignment: .leading, spacing: 8) {
                Text(L10n.pick("Источники ответа и история решений", "Sources and decision history"))
                    .foregroundStyle(.secondary)
                if !failed && data.isNull { ProgressView().controlSize(.small) }
                ForEach(Array(data["items"].items.enumerated()), id: \.offset) { _, item in
                    LearningSourceList(app: app, scope: scope, item: item, inExplanation: true)
                }
                if failed || data["unavailable"].integer > 0 {
                    Text(L10n.pick("Часть источников скрыта или уже недоступна.", "Some sources are hidden or no longer available."))
                        .foregroundStyle(.secondary)
                }
            }.padding(.top, 6)
        } label: {
            Label(L10n.pick("Почему ПМ так решил?", "Why did PM suggest this?"), systemImage: "brain")
                .foregroundStyle(.secondary)
        }.font(.system(size: 12))
        .task(id: open ? app.learningVisibility(scope) : nil) {
            data = .null; failed = false
            guard open else { return }
            var params = scope.params
            params["run_id"] = .string(runID)
            do {
                let reply = try await app.learningRequest("learning_explain", params, scope: scope)
                guard reply["run_id"].text == runID else { throw projectMemoryError() }
                data = reply
            } catch { if !Task.isCancelled { failed = true } }
        }
    }
}
