import XCTest
@testable import ProtoMindRemote

final class DuckTests: XCTestCase {
    func testPoseIsBoundedAndContainsNoContent() throws {
        for mood in DuckMood.allCases {
            let frame = DuckFrame(x: -1, y: 0.23, mood: mood, level: 1, jobs: 4, event: 42)
            let json = try JSONEncoder().encode(frame)
            let map = try XCTUnwrap(JSONSerialization.jsonObject(with: json) as? [String:Any])
            XCTAssertEqual(Set(map.keys), ["x","y","level","jobs","event","mood","version"])
            XCTAssertEqual(try DuckFrame.decodeLine(Data("data: ".utf8)+json), frame)
        }
        XCTAssertThrowsError(try DuckFrame.decodeLine(Data("data: {}".utf8)))
        XCTAssertThrowsError(try DuckFrame.decodeLine(Data(repeating: 65,count: 513)))
        for bad in [DuckFrame(version: 2), DuckFrame(y: 2), DuckFrame(level: -1), DuckFrame(jobs: -1)] {
            let json = try JSONEncoder().encode(bad)
            XCTAssertThrowsError(try DuckFrame.decodeLine(Data("data: ".utf8)+json))
        }
    }

    func testIdleAndVoicePriority() {
        var duck = DuckBehavior(now: 0)
        XCTAssertEqual(duck.frame(now: 10, gaze: (0,0), motion: false).mood, .sleepy)
        XCTAssertEqual(duck.frame(now: 17, gaze: (0,0), motion: false).mood, .sleeping)
        XCTAssertEqual(duck.frame(now: 18, gaze: (0,0), motion: true).mood, .idle)
        duck.action(.night, now: 18)
        XCTAssertEqual(duck.frame(now: 21, gaze: (0,0), motion: true).mood, .night)
        XCTAssertEqual(duck.frame(now: 25, gaze: (0,0), motion: false, voice: .speaking, volume: 0.45).level, 0.45)
        XCTAssertLessThan(DuckSeat.right.gaze(1,1).0, 0)
        XCTAssertGreaterThan(DuckSeat.left.gaze(0,0).0, 0)
    }

    @MainActor func testClosedOrUnpairedDuckDoesNotSubmitAndNeverOpensTheMic() async throws {
        let fake = DuckFixture()
        let model = RemoteModel(transport: fake, persistence: fake)
        let duck = TabletDuckModel()
        defer { duck.background() }
        await model.refresh()
        duck.select(fake.chat.id)
        duck.draft = "keep it"
        duck.action(.night)
        XCTAssertEqual(duck.sample().mood,.night)
        XCTAssertFalse(duck.mic.active)
        duck.send(model)
        XCTAssertEqual(fake.posts,0)
        duck.capture(DuckFrame(mood:.listening,level:0.16))
        XCTAssertEqual(duck.sample().mood,.listening)
        XCTAssertFalse(duck.mic.active)
        XCTAssertFalse(duck.player.audible)
        duck.background()
        XCTAssertFalse(duck.mic.active)
        XCTAssertEqual(fake.posts,0)
    }

    @MainActor func testCompanionRefreshDoesNotDownloadChatBehindIt() async throws {
        let fake = DuckFixture()
        let model = RemoteModel(transport: fake, persistence: fake)
        await model.refresh()
        model.selected = fake.chat.id
        await model.refresh(includeSelection: false)
        XCTAssertEqual(fake.pageRequests, 0)
        XCTAssertEqual(model.selected, fake.chat.id)
        await model.refresh()
        XCTAssertEqual(fake.pageRequests, 1)
        XCTAssertEqual(fake.posts, 0)
    }

    @MainActor func testLongReplyRemainsReadableUntilExplicitDismissal() async throws {
        let fake = DuckFixture()
        fake.answer = String(repeating: "Длинный ответ. ", count: 142) + "Финал."
        let model = RemoteModel(transport: fake, persistence: fake)
        await model.refresh()
        let duck = TabletDuckModel()
        defer { duck.background() }
        duck.select(fake.chat.id)
        duck.capture(DuckFrame())
        duck.draft = "Read a long answer"
        duck.send(model)
        for _ in 0..<160 where duck.answering { try await Task.sleep(for: .milliseconds(30)) }
        XCTAssertTrue(duck.showingReply)
        XCTAssertFalse(duck.readingReply)
        XCTAssertEqual(duck.reply, fake.answer)
        duck.player.stop()
        XCTAssertEqual(duck.reply, fake.answer)
        duck.stopTalk()
        XCTAssertTrue(duck.reply.isEmpty)
        XCTAssertFalse(duck.showingReply)
        XCTAssertEqual(fake.posts, 1)
    }

    @MainActor func testOneExplicitSendUsesOnlySelectedSharedChatAndReadsOnlyItsResponse() async throws {
        let fake = DuckFixture()
        let model = RemoteModel(transport: fake,persistence: fake)
        await model.refresh()
        let duck = TabletDuckModel()
        defer { duck.background() }
        XCTAssertTrue(model.duckAvailable)
        XCTAssertEqual(model.chats.first?.home,true)
        duck.select(fake.chat.id)
        duck.capture(DuckFrame())
        duck.draft = "Test a local message"
        duck.send(model)
        duck.send(model)
        for _ in 0..<160 where duck.answering { try await Task.sleep(for: .milliseconds(30)) }
        XCTAssertEqual(fake.posts,1)
        XCTAssertTrue(duck.draft.isEmpty)
        XCTAssertFalse(duck.mic.active)
        XCTAssertFalse(duck.player.audible)
        XCTAssertEqual(duck.reply,"Only the requested reply")
        XCTAssertTrue(duck.showingReply)
        XCTAssertNil(model.selected)
        XCTAssertNil(model.local.pending)
        XCTAssertEqual(model.draft(fake.chat.id),"untouched")
        duck.select(nil)
        XCTAssertTrue(duck.reply.isEmpty)
    }

    @MainActor func testNoReplayForUncertainDeliveryOrUnsharedChat() async throws {
        let fake = DuckFixture()
        let model = RemoteModel(transport: fake,persistence: fake)
        await model.refresh()
        let duck = TabletDuckModel()
        defer { duck.background() }
        duck.select(UUID())
        duck.capture(DuckFrame())
        duck.draft = "skip"
        duck.send(model)
        XCTAssertEqual(fake.posts,0)
        duck.select(fake.chat.id)
        duck.draft = "test"
        fake.uncertain = true
        duck.send(model)
        for _ in 0..<60 where duck.answering { try await Task.sleep(for: .milliseconds(25)) }
        XCTAssertNotNil(model.local.pending)
        duck.send(model)
        XCTAssertEqual(fake.posts,1)
        XCTAssertTrue(duck.reply.isEmpty)
        XCTAssertFalse(duck.player.audible)
    }

    func testNoBacklogSpeechWhenChatMoves() {
        let fake = DuckFixture()
        let before = fake.transcript()
        let target = DuckReplyTarget(page:before,text:"test")
        XCTAssertEqual(target.resolve(before),.waiting)
        fake.rows.append(fake.line("user","different"))
        fake.rows.append(fake.line("assistant","do not speak"))
        XCTAssertEqual(target.resolve(fake.transcript()),.ambiguous)
    }
}

private final class DuckFixture: RemotePersistence, RemoteRequesting {
    let chat = MobileChat(id: UUID(),title:"Pulse",projectID:"",projectName:"",provider:"mock",model:"fixture",effort:"",
                          account:"",fullAccess:false,status:"idle",runID:nil,updatedAt:.now,canUpdate:false,home:true)
    let device = UUID()
    var posts = 0
    var pageRequests = 0
    var answer = "Only the requested reply"
    var uncertain = false
    var rows:[MobileMessage] = []
    var state = RemoteLocalState()
    init() {
        rows=[line("assistant","old response")]
        state.drafts[chat.id.uuidString] = "untouched"
    }
    func line(_ role:String,_ text:String) -> MobileMessage {
        MobileMessage(id:UUID(),role:role,text:text,createdAt:.now,isError:false,truncated:false,updates:[],updatesTruncated:false)
    }
    func transcript() -> MobileTranscript {
        MobileTranscript(chat:chat,messages:rows,before:nil,liveText:"",liveTruncated:false,activity:"")
    }
    func connection() throws -> RemoteConnection? { RemoteConnection(endpoint:"https://fixture.invalid",deviceID:device,token:String(repeating:"b",count:64)) }
    func save(connection:RemoteConnection?) throws {}
    func load() throws -> RemoteLocalState { state }
    func save(state: RemoteLocalState) throws { self.state=state }
    func request(endpoint:String,path:String,token:String,body:Data?) async throws -> Data {
        let encoder=MobileWire.encoder()
        if path=="/v1/status" { return try encoder.encode(MobileServerInfo(name:"PM",status:"connected",duck:true)) }
        if path=="/v1/chats" { return try encoder.encode(MobileChatList(chats:[chat])) }
        if path=="/v1/chats/"+chat.id.uuidString { pageRequests += 1; return try encoder.encode(transcript()) }
        guard path=="/v1/commands",let body else { throw MobileClientError.disconnected }
        let command=try MobileWire.decoder().decode(MobileCommand.self,from:body)
        guard command.conversationID==chat.id else { throw MobileClientError.uncertain }
        posts += 1
        if uncertain { throw MobileClientError.uncertain }
        rows.append(line("user",command.text));rows.append(line("assistant",answer))
        return try encoder.encode(MobileReceipt(id:command.id,deviceID:device,fingerprint:command.fingerprint,conversationID:chat.id,
                                                  createdAt:.now,status:.accepted,code:"preparing"))
    }
}
