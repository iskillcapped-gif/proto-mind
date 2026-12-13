import AVKit
import SwiftUI
import UniformTypeIdentifiers

struct ShowMeStudioView: View {
    @ObservedObject var studio: ShowMeStudio
    @ObservedObject var app: AppModel
    @State private var targeted = false
    @State private var remove = false
    @State private var apply = false
    @State private var showDiff = false
    @State private var showCommands = false
    @State private var showLocalFiles = true
    private var s: ShowMeStudio { studio }

    var body: some View {
        Group {
            if s.step == .recording {
                recording
            } else if s.step == .preparing {
                HStack(spacing: 12) {
                    ProgressView().controlSize(.small)
                    Text(s.status).lineLimit(2)
                    Button(L10n.pick("Отмена", "Cancel")) { s.cancel() }.buttonStyle(PanelActionStyle())
                }.padding(10).frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                VStack(spacing: 0) {
                    header
                    Divider()
                    ScrollView {
                        VStack(alignment: .leading, spacing: 15) {
                            if let issue = s.issue {
                                Label(issue, systemImage: "exclamationmark.triangle").foregroundStyle(.orange).textSelection(.enabled)
                                    .fixedSize(horizontal: false, vertical: true).panelCard()
                            }
                            switch s.step {
                            case .choose: choose
                            case .preview: preview
                            case .running: running
                            case .result: result
                            default: EmptyView()
                            }
                        }.frame(maxWidth: .infinity, alignment: .leading).padding(20)
                    }
                    Divider()
                    footer.padding(.horizontal, 20).padding(.vertical, 14)
                }
            }
        }
        .background(NativeTheme.canvas)
        .onChange(of: s.review?.id) { _, _ in showDiff = false; showCommands = false }
        .onChange(of: s.diff["digest"].text) { _, _ in showDiff = false; apply = false }
        .alert(L10n.pick("Применить показанные изменения?", "Apply the reviewed changes?"), isPresented: $apply) {
            Button(L10n.pick("Отмена", "Cancel"), role: .cancel) {}
            Button(L10n.pick("Применить", "Apply")) { s.apply() }
        } message: {
            Text(L10n.pick("Будут изменены исходники в папке проекта. Приложение не будет переустановлено. Копия останется отдельно.",
                           "This edits the source folder. It does not install a build. The isolated checkout stays available.") + "\n" + (s.review?.source ?? ""))
        }
        .alert(L10n.pick("Удалить записи сравнения?", "Delete the comparison recordings?"), isPresented: $remove) {
            Button(L10n.pick("Отмена", "Cancel"), role: .cancel) {}
            Button(L10n.pick("Удалить", "Delete"), role: .destructive) { s.forget() }
        } message: {
            Text(L10n.pick("Оригинал выбранного файла, чат и папка с правками сохранятся. Карточка сравнения исчезнет.",
                           "The original file, conversation and separate checkout stay intact. The comparison will disappear."))
        }
    }

    private var header: some View {
        HStack(spacing: 12) {
            PanelIcon(name: "play.rectangle.on.rectangle", size: 38)
            VStack(alignment: .leading, spacing: 3) {
                Text("Show Me").font(.system(size: 18, weight: .semibold))
                Text(s.review.map { URL(fileURLWithPath: $0.source).lastPathComponent } ?? s.source?.displayTitle ?? "Proto-Mind")
                    .font(.callout).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
            }
            Spacer()
            if s.step == .choose && !s.recent.isEmpty {
                Menu {
                    ForEach(s.recent) { item in
                        Button(URL(fileURLWithPath: item.source).lastPathComponent + "  ·  " + item.created.formatted(date: .abbreviated, time: .shortened)) { s.openRecent(item) }
                    }
                } label: { Label(L10n.pick("Сравнения", "Comparisons"), systemImage: "clock.arrow.circlepath") }.fixedSize()
            } else if s.step == .result || s.step == .preview {
                Button { s.newClip() } label: { Label(L10n.pick("Другая запись", "New clip"), systemImage: "plus") }
                    .buttonStyle(PanelActionStyle()).disabled(s.busy)
            }
        }.padding(.horizontal, 20).padding(.vertical, 15)
    }

    private var choose: some View {
        VStack(alignment: .leading, spacing: 15) {
            VStack(alignment: .leading, spacing: 16) {
                HStack(spacing: 12) {
                    PanelIcon(name: "record.circle", size: 38, tint: .red)
                    VStack(alignment: .leading, spacing: 4) {
                        Text(L10n.pick("Покажите, что происходит", "Show what's happening")).font(.title3.weight(.semibold))
                        Text(L10n.pick("До трёх минут с курсором и нажатиями", "Up to three minutes with cursor and clicks")).foregroundStyle(.secondary)
                    }
                }
                Divider()
                HStack {
                    Picker(L10n.pick("Экран", "Display"), selection: $studio.display) {
                        ForEach(NSScreen.screens, id: \.self) { screen in
                            Text(screen.localizedName).tag(ShowMeRecording.displayID(screen) ?? 0)
                        }
                    }.labelsHidden().accessibilityLabel(L10n.pick("Экран", "Display"))
                    Spacer()
                    Toggle(isOn: $studio.mic) { Label(L10n.pick("Микрофон", "Microphone"), systemImage: s.mic ? "mic" : "mic.slash") }
                        .toggleStyle(.switch).controlSize(.small)
                }
                Button { s.record() } label: {
                    Label(L10n.pick("Записать экран", "Record screen"), systemImage: "record.circle").frame(maxWidth: .infinity)
                }.buttonStyle(PanelActionStyle(prominent: true)).disabled(!ShowMeRecording.supported)
                if !ShowMeRecording.supported { Text(ShowMeRecording.unavailable.localizedDescription).foregroundStyle(.secondary) }
            }.panelCard(padding: 18)
            Button { s.chooseFile() } label: {
                VStack(spacing: 8) {
                    Image(systemName: "film.stack").font(.system(size: 25)).foregroundStyle(PanelDesign.tint)
                    Text(L10n.pick("Открыть видео или аудио", "Open video or audio")).font(.headline)
                    Text(L10n.pick("Можно перетащить файл сюда · до 2 ГБ", "Or drag a file here · up to 2 GB")).foregroundStyle(.secondary)
                }.frame(maxWidth: .infinity).padding(.vertical, 22).contentShape(Rectangle())
                    .background(PanelDesign.tint.opacity(targeted ? 0.14 : 0.035), in: RoundedRectangle(cornerRadius: 14))
                    .overlay(RoundedRectangle(cornerRadius: 14).strokeBorder(PanelDesign.tint.opacity(targeted ? 0.8 : 0.4), style: StrokeStyle(lineWidth: 1, dash: [5, 4])))
            }.buttonStyle(.plain).onDrop(of: [UTType.fileURL], isTargeted: $targeted) { items in
                guard items.count == 1, let file = items.first else { return false }
                s.drop(file); return true
            }
            HStack(spacing: 10) {
                Image(systemName: "link").foregroundStyle(.secondary)
                TextField(L10n.pick("Ссылка на видео или аудио", "Video or audio link"), text: $studio.link)
                    .textFieldStyle(.plain).onSubmit { if !s.link.isEmpty { s.load() } }
                Button(L10n.pick("Загрузить", "Load")) { s.load() }.buttonStyle(PanelActionStyle()).disabled(s.link.isEmpty)
            }.panelCard(padding: 10)
            Text(L10n.pick("Прямые ссылки HTTPS. Для открытых роликов YouTube, Vimeo и SoundCloud нужен yt-dlp. Вход в браузере не используется.",
                           "Direct HTTPS links. Public YouTube, Vimeo and SoundCloud pages require yt-dlp. Browser logins are never used."))
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
    }

    private var recording: some View {
        TimelineView(.periodic(from: s.started, by: 1)) { value in
            HStack(spacing: 10) {
                Circle().fill(Color.red).frame(width: 10, height: 10)
                Text(String(ShowMeClip.time(Int(max(0, value.date.timeIntervalSince(s.started)) * 1000)).prefix(5))).monospacedDigit().font(.headline)
                Image(systemName: s.mic ? "mic.fill" : "mic.slash").foregroundStyle(.secondary)
                Spacer()
                Button { s.stopRecording() } label: { Label(L10n.pick("Стоп", "Stop"), systemImage: "stop.fill") }
                    .buttonStyle(PanelActionStyle(prominent: true))
            }.padding(.horizontal, 15)
        }
    }

    @ViewBuilder private var preview: some View {
        if let clip = s.clip {
            ShowMePlayer(player: s.beforePlayer, video: clip.video)
                .frame(height: clip.video ? 206 : 54).clipShape(RoundedRectangle(cornerRadius: 12))
            VStack(spacing: 10) {
                HStack {
                    interval(L10n.pick("От", "From"), start: true, duration: clip.duration)
                    interval(L10n.pick("До", "To"), start: false, duration: clip.duration)
                }
                HStack {
                    Button { s.play() } label: { Label(L10n.pick("Фрагмент", "Selection"), systemImage: "play.fill") }
                        .buttonStyle(PanelActionStyle())
                    Text(ShowMeClip.time(s.end - s.start) + " / " + ShowMeClip.time(clip.duration)).monospacedDigit().foregroundStyle(.secondary)
                    Spacer()
                    if clip.video && clip.audio {
                        Toggle(L10n.pick("Со звуком", "Include audio"), isOn: $studio.sound)
                            .onChange(of: s.sound) { _, value in s.beforePlayer.isMuted = !value; s.chooseModel() }
                    }
                }
                if clip.duration > ShowMeClip.maxInterval {
                    Text(L10n.pick("Выберите любой отрезок до трёх минут. Остальная часть записи останется на Mac.", "Select up to three minutes. The rest stays on your Mac."))
                        .font(.callout).foregroundStyle(.secondary).frame(maxWidth: .infinity, alignment: .leading)
                }
            }.panelCard(padding: 12)
            Picker("Show Me", selection: $studio.repair) {
                Text(L10n.pick("Разобрать запись", "Analyze clip")).tag(false)
                Text(L10n.pick("Исправить в копии", "Fix in a copy")).tag(true)
            }.pickerStyle(.segmented).labelsHidden()
            TextField(s.repair ? L10n.pick("Что нужно исправить?", "What needs fixing?") :
                        L10n.pick("Что посмотреть или расшифровать?", "What should I analyze or transcribe?"), text: $studio.question, axis: .vertical)
                .textFieldStyle(.plain).font(.body).lineLimit(2...6).panelCard(padding: 12)
            if s.repair { permission }
            HStack {
                Text(s.account?.name ?? "ChatGPT").foregroundStyle(.secondary).lineLimit(1)
                Spacer()
                if s.options.count > 1 {
                    Picker(L10n.pick("Модель", "Model"), selection: $studio.modelID) {
                        ForEach(s.options) { model in Text(model.displayName).tag(model.id) }
                    }.labelsHidden().fixedSize()
                } else if let chosen = s.options.first {
                    Text(chosen.displayName).fontWeight(.medium)
                } else {
                    Text(L10n.pick("Проверим поддержку модели при отправке", "Model support will be checked on send"))
                        .font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.trailing)
                }
            }
            Text(s.targetSeparate ? L10n.pick("Ответ появится в отдельном чате Codex.", "The reply opens in a separate Codex chat.") :
                    L10n.pick("Ответ появится в этом чате. Доступ к Mac для разбора не используется.", "The reply opens in this chat. Analysis runs without Mac tools."))
                .foregroundStyle(.secondary).font(.callout)
        }
    }

    private func interval(_ title: String, start: Bool, duration: Int) -> some View {
        HStack(spacing: 6) {
            Text(title).foregroundStyle(.secondary)
            Slider(value: Binding(get: { Double(start ? s.start : s.end) }, set: { value in
                if start { s.selectInterval(start: Int(value)) } else { s.selectInterval(end: Int(value)) }
            }), in: 0...Double(max(1, duration))).accessibilityLabel(title).controlSize(.small)
            Text(ShowMeClip.time(start ? s.start : s.end)).monospacedDigit()
        }
    }
    @ViewBuilder private var permission: some View {
        if let root = s.source?.workspacePath {
            VStack(alignment: .leading, spacing: 10) {
                Label(URL(fileURLWithPath: root).lastPathComponent, systemImage: "folder").font(.headline).help(root)
                Text(L10n.pick("Основа копии — последний коммит Git. Если ошибка появилась в свежих правках, добавьте нужные файлы. Сначала проверите результат, затем сможете перенести исправление.",
                               "The checkout starts from the latest Git commit. Include local edits if they introduced the issue. Review the fix before applying it."))
                    .foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                localEdits
                Label(L10n.pick("Модель сможет менять и другие файлы Mac, выполнять команды и пользоваться сетью без отдельного подтверждения. Контекст и результаты могут передаваться OpenAI.",
                                "The model can also edit other files on this Mac, run commands and use the network without further confirmation. Context and results may go to OpenAI."),
                      systemImage: "exclamationmark.shield").font(.callout).foregroundStyle(.orange)
                Toggle(L10n.pick("Полный доступ к Mac на одну задачу", "Allow full Mac access for this task"), isOn: $studio.allowed)
                if ShowMeRecording.supported {
                    Toggle(L10n.pick("Записать проверку в окне тестовой сборки · до 30 с", "Record the test build window · up to 30 s"), isOn: $studio.replay)
                }
            }.frame(maxWidth: .infinity, alignment: .leading).panelCard()
        } else {
            Label(L10n.pick("Для исправлений выберите корневую папку проекта Git в чате.", "Choose the Git project root in the chat to enable repairs."), systemImage: "folder.badge.questionmark")
                .foregroundStyle(.secondary)
        }
    }

    @ViewBuilder private var localEdits: some View {
        if s.localFiles.isNull {
            Button { showLocalFiles = true; s.listLocalEdits() } label: {
                Label(L10n.pick("Выбрать локальные правки", "Choose local edits"), systemImage: "folder.badge.plus")
            }.buttonStyle(PanelActionStyle())
        } else {
            let names = s.localPaths
            let count = s.selectedFiles.count
            let skipped = s.localFiles["skipped"].integer
            VStack(alignment: .leading, spacing: 7) {
                HStack {
                    Button { showLocalFiles.toggle() } label: {
                        Label(L10n.pick("Локальные правки · \(count) из \(names.count)", "Local edits · \(count) of \(names.count)"),
                              systemImage: showLocalFiles ? "chevron.down" : "chevron.right")
                            .frame(maxWidth: .infinity, alignment: .leading).contentShape(Rectangle())
                    }.buttonStyle(.plain).fontWeight(.medium)
                    Button { s.listLocalEdits() } label: {
                        Label(L10n.pick("Обновить", "Refresh"), systemImage: "arrow.clockwise")
                    }.buttonStyle(PanelActionStyle())
                }
                if showLocalFiles {
                    if !names.isEmpty {
                        Button(count == names.count ? L10n.pick("Снять выбор", "Clear selection") : L10n.pick("Выбрать все", "Select all")) {
                            s.selectedFiles = count == names.count ? [] : Set(names)
                        }.buttonStyle(.link)
                        ScrollView {
                            LazyVStack(alignment: .leading, spacing: 7) {
                                ForEach(Array(s.localFiles["files"].items.enumerated()), id: \.offset) { _, file in
                                    let name = file["path"].text
                                    Toggle(isOn: Binding(get: { s.selectedFiles.contains(name) }, set: {
                                        if $0 { s.selectedFiles.insert(name) } else { s.selectedFiles.remove(name) }
                                    })) {
                                        HStack {
                                            Text(name).lineLimit(1).truncationMode(.middle).help(name)
                                            Spacer()
                                            if file["stamp"].text == "removed" {
                                                Text(L10n.pick("удалён", "deleted")).foregroundStyle(.orange)
                                            }
                                        }.contentShape(Rectangle())
                                    }.toggleStyle(.checkbox)
                                }
                            }.padding(.trailing, 9)
                        }.frame(height: min(164, CGFloat(names.count) * 27))
                    } else { Text(L10n.pick("Нет подходящих правок.", "No eligible edits.")) }
                    Text(L10n.pick("В копию попадут отмеченные файлы целиком. Снимите галочки с личных данных. Пропущено файлов — \(skipped).",
                                   "Selected files are copied in full. Deselect any private data. Files skipped — \(skipped)."))
                        .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
            }.panelCard(padding: 10)
        }
    }

    private var running: some View {
        VStack(alignment: .leading, spacing: 18) {
            HStack {
                ProgressView().controlSize(.small)
                Text(s.taskID.flatMap { app.executions[$0]?.status } ?? s.status).font(.headline)
            }
            if let item = s.review {
                Label(URL(fileURLWithPath: item.source).lastPathComponent + " · " + String(item.base.prefix(8)), systemImage: "arrow.triangle.branch")
                Text(L10n.pick("Задача работает в отдельной папке. Можно закрыть это окно и вернуться к сравнению через Show Me.", "The task runs in a separate checkout. Close this window and return through Show Me."))
                    .foregroundStyle(.secondary)
            }
        }.frame(maxWidth: .infinity, alignment: .leading).panelCard()
    }

    @ViewBuilder private var result: some View {
        if s.working { ProgressView().controlSize(.small) }
        if let review = s.review {
            HStack(alignment: .top, spacing: 10) {
                comparison(L10n.pick("До", "Before"), s.clip, s.beforePlayer)
                comparison(L10n.pick("После", "After"), s.after, s.afterPlayer)
            }
            HStack {
                if s.clip != nil && s.after != nil {
                    Button { s.play() } label: { Label(L10n.pick("Смотреть вместе", "Play together"), systemImage: "play.fill") }
                        .buttonStyle(PanelActionStyle())
                }
                Spacer()
                Button { NSWorkspace.shared.selectFile(nil, inFileViewerRootedAtPath: review.checkout) } label: {
                    Label(L10n.pick("Рабочая копия", "Checkout"), systemImage: "folder")
                }.buttonStyle(PanelActionStyle())
                Button { remove = true } label: { Image(systemName: "trash") }.buttonStyle(PanelActionStyle())
                    .help(L10n.pick("Удалить локальное сравнение", "Delete local comparison"))
            }.disabled(s.working)
            if s.after != nil {
                Text(L10n.pick("Справа запись тестовой сборки. Сравните поведение вручную.", "The right video shows the test build. Compare the behavior yourself."))
                    .font(.callout).foregroundStyle(.secondary)
            }
            if !review.completed && !s.working {
                SettingsNotice(text: L10n.pick("Нет подтверждённого результата. Проверьте чат и рабочую копию перед повтором.",
                                              "No confirmed result. Check the chat and checkout before retrying."))
            }
        }
        if let answer = s.taskAnswer {
            Text(answer.text).textSelection(.enabled).lineSpacing(4)
                .frame(maxWidth: .infinity, alignment: .leading).fixedSize(horizontal: false, vertical: true)
            let commands = answer.agentRun?["items"].items.filter { !$0["command"].text.isEmpty } ?? []
            if !commands.isEmpty {
                DisclosureGroup(isExpanded: $showCommands) {
                    VStack(alignment: .leading, spacing: 10) {
                        ForEach(commands.indices, id: \.self) { i in
                            HStack(alignment: .top) {
                                let code = commands[i]["exit_code"]
                                Image(systemName: code.isNull ? "questionmark.circle" : code.integer == 0 ? "checkmark.circle" : "exclamationmark.circle")
                                    .foregroundStyle(code.isNull ? Color.secondary : code.integer == 0 ? PanelDesign.tint : .orange)
                                Text(commands[i]["command"].text).font(NativeTheme.codeFont).lineLimit(4).textSelection(.enabled)
                            }
                        }
                    }.padding(.top, 10)
                } label: { Text(L10n.pick("Выполненные команды", "Commands run") + " · \(commands.count)") }.panelCard()
            }
        }
        if let review = s.review {
            if let count = review.localSources?.count, count > 0 {
                Text(L10n.pick("Учтено локальных файлов — \(count). Показаны только изменения поверх них.",
                               "Started with \(count) local files. Only changes on top of them are shown."))
                    .font(.callout).foregroundStyle(.secondary)
            }
            if review.applied {
                Label(L10n.pick("Изменения перенесены в исходную папку", "Changes applied to the original folder"), systemImage: "checkmark.circle.fill").foregroundStyle(PanelDesign.tint)
            } else if !s.diff.isNull {
                if !s.diff["files"].items.isEmpty {
                    DisclosureGroup(isExpanded: $showDiff) {
                        VStack(alignment: .leading, spacing: 8) {
                            ForEach(s.diff["files"].items.map(\.text), id: \.self) { file in Label(file, systemImage: "doc").lineLimit(1).truncationMode(.middle) }
                            Divider()
                            ScrollView([.horizontal, .vertical]) {
                                Text(s.diff["patch"].text).font(NativeTheme.codeFont).textSelection(.enabled).fixedSize()
                            }.frame(height: 250)
                        }.padding(.top, 8).frame(maxWidth: .infinity, alignment: .leading)
                    } label: { Text(L10n.pick("Проверить изменения", "Review changes") + " · \(s.diff["files"].items.count)").font(.headline) }.panelCard()
                    if !s.diff["ready"].flag {
                        Text(L10n.pick("Исходники изменились. Проверьте обе папки вручную.", "Source changed. Compare both folders manually.")).foregroundStyle(.orange)
                    }
                } else { Text(L10n.pick("В копии нет изменений.", "No changes in the checkout.")).foregroundStyle(.secondary) }
            }
        }
    }

    private func comparison(_ title: String, _ clip: ShowMeClip?, _ player: AVPlayer) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title).font(.headline)
            Group {
                if let clip { ShowMePlayer(player: player, video: clip.video) }
                else {
                    Label(L10n.pick("Нет записи", "No recording"), systemImage: "video.slash")
                        .foregroundStyle(.secondary).frame(maxWidth: .infinity, maxHeight: .infinity)
                        .background(PanelDesign.fill)
                }
            }.frame(height: 158).clipShape(RoundedRectangle(cornerRadius: 10))
        }.frame(maxWidth: .infinity)
    }

    @ViewBuilder private var footer: some View {
        HStack(spacing: 10) {
            switch s.step {
            case .choose:
                Label(L10n.pick("Сначала предпросмотр. Отправка в Codex только по вашей команде.", "Preview first. Nothing goes to Codex until you send."), systemImage: "lock")
                    .font(.callout).foregroundStyle(.secondary).frame(maxWidth: .infinity, alignment: .leading)
            case .preview:
                let count = s.selection?.sampleTimes.count ?? 0
                let info = [count > 0 ? L10n.pick("до \(count) кадров", "up to \(count) frames") : nil, s.sound ? L10n.pick("звук", "audio") : nil].compactMap { $0 }
                Text("Codex  ·  " + info.joined(separator: " + ")).font(.callout).foregroundStyle(.secondary)
                Spacer()
                Button { s.send() } label: {
                    Label(s.repair ? L10n.pick("Исправить в копии", "Fix in a copy") : L10n.pick("Разобрать", "Analyze"), systemImage: "arrow.up")
                }.buttonStyle(PanelActionStyle(prominent: true)).disabled(s.repair && (!s.allowed || s.source?.workspacePath == nil))
            case .result, .running:
                if s.task != nil {
                    Button { s.openTask() } label: { Label(L10n.pick("Открыть чат", "Open chat"), systemImage: "bubble.left") }.buttonStyle(PanelActionStyle())
                }
                Spacer()
                if s.step == .running {
                    Button { s.cancel() } label: { Label(L10n.pick("Остановить", "Stop"), systemImage: "stop.fill") }.buttonStyle(PanelActionStyle())
                } else if let item = s.review, !item.applied {
                    Button { s.openRecent(item) } label: { Image(systemName: "arrow.clockwise") }
                        .buttonStyle(PanelActionStyle()).help(L10n.pick("Обновить сравнение", "Refresh comparison")).disabled(s.working)
                    Button(L10n.pick("Применить…", "Apply…")) { apply = true }
                        .buttonStyle(PanelActionStyle(prominent: true))
                        .disabled(!showDiff || !item.completed || s.working || !s.diff["ready"].flag)
                        .help(L10n.pick("Сначала раскройте изменения", "Open the change review first"))
                }
            default: EmptyView()
            }
        }
    }
}

private struct ShowMePlayer: NSViewRepresentable {
    let player: AVPlayer
    let video: Bool
    func makeNSView(context: Context) -> AVPlayerView {
        let view = AVPlayerView()
        view.controlsStyle = .inline
        view.showsFullScreenToggleButton = video
        view.videoGravity = .resizeAspect
        view.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        return view
    }
    func updateNSView(_ view: AVPlayerView, context: Context) {
        if view.player !== player { view.player = player }
    }
    static func dismantleNSView(_ view: AVPlayerView, coordinator: ()) { view.player = nil }
}
