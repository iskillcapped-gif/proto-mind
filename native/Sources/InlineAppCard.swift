import SwiftUI

struct InlineAppViewport {
    let height: CGFloat
    let scroll: ScrollViewProxy
}

extension EnvironmentValues {
    @Entry var inlineAppViewport: InlineAppViewport?
}

/// State belongs to this occurrence in this window. It is intentionally absent
/// from AppModel, history, exports and the prompt of the following turn.
struct InlineAppCard: View {
    let document: InlineDocument
    let copy: (String) -> Void
    var highlight = ""
    var closeExample: (() -> Void)?
    @Environment(\.inlineAppViewport) private var viewport
    @State private var anchor = UUID()
    @State private var revision: UUID?
    @State private var showSource = false
    @State private var expanded = false
    @State private var failed = false

    private var height: CGFloat {
        let available = (viewport?.height ?? 620) - 62
        if expanded { return min(720, max(368, available)) }
        return min(318, max(240, available))
    }
    private var title: String {
        if closeExample != nil { return L10n.pick("Интерактив · Пример", "Interactive demo") }
        return document.title.isEmpty ? L10n.pick("Интерактив", "Interactive") : document.title
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 3) {
                Image(systemName: "rectangle.and.hand.point.up.left.fill")
                    .foregroundStyle(PanelDesign.tint).padding(.trailing, 5).accessibilityHidden(true)
                Text(verbatim: title).lineLimit(1).font(.system(size: 13, weight: .medium))
                Spacer(minLength: 0)
                tool(showSource ? "rectangle.on.rectangle" : "chevron.left.forwardslash.chevron.right",
                     showSource ? L10n.pick("К интерактиву", "Back to preview") : L10n.pick("Исходный код", "Source code")) {
                    showSource.toggle()
                }
                if showSource {
                    ResponseCopyButton(title: L10n.pick("Копировать код", "Copy code")) { copy(document.source) }
                }
                if revision != nil && !showSource {
                    tool("arrow.clockwise", L10n.pick("Запустить заново", "Restart"), action: run)
                }
                if showSource || revision != nil {
                    tool(expanded ? "arrow.down.right.and.arrow.up.left" : "arrow.up.left.and.arrow.down.right",
                         expanded ? L10n.pick("Уменьшить", "Shrink") : L10n.pick("Увеличить", "Expand")) {
                        expanded.toggle()
                    }
                }
                if let closeExample {
                    tool("xmark", L10n.pick("Закрыть пример", "Close demo"), action: closeExample)
                } else if revision != nil {
                    tool("stop.fill", L10n.pick("Остановить", "Stop")) {
                        revision = nil
                        expanded = false
                        showSource = false
                    }
                }
            }.font(.system(size: 12)).buttonStyle(.nativeHover(minSize: 26))
                .padding(.leading, 14).padding(.trailing, 8).padding(.vertical, 7)
            Divider()
            if let revision {
                InlineAppWebView(document: document, hidden: showSource) {
                    guard revision == self.revision else { return }
                    failed = true
                    self.revision = nil
                }
                .id(revision).frame(maxWidth: .infinity).frame(height: showSource ? 0 : height)
                .clipped().allowsHitTesting(!showSource).accessibilityHidden(showSource)
            }
            if showSource {
                ScrollView([.vertical, .horizontal]) {
                    Text(ChatFindModel.highlighted(AttributedString(document.source), highlight))
                        .font(NativeTheme.codeFont).textSelection(.enabled).padding(13)
                }.frame(maxWidth: .infinity).frame(height: height)
            } else if revision == nil {
                HStack(spacing: 12) {
                    Button(action: run) {
                        Label(L10n.pick("Запустить", "Run"), systemImage: "play.fill")
                            .font(.system(size: 12, weight: .semibold)).padding(.horizontal, 12).padding(.vertical, 8)
                            .foregroundStyle(PanelDesign.tint).background(PanelDesign.tint.opacity(0.13), in: Capsule())
                    }.buttonStyle(.nativeHover(minSize: 28, cornerRadius: 16)).fixedSize()
                    Text(failed
                        ? L10n.pick("Не удалось открыть. Можно повторить или посмотреть код.", "Preview unavailable. Retry or view the code.")
                        : L10n.pick("Код из ответа работает локально. Не вводите личные данные.", "Runs locally. Keep personal data out of this preview."))
                        .font(.system(size: 12)).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }.padding(14)
            }
        }
        .background(NativeTheme.composer)
        .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).strokeBorder(NativeTheme.hairline).allowsHitTesting(false))
        .id(anchor)
        .onChange(of: expanded) { _, large in
            if large { reveal() }
        }
        .onChange(of: revision != nil || showSource) { _, visible in
            if visible && closeExample == nil { reveal() }
        }
        .onAppear {
            // Only the built-in demo, explicitly opened via +, starts immediately.
            if closeExample != nil && revision == nil && !failed { run() }
        }
    }

    private func reveal() {
        guard let viewport else { return }
        Task { @MainActor in
            await Task.yield()
            viewport.scroll.scrollTo(anchor, anchor: .center)
        }
    }

    private func run() {
        failed = false
        revision = UUID()
    }

    private func tool(_ symbol: String, _ label: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: symbol).frame(width: 26, height: 26).foregroundStyle(.secondary)
        }.help(label).accessibilityLabel(label)
    }
}
