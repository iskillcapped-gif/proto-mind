import Foundation

extension NativeChecks {
    /// This fixture cannot access a real export, model, keychain or profile.
    @MainActor
    static func personalArchiveChecks(fixture: URL, python: URL, root: URL) async throws {
        let base = root.appendingPathComponent("private-history-checks").resolvingSymlinksInPath()
        let folder = base.appendingPathComponent("input")
        let profile = base.appendingPathComponent("profile")
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let file = folder.appendingPathComponent("conversations.json")
        let data = Data(
            """
            [{"id":"garden","title":"A sample","current_node":"a","mapping":{"a":{"parent":null,
            "message":{"author":{"role":"user"},"content":{"content_type":"text","parts":["A birch."]},
            "create_time":1735776000}}}}]
            """.utf8)
        try data.write(to: file)
        let config = LaunchConfiguration(projectRoot: fixture, python: python, stateDirectory: profile)
        let service = BridgeClient(configuration: config)
        defer { service.shutdown() }
        var chat = Conversation()
        chat.provider = "api"
        var connection = ModelAPIConnection(name: "Test", model: "sample")
        chat.model = connection.model
        chat.apiConnectionID = connection.id
        func destination() -> JSONValue? { PersonalArchiveRoute.destination(chat, connections: [connection]) }
        guard let route = destination() else { throw NativeError.message("Missing archive test route") }
        try check(
            route["connection"].text == connection.id.uuidString && route["conversation"].text == chat.id.uuidString,
            "Local history requires the selected chat and API profile")
        connection.endpoint = "https://api.openai.com.example.org/v1"
        try check(destination() == nil, "Personal notes never follow an API profile to a custom host")
        connection.endpoint = "https://api.openai.com/v1"
        chat.workspacePath = "/tmp"
        try check(destination() == nil, "Project chats cannot attach personal history")
        chat.workspacePath = nil
        chat.workspaceParentID = UUID()
        try check(destination() == nil, "Delegated children cannot inherit personal history")
        chat.workspaceParentID = nil
        chat.provider = "codex"
        chat.apiConnectionID = nil
        chat.codexAccountID = UUID()
        try check(destination() == nil, "An alternate Codex account cannot inherit history")
        chat.codexAccountID = nil
        try check(destination() != nil && destination() != route, "Selecting a different provider changes the destination")
        chat.archived = true
        try check(destination() == nil, "Archived conversations do not accept connections")
        let status = try await service.request("personal_archive_status", ["route": route])
        try check(!status["available"].flag, "Fresh profile has no personal history")
        let initial = try await service.request(
            "personal_archive_import", ["folder": .string(folder.resolvingSymlinksInPath().path)])
        try check(
            initial["summary"]["chats"].integer == 1 && !initial["enabled"].flag, "Indexing local history does not opt in")
        let results = try await service.request(
            "personal_archive_search", ["author": .string("user"), "query": .string("birch")])
        guard let row = results["results"].items.first else { throw NativeError.message("Missing archive search result") }
        let saved = try await service.request(
            "personal_archive_note",
            [
                "route": route, "version": initial["version"],
                "card": .object([
                    "content": .string("A tall silver tree."),
                    "category": .string("story"), "topics": .array([.string("birch")]), "refs": .array([row["key"]]),
                ]),
            ])
        let preview = try await service.request("personal_archive_preview", ["query": .string("birch")])
        let longPreview = try await service.request(
            "personal_archive_preview",
            [
                "query": .string(String(repeating: "An unrelated part of the question. ", count: 64) + "What about birch?")
            ])
        try check(longPreview["notes"] == preview["notes"], "An archive preview evaluates the end of a long question")
        try check(
            !saved["reader_profile"].flag && !saved["reader_connected"].flag,
            "Importing a book cannot grant access to the local Codex profile")
        try check(
            preview["notes"].items.count == 1 && saved["connections"].integer == 0,
            "What-if recall is local even without a model connection")
        let connected = try await service.request(
            "personal_archive_access", ["version": saved["version"], "route": route, "enabled": .bool(true)])
        try check(
            connected["enabled"].flag && connected["connections"].integer == 1, "Connect notes only to the authorized route"
        )
        var personal = Conversation()
        personal.provider = "codex"
        let home = personal.id
        guard let homeRoute = PersonalArchiveRoute.destination(personal, connections: []) else {
            throw NativeError.message("Default Codex route was dropped")
        }
        let shared = try await service.request(
            "personal_archive_sharing",
            [
                "version": connected["version"], "route": homeRoute, "enabled": .bool(true),
                "home": .string(home.uuidString), "api_ids": .array([.string(connection.id.uuidString)]),
            ])
        try check(
            shared["shared"].flag && shared["full_access_home"].flag && shared["enabled"].flag,
            "The linked home chat can use memory with its existing Mac permission")
        var side = Conversation()
        side.provider = "ollama"
        guard let sideRoute = PersonalArchiveRoute.destination(side, connections: []) else {
            throw NativeError.message("Default local model route missing")
        }
        let sideStatus = try await service.request("personal_archive_status", ["route": sideRoute])
        try check(
            sideStatus["enabled"].flag && !sideStatus["full_access_home"].flag,
            "Shared notes reach a new local side chat without sharing tools")
        side.model = "sample:cloud"
        try check(
            PersonalArchiveRoute.destination(side, connections: []) == nil, "A cloud alias is not a local Ollama model")
        let excluded = try await service.request(
            "personal_archive_access",
            [
                "version": shared["version"], "route": homeRoute, "enabled": .bool(false),
            ])
        personal.model = "different"
        guard let changedRoute = PersonalArchiveRoute.destination(personal, connections: []) else {
            throw NativeError.message("Changed Codex route missing")
        }
        let afterSwitch = try await service.request("personal_archive_status", ["route": changedRoute])
        try check(
            excluded["excluded"].flag && afterSwitch["excluded"].flag && !afterSwitch["enabled"].flag,
            "Excluded chats stay excluded across model changes")
        let resume = try await service.request(
            "personal_archive_access",
            [
                "version": excluded["version"], "route": changedRoute, "enabled": .bool(true),
            ])
        try check(
            resume["enabled"].flag && resume["exceptions"].integer == 0 && resume["connections"].integer == 1,
            "Allowing a chat again does not create another explicit grant")
        let paused = try await service.request(
            "personal_archive_sharing",
            [
                "version": resume["version"], "route": route, "enabled": .bool(false),
            ])
        try check(
            !paused["shared"].flag && paused["enabled"].flag, "An individual choice survives pausing the shared default")
        let off = try await service.request(
            "personal_archive_access",
            [
                "version": paused["version"], "route": route, "enabled": .bool(false), "disconnect_all": .bool(true),
            ])
        try check(!off["enabled"].flag && off["connections"].integer == 0, "Disconnect all resets app sharing")
        let removed = try await service.request(
            "personal_archive_remove", ["version": off["version"], "confirm": .bool(true)])
        let original = try Data(contentsOf: file)
        try check(!removed["available"].flag && data == original, "Removing the index leaves the source intact")
        try await sharedPersonaChecks(service, folder: folder, api: connection)
    }

    @MainActor
    static func sharedPersonaChecks(_ service: BridgeClient, folder: URL, api: ModelAPIConnection) async throws {
        var chat = Conversation()
        chat.provider = "claude"
        chat.model = "opus"
        let digest = String(repeating: "a", count: 64)
        try check(PersonalArchiveRoute.destination(chat, connections: []) == nil, "No implicit Claude identity")
        guard
            let destination = PersonalArchiveRoute.destination(
                chat, connections: [], optionalRoutes: true, claudeRef: digest)
        else { throw NativeError.message("Claude profile route unavailable") }
        try check(
            destination["binding"].text == digest, "The Claude route identifies a single account without sending a name")
        let user = ChatMessage(role: "user", text: "Remember our lighthouse?", operatorInput: false)
        let visible = "A lighthouse and a boat."
        let raw = "Assistant: " + visible + "\nPrivate diagnostic"
        let receipt = try turnReceiptFixture(prompt: user.text, response: raw, conversation: chat.id, run: UUID())
        let ref = try NativeTurnReference.make(receipt: receipt, source: user, conversation: chat.id, response: raw)
        let assistant = ChatMessage(
            role: "assistant", text: visible, raw: raw, evidence: .object(["response": .string(visible)]),
            personalTurn: true, turnReference: ref)
        chat.messages = [user, assistant]
        try check(
            SharedPersonaSettings.eligiblePrompts(chat).map(\.id) == [user.id],
            "The personal editor suggests only the user's verified line")
        chat.messages[1].personalTurn = nil
        chat.messages[1].notices = ["Notes selected from ChatGPT history: 3"]
        try check(
            SharedPersonaSettings.eligiblePrompts(chat).map(\.id) == [user.id],
            "Pre-profile archive turns can seed a new memory")
        chat.messages[1].personalTurn = false
        try check(
            SharedPersonaSettings.eligiblePrompts(chat).isEmpty,
            "Explicitly excluded turns do not inherit a legacy label")
        chat.messages = [user, assistant]
        let trail = PersonalArchiveRoute.trail(chat)
        try check(
            trail.count == 1 && trail.first?["reply"].text == NativeTurnReceipt.hash(visible)
                && !trail[0].pretty.contains("diagnostic"), "Model changes carry fingerprints of visible answers only")
        chat.messages[1].text = "Different reply"
        try check(PersonalArchiveRoute.trail(chat).isEmpty, "Editing a visible answer invalidates its handoff")
        chat.messages[1] = assistant
        chat.id = UUID()
        try check(
            SharedPersonaSettings.eligiblePrompts(chat).isEmpty,
            "Memory editing cannot borrow a turn from another conversation")
        try check(PersonalArchiveRoute.trail(chat).isEmpty, "A handoff is bound to one chat")
        var external = api
        external.endpoint = "https://other.example.invalid/v1"
        chat.provider = "api"
        chat.model = external.model
        chat.apiConnectionID = external.id
        let apiRoute = PersonalArchiveRoute.destination(chat, connections: [external], optionalRoutes: true)
        try check(
            apiRoute?["binding"].text == ChatHistoryFormat.hash(Data(external.endpoint.utf8)),
            "A separate endpoint needs an exact opt-in and stays outside shared memory")
        let initial = try await service.request("personal_archive_import", ["folder": .string(folder.path)])
        var draft = try SharedPersonality(initial["personality"])
        try check(!draft.enabled, "Import never enables a shared persona")
        let added = try await service.request(
            "personal_archive_moment",
            [
                "version": initial["version"], "confirm": .bool(true),
                "card": .object([
                    "category": .string("story"), "topics": .array([.string("lighthouse")]),
                    "content": .string("A light on a cliff."),
                ]),
            ])
        draft.enabled = true
        draft.name = "Teal"
        draft.pins = [added["notes"].items[0]["id"].text]
        let saved = try await service.request(
            "personal_archive_personality", ["version": added["version"], "personality": draft.payload])
        try check(
            try SharedPersonality(saved["personality"]) == draft && !saved["shared"].flag,
            "Committing a personality cannot authorize any account")
        let sample = try await service.request(
            "personal_archive_preview",
            [
                "query": .string("Who suggested that?"),
                "previous": .string("What about our lighthouse?"), "draft_profile": draft.payload,
            ])
        try check(
            sample["personality"]["selection"].text == "followup" && sample["notes"].items.count == 1,
            "Shared persona preview resolves a short follow-up locally")
        _ = try await service.request("personal_archive_remove", ["version": saved["version"], "confirm": .bool(true)])
    }
}
