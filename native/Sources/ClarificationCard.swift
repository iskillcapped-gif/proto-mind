import SwiftUI

/// In-memory text belongs to the source message, not the main editor. The
/// same draft survives a live answer becoming the last saved chat message.
@MainActor
final class ClarificationDrafts: ObservableObject {
    struct Key: Hashable {
        let chat: UUID
        let source: UUID
        let question: String
        var commentary: String? = nil
    }
    private struct Reply {
        let text: String
        let options: [String]?  // nil for text typed or edited by the user
    }
    @Published private var values: [Key: Reply] = [:]
    @Published private var sending: Set<Key> = []

    subscript(key: Key) -> String {
        get { values[key]?.text ?? "" }
        set { store(key, text: newValue, options: nil) }
    }

    private func store(_ key: Key, text: String, options: [String]?) {
        guard !sending.contains(key) else { return }
        if text.isEmpty { values.removeValue(forKey: key); return }
        if values[key] == nil, values.count >= 32, let old = values.keys.first(where: { !sending.contains($0) }) {
            values.removeValue(forKey: old)
        }
        values[key] = Reply(text: text, options: options)
    }
    func select(_ value: String, for key: Key, options: [String]) {
        guard options.contains(value) else { return }
        store(key, text: value, options: options)
    }
    func selected(_ key: Key, options: [String]) -> String? {
        guard let reply = values[key], reply.options == options else { return nil }
        return reply.text
    }
    func text(_ key: Key, options: [String]) -> String {
        guard let reply = values[key], reply.options == nil || reply.options == options else { return "" }
        return reply.text
    }
    func reconcile(_ key: Key, options: [String]) {
        if let previous = values[key]?.options, previous != options { values.removeValue(forKey: key) }
    }
    func isSending(_ key: Key) -> Bool { sending.contains(key) }
    func begin(_ key: Key, options: [String] = []) -> String? {
        let answer = text(key, options: options).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !answer.isEmpty, answer.count <= 4000, !answer.contains("\0"),
              sending.insert(key).inserted else { return nil }
        return answer
    }
    func finish(_ key: Key, accepted: Bool) {
        sending.remove(key)
        if accepted { values.removeValue(forKey: key) }
    }
}

struct ClarificationCard: View {
    let prompt: ChoicePrompt
    let chat: UUID
    let source: UUID
    @ObservedObject var drafts: ClarificationDrafts
    var commentary: String? = nil
    var startsTurn = false
    var requestFocus = false
    var onFocus: () -> Void = {}
    let send: @MainActor (String) async throws -> Void
    @FocusState private var focused: Bool
    @State private var failure: String?

    private var key: ClarificationDrafts.Key {
        .init(chat: chat, source: source, question: prompt.question, commentary: commentary)
    }
    private var replyText: String { drafts.text(key, options: prompt.options) }
    private var canSend: Bool {
        let text = replyText.trimmingCharacters(in: .whitespacesAndNewlines)
        return !text.isEmpty && text.count <= 4000 && !text.contains("\0") && !drafts.isSending(key)
    }
    private var replyLabel: String {
        startsTurn ? L10n.pick("Отправить ответ в чат", "Send reply to chat") : L10n.pick("Ответить", "Reply")
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 11) {
            HStack(spacing: 6) {
                Image(systemName: "questionmark.bubble.fill")
                Text(startsTurn ? L10n.pick("Вопрос · ответ в чате", "Question · reply in chat") :
                        L10n.pick("Уточнение", "Clarification"))
            }.font(.system(size: 12, weight: .medium)).foregroundStyle(NativeTheme.accent)
            Text(verbatim: prompt.question).font(NativeTheme.messageFont).lineSpacing(3)
                .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
            if !prompt.options.isEmpty {
                VStack(spacing: 5) {
                    ForEach(Array(prompt.options.enumerated()), id: \.offset) { position, option in
                        optionRow(position, option)
                    }
                }
            }
            HStack(alignment: .bottom, spacing: 6) {
                TextField(L10n.pick("Свой ответ…", "Your own answer…"), text: Binding(
                    get: { replyText }, set: { drafts[key] = $0; failure = nil }), axis: .vertical)
                    .lineLimit(1...4).textFieldStyle(.plain).font(.system(size: 14))
                    .padding(.leading, 7).padding(.vertical, 7).nativeEditorPointer()
                    .focused($focused)
                    .onSubmit { submit() }
                    .onKeyPress(keys: [.return]) { event in
                        guard !event.modifiers.contains(.shift) else { return .ignored }
                        submit()
                        return .handled
                    }
                    .accessibilityLabel(L10n.pick("Свой ответ", "Custom reply"))
                Button(action: submit) {
                    Image(systemName: "arrow.up").font(.system(size: 14, weight: .semibold))
                        .frame(width: 30, height: 30)
                        .foregroundStyle(canSend ? NativeTheme.canvas : Color.secondary)
                        .background(canSend ? NativeTheme.accent : Color.secondary.opacity(0.13), in: Circle())
                }.buttonStyle(.nativeHover(minSize: 30, cornerRadius: 15)).disabled(!canSend)
                    .accessibilityLabel(replyLabel).help(replyLabel + "  ↵")
            }
            .padding(5).background(NativeTheme.canvas.opacity(0.8), in: RoundedRectangle(cornerRadius: 13))
            .overlay(RoundedRectangle(cornerRadius: 13).stroke(focused ? NativeTheme.accent.opacity(0.65) : NativeTheme.hairline))
            if replyText.count > 4000 {
                Text(L10n.pick("Сократите ответ до 4 000 символов", "Use at most 4,000 characters"))
                    .font(.caption).foregroundStyle(.orange)
            } else if let failure {
                Text(failure).font(.caption).foregroundStyle(.orange).fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(15).frame(maxWidth: NativeTheme.columnWidth, alignment: .leading)
        .background(NativeTheme.composer, in: RoundedRectangle(cornerRadius: 18, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 18, style: .continuous).stroke(NativeTheme.accent.opacity(0.23)))
        .disabled(drafts.isSending(key))
        .onChange(of: prompt, initial: true) { _, next in
            drafts.reconcile(key, options: next.options)
            failure = nil
        }
        .task(id: requestFocus) {
            guard requestFocus else { return }
            await Task.yield()
            guard !Task.isCancelled else { return }
            focused = true; onFocus()
        }
    }

    private func optionRow(_ index: Int, _ option: String) -> some View {
        let chosen = drafts.selected(key, options: prompt.options) == option
        return Button {
            if chosen { drafts[key] = "" }
            else { drafts.select(option, for: key, options: prompt.options) }
            failure = nil; focused = true
        } label: {
            HStack(alignment: .top, spacing: 10) {
                Group {
                    if chosen { Image(systemName: "checkmark").font(.system(size: 11, weight: .bold)) }
                    else { Text(String(index + 1)).font(.system(size: 12, weight: .medium).monospacedDigit()) }
                }
                .frame(width: 21, height: 21)
                .foregroundStyle(chosen ? NativeTheme.canvas : Color.secondary)
                .background(chosen ? NativeTheme.accent : Color.secondary.opacity(0.12), in: Circle())
                Text(verbatim: option).font(.system(size: 14, weight: chosen ? .medium : .regular))
                    .multilineTextAlignment(.leading).fixedSize(horizontal: false, vertical: true)
                    .padding(.vertical, 2).frame(maxWidth: .infinity, alignment: .leading)
            }.padding(.horizontal, 10).padding(.vertical, 8)
                .background(chosen ? NativeTheme.accent.opacity(0.12) : Color.primary.opacity(0.04),
                            in: RoundedRectangle(cornerRadius: 11))
                .overlay(RoundedRectangle(cornerRadius: 11).stroke(chosen ? NativeTheme.accent.opacity(0.56) : .clear))
                .contentShape(Rectangle())
        }.buttonStyle(.nativeHover(minSize: 0, cornerRadius: 11))
            .accessibilityLabel(Text(verbatim: option)).accessibilityAddTraits(chosen ? .isSelected : [])
            .help(L10n.pick("Выбрать и при желании отредактировать", "Select and edit before sending"))
    }

    private func submit() {
        let id = key
        guard let answer = drafts.begin(id, options: prompt.options) else { return }
        failure = nil
        Task { @MainActor in
            do { try await send(answer); drafts.finish(id, accepted: true) }
            catch { drafts.finish(id, accepted: false); failure = error.localizedDescription }
        }
    }
}

struct ClosedClarification: View {
    let prompt: ChoicePrompt
    var body: some View {
        VStack(alignment: .leading, spacing: 7) {
            Label(L10n.pick("Вопрос по ходу работы", "Earlier question"), systemImage: "questionmark.bubble")
                .font(.caption).foregroundStyle(.secondary)
            Text(verbatim: prompt.question).font(NativeTheme.messageFont).lineSpacing(3)
            ForEach(Array(prompt.options.enumerated()), id: \.offset) { index, option in
                Text(verbatim: "\(index + 1).  \(option)").font(.callout).foregroundStyle(.secondary)
            }
        }.textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading).padding(14)
            .background(NativeTheme.composer, in: RoundedRectangle(cornerRadius: 15))
    }
}

struct TextQuestionCard: View {
    let model: AppModel
    let target: ChoiceTarget

    var body: some View {
        ClarificationCard(prompt: target.prompt, chat: target.chat, source: target.source,
                          drafts: model.clarificationDrafts, commentary: target.hiddenEntry, startsTurn: isFinished) { answer in
            try await model.replyToChoice(target, text: answer)
        }.id(ClarificationDrafts.Key(chat: target.chat, source: target.source,
                                     question: target.prompt.question, commentary: target.hiddenEntry))
    }

    private var isFinished: Bool {
        if case .finished = target.origin { return true }
        return false
    }
}
