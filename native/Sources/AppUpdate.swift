import AppKit
import SwiftUI

/// Notices a newer build installed over the running bundle (built in a staging
/// folder and swapped in while the app runs) and relaunches on request.
/// A separate observable keeps its periodic check out of AppModel's updates.
@MainActor
final class AppUpdateMonitor: ObservableObject {
    struct Build: Equatable {
        let version: String
        let number: String
        let executable: UInt64
        let modified: Date
    }

    /// The build on disk when it differs from the one this process started with.
    @Published private(set) var installed: Build?
    @Published var published = PublishedState.idle
    let running: Build?
    private let bundle: URL
    private var timer: Timer?
    private var backgroundCheck: Task<Void, Never>?
    private let defaults: UserDefaults
    private let key: String?
    private let fetchRelease: () async throws -> PublishedAppRelease?
    @Published private(set) var automatic: Bool
    @Published private(set) var lastRelease: PublishedAppRelease?
    private var nextCheck = Date.distantPast
    private struct Checkpoint: Codable {
        let checked: Date
        let tag: String?
        let installer: Bool
    }

    init(bundle: URL = Bundle.main.bundleURL, stateDirectory: URL? = nil, defaults: UserDefaults = .standard,
         automaticDefault: Bool = false, fetch: @escaping () async throws -> PublishedAppRelease? = PublishedAppRelease.fetch) {
        self.bundle = bundle
        self.defaults = defaults
        fetchRelease = fetch
        running = Self.read(bundle)
        let preference = stateDirectory.map { NativeUIPreference.key("releaseChecks", stateDirectory: $0) }
        key = preference
        automatic = preference.flatMap { defaults.object(forKey: $0) as? Bool } ?? automaticDefault
        if automatic, let preference, let data = defaults.data(forKey: preference + ".last"),
           let saved = try? JSONDecoder().decode(Checkpoint.self, from: data),
           (0..<Self.interval).contains(Date().timeIntervalSince(saved.checked)) {
            lastRelease = saved.tag.flatMap { PublishedAppRelease(tag: $0, hasInstaller: saved.installer) }
            nextCheck = saved.checked.addingTimeInterval(Self.interval)
            published = .checked(lastRelease)
        }
    }

    private static let interval: TimeInterval = 6 * 3600

    // A downloaded installer is not a replacement bundle. Only the latter offers relaunch.
    var offeredRelease: PublishedAppRelease? {
        guard installed == nil, let running, let release = lastRelease, release.download != nil,
              release.compare(to: running.version) == .orderedDescending else { return nil }
        return release
    }

    func setAutomatic(_ enabled: Bool) {
        automatic = enabled
        if let key { defaults.set(enabled, forKey: key) }
        if enabled {
            nextCheck = .distantPast
            check()
        } else {
            backgroundCheck?.cancel()
            if let key { defaults.removeObject(forKey: key + ".last") }
            lastRelease = nil
            if published != .checking { published = .idle }
        }
    }

    func checkPublished(using fetch: (() async throws -> PublishedAppRelease?)? = nil) async {
        guard published != .checking else { return }
        checkInstalled()
        published = .checking
        defer { if published == .checking { published = .idle } }
        do {
            let result = try await (fetch ?? fetchRelease)()
            try Task.checkCancellation()
            lastRelease = result
            let now = Date()
            nextCheck = now.addingTimeInterval(Self.interval)
            if automatic, let key {
                let saved = Checkpoint(checked: now, tag: result?.tag, installer: result?.download != nil)
                defaults.set(try? JSONEncoder().encode(saved), forKey: key + ".last")
            }
            published = .checked(result)
        } catch {
            guard !Task.isCancelled else { return }
            nextCheck = Date().addingTimeInterval(30 * 60)
            published = .failed
        }
    }

    var available: Bool { installed != nil }

    enum Offer: Equatable {
        case restart(Build)
        case download(PublishedAppRelease)

        var version: String {
            switch self {
            case .restart(let build): return build.version
            case .download(let release): return release.version
            }
        }
        var action: String {
            switch self {
            case .restart: return L10n.pick("Перезапустить", "Restart")
            case .download: return L10n.pick("Скачать для Mac", "Download for Mac")
            }
        }
        var icon: String {
            switch self {
            case .restart: return "arrow.clockwise.circle.fill"
            case .download: return "arrow.down.circle.fill"
            }
        }
    }

    var offer: Offer? {
        if let installed { return .restart(installed) }
        return offeredRelease.map(Offer.download)
    }

    func start() {
        guard timer == nil, running != nil else { return }
        check()
        timer = Timer.scheduledTimer(withTimeInterval: 30, repeats: true) { [weak self] _ in
            Task { @MainActor in self?.check() }
        }
    }

    func stop() {
        timer?.invalidate(); timer = nil
        backgroundCheck?.cancel()
    }

    func check() {
        checkInstalled()
        guard automatic, running != nil, installed == nil, backgroundCheck == nil, published != .checking,
              nextCheck <= Date() else { return }
        backgroundCheck = Task { [weak self] in
            defer { self?.backgroundCheck = nil }
            guard !Task.isCancelled, self?.automatic == true else { return }
            await self?.checkPublished()
        }
    }

    private func checkInstalled() {
        // An unreadable bundle mid-swap is not an update; the next check decides.
        guard let running, let current = Self.read(bundle) else { return }
        let next = current == running ? nil : current
        if next != installed { installed = next }
    }

    static func read(_ bundle: URL) -> Build? {
        let contents = bundle.appendingPathComponent("Contents")
        guard let info = NSDictionary(contentsOf: contents.appendingPathComponent("Info.plist")),
              let version = info["CFBundleShortVersionString"] as? String, let number = info["CFBundleVersion"] as? String,
              let name = info["CFBundleExecutable"] as? String, !name.contains("/"),
              let attributes = try? FileManager.default.attributesOfItem(atPath: contents.appendingPathComponent("MacOS/" + name).path),
              let inode = attributes[.systemFileNumber] as? NSNumber, let modified = attributes[.modificationDate] as? Date
        else { return nil }
        return Build(version: version, number: number, executable: inode.uint64Value, modified: modified)
    }

    /// Opens the same bundle path after this process exits. If the quit is
    /// cancelled (unsaved history, a shared operation), nothing is relaunched.
    func relaunch() throws {
        guard let installed, Self.read(bundle) == installed else {
            checkInstalled()
            throw NativeError.message(L10n.pick("Сборка изменилась. Проверьте обновление ещё раз.",
                                               "The build changed. Check for updates again."))
        }
        let helper = Process()
        helper.executableURL = URL(fileURLWithPath: "/bin/sh")
        helper.arguments = ["-c", "i=0; while /bin/kill -0 \"$1\" 2>/dev/null; do i=$((i+1)); [ \"$i\" -gt 300 ] && exit 0; /bin/sleep 0.2; done; exec /usr/bin/open \"$2\"",
                            "proto-mind-relaunch", String(ProcessInfo.processInfo.processIdentifier), bundle.path]
        try helper.run()
        NSApp.terminate(nil)
    }
}

extension AppModel {
    var runningTaskCount: Int { executions.values.filter(\.running).count }

    func restartForUpdate() {
        guard appUpdate.available, !globalBusy, !liveVoice.inCall, !dictation.active, !showMe.busy else { return }
        do { try appUpdate.relaunch() } catch { report(error) }
    }
}

/// When an update is available the full-width action replaces the manual check.
struct AppUpdateButton: View {
    let app: AppModel
    @ObservedObject var monitor: AppUpdateMonitor

    var body: some View {
        if monitor.offer == nil {
            let help = L10n.pick("Проверить обновления…", "Check for Updates…")
            Button { app.openAppUpdates() } label: {
                Image(systemName: "arrow.triangle.2.circlepath").font(.system(size: 12, weight: .semibold))
                    .frame(width: 24, height: 24).foregroundStyle(.secondary).contentShape(Rectangle())
            }
            .buttonStyle(.nativeHover).help(help).accessibilityLabel(help)
        }
    }
}
