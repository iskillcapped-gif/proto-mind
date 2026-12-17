import AppKit
import AVKit
import SwiftUI
import UniformTypeIdentifiers

extension ChatVideo {
    static var normalOnly: String {
        L10n.pick("Отправьте видео отдельным сообщением в чате с Codex.", "Send videos in a regular Codex message.")
    }
    static var visionRequired: String {
        L10n.pick("Для видео выберите модель Codex с поддержкой изображений.", "Choose a Codex model with image input for videos.")
    }
    static func notice(for chat: Conversation, cloud: Bool, busy: Bool = false, model: CodexModelOption? = nil) -> String? {
        if busy { return L10n.pick("Отправьте видео после завершения задачи.", "Send videos after this task finishes.") }
        if chat.pendingBranch != nil { return L10n.pick("Сначала начните ветку без видео.", "Start the branch without video first.") }
        if chat.provider != "codex" || model?.acceptsImages == false { return visionRequired }
        if !cloud { return L10n.pick("Для отправки видео разрешите облачную обработку.", "Enable cloud processing to send video.") }
        if model?.acceptsAudio == false && chat.pendingVideos.contains(where: \.sound) {
            return L10n.pick("Модель не принимает звук. Отключите его у видео или смените модель.",
                             "This model cannot receive audio. Mute the videos or switch models.")
        }
        return nil
    }
}

extension AppModel {
    /// Video validation can take longer than a file preview. It follows the original
    /// conversation across window changes and never takes the shared picker lock.
    func importChatVideos(_ urls: [URL], for chat: Conversation, in destination: WorkspacePresentations) {
        let id = chat.id
        guard videoImports[id] == nil else { return }
        videoImports[id] = Task { [weak self] in
            defer { self?.videoImports[id] = nil }
            do {
                var videos: [ChatVideo] = []
                for url in urls {
                    try Task.checkCancellation()
                    videos.append(try await ChatVideo.read(url))
                    try ChatVideo.validate(videos)
                }
                try Task.checkCancellation()
                guard let self else { return }
                guard let current = conversations.first(where: { $0.id == id && !$0.archived }),
                      ShowMeOrigin(current) == ShowMeOrigin(chat), current.pendingVideos == chat.pendingVideos,
                      !isRunning(id) else { throw NativeError.message(L10n.pick(
                        "Чат изменился. Добавьте видео заново.", "Chat changed. Reattach the videos.")) }
                videoImports[id] = nil
                try attachDrop(NativeAttachmentDropPreview(conversationID: id, workspace: chat.workspacePath,
                    images: [], files: [], requiresSelectedConversation: false, videos: videos))
            } catch {
                if !Task.isCancelled { self?.reportAttachmentError(error, in: destination) }
            }
        }
    }

    func chooseVideos(_ id: UUID, in source: WorkspacePresentations?) {
        guard canReceiveAttachments(for: id), !isRunning(id) else { return }
        let destination = source ?? presentations.currentDestination
        let panel = NSOpenPanel()
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = true
        panel.resolvesAliases = false
        panel.allowedContentTypes = [.movie, .video] + ChatVideo.extensions.compactMap { UTType(filenameExtension: $0) }
        panel.prompt = L10n.text("Прикрепить")
        panel.message = L10n.pick("До 6 видео · 2 ГБ на файл · до 2 часов в сумме. Кадры и выбранный звук уйдут в Codex при отправке.",
                                 "Up to 6 videos · 2 GB each · 2 hours in total. Sampled frames and enabled audio go to Codex when you send.")
        presentFilePicker(panel, in: destination) { [weak self] response in
            guard response == .OK, let self else { return }
            _ = self.receiveAttachmentDrop(panel.urls, conversationID: id, in: destination)
        }
    }

    func editVideo(_ item: ChatVideo, in id: UUID, remove: Bool) {
        guard !checkingAttachments(id), canEditAttachments(for: id), !isRunning(id),
              let idx = conversations.firstIndex(where: { $0.id == id }),
              let pos = conversations[idx].pendingVideos.firstIndex(of: item) else { return }
        let previous = conversations[idx].pendingVideos
        if remove { conversations[idx].pendingVideos.remove(at: pos) }
        else if item.audio { conversations[idx].pendingVideos[pos].sound.toggle() }
        do { try saveHistory() }
        catch { conversations[idx].pendingVideos = previous; report(error) }
    }
}

struct ChatVideoStrip: View {
    let videos: [ChatVideo]
    var editable = true
    var edit: ((ChatVideo, Bool) -> Void)?
    var body: some View {
        ScrollView(.horizontal, showsIndicators: videos.count > 1) {
            HStack(spacing: 8) {
                ForEach(Array(videos.enumerated()), id: \.element.id) { number, video in
                    ChatVideoCard(video: video, number: number + 1, editable: editable, edit: edit)
                }
            }.padding(.vertical, 2)
        }.scrollIndicatorsFlash(trigger: videos.count).fixedSize(horizontal: false, vertical: true)
    }
}

private struct ChatVideoCard: View {
    let video: ChatVideo
    let number: Int
    let editable: Bool
    let edit: ((ChatVideo, Bool) -> Void)?
    @State private var playing = false
    @State private var thumbnail: NSImage?
    private var toggleLabel: String {
        if !video.audio { return L10n.pick("Нет звуковой дорожки", "No audio track") }
        if edit == nil { return video.sound ? L10n.pick("Со звуком", "With audio") : L10n.pick("Без звука", "Muted") }
        return video.sound ? L10n.pick("Не отправлять звук", "Exclude audio") : L10n.pick("Отправить со звуком", "Include audio")
    }
    private var icon: String { video.sound ? "speaker.wave.2.fill" : "speaker.slash.fill" }

    var body: some View {
        HStack(spacing: 7) {
            Button { playing = true } label: {
                HStack(spacing: 9) {
                    ZStack {
                        Color.black.opacity(0.64)
                        if let thumbnail { Image(nsImage: thumbnail).resizable().scaledToFill() }
                        Image(systemName: "play.fill").font(.system(size: 11)).foregroundStyle(.white)
                            .frame(width: 25, height: 25).background(.black.opacity(0.55), in: Circle())
                    }.frame(width: 68, height: 46).clipShape(RoundedRectangle(cornerRadius: 7))
                    VStack(alignment: .leading, spacing: 4) {
                        Text(video.name).font(.system(size: 12, weight: .medium)).lineLimit(1).truncationMode(.middle)
                        HStack(spacing: 5) {
                            Text("#\(number)").fontWeight(.semibold)
                            Text(ChatVideo.time(video.duration)).monospacedDigit()
                            if edit == nil || !video.audio { Image(systemName: icon).help(toggleLabel) }
                        }.font(.system(size: 11)).foregroundStyle(.secondary)
                    }.frame(width: 105, alignment: .leading)
                }.contentShape(Rectangle())
            }.buttonStyle(.plain)
                .help(L10n.pick("Открыть видео · ", "Play video · ") + video.name)
                .popover(isPresented: $playing) { ChatVideoPlayer(video: video, thumbnail: $thumbnail) }
            if let edit {
                VStack(spacing: 0) {
                    Button { edit(video, true) } label: { Image(systemName: "xmark").frame(width: 22, height: 22) }
                        .help(L10n.pick("Убрать видео", "Remove video"))
                    if video.audio {
                        Button { edit(video, false) } label: {
                            Image(systemName: icon).frame(width: 22, height: 22)
                                .foregroundStyle(video.sound ? Color.primary : Color.secondary)
                        }.help(toggleLabel).accessibilityLabel(toggleLabel)
                    }
                }.font(.system(size: 11)).buttonStyle(.nativeHover(minSize: 23, cornerRadius: 6)).disabled(!editable)
            }
        }
        .padding(6)
        .background(.primary.opacity(0.055), in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(.primary.opacity(0.1)))
        .task(id: video.sha256) {
            thumbnail = ChatVideoPosters.shared.get(video.sha256).flatMap(NSImage.init(data:))
        }
    }
}

private struct ChatVideoPlayer: View {
    let video: ChatVideo
    @Binding var thumbnail: NSImage?
    @State private var player: AVPlayer?
    @State private var source: ChatVideoSource?
    @State private var failure: String?
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(spacing: 10) {
            HStack {
                Text(video.name).lineLimit(1).truncationMode(.middle).font(.headline)
                Spacer()
                Button { dismiss() } label: { Image(systemName: "xmark") }.buttonStyle(.nativeHover)
            }
            if let failure { Text(failure).foregroundStyle(.secondary).padding(20) }
            else if let player {
                VideoPlayer(player: player).frame(height: 300).clipShape(RoundedRectangle(cornerRadius: 10))
            } else { ProgressView().frame(height: 190) }
        }.padding(14).frame(width: 510)
            .task {
                do {
                    let snapshot = try await video.open()
                    try Task.checkCancellation()
                    source = snapshot
                    let av = AVPlayer(playerItem: AVPlayerItem(asset: ShowMeClip.asset(snapshot.clip.url)))
                    av.isMuted = !video.sound
                    player = av
                    av.play()
                    if thumbnail == nil, let data = try? await snapshot.poster(), !Task.isCancelled {
                        ChatVideoPosters.shared.put(data, for: video.sha256)
                        thumbnail = NSImage(data: data)
                    }
                } catch { if !Task.isCancelled { failure = error.localizedDescription } }
            }
            .onDisappear { player?.pause(); player?.replaceCurrentItem(with: nil); player = nil; source = nil }
    }
}
