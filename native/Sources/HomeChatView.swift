import SwiftUI

struct HomeSidebarButton: View {
    @ObservedObject var app: AppModel
    var body: some View {
        let chat = app.homeChat
        let active = chat != nil && chat?.id == app.selectedID && app.section == .chat
        Button { app.openHomeChat() } label: {
            HStack {
                PulseAvatar(size: 23)
                Text(chat?.displayTitle ?? HomeChatCopy.name)
                    .lineLimit(1).foregroundStyle(active ? PanelDesign.tint : .primary)
                Spacer()
                if let chat {
                    if app.isRunning(chat.id) { ProgressView().controlSize(.mini) }
                    else if app.responseAttention.entry(for: chat) != nil { Circle().fill(PanelDesign.tint).frame(width: 7, height: 7) }
                }
            }
            .font(.system(size: 13, weight: .medium)).padding(.horizontal, 10).frame(minHeight: 34)
            .background(PanelDesign.tint.opacity(active ? 0.1 : 0), in: RoundedRectangle(cornerRadius: 9))
        }.buttonStyle(.nativeHover).help(HomeChatCopy.title).accessibilityLabel(HomeChatCopy.title + " · " + (chat?.title ?? HomeChatCopy.name))
    }
}

private enum HomeDialog: String, Identifiable {
    case settings, activity, create
    var id: String { rawValue }
    var title: String {
        switch self {
        case .settings: return L10n.pick("Имя и управление", "Name and controls")
        case .activity: return L10n.pick("Задачи и поручения", "Tasks and assignments")
        case .create: return L10n.pick("Создать чат", "New thread")
        }
    }
}

struct HomeChatBar: View {
    @ObservedObject var app: AppModel
    let chat: Conversation
    @State private var sheet: HomeDialog?
    var body: some View {
        let running = app.executions.values.filter { $0.running && $0.conversationID != chat.id }.count
        HStack(spacing: 6) {
            PulseAvatar(size: 26)
            Text(chat.displayTitle).fontWeight(.medium).lineLimit(1)
            Spacer(minLength: 0)
            Button { sheet = .activity } label: {
                Label(String(running), systemImage: "waveform.path").foregroundStyle(PanelDesign.tint)
                    .monospacedDigit().padding(6)
            }.help(HomeDialog.activity.title).accessibilityLabel(HomeDialog.activity.title + " · " + String(running))
            action(.create, icon: "square.and.pencil")
            action(.settings, icon: "ellipsis")
        }.font(.callout).padding(.leading, 12).padding(.trailing, 5).padding(.vertical, 4)
        .background(PanelDesign.tint.opacity(0.07), in: RoundedRectangle(cornerRadius: 12))
        .buttonStyle(.nativeHover)
        .workspaceSheet(item: $sheet) { item in HomeSheet(app: app, page: item, id: chat.id) }
    }
    private func action(_ page: HomeDialog, icon: String) -> some View {
        Button { sheet = page } label: { Image(systemName: icon).frame(width: 30, height: 24) }
            .help(page.title).accessibilityLabel(page.title)
    }
}

struct HomeWelcome: View {
    @ObservedObject var app: AppModel
    let chat: Conversation
    @State private var sheet: HomeDialog?
    @Environment(\.workspacePresentations) private var source
    var body: some View {
        VStack(spacing: 14) {
            PulseAvatar()
            Text(chat.displayTitle).font(.system(size: 26, weight: .semibold)).lineLimit(2).multilineTextAlignment(.center)
            Text(app.homeControlsAvailable(chat)
                 ? L10n.pick("Поручите мне создать чаты, распределить работу и собрать результаты. Здесь видно, кто чем занят.",
                             "Ask me to create threads, delegate work and gather the results. You can follow every task here.")
                 : L10n.pick("Для управления ПМ выберите ChatGPT, Claude или API с инструментами и проверьте доступ в меню этого чата.",
                             "Choose ChatGPT, Claude or an API with tools and check the controls in this chat’s menu."))
                .foregroundStyle(.secondary).lineSpacing(3).multilineTextAlignment(.center).frame(maxWidth: 430)
                .fixedSize(horizontal: false, vertical: true)
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 9) { actions }
                VStack(spacing: 8) { actions }
            }.buttonStyle(PanelActionStyle()).padding(.top, 5)
            if !app.homeChildren.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    Text(L10n.pick("Поручения", "Assignments")).font(.caption).foregroundStyle(.secondary)
                    ForEach(app.homeChildren.prefix(3)) { thread in HomeThreadRow(app: app, chat: thread) }
                }.frame(maxWidth: 430).padding(.top, 6)
            }
        }.padding(.vertical, 22).frame(maxWidth: .infinity)
        .workspaceSheet(item: $sheet) { item in HomeSheet(app: app, page: item, id: chat.id) }
    }
    @ViewBuilder private var actions: some View {
        Button { sheet = .activity } label: { Label(L10n.pick("В работе", "In progress"), systemImage: "waveform.path") }
        Button { sheet = .create } label: { Label(L10n.text("Новый чат"), systemImage: "square.and.pencil") }
        Button { app.openAutomations(in: source) } label: { Label(L10n.pick("Расписание", "Schedule"), systemImage: "calendar") }
    }
}

private struct HomeThreadRow: View {
    @ObservedObject var app: AppModel
    let chat: Conversation
    var then: () -> Void = {}
    var body: some View {
        let running = app.isRunning(chat.id)
        let last = chat.messages.last
        Button { then(); app.showBesideHome(chat.id) } label: {
            HStack {
                if running { ProgressView().controlSize(.small) }
                else { Image(systemName: last?.isError == true ? "exclamationmark.circle" : "bubble.left")
                    .foregroundStyle(last?.isError == true ? Color.orange : PanelDesign.tint) }
                VStack(alignment: .leading, spacing: 3) {
                    Text(chat.displayTitle).lineLimit(1)
                    Text([chat.provider.capitalized, chat.model,
                          running ? app.executions[chat.id]?.status ?? "" : chat.workspacePath.map { URL(fileURLWithPath: $0).lastPathComponent } ?? ""]
                        .filter { !$0.isEmpty }.joined(separator: " · "))
                        .lineLimit(1).font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                if app.responseAttention.entry(for: chat) != nil { Circle().fill(PanelDesign.tint).frame(width: 6, height: 6) }
                Image(systemName: "rectangle.righthalf.inset.filled").foregroundStyle(.secondary)
            }.padding(8)
        }.buttonStyle(.nativeHover)
            .help(L10n.pick("Открыть рядом", "Open beside this chat"))
    }
}

private struct HomeSheet: View {
    @ObservedObject var app: AppModel
    let page: HomeDialog
    let id: UUID
    @WorkspaceDismiss private var dismiss
    @Environment(\.workspaceInline) private var inline
    @State private var label = ""
    @State private var route = ""
    @State private var project = ""
    @State private var message = ""
    @State private var control = true
    @State private var query = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Text(page.title).font(.headline)
                Spacer()
                PanelDismissButton { dismiss() }
            }.panelToolbar()
            Divider()
            if let home = app.homeChat, home.id == id {
                ScrollView {
                    VStack(alignment: .leading, spacing: 15) {
                        switch page {
                        case .settings: settings(home)
                        case .activity: activity
                        case .create: create(home)
                        }
                        if !message.isEmpty { Text(message).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true) }
                    }.padding(20).frame(maxWidth: .infinity, alignment: .leading)
                }.onAppear {
                    label = page == .settings ? home.title : ""
                    route = app.homeRoutes(for: home).first?.id ?? ""
                    control = app.homeControls
                }
            }
        }.frame(maxWidth: .infinity, maxHeight: .infinity)
        .frame(width: inline ? nil : 498, height: inline ? nil : page == .activity ? 510 : 365)
    }
    @ViewBuilder private func settings(_ home: Conversation) -> some View {
        TextField(L10n.pick("Имя главного чата", "Home chat name"), text: $label)
            .textFieldStyle(.roundedBorder)
        Toggle(L10n.pick("Управлять ПМ", "Control PM"), isOn: $control).toggleStyle(.switch)
            .disabled(app.isRunning(id))
        Text(L10n.pick("Модель управляет задачами и окнами ПМ. По вашей просьбе она может читать и отправлять текст в WhatsApp и Telegram. Прочитанные сообщения получает выбранная модель. Поручения расходуют лимиты аккаунтов. Расписания требуют проверки. Доступ к компьютеру включается отдельно.",
                       "The model manages PM tasks and windows. On request it can read and send text in WhatsApp and Telegram. Your model receives the messages it reads. Delegation uses account quotas. Schedules need review. Computer access is separate."))
            .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true).lineSpacing(3)
        HStack {
            Spacer()
            Button(L10n.pick("Сохранить", "Save")) {
                do {
                    try app.nameHomeChat(label)
                    if control != app.homeControls { app.setHomeControls(control) }
                    dismiss()
                } catch { message = error.localizedDescription }
            }.buttonStyle(PanelActionStyle(prominent: true)).disabled(control != app.homeControls && app.isRunning(id))
        }
    }
    @ViewBuilder private func create(_ home: Conversation) -> some View {
        let routes = app.homeRoutes(for: home)
        TextField(L10n.pick("Название чата", "Thread title"), text: $label).textFieldStyle(.roundedBorder)
        Picker(L10n.pick("Проект", "Project"), selection: $project) {
            Text(L10n.pick("Без папки", "No folder")).tag("")
            ForEach(app.liveVoiceProjects, id: \.self) { root in Text(URL(fileURLWithPath: root).lastPathComponent).tag(root).help(root) }
        }
        Picker(L10n.text("Модель"), selection: $route) {
            ForEach(routes) { item in Text(item.display).tag(item.id) }
        }
        Text(L10n.pick("Откроется рядом. Работа начнётся с первого сообщения.", "Opens beside this chat. The first message starts work."))
            .font(.callout).foregroundStyle(.secondary)
        HStack {
            Spacer()
            Button(L10n.pick("Создать", "Create")) {
                guard let choice = routes.first(where: { $0.id == route }) else { return }
                do {
                    let key = try app.newHomeThread(label, route: choice, path: project.isEmpty ? nil : project)
                    dismiss()
                    app.showBesideHome(key)
                } catch { message = error.localizedDescription }
            }.buttonStyle(PanelActionStyle(prominent: true)).disabled(label.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || route.isEmpty)
        }
    }
    @ViewBuilder private var activity: some View {
        let rows = app.listedConversations.filter {
            $0.id != id && !$0.archived && !$0.isUntouched && (query.isEmpty || ($0.displayTitle + " " + $0.model).localizedStandardContains(query))
        }.sorted { $0.updatedAt > $1.updatedAt }
        PanelSearch(prompt: L10n.pick("Найти задачу", "Find a task"), query: $query)
        if rows.isEmpty { Text(L10n.pick("Здесь появятся задачи.", "Tasks will appear here.")).foregroundStyle(.secondary) }
        group(L10n.pick("В работе", "Running"), rows.filter { app.isRunning($0.id) })
        group(L10n.pick("Поручения", "Assignments"), rows.filter { !app.isRunning($0.id) && $0.workspaceParentID == id })
        group(L10n.pick("Другие недавние", "Other recent"), rows.filter { !app.isRunning($0.id) && $0.workspaceParentID != id })
    }
    @ViewBuilder private func group(_ title: String, _ rows: [Conversation]) -> some View {
        if !rows.isEmpty {
            Text(title).font(.callout.weight(.semibold)).foregroundStyle(.secondary)
            LazyVStack(spacing: 4) {
                ForEach(rows.prefix(80)) { row in HomeThreadRow(app: app, chat: row) { dismiss() } }
            }
        }
    }
}

struct HomeAssignmentCard: View {
    let offer: HomeAssignment
    @State private var answered = false
    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if offer.messenger {
                Label(offer.route + " · " + offer.access, systemImage: "paperplane")
                    .fontWeight(.semibold).foregroundStyle(NativeTheme.accent)
                ScrollView {
                    VStack(alignment: .leading, spacing: 6) {
                        Text(verbatim: offer.destination).fontWeight(.medium)
                        Divider()
                        Text(verbatim: offer.text).textSelection(.enabled)
                    }.frame(maxWidth: .infinity, alignment: .leading)
                }.frame(minHeight: 50, maxHeight: 120).scrollBounceBehavior(.basedOnSize)
            } else {
                Label(offer.destination, systemImage: "arrowshape.turn.up.right").fontWeight(.semibold).lineLimit(1)
                Text(offer.route).font(.caption).foregroundStyle(.secondary).lineLimit(2)
                Text(offer.access).font(.callout).foregroundStyle(.orange)
                ScrollView { Text(verbatim: offer.text).textSelection(.enabled).frame(maxWidth: .infinity, alignment: .leading) }
                    .frame(minHeight: 26, maxHeight: 78)
            }
            HStack {
                Spacer()
                Button(offer.messenger ? L10n.pick("Отмена", "Cancel") : L10n.pick("Отклонить", "Decline")) {
                    answered = true; offer.resolve(false)
                }
                Button(offer.messenger ? L10n.pick("Отправить", "Send") : L10n.pick("Передать один раз", "Send once")) {
                    answered = true; offer.resolve(true)
                }
                    .buttonStyle(.borderedProminent)
            }.disabled(answered)
        }.font(.callout).padding(12).frame(maxWidth: .infinity, alignment: .leading)
        .background(.quaternary.opacity(0.5), in: RoundedRectangle(cornerRadius: 12))
        .overlay { RoundedRectangle(cornerRadius: 12).stroke(.orange.opacity(0.23)) }
    }
}
