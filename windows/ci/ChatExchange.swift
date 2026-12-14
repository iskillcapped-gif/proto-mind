import Foundation
@testable import ProtoMindNative

@main
struct CheckTransfer {
    static func main() throws {
        let base = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
        let store = ChatStore(directory: base.appendingPathComponent("swift-store"))
        let preview = try store.previewBackup(at: base.appendingPathComponent("windows"))
        precondition(preview.archive.conversations.count == 1)
        var chat = preview.archive.conversations[0]
        precondition(chat.messages.count == 5 && chat.messages.first?.text == "Привет 😎")
        precondition(chat.draft == "черновик" && chat.workspacePath == nil && chat.codexAccountID == nil)
        precondition(chat.messages.last?.isError == true)
        chat.messages.append(ChatMessage(role: "user", text: "Ответь с Mac"))
        chat.messages.append(ChatMessage(role: "assistant", text: "Готово ✅"))
        chat.workspacePath = base.path
        chat.codexAccountID = UUID()
        let archive = ChatArchive(conversations: [chat], selectedID: chat.id)
        try store.exportBackup(archive, to: base.appendingPathComponent("mac"))
        print("Swift read the Windows text archive and re-exported the saved conversation.")
    }
}
