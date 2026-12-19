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
    static var canvas: Color { WorkspacePalette.current.canvas }
    static var sidebar: Color { WorkspacePalette.current.sidebar }
    static var composer: Color { WorkspacePalette.current.composer }
    static var bubble: Color { WorkspacePalette.current.bubble }
    static var selection: Color { WorkspacePalette.current.selection }
    static var accent: Color { WorkspacePalette.current.accent }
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
