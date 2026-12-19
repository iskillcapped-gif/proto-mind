import AppKit
import CoreImage
import Observation
import SwiftUI

/// One profile per app process, shared by the independent hosting views. A color
/// change invalidates their paint, without replacing the editor, chats or tabs.
@Observable
final class InterfaceColors {
    static let shared = InterfaceColors()
    private(set) var palette = WorkspacePalette(nil)
    @ObservationIgnored private var key: String?
    @ObservationIgnored private var store: UserDefaults?

    func load(_ configuration: LaunchConfiguration, defaults: UserDefaults = .standard) {
        let name = NativeUIPreference.key("workspaceHue", stateDirectory: configuration.stateDirectory)
        key = name
        store = configuration.isGuest ? nil : defaults
        palette = WorkspacePalette(store?.string(forKey: name).flatMap(Int.init))
    }

    func choose(_ degrees: Int?) {
        let next = WorkspacePalette(degrees)
        guard next.degrees != palette.degrees else { return }
        palette = next
        if let key {
            if let value = next.degrees { store?.set(String(value), forKey: key) }
            else { store?.removeObject(forKey: key) }
        }
    }
}

struct WorkspacePalette {
    static var current: Self { InterfaceColors.shared.palette }
    static let originalHue = 174
    static let choices = [-1, 210, 262, 322, 9, 40, 85, 141]
    let degrees: Int?
    let swatch: Color
    let light, dark: NSColor
    let tint: Color
    let accent: Color
    let canvas, sidebar, composer, bubble, selection: Color

    var title: String {
        switch degrees {
        case nil: return L10n.pick("Фирменный", "Original")
        case 210: return L10n.pick("Лазурь", "Azure")
        case 262: return L10n.pick("Ирис", "Iris")
        case 322: return L10n.pick("Пион", "Peony")
        case 9: return L10n.pick("Коралл", "Coral")
        case 40: return L10n.pick("Янтарь", "Amber")
        case 85: return L10n.pick("Лайм", "Lime")
        case 141: return L10n.pick("Мята", "Mint")
        case let .some(value): return L10n.pick("Оттенок", "Hue") + " \(value)°"
        }
    }

    static func rgb(_ hue: Int, floor: CGFloat = 0, peak: CGFloat = 1) -> NSColor {
        let h = CGFloat((hue + 360) % 360) / 60
        func channel(_ shift: CGFloat) -> CGFloat {
            floor + (peak - floor) * min(1, max(0, abs((h + shift).truncatingRemainder(dividingBy: 6) - 3) - 1))
        }
        return NSColor(srgbRed: channel(0), green: channel(4), blue: channel(2), alpha: 1)
    }

    static func luminance(_ color: NSColor) -> CGFloat {
        func linear(_ x: CGFloat) -> CGFloat { x <= 0.04045 ? x/12.92 : pow((x+0.055)/1.055, 2.4) }
        return linear(color.redComponent)*0.2126 + linear(color.greenComponent)*0.7152 + linear(color.blueComponent)*0.0722
    }

    init(_ requested: Int?) {
        let value = requested.flatMap { (0..<360).contains($0) ? $0 : nil }
        degrees = value
        let hue = value ?? Self.originalHue
        let base = Self.rgb(hue, floor: 0.27, peak: 0.96)
        swatch = Color(nsColor: base)
        func adaptive(_ a: NSColor, _ b: NSColor) -> Color {
            Color(nsColor: NSColor(name: nil) { appearance in
                appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? b : a
            })
        }
        // The controls need separate ink for light and dark backgrounds.
        // In particular, raw yellow on white and blue on charcoal are illegible.
        if value != nil {
            var high: CGFloat = 0.78
            while Self.luminance(Self.rgb(hue, floor: 0.055, peak: high)) > 0.115 { high -= 0.015 }
            var low: CGFloat = 0.36
            while Self.luminance(Self.rgb(hue, floor: low, peak: 0.99)) < 0.515 { low += 0.015 }
            light = Self.rgb(hue, floor: 0.055, peak: high)
            dark = Self.rgb(hue, floor: low, peak: 0.99)
            tint = adaptive(light, dark)
            accent = tint
        } else {
            light = NSColor(srgbRed: 0.025, green: 0.405, blue: 0.38, alpha: 1)
            dark = NSColor(srgbRed: 0.45, green: 0.86, blue: 0.80, alpha: 1)
            tint = adaptive(light, dark)
            accent = adaptive(NSColor(white: 0.16, alpha: 1), NSColor(white: 0.95, alpha: 1))
        }
        typealias RGB = (CGFloat, CGFloat, CGFloat)
        func surface(_ day: RGB, _ night: RGB, _ strength: CGFloat) -> Color {
            func blend(_ rgb: RGB, _ amount: CGFloat) -> NSColor {
                let f = value == nil ? 0 : amount
                return NSColor(srgbRed: rgb.0*(1-f) + base.redComponent*f, green: rgb.1*(1-f) + base.greenComponent*f,
                               blue: rgb.2*(1-f) + base.blueComponent*f, alpha: 1)
            }
            return adaptive(blend(day, strength*0.89), blend(night, strength))
        }
        canvas = surface((1,1,1), (0.092,0.098,0.104), 0.034)
        sidebar = surface((0.948,0.956,0.959), (0.145,0.155,0.165), 0.07)
        composer = surface((0.958,0.964,0.968), (0.156,0.166,0.178), 0.06)
        bubble = surface((0.935,0.948,0.95), (0.18,0.19,0.205), 0.115)
        selection = surface((0.855,0.896,0.897), (0.213,0.257,0.265), 0.19)
    }

    /// Rotate only the glass pigments. Keep the white reflections, lightness
    /// and the secondary (blue) side face separate from the main face.
    func glass(_ hex: Int) -> Color {
        let r = CGFloat((hex >> 16) & 255)/255, g = CGFloat((hex >> 8) & 255)/255, b = CGFloat(hex & 255)/255
        guard let degrees else { return Color(red: r, green: g, blue: b) }
        let width = max(g,b) - r
        let offset = width > 0 ? Int((b-g)/width * 40) : 0
        return Color(nsColor: Self.rgb(degrees + offset, floor: min(r,g,b), peak: max(r,g,b)))
    }
}

/// Render only our own artwork through a color matrix. No filters on the
/// workspace, web pages, files, previews or any captured screen pixels.
@MainActor
enum PulseArtwork {
    static let original: NSImage? = {
        if let url = Bundle.main.url(forResource: "pulse", withExtension: "png") {
            return NSImage(contentsOf: url)
        }
        if let source = LaunchConfiguration.argument("--icon-source") {
            return NSImage(contentsOf: URL(fileURLWithPath: source).deletingLastPathComponent().appendingPathComponent("pulse.png"))
        }
        #if DEBUG
        return NSImage(contentsOfFile: "assets/pulse.png")
        #else
        return nil
        #endif
    }()
    private static let context = CIContext(options: [.cacheIntermediates: false])
    private static let source: CIImage? = {
        guard let cg = original?.cgImage(forProposedRect: nil, context: nil, hints: nil) else { return nil }
        let image = CIImage(cgImage: cg)
        let scale = min(1, 288 / image.extent.width)
        guard let small = context.createCGImage(image.transformed(by: .init(scaleX: scale, y: scale)),
                                                from: CGRect(x: 0, y: 0, width: image.extent.width * scale, height: image.extent.height * scale))
            else { return nil }
        return CIImage(cgImage: small)
    }()
    private static var last: (Int, NSImage)?

    static func image(_ hue: Int?) -> NSImage? {
        guard let hue, let source else { return original }
        if let last, last.0 == hue { return last.1 }
        let key = WorkspacePalette.rgb(hue)
        func vector(_ amount: CGFloat) -> CIVector {
            CIVector(x: 1 - amount, y: amount * 0.52, z: amount * 0.48, w: 0)
        }
        let filtered = source.applyingFilter("CIColorMatrix", parameters: [
            "inputRVector": vector(key.redComponent), "inputGVector": vector(key.greenComponent),
            "inputBVector": vector(key.blueComponent)])
        guard let result = context.createCGImage(filtered, from: source.extent) else { return original }
        let icon = NSImage(cgImage: result, size: .zero)
        last = (hue, icon)
        return icon
    }
}

struct PulseAvatar: View {
    var size: CGFloat = 98
    var body: some View {
        let colors = WorkspacePalette.current
        Group {
            if let artwork = PulseArtwork.image(colors.degrees) {
                Image(nsImage: artwork).resizable().interpolation(.high).scaledToFit()
            } else {
                Image(systemName: "waveform.circle.fill").resizable().scaledToFit().foregroundStyle(colors.tint)
            }
        }
        .frame(width: size, height: size)
        .shadow(color: colors.swatch.opacity(size >= 42 ? 0.25 : 0.16), radius: size * 0.11)
        .accessibilityHidden(true)
    }
}
