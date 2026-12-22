import Foundation
import SwiftUI

/// The tablet renders locally. Its subscription never sends a message, grants
/// access, uploads an audio sample or sends motion back to the computer.
@MainActor
final class TabletDuckModel: ObservableObject {
    enum Link: Equatable { case local, connecting, online, refused, busy, lost }
    @Published private(set) var link: Link = .local
    @Published private(set) var mood: DuckMood = .idle
    @Published private(set) var gesture: DuckGesture?
    @Published var holidayHat = UserDefaults.standard.object(forKey: "duck.hat") as? Bool ?? DuckRhythm.hatSeason() {
        didSet { UserDefaults.standard.set(holidayHat, forKey: "duck.hat") }
    }
    @Published private(set) var answering = false
    @Published private(set) var showingReply = false
    @Published var draft = "" {
        didSet { if !draft.isEmpty && oldValue != draft { activity() } }
    }
    @Published private(set) var reply = ""
    @Published private(set) var replyTruncated = false
    @Published private(set) var readingReply = false
    @Published var issue: String?
    @Published private(set) var resting = false
    @Published private(set) var chatID: UUID?
    let mic = DuckDictation()
    let player = DuckVoice()
    let russian = R("ru", "en") == "ru"
    @Published var sound: DuckSound = .silent {
        didSet { if oldValue != sound { player.stop() } }
    }
    private var lastFrame: DuckFrame?
    private var lastReceived: Double = -100
    private var feedID = UUID()
    private var replyTask: Task<Void, Never>?
    private var owner = UUID()
    private var behavior = DuckBehavior()
    private var localUntil: Double = 0
    private var localInput = false
    private var nextClockCheck: Double = 0
    private var nightPace = false
    private var touch: CGPoint?
    private var touchUntil: Double = 0
    private var now: Double { ProcessInfo.processInfo.systemUptime }

    func select(_ id: UUID?) {
        if chatID != id {
            stopTalk()
            chatID = id; draft = ""; issue = nil
        }
    }

    func stopTalk() {
        owner = UUID()
        mic.stop(); player.stop()
        replyTask?.cancel(); replyTask = nil
        answering = false; showingReply = false
        readingReply = false; reply = ""; replyTruncated = false
    }

    func background() {
        stopTalk()
        feedID = UUID()
        lastFrame = nil; lastReceived = -100
        link = .local; touch = nil
        touchUntil = 0
        nextClockCheck = 0
        localInput = false
    }

    func follow(model: RemoteModel, seat: DuckSeat) async {
        let id = UUID()
        feedID = id
        lastFrame = nil
        guard let connection = model.connection, model.connected else { link = .local; return }
        guard model.duckAvailable else { link = .refused; return }
        let stream = RemoteDuckStream(target: connection, seat: seat, allowLoopback: model.allowLoopback)
        var delay = 1
        while current(id, model, connection) {
            link = .connecting
            do {
                try await stream.follow { [weak self, weak model] value in
                    guard let self, let model, self.current(id, model, connection) else { return }
                    self.capture(value)
                }
            } catch {
                guard current(id, model, connection) else { return }
                if lastFrame != nil { delay = 1 }
                lastFrame = nil; player.stop(); mic.stop()
                if let remote = error as? RemoteHTTPError {
                    if remote.status == 401 || remote.status == 403 || remote.status == 404 { link = .refused; return }
                    link = remote.code == "duck_visiting" ? .busy : .lost
                } else { link = .lost }
                do { try await Task.sleep(for: .seconds(delay)) } catch { return }
                delay = min(8, delay * 2)
            }
        }
    }
    private func current(_ id: UUID, _ model: RemoteModel, _ target: RemoteConnection) -> Bool {
        feedID == id && !Task.isCancelled && model.connected && model.duckAvailable && model.connection == target
    }

    func capture(_ value: DuckFrame, at time: Double = ProcessInfo.processInfo.systemUptime) {
        guard value.valid else { return }
        if lastFrame?.mood != value.mood || lastFrame?.event != value.event {
            let isCall = [.listening, .speaking, .muted].contains(value.mood)
            let requested = value.gesture != nil && lastFrame?.event != value.event && lastFrame != nil
            if isCall || requested || [.working, .waiting, .thinking, .happy, .error, .limit].contains(value.mood) {
                localUntil = 0; resting = false; localInput = false; behavior.action(.idle, now: time)
                if isCall || !showingReply { player.stop() }
            }
            if lastFrame != nil && !answering && !showingReply && !mic.active && !player.audible && localUntil <= time &&
                    [.night, .happy, .waiting, .error, .limit].contains(value.mood) {
                player.play(value.mood, mode: sound, russian: russian)
            }
        }
        lastFrame = value; lastReceived = time
        if link != .online { link = .online }
    }

    func action(_ cue: DuckMood) {
        guard !mic.active else { return }
        let stamp = now
        behavior.action(cue, now: stamp)
        resting = behavior.resting
        localInput = !resting
        localUntil = resting ? .greatestFiniteMagnitude : stamp + 1.7
        if cue != .happy || sound == .chirp {
            player.play(cue, mode: sound, russian: russian)
        } else {
            player.play(.idle, mode: sound, russian: russian)
        }
    }
    func play(_ gesture: DuckGesture) {
        guard !mic.active, !answering, !readingReply else { return }
        let time = now
        player.stop()
        behavior.play(gesture, now: time)
        resting = false; localInput = true
        localUntil = time + DuckRhythm.duration
    }

    /// Reading, scrolling or typing on this device is local activity. No
    /// input event is sent upstream on the read-only companion connection.
    func activity(at time: Double = ProcessInfo.processInfo.systemUptime) {
        behavior.activity(at: time)
        if !behavior.resting {
            if localUntil == .greatestFiniteMagnitude { localUntil = 0 }
            localInput = true
        }
    }
    func point(_ point: CGPoint, direct: Bool = true) {
        let time = now
        touch = point; touchUntil = time+1.6
        if direct && behavior.resting {
            behavior.action(.idle, now: time); resting = false; localUntil = time+1.6
        }
        activity(at: time)
    }
    func sample(at time: Double = ProcessInfo.processInfo.systemUptime, night: Bool? = nil) -> DuckFrame {
        // The surface samples this on the main actor. Publish speech edges
        // only, so the stop button appears even between network updates.
        let reading = showingReply && player.speaking
        if reading != readingReply { readingReply = reading }
        if time >= nextClockCheck {
            nightPace = DuckRhythm.isNight(Calendar.current.component(.hour, from: Date()))
            nextClockCheck = time + 1
        }
        let touched = touchUntil > time
        let aim: (Double, Double) = touched ? (Double(touch?.x ?? 0), Double(touch?.y ?? 0)) :
            UIAccessibility.isReduceMotionEnabled ? (0, -0.12) : (0.13*sin(time*0.64), -0.12+0.07*sin(time*0.72))
        let remote = time-lastReceived < 2.7 ? lastFrame : nil
        let busy = remote.map { ![.idle,.sleepy,.sleeping,.night].contains($0.mood) || $0.jobs > 0 } ?? false
        let interacting = mic.active || answering || reading
        var frame = behavior.frame(now: time, gaze: aim, motion: interacting || busy, night: night ?? nightPace)
        if interacting { localInput = true }
        if frame.mood == .sleeping { localInput = false }
        if let remote {
            // A heartbeat is not activity. Let the more awake surface win,
            // while explicit local sleep and real desktop signals have priority.
            let localLeads = localInput && (remote.mood == .sleeping ||
                (remote.mood == .sleepy && frame.mood == .idle) ||
                (remote.gesture != nil && behavior.quiet < DuckRhythm.curious))
            if busy || (localUntil <= time && !localLeads) { frame = remote }
            if touched { frame.x = DuckFrame.unit(aim.0); frame.y = DuckFrame.unit(aim.1) }
        }
        if mic.listening {
            frame.mood = .listening; frame.level = mic.level; frame.gesture = nil
        } else if reading || (player.audible && frame.mood != .night && frame.mood != .sleeping) {
            frame.mood = .speaking; frame.level = DuckFrame.unit(player.level); frame.gesture = nil
        } else if answering && [.idle,.sleepy,.sleeping].contains(frame.mood) {
            frame.mood = .thinking; frame.gesture = nil
        }
        frame.hat = holidayHat ? true : nil
        if mood != frame.mood { mood = frame.mood }
        if gesture != frame.gesture { gesture = frame.gesture }
        let asleep = frame.mood == .sleeping || frame.mood == .night
        if resting != asleep { resting = asleep }
        return frame
    }

    func dictate() async {
        guard !answering, chatID != nil else { return }
        if mic.active { mic.finish(); return }
        issue = nil; player.stop()
        let saved = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        let id = owner
        await mic.start(russian: russian) { [weak self] text in
            guard let self, self.owner == id else { return }
            self.draft = String((saved + (saved.isEmpty ? "" : " ") + text).prefix(20000))
        }
    }

    func send(_ model: RemoteModel) {
        let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !answering, !mic.active, let id = chatID, link == .online, model.canSend,
              model.duckAvailable, !text.isEmpty, !text.hasPrefix("/"),
              let proposed = model.chats.first(where: { $0.id == id }), proposed.runID == nil else { return }
        stopTalk()
        let generation = owner
        answering = true; issue = nil
        let wants = sound
        replyTask = Task { [weak self] in
            guard let self else { return }
            defer { if owner == generation { answering = false } }
            do {
                let page = try await model.duckTranscript(id)
                guard owner == generation, !Task.isCancelled, link == .online else { return }
                guard page.chat.provider == proposed.provider, page.chat.model == proposed.model,
                      page.chat.effectiveMode == proposed.effectiveMode, page.chat.remoteChatOnly == proposed.remoteChatOnly,
                      page.chat.account == proposed.account,
                      page.chat.runID == nil, page.chat.status != "running", page.chat.projectID == proposed.projectID
                else { throw MobileClientError.rejected("task_changed") }
                var sent = false
                let target = DuckReplyTarget(page: page, text: text)
                await model.submit(kind: .send, chat: page.chat, text: text) { sent = true }
                guard owner == generation, !Task.isCancelled else { return }
                guard sent else {
                    issue = model.error ?? R("Проверьте статус в чате.", "Check delivery in the chat.")
                    return
                }
                if draft.trimmingCharacters(in: .whitespacesAndNewlines) == text { draft = "" }
                let start = now
                while now-start < 180, owner == generation, model.connected && model.duckAvailable {
                    try await Task.sleep(for: .milliseconds(1400))
                    let result = try await model.duckTranscript(id)
                    guard owner == generation, !Task.isCancelled, chatID == id else { return }
                    if !(result.questions ?? []).isEmpty {
                        issue = R("Нужно уточнение. Откройте чат.", "Your input is needed in the chat.")
                        return
                    }
                    switch target.resolve(result) {
                    case .waiting: continue
                    case .ambiguous:
                        issue = R("Проверьте результат в чате.", "Check the result in the chat.")
                        return
                    case .response(let answer):
                        reply = answer.text
                        replyTruncated = answer.truncated
                        showingReply = true
                        let desktopSpeaking = lastFrame.map { [.listening, .speaking, .muted].contains($0.mood) } ?? false
                        if link == .online && sound == wants && !desktopSpeaking && !player.audible && !mic.active {
                            player.play(.happy, mode: sound, russian: russian, reply: reply)
                        }
                        return
                    }
                }
                if owner == generation { issue = R("Проверьте чат. Работа продолжается на компьютере.", "Check the chat on your computer for progress.") }
            } catch {
                if owner == generation && !Task.isCancelled {
                    issue = R("Проверьте чат и подключение. Повторной отправки не было.", "Check the chat and connection. Nothing was resent.")
                }
            }
        }
    }
}
