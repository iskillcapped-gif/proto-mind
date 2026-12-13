import AppKit
import Combine
import SwiftUI

/// Unlike a manual layout this preference contains geometry only. It must
/// never navigate a chat, reopen a URL, reread a document or launch a shell.
@MainActor
final class ProjectWindowMemory: ObservableObject {
    struct Record: Codable, Equatable {
        var classic: NSRect?
        var floating: NSRect?
        let placements: [DesktopCompanionWindows.Placement]
        let split, width, height: CGFloat
        let lowerEnabled, lowerActive, upperVisible, lowerVisible: Bool
        let upperExpanded, lowerExpanded: Bool
    }

    private let defaults: UserDefaults
    private let prefix: String
    private var current: String?
    private var observations: [AnyCancellable] = []
    private var queued: Task<Void, Never>?
    private var applying = false
    private var stopped = false
    @Published private(set) var enabled: Bool

    init(directory: URL, defaults: UserDefaults) {
        self.defaults = defaults
        prefix = NativeUIPreference.key("projectWindows.v1", stateDirectory: directory)
        enabled = defaults.object(forKey: prefix + ".enabled") as? Bool ?? true
    }

    private func key(_ root: String) -> String { prefix + "." + ChatHistoryFormat.hash(Data(root.utf8)) }

    func record(_ root: String) -> Record? {
        guard let data = defaults.data(forKey: key(root)), data.count <= 8192,
              let value = try? JSONDecoder().decode(Record.self, from: data),
              value.placements.count == DesktopCompanionID.allCases.count else { return nil }
        return value
    }

    func start(_ app: AppModel) {
        current = app.selected?.workspacePath
        observations = [app.workspacePanels.objectWillChange, app.desktop.companions.objectWillChange].map {
            $0.sink { [weak self, weak app] _ in
                guard let app else { return }
                self?.changed(app)
            }
        }
    }

    func setEnabled(_ value: Bool, app: AppModel) {
        guard value != enabled else { return }
        if !value { save(app) }
        enabled = value
        defaults.set(value, forKey: prefix + ".enabled")
        if value { restore(app) }
    }

    func changed(_ app: AppModel) {
        guard enabled, current != nil, !applying, !stopped else { return }
        queued?.cancel()
        queued = Task { [weak self, weak app] in
            do { try await Task.sleep(for: .milliseconds(550)) } catch { return }
            guard let app else { return }
            self?.save(app)
        }
    }

    func save(_ app: AppModel) {
        queued?.cancel()
        queued = nil
        guard enabled, !applying, !stopped, let root = current, !root.isEmpty,
              !app.privateBackupRestartRequired, !app.historyPersistence.blocksSubmission else { return }
        let desktop = app.desktop, panels = app.workspacePanels
        let previous = record(root)
        var value = Record(classic: previous?.classic, floating: previous?.floating,
                           placements: desktop.companions.placements, split: desktop.companions.topFraction,
                           width: panels.horizontalFraction, height: panels.verticalFraction,
                           lowerEnabled: panels.lowerEnabled, lowerActive: panels.active == .lower,
                           upperVisible: panels.upper.visible, lowerVisible: panels.lower.visible,
                           upperExpanded: panels.upper.expanded, lowerExpanded: panels.lower.expanded)
        if let window = desktop.window, !window.styleMask.contains(.fullScreen), !window.isMiniaturized {
            // Capture the uncompressed parent rather than progressively shrinking
            // its width every time a docked panel is restored.
            let frame = desktop.companions.preferredWorkspaceFrame ?? window.frame
            if desktop.enabled { value.floating = frame } else { value.classic = frame }
        }
        if value != previous, let data = try? JSONEncoder().encode(value) { defaults.set(data, forKey: key(root)) }
    }

    func projectChanged(_ app: AppModel) {
        let root = app.selected?.workspacePath
        guard root != current, !stopped else { return }
        save(app)
        current = root
        if !app.projectLayouts.restoring { restore(app) }
    }

    func frame(floating: Bool) -> NSRect? {
        guard enabled, let current, let record = record(current) else { return nil }
        return Self.visibleFrame(floating ? record.floating : record.classic)
    }

    static func visibleFrame(_ raw: NSRect?) -> NSRect? {
        guard let raw, [raw.origin.x, raw.origin.y, raw.width, raw.height].allSatisfy({ $0.isFinite && abs($0) < 1_000_000 }),
              raw.size.width >= 1, raw.size.height >= 1 else { return nil }
        let screen = DesktopGeometry.screen(for: raw, screens: NSScreen.screens.map(\.visibleFrame))
        return DesktopGeometry.fit(raw, within: screen)
    }

    func restore(_ app: AppModel) {
        guard !stopped, !applying, enabled, let current, let value = record(current),
              !app.privateBackupRestartRequired, !app.presentations.locked else { return }
        applying = true
        defer { applying = false }
        let panels = app.workspacePanels
        panels.setLowerEnabled(value.lowerEnabled)
        panels.active = value.lowerEnabled && value.lowerActive ? .lower : .upper
        panels.horizontalFraction = min(0.9, max(0.1, value.width))
        panels.verticalFraction = min(0.9, max(0.1, value.height))
        panels.upper.visible = value.upperVisible
        panels.lower.visible = value.lowerVisible && value.lowerEnabled
        panels.upper.expanded = value.upperVisible && value.upperExpanded
        panels.lower.expanded = panels.lower.visible && value.lowerExpanded && !panels.upper.expanded
        let desktop = app.desktop
        desktop.applyProjectWindows(frame: frame(floating: desktop.enabled),
                                    placements: value.placements, fraction: value.split)
    }

    func stop(_ app: AppModel) {
        save(app)
        observations.removeAll()
        stopped = true
    }
}

struct ProjectWindowSettings: View {
    let app: AppModel
    @ObservedObject var memory: ProjectWindowMemory
    var body: some View {
        Section {
            Toggle(L10n.pick("Запоминать окна каждого проекта", "Remember windows per project"),
                   isOn: Binding(get: { memory.enabled }, set: { memory.setEnabled($0, app: app) }))
        } footer: {
            SettingsFooter(L10n.pick("При смене проекта PM возвращает размеры, положение и видимость окон. Открытые вкладки и задачи остаются на месте. Полную раскладку с вкладками можно сохранить в меню проекта.",
                                     "Switching projects restores window sizes, positions and visibility. Tabs and tasks stay open. Save a layout from the project menu to include tabs."))
        }
    }
}
