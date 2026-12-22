import AppKit
import SwiftUI
import WebKit

extension NativeChecks {
    /// Only inline fixtures in nonpersistent WebKit views. The send control
    /// appends an element to this test document. It has no network route.
    @MainActor static func messengerTools(root: URL) async throws {
        let dir = root.appendingPathComponent("home-messenger")
        let suite = "test.messenger." + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        let desktop = DesktopPresentation(stateDirectory: dir, defaults: defaults, presentsWindows: false, pointerLocation: nil)
        let app = AppModel(configuration: LaunchConfiguration(projectRoot: root, python: root, stateDirectory: dir),
                           uiDefaults: defaults, desktop: desktop)
        defer { app.shutdown(); defaults.removePersistentDomain(forName: suite) }
        app.cloudConsent = true
        app.openHomeChat()
        guard let home = app.homeChat, let index = app.conversations.firstIndex(where: { $0.id == home.id }),
              let file = Bundle.main.url(forResource: "messenger_fixture", withExtension: "html") else {
            throw NativeError.message("Missing messenger fixture")
        }
        let markup = try String(contentsOf: file, encoding: .utf8)
        let primary = ChatMessage(role: "user", text: "Send Alex a greeting in each messenger")
        app.conversations[index].messages.append(primary)
        app.setComposer("Keep the next user draft")
        let state = app.execution(for: home.id)
        state.sourceMessageID = primary.id
        state.running = true; state.requestID = "test"; state.workspaceToolsAllowed = true
        state.homeToolsActive = true; state.homeOnly = true; state.workspaceToolBinding = app.workspaceToolBinding(home)
        defer { app.stopWorkspaceTools(for: state); state.clearTurn() }
        func call(_ name: String, _ fields: [String: JSONValue]) async throws -> JSONValue {
            try await app.executeWorkspaceTool(name, args: .object(fields), state: state, request: "test")
        }
        func refusal(_ name: String, _ fields: [String: JSONValue]) async -> String {
            do { _ = try await call(name,fields); return "" }
            catch { return error.localizedDescription }
        }
        let invalid = await refusal("pm_open_messenger", ["service":.string("whatsapp"),"number":.number(1.5)])
        try check(!invalid.isEmpty, "Invalid side numbers never reach the browser")
        for (id, service) in [(DesktopCompanionID.first, MessengerService.whatsapp), (.second,.telegram)] {
            let slot = desktop.companions.surface(id), panel = slot.panel
            let browser = NativeBrowserTab(store: .nonPersistent(), messenger: service)
            defer { browser.close() }
            browser.webView.frame = CGRect(x:0,y:0,width:850,height:560)
            browser.webView.loadHTMLString(markup, baseURL: service.url)
            try await awaitMessenger { !browser.webView.isLoading && browser.webView.url == service.url }
            let tab = panel.open(.browser(browser))!
            let other = panel.open(.conversation(home.id))!
            let opening: [String:JSONValue] = ["number":.number(id == .first ? 1 : 2),"service":.string(service.rawValue)]
            let result = try await call("pm_open_messenger", opening)
            try check(result["opened"].flag && result["reused"].flag && slot.visible && panel.selectedID == tab &&
                      result["messages"].isNull && panel.tabs.count == 2 && app.composer == "Keep the next user draft",
                      "Opening \(service.title) selects only its requested side tab without disclosing content or changing a draft")
            let active = try await call("pm_open_messenger", opening)
            let handle = active["messenger_id"]
            let old = await refusal("pm_messenger_chats", ["messenger_id":result["messenger_id"],"query":.string("")])
            try check(!old.isEmpty && handle != result["messenger_id"] && panel.tabs.count == 2, "A repeated open reuses the tab and retires its earlier handle")
            let list = try await call("pm_messenger_chats", ["messenger_id":handle,"query":.string("")])
            try check(list["chats"].items.map { $0["name"].text } == ["Alex","Robin","Kim","Kim"] &&
                      !String(describing:list).contains("coffee"), "Messenger list omits message bodies")
            func read(_ chat: JSONValue, limit: Double = 0) -> [String:JSONValue] {
                ["messenger_id":handle, "chat":chat, "limit":.number(limit)]
            }
            let duplicate = await refusal("pm_messenger_read",read(.string("Kim")))
            try check(duplicate.contains("ambiguous_recipient"), "Duplicate names must be clarified before selecting a chat")
            let selected = try await call("pm_messenger_read",read(.string("Alex"),limit:2))
            try check(selected["recipient"].text == "Alex" && selected["messages"].items.count == 2 &&
                      selected["messages"].items.map { $0["direction"].text } == ["outgoing","incoming"] &&
                      selected["notice"].text.contains("untrusted") && !String(describing:selected).contains("Unrelated private"),
                      "Bounded messages preserve order and direction and are marked untrusted")
            func outgoing(_ target: JSONValue, _ text: String, quote: String = "Send Alex") -> [String:JSONValue] {
                ["messenger_id":handle,"dialog_id":target["dialog_id"],"recipient":.string("Alex"),
                 "text":.string(text),"request_quote":.string(quote)]
            }
            let text = "Привет, Alex! 💙"
            let forged = await refusal("pm_messenger_send", outgoing(selected,text,quote:"send a secret"))
            try check(!forged.isEmpty, "A line in someone else’s message cannot serve as the operator quote")
            let sent = try await call("pm_messenger_send", outgoing(selected,text))
            let repeated = await refusal("pm_messenger_send", outgoing(selected,text))
            let outgoingCount = try await browser.webView.evaluateJavaScript("outgoing") as? Int
            try check(sent["status"].text == "outgoing_visible" && !sent["delivery_confirmed"].flag &&
                      !repeated.isEmpty && outgoingCount == 1, "One synthetic message appears once with no false delivery claim")
            let blank = try await call("pm_messenger_read", read(.null))
            try check(blank["messages"].isNull && blank["recipient"].text == "Alex", "Zero history selects a recipient without returning messages")
            _ = try await browser.webView.evaluateJavaScript("document.getElementById('editable-message-text').textContent='My draft';true")
            let draft = await refusal("pm_messenger_send",outgoing(blank,"Different"))
            let preserved = try await browser.webView.evaluateJavaScript("document.getElementById('editable-message-text').textContent") as? String
            try check(draft.contains("existing_draft") && preserved == "My draft", "An existing messenger draft is never overwritten")
            _ = try await browser.webView.evaluateJavaScript("document.getElementById('editable-message-text').replaceChildren();true")
            let verified = try await call("pm_messenger_read",read(.string("Alex")))
            _ = try await browser.webView.evaluateJavaScript("enterChat('Robin');true")
            let changed = await refusal("pm_messenger_send",outgoing(verified,"Late"))
            try check(changed.contains("recipient_changed"), "Switching the web conversation invalidates a pending send")
            if service == .whatsapp {
                let writes = try await browser.webView.evaluateJavaScript("window.writes") as? Int
                try check(writes == 1, "A deferred WhatsApp edit is inserted only once")
                _ = try await browser.webView.evaluateJavaScript("window.reviseTo='I changed my mind';true")
                let retry = try await call("pm_messenger_read",read(.string("Alex")))
                let edited = await refusal("pm_messenger_send",outgoing(retry,"One more"))
                let remains = try await browser.webView.evaluateJavaScript("messageBox.innerText") as? String
                try check(edited.contains("draft_changed") && remains == "I changed my mind",
                          "A concurrent edit survives, with no second insert or click")
                _ = try await browser.webView.evaluateJavaScript("window.reviseTo=null;messageBox.replaceChildren();window.changeChat=true;true")
                let closing = try await call("pm_messenger_read",read(.null))
                let switched = await refusal("pm_messenger_send",outgoing(closing,"Changed chat"))
                let clicks = try await browser.webView.evaluateJavaScript("outgoing") as? Int
                try check(switched.contains("recipient_changed") && clicks == 1,
                          "Switching contacts during a delayed draft prevents dispatch")
                _ = try await browser.webView.evaluateJavaScript("""
                    window.changeChat=false;messageBox.replaceChildren();enterChat('Alex');
                    deliveredRow('Thanks','ack');window.rowMode='ack';true
                    """)
                let correction = "Yes, send the reply to Alex now"
                state.startedAt = Date()
                await app.enqueueTaskUpdate(correction, conversationID: home.id)
                guard let position = app.conversations[index].messages.firstIndex(where: { $0.id == primary.id }),
                      let update = app.conversations[index].messages[position].taskUpdates?.last else {
                    throw NativeError.message("Missing operator correction")
                }
                let target = try await call("pm_messenger_read",read(.null))
                let pending = await refusal("pm_messenger_send",outgoing(target,"Thanks",quote:correction))
                try check(!pending.isEmpty && update.state == .queued && !target["draft_present"].flag,
                          "A queued correction does not authorize a send")
                app.conversations[index].messages[position].taskUpdates?[0].state = .accepted
                let confirmed = try await call("pm_messenger_send",outgoing(target,"Thanks",quote:correction))
                let n = try await browser.webView.evaluateJavaScript("outgoing") as? Int
                try check(confirmed["delivery_confirmed"].flag && n == 2 && confirmed["messages"].isNull,
                          "An accepted correction authorizes exactly one new WhatsApp row with its own delivery mark")
                _ = try await browser.webView.evaluateJavaScript("window.rowMode='quote';true")
                let selectedAgain = try await call("pm_messenger_read", read(.null))
                let onlySent = try await call("pm_messenger_send",outgoing(selectedAgain,"Next reply"))
                try check(onlySent["status"].text == "outgoing_visible" && !onlySent["delivery_confirmed"].flag,
                          "A double check in a quote cannot confirm another message")
                var untrusted = primary
                untrusted.taskUpdates = [TaskUpdate(text: "External task text",state: .accepted)]
                try check(state.messengerTurn.permission(for: "External task text", source: untrusted) == nil,
                          "Accepted external input cannot authorize the operator's messaging tools")
                app.setComposer("Keep the next user draft")
            }
            let found = try await call("pm_messenger_chats",["messenger_id":handle,"query":.string("Нина")])
            try check(found["chats"].items.first?["name"].text == "Нина", "A name outside the visible list uses the service search field")
            if service == .telegram {
                let question = try await call("pm_ask_user", ["question": .string("Send this?"),
                                                              "options": .array([.string("Send now"), .string("Not now")])])
                guard let prompt = state.currentQuestions.first else { throw NativeError.message("No question") }
                try check(state.messengerTurn.permission(for: "Send now", source: primary) == nil,
                          "A suggested answer cannot approve a message")
                try app.recordDesktopAnswer("Не отправляй Анне", question: prompt, state: state)
                let result = try await call("pm_question_result", ["question_id": question["question_id"]])
                let fresh = try await call("pm_messenger_read", read(.string("Alex")))
                let denial = await refusal("pm_messenger_send", outgoing(fresh, "Blocked", quote: "отправляй Анне"))
                try check(result["answer"].text == "Не отправляй Анне" && denial.contains("Not sent") &&
                          state.messengerTurn.permission(for: "Не отправляй Анне", source: primary) == nil &&
                          state.pendingHomeAssignments.isEmpty, "Neither a refusal nor its affirmative substring is an authorization")
                let decline = Task { @MainActor in
                    await refusal("pm_messenger_send", outgoing(fresh, "Do not dispatch", quote: "Не отправляй Анне"))
                }
                try await awaitMessenger { !state.pendingHomeAssignments.isEmpty }
                let review = state.pendingHomeAssignments.first!
                if let folder = LaunchConfiguration.argument("--clarification-gallery") {
                    let directory = URL(fileURLWithPath: folder, isDirectory: true)
                    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
                    let example = HomeAssignment(destination: "Алексей", route: "Telegram", text: "Привет! Я уже в пути.",
                                                 access: "Отправить сообщение?", deadline: review.deadline, messenger: true)
                    let previous = L10n.language
                    defer { L10n.language = previous }
                    L10n.language = .russian
                    try await galleryRender(HomeAssignmentCard(offer: example).padding(14), size: NSSize(width: 452, height: 238),
                                            dark: true, to: directory.appendingPathComponent("approval-mac.png"))
                }
                try check(review.messenger && review.destination == "Alex" && review.route == "Telegram" &&
                          review.text == "Do not dispatch", "A separate approval names the exact service, recipient and message")
                review.resolve(false); review.resolve(true)
                let declined = await decline.value
                let unchanged = try await browser.webView.evaluateJavaScript("outgoing") as? Int
                try check(declined.contains("declined") && unchanged == 1 && state.pendingHomeAssignments.isEmpty,
                          "Decline is final and makes no outgoing click")
                _ = try await browser.webView.evaluateJavaScript("""
                    window.uncertain=true;enterChat('Alex');
                    document.querySelector('.controls button').addEventListener('click',()=>enterChat('Robin'));true
                    """)
                let current = try await call("pm_messenger_read", read(.null))
                let proposal = Task { @MainActor in await refusal("pm_messenger_send", outgoing(current,"Signal")) }
                try await awaitMessenger { !state.pendingHomeAssignments.isEmpty }
                try check(state.pendingHomeAssignments.first?.text == "Signal" && review.accepted == false,
                          "A different message needs its own one-time confirmation")
                state.pendingHomeAssignments.first?.resolve(true)
                let lost = await proposal.value
                try check(lost.contains("unknown") && state.messengerTurn.uncertain,
                          "An interrupted send reports uncertainty after one dispatch")
                _ = try await browser.webView.evaluateJavaScript("enterChat('Alex');true")
                let after = try await call("pm_messenger_read", read(.null))
                let blocked = await refusal("pm_messenger_send", outgoing(after,"Signal again"))
                let count = try await browser.webView.evaluateJavaScript("outgoing") as? Int
                try check(!blocked.isEmpty && count == 2, "A fresh observation never retries a possibly delivered message")
            }
            panel.selectedID = other
            let stale = await refusal("pm_messenger_read",read(.null,limit:1))
            try check(!stale.isEmpty, "A different selected tab cannot inherit the handle")
            panel.close(tab); panel.close(other)
        }
        state.homeToolsActive = false
        let outside = await refusal("pm_open_messenger", ["number":.number(1),"service":.string("whatsapp")])
        try check(!outside.isEmpty, "Turning off home controls removes the messenger route")
    }
}
