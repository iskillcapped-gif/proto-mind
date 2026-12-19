import SwiftUI

struct AutomationCount: View {
    @ObservedObject var center: AutomationCenter
    var body: some View {
        if !center.blocked.isEmpty && center.blocked != "guest" {
            Image(systemName: "exclamationmark.circle").foregroundStyle(.orange).help(AutomationCopy.error(center.blocked))
        } else if center.unread > 0 {
            Text(String(center.unread)).font(.caption.bold()).foregroundStyle(PanelDesign.tint)
                .padding(.horizontal, 6).padding(.vertical, 2).background(PanelDesign.tint.opacity(0.12), in: Capsule())
        } else if !center.active.isEmpty { ProgressView().controlSize(.mini) }
    }
}

struct AutomationsPage: View {
    @ObservedObject var app: AppModel
    @ObservedObject var center: AutomationCenter

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                if center.editor != nil || !center.history.isEmpty {
                    Button {
                        if center.editor != nil { center.editor = nil } else { center.history = "" }
                        center.problem = ""
                    } label: { Image(systemName: "chevron.left") }.help(L10n.pick("Назад", "Back"))
                }
                Text(AutomationCopy.title).font(.headline)
                AutomationCount(center: center)
                Spacer()
                if center.editor == nil && center.history.isEmpty && center.blocked.isEmpty {
                    Button { draft(nil) } label: {
                        Label(L10n.pick("Создать", "Create"), systemImage: "plus")
                    }.buttonStyle(PanelActionStyle(prominent: true))
                }
                PanelDismissButton { app.showAutomations = false }
            }.panelToolbar()
            Divider()
            if !center.problem.isEmpty {
                HStack {
                    Label(center.problem, systemImage: "exclamationmark.circle")
                        .foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true)
                    Spacer()
                    Button { center.problem = "" } label: { Image(systemName: "xmark") }.buttonStyle(.nativeHover)
                }.padding(.horizontal, 20).padding(.top, 10)
            }
            if !center.blocked.isEmpty {
                VStack(alignment: .leading, spacing: 18) {
                    PanelHeading(title: AutomationCopy.title, symbol: "lock", subtitle: AutomationCopy.error(center.blocked))
                    if center.blocked != "guest" {
                        Button(L10n.pick("Открыть снова", "Reopen")) { Task { await center.start(app) } }
                            .buttonStyle(PanelActionStyle())
                    }
                }.padding(24)
                Spacer()
            } else if let edit = center.editor {
                AutomationEditor(app: app, center: center, edit: edit).id(edit.id)
            } else if let job = center.job(center.history) {
                AutomationHistory(app: app, center: center, item: job).id(center.history)
            } else {
                list
            }
        }
        .tint(PanelDesign.tint).workspacePageSize(width: 760, height: 680)
    }

    private var list: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 19) {
                if center.jobs.isEmpty {
                    PanelHeading(title: L10n.pick("Что проверять за вас?", "What should PM check for you?"),
                        symbol: "clock.badge.checkmark",
                        subtitle: L10n.pick("Начните с примера или напишите в чате «По будням в 9 проверяй почту».",
                                            "Try a template or type “Check my email at 9 every weekday” in chat."))
                } else {
                    HStack {
                        Text(L10n.pick("Мои расписания", "My schedules")).font(.title3.bold())
                        Spacer()
                        Text(L10n.pick("Включено ", "Active ") + "\(center.enabled) / \(center.jobs.count)")
                            .font(.callout.monospacedDigit()).foregroundStyle(.secondary)
                    }
                    ForEach(center.jobs.map { $0["id"].text }, id: \.self) { id in
                        if let item = center.job(id) { AutomationRow(center: center, item: item) }
                    }
                    Divider()
                }
                Text(L10n.pick("Быстрый старт", "Quick start")).font(.headline)
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 177), spacing: 11)], alignment: .leading, spacing: 11) {
                    ForEach(AutomationCopy.templates) { template in
                        Button { draft(template) } label: {
                            VStack(alignment: .leading, spacing: 7) {
                                HStack {
                                    PanelIcon(name: template.symbol)
                                    Spacer()
                                    Image(systemName: "arrow.up.right").foregroundStyle(.tertiary)
                                }
                                Text(template.title).font(.system(size: 14, weight: .semibold))
                                Text(template.id == "none" ? L10n.pick("Один раз", "One time") : AutomationCopy.caption(template.rule))
                                    .font(.callout).foregroundStyle(.secondary)
                            }.frame(maxWidth: .infinity, minHeight: 86, alignment: .leading).panelCard()
                        }.buttonStyle(.nativeHover)
                    }
                }
                Label(L10n.pick("Расписания работают, пока открыт ПМ. Окно можно скрыть. После сна или перезапуска ПМ проверит пропущенное один раз, если эта опция включена.",
                                "PM must stay running. You can hide its window. On wake or restart PM can catch up once if you enable that option."),
                      systemImage: "moon.stars").font(.callout).foregroundStyle(.secondary).lineSpacing(3)
                    .fixedSize(horizontal: false, vertical: true)
            }.frame(maxWidth: .infinity, alignment: .leading).padding(22)
        }
    }

    private func draft(_ template: AutomationCopy.Template?) {
        var p = AutomationCopy.selection(app.selected)
        if let template {
            p["title"] = .string(template.title)
            p["instruction"] = .string(template.instruction)
            p["schedule"] = template.rule
            p["source"] = .string(template.id)
            if template.id == "none" { p["provider"] = .string("none") }
        }
        center.editor = AutomationEdit(prior: nil, preset: .object(p))
    }
}

private struct AutomationRow: View {
    @ObservedObject var center: AutomationCenter
    let item: JSONValue
    var details = false
    var body: some View {
        let spec = item["spec"], id = item["id"].text, enabled = item["enabled"].flag, active = center.active == id
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 12) {
                PanelIcon(name: AutomationCopy.templates.first { $0.id == spec["source"].text }?.symbol ?? "clock")
                VStack(alignment: .leading, spacing: 4) {
                    Text(spec["title"].text).font(.headline).lineLimit(2)
                    Text(AutomationCopy.caption(spec["schedule"]) + "  ·  " + AutomationCopy.source(spec["source"].text))
                        .foregroundStyle(.secondary).font(.callout)
                }
                Spacer()
                if item["unread"].flag { Circle().fill(PanelDesign.tint).frame(width: 8, height: 8) }
                if active {
                    ProgressView().controlSize(.small)
                } else {
                    Button {
                        Task { await center.control(item, op: enabled ? "pause" : "resume") }
                    } label: {
                        Label(enabled ? L10n.pick("Пауза", "Pause") : L10n.pick("Включить", "Enable"),
                              systemImage: enabled ? "pause" : "play")
                    }.buttonStyle(.nativeHover).disabled(center.busy)
                }
            }
            if active {
                Text(AutomationCopy.state(item["pending"]["state"].text)).foregroundStyle(PanelDesign.tint)
            } else if enabled {
                Text(L10n.pick("Следующий запуск  ", "Next run  ") + AutomationCopy.stamp(item["next"]))
                    .foregroundStyle(PanelDesign.tint).font(.callout.monospacedDigit())
            } else {
                Text(item["runs"].items.first?["state"].text == "unknown"
                     ? L10n.pick("На паузе · проверьте журнал", "Paused · review the last run")
                     : L10n.pick("Выключено", "Off")).foregroundStyle(.secondary).font(.callout)
            }
            PanelWrap {
                if !details {
                    Button { center.openHistory(id) } label: {
                        Label(L10n.pick("Журнал", "History"), systemImage: "list.bullet.rectangle")
                    }
                }
                if active {
                    Button(L10n.pick("Остановить", "Stop"), role: .destructive) { Task { await center.control(item, op: "stop") } }
                } else {
                    Button(L10n.pick("Запустить", "Run now")) { Task { await center.run(item) } }.disabled(center.busy)
                    Button(L10n.pick("Изменить", "Edit")) {
                        center.editor = AutomationEdit(prior: item, preset: spec)
                    }.disabled(center.busy)
                }
            }.buttonStyle(PanelActionStyle())
        }.frame(maxWidth: .infinity, alignment: .leading).panelCard()
    }
}

private struct AutomationHistory: View {
    @ObservedObject var app: AppModel
    @ObservedObject var center: AutomationCenter
    let item: JSONValue
    @State private var deleting = false

    var body: some View {
        let spec = item["spec"]
        ScrollView {
            VStack(alignment: .leading, spacing: 17) {
                AutomationRow(center: center, item: item, details: true)
                Text(spec["instruction"].text).textSelection(.enabled).lineSpacing(3)
                if spec["provider"].text != "none" {
                    Text([spec["provider"].text.capitalized, spec["model"].text, spec["effort"].text,
                          "\(item["count"].integer) / \(spec["limit"].integer) " + L10n.pick("вызовов · ", "calls · ") + item["day"].text]
                        .filter { !$0.isEmpty }.joined(separator: "  ·  ")).font(.callout).foregroundStyle(.secondary)
                }
                Divider()
                Text(L10n.pick("Последние запуски", "Recent runs")).font(.title3.bold())
                if item["runs"].items.isEmpty {
                    Text(L10n.pick("Здесь появятся результаты и время каждой проверки.", "Results and check times will appear here."))
                        .foregroundStyle(.secondary)
                }
                ForEach(item["runs"].items.indices, id: \.self) { idx in
                    let run = item["runs"].items[idx]
                    VStack(alignment: .leading, spacing: 9) {
                        HStack {
                            Text(AutomationCopy.state(run["state"].text)).font(.headline)
                            Spacer()
                            Text(AutomationCopy.stamp(run["time"])).font(.callout.monospacedDigit()).foregroundStyle(.secondary)
                        }
                        if !run["code"].text.isEmpty {
                            Text(AutomationCopy.error(run["code"].text)).foregroundStyle(.orange)
                        }
                        if !run["text"].text.isEmpty {
                            Text(run["text"].text).textSelection(.enabled).lineSpacing(3).fixedSize(horizontal: false, vertical: true)
                            HStack(spacing: 8) {
                                Button {
                                    do { try app.discussReport(item, run: run) }
                                    catch { center.problem = error.localizedDescription }
                                } label: {
                                    Label { Text(L10n.pick("В главный чат", "Discuss in home")) } icon: { PulseAvatar(size: 18) }
                                }.help(L10n.pick("Подготовить черновик со ссылкой на этот отчёт", "Draft a question linking this exact report"))
                                Button { app.copy(run["text"].text) } label: {
                                    Image(systemName: "doc.on.doc")
                                }.help(L10n.pick("Скопировать", "Copy"))
                            }.buttonStyle(PanelActionStyle())
                        }
                        if run["more"].flag {
                            Text(L10n.pick("Показана часть источника.", "Only part of the source is shown.")).foregroundStyle(.secondary)
                        }
                        if !run["file"].text.isEmpty {
                            Button(L10n.pick("Показать отчёт в Finder", "Show report in Finder")) {
                                NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: run["file"].text)])
                            }.buttonStyle(PanelActionStyle())
                        }
                        if run["charged"].flag {
                            Text(L10n.pick("Учтено в лимите запросов модели", "Counted toward the model call cap")).font(.caption).foregroundStyle(.secondary)
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading).panelCard()
                }
                if deleting {
                    Text(L10n.pick("Удалить расписание, его журнал и данные входа для почты? Файлы отчётов останутся в проекте.",
                                  "Delete the schedule, its history and mailbox login? Report files will remain in the project."))
                    PanelWrap {
                        Button(L10n.text("Отмена")) { deleting = false }
                        Button(L10n.pick("Удалить", "Delete"), role: .destructive) { Task { await center.control(item, op: "delete") } }
                    }.buttonStyle(PanelActionStyle())
                } else {
                    Button(L10n.pick("Удалить расписание", "Delete schedule"), role: .destructive) { deleting = true }
                        .buttonStyle(PanelActionStyle()).disabled(center.busy)
                }
            }.frame(maxWidth: .infinity, alignment: .leading).padding(22)
        }
    }
}
