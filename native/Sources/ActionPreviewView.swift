import SwiftUI

/// Kept outside the transcript's scrolling content so the Stop / correction
/// controls and the current observation remain available even in a long chat.
struct ActionPreviewView: View {
    @ObservedObject var preview: ActionPreview
    let available: CGSize
    let reveal: (UUID) -> Void
    @State private var expanded = false
    @State private var folded = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private var toggleTitle: String {
        expanded ? L10n.pick("Уменьшить кадр", "Shrink preview") : L10n.pick("Увеличить кадр", "Enlarge preview")
    }

    var body: some View {
        if let item = preview.item {
            let width = max(1, min(expanded && !folded ? NativeTheme.columnWidth : 344, available.width))
            let height = max(1, min(width * 0.64, available.height * (expanded ? 0.50 : 0.26)))
            VStack(spacing: 0) {
                HStack(spacing: 5) {
                    Image(systemName: item.isBrowser ? "globe" : "macwindow")
                        .font(.system(size: 13, weight: .medium)).foregroundStyle(.secondary)
                        .frame(width: 18)
                    Text(item.title).font(.system(size: 12, weight: .semibold))
                        .lineLimit(1).truncationMode(.middle)
                    if width > 272 {
                        Text(item.failed ? L10n.pick("Ошибка", "Failed") : item.action.title)
                            .font(.system(size: 11)).foregroundStyle(item.failed ? Color.orange : Color.secondary)
                            .lineLimit(1).fixedSize()
                    }
                    Spacer(minLength: 0)
                    if case .browser(let id) = item.source {
                        control("arrow.up.forward.square", L10n.pick("Открыть вкладку", "Open tab")) { reveal(id) }
                    }
                    if !folded, item.frame != nil {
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
                if !folded, let frame = item.frame {
                    Button { expanded.toggle() } label: {
                        ActionPreviewImage(frame: frame, marker: item.marker, token: item.id)
                            .frame(width: width - min(10, width), height: height)
                            .background(Color.black.opacity(0.13))
                            .clipShape(RoundedRectangle(cornerRadius: 9, style: .continuous))
                            .contentShape(Rectangle())
                    }.buttonStyle(.plain).help(toggleTitle)
                        .accessibilityLabel(toggleTitle + " · " + item.title + " · " + item.action.title)
                        .padding(.bottom, 5)
                } else if !folded {
                    HStack(spacing: 6) {
                        Image(systemName: item.waiting ? "ellipsis" : "photo")
                        Text(item.waiting ? L10n.pick("Жду кадр…", "Waiting for a frame…") :
                                L10n.pick("Кадр недоступен", "No frame available"))
                    }.foregroundStyle(.secondary).font(.caption).padding(.bottom, 9)
                }
            }
            .frame(width: width)
            .background(NativeTheme.composer, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(Color.primary.opacity(0.10)))
            .shadow(color: Color.black.opacity(0.10), radius: 8, y: 3)
            .animation(reduceMotion ? nil : .easeInOut(duration: 0.16), value: folded)
            .animation(reduceMotion ? nil : .easeInOut(duration: 0.18), value: expanded)
            .frame(maxWidth: NativeTheme.columnWidth, alignment: .trailing)
            .padding(.top, 5)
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
