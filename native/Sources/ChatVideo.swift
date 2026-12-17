import Foundation
import UniformTypeIdentifiers

/// Local metadata only. Neither the path nor a copy of the movie travels in a prompt.
struct ChatVideo: Codable, Equatable, Identifiable, Sendable {
    let path, sha256: String
    let duration: Int
    let audio: Bool
    var sound: Bool
    var id: String { path }
    var name: String { URL(fileURLWithPath: path).lastPathComponent }
    static let limit = 6
    static let maxDuration = 7_200_000
    static let extensions = ["mp4", "mov", "m4v", "webm", "mkv", "ogv", "avi", "3gp", "3g2", "mpg", "mpeg", "mts", "m2ts", "flv", "wmv"]
    static func accepts(_ url: URL) -> Bool {
        let ext = url.pathExtension.lowercased()
        return extensions.contains(ext) || UTType(filenameExtension: ext)?.conforms(to: .movie) == true
    }

    static func validate(_ videos: [Self]) throws {
        guard videos.count <= limit, Set(videos.map(\.path)).count == videos.count,
              videos.allSatisfy({ item in
                  (1...maxDuration).contains(item.duration) && (!item.sound || item.audio)
                  && NativeTurnReceipt.isHash(item.sha256) && item.path.hasPrefix("/")
                  && item.path.utf8.count <= 16_384 && !item.path.unicodeScalars.contains { $0.value < 32 || $0.value == 127 }
                  && !item.path.split(separator: "/").contains("..")
              }), videos.reduce(0, { $0 + $1.duration }) <= maxDuration else {
            throw NativeError.message(L10n.pick("Добавьте до 6 разных видео общей длительностью до 2 часов.",
                                                 "Attach up to 6 different videos, up to 2 hours in total."))
        }
    }

    // Must match native_chat_videos.intervals and groups. Balanced parts avoid an empty tail.
    var intervals: [Range<Int>] {
        let n = (duration + ShowMeClip.maxInterval - 1) / ShowMeClip.maxInterval
        return (0..<n).map { i in (i * duration / n)..<((i + 1) * duration / n) }
    }

    static func requests(_ items: [Self]) -> Int {
        var used = 0, count = 0
        for range in items.flatMap(\.intervals) {
            if used == 0 || used + range.count > ShowMeClip.maxInterval { count += 1; used = 0 }
            used += range.count
        }
        return count
    }

    static func time(_ ms: Int) -> String {
        if ms < 3_600_000 { return ShowMeClip.time(ms) }
        return String(format: "%d:%02d:%02d", ms / 3_600_000, ms / 60_000 % 60, ms / 1000 % 60)
    }

    static func label(_ items: [Self]) -> String {
        let requests = requests(items)
        let clock = time(items.reduce(0) { $0 + $1.duration })
        let label = L10n.pick("\(items.count) видео", "\(items.count) " + (items.count == 1 ? "video" : "videos"))
        if requests > 1 {
            let suffix = (11...14).contains(requests % 100) ? "запросов" :
                requests % 10 == 1 ? "запрос" : (2...4).contains(requests % 10) ? "запроса" : "запросов"
            return L10n.pick("\(label) · \(clock) · \(requests) \(suffix) к модели",
                             "\(label) · \(clock) · \(requests) model requests")
        }
        return L10n.pick("\(label) · \(clock) · 1 запрос к модели", "\(label) · \(clock) · 1 model request")
    }

    static var changed: Error {
        NativeError.message(L10n.pick("Видео недоступно или изменилось. Добавьте файл заново.",
                                      "Video missing or changed. Attach the file again."))
    }

    static func read(_ url: URL) async throws -> Self {
        let local = try NativeAttachmentDrop.localURL(url)
        let source = try await ChatVideoSource.open(local)
        let clip = source.clip
        let video = ChatVideo(path: local.path, sha256: source.sha256, duration: clip.duration, audio: clip.audio, sound: clip.audio)
        try validate([video])
        let poster = try await source.poster()
        await ChatVideoPosters.shared.put(poster, for: video.sha256)
        return video
    }

    func open() async throws -> ChatVideoSource {
        do {
            let source = try await ChatVideoSource.open(URL(fileURLWithPath: path), expected: sha256)
            guard source.clip.duration == duration, source.clip.audio == audio else { throw Self.changed }
            return source
        } catch is CancellationError { throw CancellationError() }
        catch { throw Self.changed }
    }
}

/// Bound a poster cache to memory. A history row never opens the original on its own.
@MainActor
final class ChatVideoPosters {
    static let shared = ChatVideoPosters()
    private let cache = NSCache<NSString, NSData>()
    private init() { cache.totalCostLimit = 5_000_000; cache.countLimit = 96 }
    func get(_ key: String) -> Data? { cache.object(forKey: key as NSString) as Data? }
    func put(_ bytes: Data, for key: String) { cache.setObject(bytes as NSData, forKey: key as NSString, cost: bytes.count) }
}

/// One temporary private snapshot at a time. The exact bytes inspected on attachment are
/// verified again before playback or sampling. Conversion can only write inside this folder.
final class ChatVideoSource: Sendable {
    let clip: ShowMeClip
    let sha256: String
    private let directory: URL
    private init(_ clip: ShowMeClip, hash: String, directory: URL) {
        self.clip = clip; sha256 = hash; self.directory = directory
    }
    deinit { try? FileManager.default.removeItem(at: directory) }

    static func open(_ url: URL, expected: String? = nil) async throws -> ChatVideoSource {
        let local = try NativeAttachmentDrop.localURL(url)
        // Foundation shortens /private/var to /var. Normalize these two system aliases on both sides.
        let resolved = try NativeAttachmentDrop.localURL(local.resolvingSymlinksInPath())
        guard ChatVideo.accepts(local), resolved.path == local.path else { throw ShowMeClip.invalid }
        let stamp = try ShowMeClip.stamp(local)
        let directory = try ShowMeClip.folder(in: FileManager.default.temporaryDirectory, "pm-video-" + UUID().uuidString)
        do {
            try Task.checkCancellation()
            let copy = directory.appendingPathComponent("source." + local.pathExtension.lowercased())
            try FileManager.default.copyItem(at: local, to: copy)
            guard try ShowMeClip.stamp(URL(fileURLWithPath: local.path)) == stamp,
                  try ShowMeClip.stamp(copy).0 == stamp.0 else { throw ChatVideo.changed }
            let hash = try await ShowMeClip.fileDigest(copy, size: stamp.0)
            guard expected == nil || expected == hash else { throw ChatVideo.changed }
            let clip = try await ShowMeClip.imported(copy)
            guard clip.video else {
                throw NativeError.message(L10n.pick("В файле нет видео. Для аудио откройте Show Me.",
                                                    "No video track. Open Show Me for audio."))
            }
            try Task.checkCancellation()
            return ChatVideoSource(clip, hash: hash, directory: directory)
        } catch {
            try? FileManager.default.removeItem(at: directory)
            throw error
        }
    }

    func poster() async throws -> Data {
        defer { withExtendedLifetime(self) {} }
        return try await ShowMeSelection(clip: clip, start: 0, end: min(clip.duration, 4000), sound: false).poster()
    }
}

/// Own the packet lifetime across preparation, preflight, cancellation and the final receipt.
final class ChatVideoBatch: Sendable {
    let ref: JSONValue
    let mode: String
    let videos: [ChatVideo]
    private let packets: [ShowMePacket]
    private init(ref: JSONValue, mode: String, videos: [ChatVideo], packets: [ShowMePacket]) {
        self.ref = ref; self.mode = mode; self.videos = videos; self.packets = packets
    }
    func remove() { packets.forEach { $0.remove() } }
    deinit { remove() }

    static func prepare(_ items: [ChatVideo], state: URL, conversation: UUID, mode: String,
                        progress: @escaping @MainActor @Sendable (Int, Int) -> Void) async throws -> ChatVideoBatch {
        try ChatVideo.validate(items)
        guard !items.isEmpty else { throw ShowMeClip.invalid }
        let id = UUID().uuidString.lowercased()
        var packets = [ShowMePacket](), clips = [JSONValue]()
        let total = items.reduce(0) { $0 + $1.intervals.count }
        do {
            for (i, item) in items.enumerated() {
                try Task.checkCancellation()
                let source = try await item.open()
                defer { withExtendedLifetime(source) {} }
                var refs = [JSONValue]()
                for (j, range) in item.intervals.enumerated() {
                    try Task.checkCancellation()
                    await progress(packets.count + 1, total)
                    let selection = ShowMeSelection(clip: source.clip, start: range.lowerBound, end: range.upperBound, sound: item.sound)
                    let binding = "\(id)/\(items.count)/\(i)/\(item.duration)/\(j)"
                    let packet = try await ShowMePacket.prepare(selection, state: state, conversation: conversation,
                                                               repair: false, replay: false, video: binding, mode: mode)
                    packets.append(packet)
                    refs.append(packet.ref)
                }
                clips.append(.object(["duration": .number(Double(item.duration)), "sound": .bool(item.sound), "parts": .array(refs)]))
            }
            try Task.checkCancellation()
            let ref = JSONValue.object(["schema": .string("proto_mind.chat_videos.v1"), "id": .string(id),
                                         "clips": .array(clips), "requests": .number(Double(ChatVideo.requests(items)))])
            return ChatVideoBatch(ref: ref, mode: mode, videos: items, packets: packets)
        } catch {
            packets.forEach { $0.remove() }
            throw error
        }
    }
}
