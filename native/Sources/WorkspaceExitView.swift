import AppKit
import SwiftUI

enum WorkspaceExitPrompt: String, Identifiable {
    case busy, unsaved
    var id: String { rawValue }
}

extension AppModel {
    func canTerminateWorkspace() -> Bool {
        // Do not interrupt a shared persistence operation, including after an earlier failed exit.
        guard !globalBusy, !showMe.busy, !downloads.busy, !studio.busy, !automations.busy else { exitPrompt = .busy; discardUnsavedOnExit = false; return false }
        if discardUnsavedOnExit { discardUnsavedOnExit = false; return true }
        guard saveBeforeExit() else { exitPrompt = .unsaved; return false }
        return true
    }
}

struct WorkspaceExitView: View {
    @ObservedObject var app: AppModel
    let prompt: WorkspaceExitPrompt

    var body: some View {
        VStack(alignment: .leading, spacing: 22) {
            PanelHeading(title: prompt == .busy ? L10n.text("Запрос ещё выполняется") : L10n.text("Есть несохранённые сообщения или черновики"), symbol: prompt == .busy ? "hourglass" : "exclamationmark.triangle", color: .orange)
            Text(prompt == .busy
                 ? L10n.pick("Завершите загрузки или отмените их. Дождитесь завершения операции или остановите текущую задачу. При записи экрана откройте Show Me и завершите запись.", "Finish or cancel downloads. Wait for the operation to finish or stop the current task. If you are recording your screen, open Show Me and end the recording.")
                 : L10n.text("Сохранение истории не удалось. Вернитесь в приложение, чтобы сохранить или скопировать нужный текст. При выходе несохранённые изменения будут потеряны."))
                .foregroundStyle(.secondary)
            PanelWrap(spacing: 10, trailing: true) {
                Button(L10n.text("Вернуться в Proto-Mind")) { app.exitPrompt = nil }.keyboardShortcut(.cancelAction)
                if prompt == .unsaved {
                    Button(L10n.text("Выйти без сохранения"), role: .destructive) {
                        app.exitPrompt = nil
                        app.discardUnsavedOnExit = true
                        NSApp.terminate(nil)
                    }
                }
            }.buttonStyle(PanelActionStyle())
        }.padding(26).workspacePageSize(width: 580)
    }
}
