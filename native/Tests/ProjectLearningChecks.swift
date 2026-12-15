import AppKit
import Foundation
import SwiftUI

extension NativeChecks {
    /// Uses the disposable stdio subscription fixture. Neither cloud credentials
    /// nor the user's projects or preferences are used.
    @MainActor static func projectLearningIntegration(_ app: AppModel, config: LaunchConfiguration,
                                                      defaults: UserDefaults) async throws {
        try check(app.learningMode == .review, "New profiles review proposed learning by default")
        await app.bindWorkspace(config.projectRoot.path)
        guard let chat = app.selected else { throw NativeError.message("No learning test chat") }
        let scope = LearningScope(id: chat.id, path: chat.workspacePath)
        let question = "Я предпочитаю короткие ответы. В этом проекте используем кобальтовую палитру."
        await app.submit(question)
        guard let message = app.messages.last, message.learningOffer == true, message.isError == false,
              let runID = message.turnReference?["run_id"].text else {
            throw NativeError.message("No review offer in a completed Native turn · \(app.messages.last?.text ?? "-")")
        }
        let initial = try fileBytes(config.stateDirectory)
        var params = scope.params
        params["run_id"] = .string(runID)
        let preview = try await app.serviceClient.request("learning_preview", params)
        let list = try await app.serviceClient.request("learning_list", scope.params)
        try check(list["vectors"].flag && list["count"].integer == 0 && preview["entries"].items.count == 2
                  && preview["read_only"].flag && (try fileBytes(config.stateDirectory)) == initial,
                  "Review and offline search do not create memories, change the chat, or contact a model")
        let hosting = NSHostingController(rootView: LearningOfferView(app: app, scope: scope, messageID: message.id, runID: runID))
        let size = hosting.sizeThatFits(in: CGSize(width: 480, height: 300))
        try check(size.height > 0 && size.width <= 480, "Review control fits a companion window")
        params["confirmed"] = .bool(true)
        params["preview"] = preview["preview"]
        params["selected"] = .array([preview["entries"].items[0]["id"]])
        let receipt = try await app.serviceClient.request("learning_save", params)
        app.setLearningOffer(false, chat: chat.id, message: message.id)
        try check(receipt["count"].integer == 1 && app.messages.last?.learningOffer == nil,
                  "Only the checked preference is recorded. The card is dismissed by the chat owner")
        app.learningMode = .automatic
        let key = NativeUIPreference.key("projectLearning", stateDirectory: config.stateDirectory)
        try check(defaults.string(forKey: key) == "automatic" && !app.fullAccessEnabled,
                  "Learning mode is scoped to these preferences and does not elevate computer access")
        await app.submit("Брат, вывод на будущее: при двойном добавлении билетов проверяй повторную подписку на событие клика.")
        let received = try await app.serviceClient.request("learning_list", scope.params)
        try check(app.messages.last?.learningOffer == nil && app.messages.last?.isError == false
                  && received["count"].integer == 2,
                  "Automatic mode learns from the normal answer without a second card")
        if let location = LaunchConfiguration.argument("--learning-gallery") {
            let output = URL(fileURLWithPath: location, isDirectory: true)
            try FileManager.default.createDirectory(at: output, withIntermediateDirectories: true)
            app.settingsSection = .learning
            for (width, dark) in [(820, true), (600, false)] {
                try await galleryRender(NativeSettingsView(model: app), size: NSSize(width: width, height: 740), dark: dark,
                                        to: output.appendingPathComponent("learning-\(width).png"), prepare: { _ in
                    try await Task.sleep(for: .milliseconds(450))
                })
            }
        }
        app.newConversation()
        app.setProvider("codex")
        await app.bindWorkspace(config.projectRoot.path)
        app.setComposer("Одно нажатие удваивает количество мест в заказе")
        app.flushDraft()
        await app.refreshContextPreview()
        guard let found = app.contextPreview?.manifest["knowledge_context"]["project_recall"],
              let entry = received["items"].items.first(where: { $0["origin"].text == "automatic" }),
              let style = received["items"].items.first(where: { $0["origin"].text == "review" }) else {
            throw NativeError.message("Missing learned experience in a new chat")
        }
        let expected: JSONValue = .array([entry["id"], style["id"]])
        try check(found["algorithm"] == .string(LearningMode.algorithm) && found["selected_ids"] == expected
                  && style["kind"].text == "preference" && entry["kind"].text == "lesson",
                  "New chat ranks the paraphrased ticket lesson ahead of the saved answer style")
        await app.submit()
        try check(app.messages.last?.isError == false
                  && app.messages.last?.knowledgeContext?["project_recall"]["selected_ids"] == expected,
                  "The Native answer and work receipt remain readable after using an automatic memory")
        let next = try await app.serviceClient.request("learning_list", scope.params)
        var rating = scope.params
        rating["snapshot"] = next["snapshot"]
        rating["id"] = entry["id"]
        rating["record_hash"] = entry["record_hash"]
        rating["action"] = .string("stale")
        let feedback = try await app.serviceClient.request("learning_feedback", rating)
        app.setComposer("One click adds two tickets")
        app.flushDraft()
        await app.refreshContextPreview()
        try check(feedback["saved"].flag && app.contextPreview?.manifest["knowledge_context"]["project_recall"]["selected_ids"] == .array([style["id"]]),
                  "Retiring a lesson removes only that entry while preserving answer style")
    }
}
