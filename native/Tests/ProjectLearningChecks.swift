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
        try await decisionHistoryIntegration(app, config: config)
    }

    @MainActor static func decisionHistoryIntegration(_ app: AppModel, config: LaunchConfiguration) async throws {
        let euro = "Мы решили использовать евро для сметы проекта Northstar."
        let usd = "Мы решили использовать доллары для сметы проекта Northstar вместо евро."
        let reason = "Клиент Northstar попросил смету в долларах, потому что бухгалтерия в США."
        for text in [euro, usd, reason] {
            app.newConversation()
            await app.bindWorkspace(config.projectRoot.path)
            await app.submit(text)
            try check(app.messages.last?.turnReference != nil, "A project source keeps its exact turn link")
        }
        app.newConversation()
        await app.bindWorkspace(config.projectRoot.path)
        guard let target = app.selected else { throw NativeError.message("No target for learning check") }
        let scope = LearningScope(id: target.id, path: target.workspacePath)
        app.setComposer("В какой валюте составлять смету проекта Northstar?"); app.flushDraft()
        await app.refreshContextPreview()
        let current = app.contextPreview?.value["project_memory_sources"].items.map { $0["content"].text } ?? []
        try check(current.contains(usd) && !current.contains(euro) && !current.contains(reason),
                  "Ordinary preview shows the current decision only")
        app.setComposer("Почему смета Northstar в долларах?"); app.flushDraft()
        await app.refreshContextPreview()
        try check(app.contextPreview?.value["project_memory_sources"].items.contains(where: { $0["content"].text == reason }) == true,
                  "A specific question can recall a permitted historical excerpt")
        await app.submit()
        guard let run = app.messages.last?.turnReference?["run_id"] else { throw NativeError.message("No memory-backed reply") }
        var request = scope.params
        request["run_id"] = run
        let shown = try await app.learningRequest("learning_explain", request, scope: scope)
        let sources = shown["items"].items.flatMap { $0["sources"].items }
        let sourceView = VStack(alignment: .leading, spacing: 12) {
            Label(L10n.pick("Почему ПМ так решил?", "Why did PM suggest this?"), systemImage: "brain").font(.headline)
            ForEach(Array(shown["items"].items.enumerated()), id: \.offset) { _, item in
                LearningSourceList(app: app, scope: scope, item: item, inExplanation: true)
            }
        }.padding(18).background(.background)
        let size = NSHostingController(rootView: sourceView).sizeThatFits(in: CGSize(width: 360, height: 1200))
        try check(size.width <= 360 && size.height > 0, "Decision source cards fit the narrowest companion pane")
        if let location = LaunchConfiguration.argument("--learning-gallery") {
            let output = URL(fileURLWithPath: location, isDirectory: true)
            try await galleryRender(sourceView, size: NSSize(width: 420, height: size.height.rounded(.up)), dark: true,
                                    to: output.appendingPathComponent("sources.png"), prepare: { _ in })
        }
        guard let old = sources.first(where: { $0["excerpt"].text == euro }),
              let destination = app.memoryDestination(old, scope: scope),
              let chat = app.conversations.first(where: { $0.id == destination.conversationID }) else {
            throw NativeError.message("Old source not found")
        }
        try check(chat.messages.first(where: { $0.id == destination.messageID })?.text == euro
                  && sources.contains(where: { $0["excerpt"].text == reason }),
                  "Explanation exposes the original user message and historical reason")
        app.returnToConversation(destination.conversationID, messageID: destination.messageID)
        try check(app.selectedID == chat.id && app.transcriptDestination?.messageID == destination.messageID,
                  "Navigate to the source rather than the bottom of its chat")
        app.returnToConversation(target.id)
        let profile = LearningScope(id: target.id, path: target.workspacePath, account: UUID())
        try check(app.memoryDestination(old, scope: profile) == nil, "Account switch prevents stale navigation")
        app.archiveConversation(chat.id, archived: true)
        try check(app.memoryDestination(old, scope: scope) == nil, "Hidden source no longer opens from stale UI")
        let after = try await app.learningRequest("learning_explain", request, scope: scope)
        try check(!after["items"].items.flatMap { $0["sources"].items }.contains(where: { $0["excerpt"].text == euro }),
                  "Hiding a conversation removes it from the explanation")
        app.searchProjectConversations = false
        try check(app.contextRequestParameters?["memory_archive"]?["enabled"] == .bool(false),
                  "History search can be turned off independently")
    }
}
