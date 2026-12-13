import SwiftUI

/// The building blocks every Settings tab shares: a row with a title, a short explanation
/// and its controls on the right; a state badge; and a ⋯ menu for secondary actions.
struct SettingsRow<Trailing: View>: View {
    let title: String
    var detail: String? = nil
    var symbol: String? = nil
    var symbolColor: Color = PanelDesign.tint
    @ViewBuilder var trailing: () -> Trailing

    var body: some View {
        SettingsPairLayout {
            information
            PanelWrap(spacing: 7) { trailing() }
        }.frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 3)
    }

    private var information: some View {
        HStack(spacing: 10) {
            if let symbol { PanelIcon(name: symbol, size: 29, tint: symbolColor) }
            VStack(alignment: .leading, spacing: 3) {
                Text(title).font(.system(size: 13, weight: .medium)).fixedSize(horizontal: false, vertical: true)
                if let detail, !detail.isEmpty {
                    Text(detail).font(.system(size: 12)).foregroundStyle(.secondary).lineSpacing(2)
                        .fixedSize(horizontal: false, vertical: true).textSelection(.enabled)
                }
            }
        }
    }
}

extension SettingsRow where Trailing == EmptyView {
    init(title: String, detail: String? = nil, symbol: String? = nil, symbolColor: Color = PanelDesign.tint) {
        self.init(title: title, detail: detail, symbol: symbol, symbolColor: symbolColor) { EmptyView() }
    }
}

/// A short state in a capsule: green when it works, orange when it needs the operator, gray when off.
struct StatusBadge: View {
    enum Tone { case on, attention, off }
    let text: String
    let tone: Tone

    private var color: Color {
        switch tone { case .on: return .green; case .attention: return .orange; case .off: return .secondary }
    }

    var body: some View {
        HStack(spacing: 5) {
            Image(systemName: tone == .on ? "checkmark.circle.fill" : tone == .attention ? "exclamationmark.circle.fill" : "circle")
                .font(.system(size: 10, weight: .semibold)).foregroundStyle(color).accessibilityHidden(true)
            Text(text).lineLimit(1)
        }
        .font(.system(size: 11, weight: .medium)).foregroundStyle(tone == .off ? .secondary : .primary)
        .padding(.horizontal, 8).padding(.vertical, 3)
        .background(color.opacity(tone == .off ? 0.1 : 0.16), in: Capsule())
        .fixedSize()
    }
}

/// Secondary actions of a row; a right click on the row can offer the same items.
struct SettingsMoreMenu<Content: View>: View {
    @ViewBuilder var content: () -> Content

    var body: some View {
        Menu { content() } label: { Image(systemName: "ellipsis").frame(width: 28, height: 25).nativeHoverSurface() }
            .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize().accessibilityLabel(L10n.text("Действия")).help(L10n.text("Действия"))
    }
}

/// The explanation under a group of settings, in place of paragraphs between its controls.
struct SettingsFooter: View {
    let text: String
    init(_ text: String) { self.text = text }
    var body: some View { Text(text).font(.system(size: 12)).foregroundStyle(.secondary).lineSpacing(2).fixedSize(horizontal: false, vertical: true).padding(.top, 3) }
}

/// A message under a group of settings: an error in orange, anything else quietly.
struct SettingsNotice: View {
    let text: String
    var failed = true

    var body: some View {
        Label(text, systemImage: failed ? "exclamationmark.circle" : "checkmark.circle")
            .font(.system(size: 12)).lineSpacing(2).foregroundStyle(failed ? Color.orange : PanelDesign.tint).textSelection(.enabled)
    }
}

/// Give the description room to wrap. Move controls under it only when their
/// natural width would leave too little room for the label.
struct SettingsPairLayout: Layout {
    var textWidth: CGFloat = 186
    var spacing: CGFloat = 10

    private func sizes(width: CGFloat?, _ views: Subviews) -> (CGSize, CGSize, Bool, CGFloat) {
        let ideal = views[1].sizeThatFits(.unspecified)
        let full = width.flatMap { $0.isFinite ? $0 : nil } ?? (views[0].sizeThatFits(.unspecified).width + spacing + ideal.width)
        let stack = ideal.width > 0 && full < textWidth + spacing + ideal.width
        let labelWidth = stack || ideal.width == 0 ? full : full - ideal.width - spacing
        let label = views[0].sizeThatFits(.init(width: max(0, labelWidth), height: nil))
        let controls = stack ? views[1].sizeThatFits(.init(width: full, height: nil)) : ideal
        return (label, controls, stack, full)
    }

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        guard subviews.count == 2 else { return .zero }
        let (label, controls, stack, width) = sizes(width: proposal.width, subviews)
        return CGSize(width: width, height: stack ? label.height + spacing + controls.height : max(label.height, controls.height))
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        guard subviews.count == 2 else { return }
        let (label, controls, stack, _) = sizes(width: bounds.width, subviews)
        subviews[0].place(at: .init(x: bounds.minX, y: stack ? bounds.minY : bounds.midY - label.height / 2),
                          anchor: .topLeading, proposal: ProposedViewSize(label))
        subviews[1].place(at: .init(x: stack ? bounds.minX : bounds.maxX - controls.width,
                                    y: stack ? bounds.maxY - controls.height : bounds.midY - controls.height / 2),
                          anchor: .topLeading, proposal: ProposedViewSize(controls))
    }
}
