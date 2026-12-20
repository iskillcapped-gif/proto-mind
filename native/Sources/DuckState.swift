import Foundation

/// Also compiled into PM Remote. Only these bounded, presentation-only fields
/// travel over the companion stream. No file, account, image, transcript or tool.
enum DuckMood: String, Codable, CaseIterable {
    case idle, sleepy, sleeping, night, happy, working, listening, speaking, thinking, muted, waiting, error, limit
}

enum DuckSound: String, Codable, CaseIterable {
    case silent, chirp, voice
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

    var valid: Bool {
        version == 1 && x.isFinite && y.isFinite && level.isFinite &&
        (-1...1).contains(x) && (-1...1).contains(y) && (0...1).contains(level) &&
        (0...9).contains(jobs) && (0...2_147_483_647).contains(event)
    }

    static func unit(_ number: Double) -> Double {
        guard number.isFinite else { return 0 }
        return (min(1, max(-1, number)) * 1000).rounded() / 1000
    }

    static func decodeLine(_ bytes: Data) throws -> DuckFrame {
        guard bytes.count <= 512, bytes.starts(with: Data("data: ".utf8)) else { throw MobileClientError.disconnected }
        let value = try JSONDecoder().decode(Self.self, from: bytes.dropFirst(6))
        guard value.valid else { throw MobileClientError.disconnected }
        return value
    }
}

/// Event overrides are short-lived. The task engine and the actual voice call
/// always remain independent of the character. Time here is monotonic.
struct DuckBehavior {
    var lastActivity: Double
    var resting = false
    private(set) var event = 0
    private var override: DuckMood?
    private var until: Double = 0
    private var lastSignal: DuckMood?

    init(now: Double = ProcessInfo.processInfo.systemUptime) { lastActivity = now }

    mutating func action(_ mood: DuckMood, now: Double) {
        event = (event + 1) & 0x7fff_ffff
        lastActivity = now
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

    mutating func frame(now: Double, gaze: (Double, Double), motion: Bool, voice: DuckMood? = nil,
                        volume: Double = 0, jobs: Int = 0, question: Bool = false,
                        keyboardIdle: Double? = nil) -> DuckFrame {
        let important = voice ?? (question ? .waiting : jobs > 0 ? .working : nil)
        if motion || important != nil { lastActivity = now }
        if let idle = keyboardIdle, idle >= 0 && idle.isFinite { lastActivity = max(lastActivity, now-idle) }
        if let important, lastSignal != important {
            resting = false
            if override == .night || voice == .speaking || question { override = nil }
        }
        lastSignal = important
        if now >= until { override = nil }
        let mood: DuckMood
        if let voice, voice != .muted { mood = voice }
        else if question { mood = .waiting }
        else if let override { mood = override }
        else if resting { mood = .sleeping }
        else if let important { mood = important }
        else {
            let idle = now-lastActivity
            mood = idle >= 16 ? .sleeping : idle >= 7 ? .sleepy : .idle
        }
        let level = (mood == .speaking || mood == .listening) ? max(0, DuckFrame.unit(volume)) : 0
        return DuckFrame(x: DuckFrame.unit(gaze.0), y: DuckFrame.unit(gaze.1), mood: mood, level: level,
                         jobs: min(9, max(0, jobs)), event: event)
    }
}
