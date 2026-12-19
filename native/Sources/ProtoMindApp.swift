import AppKit
import SwiftUI

@MainActor
final class NativeAppDelegate: NSObject, NSApplicationDelegate {
    weak var model: AppModel?
    var guestDirectory: URL?
    private var completingExit = false

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        guestDirectory != nil
    }

    func applicationWillTerminate(_ notification: Notification) {
        // A hidden launch can finish before SwiftUI creates its first window or starts the model.
        // In that case only the freshly allocated empty directory exists. Never recurse here.
        if let guestDirectory { _ = rmdir(guestDirectory.path) }
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if completingExit { return .terminateLater }
        guard let model else { return .terminateNow }
        guard model.canTerminateWorkspace() else { model.localRestart = nil; return .terminateCancel }
        guard model.localRestart != nil || model.serviceClient.configuration.isGuest else {
            model.shutdown()
            return .terminateNow
        }
        completingExit = true
        Task {
            do { try await model.finishLocalExit() }
            catch {
                let panel = NSAlert()
                panel.messageText = L10n.pick("Не все данные удалось очистить", "Some data could not be cleared")
                panel.informativeText = error.localizedDescription
                panel.runModal()
            }
            do { try await model.reopenAfterMaintenance() }
            catch { NSAlert(error: error).runModal() }
            sender.reply(toApplicationShouldTerminate: true)
        }
        return .terminateLater
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        !(model?.desktop.reopen() ?? false)
    }

    func applicationDidBecomeActive(_ notification: Notification) {
        guard let model, model.loginPending else { return }
        Task { await model.refreshAccount() }
    }
}

@main
struct ProtoMindApp: App {
    @NSApplicationDelegateAdaptor(NativeAppDelegate.self) private var delegate
    @StateObject private var model: AppModel

    init() {
        let configuration = LaunchConfiguration.load()
        L10n.language = InterfaceLanguage.saved(configuration)
        InterfaceColors.shared.load(configuration)
        _model = StateObject(wrappedValue: AppModel(configuration: configuration))
        delegate.guestDirectory = configuration.guestRoot
    }

    var body: some Scene {
        let locale = L10n.locale
        WindowGroup("Proto-Mind") {
            WorkspaceView(model: model)
                .environment(\.locale, locale)
                .task {
                    delegate.model = model
                    await model.start()
                }
        }
        .defaultSize(width: 1320, height: 860)
        .windowStyle(.hiddenTitleBar)
        .windowToolbarStyle(.unifiedCompact)
        .commands {
            CommandGroup(after: .appInfo) {
                Button(L10n.pick("Проверить обновления…", "Check for Updates…")) { model.openAppUpdates() }
            }
            CommandGroup(replacing: .appSettings) {
                Button(L10n.text("Настройки…")) { model.openSettings() }.keyboardShortcut(",")
            }
            CommandGroup(replacing: .newItem) {
                Button(L10n.text("Новый чат")) { model.newConversation() }
                    .keyboardShortcut("n").disabled(!model.canNavigateConversations)
                if model.serviceClient.configuration.isGuest {
                    Button(L10n.pick("Завершить гостевой сеанс", "End guest session")) { NSApp.terminate(nil) }
                } else {
                    Button(L10n.pick("Гостевое окно…", "Guest window…")) {
                        Task { do { try await model.startGuestWindow() } catch { model.report(error) } }
                    }
                }
            }
            CommandGroup(after: .pasteboard) {
                Divider()
                ChatFindCommands(app: model, routing: model.conversationRouting)
            }
            CommandMenu("Proto-Mind") {
                DesktopWindowCommands(desktop: model.desktop)
                Divider()
                Button(L10n.pick("Лимиты подписок…", "Subscription limits…")) { model.openAccountUsage() }
                Button(L10n.text("Полная копия данных…")) { model.showPrivateBackup = true }
                    .disabled(model.globalBusy || model.client.turnOutstanding)
                Button(L10n.text("Копии диалогов…")) { model.openHistoryBackups() }
                    .disabled(model.globalBusy || model.client.turnOutstanding)
                Button(L10n.text("Каталог команд")) { model.section = .commands }
                    .keyboardShortcut("k")
                Button(L10n.text("Файлы проекта")) { model.showProjectFiles() }
                    .keyboardShortcut("o", modifiers: [.command, .shift])
                Button(L10n.text("Новая страница в панели")) { model.workspacePanel.openBrowser() }
                    .keyboardShortcut("t", modifiers: [.command, .option])
                Button(L10n.text("Инспектор ответа")) { model.showInspector.toggle() }
                    .keyboardShortcut("i", modifiers: [.command, .option])
                Button(L10n.text("Обновить обзор")) { Task { await model.refresh() } }
                    .disabled(model.busy)
            }
        }
    }
}

private struct DesktopWindowCommands: View {
    @ObservedObject var desktop: DesktopPresentation
    var body: some View {
        Button(L10n.text("Переключить парящий режим")) { desktop.toggleMode() }
            .keyboardShortcut("j", modifiers: [.command, .option])
        Button(L10n.pick("Показать или скрыть окно 1", "Show or hide window 1")) { desktop.companions.toggle(.first) }
            .keyboardShortcut("1", modifiers: [.command, .option])
        Button(L10n.pick("Показать или скрыть окно 2", "Show or hide window 2")) { desktop.companions.toggle(.second) }
            .keyboardShortcut("2", modifiers: [.command, .option])
        Button(L10n.pick("Развернуть или свернуть окно 1", "Expand or shrink window 1")) { desktop.companions.toggleExpansionFromKeyboard(.first) }
            .keyboardShortcut("1", modifiers: .command)
        Button(L10n.pick("Развернуть или свернуть окно 2", "Expand or shrink window 2")) { desktop.companions.toggleExpansionFromKeyboard(.second) }
            .keyboardShortcut("2", modifiers: .command)
    }
}
