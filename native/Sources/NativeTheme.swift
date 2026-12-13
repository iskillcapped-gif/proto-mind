import AppKit
import SwiftUI

enum NativeTheme {
    private static func color(_ light: (CGFloat, CGFloat, CGFloat), _ dark: (CGFloat, CGFloat, CGFloat)) -> Color {
        Color(nsColor: NSColor(name: nil) { appearance in
            let isDark = appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
            let rgb = isDark ? dark : light
            return NSColor(srgbRed: rgb.0, green: rgb.1, blue: rgb.2, alpha: 1)
        })
    }
    static let canvas = color((1, 1, 1), (0.092, 0.098, 0.104))
    static let sidebar = color((0.948, 0.956, 0.959), (0.145, 0.155, 0.165))
    static let composer = color((0.958, 0.964, 0.968), (0.156, 0.166, 0.178))
    static let bubble = color((0.935, 0.948, 0.95), (0.18, 0.19, 0.205))
    static let selection = color((0.855, 0.896, 0.897), (0.213, 0.257, 0.265))
    static let accent = color((0.16, 0.16, 0.16), (0.95, 0.95, 0.95))
    static let persistentEffort = color((0.385, 0.20, 0.72), (0.77, 0.68, 1.0))
    static let hairline = Color.primary.opacity(0.07)
    static let columnWidth: CGFloat = 752
    static let conversationInset: CGFloat = 50
    static let interfaceSize: CGFloat = 14
    static let codeSize: CGFloat = 12
    static let interfaceFont = Font.system(size: interfaceSize)
    static let messageSize: CGFloat = 15
    static let messageFont = Font.system(size: messageSize)
    static let responseSize: CGFloat = 14.5
    static let responseFont = Font.system(size: responseSize, weight: .regular)
    static let responseLineSpacing: CGFloat = 5
    static let responseText = Color(nsColor: NSColor(name: nil) { appearance in
        appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
            ? NSColor(white: 0.86, alpha: 1) : NSColor(white: 0.15, alpha: 1)
    })
    static let codeFont = Font.system(size: codeSize, design: .monospaced)
    /// Links in replies: the system link blue, lighter in dark mode.
    static let link = Color(nsColor: .linkColor)
}

struct SidebarMaterial: View {
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency

    var body: some View {
        Group {
            if reduceTransparency { NativeTheme.sidebar }
            else { SidebarVisualEffect().overlay(NativeTheme.sidebar.opacity(0.82)) }
        }.allowsHitTesting(false).accessibilityHidden(true)
    }
}

struct SidebarVisualEffect: NSViewRepresentable {
    func makeNSView(context: Context) -> NSVisualEffectView {
        let view = NSVisualEffectView()
        view.material = .sidebar
        view.blendingMode = .behindWindow
        view.state = .followsWindowActiveState
        return view
    }

    func updateNSView(_ view: NSVisualEffectView, context: Context) {}
}
