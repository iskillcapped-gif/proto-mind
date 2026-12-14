import SwiftUI

/// Only the small cube emblem observes this meter. The open voice window
/// samples its envelopes at the display cadence, independently of PCM packets.
@MainActor
final class VoiceLevels: ObservableObject {
    @Published var input = 0.0 { didSet { microphone.set(input) } }
    @Published var output = 0.0 { didSet { playback.set(output) } }
    private var microphone = Envelope()
    private var playback = Envelope()

    private struct Envelope {
        var start = 0.0, end = 0.0, changed = 0.0

        mutating func set(_ next: Double) {
            let now = Date.timeIntervalSinceReferenceDate
            start = value(at: now)
            end = next
            changed = now
        }
        func value(at time: Double) -> Double {
            let duration = end > start ? 0.055 : 0.18
            let progress = min(1, max(0, (time - changed) / duration))
            return start + (end - start) * (1 - pow(1 - progress, 2))
        }
    }
    func sample(at time: Double, speaking: Bool) -> Double {
        (speaking ? playback : microphone).value(at: time)
    }
}

/// Only the artwork ticks. The transcript, timer and app model do not receive
/// animation events. A hidden panel, an idle call and Reduce Motion all use a still.
struct VoiceOrb: View, Equatable {
    static func == (left: VoiceOrb, right: VoiceOrb) -> Bool {
        left.state == right.state && left.levels === right.levels && left.visible == right.visible
    }
    enum State {
        case ready, connecting, listening, thinking, speaking, muted, review, error

        var accent: Color {
            switch self {
            case .ready, .connecting: return Color(red: 0.55, green: 0.73, blue: 1)
            case .listening: return Color(red: 0.33, green: 0.94, blue: 0.95)
            case .thinking: return Color(red: 1, green: 0.75, blue: 0.43)
            case .speaking: return Color(red: 0.77, green: 0.65, blue: 1)
            case .muted: return Color(red: 0.73, green: 0.77, blue: 0.85)
            case .review: return Color(red: 0.57, green: 0.93, blue: 0.76)
            case .error: return Color(red: 1, green: 0.56, blue: 0.5)
            }
        }

        var moving: Bool { self == .listening || self == .speaking || self == .thinking || self == .connecting }
    }

    let state: State
    let levels: VoiceLevels
    let visible: Bool
    @Environment(\.accessibilityReduceMotion) private var reducedMotion
    @Environment(\.isLuminanceReduced) private var dimmed

    var body: some View {
        let active = state.moving && visible && !reducedMotion && !dimmed
        TimelineView(.animation(minimumInterval: 1 / 24, paused: !active)) { frame in
            let time = active ? frame.date.timeIntervalSinceReferenceDate : 1.4
            let strength = active ? levels.sample(at: time, speaking: state == .speaking) : 0
            Canvas { context, size in
                VoiceOrbField.draw(&context, size: size, state: state, time: time, level: strength)
            }
        }.accessibilityHidden(true).allowsHitTesting(false)
    }
}

/// A deformed spherical surface, projected in depth. Each latitude is a
/// translucent filament, with small glints on the part facing the listener.
enum VoiceOrbField {
    private struct Light {
        let r, g, b: Double
        init(_ r: Double, _ g: Double, _ b: Double) { self.r = r; self.g = g; self.b = b }
        func color(_ alpha: Double) -> Color { Color(red: r, green: g, blue: b, opacity: alpha) }
        func toward(_ other: Light, _ t: Double) -> Light {
            Light(r + (other.r - r) * t, g + (other.g - g) * t, b + (other.b - b) * t)
        }
    }

    private static func lights(_ state: VoiceOrb.State) -> (Light, Light, Light) {
        switch state {
        case .listening, .review: return (Light(0.1, 1, 0.88), Light(0.18, 0.66, 1), Light(0.52, 0.27, 1))
        case .speaking: return (Light(0.33, 0.9, 1), Light(0.56, 0.36, 1), Light(1, 0.36, 0.78))
        case .thinking: return (Light(1, 0.82, 0.38), Light(1, 0.37, 0.27), Light(0.62, 0.26, 1))
        case .muted: return (Light(0.85, 0.92, 1), Light(0.49, 0.61, 0.74), Light(0.44, 0.48, 0.58))
        case .error: return (Light(1, 0.7, 0.38), Light(0.94, 0.34, 0.24), Light(0.84, 0.26, 0.42))
        default: return (Light(0.14, 0.92, 1), Light(0.32, 0.44, 1), Light(0.7, 0.32, 1))
        }
    }

    private static let circle: [(Double, Double, Double)] = (0...144).map {
        let angle = Double($0) * .pi / 72
        return (angle, cos(angle), sin(angle))
    }
    private static let dust: [(angle: Double, radius: Double, brightness: Double)] = (1...254).map {
        let n = Double($0)
        return (n * 2.399963, 0.82 + pow(abs(sin(n * 18.927)), 2.8) * 0.76, 0.5 + 0.5 * cos(n * 37.2))
    }

    static func draw(_ cg: inout GraphicsContext, size: CGSize, state: VoiceOrb.State, time: Double, level: Double) {
        let length = min(size.width, size.height)
        guard length > 1 else { return }
        let energy = min(1, max(0, level))
        let t = time * 0.59
        let scale = length * (0.354 + 0.022 * energy + 0.007 * sin(t * 2))
        let (north, middle, south) = lights(state)
        let dim = state == .muted ? 0.54 : 1.0
        cg.translateBy(x: size.width / 2, y: size.height / 2)
        cg.scaleBy(x: scale, y: scale)
        cg.blendMode = .plusLighter
        func glow(_ x: Double, _ y: Double, _ radius: Double, _ light: Light, _ intensity: Double) {
            let gradient = Gradient(stops: [
                .init(color: light.color(intensity * dim), location: 0),
                .init(color: light.color(intensity * dim * 0.36), location: 0.48),
                .init(color: light.color(0), location: 1)])
            let bounds = CGRect(x: x - radius, y: y - radius, width: radius * 2, height: radius * 2)
            cg.fill(Path(ellipseIn: bounds), with: .radialGradient(gradient, center: CGPoint(x: x, y: y), startRadius: 0, endRadius: radius))
        }

        glow(0, 0, 1.39, middle, 0.25)
        glow(-0.29, -0.35, 0.99, north, 0.22 + energy * 0.09)
        glow(0.29, 0.35, 0.99, south, 0.43)
        glow(0.03, 0.07, 0.78, middle, 0.28)
        let slope = -0.46 + 0.22 * sin(t * 0.8)
        let roll = -0.40 + 0.24 * cos(t * 0.61)
        let cr = cos(roll), sr = sin(roll), cs = cos(slope), ss = sin(slope)
        let strength = 0.12 + energy * 0.145

        // A slow twist carries the sound wave around both sides of the sphere.
        // The cube is only ~75 pt wide. Dense additive lines would wash it out.
        let compact = length < 140
        let lastRow = compact ? 18 : 48
        for row in 0...lastRow {
            let f = Double(row) / Double(lastRow)
            let latitude = (f - 0.5) * 3.05
            let y = sin(latitude), r = cos(latitude)
            let tint = f < 0.5 ? north.toward(middle, f * 2) : middle.toward(south, f * 2 - 1)
            let bright = pow(0.5 + 0.5 * sin(latitude * 5 + 2.6 * sin(t)), 5)
            let near = CGMutablePath(), far = CGMutablePath()
            var last: CGPoint?
            var wasFront = false
            for (column, sample) in circle.enumerated() {
                if compact && column % 3 != 0 { continue }
                let (angle, c, s) = sample
                let wave = sin(3 * angle + y * 3.8 - t * 2.2)
                let warp = cos(2 * angle - y * 4.6 + t * 1.8)
                let swell = r * (1 + 0.066 * wave * r + strength * 0.47 * warp)
                let x = c * swell
                let z = s * swell
                let h = y * 0.94 + r * (wave * strength + warp * 0.13 + sin(angle + t * 1.2) * 0.17)
                let height = cs * h - ss * z
                let depth = ss * h + cs * z
                let front = depth > 0
                let perspective = 0.955 / (1 - depth * 0.12)
                let p = CGPoint(x: (cr * x - sr * height) * perspective, y: (sr * x + cr * height) * perspective)
                let path = front ? near : far
                if let last {
                    if wasFront != front { path.move(to: last) }
                    path.addLine(to: p)
                } else { path.move(to: p) }
                wasFront = front
                last = p

                if front && (column + row * 17) % 7 == 0 {
                    let pulse = 0.5 + 0.5 * sin(Double(column * 19 + row * 13) + t * 3.1)
                    let half = (0.27 + 0.55 * pulse) / scale
                    let dot = tint.toward(Light(1, 1, 1), 0.52).color(dim * (0.34 + 0.56 * pulse))
                    cg.fill(Path(ellipseIn: CGRect(x: p.x - half, y: p.y - half, width: half * 2, height: half * 2)), with: .color(dot))
                }
            }
            cg.stroke(Path(far), with: .color(tint.color(dim * 0.19)), lineWidth: 0.56 / scale)
            cg.stroke(Path(near), with: .color(tint.color(dim * (0.42 + 0.45 * bright))), lineWidth: (0.62 + 0.39 * bright) / scale)
            if row % 2 == 0 {
                cg.stroke(Path(near), with: .color(tint.color(dim * (0.042 + 0.09 * bright))), lineWidth: 4.5 / scale)
            }
        }

        // Stable seeds keep the specks moving continuously instead of flickering.
        for star in dust.prefix(compact ? 44 : dust.count) {
            let angle = star.angle + t * (0.12 + 0.13 * star.brightness)
            let radius = star.radius + 0.09 * sin(3 * angle + t) + energy * 0.07
            let x = cos(angle) * radius, y = sin(angle) * radius
            let alpha = max(0, 1.55 - radius) * (0.14 + 0.78 * star.brightness)
            let half = (0.3 + star.brightness * 0.68) / scale
            let dot = (y < 0 ? north : south).color(alpha * dim)
            cg.fill(Path(ellipseIn: CGRect(x: x - half, y: y - half, width: half * 2, height: half * 2)), with: .color(dot))
        }
    }
}
