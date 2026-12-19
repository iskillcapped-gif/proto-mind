import AppKit
import SwiftUI

extension NativeChecks {
    @MainActor static func workspaceColorChecks(root: URL) async throws {
        let config = LaunchConfiguration(projectRoot: root, python: root, stateDirectory: root.appendingPathComponent("colors"))
        let suite = "pm-colors-" + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        let theme = InterfaceColors.shared
        let language = L10n.language
        theme.load(config, defaults: defaults)
        defer {
            theme.choose(nil)
            defaults.removePersistentDomain(forName: suite)
            L10n.language = language
        }
        let key = NativeUIPreference.key("workspaceHue", stateDirectory: config.stateDirectory)
        try check(WorkspacePalette.current.degrees == nil && defaults.object(forKey: key) == nil,
                  "Color is opt-in and a read leaves the profile untouched")
        let readable = (0..<360).allSatisfy { hue in
            let palette = WorkspacePalette(hue)
            return WorkspacePalette.luminance(palette.light) <= 0.1151 && WorkspacePalette.luminance(palette.dark) >= 0.5149
        }
        try check(readable && WorkspacePalette(-5).degrees == nil && WorkspacePalette(360).degrees == nil,
                  "All 360 hues use separate legible light and dark ink with invalid data falling back to Original")
        try check(PulseArtwork.original?.isValid == true && PulseArtwork.image(262) !== PulseArtwork.original,
                  "Pulse loads its own artwork at sidebar and welcome sizes")
        let app = AppModel(configuration: config, uiDefaults: defaults)
        defer { app.shutdown() }
        app.openHomeChat()
        let selected = app.selectedID
        app.setComposer("Keep my draft")
        theme.choose(262)
        let restored = InterfaceColors()
        restored.load(config, defaults: defaults)
        try check(WorkspacePalette.current.degrees == 262 && restored.palette.degrees == 262 &&
                  app.selectedID == selected && app.composer == "Keep my draft",
                  "Applying Iris persists across restarts and does not replace the open editor")
        let other = LaunchConfiguration(projectRoot: root, python: root, stateDirectory: root.appendingPathComponent("other"))
        restored.load(other, defaults: defaults)
        try check(restored.palette.degrees == nil, "Another Mac profile starts with the original palette")
        let guest = try config.temporaryGuest()
        defer { if let dir = guest.guestRoot { try? FileManager.default.removeItem(at: dir) } }
        restored.load(guest, defaults: defaults)
        restored.choose(75)
        try check(defaults.object(forKey: NativeUIPreference.key("workspaceHue", stateDirectory: guest.stateDirectory)) == nil,
                  "A guest can preview colors without persistent preferences")
        if let directory = LaunchConfiguration.argument("--color-gallery"), let home = app.homeChat {
            let folder = URL(fileURLWithPath: directory, isDirectory: true)
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            app.settingsSection = .appearance
            for (hue, dark, name) in [(262, true, "iris"), (40, false, "amber"), (9, true, "coral"), (-1, true, "original")] {
                L10n.language = dark ? .russian : .english
                theme.choose(hue)
                func file(_ label: String) -> URL { folder.appendingPathComponent("mac-\(label)-\(name).png") }
                let card = VStack(spacing: 10) {
                    HStack {
                        CubeEmblem().frame(width: 40, height: 46)
                        HomeSidebarButton(app: app).frame(width: 196)
                        Spacer()
                        HomeChatBar(app: app, chat: home).frame(width: 282)
                    }.padding(12).background(NativeTheme.sidebar, in: RoundedRectangle(cornerRadius: 16))
                    Spacer()
                    HomeWelcome(app: app, chat: home)
                    Spacer()
                }.padding(20).frame(width: 670, height: 450).background(NativeTheme.canvas)
                try await galleryRender(card, size: NSSize(width: 670, height: 450), dark: dark, to: file("pulse"))
                try await galleryRender(NativeSettingsView(model: app), size: NSSize(width: dark ? 810 : 645, height: 670),
                                        dark: dark, to: file("appearance"))
            }
        }
        theme.choose(141)
        theme.choose(nil)
        try check(WorkspacePalette.current.degrees == nil && defaults.object(forKey: key) == nil,
                  "Reset removes the preference and restores the original cube")
    }
}
