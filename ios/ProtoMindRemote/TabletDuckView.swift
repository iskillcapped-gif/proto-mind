import SwiftUI
import UIKit

/// Only covers the Duck surface. Trackpad and wheel scrolling have no
/// finger location, so the regular gaze drag gesture never sees them.
private struct DuckScrollSurface: UIViewRepresentable {
    let onScroll: () -> Void

    final class Pad: UIView, UIGestureRecognizerDelegate {
        var onScroll: (() -> Void)?
        override init(frame: CGRect) {
            super.init(frame: frame)
            let pan = UIPanGestureRecognizer(target:self, action:#selector(scroll(_:)))
            pan.allowedScrollTypesMask = .all
            pan.allowedTouchTypes = []
            pan.cancelsTouchesInView = false
            pan.delegate = self
            addGestureRecognizer(pan)
        }
        required init?(coder: NSCoder) { return nil }
        @objc private func scroll(_ sender: UIPanGestureRecognizer) {
            if sender.state == .began || sender.state == .changed { onScroll?() }
        }
        func gestureRecognizer(_ gestureRecognizer: UIGestureRecognizer,
                               shouldRecognizeSimultaneouslyWith otherGestureRecognizer: UIGestureRecognizer) -> Bool { true }
    }

    func makeUIView(context: Context) -> Pad { Pad(frame:.zero) }
    func updateUIView(_ view: Pad, context: Context) { view.onScroll=onScroll }
}

private struct DuckReadingActivity: ViewModifier {
    let duck: TabletDuckModel
    @ViewBuilder func body(content: Content) -> some View {
        if #available(iOS 18, *) {
            content.onScrollGeometryChange(for: CGFloat.self) { $0.contentOffset.y } action: { _,_ in duck.activity() }
        } else {
            content.simultaneousGesture(DragGesture(minimumDistance: 1).onChanged { _ in duck.activity() })
        }
    }
}

private struct DuckLinkID: Equatable {
    let active: Bool
    let available: Bool
    let device: UUID?
    let seat: DuckSeat
}

extension DuckSeat {
    var title: String {
        switch self {
        case .below: return R("Под монитором", "Below display")
        case .above: return R("Над монитором", "Above display")
        case .left: return R("Слева от монитора", "Left of display")
        case .right: return R("Справа от монитора", "Right of display")
        }
    }
}
extension DuckSound {
    var title: String {
        switch self {
        case .silent: return R("Тихо", "Silent")
        case .chirp: return R("Писк", "Chirps")
        case .voice: return R("Голос", "Voice")
        }
    }
}

struct TabletDuckView: View {
    @ObservedObject var model: RemoteModel
    @StateObject private var duck = TabletDuckModel()
    @Environment(\.scenePhase) private var scene
    @Environment(\.dismiss) private var dismiss
    @AppStorage("duck.seat") private var seat: DuckSeat = .below
    @AppStorage("duck.audio") private var audio: DuckSound = .silent
    @AppStorage("duck.auto") private var auto = UIDevice.current.userInterfaceIdiom == .pad
    @AppStorage("duck.bright") private var keepAwake = false
    @State private var idleBefore: Bool?
    @State private var controls = true
    @State private var writing = false
    @State private var nightID = UUID()
    @State private var night = false
    @State private var nightLine = false

    private var owner: DuckLinkID {
        DuckLinkID(active: scene == .active, available: model.connected && model.duckAvailable,
                   device: model.connection?.deviceID, seat: seat)
    }
    private var current: MobileChat? { model.chats.first { $0.id == duck.chatID } }

    var body: some View {
        ZStack {
            Color(red: 0.038, green: 0.076, blue: 0.148).ignoresSafeArea()
            GeometryReader { geo in
                DuckSurface(compact: false, russian: duck.russian, sample: { duck.sample() })
                    .frame(width: geo.size.width, height: geo.size.height)
                    .overlay {
                        DuckScrollSurface { duck.activity() }.contentShape(Rectangle())
                            .gesture(DragGesture(minimumDistance: 0).onChanged { value in
                                guard !night else { return }
                                let s = max(1, min(geo.size.width, geo.size.height) * 0.27)
                                duck.point(CGPoint(x: tanh((value.location.x - geo.size.width/2)/s),
                                                   y: tanh((value.location.y - geo.size.height*0.44)/s)))
                            }.onEnded { value in
                                guard abs(value.translation.width)+abs(value.translation.height) < 13 else { return }
                                if !controls { night = false; controls = true }
                                else if writing { writing = false; duck.mic.stop() }
                                else { duck.action(.happy) }
                            })
                            .onContinuousHover { phase in
                                guard !night, case .active(let location) = phase else { return }
                                let s = max(1, min(geo.size.width, geo.size.height) * 0.27)
                                duck.point(CGPoint(x: tanh((location.x - geo.size.width/2)/s),
                                                   y: tanh((location.y - geo.size.height*0.44)/s)), direct: false)
                            }
                            .accessibilityElement().accessibilityLabel(R("Уточка", "Duck"))
                            .accessibilityHint(R("Коснитесь, чтобы вернуть кнопки или погладить.", "Tap to restore controls or pet Duck."))
                            .accessibilityAddTraits(.isButton)
                            .accessibilityIdentifier("duck.pet")
                            .accessibilityValue(night && nightLine ? R("Брат… Мы же договорились спать.", "Bro… We agreed to go to bed.") : duck.gesture?.title(russian: duck.russian) ?? linkTitle)
                            .accessibilityAction { if controls { duck.action(.happy) } else { controls = true; night = false } }
                    }
            }.ignoresSafeArea()
            if controls {
                VStack(spacing: 0) {
                    topBar
                    Spacer(minLength: 6)
                    if duck.showingReply && !writing {
                        DuckReplyCard(duck: duck)
                            .padding(.bottom, 10)
                    }
                    if let issue = duck.issue ?? model.error, model.connection != nil {
                        Text(issue).font(.footnote).padding(10).background(.thinMaterial, in: RoundedRectangle(cornerRadius: 13))
                    }
                    if writing {
                        DuckMessageBar(duck: duck, mic: duck.mic, model: model, chat: current, close: {
                            duck.mic.stop(); writing = false
                        }).frame(maxWidth: 580)
                    } else {
                        bottomBar
                    }
                }
                .padding(.horizontal, 14).padding(.vertical, 10)
            }
        }
        .foregroundStyle(.white).tint(Color(red: 0.48, green: 0.94, blue: 0.85))
        .preferredColorScheme(.dark)
        .statusBarHidden(!controls).persistentSystemOverlays(controls ? .automatic : .hidden)
        .onAppear {
            idleBefore = UIApplication.shared.isIdleTimerDisabled
            duck.sound = audio; chooseChat()
            updateIdle()
        }
        .onDisappear {
            duck.background()
            if let idleBefore { UIApplication.shared.isIdleTimerDisabled = idleBefore }
        }
        .onChange(of: keepAwake) { _, _ in updateIdle() }
        .onChange(of: scene) { _, phase in
            if phase == .background || (phase == .inactive && !duck.mic.preparing) {
                duck.background(); controls = true; night = false; writing = false
            }
            if phase == .active { duck.activity() }
            updateIdle()
        }
        .task(id: scene == .active) {
            guard scene == .active, model.connection != nil else { return }
            while !Task.isCancelled {
                // A chat underneath Duck should not keep transferring its messages.
                await model.refresh(includeSelection: false)
                do { try await Task.sleep(for: .seconds(4)) } catch { return }
            }
        }
        .onChange(of: audio) { _, value in duck.sound = value }
        .onChange(of: model.chats.map(\.id)) { _, _ in chooseChat() }
        .onChange(of: owner.available) { _, enabled in
            if !enabled {
                writing = false; duck.stopTalk(); controls = true
            }
        }
        .task(id: owner) {
            if scene == .active { await duck.follow(model: model, seat: seat) }
        }
        .task(id: night ? nightID : nil) {
            guard night else { return }
            let sceneID = nightID
            do {
                try await Task.sleep(for: .milliseconds(2910))
                guard night, nightID == sceneID, !Task.isCancelled else { return }
                nightLine = true
                try await Task.sleep(for: .milliseconds(7140))
            } catch { return }
            // Dismissing the scene early hands control back to the user.
            // An old timer must never reveal controls they have since hidden.
            guard night, nightID == sceneID, !Task.isCancelled else { return }
            nightLine = false; night = false; controls = true
        }
    }

    private func chooseChat() {
        if let id = duck.chatID, !model.chats.contains(where: { $0.id == id }) {
            duck.select(nil); writing = false
        }
        if duck.chatID == nil {
            duck.select(model.chats.first(where: { $0.id == model.selected })?.id ??
                        model.chats.first(where: { $0.home == true })?.id)
        }
    }
    private func updateIdle() {
        guard let idleBefore else { return }
        UIApplication.shared.isIdleTimerDisabled = (scene == .active && keepAwake) || idleBefore
    }
    private var linkTitle: String {
        switch duck.link {
        case .local: return model.connection == nil ? R("Знакомство", "Preview") : R("Нет связи", "Offline")
        case .connecting: return R("Подключение…", "Connecting…")
        case .refused: return R("Нужен доступ", "Permission needed")
        case .busy: return R("На другом устройстве", "On another device")
        case .lost: return R("Переподключение…", "Reconnecting…")
        case .online:
            switch duck.mood {
            case .listening: return R("Слушаю", "Listening")
            case .speaking: return R("Говорю", "Speaking")
            case .thinking, .working: return R("Работаю", "Working")
            case .waiting: return R("Нужен ответ", "Question")
            case .error, .limit: return R("Проверьте чат", "Check chat")
            default: return R("На связи", "Connected")
            }
        }
    }
    private func symbol(_ icon: String, _ label: String) -> some View {
        Image(systemName: icon).font(.body.weight(.medium)).frame(width: 44, height: 44)
            .contentShape(Circle()).background(.ultraThinMaterial, in: Circle())
            .accessibilityLabel(label)
    }
    private var topBar: some View {
        HStack(spacing: 7) {
            Button { dismiss() } label: { symbol("chevron.down", R("Вернуться к чатам", "Back to chats")) }
            Label(linkTitle, systemImage: duck.link == .online ? "desktopcomputer" : "bird.fill")
                .font(.caption.weight(.medium)).lineLimit(1).minimumScaleFactor(0.76)
                .padding(.horizontal, 12).frame(height: 36).background(.ultraThinMaterial, in: Capsule())
                .accessibilityIdentifier("duck.link")
            Spacer(minLength: 0)
            Button {
                duck.mic.stop(); writing = false; controls = false
            } label: { symbol("viewfinder", R("Спрятать кнопки", "Hide controls")) }
            Menu {
                Picker(R("Где стоит устройство?", "Position"), selection: $seat) {
                    ForEach(DuckSeat.allCases, id: \.self) { value in Text(value.title).tag(value) }
                }
                Picker(R("Звук на устройстве", "Device audio"), selection: $audio) {
                    ForEach(DuckSound.allCases, id: \.self) { value in Text(value.title).tag(value) }
                }
                Toggle(R("Открывать при подключении", "Open on connection"), isOn: $auto)
                Toggle(R("Оставлять экран включённым", "Keep display awake"), isOn: $keepAwake)
                Button { duck.action(.happy) } label: { Label(R("Погладить", "Pet Duck"), systemImage: "heart") }
                Menu {
                    Toggle(R("Новогодняя шапка", "Holiday hat"), isOn: $duck.holidayHat)
                    Divider()
                    ForEach(DuckGesture.allCases, id: \.self) { trick in
                        Button(trick.title(russian: duck.russian)) { duck.play(trick) }
                    }
                } label: { Label(R("Утиные дела", "Duck antics"), systemImage: "sparkles") }
                .disabled(duck.answering || duck.readingReply || duck.mic.active)
                Button { oneMore() } label: { Label(R("Ещё один проект · 03:00", "One more project · 03:00"), systemImage: "moon.stars") }
            } label: { symbol("slider.horizontal.3", R("Настроить Уточку", "Duck options")) }
                .accessibilityIdentifier("duck.options")
        }.buttonStyle(.plain)
    }

    private func oneMore() {
        duck.mic.stop(); writing = false; controls = false
        nightLine = false; night = true; nightID = UUID(); duck.action(.night)
    }
    private var bottomBar: some View {
        VStack(spacing: 10) {
            if duck.link == .refused || (duck.link == .online && model.chats.isEmpty) {
                Text(duck.link == .refused
                     ? R("В ПМ на компьютере включите «Уточка» рядом с этим устройством в настройках PM Remote.",
                         "Enable Duck next to this device in PM Remote settings on your computer.")
                     : R("Для разговора откройте этому устройству доступ к Пульсу или другому чату.", "Share your home chat or another conversation for voice messages."))
                    .font(.footnote).multilineTextAlignment(.center).frame(maxWidth: 460)
                    .padding(10).background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 15))
            }
            HStack(spacing: 6) {
                Button { duck.action(duck.resting ? .idle : .sleeping) } label: {
                    symbol(duck.resting ? "sun.max" : "moon.zzz", duck.resting ? R("Разбудить", "Wake") : R("Спать", "Sleep"))
                }
                if duck.link == .online && !model.chats.isEmpty {
                    Menu {
                        ForEach(model.chats) { chat in
                            Button { duck.select(chat.id) } label: {
                                Label(chat.title, systemImage: duck.chatID == chat.id ? "checkmark" : (chat.home == true ? "bird" : "bubble.left"))
                            }
                        }
                    } label: {
                        Text(current?.title ?? R("Выбрать чат", "Choose chat"))
                            .lineLimit(1).font(.callout.weight(.medium)).padding(.horizontal, 14).frame(height: 44)
                            .background(.thinMaterial, in: Capsule())
                    }
                    Button { writing = true } label: {
                        symbol("keyboard", R("Написать", "Write"))
                    }.disabled(current == nil || duck.answering)
                    Button {
                        writing = true
                        Task { await duck.dictate() }
                    } label: {
                        Image(systemName: duck.answering ? "ellipsis" : "mic.fill")
                            .frame(width: 54, height: 54).background(.mint, in: Circle())
                            .foregroundStyle(.black).accessibilityLabel(R("Продиктовать сообщение", "Dictate a message"))
                    }.disabled(current == nil || duck.answering).opacity(current == nil ? 0.55 : 1)
                } else {
                    Button { oneMore() } label: {
                        Label(R("Ещё один проект", "One more project"), systemImage: "folder.badge.plus")
                            .font(.subheadline.weight(.medium)).lineLimit(1).minimumScaleFactor(0.7)
                            .padding(.horizontal, 15).frame(height: 44).background(.ultraThinMaterial, in: Capsule())
                    }
                }
                Menu {
                    Picker(R("Звук", "Sound"), selection: $audio) {
                        ForEach(DuckSound.allCases, id: \.self) { value in Text(value.title).tag(value) }
                    }
                } label: {
                    symbol(audio == .silent ? "speaker.slash" : audio == .voice ? "waveform" : "music.note",
                           R("Звук", "Sound") + " · " + audio.title)
                }
            }.buttonStyle(.plain).frame(maxWidth: 520)
        }
    }
}

private struct DuckReplyCard: View {
    @ObservedObject var duck: TabletDuckModel
    @State private var expanded = false

    @ViewBuilder private var stop: some View {
        if duck.readingReply {
            Button { duck.player.stop() } label: {
                Image(systemName: "stop.circle.fill")
                    .font(.title2).frame(width: 42, height: 42)
                    .accessibilityLabel(R("Остановить озвучку", "Stop speech"))
            }
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(duck.reply).lineLimit(3).font(.callout).textSelection(.enabled)
                .accessibilityIdentifier("duck.reply")
            HStack(spacing: 10) {
                Button { expanded = true } label: {
                    Label(R("Развернуть", "Expand"), systemImage: "arrow.up.left.and.arrow.down.right")
                        .frame(minHeight: 40)
                }.accessibilityIdentifier("duck.expandReply")
                Spacer(minLength: 0)
                stop
                Button(R("Скрыть ответ", "Hide reply")) { duck.stopTalk() }
                    .frame(minHeight: 40)
            }.font(.subheadline.weight(.medium))
        }
        .padding(.horizontal, 16).padding(.top, 14).padding(.bottom, 4)
        .frame(maxWidth: 560, alignment: .leading)
        .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 18))
        .sheet(isPresented: $expanded) {
            NavigationStack {
                ScrollView {
                    VStack(alignment: .leading, spacing: 18) {
                        Text(duck.reply).textSelection(.enabled).lineSpacing(4)
                            .accessibilityIdentifier("duck.replyText")
                        if duck.replyTruncated {
                            Text(R("Это часть ответа. Откройте чат, чтобы дочитать.",
                                   "This is a preview. Open the conversation to read the rest."))
                                .font(.footnote).foregroundStyle(.secondary)
                        }
                    }
                    .frame(maxWidth: 660, alignment: .leading).padding(22)
                }
                .modifier(DuckReadingActivity(duck: duck))
                .navigationTitle(R("Ответ", "Reply")).navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .topBarLeading) { stop }
                    ToolbarItem(placement: .confirmationAction) {
                        Button(R("Готово", "Done")) { expanded = false }
                            .accessibilityIdentifier("duck.collapseReply")
                    }
                }
            }.presentationDetents([.medium, .large]).presentationDragIndicator(.visible)
        }
    }
}

private struct DuckMessageBar: View {
    @ObservedObject var duck: TabletDuckModel
    @ObservedObject var mic: DuckDictation
    @ObservedObject var model: RemoteModel
    let chat: MobileChat?
    let close: () -> Void
    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack {
                if let chat {
                    VStack(alignment: .leading, spacing: 3) {
                        Text(chat.title).font(.headline).lineLimit(1)
                        Text([chat.model, chat.fullAccess ? R("Полный доступ", "Full access") : R("Чат", "Chat")].filter { !$0.isEmpty }.joined(separator: " · "))
                            .foregroundStyle(chat.fullAccess ? Color.orange : .secondary).lineLimit(2)
                    }
                }
                Spacer()
                Button(action: close) { Image(systemName: "xmark").frame(width: 36, height: 36).accessibilityLabel(R("Свернуть", "Collapse")) }
            }
            HStack(alignment: .center) {
                Button { Task { await duck.dictate() } } label: {
                    Image(systemName: mic.active ? "stop.circle.fill" : "mic.fill").font(.title2)
                        .foregroundStyle(mic.active ? Color.orange : .mint).frame(width: 40, height: 44)
                        .accessibilityLabel(mic.active ? R("Завершить диктовку", "End dictation") : R("Начать диктовку", "Start dictation"))
                }.disabled(duck.answering || mic.finishing)
                TextField(R("Сообщение", "Message"), text: $duck.draft, axis: .vertical)
                    .lineLimit(1...3).textFieldStyle(.plain).disabled(mic.active || duck.answering)
                    .accessibilityIdentifier("duck.message")
                Button {
                    duck.send(model)
                } label: {
                    Image(systemName: "arrow.up.circle.fill").font(.title).frame(width: 42, height: 44)
                        .accessibilityLabel(R("Отправить в выбранный чат", "Send to selected chat"))
                }.disabled(!model.canSend || duck.link != .online || chat?.runID != nil || duck.answering || mic.active ||
                           duck.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ||
                           duck.draft.trimmingCharacters(in: .whitespacesAndNewlines).hasPrefix("/"))
            }
            Text(mic.warning ?? (mic.finishing ? R("Завершаю диктовку…", "Finishing dictation…") :
                  mic.active ? R("Диктовка на устройстве. Нажмите «Стоп» перед отправкой.", "On-device dictation. Tap Stop before sending.") :
                  chat?.runID != nil ? R("Подождите завершения текущей задачи.", "Wait for this task to finish.") :
                  R("Отправится только текст. Действуют права и тариф этого чата.", "Only text is sent. This chat’s permissions and usage rates apply.")))
                .foregroundStyle(.secondary)
        }.font(.footnote).padding(14).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 24))
        .onChange(of: duck.draft) { old, new in if !old.isEmpty && new.isEmpty && duck.answering { close() } }
    }
}
