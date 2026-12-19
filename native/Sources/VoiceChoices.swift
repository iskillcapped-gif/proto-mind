import AVFoundation
import SwiftUI

/// Built-in Live IDs only. The choice is fixed when session.start is sent.
/// https://developers.openai.com/api/reference/resources/live/methods/create/
enum LiveSpeaker: String, CaseIterable {
    case marin, cedar, alloy, ash, ballad, coral, echo, sage, shimmer, verse
    case gleam, meridian, cinder, delta, halo, vesper, willow, stone, pearl, quartz, ripple, beacon
    case bossa, tempo, calandria, compas, hornero, luciernaga, destello, nuri, juni, flitz
    case brise, sillage, nira, harema, shida, noeul

    var name: String {
        switch self {
        case .compas: return "Compás"
        case .luciernaga: return "Luciérnaga"
        default: return rawValue.capitalized
        }
    }

    var detail: String {
        // These describe accents, not restrictions on the language of the conversation.
        switch self {
        case .marin: return L10n.pick("По умолчанию", "Default")
        case .gleam, .meridian: return L10n.pick("Северная Америка", "North America")
        case .cinder, .delta: return L10n.pick("Юг США", "Southern US")
        case .halo, .vesper: return L10n.pick("Великобритания", "United Kingdom")
        case .willow, .stone: return L10n.pick("Ирландия", "Ireland")
        case .pearl, .quartz, .ripple: return L10n.pick("Австралия", "Australia")
        case .beacon: return L10n.pick("Филиппины", "Philippines")
        case .bossa, .tempo: return L10n.pick("Бразилия", "Brazil")
        case .calandria, .compas, .hornero: return L10n.pick("Аргентина", "Argentina")
        case .luciernaga, .destello: return L10n.pick("Мексика", "Mexico")
        case .nuri, .juni, .flitz: return L10n.pick("Немецкий", "German")
        case .brise, .sillage: return L10n.pick("Французский", "French")
        case .nira: return L10n.pick("Хинди", "Hindi")
        case .harema, .shida: return L10n.pick("Японский", "Japanese")
        case .noeul: return L10n.pick("Корейский", "Korean")
        default: return "GPT Live 1.2"
        }
    }
}

struct VoiceChoice: Identifiable {
    let id: String
    let name: String
    let detail: String

    static var live: [Self] {
        LiveSpeaker.allCases.map { VoiceChoice(id: $0.rawValue, name: $0.name, detail: $0.detail) }
    }

    @MainActor static func mac(_ voices: [AVSpeechSynthesisVoice], locale: Locale, chosen: String?) -> [Self] {
        var choices = [Self(id: "", name: L10n.pick("Системный", "System default"),
                            detail: AVSpeechSynthesisVoice(language: locale.identifier(.bcp47))?.name ?? locale.identifier(.bcp47))]
        // Some macOS versions expose both compact and super-compact copies of
        // the same voice. Keep the preferred copy, including older selections.
        var seen = Set<String>()
        for v in voices.sorted(by: { a, b in
            if (a.identifier == chosen) != (b.identifier == chosen) { return a.identifier == chosen }
            if a.quality != b.quality { return a.quality.rawValue > b.quality.rawValue }
            return a.identifier < b.identifier
        }) {
            guard seen.insert(v.language + "/" + v.name).inserted else { continue }
            let quality: String
            switch v.quality {
            case .premium: quality = " · Premium"
            case .enhanced: quality = L10n.pick(" · Улучшенный", " · Enhanced")
            default: quality = ""
            }
            let label = v.name.replacingOccurrences(of: #" \((Enhanced|Premium)\)$"#, with: "", options: .regularExpression)
            choices.append(Self(id: v.identifier, name: label, detail: v.language + quality))
        }
        return [choices[0]] + choices.dropFirst().sorted { a, b in
            (a.name + a.detail).localizedStandardCompare(b.name + b.detail) == .orderedAscending
        }
    }
}

/// The picker expands inside Settings, including when hosted in a small side window.
struct VoiceChoicePicker: View {
    let choices: [VoiceChoice]
    let selected: String
    let playing: String?
    var loading = false
    var disabled = false
    var needsAPI: (String) -> Bool = { _ in false }
    let audition: (String) -> Void
    let choose: (String) -> Void
    @State private var expanded = false
    @State private var query = ""

    private var results: [VoiceChoice] {
        let search = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !search.isEmpty else { return choices }
        return choices.filter {
            ($0.name + " " + $0.detail + " " + $0.id).localizedStandardContains(search)
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 11) {
            if let current = choices.first(where: { $0.id == selected }) ?? choices.first {
                HStack(spacing: 8) {
                    Button {
                        expanded.toggle()
                        query = ""
                    } label: {
                        HStack(spacing: 11) {
                            PanelIcon(name: "waveform", size: 34)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(current.name).font(.system(size: 14, weight: .semibold))
                                Text(current.detail).font(.caption).foregroundStyle(.secondary)
                            }
                            Spacer(minLength: 4)
                            Text(L10n.pick("Голос", "Voice")).foregroundStyle(.secondary)
                            Image(systemName: expanded ? "chevron.up" : "chevron.down")
                                .font(.system(size: 11, weight: .semibold)).foregroundStyle(.secondary)
                        }.padding(.vertical, 3).contentShape(Rectangle())
                    }.buttonStyle(.plain)
                        .accessibilityLabel(L10n.pick("Выбор голоса", "Choose voice"))
                        .accessibilityValue(current.name + ", " + current.detail)
                    listen(current)
                }
            }
            if expanded {
                if choices.count > 8 {
                    TextField(L10n.pick("Поиск голоса", "Search voices"), text: $query)
                        .textFieldStyle(.roundedBorder)
                }
                if results.isEmpty { Text(L10n.pick("Голос не найден", "No voices found")).foregroundStyle(.secondary) }
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 169), spacing: 7)], spacing: 7) {
                    ForEach(results) { choice in
                        let active = choice.id == selected
                        HStack(spacing: 4) {
                            Button {
                                choose(choice.id)
                                expanded = false
                                query = ""
                            } label: {
                                HStack(spacing: 4) {
                                    VStack(alignment: .leading, spacing: 3) {
                                        Text(choice.name).font(.system(size: 13, weight: .medium)).lineLimit(1)
                                        Text(choice.detail).font(.system(size: 11)).foregroundStyle(.secondary).lineLimit(1)
                                    }
                                    Spacer(minLength: 1)
                                    if active { Image(systemName: "checkmark.circle.fill").foregroundStyle(PanelDesign.tint) }
                                }.padding(.leading, 9).frame(height: 48).contentShape(Rectangle())
                            }.buttonStyle(.plain).help(choice.name + " · " + choice.detail)
                                .accessibilityAddTraits(active ? .isSelected : [])
                            listen(choice).padding(.trailing, 6)
                        }.background(active ? PanelDesign.tint.opacity(0.14) : PanelDesign.fill, in: RoundedRectangle(cornerRadius: 9))
                    }
                }
            }
        }.padding(.vertical, 2)
    }

    private func listen(_ choice: VoiceChoice) -> some View {
        let active = playing == choice.id
        let paid = needsAPI(choice.id)
        let hint = active ? L10n.pick("Остановить пример", "Stop preview") :
            paid ? L10n.pick("Создать платный пример через API", "Generate a paid API preview") :
            L10n.pick("Прослушать голос", "Preview voice")
        return Button { audition(choice.id) } label: {
            VStack(spacing: 1) {
                if active && loading {
                    ProgressView().controlSize(.mini)
                } else {
                    Image(systemName: active ? "stop.fill" : "play.fill")
                        .font(.system(size: 11, weight: .semibold))
                }
                if paid && !active { Text("API").font(.system(size: 8, weight: .bold)) }
            }
            .foregroundStyle(active ? .white : PanelDesign.tint)
            .frame(width: 32, height: 32)
            .background(PanelDesign.tint.opacity(active ? 0.92 : 0.13), in: Circle())
            .contentShape(Rectangle())
        }.buttonStyle(.nativeHover(minSize: 32, cornerRadius: 16))
            .disabled(disabled && !active)
            .help(hint + " · " + choice.name)
            .accessibilityLabel(hint + " · " + choice.name)
    }
}
