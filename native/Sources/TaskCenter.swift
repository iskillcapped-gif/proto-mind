import SwiftUI

/// Each control holds the identity of the turn that was visible at click time.
struct TaskCenterEntry: Identifiable {
    enum Phase: Int {
        case question, controlling, queued, running, changed, scheduled, attention, ready
        var icon: String {
            switch self {
            case .question: "questionmark.bubble"
            case .controlling: "cursorarrow.motionlines"
            case .queued: "hourglass"
            case .running: "waveform.path"
            case .changed, .attention: "exclamationmark.circle"
            case .scheduled: "clock"
            case .ready: "checkmark.circle"
            }
        }
        var tint: Color {
            switch self {
            case .question: .indigo
            case .changed, .attention: .orange
            case .scheduled, .queued: .secondary
            default: .teal
            }
        }
    }

    let chat: Conversation
    let phase: Phase
    let status: String
    let run: String?
    let questions: [WorkspaceAgentQuestion]
    var id: UUID { chat.id }
    @MainActor func subtitle(_ app: AppModel) -> String {
        let project = chat.workspacePath.map { URL(fileURLWithPath: $0).lastPathComponent } ?? L10n.pick("Без проекта", "No project")
        let context = ConversationComposerContext(app: app, id: chat.id)
        let name = chat.provider == "codex" ? context.modelLabel : context.localLabel
        return project + " · " + name
    }

    @MainActor static func list(_ app: AppModel) -> [Self] {
        let queue = app.computerUse.queue, limits = app.limitContinuations
        return app.listedConversations.compactMap { chat -> Self? in
            guard !chat.archived else { return nil }
            let state = app.executions[chat.id]
            let questions = state?.currentQuestions ?? []
            let phase: Phase, status: String
            if state?.pendingHomeAssignments.first?.messenger == true {
                phase = .question; status = L10n.pick("Подтвердите отправку", "Review message")
            } else if !questions.isEmpty {
                phase = .question; status = L10n.pick("Ждёт ответа", "Needs your reply")
            } else if let state, state.running {
                if queue.owner?.conversation == chat.id || state.agentItems.contains(where: {
                    $0["kind"].text == "computerUse" && $0["status"].text == "inProgress"
                }) {
                    phase = .controlling; status = L10n.pick("Управляет Mac", "Using Mac")
                } else if queue.waiting.contains(where: { $0.conversation == chat.id }) {
                    phase = .queued; status = L10n.pick("Ждёт управления Mac", "Waiting for Mac input")
                } else {
                    phase = .running; status = state.status
                }
            } else if let date = limits.scheduled[chat.id] {
                phase = .scheduled; status = L10n.pick("После сброса · ", "After reset · ") + LimitContinuationRow.time(date)
            } else if limits.needsConfirmation.contains(chat.id), app.limitInterruption(in: chat.id) != nil {
                phase = .changed; status = L10n.pick("Подтвердите продолжение", "Confirm continuation")
            } else if app.limitInterruption(in: chat.id) != nil {
                phase = .attention
                status = L10n.pick("Лимит Claude · открыть варианты", "Claude limit · review options")
            } else if let entry = app.responseAttention.entry(for: chat) {
                phase = entry.needsAttention ? .attention : .ready; status = entry.label
            } else { return nil }
            return Self(chat: chat, phase: phase, status: status, run: state?.activeRunID, questions: questions)
        }.sorted { a, b in
            a.phase == b.phase ? a.chat.updatedAt > b.chat.updatedAt : a.phase.rawValue < b.phase.rawValue
        }
    }
}

struct CoreTaskButton: View {
    @ObservedObject var app: AppModel
    @State private var presented = false
    var body: some View {
        Button { presented.toggle() } label: {
            Image(systemName: "list.bullet.rectangle").frame(width: 26, height: 22).contentShape(Rectangle())
        }
        .help(L10n.pick("Центр задач", "Task center"))
        .accessibilityLabel(L10n.pick("Центр задач", "Task center"))
        .popover(isPresented: $presented) {
            TaskCenterView(app: app, limits: app.limitContinuations, input: app.computerUse.queue) { presented = false }
                .onAppear { app.desktop.beginCoreInteraction() }
                .onDisappear { app.desktop.endCoreInteraction() }
        }
    }
}

struct TaskCenterView: View {
    @ObservedObject var app: AppModel
    @ObservedObject var limits: LimitContinuations
    @ObservedObject var input: ComputerInputQueue
    var close: () -> Void
    @State private var failure: String?
    var body: some View {
        let rows = TaskCenterEntry.list(app)
        VStack(spacing: 0) {
            HStack {
                PanelHeading(title: L10n.pick("Центр задач", "Task center"), symbol: "checklist", compact: true)
                Text(String(rows.count)).font(.system(size: 12, weight: .semibold).monospacedDigit()).foregroundStyle(PanelDesign.tint)
                    .padding(.horizontal, 7).padding(.vertical, 3).background(PanelDesign.tint.opacity(0.1), in: Capsule())
                Spacer()
                Button(action: close) { Image(systemName: "xmark").frame(width: 22, height: 22) }
                    .buttonStyle(.nativeHover(minSize: 26)).accessibilityLabel(L10n.pick("Закрыть", "Close"))
            }.padding(.horizontal, 16).padding(.vertical, 10)
            Divider()
            if let failure { Text(failure).foregroundStyle(.orange).font(.caption).padding(10) }
            if rows.isEmpty {
                Label(L10n.pick("Все задачи просмотрены", "All caught up"), systemImage: "checkmark.circle")
                    .foregroundStyle(.secondary).padding(30)
            } else {
                ScrollView {
                    VStack(spacing: 0) {
                        ForEach(rows) { row in
                            task(row)
                            if row.id != rows.last?.id { Divider().padding(.leading, 45) }
                        }
                    }
                }.frame(height: min(440, CGFloat(rows.count * 86 + rows.reduce(0) { $0 + $1.questions.count } * 169)))
            }
        }.frame(width: 356)
    }

    private func open(_ row: TaskCenterEntry) {
        guard app.canNavigateConversations, app.conversations.contains(where: { $0.id == row.id && !$0.archived }) else { return }
        close()
        if let item = app.pendingTaskQuestions.first(where: { $0.conversationID == row.id }) { app.openPendingQuestion(item) }
        else if row.run == nil, app.responseAttention.entry(for: row.chat) != nil { app.openUnreadResponse(row.chat) }
        else if app.presentations.dismissAll() {
            app.conversationRouting.activate(nil)
            app.returnToConversation(row.id)
            app.presentations.reveal()
        }
    }

    private func task(_ row: TaskCenterEntry) -> some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack(spacing: 8) {
                Button { open(row) } label: {
                    HStack(alignment: .top, spacing: 10) {
                        PanelIcon(name: row.phase.icon, size: 29, tint: row.phase.tint)
                        VStack(alignment: .leading, spacing: 3) {
                            Text(verbatim: row.chat.displayTitle).fontWeight(.medium)
                            Text(verbatim: row.subtitle(app)).font(.caption).foregroundStyle(.secondary)
                            Text(row.status).font(.caption).foregroundStyle(row.phase.tint)
                        }.lineLimit(1).frame(maxWidth: .infinity, alignment: .leading)
                    }.contentShape(Rectangle())
                }.buttonStyle(.plain).disabled(!app.canNavigateConversations)
                if let run = row.run, let state = app.executions[row.id] {
                    Button {
                        Task { @MainActor in
                            guard state.activeRunID == run else { return }
                            do { try await app.requestStop(state, run: run) }
                            catch { failure = error.localizedDescription }
                        }
                    } label: { Image(systemName: "stop.circle").frame(width: 26, height: 26) }
                        .buttonStyle(.nativeHover).help(L10n.pick("Остановить задачу", "Stop task"))
                        .accessibilityLabel(L10n.pick("Остановить задачу", "Stop task"))
                } else if row.phase == .scheduled {
                    Button(L10n.text("Отмена")) { limits.cancel(row.id) }.controlSize(.small)
                }
            }
            ForEach(row.questions) { item in
                VStack(alignment: .leading, spacing: 6) {
                    Text(verbatim: item.text).font(.callout).lineLimit(3).help(item.text)
                    ForEach(item.options, id: \.self) { option in
                        Button {
                            guard let state = app.executions[row.id] else { return }
                            do {
                                try app.recordDesktopAnswer(option, question: item, state: state)
                                failure = nil
                            } catch { failure = error.localizedDescription }
                        } label: { Text(verbatim: option).lineLimit(2).frame(maxWidth: .infinity) }
                            .buttonStyle(PanelActionStyle())
                    }
                    Button(L10n.pick("Ответить в чате", "Reply in chat")) { open(row) }.buttonStyle(.plain).foregroundStyle(PanelDesign.tint).padding(.vertical, 4)
                }.padding(.leading, 39)
            }
        }.padding(.horizontal, 15).padding(.vertical, 12)
    }
}
