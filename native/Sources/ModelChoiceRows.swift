import SwiftUI

/// The provider decides what is available. The meter is relative to the levels in this catalog.
struct ModelEffortChoices: View {
    let levels: [String]
    let selected: String
    var defaultTitle: String?
    let choose: (String) -> Void

    static func hint(_ level: String) -> String {
        switch level {
        case "none": return L10n.pick("Короткие прямые ответы", "Short, direct replies")
        case "minimal": return L10n.pick("Простые вопросы", "Simple questions")
        case "low": return L10n.pick("Быстрые повседневные задачи", "Quick everyday tasks")
        case "medium": return L10n.pick("Баланс скорости и глубины", "A balance of speed and depth")
        case "high": return L10n.pick("Задачи в несколько шагов", "Multi-step tasks")
        case "xhigh": return L10n.pick("Сложный анализ и отладка", "In-depth analysis and debugging")
        case "max": return L10n.pick("Особенно сложные задачи", "Especially demanding work")
        case "ultra": return L10n.pick("Глубокий анализ с делегированием", "Deep analysis with delegation")
        case "persistent": return L10n.pick("Для длительных задач", "For long-running tasks")
        default: return ""
        }
    }

    var body: some View {
        VStack(spacing: 3) {
            ModelChoiceRow(title: L10n.text("Автоматически"), detail: defaultTitle ?? L10n.pick("По выбору модели", "Use the model default"),
                           selected: selected.isEmpty, symbol: "wand.and.stars") { choose("") }
            ForEach(levels, id: \.self) { level in
                ModelChoiceRow(title: ClaudeSelection.effortTitle(level), detail: Self.hint(level),
                               selected: selected == level, symbol: level == "persistent" ? "infinity" : nil,
                               rank: level == "persistent" ? nil : levels.firstIndex(of: level),
                               count: levels.filter { $0 != "persistent" }.count,
                               highlight: level == "persistent" ? NativeTheme.persistentEffort : nil) {
                    choose(level)
                }
            }
            if !selected.isEmpty && !levels.contains(selected) {
                SettingsNotice(text: L10n.text("Выбранное усилие сейчас недоступно")).padding(7)
            } else if levels.isEmpty {
                Text(L10n.pick("В каталоге нет уровней усилия для этой модели.", "No effort levels are listed for this model."))
                    .font(.callout).foregroundStyle(.secondary).padding(8)
            }
        }
    }
}

struct ModelChoiceRow: View {
    let title: String
    var detail: String? = nil
    var selected: Bool
    var symbol: String? = nil
    var rank: Int? = nil
    var count = 0
    var acceptsImages = false
    var acceptsAudio = false
    var highlight: Color? = nil
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 10) {
                if let rank {
                    HStack(alignment: .bottom, spacing: 2) {
                        ForEach(0..<count, id: \.self) { i in
                            Capsule().fill(i <= rank ? (selected ? PanelDesign.tint : NativeTheme.accent.opacity(0.65)) : .primary.opacity(0.13))
                                .frame(width: 3, height: 5 + CGFloat(i) * 2)
                        }
                    }.frame(width: 35, height: 20).accessibilityHidden(true)
                } else if let symbol {
                    Image(systemName: symbol).foregroundStyle(highlight ?? (selected ? PanelDesign.tint : .secondary))
                        .frame(width: 35, height: 20).accessibilityHidden(true)
                }
                VStack(alignment: .leading, spacing: 3) {
                    Text(title).foregroundStyle(highlight ?? .primary).font(.system(size: 13, weight: selected ? .semibold : .regular)).lineLimit(2).truncationMode(.middle)
                    if let detail, !detail.isEmpty {
                        Text(detail).font(.system(size: 11.5)).foregroundStyle(.secondary)
                            .lineLimit(3).fixedSize(horizontal: false, vertical: true)
                    }
                }.multilineTextAlignment(.leading)
                Spacer(minLength: 2)
                HStack(spacing: 7) {
                    if acceptsImages {
                        Image(systemName: "photo").help(L10n.pick("Принимает изображения", "Supports images"))
                            .accessibilityLabel(L10n.pick("Изображения", "Images"))
                    }
                    if acceptsAudio {
                        Image(systemName: "waveform").help(L10n.pick("Принимает звук", "Supports audio"))
                            .accessibilityLabel(L10n.pick("Аудио", "Audio"))
                    }
                }.font(.system(size: 12, weight: .medium)).foregroundStyle(.secondary)
                Image(systemName: "checkmark.circle.fill").font(.system(size: 15))
                    .foregroundStyle(highlight ?? PanelDesign.tint).opacity(selected ? 1 : 0).accessibilityHidden(true)
            }.padding(.horizontal, 10).padding(.vertical, 7)
                .frame(maxWidth: .infinity, minHeight: 34, alignment: .leading)
                .background(selected ? (highlight ?? PanelDesign.tint).opacity(0.11) : .clear, in: RoundedRectangle(cornerRadius: 9))
                .contentShape(Rectangle())
        }.buttonStyle(.nativeHover).accessibilityAddTraits(selected ? .isSelected : [])
    }
}

struct ModelTabs: View {
    @Binding var effort: Bool
    var body: some View {
        HStack(spacing: 3) {
            tab(L10n.text("Модель"), icon: "sparkles", selected: false)
            tab(L10n.text("Усилие"), icon: "slider.horizontal.3", selected: true)
        }.padding(3).background(PanelDesign.fill, in: RoundedRectangle(cornerRadius: 11))
    }
    private func tab(_ title: String, icon: String, selected: Bool) -> some View {
        let current = effort == selected
        return Button { effort = selected } label: {
            Label(title, systemImage: icon).font(.system(size: 12, weight: .medium))
                .frame(maxWidth: .infinity, minHeight: 31)
                .foregroundStyle(current ? NativeTheme.accent : .secondary)
                .background(current ? NativeTheme.canvas : .clear, in: RoundedRectangle(cornerRadius: 8))
                .contentShape(Rectangle())
        }.buttonStyle(.nativeHover).accessibilityAddTraits(current ? .isSelected : [])
    }
}
