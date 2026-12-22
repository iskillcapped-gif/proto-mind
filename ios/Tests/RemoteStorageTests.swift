import XCTest
@testable import ProtoMindRemote

final class RemoteStorageTests: XCTestCase {
    func testAccessModeLabelsAndLegacyChatDecoding() throws {
        var chat = QuestionFixture().chat
        let legacy = try MobileWire.decoder().decode(MobileChat.self, from: MobileWire.encoder().encode(chat))
        XCTAssertEqual(legacy.effectiveMode, "chat")
        chat.accessMode = "project"
        let project = try MobileWire.decoder().decode(MobileChat.self, from: MobileWire.encoder().encode(chat))
        XCTAssertEqual(project.accessLabel, R("Правки проекта", "Project edits"))
        chat.remoteChatOnly = true
        XCTAssertNotEqual(chat.accessLabel, project.accessLabel)
        chat.accessMode = "full_access"
        XCTAssertEqual(chat.accessLabel, R("Полный доступ", "Full access"))
    }

    func testAnswerBindsChatRunAndQuestion() throws {
        let question = UUID()
        var answer = MobileCommand(id: UUID(), conversationID: UUID(), kind: .answer, text: "PDF",
                                   expectedRunID: "run-a", createdAt: Date(), questionID: question)
        XCTAssertTrue(answer.valid(now: Date()))
        let encoded = try MobileWire.encoder().encode(answer)
        let restored = try MobileWire.decoder().decode(MobileCommand.self, from: encoded)
        XCTAssertEqual(restored.questionID, question)
        XCTAssertEqual(restored.fingerprint, answer.fingerprint)
        answer.questionID = UUID()
        XCTAssertNotEqual(restored.fingerprint, answer.fingerprint)
        answer.questionID = nil
        XCTAssertFalse(answer.valid(now: Date()))
        let expired = MobileCommand(id: UUID(), conversationID: UUID(), kind: .answer, text: "PDF",
                                    expectedRunID: nil, createdAt: Date(), questionID: question)
        XCTAssertFalse(expired.valid(now: Date()))
    }

    func testDeviceKeychainRoundTripAndRemoval() throws {
        let service = "com.virencore.protomind.remote.tests." + UUID().uuidString
        let storage = RemoteStorage(service: service)
        defer { try? storage.save(connection: nil) }
        XCTAssertNil(try storage.connection())
        let token = try RemoteStorage.token()
        XCTAssertTrue(MobileWire.validSecret(token))
        let connection = RemoteConnection(endpoint: "https://fixture.invalid", deviceID: UUID(), token: token)
        try storage.save(connection: connection)
        XCTAssertEqual(try RemoteStorage(service: service).connection(), connection)
        let replacement = RemoteConnection(endpoint: connection.endpoint, deviceID: connection.deviceID, token: try RemoteStorage.token())
        try storage.save(connection: replacement)
        XCTAssertEqual(try storage.connection(), replacement)
        try storage.save(connection: nil)
        XCTAssertNil(try storage.connection())
    }

    func testDraftAndPendingCommandSurviveReload() throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent("pm-storage-test-" + UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        let storage = RemoteStorage(directory: directory)
        let chat = UUID()
        let command = MobileCommand(id: UUID(), conversationID: chat, kind: .send, text: "Keep this draft", expectedRunID: nil, createdAt: Date())
        let value = RemoteLocalState(drafts: [chat.uuidString: command.text], pending: command)
        try storage.save(state: value)
        let restored = try RemoteStorage(directory: directory).load()
        XCTAssertEqual(restored.drafts, value.drafts)
        XCTAssertEqual(restored.pending?.fingerprint, command.fingerprint)
        XCTAssertEqual(try directory.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup, true)
        let file = directory.appendingPathComponent("drafts.json")
        try Data("broken".utf8).write(to: file)
        XCTAssertThrowsError(try storage.load())
    }

    @MainActor func testUnreadableFileCannotBeOverwrittenByAnEmptyProfile() async throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent("pm-read-" + UUID().uuidString)
        let store = RemoteStorage(directory: directory, service: "pm-test-" + UUID().uuidString)
        defer {
            try? store.save(connection: nil)
            try? FileManager.default.removeItem(at: directory)
        }
        XCTAssertTrue(try store.load().drafts.isEmpty)
        let transport = QuestionFixture()
        let id = transport.chat.id, other = UUID()
        let pending = MobileCommand(id: UUID(), conversationID: id, kind: .send, text: "Pending",
                                    expectedRunID: "live", createdAt: Date())
        let state = RemoteLocalState(drafts: [id.uuidString: "Pending", other.uuidString: "Separate"], pending: pending)
        try store.save(connection: transport.connection())
        try store.save(state: state)
        let url = directory.appendingPathComponent("drafts.json")
        let saved = try Data(contentsOf: url)
        let unreadable = Data("broken".utf8)
        try unreadable.write(to: url)
        let model = RemoteModel(transport: transport, persistence: store)
        await model.refresh()
        model.setDraft("Overwrite", id: other)
        model.acknowledgeUncertain()
        model.disconnect()
        await model.submit(kind: .send, chat: transport.chat, text: "No")
        XCTAssertFalse(model.storageReady)
        XCTAssertFalse(model.canSend)
        XCTAssertEqual(model.error, RemoteModel.message("storage_unreadable"))
        XCTAssertEqual(try Data(contentsOf: url), unreadable)
        XCTAssertEqual(try store.connection(), try transport.connection())
        try saved.write(to: url)
        await model.refresh()
        XCTAssertTrue(model.storageReady && model.connected)
        XCTAssertEqual(model.local.drafts, state.drafts)
        XCTAssertEqual(model.local.pending?.fingerprint, pending.fingerprint)
        XCTAssertFalse(model.canSend)
        XCTAssertTrue(transport.sent.isEmpty)
    }

    func testDraftFileProtectionOnPhysicalDevice() throws {
        #if targetEnvironment(simulator)
        throw XCTSkip("File protection must be verified on a physical iPhone.")
        #else
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent("pm-protection-test-" + UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: directory) }
        try RemoteStorage(directory: directory).save(state: RemoteLocalState())
        let file = directory.appendingPathComponent("drafts.json")
        XCTAssertEqual(try FileManager.default.attributesOfItem(atPath: file.path)[.protectionKey] as? FileProtectionType, .complete)
        #endif
    }
}

private final class QuestionFixture: RemoteRequesting, RemotePersistence {
    let chat = MobileChat(id: UUID(), title: "Demo", projectID: "p", projectName: "Project", provider: "api",
                          model: "test", effort: "", account: "demo", fullAccess: false, status: "running",
                          runID: "live", updatedAt: Date(), canUpdate: false)
    let question = MobileQuestion(id: UUID(), text: "Which format?", options: ["PDF", "Word"])
    let longMessage = MobileMessage(id: UUID(), role: "assistant", text: "Beginning", createdAt: Date(),
                                    isError: false, truncated: true, updates: [], updatesTruncated: false, revision: "original")
    var revision = "original"
    let device = UUID()
    var active = true
    var sent = [MobileCommand]()
    var cache = RemoteLocalState()

    func connection() throws -> RemoteConnection? {
        RemoteConnection(endpoint: "https://fixture.invalid", deviceID: device, token: String(repeating: "a", count: 64))
    }
    func save(connection: RemoteConnection?) throws {}
    func load() throws -> RemoteLocalState { cache }
    func save(state: RemoteLocalState) throws { cache = state }

    func request(endpoint: String, path: String, token: String, body: Data?) async throws -> Data {
        let encoder = MobileWire.encoder()
        if path == "/v1/status" { return try encoder.encode(MobileServerInfo(name: "Mac", status: "connected")) }
        if path == "/v1/chats" { return try encoder.encode(MobileChatList(chats: [chat])) }
        if path == "/v1/chats/" + chat.id.uuidString {
            return try encoder.encode(MobileTranscript(chat: chat, messages: [longMessage], before: nil, liveText: "", liveTruncated: false,
                                                       activity: "Demo", questions: active ? [question] : []))
        }
        if path == "/v1/chats/\(chat.id.uuidString)/messages/\(longMessage.id.uuidString)?part=1", body == nil {
            return try encoder.encode(MobileMessagePart(messageID: longMessage.id, revision: revision, index: 1, text: "End", hasMore: false))
        }
        guard path == "/v1/commands", let body else { throw RemoteHTTPError(status: 404, code: "not_found") }
        let command = try MobileWire.decoder().decode(MobileCommand.self, from: body)
        sent.append(command)
        return try encoder.encode(MobileReceipt(id: command.id, deviceID: device, fingerprint: command.fingerprint,
                                                conversationID: chat.id, createdAt: Date(), status: .accepted, code: "answer_saved"))
    }
}

extension RemoteStorageTests {
    @MainActor func testReadMoreRejectsChangedText() async throws {
        let fixture = QuestionFixture()
        let model = RemoteModel(transport: fixture, persistence: fixture)
        await model.refresh()
        await model.open(fixture.chat.id)
        let part = try await model.messagePart(1, in: fixture.chat.id, message: fixture.longMessage)
        XCTAssertEqual(part.text, "End")
        fixture.revision = "changed"
        do {
            _ = try await model.messagePart(1, in: fixture.chat.id, message: fixture.longMessage)
            XCTFail("A changed message cannot be spliced into the previous version")
        } catch MobileClientError.rejected("history_changed") { }
        XCTAssertTrue(fixture.sent.isEmpty)
    }

    @MainActor func testQuestionRefreshAndReplyKeepDraft() async {
        let fixture = QuestionFixture()
        let model = RemoteModel(transport: fixture, persistence: fixture)
        await model.refresh()
        await model.open(fixture.chat.id)
        model.setDraft("Keep writing", id: fixture.chat.id)
        XCTAssertEqual(model.transcripts[fixture.chat.id]?.questions, [fixture.question])
        fixture.active = false
        await model.submit(kind: .answer, chat: fixture.chat, text: "PDF", questionID: fixture.question.id)
        XCTAssertTrue(fixture.sent.isEmpty)
        XCTAssertNotNil(model.notice)
        fixture.active = true
        await model.refresh()
        await model.submit(kind: .answer, chat: fixture.chat, text: "Word", questionID: fixture.question.id)
        XCTAssertEqual(fixture.sent.count, 1)
        XCTAssertEqual(fixture.sent.first?.questionID, fixture.question.id)
        XCTAssertEqual(fixture.sent.first?.expectedRunID, "live")
        XCTAssertNil(model.local.pending)
        XCTAssertEqual(model.draft(fixture.chat.id), "Keep writing")
    }
}
