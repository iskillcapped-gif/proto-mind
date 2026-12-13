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
        struct Asset: Decodable { let name: String }
        let tag_name: String
        let draft: Bool
        let assets: [Asset]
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
        try JSONDecoder().decode([Release].self, from: data).compactMap { release -> Self? in
            guard !release.draft, let candidate = Self(tag: release.tag_name, hasInstaller: true),
                  let name = candidate.download?.lastPathComponent else { return nil }
            return release.assets.contains { $0.name == name } ? candidate : Self(tag: release.tag_name, hasInstaller: false)
        }.max { lhs, rhs in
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
        if refresh || appUpdate.published == .failed { Task { await appUpdate.checkPublished() } }
    }
}

struct AppReleasesView: View {
    @ObservedObject var app: AppModel
    @ObservedObject var monitor: AppUpdateMonitor

    private var installed: AppUpdateMonitor.Build? { monitor.installed ?? monitor.running }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            PanelHeading(title: L10n.pick("Обновления Proto-Mind", "Proto-Mind updates"), symbol: "arrow.down.circle")
            if let installed {
                LabeledContent(L10n.pick("Установлено на Mac", "Installed on this Mac"),
                               value: installed.version + " (" + installed.number + ")")
            }
            switch monitor.published {
            case .idle, .checking:
                HStack { ProgressView().controlSize(.small); Text(L10n.pick("Проверяю релизы на GitHub…", "Checking GitHub releases…")) }
            case .failed:
                Label(L10n.pick("Не удалось получить список релизов с GitHub.", "Could not reach the GitHub releases feed."), systemImage: "wifi.exclamationmark")
            case .checked(nil):
                Text(L10n.pick("Опубликованных версий пока нет.", "No published versions yet."))
            case .checked(let release?):
                LabeledContent(L10n.pick("Последний релиз", "Latest release"), value: release.tag)
                if let installed {
                    switch release.compare(to: installed.version) {
                    case .orderedDescending: Text(L10n.pick("Доступна новая версия.", "A new version is available."))
                    case .orderedSame: Text(L10n.pick("У вас актуальная версия.", "You’re up to date."))
                    default: Text(L10n.pick("На Mac установлена более новая версия.", "Your Mac has a newer version."))
                    }
                }
                HStack {
                    if let url = release.download, installed.map({ release.compare(to: $0.version) == .orderedDescending }) ?? true {
                        Link(L10n.pick("Скачать для Mac", "Download for Mac"), destination: url).buttonStyle(.borderedProminent)
                    }
                    Link(L10n.pick("Открыть релиз на GitHub", "View release on GitHub"), destination: release.page)
                }
            }
            HStack {
                Button(L10n.pick("Проверить ещё раз", "Check again")) { Task { await monitor.checkPublished() } }
                    .disabled(monitor.published == .checking)
                Spacer()
                Button(L10n.text("Готово")) { app.showAppUpdates = false }
            }.buttonStyle(.bordered)
            Text(L10n.pick("Скачайте DMG, завершите задачи и закройте PM. Перетащите новую версию в «Программы» с заменой.",
                           "Download the DMG, finish your tasks and quit PM. Drag the new version into Applications and replace the old one."))
                .font(.caption).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
        }.padding(24).workspacePageSize(width: 460, height: 340)
    }
}

struct PublishedUpdateButton: View {
    let app: AppModel
    @ObservedObject var monitor: AppUpdateMonitor
    var body: some View {
        if let release = monitor.offeredRelease {
            Button { app.openAppUpdates(refresh: false) } label: {
                HStack(spacing: 7) {
                    Image(systemName: "arrow.down.circle.fill")
                    Text(L10n.pick("Обновить", "Update")).fontWeight(.semibold)
                    Spacer(minLength: 2)
                    Text(release.version).monospacedDigit().font(.caption)
                }.font(.system(size: 13)).lineLimit(1)
                    .padding(.horizontal, 10).frame(minHeight: 32)
                    .foregroundStyle(PanelDesign.tint)
                    .background(PanelDesign.tint.opacity(0.12), in: RoundedRectangle(cornerRadius: 9))
                    .contentShape(Rectangle())
            }.buttonStyle(.nativeHover)
                .help(L10n.pick("Посмотреть релиз и скачать установщик", "View the release and download the installer"))
                .padding(.horizontal, 12).padding(.bottom, 5)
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
