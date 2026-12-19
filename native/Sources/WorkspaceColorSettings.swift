import SwiftUI

struct WorkspaceColorSettings: View {
    private static let options = WorkspacePalette.choices.map { WorkspacePalette($0) }
    private var selected: WorkspacePalette { WorkspacePalette.current }

    var body: some View {
        Section {
            VStack(alignment: .leading, spacing: 13) {
                HStack(spacing: 9) {
                    CubeEmblem().frame(width: 33, height: 38)
                    PulseAvatar(size: 38)
                    Text(selected.title).font(.body.weight(.medium)).lineLimit(2).minimumScaleFactor(0.8)
                    Spacer(minLength: 1)
                    Button { InterfaceColors.shared.choose(nil) } label: {
                        Label(L10n.pick("Сбросить", "Reset"), systemImage: "arrow.counterclockwise")
                    }
                    .disabled(selected.degrees == nil).accessibilityIdentifier("appearance.resetHue")
                }
                LazyVGrid(columns: Array(repeating: .init(.flexible(minimum: 14), spacing: 3), count: Self.options.count)) {
                    ForEach(Self.options.indices, id: \.self) { index in
                        let option = Self.options[index]
                        let active = option.degrees == selected.degrees
                        Button { InterfaceColors.shared.choose(option.degrees) } label: {
                            ZStack {
                                Circle().fill(LinearGradient(colors: [option.swatch, Color(nsColor: option.dark)],
                                                            startPoint: .bottomLeading, endPoint: .topTrailing)).padding(4)
                                if active {
                                    Circle().strokeBorder(option.tint, lineWidth: 2)
                                    Image(systemName: "checkmark").font(.system(size: 12, weight: .heavy))
                                        .foregroundStyle(.black).shadow(color: .white.opacity(0.35), radius: 1)
                                }
                            }.aspectRatio(1, contentMode: .fit).frame(maxWidth: 36, maxHeight: 36)
                                .frame(maxWidth: .infinity).contentShape(Rectangle())
                        }
                        .buttonStyle(.plain).nativeButtonPointer().help(option.title)
                        .accessibilityLabel(option.title).accessibilityAddTraits(active ? .isSelected : [])
                        .accessibilityIdentifier("appearance.hue.\(option.degrees ?? -1)")
                    }
                }
                HueSpectrum(hue: selected.degrees ?? WorkspacePalette.originalHue)
            }
            .padding(.vertical, 5).frame(maxWidth: 510, alignment: .leading)
        } header: {
            Text(L10n.pick("Цвет интерфейса", "Interface color"))
        } footer: {
            SettingsFooter(L10n.pick("Выберите цвет или передвиньте ползунок. Оформление окон, кубика и аватара меняется сразу.",
                                     "Pick a color or drag the slider. Windows, the cube and the avatar change together."))
        }
    }
}

private struct HueSpectrum: View {
    let hue: Int
    private static let spectrum = LinearGradient(colors: stride(from: 0, through: 360, by: 30).map {
        Color(nsColor: WorkspacePalette.rgb($0, floor: 0.22, peak: 0.96))
    }, startPoint: .leading, endPoint: .trailing)

    var body: some View {
        GeometryReader { geo in
            let length = max(1, geo.size.width - 18)
            ZStack(alignment: .leading) {
                Capsule().fill(Self.spectrum).frame(height: 9).padding(.horizontal, 7)
                Circle().fill(Color(nsColor: WorkspacePalette.rgb(hue, floor: 0.22, peak: 0.96)))
                    .overlay(Circle().strokeBorder(.white, lineWidth: 2.5))
                    .frame(width: 18, height: 18).shadow(color: .black.opacity(0.4), radius: 1.6, y: 1)
                    .offset(x: length * CGFloat(hue)/359)
            }
            .frame(height: geo.size.height).contentShape(Rectangle())
            .gesture(DragGesture(minimumDistance: 0).onChanged { gesture in
                let position = min(1, max(0, (gesture.location.x-9) / length))
                InterfaceColors.shared.choose(Int((position * 359).rounded()))
            })
        }
        .frame(height: 25).focusable()
        .onKeyPress(.leftArrow) { step(-1); return .handled }
        .onKeyPress(.rightArrow) { step(1); return .handled }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(L10n.pick("Оттенок интерфейса", "Interface hue"))
        .accessibilityValue("\(hue)°").accessibilityIdentifier("appearance.hueSlider")
        .accessibilityAdjustableAction { direction in step(direction == .increment ? 1 : -1) }
    }

    private func step(_ delta: Int) { InterfaceColors.shared.choose(max(0, min(359, hue + delta))) }
}
