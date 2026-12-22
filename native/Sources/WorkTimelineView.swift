import SwiftUI

enum WorkLogEventGate {
    static func shouldAccept(current: JSONValue, incoming: JSONValue) -> Bool {
        guard incoming["schema"].text == "proto_mind.native_work_log.v1",
              incoming["public_only"].flag,
              !incoming["id"].text.isEmpty else { return false }
        guard !current.isNull, current["id"].text == incoming["id"].text else { return true }
        let previous = current["state_version"].integer
        let next = incoming["state_version"].integer
        if previous > 0 || next > 0 { return next > previous }
        return true // Compatibility with pre-versioned saved/live logs.
    }
}

enum WorkLogPresentation {
    static func duration(_ milliseconds: Int) -> String {
        let seconds = max(0, milliseconds) / 1000
        if seconds < 1 { return L10n.text("менее секунды") }
        if seconds < 60 { return L10n.pick("\(seconds) с", "\(seconds)s") }
        if seconds < 3600 { return L10n.pick("\(seconds / 60) мин \(seconds % 60) с", "\(seconds / 60)m \(seconds % 60)s") }
        return L10n.pick("\(seconds / 3600) ч \((seconds % 3600) / 60) мин", "\(seconds / 3600)h \((seconds % 3600) / 60)m")
    }

    static func title(_ log: JSONValue, live: Bool) -> String {
        if live {
            switch log["stage"].text {
            case "connecting": return L10n.text("Подключаюсь")
            case "answering": return L10n.text("Пишу ответ")
            default: return L10n.text("Работаю")
            }
        }
        switch log["status"].text {
        case "completed": return L10n.pick("Ответ получен · ", "Response received · ") + duration(log["elapsed_ms"].integer)
        case "interrupted": return L10n.pick("Остановлено · ", "Stopped · ") + duration(log["elapsed_ms"].integer)
        default: return L10n.pick("Ход не завершён · ", "Turn incomplete · ") + duration(log["elapsed_ms"].integer)
        }
    }
}

struct WorkTimelineSection: Identifiable {
    let id: String
    var entries: [JSONValue]
    var update: TaskUpdate? = nil
    var isTools: Bool { entries.first?["kind"].text == "tool" }
}

enum WorkTimelinePresentation {
    /// "Сжатие контекста · 968K → 15K токенов · 1 мин 33 с" when the provider reports its counts.
    static func compaction(_ entry: JSONValue) -> String {
        let title = L10n.text("Сжатие контекста")
        if entry["status"].text == "inProgress" { return title + "…" }
        var parts = [title]
        let before = entry["pre_tokens"].integer, after = entry["post_tokens"].integer
        if before > 0, after > 0 { parts.append(L10n.format("\(tokens(before)) → \(tokens(after)) токенов")) }
        if !entry["duration_ms"].isNull { parts.append(WorkLogPresentation.duration(entry["duration_ms"].integer)) }
        return parts.joined(separator: " · ")
    }

    static func pause(_ entry: JSONValue) -> String {
        if entry["duration_ms"].isNull { return L10n.pick("Пауза Codex", "Codex pause") }
        let duration = WorkLogPresentation.duration(entry["duration_ms"].integer)
        if isRunning(entry) { return L10n.pick("Пауза до ", "Waiting up to ") + duration }
        return L10n.pick("Пауза Codex · до ", "Codex pause · up to ") + duration
    }

    static func tokens(_ count: Int) -> String {
        count >= 1_000_000 ? String(format: "%.1fM", Double(count) / 1_000_000) : count >= 1000 ? "\((count + 500) / 1000)K" : "\(count)"
    }

    static func sections(_ entries: [JSONValue], updates: [TaskUpdate] = []) -> [WorkTimelineSection] {
        let rows = Array(entries.prefix(96))
        var result: [WorkTimelineSection] = []
        var pending = updates.makeIterator()
        var next = pending.next()
        var boundary = next?.anchor?.boundary(in: rows) ?? 0
        // Cut a group of consecutive tools at the original send point. A
        // receipt or a later status change never moves the same bubble.
        for index in 0...rows.count {
            while let update = next, boundary <= index {
                result.append(WorkTimelineSection(id: "update-" + update.id.uuidString, entries: [], update: update))
                next = pending.next()
                boundary = max(index, next?.anchor?.boundary(in: rows) ?? 0)
            }
            guard index < rows.count else { break }
            let entry = rows[index]
            if entry["kind"].text == "tool", result.last?.isTools == true {
                result[result.count - 1].entries.append(entry)
            } else {
                result.append(WorkTimelineSection(id: entry["id"].text.isEmpty ? "entry-\(index)" : entry["id"].text, entries: [entry]))
            }
        }
        return result
    }

    static func activeStep(_ entry: JSONValue) -> String? {
        guard let step = entry["steps"].items.first(where: { $0["status"].text == "inProgress" }),
              !step["step"].text.isEmpty else { return nil }
        return step["step"].text
    }

    static func isRunning(_ item: JSONValue) -> Bool {
        ["inProgress", "starting", "running"].contains(item["status"].text)
    }

    // Only display the short public caption, never a raw command or tool arguments.
    static func caption(_ item: JSONValue, live: Bool) -> String? {
        if !live && isRunning(item) { return nil }
        let action = item["activity"]
        let label = L10n.pick(action["ru"].text, action["en"].text)
        if !label.isEmpty, label.count <= 128, !label.contains(where: \.isNewline) { return label }
        if item["kind"].text == "dynamicToolCall", !item["tool"].text.isEmpty {
            return AgentToolRow.workspaceTitle(item["tool"].text)
        }
        return nil
    }

    static func latestStatus(_ log: JSONValue, items: [JSONValue]) -> String? {
        guard log["stage"].text != "answering" else { return nil }
        let entries = log["entries"].items
        if let item = entries.last {
            switch item["kind"].text {
            case "commentary": return item["text"].text
            case "tool":
                if let tool = items.last(where: { $0["id"].text == item["tool_id"].text }),
                   let text = caption(tool, live: true) { return text }
            case "pause": return isRunning(item) ? pause(item) : nil
            case "context_compaction": return compaction(item)
            default: break
            }
        }
        return entries.last(where: { $0["kind"].text == "plan" }).flatMap(activeStep)
    }

    static func toolSummary(_ kinds: Set<String>, live: Bool) -> String {
        var parts: [String] = []
        if kinds.contains("fileChange") { parts.append(live ? L10n.text("Редактирует файлы") : L10n.text("Редактирование файлов")) }
        if kinds.contains("commandExecution") { parts.append(live ? L10n.text("выполняет команды") : L10n.text("команды в терминале")) }
        if kinds.contains("fileRead") { parts.append(live ? L10n.text("читает файлы") : L10n.text("чтение файлов")) }
        if kinds.contains("search") { parts.append(live ? L10n.text("ищет по файлам") : L10n.text("поиск по файлам")) }
        if kinds.contains("dynamicToolCall") { parts.append(L10n.pick("инструменты PM", "PM tools")) }
        if kinds.contains("webSearch") { parts.append(live ? L10n.text("ищет в интернете") : L10n.text("поиск в интернете")) }
        if kinds.contains("computerUse") { parts.append(live ? L10n.text("работает с приложениями") : L10n.text("работа с приложениями")) }
        if kinds.contains("imageView") { parts.append(live ? L10n.text("смотрит изображения") : L10n.text("просмотр изображений")) }
        if kinds.contains("agentTool") { parts.append(L10n.text("другие инструменты")) }
        let text = parts.isEmpty ? L10n.text("Действия инструментов") : parts.joined(separator: ", ")
        return text.prefix(1).uppercased() + text.dropFirst()
    }

    static func visibleTools(_ items: [JSONValue], live: Bool) -> [JSONValue] {
        items.filter { !live || $0["kind"].text != "fileChange" }
    }
}

struct WorkTimelineView: View, Equatable {
    let log: JSONValue
    let agentReceipt: JSONValue
    var toolItems: [JSONValue]? = nil
    var live = false
    var startedAt: Date? = nil
    var updates: [TaskUpdate] = []
    var copyUpdate: (String) -> Void = { _ in }
    var openImage: (JSONValue) -> Void = { _ in }
    var questionEntry: String? = nil
    @State private var expanded: Bool? = nil

    static func == (lhs: Self, rhs: Self) -> Bool {
        lhs.live == rhs.live && lhs.startedAt == rhs.startedAt && lhs.log == rhs.log && lhs.agentReceipt == rhs.agentReceipt && lhs.toolItems == rhs.toolItems && lhs.updates == rhs.updates && lhs.questionEntry == rhs.questionEntry
    }

    private var tools: [JSONValue] { toolItems ?? agentReceipt["items"].items }
    private var isExpanded: Bool { expanded ?? (live || !updates.isEmpty) }
    private var entries: [JSONValue] { Array(log["entries"].items.prefix(96)) }

    var body: some View {
        VStack(alignment: .leading, spacing: 20) {
            HStack(spacing: 0) {
                // Only the words open the details; hovering brightens the letters, not the row.
                Button { expanded = !isExpanded } label: {
                    HStack(spacing: 8) {
                        if live { WorkingMark() }
                        WorkingStatusText(text: WorkLogPresentation.title(log, live: live), active: live)
                        if live, let startedAt {
                            TimelineView(.periodic(from: startedAt, by: 1)) { tick in
                                Text(WorkLogPresentation.duration(Int(max(0, tick.date.timeIntervalSince(startedAt)) * 1000)))
                                    .monospacedDigit().foregroundStyle(.tertiary)
                            }
                        }
                        Image(systemName: isExpanded ? "chevron.down" : "chevron.right").font(.system(size: 10, weight: .semibold))
                    }.font(.system(size: 12))
                }.buttonStyle(.nativeText).accessibilityElement(children: .ignore)
                    .accessibilityAddTraits(.isButton)
                    .accessibilityLabel(L10n.text("Ход работы: ") + WorkLogPresentation.title(log, live: live))
                Spacer(minLength: 0)
            }
            if isExpanded {
                VStack(alignment: .leading, spacing: 22) {
                    ForEach(WorkTimelinePresentation.sections(entries, updates: updates)) { section in
                        if let update = section.update {
                            TaskUpdatesView(updates: [update], active: live, copy: copyUpdate, openImage: openImage)
                        } else if section.isTools {
                            let ids = Set(section.entries.map { $0["tool_id"].text })
                            let items = tools.filter { ids.contains($0["id"].text) }
                            WorkToolGroup(entries: section.entries, items: items, live: live)
                        } else if let entry = section.entries.first, entry["id"].text != questionEntry { row(entry) }
                    }
                    if log["truncated"].flag {
                        Text(L10n.text("Показана часть хода работы")).font(.caption).foregroundStyle(.tertiary)
                    }
                }
            } else {
                // Collapsing the activity should never hide what the user sent.
                if !updates.isEmpty {
                    TaskUpdatesView(updates: updates, active: live, copy: copyUpdate, openImage: openImage)
                }
                if live, questionEntry == nil, let latest = WorkTimelinePresentation.latestStatus(log, items: tools) {
                    Text(latest).font(NativeTheme.messageFont).foregroundStyle(.secondary).lineLimit(2)
                }
            }
        }
    }

    @ViewBuilder private func row(_ entry: JSONValue) -> some View {
        switch entry["kind"].text {
        case "commentary":
            let original = entry["text"].text
            let prefix = "Ответ до уточнения:\n\n"
            if entry["id"].text.hasPrefix("commentary:earlier-answer:"), original.hasPrefix(prefix),
               let prompt = ChoicePrompt(markdown: String(original.dropFirst(prefix.count))) {
                // Historical questions never start an action in a later turn.
                ClosedClarification(prompt: prompt)
            } else {
                MessageMarkdownView(text: original, copy: { NSPasteboard.general.clearContents(); NSPasteboard.general.setString($0, forType: .string) })
                    .equatable()
            }
        case "plan":
            DisclosureGroup {
                VStack(alignment: .leading, spacing: 8) {
                    if !entry["text"].text.isEmpty { Text(entry["text"].text) }
                    ForEach(Array(entry["steps"].items.prefix(12).enumerated()), id: \.offset) { _, step in
                        Label(step["step"].text, systemImage: step["status"].text == "completed" ? "checkmark.circle" : step["status"].text == "inProgress" ? "circle.dotted" : "circle")
                    }
                }.padding(.top, 8).textSelection(.enabled)
            } label: {
                Text(live ? WorkTimelinePresentation.activeStep(entry) ?? L10n.text("План работы") : L10n.text("План работы"))
                    .lineLimit(2)
            }.font(.system(size: 13)).foregroundStyle(.secondary)
        case "pause":
            Label(WorkTimelinePresentation.pause(entry), systemImage: "clock").font(.system(size: 12)).foregroundStyle(.secondary)
        case "context_compaction":
            Label(WorkTimelinePresentation.compaction(entry), systemImage: "rectangle.compress.vertical").font(.system(size: 12)).foregroundStyle(.tertiary)
        default: EmptyView()
        }
    }
}

private struct WorkToolGroup: View {
    let entries: [JSONValue]
    let items: [JSONValue]
    let live: Bool
    @State private var expanded = false

    private var kinds: Set<String> { Set(entries.map { $0["tool_kind"].text }) }
    private var current: JSONValue? { live ? entries.last(where: WorkTimelinePresentation.isRunning) : nil }
    private var running: Bool { current != nil }
    private var focus: JSONValue? {
        guard let id = (current ?? entries.last)?["tool_id"].text else { return nil }
        return items.last { $0["id"].text == id }
    }
    private var summary: String {
        if let focus, let caption = WorkTimelinePresentation.caption(focus, live: live) {
            return caption
        }
        return WorkTimelinePresentation.toolSummary(kinds, live: running)
    }
    private var hasErrors: Bool { entries.contains { ["failed", "declined", "unknown"].contains($0["status"].text) } }
    private var visible: [JSONValue] { WorkTimelinePresentation.visibleTools(items, live: live) }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 0) {
                Button { expanded.toggle() } label: {
                    HStack(spacing: 8) {
                        Image(systemName: hasErrors ? "exclamationmark.circle" : focus.map(AgentToolRow.icon) ?? "wrench.and.screwdriver")
                        WorkingStatusText(text: summary, active: running).lineLimit(2)
                        if visible.count > 1 {
                            Text("+\(visible.count - 1)").font(.caption.monospacedDigit()).foregroundStyle(.tertiary)
                        }
                        if !visible.isEmpty { Image(systemName: expanded ? "chevron.up" : "chevron.down").font(.system(size: 9)) }
                        if running { WorkingMark() }
                    }.font(.system(size: 13))
                }.buttonStyle(.nativeText(hasErrors ? Color.orange.opacity(0.85) : .secondary, hover: hasErrors ? .orange : .primary.opacity(0.85)))
                    .disabled(visible.isEmpty)
                Spacer(minLength: 0)
            }
            if expanded {
                VStack(alignment: .leading, spacing: 12) {
                    ForEach(Array(visible.enumerated()), id: \.offset) { _, item in AgentToolRow(item: item) }
                }.padding(.leading, 17)
            }
        }
    }
}
