import Foundation

final class InMemory: RemotePersistence {
    var account: RemoteConnection?
    var state = RemoteLocalState()
    func connection() throws -> RemoteConnection? { account }
    func save(connection: RemoteConnection?) throws { account = connection }
    func load() throws -> RemoteLocalState { state }
    func save(state: RemoteLocalState) throws { self.state = state }
}

@main
struct RemoteExchange {
    @MainActor
    static func main() async throws {
        let link = readLine()!
        let service = RemoteTransport()
        service.allowLoopback = true
        defer { service.close() }
        let model = RemoteModel(transport: service, persistence: InMemory())
        model.allowLoopback = true
        let token = [UInt8](repeating: 0, count: 32).map { _ in String(format: "%02x", UInt8.random(in: 0...255)) }.joined()
        await model.pair(link, name: "Test Remote", token: token)
        precondition(model.waitingForApproval, model.error ?? "pair")
        for _ in 0..<10 {
            await model.refresh()
            if model.connected { break }
            try await Task.sleep(nanoseconds: 90_000_000)
        }
        precondition(model.canSend && model.chats.count == 1, model.error ?? "list")
        let first = model.chats[0]
        precondition(first.title == "Testing")
        await model.open(first.id)
        let last = model.transcripts[first.id]!.messages.last!
        precondition(last.truncated)
        let part = try await model.messagePart(1, in: first.id, message: last)
        precondition(!part.hasMore && part.text == "Хвост")
        await model.loadEarlier(first.id)
        precondition(model.transcripts[first.id]!.messages.count == 34)
        await model.submit(kind: .create, chat: first, text: "iPhone → Windows")
        precondition(model.local.pending == nil && model.selected != first.id, model.error ?? "create")
        await model.refresh()
        let chat = model.chats.first(where: { $0.id == model.selected })!
        precondition(!chat.fullAccess)
        await model.submit(kind: .send, chat: chat, text: "Write a test / Привет 💙")
        precondition(model.local.pending == nil, model.error ?? "receipt")
        for _ in 0..<60 {
            await model.refresh()
            if model.transcripts[chat.id]?.messages.count == 2 { break }
            try await Task.sleep(nanoseconds: 100_000_000)
        }
        precondition(model.transcripts[chat.id]?.messages.last?.role == "assistant")
        print("PM Remote Swift client paired over loopback, paged, created and received a reply.")
    }
}
