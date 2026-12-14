import SwiftUI

struct VoiceDisc: View {
    let symbol: String
    let label: String
    let size: CGFloat
    let color: Color?
    let action: () -> Void
    @Environment(\.isEnabled) private var enabled
    @State private var hover = false

    init(_ symbol: String, _ label: String, size: CGFloat, color: Color? = nil, action: @escaping () -> Void) {
        self.symbol = symbol
        self.label = label
        self.size = size
        self.color = color
        self.action = action
    }

    var body: some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.system(size: size * 0.4, weight: size < 40 ? .medium : .regular))
                .foregroundStyle(color != nil && symbol != "phone.down.fill" ? Color.black : .white)
                .frame(width: size, height: size)
                .background(color ?? .white.opacity(size < 40 ? 0.065 : 0.105), in: Circle())
                .overlay(Circle().fill(.white.opacity(hover && enabled ? 0.13 : 0)))
                .overlay(Circle().strokeBorder(.white.opacity(hover && enabled ? 0.32 : 0.12), lineWidth: 0.8))
                .contentShape(Circle())
        }.buttonStyle(.plain).onHover { hover = $0 }.help(label).accessibilityLabel(label)
        .opacity(enabled ? 1 : 0.52)
    }
}

struct VoiceTranscript: View {
    let captions: [LiveVoiceCaption]
    let draft: String

    var body: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 18) {
                    ForEach(captions) { caption in
                        entry(caption.role, text: caption.text, reply: caption.role == "Proto-Mind")
                    }
                    if !draft.isEmpty {
                        entry(L10n.pick("Не отправлено", "Not sent"), text: draft, reply: false)
                    }
                    Color.clear.frame(height: 1).id("voice-bottom")
                }.padding(16)
            }
            .onAppear { proxy.scrollTo("voice-bottom", anchor: .bottom) }
            .onChange(of: captions.last?.text) { _, _ in proxy.scrollTo("voice-bottom", anchor: .bottom) }
            .onChange(of: draft) { _, _ in proxy.scrollTo("voice-bottom", anchor: .bottom) }
        }
        .background(.white.opacity(0.045), in: RoundedRectangle(cornerRadius: 18))
        .overlay(RoundedRectangle(cornerRadius: 18).strokeBorder(.white.opacity(0.1)).allowsHitTesting(false))
        .clipShape(RoundedRectangle(cornerRadius: 18))
    }

    private func entry(_ role: String, text: String, reply: Bool) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            Text(role).font(.system(size: 12, weight: .semibold))
                .foregroundStyle(reply ? VoiceOrb.State.speaking.accent : VoiceOrb.State.listening.accent)
            Text(text).font(.system(size: 14)).lineSpacing(4).textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
        }.frame(maxWidth: .infinity, alignment: .leading)
    }
}
