import Foundation
import SwiftUI

struct PublishedAppRelease: Equatable {
    static let repository = URL(string: "https://github.com/iskillcapped-gif/proto-mind")!
    static let endpoint = URL(string: "https://api.github.com/repos/iskillcapped-gif/proto-mind/releases?per_page=50")!
    let tag: String
    let version: String
    let download: URL?
    var page: URL { Self.repository.appendingPathComponent("releases/tag/" + tag) }

    private struct Release: Decodable {
        struct Asset: Decodable {
            let name: String
            let state: String?
            let size: Int?
        }
        let tag_name: String
        let draft: Bool
        let assets: [Asset]
    }

    private struct Entry: Decodable {
        let value: Release?
        init(from decoder: Decoder) { value = try? Release(from: decoder) }
    }

    // The cache and GitHub responses supply a tag and an asset flag only.
    // Destinations are always reconstructed under our fixed repository.
    init?(tag: String, hasInstaller: Bool) {
        guard tag.utf8.count <= 64, tag.range(of: #"^v[0-9]+\.[0-9]+\.[0-9]+(-beta)?\z"#, options: .regularExpression) != nil else { return nil }
        self.tag = tag
        version = String(tag.dropFirst().prefix { $0 != "-" })
        let name = "Proto-Mind-" + version + "-arm64" + (tag.hasSuffix("-beta") ? "-beta" : "") + ".dmg"
        download = hasInstaller ? Self.repository.appendingPathComponent("releases/download/" + tag + "/" + name) : nil
    }

    /// Only app version tags participate. GitHub's /latest endpoint skips our public betas.
    static func newest(in data: Data) throws -> Self? {
        let feed = try JSONDecoder().decode([Entry].self, from: data)
        let releases = feed.compactMap(\.value)
        guard feed.isEmpty || !releases.isEmpty else { throw URLError(.cannotParseResponse) }
        return releases.compactMap { release -> Self? in
            guard !release.draft, let candidate = Self(tag: release.tag_name, hasInstaller: true),
                  let name = candidate.download?.lastPathComponent else { return nil }
            let ready = release.assets.contains { $0.name == name && $0.state == "uploaded" && ($0.size ?? 0) > 0 }
            return ready ? candidate : Self(tag: release.tag_name, hasInstaller: false)
        }.max { lhs, rhs in
            // A newer Windows-only tag or an unfinished upload must not mask
            // the latest usable DMG. Keep a release-page fallback if none exist.
            if (lhs.download == nil) != (rhs.download == nil) { return lhs.download == nil }
            let order = lhs.version.compare(rhs.version, options: .numeric)
            if order == .orderedSame { return lhs.tag.hasSuffix("-beta") && !rhs.tag.hasSuffix("-beta") }
            return order == .orderedAscending
        }
    }

    func compare(to installed: String) -> ComparisonResult {
        version.compare(installed, options: .numeric)
    }

    static func fetch() async throws -> Self? {
        let session = URLSession(configuration: .ephemeral)
        defer { session.finishTasksAndInvalidate() }
        var request = URLRequest(url: endpoint, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 15)
        request.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
        request.setValue("Proto-Mind", forHTTPHeaderField: "User-Agent")
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse, http.statusCode == 200, data.count <= 2_000_000 else {
            throw URLError(.badServerResponse)
        }
        return try newest(in: data)
    }
}

extension AppUpdateMonitor {
    enum PublishedState: Equatable {
        case idle, checking, checked(PublishedAppRelease?), failed
    }

}

extension AppModel {
    func openAppUpdates(refresh: Bool = true) {
        let destination = presentations.currentDestination
        guard !destination.locked else { return }
        presentations.prepare("appUpdates", in: destination)
        showAppUpdates = true
        appUpdate.check()
        if !appUpdate.available && (refresh || appUpdate.published == .failed) { Task { await appUpdate.checkPublished() } }
    }
}

struct AppReleasesView: View {
    @ObservedObject var app: AppModel
    @ObservedObject var monitor: AppUpdateMonitor

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            PanelHeading(title: L10n.pick("Обновления Proto-Mind", "Proto-Mind updates"), symbol: "arrow.down.circle")
            if let running = monitor.running {
                LabeledContent(L10n.pick("Запущенная версия", "Running version"),
                               value: running.version + " (" + running.number + ")")
            }
            if let installed = monitor.installed {
                InstalledUpdateView(app: app, build: installed, voice: app.liveVoice, dictation: app.dictation, studio: app.showMe)
            } else {
                releaseDetails
            }
            HStack {
                if !monitor.available {
                    Button(L10n.pick("Проверить ещё раз", "Check again")) { Task { await monitor.checkPublished() } }
                        .disabled(monitor.published == .checking)
                }
                Spacer()
                Button(L10n.text("Готово")) { app.showAppUpdates = false }
            }.buttonStyle(.bordered)
        }.padding(24).workspacePageSize(width: 470, height: 365)
    }

    @ViewBuilder private var releaseDetails: some View {
        switch monitor.published {
        case .idle, .checking:
            HStack { ProgressView().controlSize(.small); Text(L10n.pick("Проверяю релизы на GitHub…", "Checking GitHub releases…")) }
        case .failed:
            Label(L10n.pick("Не удалось обновить список релизов с GitHub.", "Couldn't refresh GitHub releases."), systemImage: "wifi.exclamationmark")
        case .checked(nil):
            Text(L10n.pick("Опубликованных версий пока нет.", "No published versions yet."))
        case .checked(let release?):
            if monitor.offeredRelease == nil {
                LabeledContent(L10n.pick("Последний релиз", "Latest release"), value: release.tag)
                if let running = monitor.running {
                    switch release.compare(to: running.version) {
                    case .orderedDescending:
                        Text(L10n.pick("Установщик ещё не опубликован.", "The installer isn't available yet."))
                    case .orderedSame: Text(L10n.pick("У вас актуальная версия.", "You’re up to date."))
                    default: Text(L10n.pick("На Mac установлена более новая версия.", "Your Mac has a newer version."))
                    }
                }
            }
        }
        // Keep the last confirmed installer reachable after a failed refresh.
        if let release = monitor.offeredRelease, let url = release.download {
            VStack(alignment: .leading, spacing: 10) {
                Text("Proto-Mind " + release.version).font(.headline)
                Text(L10n.pick("Скачайте DMG. Завершите задачи и закройте PM, затем перетащите приложение в «Программы» с заменой.",
                               "Download the DMG. Finish your tasks and quit PM, then drag the app to Applications and replace the old version."))
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                Link(destination: url) {
                    Label(L10n.pick("Скачать для Mac", "Download for Mac"), systemImage: "arrow.down.circle")
                }.buttonStyle(PanelActionStyle(prominent: true))
            }.frame(maxWidth: .infinity, alignment: .leading).panelCard()
        }
        if let release = monitor.lastRelease {
            Link(L10n.pick("Открыть релиз на GitHub", "View release on GitHub"), destination: release.page)
        }
    }
}

private struct InstalledUpdateView: View {
    @ObservedObject var app: AppModel
    let build: AppUpdateMonitor.Build
    @ObservedObject var voice: LiveVoiceModel
    @ObservedObject var dictation: DictationModel
    @ObservedObject var studio: ShowMeStudio

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Label("Proto-Mind \(build.version) (\(build.number))", systemImage: "checkmark.circle.fill")
                .font(.headline).foregroundStyle(PanelDesign.tint)
            Text(L10n.pick("Сборка уже на Mac. Чтобы перейти на неё, перезапустите приложение.",
                           "This build is already on your Mac. Restart the app to use it."))
                .font(.callout).fixedSize(horizontal: false, vertical: true)
            if app.globalBusy || voice.inCall || dictation.active || studio.busy {
                Text(L10n.pick("Перед перезапуском завершите текущие задачи, разговор или запись.",
                               "Finish active tasks, calls or recording before restarting."))
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            } else {
                Button { app.restartForUpdate() } label: {
                    Label(L10n.pick("Перезапустить Proto-Mind", "Restart Proto-Mind"), systemImage: "arrow.clockwise")
                }.buttonStyle(PanelActionStyle(prominent: true))
            }
        }.frame(maxWidth: .infinity, alignment: .leading).panelCard()
    }
}

struct UpdateOfferButton: View {
    let app: AppModel
    @ObservedObject var monitor: AppUpdateMonitor
    var compact = false
    @Environment(\.colorScheme) private var scheme
    @State private var hovering = false

    var body: some View {
        if let offer = monitor.offer {
            let title = L10n.pick("Обновить", "Update")
            let shape = RoundedRectangle(cornerRadius: compact ? 14 : 11, style: .continuous)
            Button { app.openAppUpdates(refresh: false) } label: {
                HStack(spacing: 8) {
                    Image(systemName: offer.icon).font(.system(size: compact ? 14 : 20, weight: .medium))
                    VStack(alignment: .leading, spacing: 2) {
                        Text(title).font(.system(size: compact ? 12 : 14, weight: .semibold))
                        if !compact {
                            Text(offer.action + " · " + offer.version).font(.system(size: 11, weight: .medium))
                                .monospacedDigit().opacity(0.87).minimumScaleFactor(0.82)
                        }
                    }
                    if !compact {
                        Spacer(minLength: 0)
                        Image(systemName: "chevron.right").font(.system(size: 11, weight: .semibold))
                    }
                }.lineLimit(1).padding(.horizontal, compact ? 10 : 12)
                    .frame(minHeight: compact ? 27 : 48)
                    .foregroundStyle(scheme == .dark ? Color(red: 0.02, green: 0.14, blue: 0.16) : Color.white)
                    .background(LinearGradient(colors: scheme == .dark
                        ? [Color(red: 0.51, green: 0.94, blue: 0.84), Color(red: 0.52, green: 0.82, blue: 1)]
                        : [Color(red: 0.02, green: 0.41, blue: 0.39), Color(red: 0.10, green: 0.33, blue: 0.56)],
                        startPoint: .topLeading, endPoint: .bottomTrailing), in: shape)
                    .brightness(hovering ? 0.045 : 0).contentShape(shape)
            }.buttonStyle(.plain)
                .onHover { hovering = $0 }
                .help(offer.action + " · Proto-Mind " + offer.version)
                .accessibilityLabel(title + " Proto-Mind " + offer.version).accessibilityHint(offer.action)
                .padding(.horizontal, compact ? 0 : 12).padding(.bottom, compact ? 0 : 9)
        }
    }
}


struct AutomaticReleaseSettings: View {
    @ObservedObject var monitor: AppUpdateMonitor
    var body: some View {
        Toggle(isOn: Binding(get: { monitor.automatic }, set: monitor.setAutomatic)) {
            Text(L10n.pick("Проверять обновления", "Check for updates automatically"))
            Text(L10n.pick("Раз в 6 часов PM проверяет GitHub. Скачивание и установку запускаете вы.",
                           "PM checks GitHub every 6 hours. You choose when to download and install."))
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }
    }
}
