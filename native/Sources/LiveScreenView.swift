import SwiftUI

/// Use the image's precise letterboxed rect for both the selection overlay
/// and the pixels handed to the encoder. Outside pixels never leave the app.
private struct LiveRegionPreview: View {
    @ObservedObject var preview: LiveScreenImage
    @Binding var crop: CGRect?
    let selectable: Bool
    @State private var drawing: CGRect?

    var body: some View {
        GeometryReader { area in
            if let image = preview.frame {
                let rect = LiveCrop.fitted(CGSize(width: image.width, height: image.height), in: area.size)
                ZStack(alignment: .topLeading) {
                    Color.black.opacity(0.32)
                    Image(decorative: image, scale: 1, orientation: .up)
                        .resizable().interpolation(.high)
                        .frame(width: rect.width, height: rect.height)
                        .offset(x: rect.minX, y: rect.minY)
                    if selectable, let selected = drawing ?? crop {
                        let target = CGRect(x: rect.minX + selected.minX * rect.width, y: rect.minY + selected.minY * rect.height,
                                            width: selected.width * rect.width, height: selected.height * rect.height)
                        Path { path in path.addRect(rect); path.addRect(target) }
                            .fill(.black.opacity(0.54), style: FillStyle(eoFill: true))
                        Rectangle().stroke(Color.mint, lineWidth: 2)
                            .frame(width: target.width, height: target.height)
                            .offset(x: target.minX, y: target.minY)
                    }
                }
                .contentShape(Rectangle())
                .gesture(DragGesture(minimumDistance: 3).onChanged { drag in
                    drawing = LiveCrop.selection(drag.startLocation, drag.location, in: rect)
                }.onEnded { drag in
                    defer { drawing = nil }
                    if selectable, let region = LiveCrop.selection(drag.startLocation, drag.location, in: rect) {
                        crop = region
                    }
                }, including: selectable ? .gesture : .none)
            }
        }
        .accessibilityLabel(L10n.pick("Предпросмотр экрана", "Screen preview"))
        .clipShape(RoundedRectangle(cornerRadius: 11))
        .overlay { RoundedRectangle(cornerRadius: 11).strokeBorder(.white.opacity(0.16)) }
    }
}

struct LiveScreenCard: View {
    @ObservedObject var screen: LiveScreenShare

    private var label: String {
        switch screen.stage {
        case .live: return L10n.pick("Идёт показ", "Sharing live")
        case .starting: return L10n.pick("Подключаю показ", "Connecting video")
        case .choosing: return L10n.pick("Выберите окно или экран", "Choose a window or display")
        default: return L10n.pick("Только на этом Mac", "Only on this Mac")
        }
    }

    var body: some View {
        VStack(spacing: 8) {
            HStack(spacing: 6) {
                Circle().fill(screen.sharing ? Color.orange : Color.mint).frame(width: 7, height: 7)
                Text(label).fontWeight(.semibold).lineLimit(1).minimumScaleFactor(0.75)
                Spacer(minLength: 2)
                if screen.stage == .preview && screen.crop != nil {
                    Button(L10n.pick("Сбросить область", "Reset selection")) { screen.crop = nil }
                        .foregroundStyle(.mint).buttonStyle(.plain)
                } else if screen.stage != .choosing {
                    Text(screen.sourceTitle).foregroundStyle(.white.opacity(0.7))
                }
            }.font(.system(size: 12))
            if screen.stage == .choosing {
                Spacer(minLength: 3)
                ProgressView().controlSize(.small)
                Spacer(minLength: 3)
            } else {
                LiveRegionPreview(preview: screen.preview, crop: $screen.crop, selectable: screen.stage == .preview)
            }
            HStack(spacing: 10) {
                if screen.stage == .preview {
                    Text(screen.crop == nil ? L10n.pick("Можно выделить область мышью", "Drag to share a region")
                                            : L10n.pick("Только выделенная часть", "Selection only"))
                        .font(.system(size: 11.5)).foregroundStyle(.white.opacity(0.76)).lineLimit(2)
                    Spacer(minLength: 0)
                    Button(action: screen.confirm) {
                        Label(L10n.pick("Показать", "Share"), systemImage: "eye.fill")
                            .padding(.horizontal, 14).frame(height: 31)
                            .background(Color.mint, in: Capsule()).foregroundStyle(.black)
                    }.buttonStyle(.plain).accessibilityIdentifier("voice.screen.confirm")
                } else {
                    Button { screen.end() } label: {
                        Label(screen.actionLabel, systemImage: screen.sharing ? "stop.fill" : "xmark")
                            .foregroundStyle(screen.sharing ? Color.orange : .white)
                            .padding(.horizontal, 14).frame(height: 31)
                            .background(.white.opacity(0.09), in: Capsule())
                    }.buttonStyle(.plain)
                }
            }.font(.system(size: 13, weight: .medium)).lineLimit(1).minimumScaleFactor(0.78)
        }
        .padding(.vertical, 12).frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

/// Never hide the stop control behind hover, including when the call is folded.
struct LiveScreenStopBadge: View {
    @ObservedObject var screen: LiveScreenShare
    var body: some View {
        if screen.sharing {
            Button { screen.end() } label: {
                Image(systemName: "stop.fill").font(.system(size: 12, weight: .bold))
                    .foregroundStyle(.black).frame(width: 30, height: 30)
                    .background(Color.orange, in: Circle()).overlay(Circle().stroke(.white.opacity(0.65)))
                    .shadow(color: .orange.opacity(0.35), radius: 5)
                    .contentShape(Circle())
            }.buttonStyle(.plain).help(screen.actionLabel).accessibilityLabel(screen.actionLabel)
                .accessibilityIdentifier("voice.screen.stop")
        }
    }
}
