import AVFoundation
import CryptoKit
import Foundation
import ImageIO
import UniformTypeIdentifiers

/// Only files copied into a private session directory are used after preview.
/// Source URLs, signed links and original filenames stay out of bridge requests.
struct ShowMeClip: Equatable, Sendable {
    let url: URL
    let duration: Int
    let video: Bool
    let audio: Bool
    let size: Int
    let modified: Date
    static let maxInterval = 180_000
    static let maxBytes = 2_000_000_000
    static let extensions = Set("mov mp4 m4v m4a wav mp3 aif aiff aac caf flac mpga ac3 au 3gp 3g2 m4b webm ogg opus mkv mka oga ogv avi".split(separator: " ").map(String.init))

    static func isMedia(_ url: URL) -> Bool {
        let ext = url.pathExtension.lowercased()
        if extensions.contains(ext) { return true }
        guard let type = UTType(filenameExtension: ext) else { return false }
        return type.conforms(to: .movie) || type.conforms(to: .audio)
    }

    static func time(_ ms: Int) -> String {
        let seconds = max(0, ms) / 1000
        return String(format: "%02d:%02d.%01d", seconds / 60, seconds % 60, max(0, ms) / 100 % 10)
    }

    static func folder(in state: URL, _ component: String) throws -> URL {
        let dir = state.resolvingSymlinksInPath().appendingPathComponent(component, isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        guard dir.resolvingSymlinksInPath().path == dir.path,
              try dir.resourceValues(forKeys: [.isDirectoryKey]).isDirectory == true else {
            throw NativeError.message(L10n.pick("Не удалось открыть локальное хранилище записей.", "The local recordings folder is unavailable."))
        }
        return dir
    }

    static func newFolder(_ state: URL) throws -> URL {
        try folder(in: folder(in: state, "ShowMeClips"), UUID().uuidString.lowercased())
    }

    static func stamp(_ url: URL) throws -> (Int, Date) {
        let values = try url.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey, .contentModificationDateKey])
        guard url.isFileURL, values.isSymbolicLink != true, values.isRegularFile == true,
              let size = values.fileSize, (1...maxBytes).contains(size), let date = values.contentModificationDate else {
            throw NativeError.message(L10n.pick("Выберите обычный медиафайл до 2 ГБ.", "Select a regular media file up to 2 GB."))
        }
        return (size, date)
    }

    func verify() throws {
        let current = try Self.stamp(URL(fileURLWithPath: url.path))
        guard current.0 == size, current.1 == modified else {
            throw NativeError.message(L10n.pick("Запись изменилась. Откройте её снова.", "The recording changed. Open it again."))
        }
    }

    /// Bind the replay shown later to the actual completed ScreenCaptureKit recording.
    /// Stream from disk outside the main actor, including when reopening an old review.
    func digest() async throws -> String {
        try verify()
        let digest = try await Self.fileDigest(url, size: size)
        try verify()
        return digest
    }

    static func fileDigest(_ url: URL, size: Int) async throws -> String {
        let reader = try FileHandle(forReadingFrom: url)
        defer { try? reader.close() }
        var hash = SHA256(), length = 0
        while let chunk = try reader.read(upToCount: 512 * 1024), !chunk.isEmpty {
            try Task.checkCancellation()
            length += chunk.count
            guard length <= size else { throw Self.invalid }
            hash.update(data: chunk)
        }
        guard length == size else { throw Self.invalid }
        return hash.finalize().map { String(format: "%02x", $0) }.joined()
    }

    static func copy(_ source: URL, to directory: URL) async throws -> ShowMeClip {
        let local = try NativeAttachmentDrop.localURL(source)
        guard isMedia(local) else { throw invalid }
        let previous = try stamp(local)
        let target = directory.appendingPathComponent("source." + local.pathExtension.lowercased())
        try FileManager.default.copyItem(at: local, to: target)
        guard try stamp(URL(fileURLWithPath: local.path)) == previous else { throw invalid }
        return try await imported(target)
    }

    static var invalid: Error {
        NativeError.message(L10n.pick("Не удалось открыть запись. Попробуйте MP4, MOV, M4A, MP3 или WAV без защиты.", "Cannot read this clip. Try an unprotected MP4, MOV, M4A, MP3 or WAV."))
    }

    static func asset(_ url: URL) -> AVURLAsset {
        // Don't follow references in QuickTime files to other local files or remote content.
        AVURLAsset(url: url, options: [AVURLAssetReferenceRestrictionsKey: AVAssetReferenceRestrictions.forbidAll.rawValue,
                                       AVURLAssetAllowsCellularAccessKey: false])
    }

    static func inspect(_ url: URL) async throws -> ShowMeClip {
        let (size, date) = try stamp(url)
        let asset = asset(url)
        let (duration, readable, protected) = try await asset.load(.duration, .isReadable, .hasProtectedContent)
        let seconds = duration.seconds
        guard seconds.isFinite, seconds > 0, seconds < Double(Int.max / 1000), readable, !protected else { throw invalid }
        let video = try await !asset.loadTracks(withMediaType: .video).isEmpty
        let audio = try await !asset.loadTracks(withMediaType: .audio).isEmpty
        guard video || audio else { throw invalid }
        return ShowMeClip(url: url, duration: max(1, Int((seconds * 1000).rounded(.up))), video: video, audio: audio, size: size, modified: date)
    }
}

struct ShowMeSelection: Sendable {
    let clip: ShowMeClip
    let start: Int
    let end: Int
    let sound: Bool
    var duration: Int { end - start }

    func validate() throws {
        guard start >= 0, end > start, end <= clip.duration, duration <= ShowMeClip.maxInterval,
              !sound || clip.audio, clip.video || sound else {
            throw NativeError.message(L10n.pick("Выберите до трёх минут видео или аудио.", "Choose up to three minutes of video or audio."))
        }
        try clip.verify()
    }

    // Dense for short gestures, evenly distributed across longer explanations.
    var sampleTimes: [Int] {
        guard clip.video, duration > 0 else { return [] }
        let count = min(48, max(1, (duration + 149) / 150))
        return (0..<count).map { start + $0 * duration / count }
    }

    struct Frame: Encodable, Sendable {
        let ms: Int
        let jpeg: Data
    }

    private func generator(maximum: Int) -> AVAssetImageGenerator {
        let result = AVAssetImageGenerator(asset: ShowMeClip.asset(clip.url))
        result.appliesPreferredTrackTransform = true
        result.maximumSize = CGSize(width: maximum, height: maximum)
        return result
    }

    private func frame(_ generator: AVAssetImageGenerator, at ms: Int, budget: Int, tolerance: Int = 120) async throws -> Frame {
        guard clip.video, (start..<end).contains(ms) else { throw ShowMeClip.invalid }
        generator.requestedTimeToleranceBefore = CMTime(value: Int64(min(tolerance, ms - start)), timescale: 1000)
        generator.requestedTimeToleranceAfter = CMTime(value: Int64(min(tolerance, end - ms - 1)), timescale: 1000)
        let (image, time) = try await generator.image(at: CMTime(value: Int64(ms), timescale: 1000))
        guard time.isNumeric, time >= CMTime(value: Int64(start), timescale: 1000),
              time < CMTime(value: Int64(end), timescale: 1000) else { throw ShowMeClip.invalid }
        let actual = Int(CMTimeConvertScale(time, timescale: 1000, method: .roundTowardZero).value)
        for (scale, quality) in [(1.0, 0.78), (1.0, 0.52), (0.72, 0.56), (0.5, 0.44), (0.36, 0.38)] {
            try Task.checkCancellation()
            let result = NSMutableData()
            guard let dest = CGImageDestinationCreateWithData(result, UTType.jpeg.identifier as CFString, 1, nil) else { break }
            var img = image
            if scale < 1 {
                let w = max(1, Int(Double(image.width) * scale)), h = max(1, Int(Double(image.height) * scale))
                guard let context = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0,
                                              space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { continue }
                context.interpolationQuality = .high
                context.draw(image, in: CGRect(x: 0, y: 0, width: w, height: h))
                guard let small = context.makeImage() else { continue }
                img = small
            }
            CGImageDestinationAddImage(dest, img, [kCGImageDestinationLossyCompressionQuality: quality] as CFDictionary)
            if CGImageDestinationFinalize(dest), result.length <= budget {
                return Frame(ms: actual, jpeg: result as Data)
            }
        }
        throw ShowMeClip.invalid
    }

    func poster() async throws -> Data {
        try validate()
        let reader = generator(maximum: 280)
        for time in [start + min(duration / 4, 500), start, start + duration / 2] {
            try Task.checkCancellation()
            if let image = try? await frame(reader, at: time, budget: 56_000) { return image.jpeg }
        }
        throw ShowMeClip.invalid
    }

    func detail(at ms: Int) async throws -> Frame {
        try validate()
        return try await frame(generator(maximum: 1920), at: ms, budget: 295_000)
    }

    func frames(coverEnd: Bool = false) async throws -> [Frame] {
        var times = sampleTimes
        if coverEnd, clip.video, duration > 1 {
            // Give the last on-screen state a sample even when a clip ends during a pause.
            let count = max(2, times.count)
            times = (0..<count).map { start + $0 * (duration - 1) / (count - 1) }
        }
        guard !times.isEmpty else { return [] }
        let reader = generator(maximum: 1440)
        var result = [Frame](), budget = 3_500_000
        for (index, ms) in times.enumerated() {
            try Task.checkCancellation()
            let allowance = min(300_000, budget / (times.count - index))
            // Start near the target. A wide tolerance alone can keep returning
            // the same keyframe for adjacent samples, especially at low FPS.
            // Retry within this slice for long stills or variable-rate gaps.
            let spacing = duration / times.count
            let tolerances = coverEnd ? [min(120, spacing / 4), max(120, spacing)] : [120]
            for tolerance in tolerances {
                do {
                    let item = try await frame(reader, at: ms, budget: allowance, tolerance: tolerance)
                    if let last = result.last, last.ms >= item.ms { continue }
                    result.append(item)
                    budget -= item.jpeg.count
                    break
                } catch is CancellationError { throw CancellationError() }
                catch { continue }
            }
        }
        guard !result.isEmpty else { throw ShowMeClip.invalid }
        return result
    }

    /// A private mono mix, padded with silence at genuine timeline gaps, never
    /// audio from outside the reviewed interval. WAVE avoids a codec dependency.
    func wave() async throws -> Data? {
        guard sound else { return nil }
        let asset = ShowMeClip.asset(clip.url)
        let tracks = try await asset.loadTracks(withMediaType: .audio)
        let reader = try AVAssetReader(asset: asset)
        reader.timeRange = CMTimeRange(start: CMTime(value: Int64(start), timescale: 1000),
                                       duration: CMTime(value: Int64(duration), timescale: 1000))
        let output = AVAssetReaderAudioMixOutput(audioTracks: tracks, audioSettings: [
            AVFormatIDKey: kAudioFormatLinearPCM, AVSampleRateKey: 16_000, AVNumberOfChannelsKey: 1,
            AVLinearPCMBitDepthKey: 16, AVLinearPCMIsBigEndianKey: false, AVLinearPCMIsFloatKey: false,
            AVLinearPCMIsNonInterleaved: false
        ])
        guard reader.canAdd(output) else { throw ShowMeClip.invalid }
        reader.add(output)
        guard reader.startReading() else { throw ShowMeClip.invalid }
        defer { reader.cancelReading() }
        let count = duration * 32
        var data = Data()
        func number<T: FixedWidthInteger>(_ value: T) {
            var little = value.littleEndian
            withUnsafeBytes(of: &little) { data.append(contentsOf: $0) }
        }
        data.append(Data("RIFF".utf8)); number(UInt32(count + 36)); data.append(Data("WAVEfmt ".utf8))
        number(UInt32(16)); number(UInt16(1)); number(UInt16(1)); number(UInt32(16_000)); number(UInt32(32_000))
        number(UInt16(2)); number(UInt16(16)); data.append(Data("data".utf8)); number(UInt32(count))
        data.append(Data(count: count))
        var copied = false
        while let sample = output.copyNextSampleBuffer() {
            try Task.checkCancellation()
            guard let block = CMSampleBufferGetDataBuffer(sample) else { throw ShowMeClip.invalid }
            let time = CMSampleBufferGetPresentationTimeStamp(sample) - reader.timeRange.start
            guard time.isNumeric else { throw ShowMeClip.invalid }
            let position = Int(CMTimeConvertScale(time, timescale: 16_000, method: .roundHalfAwayFromZero).value)
            guard position < count / 2, position > -CMBlockBufferGetDataLength(block) / 2 else { continue }
            let offset = max(0, -position * 2), target = max(0, position * 2)
            let length = min(count - target, CMBlockBufferGetDataLength(block) - offset)
            guard length > 0 else { continue }
            let rc = data.withUnsafeMutableBytes { bytes in
                CMBlockBufferCopyDataBytes(block, atOffset: offset, dataLength: length,
                                           destination: bytes.baseAddress!.advanced(by: 44 + target))
            }
            guard rc == kCMBlockBufferNoErr else { throw ShowMeClip.invalid }
            copied = true
        }
        guard copied, reader.status == .completed else {
            throw NativeError.message(L10n.pick("Не удалось извлечь звук из этого фрагмента. Проверьте дорожку или отключите её.", "Couldn't extract sound for this interval. Check the track or turn it off."))
        }
        return data
    }
}

struct ShowMePacket: Sendable {
    let file: URL
    let ref: JSONValue
    let times: [Int]
    let audio: Bool
    func remove() { try? FileManager.default.removeItem(at: file) }

    private struct Payload: Encodable {
        var version = 1
        let conversation: String
        let mode: String
        let replay: Bool
        let start, end: Int
        let frames: [ShowMeSelection.Frame]
        let audio: Data?
        let video: String?
    }

    static func prepare(_ selection: ShowMeSelection, state: URL, conversation: UUID, repair: Bool, replay: Bool,
                        video: String? = nil, mode: String? = nil) async throws -> Self {
        try selection.validate()
        let frames = try await selection.frames(coverEnd: video != nil)
        let audio = try await selection.wave()
        try Task.checkCancellation()
        try selection.validate()
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.withoutEscapingSlashes]
        let bytes = try encoder.encode(Payload(conversation: conversation.uuidString.lowercased(), mode: mode ?? (repair ? "full_access" : "chat"),
                                               replay: repair && replay, start: selection.start, end: selection.end, frames: frames, audio: audio, video: video))
        guard bytes.count <= 12_600_000 else { throw ShowMeClip.invalid }
        let id = UUID().uuidString.lowercased()
        let file = try ShowMeClip.folder(in: state, "ShowMePackets").appendingPathComponent(id + ".json")
        try bytes.write(to: file, options: .withoutOverwriting)
        let digest = SHA256.hash(data: bytes).map { String(format: "%02x", $0) }.joined()
        return ShowMePacket(file: file, ref: .object(["id": .string(id), "sha256": .string(digest)]), times: frames.map(\.ms), audio: audio != nil)
    }
}
