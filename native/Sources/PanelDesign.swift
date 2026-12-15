import SwiftUI

/// Shared controls for inspector panels and floating sheets. System colors
/// keep labels legible in light/dark and increased-contrast appearances.
enum PanelDesign {
    static let radius: CGFloat = 13
    static let tint = Color(nsColor: NSColor(name: nil) { appearance in
        appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
            ? NSColor(srgbRed: 0.45, green: 0.86, blue: 0.80, alpha: 1)
            : NSColor(srgbRed: 0.025, green: 0.405, blue: 0.38, alpha: 1)
    })
    static let fill = Color.primary.opacity(0.04)
    static let border = Color.primary.opacity(0.085)
}

struct PanelIcon: View {
    let name: String
    var size: CGFloat = 32
    var tint = PanelDesign.tint
    var body: some View {
        Image(systemName: name).font(.system(size: size * 0.46, weight: .medium))
            .foregroundStyle(tint).frame(width: size, height: size)
            .background(tint.opacity(0.11), in: RoundedRectangle(cornerRadius: size * 0.29))
            .accessibilityHidden(true)
    }
}

struct PanelActionStyle: ButtonStyle {
    var prominent = false
    var destructive = false
    @Environment(\.isEnabled) private var enabled
    @Environment(\.accessibilityDifferentiateWithoutColor) private var differentiate
    @State private var hover = false
    func makeBody(configuration: Configuration) -> some View {
        let shape = RoundedRectangle(cornerRadius: 9, style: .continuous)
        let active = enabled && hover
        let color: Color = destructive || configuration.role == .destructive ? .red : NativeTheme.accent
        return configuration.label.font(.system(size: 13, weight: prominent ? .semibold : .medium))
            .padding(.horizontal, 12).padding(.vertical, 7).frame(minHeight: 32)
            .foregroundStyle(prominent ? NativeTheme.canvas : color)
            .background(prominent ? color.opacity(active ? 0.83 : 1) : color.opacity(active ? 0.115 : 0.055), in: shape)
            .overlay(shape.strokeBorder(color.opacity(differentiate ? 0.4 : active ? 0.18 : 0.075)))
            .contentShape(shape).opacity(enabled ? configuration.isPressed ? 0.65 : 1 : 0.4)
            .nativeButtonPointer()
            .onHover { hover = $0 }
    }
}

extension View {
    func panelToolbar() -> some View {
        self.buttonStyle(.nativeHover(minSize: 27)).font(.system(size: 13))
            .padding(.horizontal, 11).padding(.vertical, 8)
            .workspacePanelHeader()
    }

    func panelField(focused: Bool) -> some View {
        let shape = RoundedRectangle(cornerRadius: 9, style: .continuous)
        return self.font(.system(size: 13)).padding(.horizontal, 10).frame(height: 33)
            .background(PanelDesign.fill, in: shape)
            .overlay(shape.strokeBorder(focused ? PanelDesign.tint.opacity(0.8) : PanelDesign.border).allowsHitTesting(false))
            .contentShape(shape)
    }

    func panelCard(padding: CGFloat = 14) -> some View {
        let shape = RoundedRectangle(cornerRadius: PanelDesign.radius, style: .continuous)
        return self.padding(padding).background(PanelDesign.fill, in: shape)
            .overlay(shape.strokeBorder(PanelDesign.border).allowsHitTesting(false))
    }
}

/// Reusable titles retain hierarchy when panels move between the chat and a small companion.
struct PanelHeading: View {
    let title: String
    let symbol: String
    var subtitle = ""
    var compact = false
    var color = PanelDesign.tint
    var body: some View {
        HStack(alignment: .center, spacing: compact ? 10 : 13) {
            PanelIcon(name: symbol, size: compact ? 33 : 42, tint: color)
            VStack(alignment: .leading, spacing: 4) {
                Text(title).font(.system(size: compact ? 17 : 21, weight: .semibold))
                    .fixedSize(horizontal: false, vertical: true).accessibilityAddTraits(.isHeader)
                if !subtitle.isEmpty {
                    Text(subtitle).font(.system(size: 13)).foregroundStyle(.secondary)
                        .lineSpacing(2).fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }
}

struct PanelSearch: View {
    let prompt: String
    @Binding var query: String
    @FocusState private var focused: Bool
    var body: some View {
        HStack(spacing: 7) {
            Image(systemName: "magnifyingglass").foregroundStyle(focused ? PanelDesign.tint : .secondary)
                .accessibilityHidden(true)
            TextField(prompt, text: $query).textFieldStyle(.plain).focused($focused)
                .accessibilityLabel(prompt)
                .onExitCommand {
                    if query.isEmpty { focused = false } else { query = "" }
                }
            if !query.isEmpty {
                Button { query = ""; focused = true } label: {
                    Image(systemName: "xmark.circle.fill").foregroundStyle(.secondary)
                }.buttonStyle(.nativeHover(minSize: 20))
                    .accessibilityLabel(L10n.pick("Очистить поиск", "Clear search"))
            }
        }
        .panelField(focused: focused).onTapGesture { focused = true }
    }
}

/// A row of actions may need two or more lines at a companion's narrowest width.
/// Measure and wrap the original views, keeping their identity and keyboard focus.
struct PanelWrap: Layout {
    var spacing: CGFloat = 8
    var trailing = false

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let rows = lines(proposal.width, subviews)
        let width = rows.map(\.width).max() ?? 0
        let height = rows.map(\.height).reduce(0, +) + CGFloat(max(0, rows.count - 1)) * spacing
        return CGSize(width: trailing ? proposal.width.flatMap { $0.isFinite ? $0 : nil } ?? width : width, height: height)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var y = bounds.minY
        for row in lines(bounds.width, subviews) {
            var x = trailing ? bounds.maxX - row.width : bounds.minX
            for (index, size) in row.items {
                subviews[index].place(at: CGPoint(x: x, y: y + (row.height - size.height) / 2),
                                      anchor: .topLeading, proposal: ProposedViewSize(size))
                x += size.width + spacing
            }
            y += row.height + spacing
        }
    }

    private struct Row {
        var items: [(Int, CGSize)] = []
        var width: CGFloat = 0
        var height: CGFloat = 0
    }

    private func lines(_ width: CGFloat?, _ subviews: Subviews) -> [Row] {
        var rows: [Row] = []
        var row = Row()
        let limit = max(0, width ?? .infinity)
        for (i, view) in subviews.enumerated() {
            var size = view.sizeThatFits(.unspecified)
            if size.width > limit { size = view.sizeThatFits(ProposedViewSize(width: limit, height: nil)) }
            if !row.items.isEmpty, row.width + spacing + size.width > limit + 0.5 {
                rows.append(row); row = Row()
            }
            row.width += (row.items.isEmpty ? 0 : spacing) + size.width
            row.height = max(row.height, size.height)
            row.items.append((i, size))
        }
        if !row.items.isEmpty { rows.append(row) }
        return rows
    }
}

/// Inline pages already have a back button and an Escape handler in their owner.
struct PanelDismissButton: View {
    @Environment(\.workspaceInline) private var inline
    let close: () -> Void
    var body: some View {
        if !inline {
            Button(action: close) {
                Image(systemName: "xmark").font(.system(size: 12, weight: .medium))
            }.buttonStyle(.nativeHover).accessibilityLabel(L10n.text("Закрыть")).help(L10n.text("Закрыть"))
        }
    }
}


/// Keep the preview and the destination visible. Paths and checksums are details.
struct AttachmentHeading: View {
    let name: String
    let symbol: String
    let summary: String
    let path: String
    let sha: String
    @State private var details = false

    var body: some View {
        VStack(alignment: .leading, spacing: 7) {
            HStack(spacing: 11) {
                PanelIcon(name: symbol, size: 36)
                VStack(alignment: .leading, spacing: 3) {
                    Text(verbatim: name).font(.system(size: 15, weight: .semibold)).lineLimit(1)
                        .truncationMode(.middle).help(name).accessibilityAddTraits(.isHeader)
                    Text(verbatim: summary).font(.caption).foregroundStyle(.secondary).lineLimit(2)
                }
                Spacer(minLength: 0)
                Button { details.toggle() } label: {
                    Image(systemName: details ? "info.circle.fill" : "info.circle")
                        .foregroundStyle(details ? PanelDesign.tint : .secondary)
                }.buttonStyle(.nativeHover)
                    .help(L10n.pick("Расположение и контрольная сумма", "Location and checksum"))
                    .accessibilityLabel(L10n.pick("Сведения о файле", "File details"))
            }
            if details {
                VStack(alignment: .leading, spacing: 5) {
                    Text(verbatim: path).lineLimit(3).truncationMode(.middle).help(path)
                    Text(verbatim: "SHA-256  " + sha).font(.system(size: 11, design: .monospaced))
                }.font(.caption).foregroundStyle(.secondary).textSelection(.enabled).panelCard(padding: 10)
            }
        }
    }
}
