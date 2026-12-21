import SwiftUI

/// Size only the card. Its position is a fraction of the free space so it
/// stays inside the transcript when the pane, composer or frame size changes.
struct ActionPreviewLayout {
    let width: CGFloat
    let height: CGFloat
    let pictureHeight: CGFloat
    let travel: CGSize

    init(available: CGSize, image: CGSize?, expanded: Bool, folded: Bool) {
        let large = expanded && !folded
        let compact = available.width < 400
        let minimum: CGFloat = compact ? 164 : 188
        let smallWidth = compact ? min(212, available.width * 0.55) : min(344, available.width * 0.43)
        let maxWidth = min(available.width, large ? NativeTheme.columnWidth : max(minimum, smallWidth))
        let maxHeight = max(0, available.height - 39)
        let limit = min(maxHeight, available.height * (large ? 0.72 : 0.32))
        if !folded, let image, limit >= 50 {
            let ratio = image.width / max(1, image.height)
            width = max(1, min(maxWidth, max(minimum, (limit * ratio).rounded(.down) + 10)))
            pictureHeight = min(limit, max(1, (width - 10) / max(0.01, ratio))).rounded(.down)
            height = 39 + pictureHeight
        } else {
            width = max(1, min(maxWidth, 250))
            pictureHeight = 0
            height = !folded && image == nil && available.height >= 60 ? 60 : 34
        }
        travel = CGSize(width: max(0, available.width - width), height: max(0, available.height - height))
    }

    func position(_ anchor: CGPoint, drag: CGSize) -> CGPoint {
        func axis(_ fraction: CGFloat, _ distance: CGFloat, _ extent: CGFloat) -> CGFloat {
            extent > 0 ? min(1, max(0, fraction + distance / extent)) : fraction
        }
        return CGPoint(x: axis(anchor.x, drag.width, travel.width), y: axis(anchor.y, drag.height, travel.height))
    }
}

/// A single hit target over the scroll view. The rest of the transcript
/// retains its full viewport and continues to receive selection and scrolling.
struct ActionPreviewView: View {
    @ObservedObject var preview: ActionPreview
    let available: CGSize
    let preferBottom: Bool
    let reveal: (UUID) -> Void
    @State private var expanded = false
    @State private var folded = false
    @State private var movedAnchor: CGPoint?
    @GestureState private var drag: CGSize = .zero
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private var toggleTitle: String {
        expanded ? L10n.pick("Уменьшить кадр", "Shrink preview") : L10n.pick("Увеличить кадр", "Enlarge preview")
    }

    var body: some View {
        if let item = preview.item, available.width >= 164, available.height >= 34 {
            let layout = ActionPreviewLayout(available: available, image: item.frame.map {
                CGSize(width: $0.image.width, height: $0.image.height)
            }, expanded: expanded, folded: folded)
            let anchor = movedAnchor ?? CGPoint(x: 1, y: preferBottom ? 1 : 0)
            let position = layout.position(anchor, drag: drag)
            VStack(spacing: 0) {
                HStack(spacing: 5) {
                    HStack(spacing: 5) {
                        if layout.width >= 212 || !item.isBrowser {
                            Image(systemName: item.isBrowser ? "globe" : "macwindow")
                                .font(.system(size: 13, weight: .medium)).foregroundStyle(.secondary)
                                .frame(width: 18)
                        }
                        Text(item.title).font(.system(size: 12, weight: .semibold))
                            .lineLimit(1).truncationMode(.middle)
                        if layout.width > 314 {
                            Text(item.failed ? L10n.pick("Ошибка", "Failed") : item.action.title)
                                .font(.system(size: 11)).foregroundStyle(item.failed ? Color.orange : Color.secondary)
                                .lineLimit(1).fixedSize()
                        }
                        Spacer(minLength: 0)
                    }
                    .frame(height: 34).contentShape(Rectangle())
                    .gesture(DragGesture(minimumDistance: 3, coordinateSpace: .global)
                        .updating($drag) { value, delta, _ in delta = value.translation }
                        .onEnded { movedAnchor = layout.position(anchor, drag: $0.translation) })
                    .help(L10n.pick("Перетащите за заголовок, чтобы переместить кадр", "Drag the title to move the preview"))
                    if case .browser(let id) = item.source {
                        control("arrow.up.forward.square", L10n.pick("Открыть вкладку", "Open tab")) { reveal(id) }
                    }
                    if layout.pictureHeight > 0 {
                        control(expanded ? "arrow.down.right.and.arrow.up.left" : "arrow.up.left.and.arrow.down.right", toggleTitle) {
                            expanded.toggle()
                        }
                    }
                    control(folded ? "chevron.up" : "chevron.down",
                            folded ? L10n.pick("Показать кадр", "Show preview") : L10n.pick("Свернуть просмотр", "Collapse preview")) {
                        folded.toggle()
                    }
                }
                .padding(.leading, 10).padding(.trailing, 5).frame(height: 34)
                .help(L10n.pick("Последний кадр этой задачи. Не сохраняется в истории.",
                                "Latest snapshot for this task. Not saved in chat history."))
                if layout.pictureHeight > 0, let frame = item.frame {
                    Button { expanded.toggle() } label: {
                        ActionPreviewImage(frame: frame, marker: item.marker, token: item.id)
                            .frame(width: layout.width - 10, height: layout.pictureHeight)
                            .background(Color.black.opacity(0.13))
                            .clipShape(RoundedRectangle(cornerRadius: 9, style: .continuous))
                            .contentShape(Rectangle())
                    }.buttonStyle(.plain).help(toggleTitle)
                        .accessibilityLabel(toggleTitle + " · " + item.title + " · " + item.action.title)
                        .padding(.bottom, 5)
                } else if layout.height > 34 {
                    HStack(spacing: 6) {
                        Image(systemName: item.waiting ? "ellipsis" : "photo")
                        Text(item.waiting ? L10n.pick("Жду кадр…", "Waiting for a frame…") :
                                L10n.pick("Кадр недоступен", "No frame available"))
                    }.foregroundStyle(.secondary).font(.caption).padding(.bottom, 9)
                }
            }
            .frame(width: layout.width, height: layout.height)
            .background(NativeTheme.composer, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(Color.primary.opacity(0.10)))
            .shadow(color: Color.black.opacity(0.10), radius: 8, y: 3)
            .animation(reduceMotion ? nil : .easeInOut(duration: 0.16), value: folded)
            .animation(reduceMotion ? nil : .easeInOut(duration: 0.18), value: expanded)
            .offset(x: (position.x - 1) * layout.travel.width, y: position.y * layout.travel.height)
        }
    }

    private func control(_ icon: String, _ help: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: icon).font(.system(size: 12, weight: .medium))
                .foregroundStyle(.secondary).frame(width: 25, height: 25).contentShape(Rectangle())
        }.buttonStyle(.nativeHover).help(help).accessibilityLabel(help)
    }
}

struct ActionPreviewImage: View {
    let frame: ActionPreview.Frame
    let marker: CGPoint?
    let token: UUID

    static func fitted(image: CGSize, in size: CGSize) -> CGRect {
        let scale = min(size.width / max(1, image.width), size.height / max(1, image.height))
        let w = image.width * scale, h = image.height * scale
        return CGRect(x: (size.width - w) / 2, y: (size.height - h) / 2, width: w, height: h)
    }

    var body: some View {
        GeometryReader { box in
            let rect = Self.fitted(image: CGSize(width: frame.image.width, height: frame.image.height), in: box.size)
            Image(decorative: frame.image, scale: 1).resizable().interpolation(.high)
                .frame(width: rect.width, height: rect.height).position(x: rect.midX, y: rect.midY)
            if let point = marker {
                ActionPreviewPulse().id(token).position(x: rect.minX + rect.width * point.x,
                                                       y: rect.minY + rect.height * point.y)
            }
        }.allowsHitTesting(false)
    }
}

private struct ActionPreviewPulse: View {
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var pulsed = false
    @State private var faded = false
    var body: some View {
        ZStack {
            Circle().stroke(.cyan.opacity(pulsed ? 0 : 0.95), lineWidth: 2).frame(width: 30, height: 30)
                .scaleEffect(pulsed ? 1.35 : 0.5)
            Circle().stroke(.white, lineWidth: 4).frame(width: 18, height: 18)
                .overlay(Circle().stroke(.blue, lineWidth: 2)).shadow(color: .black.opacity(0.5), radius: 2)
        }.opacity(faded ? 0 : 1)
            .task {
                if !reduceMotion { withAnimation(.easeOut(duration: 0.8)) { pulsed = true } }
                do { try await Task.sleep(for: .seconds(2)) } catch { return }
                withAnimation(reduceMotion ? nil : .easeOut(duration: 0.25)) { faded = true }
            }
    }
}
