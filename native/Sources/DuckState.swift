import Foundation

/// Also compiled into PM Remote. Only these bounded, presentation-only fields
/// travel over the companion stream. No file, account, image, transcript or tool.
enum DuckMood: String, Codable, CaseIterable {
    case idle, sleepy, sleeping, night, happy, working, listening, speaking, thinking, muted, waiting, error, limit
}

enum DuckSound: String, Codable, CaseIterable {
    case silent, chirp, voice
}

/// Optional additions to the v1 pose, ignored by older PM Remote clients.
/// Send a gesture, never the idle timer, input source or screen contents.
enum DuckGesture: String, Codable, CaseIterable {
    case look, glasses, stretch, shrimp, yawn, nod
    case wave, ruffle, heart, bubble, firefly, dance, skate, tracks, tail

    var classic: Bool {
        switch self {
        case .look, .glasses, .stretch, .shrimp, .yawn, .nod: true
        default: false
        }
    }

    var mood: DuckMood { self == .yawn || self == .nod ? .sleepy : .idle }
    func title(russian: Bool) -> String {
        switch self {
        case .look: return russian ? "Осмотреться" : "Look around"
        case .glasses: return russian ? "Поправить очки" : "Adjust glasses"
        case .stretch: return russian ? "Потянуться" : "Stretch"
        case .shrimp: return russian ? "Поймать креветку" : "Catch a shrimp"
        case .yawn: return russian ? "Зевнуть" : "Yawn"
        case .nod: return russian ? "Клевать носом" : "Nod off"
        case .wave: return russian ? "Помахать крылышком" : "Wave hello"
        case .ruffle: return russian ? "Распушить пёрышки" : "Fluff up"
        case .heart: return russian ? "Послать сердечко" : "Send a heart"
        case .bubble: return russian ? "Надуть пузырь" : "Blow a bubble"
        case .firefly: return russian ? "Поймать светлячка" : "Catch a firefly"
        case .dance: return russian ? "Танец в наушниках" : "Headphone dance"
        case .skate: return russian ? "Прокатиться на скейте" : "Go skateboarding"
        case .tracks: return russian ? "Чьи тут следы?" : "Follow the footprints"
        case .tail: return russian ? "Показать хвостик" : "Show off the tail"
        }
    }
}

/// Daytime-equivalent seconds. At night the clock advances twice as fast.
/// Integrating elapsed time avoids instantly falling asleep at midnight or
/// waking a sleeping Duck at 05:00. The animation itself plays at normal speed.
enum DuckRhythm {
    static let curious: Double = 120
    static let drowsy: Double = 300
    static let asleep: Double = 600
    static let duration: Double = 6
    static let beats: [(Double,DuckGesture)] = [
        (curious,.look), (135,.wave), (149,.glasses), (166,.bubble), (182,.stretch),
        (198,.ruffle), (214,.shrimp), (232,.dance), (249,.heart), (266,.skate),
        (283,.firefly), (drowsy,.yawn), (323,.nod),
        (357,.nod), (391,.yawn), (431,.nod), (473,.nod),
        (514,.yawn), (549,.nod), (576,.nod), (587,.nod)
    ]
    static func hatSeason(on date: Date = Date()) -> Bool {
        let parts = Calendar(identifier: .gregorian).dateComponents([.month,.day], from: date)
        return (parts.month == 12 && (parts.day ?? 0) >= 15) || (parts.month == 1 && (parts.day ?? 31) <= 7)
    }
    static func isNight(_ hour: Int) -> Bool { (0..<5).contains(hour) }
}

enum DuckSeat: String, Codable, CaseIterable {
    case below, left, right, above

    /// u,v are in the display's local coordinates with the origin at top left.
    func gaze(_ u: Double, _ v: Double) -> (Double, Double) {
        let x = max(0, min(u, 1)), y = max(0, min(v, 1))
        switch self {
        case .below: return ((x - 0.5) * 2, -0.14 - (1-y)*0.86)
        case .above: return ((x - 0.5) * 2, 0.14 + y*0.86)
        case .left: return (0.15 + x*0.85, (y-0.5)*2)
        case .right: return (-0.15 - (1-x)*0.85, (y-0.5)*2)
        }
    }
}

struct DuckFrame: Codable, Equatable {
    var version = 1
    var x: Double = 0
    var y: Double = -0.12
    var mood: DuckMood = .idle
    var level: Double = 0
    var jobs = 0
    var event = 0
    var gesture: DuckGesture? = nil
    var hat: Bool? = nil  // local appearance, never required by the remote protocol
    // Older companions decode 'gesture' as a closed enum. They can ignore a
    // new optional key and keep the same live stream, gaze and voice state.
    var extraGesture: DuckGesture? = nil

    func wireData() throws -> Data {
        var packet = self
        packet.hat = nil
        if let gesture, !gesture.classic {
            packet.gesture = nil
            packet.extraGesture = gesture
        }
        return try JSONEncoder().encode(packet)
    }

    var valid: Bool {
        version == 1 && extraGesture == nil && x.isFinite && y.isFinite && level.isFinite &&
        (-1...1).contains(x) && (-1...1).contains(y) && (0...1).contains(level) &&
        (0...9).contains(jobs) && (0...2_147_483_647).contains(event) &&
        (gesture == nil || (gesture?.mood == mood && jobs == 0 && level == 0))
    }

    static func unit(_ number: Double) -> Double {
        guard number.isFinite else { return 0 }
        return (min(1, max(-1, number)) * 1000).rounded() / 1000
    }

    static func decodeLine(_ bytes: Data) throws -> DuckFrame {
        guard bytes.count <= 512, bytes.starts(with: Data("data: ".utf8)) else { throw MobileClientError.disconnected }
        var value = try JSONDecoder().decode(Self.self, from: bytes.dropFirst(6))
        value.hat = nil
        if let cue = value.extraGesture {
            guard !cue.classic, value.gesture == nil else { throw MobileClientError.disconnected }
            value.extraGesture = nil
            value.gesture = cue
        }
        guard value.valid else { throw MobileClientError.disconnected }
        return value
    }
}

/// Event overrides are short-lived. The task engine and the actual voice call
/// always remain independent of the character. Time here is monotonic.
struct DuckBehavior {
    private(set) var lastActivity: Double
    private(set) var resting = false
    private var lastSample: Double
    private(set) var quiet: Double = 0
    private var nightNap = false
    private var preview: DuckGesture?
    private var beatStarted: Double = 0
    private var beat: DuckGesture?
    private(set) var event = 0
    private var override: DuckMood?
    private var until: Double = 0

    init(now: Double = ProcessInfo.processInfo.systemUptime) {
        lastActivity = now
        lastSample = now
    }

    mutating func activity(at time: Double) {
        guard time.isFinite && time >= lastActivity else { return }
        lastActivity = time
        quiet = 0
        lastSample = time
        beat = nil
        // A deliberate nap stays put. The late-night joke, in contrast,
        // leaves Duck in a light sleep until the next real interaction.
        if nightNap && time >= until { resting = false; nightNap = false }
    }

    mutating func action(_ mood: DuckMood, now: Double) {
        event = (event + 1) & 0x7fff_ffff
        activity(at: now)
        preview = nil
        nightNap = mood == .night
        resting = mood == .sleeping || mood == .night
        override = mood
        switch mood {
        case .night: until = now + 10.1
        case .happy: until = now + 1.6
        case .limit: until = now + 4.8
        case .error: until = now + 3.3
        default: until = now
        }
    }

    mutating func play(_ gesture: DuckGesture, now: Double) {
        action(.idle, now: now)
        override = nil
        preview = gesture
        until = now + DuckRhythm.duration
    }

    mutating func frame(now: Double, gaze: (Double, Double), motion: Bool, voice: DuckMood? = nil,
                        volume: Double = 0, jobs: Int = 0, question: Bool = false,
                        keyboardIdle: Double? = nil, scrollIdle: Double? = nil, night: Bool = false) -> DuckFrame {
        let important = voice ?? (question ? .waiting : jobs > 0 ? .working : nil)
        // The idle samples describe the last real input. A periodic sample
        // is not itself an interaction, including while the pointer is still.
        for idle in [keyboardIdle, scrollIdle].compactMap({ $0 }) where idle.isFinite && idle >= 0 {
            let stamp = now - idle
            if stamp > lastActivity + 0.002 { activity(at: stamp) }
        }
        if motion || important != nil { activity(at: now) }
        let previous = quiet
        quiet = min(DuckRhythm.asleep, quiet + max(0, now-lastSample) * (night ? 2 : 1))
        lastSample = now
        if important != nil {
            preview = nil
            resting = false
            nightNap = false
            if override == .night || voice == .speaking || question { override = nil }
        }
        if now >= until { override = nil; preview = nil }
        if quiet >= DuckRhythm.curious && quiet < DuckRhythm.asleep {
            if let (start, gesture) = DuckRhythm.beats.last(where: { previous < $0.0 && $0.0 <= quiet }) {
                beat = gesture
                beatStarted = now - (quiet-start)/(night ? 2 : 1)
            }
        }
        if now - beatStarted >= DuckRhythm.duration { beat = nil }
        let mood: DuckMood
        var gesture: DuckGesture?
        if let voice, voice != .muted { mood = voice }
        else if question { mood = .waiting }
        else if let override { mood = override }
        else if resting { mood = .sleeping }
        else if let important { mood = important }
        else if let preview { mood = preview.mood; gesture = preview }
        else {
            mood = quiet >= DuckRhythm.asleep ? .sleeping : quiet >= DuckRhythm.drowsy ? .sleepy : .idle
            if beat?.mood == mood { gesture = beat }
        }
        let level = (mood == .speaking || mood == .listening) ? max(0, DuckFrame.unit(volume)) : 0
        return DuckFrame(x: DuckFrame.unit(gaze.0), y: DuckFrame.unit(gaze.1), mood: mood, level: level,
                         jobs: min(9, max(0, jobs)), event: event, gesture: gesture)
    }
}
