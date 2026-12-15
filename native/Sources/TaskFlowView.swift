import SwiftUI

private func localizedMode(_ mode: String) -> String {
    switch mode {
    case "full_access": return L10n.text("Доступ к Mac")
    case "project": return L10n.pick("В проекте", "Project")
    default: return L10n.text("Только чат")
    }
}

private func hint(_ label: String) -> some View {
    Text(label).font(.system(size: 12)).lineSpacing(2).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
}

private func taskCard<Content: View>(_ icon: String, _ title: String, @ViewBuilder content: () -> Content) -> some View {
    VStack(alignment: .leading, spacing: 10) {
        Label(title, systemImage: icon).font(.system(size: 13, weight: .semibold)).foregroundStyle(PanelDesign.tint)
        content()
    }.frame(maxWidth: .infinity, alignment: .leading).panelCard()
}

/// Shared by the main chat and the two floating companion composers.
struct ChatFlowButton: View {
    @ObservedObject var app: AppModel
    let chat: Conversation
    @Binding var show: Bool
    private var flow: ChatFlow { app.executions[chat.id]?.flow ?? ChatFlow() }
    private var usage: JSONValue? {
        if flow.activeLink != nil { return flow.context }
        return chat.latestCodexMessage(app.accessMode(chat))?.codexUsage
    }
    var body: some View {
        Button { show = true } label: {
            HStack(spacing: 5) {
                if let usage, usage["window"].integer > 0 {
                    ZStack {
                        Circle().stroke(Color.secondary.opacity(0.22), lineWidth: 2)
                        Circle().trim(from: 0, to: 1 - Double(usage["remaining"].integer) / 100)
                            .stroke(usage["remaining"].integer < 12 ? Color.orange : PanelDesign.tint,
                                    style: StrokeStyle(lineWidth: 2, lineCap: .round)).rotationEffect(.degrees(-90))
                    }.frame(width: 14, height: 14)
                    Text("\(100 - usage["remaining"].integer)%").font(.caption.monospacedDigit())
                } else { Image(systemName: "list.bullet.rectangle").font(.system(size: 15)) }
                if !chat.nextTasks.isEmpty {
                    Text("\(chat.nextTasks.count)").font(.system(size: 10, weight: .semibold)).monospacedDigit()
                        .foregroundStyle(PanelDesign.tint).padding(3).background(PanelDesign.tint.opacity(0.12), in: Circle())
                }
            }.foregroundStyle(.secondary).padding(.horizontal, 4).frame(minWidth: 28, minHeight: 32).contentShape(Rectangle())
        }.buttonStyle(.nativeHover)
            .help(L10n.pick("Задачи, занятый контекст и очередь", "Tasks, context used and queue"))
            .accessibilityLabel(L10n.pick("Задачи и контекст", "Tasks and context"))
    }
}

struct TaskFlowStrip: View {
    @ObservedObject var app: AppModel
    let chat: Conversation
    @Binding var show: Bool
    private var state: ConversationExecution? { app.executions[chat.id] }
    private var flow: ChatFlow { state?.flow ?? ChatFlow() }
    private var context: ConversationComposerContext { .init(app: app, id: chat.id) }

    var body: some View {
        if let branch = chat.pendingBranch {
            HStack {
                Image(systemName: "arrow.triangle.branch").foregroundStyle(PanelDesign.tint)
                VStack(alignment: .leading, spacing: 2) {
                    Text(L10n.pick("Ветка · ", "Branch · ") + branch.title).lineLimit(1)
                    Text((branch.isolated ? L10n.pick("Копия Git", "Git worktree") : L10n.pick("Общие файлы", "Shared files"))
                         + " · " + localizedMode(branch.link.mode)).foregroundStyle(.secondary)
                }
                Spacer(minLength: 4)
                if app.accessMode(chat) != branch.link.mode { Text(L10n.pick("Выберите доступ", "Select access")).foregroundStyle(.orange) }
                Button { app.detachPendingBranch(chat.id) } label: { Image(systemName: "xmark") }
                    .buttonStyle(.nativeHover).help(L10n.pick("Начать без ветки", "Start without branching")).disabled(context.busy)
            }.font(.caption).padding(.horizontal, 6)
        }
        if let approval = flow.approval {
            HStack {
                Label(L10n.pick("Нужно разрешение", "Approval needed"), systemImage: "lock.shield").foregroundStyle(.orange)
                Spacer(minLength: 4)
                Button(L10n.pick("Отклонить", "Decline")) {
                    Task { await app.codexLive(chat.id, action: "approval", fields: ["challenge": approval["challenge"], "allow": .bool(false)]) }
                }.disabled(flow.deciding)
                Button(L10n.pick("Проверить", "Review")) { show = true }.buttonStyle(PanelActionStyle(prominent: true))
            }.font(.callout).padding(.horizontal, 5)
        } else if state?.running == true && !flow.maintaining {
            working
        } else if let link = chat.missingCodexAnswer?.codexLink, !context.busy {
            Button { Task { await app.codexAction(chat.id, action: "recover", link: link) } } label: {
                Label(L10n.pick("Проверить, сохранился ли ответ", "Check for a saved reply"), systemImage: "arrow.counterclockwise.circle")
            }.buttonStyle(.nativeHover).font(.callout).foregroundStyle(PanelDesign.tint)
        } else if !chat.nextTasks.isEmpty || app.exhaustedGoal(chat) || flow.maintaining {
            Button { show = true } label: {
                Label(flow.maintaining ? (state?.status ?? "Codex") : app.exhaustedGoal(chat)
                    ? L10n.pick("Бюджет цели исчерпан", "Goal budget reached")
                    : L10n.pick("В очереди · \(chat.nextTasks.count)", "Queued · \(chat.nextTasks.count)"),
                      systemImage: flow.maintaining ? "clock" : "pause.circle")
            }.buttonStyle(.nativeHover).font(.caption).foregroundStyle(.secondary)
        }
        if !flow.summary.isEmpty && !show {
            HStack {
                Button { show = true } label: { Text(flow.summary).lineLimit(2).multilineTextAlignment(.leading) }
                Spacer(minLength: 0)
                Button { state?.flow.summary = "" } label: { Image(systemName: "xmark") }
            }.buttonStyle(.nativeHover).foregroundStyle(.secondary).font(.caption)
        }
    }

    private var working: some View {
        HStack(spacing: 8) {
            Button { show = true } label: {
                Label(flow.applied.isEmpty ? L10n.pick("Ход работы", "Task controls") : flow.applied,
                      systemImage: "waveform.path").lineLimit(1)
            }.help(L10n.pick("Вопрос по ходу, модель и процессы", "Ask, switch models and see processes"))
            Spacer(minLength: 0)
            if context.hasInput && context.canUpdate {
                Text(L10n.pick("↩ Уточнить", "↩ Steer")).foregroundStyle(.secondary).lineLimit(1)
            }
            if context.hasInput {
                Button { app.queueNext(chat.id) } label: {
                    Label(L10n.pick("Следом", "Queue next"), systemImage: "text.append")
                }.foregroundStyle(PanelDesign.tint)
                    .disabled(context.hasAttachments || !chat.pendingCriteria.isEmpty || chat.draftContinuation != nil
                        || app.preparedSkillTasks[chat.id] != nil || !(app.projectNoteSelections[chat.id] ?? []).isEmpty
                        || !NextTask.valid(context.draft) || chat.nextTasks.count >= NextTask.limit || flow.cancelled)
                    .help(L10n.pick("Отправить текст отдельной задачей после ответа. Вложения в очередь не входят.",
                                    "Send text as a separate task after this reply. Attachments cannot be queued."))
            }
            if !chat.nextTasks.isEmpty {
                Button { show = true } label: { Label("\(chat.nextTasks.count)", systemImage: flow.lease == nil ? "pause.fill" : "list.number") }
            }
        }.font(.system(size: 12)).buttonStyle(.nativeHover).foregroundStyle(.secondary).padding(.horizontal, 5)
    }
}

struct TaskFlowView: View {
    @ObservedObject var app: AppModel
    let id: UUID
    let close: () -> Void
    private var state: ConversationExecution? { app.executions[id] }
    private var flow: ChatFlow { state?.flow ?? ChatFlow() }
    private var running: Bool { state?.running == true }
    private var chat: Conversation? { app.conversations.first { $0.id == id } }
    @State private var available = Set<String>()
    @State private var discoveryError = ""
    var previewCapabilities: Set<String>? = nil

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                PanelHeading(title: L10n.pick("Задачи и контекст", "Tasks and context"), symbol: "square.stack.3d.up", compact: true)
                Spacer(minLength: 5)
                Button(action: close) { Image(systemName: "xmark") }.buttonStyle(.nativeHover).keyboardShortcut(.cancelAction)
            }.padding(16)
            Divider()
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    if let chat {
                        if let approval = flow.approval { ApprovalCard(app: app, id: id, request: approval, deciding: flow.deciding) }
                        if !flow.summary.isEmpty { Text(flow.summary).font(.callout).textSelection(.enabled).foregroundStyle(.secondary) }
                        if flow.maintaining {
                            HStack {
                                ProgressView().controlSize(.small)
                                Text(state?.status ?? "Codex")
                                Spacer()
                                Button(L10n.pick("Остановить", "Stop")) { Task { await app.stop(conversationID: id) } }
                                    .disabled(state?.requestID == nil || flow.cancelled)
                            }.panelCard()
                        }
                        if flow.activeLink != nil { LiveControlCard(app: app, chat: chat, flow: flow) }
                        if !flow.separateAnswer.isEmpty && flow.questionLink?.matches(chat) == true {
                            taskCard("bubble.left", L10n.pick("Отдельный ответ", "Separate answer")) {
                                Text(flow.separateAnswer).textSelection(.enabled).lineSpacing(3)
                                Button(L10n.pick("Скрыть ответ", "Dismiss answer")) { state?.flow.clearQuestion() }
                                    .buttonStyle(PanelActionStyle())
                            }
                        }
                        if !chat.nextTasks.isEmpty || chat.provider != "codex" {
                            NextTaskCard(app: app, chat: chat, playing: flow.lease != nil)
                        }
                        if chat.provider == "codex" { tools(chat) }
                    }
                }.font(.system(size: 13)).padding(16).frame(maxWidth: .infinity, alignment: .leading)
            }
        }.workspacePageSize(width: 530, height: 620)
            .task(id: id) {
                guard chat?.provider == "codex", previewCapabilities == nil else { return }
                do {
                    let result = try await app.serviceClient.request("codex_capabilities")
                    available = Set(result["capabilities"].items.map(\.text))
                    if available.isEmpty { discoveryError = L10n.pick("Проверьте версию Codex CLI.", "Check your Codex CLI version.") }
                } catch { discoveryError = error.localizedDescription }
            }
    }

    @ViewBuilder private func tools(_ chat: Conversation) -> some View {
        let last = chat.latestCodexMessage(app.accessMode(chat))
        let link = last?.codexLink
        let caps = previewCapabilities ?? available
        if !discoveryError.isEmpty { Text(discoveryError).font(.caption).foregroundStyle(.secondary) }
        if !running, let failed = chat.missingCodexAnswer?.codexLink {
            Button(L10n.pick("Проверить, сохранился ли ответ", "Check for a saved reply")) {
                Task { await app.codexAction(id, action: "recover", link: failed) }
            }.buttonStyle(PanelActionStyle())
        }
        ContextMeterCard(app: app, chat: chat, usage: flow.activeLink != nil ? flow.context : last?.codexUsage,
                         link: link, canCompact: caps.contains("compact") && last?.codexCompacted != true)
        if let link, caps.contains("goal") || chat.sessionGoal != nil {
            SessionGoalCard(app: app, chat: chat, link: link, running: running)
        }
        if chat.workspacePath != nil, caps.contains("review") || !flow.review.isEmpty {
            taskCard("checklist", L10n.pick("Проверка кода", "Code review")) {
                hint(L10n.pick("Незакоммиченные изменения Git. Отдельный запрос Codex с чтением проекта. Расходует лимит.",
                               "Review uncommitted Git changes in a separate read-only Codex request. Uses quota."))
                Button(L10n.pick("Проверить изменения", "Review changes")) {
                    Task { await app.codexAction(id, action: "review") }
                }.buttonStyle(PanelActionStyle()).disabled(running || !app.cloudConsent)
                if !flow.review.isEmpty && flow.reviewWorkspace == chat.workspacePath && flow.reviewAccountID == chat.codexAccountID {
                    Text(flow.review).textSelection(.enabled).lineSpacing(3)
                }
            }
        }
        if !running && chat.nextTasks.isEmpty { NextTaskCard(app: app, chat: chat, playing: false) }
    }
}

private struct ApprovalCard: View {
    @ObservedObject var app: AppModel
    let id: UUID
    let request: JSONValue
    let deciding: Bool
    var body: some View {
        taskCard("lock.shield", L10n.pick("Разрешить один раз?", "Allow once?")) {
            hint(L10n.pick("Запрос выходит за обычные права проекта. Разрешённая команда может изменить файлы за его пределами или выйти в сеть.",
                           "This goes beyond normal project access. Approval may allow changes outside the project or network access."))
            if !request["reason"].text.isEmpty { Text(request["reason"].text).textSelection(.enabled) }
            Text(verbatim: request["details"].text).font(.system(size: 12, design: .monospaced))
                .textSelection(.enabled).fixedSize(horizontal: false, vertical: true).frame(maxWidth: .infinity, alignment: .leading)
            PanelWrap(spacing: 8) {
                ForEach([false, true], id: \.self) { allow in
                    Button(allow ? L10n.pick("Разрешить один раз", "Allow once") : L10n.pick("Отклонить", "Decline")) {
                        Task { await app.codexLive(id, action: "approval", fields: ["challenge": request["challenge"], "allow": .bool(allow)]) }
                    }.buttonStyle(PanelActionStyle(prominent: !allow)).disabled(deciding)
                }
            }
        }.id(request["challenge"].text)
    }
}


private struct ContextMeterCard: View {
    @ObservedObject var app: AppModel
    let chat: Conversation
    let usage: JSONValue?
    let link: CodexTurnLink?
    let canCompact: Bool
    var body: some View {
        taskCard("circle.dashed", L10n.pick("Контекст чата", "Chat context")) {
            if let usage {
                let used = usage["used"].integer
                let window = usage["window"].integer
                HStack {
                    Text(used.formatted() + (window > 0 ? " / " + window.formatted() : "") + L10n.pick(" токенов", " tokens")).monospacedDigit()
                    Spacer(minLength: 0)
                    if window > 0 { Text("≈ \(100 - usage["remaining"].integer)%").monospacedDigit() }
                }
                if window > 0 {
                    ProgressView(value: Double(100 - usage["remaining"].integer), total: 100).tint(PanelDesign.tint)
                }
                hint(L10n.pick("Оценка занятого окна последнего шага. Лимиты подписки доступны в меню.",
                               "Estimated context used by the last step. Subscription limits are in the menu."))
            } else { hint(L10n.pick("Оценка появится после следующего ответа Codex.", "An estimate will appear after the next Codex reply.")) }
            if let link, canCompact {
                Button(L10n.pick("Сжать сейчас", "Compact now")) {
                    Task { await app.codexAction(chat.id, action: "compact", link: link) }
                }.buttonStyle(PanelActionStyle()).disabled(app.isRunning(chat.id) || !app.cloudConsent || app.executions[chat.id]?.flow.compacted == link.runID)
                hint(L10n.pick("Codex сократит контекст модели. Переписка в PM сохранится. Расходует лимит.",
                               "Codex will summarize the model context. Your PM transcript stays intact. Uses quota."))
            }
        }
    }
}

private struct NextTaskCard: View {
    @ObservedObject var app: AppModel
    let chat: Conversation
    let playing: Bool
    @State private var editID: UUID?
    @State private var edit = ""
    var body: some View {
        taskCard("list.number", L10n.pick("Следом", "Queue")) {
            if chat.nextTasks.isEmpty {
                hint(L10n.pick("Пока идёт работа, введите текст и нажмите «Следом». Return добавляет уточнение к текущей задаче, если модель его поддерживает.",
                               "While a task runs, enter text and choose Queue next. Return steers the current task when supported."))
            } else {
                HStack {
                    Text(playing ? L10n.pick("После ответа", "After this reply") : L10n.pick("На паузе", "Paused")).foregroundStyle(.secondary)
                    Spacer()
                    Button(playing ? L10n.pick("Пауза", "Pause") : L10n.pick("Продолжить", "Resume")) {
                        if playing { app.pauseNextTasks(chat.id) } else { app.resumeNextTasks(chat.id) }
                    }.buttonStyle(PanelActionStyle()).disabled(editID != nil || (!playing && app.exhaustedGoal(chat)))
                }
                ForEach(Array(chat.nextTasks.enumerated()), id: \.element.id) { i, task in
                    Divider()
                    if editID == task.id {
                        TextField(L10n.pick("Задача", "Task"), text: $edit, axis: .vertical).lineLimit(1...6)
                        HStack {
                            Button(L10n.pick("Отмена", "Cancel")) { editID = nil }
                            Button(L10n.pick("Сохранить", "Save")) {
                                if app.updateQueue(chat.id, { items in
                                    if let pos = items.firstIndex(where: { $0.id == task.id }) {
                                        items[pos].text = edit.trimmingCharacters(in: .whitespacesAndNewlines)
                                    }
                                }) { editID = nil }
                            }.disabled(!NextTask.valid(edit))
                        }.buttonStyle(PanelActionStyle())
                    } else {
                        HStack(spacing: 4) {
                            Text("\(i + 1)").monospacedDigit().foregroundStyle(.secondary)
                            Text(task.text).lineLimit(3).frame(maxWidth: .infinity, alignment: .leading).help(task.text)
                            Button { move(task.id, -1) } label: { Image(systemName: "chevron.up") }.disabled(i == 0).help(L10n.pick("Выше", "Move up"))
                            Button { move(task.id, 1) } label: { Image(systemName: "chevron.down") }.disabled(i + 1 == chat.nextTasks.count).help(L10n.pick("Ниже", "Move down"))
                            Button { app.pauseNextTasks(chat.id); edit = task.text; editID = task.id } label: { Image(systemName: "pencil") }.help(L10n.pick("Изменить", "Edit"))
                            Button { app.updateQueue(chat.id) { $0.removeAll { $0.id == task.id } } } label: { Image(systemName: "trash") }.help(L10n.pick("Удалить", "Remove"))
                        }.buttonStyle(.nativeHover(minSize: 23)).disabled(editID != nil)
                    }
                }
                hint(L10n.pick("Продолжение использует текущую модель и доступ этого чата. После сбоя или перезапуска очередь ждёт вас.",
                               "Resume uses this chat’s current model and access. The queue pauses after a failure or restart."))
            }
        }
    }

    func move(_ id: UUID, _ offset: Int) {
        app.updateQueue(chat.id) { items in
            if let i = items.firstIndex(where: { $0.id == id }), items.indices.contains(i + offset) { items.swapAt(i, i + offset) }
        }
    }
}

private struct SessionGoalCard: View {
    @ObservedObject var app: AppModel
    let chat: Conversation
    let link: CodexTurnLink
    let running: Bool
    @State private var objective = ""
    @State private var budget = "100000"
    var body: some View {
        taskCard("scope", L10n.pick("Цель сессии", "Session goal")) {
            if let goal = chat.sessionGoal {
                Text(goal.objective).textSelection(.enabled)
                let matches = goal.link.matches(chat) && goal.link.mode == link.mode
                if matches {
                    ProgressView(value: Double(min(goal.budget, goal.spent)), total: Double(goal.budget)).tint(PanelDesign.tint)
                    Text("≈ \(goal.spent.formatted()) / \(goal.budget.formatted()) · \(goal.seconds / 60) " +
                         L10n.pick("мин", "min")).monospacedDigit()
                    if goal.exhausted { hint(L10n.pick("Бюджет достигнут. Очередь на паузе.", "Budget reached. Queue paused.")) }
                    PanelWrap {
                        if !goal.exhausted {
                            Button(goal.paused ? L10n.pick("Продолжить цель", "Resume goal") : L10n.pick("Пауза", "Pause")) {
                                app.toggleSessionGoal(chat.id)
                            }.disabled(running)
                        }
                        Button(L10n.pick("Завершить цель", "End goal")) {
                            Task { await app.codexAction(chat.id, action: "goal_clear", link: goal.link) }
                        }.disabled(running)
                    }.buttonStyle(PanelActionStyle())
                } else { hint(L10n.pick("Для этой цели нужен исходный аккаунт и режим.", "Switch back to the original account and access mode.")) }
            } else {
                TextField(L10n.pick("Чего хотим добиться?", "What is the goal?"), text: $objective, axis: .vertical)
                    .lineLimit(1...5).textFieldStyle(.plain).panelCard(padding: 10)
                PanelWrap {
                    Text(L10n.pick("Бюджет токенов", "Token budget")).foregroundStyle(.secondary)
                    TextField("100000", text: $budget).frame(width: 96)
                    Button(L10n.pick("Задать цель", "Set goal")) {
                        let fields: [String: JSONValue] = ["objective": .string(objective), "budget": .number(Double(Int(budget) ?? 0))]
                        Task { await app.codexAction(chat.id, action: "goal_set", link: link, fields: fields) }
                    }.buttonStyle(PanelActionStyle()).disabled(running || objective.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                         || objective.unicodeScalars.count > 2000 || !(100...1_000_000_000).contains(Int(budget) ?? 0))
                }
            }
            hint(L10n.pick("PM добавляет цель к следующим запросам. По оценке расхода он остановит очередь после ответа. Это мягкий порог, без автономного запуска.",
                           "PM includes the goal in later prompts and pauses the queue after a reply reaches the estimated token budget. No autonomous turns."))
        }
    }
}

private struct LiveControlCard: View {
    @ObservedObject var app: AppModel
    let chat: Conversation
    let flow: ChatFlow
    @State private var question = ""
    @State private var requested = ""
    @State private var effort = ""
    private var caps: Set<String> { flow.capabilities }
    private var options: [CodexModelOption] { flow.models.isEmpty ? app.codexModels(for: chat.id) : flow.models }
    private var choice: CodexModelOption? { options.first { $0.id == requested } }
    private var context: ConversationComposerContext { .init(app: app, id: chat.id) }
    private var savedLabel: String { options.first { $0.id == chat.model }?.displayName ?? context.modelLabel }
    var body: some View {
        if caps.contains("switch") && !options.isEmpty { switchCard }
        if caps.contains("ask") {
            taskCard("bubble.left.and.text.bubble.right", L10n.pick("Спросить по ходу", "Ask while working")) {
                TextField(L10n.pick("Почему выбран этот подход?", "Why this approach?"), text: $question, axis: .vertical)
                    .lineLimit(1...5).textFieldStyle(.plain).panelCard(padding: 10)
                PanelWrap {
                    Button(flow.pending == "ask" ? L10n.pick("Жду ответ…", "Asking…") : L10n.pick("Спросить отдельно", "Ask separately")) {
                        let text = question
                        Task { await app.codexLive(chat.id, action: "ask", fields: ["text": .string(text)]) }
                    }.buttonStyle(PanelActionStyle()).disabled(question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                        || question.unicodeScalars.count > 4000 || !flow.pending.isEmpty || flow.approval != nil || !app.cloudConsent)
                }
                hint(L10n.pick("Дополнительный запрос расходует лимит. Вопрос не меняет текущую задачу.",
                               "Uses quota for a separate answer. Leaves the current task unchanged."))
            }
        }
        if caps.contains("terminals") {
            taskCard("terminal", L10n.pick("Процессы Codex", "Codex processes")) {
                Button(L10n.pick("Показать нагрузку", "Check usage")) { Task { await app.codexLive(chat.id, action: "terminals") } }
                    .buttonStyle(PanelActionStyle()).disabled(!flow.pending.isEmpty)
                if let reply = flow.terminals {
                    if reply["rows"].items.isEmpty { hint(L10n.pick("В чате нет фоновых терминалов.", "No background terminals in this chat.")) }
                    if !reply["rows"].items.isEmpty {
                        hint(L10n.pick("Команды фоновых терминалов", "Background terminal commands"))
                        metricRows(reply["rows"])
                        if reply["more"].flag { hint(L10n.pick("Показаны первые 50", "Showing the first 50")) }
                    }
                    if !reply["processes"].items.isEmpty {
                        hint(L10n.pick("Процесс Codex и его дочерние процессы на Mac", "Codex and its child processes on this Mac"))
                        metricRows(reply["processes"])
                    }
                }
            }
        }
    }

    private func metricRows(_ rows: JSONValue) -> some View {
        ForEach(Array(rows.items.enumerated()), id: \.offset) { _, row in
            HStack {
                Text(row["command"].text).lineLimit(1)
                if !row["pid"].isNull { Text("#\(row["pid"].integer)") }
                Spacer()
                if case .number(let value) = row["cpu"] { Text(String(format: "%.1f%% CPU", value)) }
                if !row["rss_kb"].isNull { Text(String(format: "%.1f MiB", Double(row["rss_kb"].integer) / 1024)) }
            }.font(.system(size: 12).monospacedDigit())
        }
    }

    private var switchCard: some View {
        taskCard("arrow.triangle.2.circlepath", L10n.pick("До конца ответа", "For this reply")) {
            hint(L10n.pick("Выбрано в чате · ", "Chat selection · ") + savedLabel + " · " + context.effortLabel)
            if !flow.applied.isEmpty { Text(L10n.pick("CLI принял · ", "CLI accepted · ") + flow.applied) }
            if !flow.rerouted.isEmpty { Text(L10n.pick("Перенаправлено · ", "Rerouted · ") + flow.rerouted) }
            Picker(L10n.pick("Модель", "Model"), selection: $requested) {
                Text(L10n.pick("Выбрать модель", "Choose a model")).tag("")
                ForEach(options) { Text($0.displayName).tag($0.id) }
            }.disabled(flow.pending == "switch")
                .onChange(of: requested) { _, _ in effort = choice?.defaultEffort?.rawValue ?? "" }
            if let choice, !choice.efforts.isEmpty {
                Picker(L10n.pick("Усилие", "Effort"), selection: $effort) {
                    Text(L10n.pick("Авто", "Auto")).tag("")
                    ForEach(choice.efforts) { Text($0.title).tag($0.rawValue) }
                }.disabled(flow.pending == "switch")
            }
            Button(flow.pending == "switch" ? L10n.pick("Переключаю…", "Switching…") : L10n.pick("Переключить со следующего шага", "Switch from the next step")) {
                let params: [String: JSONValue] = ["model": .string(requested), "effort": .string(effort)]
                Task { await app.codexLive(chat.id, action: "switch", fields: params) }
            }.buttonStyle(PanelActionStyle(prominent: true)).disabled(choice == nil || !flow.pending.isEmpty || !app.cloudConsent)
            hint(L10n.pick("Если у ответа будет следующий шаг, Codex применит выбор к нему. Новое сообщение вернётся к настройкам чата.",
                           "Applies if this reply needs another step. The next message uses the saved chat settings."))
        }
    }
}
