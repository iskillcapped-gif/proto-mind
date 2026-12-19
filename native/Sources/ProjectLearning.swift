import SwiftUI

enum LearningMode: String, CaseIterable {
    case review, automatic
    static let algorithm = "local_hybrid_vectors_v4"
    static func supports(_ provider: String) -> Bool { ["codex", "claude", "api", "ollama", "acp"].contains(provider) }
    static func validScope(_ note: JSONValue, allowLearned: Bool) -> Bool {
        let scope = note["workspace"]
        if scope.isNull {
            return allowLearned && note["kind"].text == "preference" && note["verification"].text == "captured_statement"
        }
        return scope["path"].text.hasPrefix("/") && ProjectMemoryScope(conversationID: UUID(), workspace: scope["path"].text).matches(scope)
    }
    static func validEvidence(_ note: JSONValue, allowLearned: Bool) -> Bool {
        let status = note["verification"].text
        if note["kind"].text == "procedure" {
            return allowLearned && ["observed_check", "applied_with_check", "operator_accepted"].contains(status)
        }
        return status == "operator_asserted_not_independently_verified" ||
            (allowLearned && ["captured_statement", "operator_accepted", "reported_solution",
                              "observed_check", "applied_only", "applied_with_check"].contains(status))
    }
    var title: String {
        self == .automatic ? L10n.pick("Автоматически", "Automatic") : L10n.pick("Под контролем", "Review first")
    }
    var detail: String {
        self == .automatic
            ? L10n.pick("ПМ сам сохраняет предпочтения, решения и опыт. Проверенные шаги могут стать навыком. Можно оценить или убрать любую запись.",
                        "PM saves preferences, decisions and experience. Checked steps can become skills. Rate or hide any memory.")
            : L10n.pick("ПМ предложит записи под ответом. Вы решаете, какие сохранить. Оценки ставите только вы.",
                        "Review suggestions below a reply. Only the items and ratings you choose are saved.")
    }
}

/// Stable IDs anchor settings and review requests to the originating pane.
struct LearningScope: Equatable {
    let id: UUID
    let path: String?
    var account: UUID? = nil
    var params: [String: JSONValue] {
        var fields: [String: JSONValue] = ["conversation_id": .string(id.uuidString)]
        if let path { fields["workspace_root"] = .string(path) }
        return fields
    }
    var title: String {
        path.map { URL(fileURLWithPath: $0).lastPathComponent } ?? L10n.pick("Чаты без проекта", "Chats without a project")
    }
}

extension AppModel {
    func setLearningOffer(_ enabled: Bool, chat: UUID, message: UUID) {
        guard let c = conversations.firstIndex(where: { $0.id == chat }),
              let m = conversations[c].messages.firstIndex(where: { $0.id == message }),
              (conversations[c].messages[m].learningOffer == true) != enabled else { return }
        conversations[c].messages[m].learningOffer = enabled ? true : nil
        persist()
    }
}

private struct LearningContent: View {
    let row: JSONValue
    private var labels: [(String, String)] {
        [("symptom", L10n.pick("Симптом", "Symptom")), ("cause", L10n.pick("Причина", "Cause")),
         ("failed", L10n.pick("Не помогло", "What failed")), ("solution", L10n.pick("Решение", "Solution")),
         ("check", L10n.pick("Проверка", "Check")), ("limits", L10n.pick("Границы применения", "Limits"))]
    }
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if row["fields"]["symptom"].text.isEmpty {
                Text(row["content"].text)
            } else {
                ForEach(labels, id: \.0) { field in
                    if !row["fields"][field.0].text.isEmpty {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(field.1).font(.caption).foregroundStyle(.secondary)
                            Text(row["fields"][field.0].text)
                        }
                    }
                }
            }
        }.textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
    }
}

func learningEvidence(_ value: String) -> String {
    switch value {
    case "reported_solution", "answer": L10n.pick("Гипотеза модели", "Model hypothesis")
    case "observed_check", "checked": L10n.pick("Тест завершился с кодом 0", "Test exited with code 0")
    case "applied_only", "applied": L10n.pick("Патч применён, результат не проверен", "Applied, outcome unverified")
    case "applied_with_check", "applied_checked": L10n.pick("Патч применён. Тест в копии завершился с кодом 0", "Applied, test exited with code 0 in the copy")
    case "operator_accepted", "accepted": L10n.pick("Результат принят вами", "Accepted by you")
    default: L10n.pick("Ваши слова", "Your statement")
    }
}

struct LearningOfferView: View {
    @ObservedObject var app: AppModel
    let scope: LearningScope
    let messageID: UUID
    let runID: String
    @State private var review: JSONValue = .null
    @State private var selected: Set<String> = []
    @State private var working = false
    @State private var issue = false

    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack {
                Button { Task { await request(save: false) } } label: {
                    Label(L10n.pick("Проверить для памяти", "Review for memory"), systemImage: "brain")
                }
                if working { ProgressView().controlSize(.small) }
                Spacer()
                Button { app.setLearningOffer(false, chat: scope.id, message: messageID) } label: {
                    Image(systemName: "xmark")
                }.help(L10n.pick("Пропустить", "Dismiss"))
            }.foregroundStyle(.secondary)
            if issue {
                Text(L10n.pick("Проверьте исходный чат и обновите предложение.", "Check the original chat and refresh this suggestion."))
                    .foregroundStyle(.orange)
            }
            if !review.isNull {
                ForEach(review["entries"].items, id: \.learningID) { entry in
                    let key = entry.learningID
                    Toggle(isOn: Binding(get: { selected.contains(key) }, set: { chosen in
                        if chosen { selected.insert(key) } else { selected.remove(key) }
                    })) {
                        VStack(alignment: .leading, spacing: 6) {
                            Text(ProjectNote.title(entry["kind"].text) + " · " + learningEvidence(entry["evidence"].text))
                                .font(.caption).foregroundStyle(.secondary)
                            if entry["temporal"].text == "exception" {
                                Text(learningStatus(entry)).font(.caption).foregroundStyle(.orange)
                            }
                            LearningContent(row: entry)
                            if !entry["previous"].isNull {
                                Text(L10n.pick("Заменит прежнее решение", "Replaces the earlier decision"))
                                    .font(.caption.weight(.medium)).foregroundStyle(.orange)
                                Text(entry["previous"]["content"].text).font(.caption).foregroundStyle(.secondary)
                            }
                            if !entry["connections"].items.isEmpty {
                                LearningSourceList(app: app, scope: scope, item: entry)
                            }
                        }
                    }.toggleStyle(.checkbox)
                }
                if review["entries"].items.isEmpty {
                    Text(L10n.pick("Новых записей нет.", "No new items.")).foregroundStyle(.secondary)
                } else {
                    Button(L10n.pick("Сохранить выбранное", "Save selection")) { Task { await request(save: true) } }
                        .buttonStyle(.borderedProminent).disabled(selected.isEmpty)
                }
            }
        }.font(.system(size: 13)).buttonStyle(.plain).disabled(working || app.privateBackupRestartRequired)
        .padding(.vertical, 5)
    }

    @MainActor private func request(save: Bool) async {
        guard !working else { return }
        working = true; issue = false
        defer { working = false }
        var params = scope.params
        params["run_id"] = .string(runID)
        if save {
            params["selected"] = .array(selected.sorted().map(JSONValue.string))
            params["confirmed"] = .bool(true)
            params["preview"] = review["preview"]
        }
        do {
            let answer = try await app.learningRequest(save ? "learning_save" : "learning_preview", params, scope: scope)
            guard answer["schema"].text == "proto_mind.project_learning.v1" else { throw projectMemoryError() }
            if save {
                guard answer["state"].text == "saved", answer["count"].integer == selected.count else { throw projectMemoryError() }
                app.setLearningOffer(false, chat: scope.id, message: messageID)
            } else {
                guard answer["run_id"].text == runID, answer["read_only"].flag, decisionHashValue(answer["preview"].text),
                      answer["entries"].items.count <= 3,
                      answer["entries"].items.allSatisfy({ decisionHashValue($0.learningID) }) else { throw projectMemoryError() }
                review = answer
                selected = Set(answer["entries"].items.map(\.learningID))
            }
        } catch {
            issue = true; review = .null; selected = []
        }
    }
}

private extension JSONValue {
    var learningID: String { self["id"].text }
}

struct LearningSettings: View {
    @ObservedObject var app: AppModel
    let scope: LearningScope
    @State private var records: JSONValue = .null
    @State private var query = ""
    @State private var libraryView = "active"
    @State private var limit = 12
    @State private var working = false
    @State private var issue: String?
    @State private var refresh = UUID()
    @State private var editID: String?
    @State private var visible: [JSONValue] = []
    @State private var page = 0
    private var requestKey: String {
        [String(app.learningVisibility(scope)), query, libraryView, refresh.uuidString].joined(separator: "|")
    }

    var body: some View {
        Section {
            Picker(L10n.pick("Обучение", "Learning"), selection: $app.learningMode) {
                ForEach(LearningMode.allCases, id: \.rawValue) { mode in Text(mode.title).tag(mode) }
            }.pickerStyle(.segmented).labelsHidden()
            Text(app.learningMode.detail).fixedSize(horizontal: false, vertical: true)
            Label(L10n.pick("Режим для новых сообщений во всех окнах", "Applies to new messages in every window"), systemImage: "macwindow.on.rectangle")
                .font(.caption).foregroundStyle(.secondary)
            if scope.path != nil && app.learningMode == .automatic {
                Toggle(L10n.pick("Искать причины в прошлых чатах", "Look up reasons in past chats"), isOn: $app.searchProjectConversations)
                    .toggleStyle(.switch)
                Text(L10n.pick("По вопросам о прошлом ПМ может добавить к запросу короткие фрагменты ваших сообщений из этого проекта и профиля. Только из чатов с включённым обучением.",
                               "Questions about earlier choices may include short excerpts from your messages in this project and profile. Only chats with learning enabled are eligible."))
                    .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
        } footer: {
            SettingsFooter(scope.path == nil
                ? L10n.pick("В чатах без папки сохраняются только предпочтения. Они доступны другим чатам без проекта.",
                            "Unfiled chats share preferences only with other unfiled chats.")
                : L10n.pick("Опыт остаётся в этом проекте. Модели получают подходящие записи вместе с запросом, если в чате включён автоподбор.",
                            "Experience stays in this project. With recall on, the selected model receives relevant entries with your request."))
        }
        Section {
            HStack {
                Label(scope.title, systemImage: scope.path == nil ? "bubble.left" : "folder").fontWeight(.medium).lineLimit(1)
                Spacer()
                if working { ProgressView().controlSize(.small) }
                Button { refresh = UUID() } label: { Image(systemName: "arrow.clockwise") }
                    .help(L10n.pick("Обновить", "Refresh"))
            }
            HStack(spacing: 7) {
                Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
                let hint = libraryView == "history"
                    ? L10n.pick("Найти решение или причину", "Find a decision or reason")
                    : L10n.pick("Поиск по смыслу и словам", "Search by meaning or words")
                TextField(hint, text: $query, prompt: Text(hint))
                    .textFieldStyle(.plain).labelsHidden()
                if !query.isEmpty {
                    Button { query = "" } label: { Image(systemName: "xmark.circle.fill") }
                        .buttonStyle(.plain).foregroundStyle(.secondary)
                        .help(L10n.pick("Очистить поиск", "Clear search"))
                }
            }
            .padding(.vertical, 4)
            Picker(L10n.pick("Список", "List"), selection: $libraryView) {
                Text(L10n.pick("В памяти", "Active")).tag("active")
                Text(L10n.pick("История", "History")).tag("history")
                Text(L10n.pick("Убрано", "Hidden")).tag("hidden")
            }.pickerStyle(.segmented).labelsHidden()
            if libraryView == "history" {
                Text(L10n.pick("Здесь прежние версии и разовые исключения. Введите тему, чтобы найти источники.",
                               "Past versions and one-off exceptions. Enter a topic to find sources."))
                    .font(.caption).foregroundStyle(.secondary)
            }
            if let issue { Text(issue).foregroundStyle(.orange).textSelection(.enabled) }
            if !records.isNull && !records["vectors"].flag {
                Text(L10n.pick("Доступен только поиск по словам. Проверьте установку приложения.", "Word matching only. Check the app installation."))
                    .foregroundStyle(.orange)
            }
            if !working && issue == nil && visible.isEmpty {
                Text(query.isEmpty ? L10n.pick("Здесь пока нет записей.", "No memories here yet.") : L10n.pick("Совпадений нет.", "No matches."))
                    .foregroundStyle(.secondary)
            }
            ForEach(Array(visible.prefix(limit)), id: \.learningID) { item in
                LearningRow(app: app, scope: scope, item: item) { action in Task { await apply(action, to: item) } }
                    .disabled(editID != nil || working)
            }
            if visible.count > limit || records["more"].flag {
                Button(L10n.pick("Показать ещё", "Show more")) {
                    if visible.count > limit { limit += 12 } else { page += 1 }
                }
                .disabled(working || editID != nil)
            }
        } footer: {
            SettingsFooter(L10n.pick("Оценки влияют на подбор. Если «Не помогло» на две оценки больше, чем «Помогло», ПМ скроет запись. Вернуть её можно во вкладке «Убрано».",
                                     "Ratings affect recall. Two more negative than positive ratings hide an entry. Restore it from Hidden at any time."))
        }
        .task(id: requestKey + String(page)) { await reload() }
        .onChange(of: requestKey) { _, _ in page = 0 }
    }

    @MainActor private func reload() async {
        working = true
        defer { if !Task.isCancelled { working = false } }
        let offset = page == 0 ? 0 : visible.count
        var params = scope.params
        params["query"] = .string(String(query.prefix(500)))
        params["view"] = .string(libraryView)
        if offset > 0 {
            params["offset"] = .number(Double(offset))
            params["snapshot"] = records["snapshot"]
        }
        do {
            if !query.isEmpty && offset == 0 { try await Task.sleep(for: .milliseconds(220)) }
            try Task.checkCancellation()
            let next = try await app.learningRequest("learning_list", params, scope: scope)
            try Task.checkCancellation()
            guard next["schema"].text == "proto_mind.project_learning.v1", decisionHashValue(next["snapshot"].text)
            else { throw projectMemoryError() }
            guard next["offset"].integer == offset, (offset == 0 || next["snapshot"] == records["snapshot"]) else {
                throw projectMemoryError()
            }
            records = next
            visible = (offset == 0 ? [] : visible) + next["items"].items
            issue = nil
            limit = offset + 12
        } catch {
            if !Task.isCancelled { issue = error.localizedDescription; records = .null; visible = [] }
        }
    }

    @MainActor private func apply(_ action: String, to item: JSONValue) async {
        guard editID == nil else { return }
        editID = item.learningID
        defer { editID = nil }
        var params = scope.params
        params["action"] = .string(action)
        params["id"] = item["id"]
        params["record_hash"] = item["record_hash"]
        params["snapshot"] = records["snapshot"]
        do {
            _ = try await app.learningRequest("learning_feedback", params, scope: scope)
            refresh = UUID()
        } catch { issue = error.localizedDescription }
    }
}

private struct LearningRow: View {
    @ObservedObject var app: AppModel
    let scope: LearningScope
    let item: JSONValue
    let act: (String) -> Void
    var body: some View {
        DisclosureGroup {
            VStack(alignment: .leading, spacing: 10) {
                LearningContent(row: item)
                if !item["sources"].items.isEmpty && item["origin"].text != "manual" {
                    LearningSourceList(app: app, scope: scope, item: item)
                } else if item["origin"].text == "manual" {
                    Text(item["basis"].text).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
                } else {
                    let origin = item["origin"].text == "automatic"
                        ? L10n.pick("Сохранено автоматически", "Saved automatically")
                        : L10n.pick("Сохранено после проверки", "Saved after review")
                    DisclosureGroup(origin + " · " + item["provider"].text.capitalized) {
                        Text(item["basis"].text).textSelection(.enabled)
                    }.font(.caption).foregroundStyle(.secondary)
                }
                if item["state"].text != "history" {
                    let seen = String(item["used"].integer) + (item["used"].integer >= 3 ? "+" : "")
                    Text(L10n.pick("Подобрано \(seen) · Помогло \(item["helpful"].integer) · Не помогло \(item["unhelpful"].integer)",
                                   "Selected \(seen) · Helpful \(item["helpful"].integer) · Unhelpful \(item["unhelpful"].integer)"))
                        .font(.caption).foregroundStyle(.secondary)
                }
                if item["state"].text == "active" {
                    HStack {
                        Button { act("helpful") } label: { Label(L10n.pick("Помогло", "Helpful"), systemImage: "hand.thumbsup") }
                        Button { act("unhelpful") } label: { Label(L10n.pick("Не помогло", "Unhelpful"), systemImage: "hand.thumbsdown") }
                        Spacer()
                        Menu {
                            Button(L10n.pick("Устарело", "Outdated")) { act("stale") }
                            Button(L10n.pick("Убрать из автоподбора", "Hide from recall")) { act("archive") }
                            Button(L10n.pick("Сбросить оценки", "Clear ratings")) { act("reset") }
                        } label: { Image(systemName: "ellipsis") }.fixedSize()
                    }.controlSize(.small)
                } else if item["state"].text != "history" {
                    Button(L10n.pick("Вернуть в подбор", "Restore to recall")) { act("restore") }
                }
            }.padding(.vertical, 8)
        } label: {
            VStack(alignment: .leading, spacing: 4) {
                Text((item["fields"]["symptom"].text.isEmpty ? item["content"] : item["fields"]["symptom"]).text)
                    .lineLimit(2).frame(maxWidth: .infinity, alignment: .leading)
                Text(learningStatus(item) + "  ·  " + learningEvidence(item["verification"].text) + "  ·  " + learningDate(item))
                    .font(.caption).foregroundStyle(.secondary)
                if !item["connections"].items.isEmpty {
                    Label(L10n.pick("Связь с другим чатом", "Related conversation"), systemImage: "link")
                        .font(.caption).foregroundStyle(.teal)
                }
            }.padding(.vertical, 3)
        }
    }
}
