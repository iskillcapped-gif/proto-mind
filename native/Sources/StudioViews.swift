import AppKit
import AVKit
import SwiftUI

struct StudioScript {
    let rest: String
    let count: Int
    static func find(_ text: String) -> Self? {
        guard text.localizedCaseInsensitiveContains("pm-media"), text.utf8.count <= 600_000,
              let fence = text.range(of: #"(?i)(?:^|\n)[ \t]*\x60{3}pm-media[ \t]*\r?\n[\s\S]{1,48000}?\r?\n[ \t]*\x60{3}(?=\s|$)"#, options: .regularExpression),
              let first = text[fence].firstIndex(of: "{"), let last = text[fence].lastIndex(of: "}"), last >= first,
              let plan = try? JSONDecoder().decode(JSONValue.self, from: Data(text[first...last].utf8)),
              (1...12).contains(plan["items"].items.count),
              plan["items"].items.allSatisfy({ item in
                  guard case .object(let fields) = item else { return false }
                  return fields.keys.allSatisfy { ["kind", "prompt", "duration", "offset", "instrumental"].contains($0) }
                      && ["video", "speech", "music", "effect"].contains(item["kind"].text) && !item["prompt"].text.isEmpty
              }) else { return nil }
        return Self(rest: text.replacingCharacters(in: fence, with: "").trimmingCharacters(in: .whitespacesAndNewlines),
                    count: plan["items"].items.count)
    }
}

struct StudioPreferences: View {
    @ObservedObject var model: AppModel
    @ObservedObject var studio: MediaStudio
    let chat: UUID?
    @Environment(\.workspacePresentations) private var presentations

    var body: some View {
        Section {
            ForEach(StudioRoute.allCases, id: \.rawValue) { route in
                HStack {
                    Text(route.label)
                    Spacer()
                    if studio.linked.contains(route.rawValue) {
                        Label(L10n.pick("Сохранено", "Saved"), systemImage: "checkmark.circle").foregroundStyle(Color.accentColor)
                    } else {
                        Text(route.account ? L10n.pick("Аккаунт", "Account") : "API").foregroundStyle(.secondary)
                    }
                }
            }
            Button { if let chat { model.openMediaStudio(chat, in: presentations, page: "accounts") } } label: {
                Label(L10n.pick("Сервисы и модели", "Connections and models"), systemImage: "slider.horizontal.3")
            }.disabled(chat == nil)
        } footer: {
            SettingsFooter(L10n.pick("Откройте «Студию» в боковом окне. Для локального монтажа достаточно своих файлов. Сервис и модель можно выбрать отдельно для каждой дорожки.",
                                      "Choose Studio in a side window. Local editing needs no account. Choose a service for each track before generation."))
        }
    }
}

struct StudioBadge: View {
    let app: AppModel
    @ObservedObject var studio: MediaStudio
    let chat: UUID
    @Environment(\.workspacePresentations) private var presentations
    @State private var preview: StudioAsset?
    @State private var loading = false

    var body: some View {
        if let result = studio.results[chat] {
            let active = studio.active.contains(chat)
            let output = result["output"].text
            HStack(spacing: 7) {
                if active { ProgressView().controlSize(.small) }
                Button { app.openMediaStudio(chat, in: presentations, page: "library") } label: {
                    Label(active ? L10n.pick("Студия работает", "Studio is working") :
                            (output.isEmpty ? L10n.pick("Проверить в студии", "Check Studio") : L10n.pick("Файл готов", "Media ready")),
                          systemImage: "movieclapper").lineLimit(1).padding(.horizontal, 7)
                }.foregroundStyle(Color.accentColor)
                Spacer(minLength: 0)
                if !output.isEmpty && !active {
                    Button { file(output, save: false) } label: { Image(systemName: "play.fill").frame(width: 26, height: 26) }
                        .help(L10n.pick("Воспроизвести", "Play")).disabled(loading)
                    Button { file(output, save: true) } label: { Image(systemName: "square.and.arrow.down").frame(width: 26, height: 26) }
                        .help(L10n.pick("Сохранить копию", "Save a copy")).disabled(loading)
                }
                if !active {
                    Button { studio.results[chat] = nil } label: { Image(systemName: "xmark").frame(width: 26, height: 26) }
                        .help(L10n.pick("Скрыть карточку", "Hide card"))
                }
            }.font(.system(size: 13, weight: .medium)).buttonStyle(.nativeHover)
            .padding(5).background(NativeTheme.composer, in: RoundedRectangle(cornerRadius: 12))
            .workspaceSheet(item: $preview) { StudioPreview(asset: $0) }
        }
    }

    private func file(_ id: String, save: Bool) {
        loading = true
        Task {
            defer { loading = false }
            do {
                let asset = try await studio.resolve(chat, asset: id)
                if save { asset.save(app, in: presentations) } else { preview = asset }
            } catch { app.report(error) }
        }
    }
}

struct StudioPage: View {
    @ObservedObject var screen: StudioPageModel
    @Environment(\.colorScheme) private var scheme
    @WorkspaceDismiss private var dismiss
    @State private var secret = ""

    var body: some View {
        VStack(spacing: 0) {
            if let error = screen.error {
                HStack {
                    Image(systemName: "exclamationmark.circle").foregroundStyle(.orange)
                    Text(error).lineLimit(4).textSelection(.enabled)
                    Spacer()
                    Button { screen.error = nil } label: { Image(systemName: "xmark").padding(6) }
                }.font(.callout).buttonStyle(.nativeHover).padding(12)
            }
            ZStack {
                StudioWeb(screen: screen)
                    .opacity(screen.ready ? 1 : 0)
                    .disabled(screen.prompt != nil)
                    .accessibilityHidden(screen.prompt != nil)
                if !screen.ready, screen.error == nil { ProgressView().controlSize(.small) }
                if let question = screen.prompt {
                    Color.black.opacity(0.45).contentShape(Rectangle()).onTapGesture {}
                    prompt(question)
                }
            }
        }
        .onAppear { screen.light = scheme == .light; screen.dismiss = dismiss }
        .onChange(of: scheme) { _, _ in screen.appearance(light: scheme == .light, hue: WorkspacePalette.current.degrees) }
        .onChange(of: WorkspacePalette.current.degrees) { _, hue in screen.appearance(light: scheme == .light, hue: hue) }
        .onChange(of: L10n.language.rawValue) { _, _ in screen.appearance(light: scheme == .light, hue: WorkspacePalette.current.degrees) }
        .workspaceDismissDisabled(screen.prompt != nil)
        .workspacePageSize(width: 845, height: 735)
        .workspaceSheet(item: $screen.preview) { StudioPreview(asset: $0) }
    }

    private func prompt(_ item: StudioPrompt) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            switch item {
            case .key(let route):
                Label(route.label, systemImage: "key").font(.headline)
                SecureField(L10n.pick("API-ключ", "API key"), text: $secret).textFieldStyle(.roundedBorder)
                Text(L10n.pick("Сохраняется в Связке ключей на этом Mac.", "Saved in Keychain on this Mac."))
                    .font(.callout).foregroundStyle(.secondary)
            case .quote(let quote):
                Label(L10n.pick("Подтвердить расходы?", "Approve charges?"), systemImage: "creditcard").font(.headline)
                ScrollView {
                    Text(quote["review"].text).font(.system(size: 14)).textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading).lineSpacing(3)
                }.frame(maxHeight: 250)
                Text(L10n.pick("Каждый сервис получит текст своей дорожки и выбранное для неё изображение или аудио. Стоимость ориентировочная. Итоговое списание зависит от сервиса.",
                               "Each service gets only its own prompts and selected images or audio. Charges may differ from the estimate."))
                    .font(.callout).foregroundStyle(.secondary)
            case .disconnect(let route):
                Label(route.label, systemImage: "key.slash").font(.headline)
                Text(L10n.pick("Удалить доступ на этом Mac?", "Remove access on this Mac?"))
            case .stop:
                Label(L10n.pick("Остановить студию?", "Stop Studio?"), systemImage: "stop.circle").font(.headline)
                Text(L10n.pick("Сервис может завершить отправленные задания и списать средства. Перед повтором проверьте результат.",
                               "The service can still finish submitted requests and charge for them. Check before retrying."))
            }
            PanelWrap(spacing: 10, trailing: true) {
                Button(L10n.pick("Отмена", "Cancel")) { screen.prompt = nil; secret = ""; screen.push("cancel") }
                    .keyboardShortcut(.cancelAction)
                Button(confirm(item)) { screen.accept(item, key: secret); secret = "" }
                    .buttonStyle(.borderedProminent)
            }
        }.padding(18).frame(maxWidth: 500).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 18))
            .padding(15)
    }

    private func confirm(_ item: StudioPrompt) -> String {
        switch item {
        case .quote: return L10n.pick("Подтвердить генерацию", "Confirm generation")
        case .disconnect: return L10n.pick("Отключить", "Disconnect")
        case .key: return L10n.pick("Сохранить", "Save")
        case .stop: return L10n.pick("Остановить", "Stop")
        }
    }
}

struct StudioPreview: View {
    let asset: StudioAsset
    @State private var player: AVPlayer?
    var body: some View {
        VStack(spacing: 10) {
            Text(asset.name).lineLimit(1).font(.headline)
            if asset.metadata["kind"].text == "image", let image = NSImage(contentsOf: asset.url) {
                Image(nsImage: image).resizable().scaledToFit()
            } else {
                VideoPlayer(player: player)
                    .onAppear { player = AVPlayer(url: asset.url); player?.play() }
                    .onDisappear { player?.pause(); player = nil }
            }
        }.padding().workspacePageSize(width: 720, height: asset.metadata["kind"].text == "audio" ? 220 : 480)
    }
}
