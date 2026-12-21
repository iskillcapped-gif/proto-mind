import Foundation

extension NativeChecks {
    @MainActor static func appUpdateDetection(root: URL) async throws {
        let bundle = root.appendingPathComponent("update-fixture/Fixture.app")
        let contents = bundle.appendingPathComponent("Contents")
        try FileManager.default.createDirectory(at: contents.appendingPathComponent("MacOS"), withIntermediateDirectories: true)
        func install(version: String, number: String, binary: String) throws {
            let info: NSDictionary = ["CFBundleShortVersionString": version, "CFBundleVersion": number, "CFBundleExecutable": "Fixture"]
            try info.write(to: contents.appendingPathComponent("Info.plist"))
            // Swap by rename like the staged install, so the executable gets a new inode.
            let staged = contents.appendingPathComponent("MacOS/Fixture.staged")
            try Data(binary.utf8).write(to: staged)
            guard rename(staged.path, contents.appendingPathComponent("MacOS/Fixture").path) == 0 else {
                throw NativeError.message("Fixture swap failed")
            }
        }
        try install(version: "1.0.0", number: "1", binary: "public-user")
        let suite = "pm-updates-" + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let newer = PublishedAppRelease(tag: "v1.0.1-beta", hasInstaller: true)!
        var requests = 0
        let automatic = AppUpdateMonitor(bundle: bundle, stateDirectory: root, defaults: defaults, automaticDefault: true) {
            requests += 1
            return newer
        }
        automatic.start()
        automatic.check()
        for _ in 0..<50 where automatic.offeredRelease == nil { try await Task.sleep(for: .milliseconds(5)) }
        try check(requests == 1 && automatic.offeredRelease == newer && !automatic.available,
                  "Portable builds check once on launch and offer a download without a restart")
        try check(automatic.offer == .download(newer), "The visible update action names the available DMG")
        await automatic.checkPublished { throw URLError(.notConnectedToInternet) }
        try check(automatic.published == .failed && automatic.offer == .download(newer),
                  "An offline refresh does not turn an existing installer into a restart or a dead end")
        let cached = AppUpdateMonitor(bundle: bundle, stateDirectory: root, defaults: defaults, automaticDefault: true) {
            requests += 1
            return nil
        }
        cached.start()
        cached.check()
        await Task.yield()
        try check(cached.offeredRelease == newer && requests == 1, "Six-hour cache survives relaunch without hitting GitHub")
        cached.setAutomatic(false)
        let disabled = AppUpdateMonitor(bundle: bundle, stateDirectory: root, defaults: defaults, automaticDefault: true) {
            requests += 1
            return newer
        }
        disabled.start()
        await Task.yield()
        try check(!disabled.automatic && disabled.offeredRelease == nil && requests == 1, "Opting out clears offers and disables background requests across restarts")
        await disabled.checkPublished()
        try check(disabled.offeredRelease == newer && requests == 2, "An explicit release check works when automatic checks are off")
        for candidate in [PublishedAppRelease(tag: "v1.0.0", hasInstaller: true),
                          PublishedAppRelease(tag: "v0.9.0", hasInstaller: true),
                          PublishedAppRelease(tag: "v2.0.0-beta", hasInstaller: false)] {
            await disabled.checkPublished { candidate }
            try check(disabled.offeredRelease == nil && disabled.offer == nil, "No download button for an older, equal or assetless release")
        }
        try check(PublishedAppRelease(tag: "v9.1.2-beta/foo", hasInstaller: true) == nil &&
                  PublishedAppRelease(tag: "v9.1.2-beta\n", hasInstaller: true) == nil,
                  "Untrusted cache and feed tags cannot alter the release destination")
        try install(version: "1.0", number: "1", binary: "first")
        automatic.check()
        try check(automatic.available && automatic.offeredRelease == nil, "An already replaced bundle takes priority over public offers")
        automatic.stop()
        disabled.stop()
        cached.stop()
        let monitor = AppUpdateMonitor(bundle: bundle)
        monitor.check()
        try check(monitor.running?.version == "1.0" && !monitor.available, "The running build is not reported as an update")
        try install(version: "1.0", number: "1", binary: "rebuilt")
        monitor.check()
        try check(monitor.available && monitor.installed?.number == "1", "A swapped executable of the same version is an installed update")
        try check(monitor.offer == monitor.installed.map(AppUpdateMonitor.Offer.restart),
                  "The same visible update action offers a restart for a replacement on disk")
        try install(version: "1.1", number: "2", binary: "newer")
        monitor.check()
        try check(monitor.installed?.version == "1.1" && monitor.installed?.number == "2", "The update names the installed version")
        let current = AppUpdateMonitor(bundle: bundle)
        current.check()
        try check(!current.available && current.offer == nil, "After a restart the same build is current again")
        try Data("not a property list".utf8).write(to: contents.appendingPathComponent("Info.plist"))
        current.check()
        try check(!current.available, "A bundle caught mid-swap is not reported as an update")
        let outside = AppUpdateMonitor(bundle: root)
        outside.start()
        outside.check()
        try check(outside.running == nil && !outside.available, "A process outside an app bundle never offers a restart")
        let data = Data("""
        [
          {"tag_name":"v0.75.9-beta","draft":false,"assets":[]},
          {"tag_name":"v8.0.0","draft":true,"assets":[]},
          {"tag_name":"mobile-99","draft":false,"assets":[]},
          {"tag_name":"v0.75.11-beta","draft":false,"assets":[{"name":"Proto-Mind-0.75.11-arm64-beta.dmg","state":"uploaded","size":45382}]},
          {"tag_name":"v0.75.12","draft":false,"assets":[{"name":"Proto-Mind-0.75.12-Windows-x64-Setup.exe","state":"uploaded","size":1055}]},
          {"tag_name":"v0.75.13","draft":false,"assets":[{"name":"Proto-Mind-0.75.13-arm64.dmg","state":"starter","size":312}]},
          {"tag_name":"v0.75.14","draft":false,"assets":[{"name":"Proto-Mind-0.75.14-arm64.dmg","state":"uploaded","size":0}]},
          {"tag_name":"other","assets":null}
        ]
        """.utf8)
        let release = try PublishedAppRelease.newest(in: data)
        try check(release?.tag == "v0.75.11-beta" && release?.download?.absoluteString ==
                  "https://github.com/iskillcapped-gif/proto-mind/releases/download/v0.75.11-beta/Proto-Mind-0.75.11-arm64-beta.dmg",
                  "Later Windows, incomplete, empty or malformed releases never obscure a ready Mac installer")
        try check(release?.compare(to: "0.75.9") == .orderedDescending && release?.compare(to: "0.75.11") == .orderedSame
                  && release?.compare(to: "0.75.12") == .orderedAscending, "Release versions compare numerically in both directions")
        let fallback = try PublishedAppRelease.newest(in: Data(#"[{"tag_name":"v1.0.0","draft":false,"assets":[{"name":"SHA256SUMS"}]}]"#.utf8))
        try check(fallback?.download == nil && fallback?.page.absoluteString == "https://github.com/iskillcapped-gif/proto-mind/releases/tag/v1.0.0",
                  "A release with no DMG opens its own release page")
        await outside.checkPublished { throw URLError(.notConnectedToInternet) }
        try check(outside.published == .failed && !outside.available, "An offline check is distinct from being up to date")
        await outside.checkPublished { release }
        try check(outside.published == .checked(release) && !outside.available, "Retry can load a published release without proposing a local restart")
        outside.stop()
    }
}
