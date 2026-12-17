import Foundation

extension ShowMeClip {
    /// Only for private import copies. Try the native decoder first. On some Macs
    /// screen recordings in WebM and voice notes in Ogg require a local conversion.
    static func imported(_ url: URL) async throws -> ShowMeClip {
        do { return try await inspect(url) }
        catch {
            try Task.checkCancellation()
            guard let type = container(for: url.pathExtension) else { throw invalid }
            return try await convertLocal(url, container: type)
        }
    }

    static func container(for ext: String) -> String? {
        switch ext.lowercased() {
        case "webm", "mkv", "mka": return "matroska"
        case "opus", "ogg", "oga", "ogv": return "ogg"
        case "avi", "flv": return ext.lowercased()
        case "wmv": return "asf"
        case "mpg", "mpeg": return "mpeg"
        case "mts", "m2ts": return "mpegts"
        default: return nil
        }
    }

    // Feed only the selected bytes over stdin to a fixed demuxer. No file
    // references, playlists, external metadata, browser session or network.
    private static func convertLocal(_ url: URL, container: String) async throws -> ShowMeClip {
        guard let executable = ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"]
            .first(where: FileManager.default.isExecutableFile(atPath:)) else {
            throw NativeError.message(L10n.pick("Для этого формата нужен FFmpeg на Mac. Можно выбрать MP4, MOV или M4A.",
                                                "This format needs FFmpeg on your Mac. You can choose MP4, MOV or M4A."))
        }
        let folder = url.deletingLastPathComponent()
        let file = folder.appendingPathComponent("converted.mp4")
        let stamp = try Self.stamp(url)
        let input = try FileHandle(forReadingFrom: url)
        defer { try? input.close() }
        let job = Process()
        job.currentDirectoryURL = folder
        job.executableURL = URL(fileURLWithPath: executable)
        job.environment = ["HOME": folder.path, "PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8"]
        job.standardInput = input
        job.standardOutput = FileHandle.nullDevice
        job.standardError = FileHandle.nullDevice
        job.qualityOfService = .utility
        job.arguments = [
            "-nostdin", "-n", "-loglevel", "error", "-protocol_whitelist", "pipe", "-threads", "2",
            "-f", container, "-i", "pipe:0", "-map", "0:V:0?", "-map", "0:a:0?",
            "-map_metadata", "-1", "-map_chapters", "-1", "-sn", "-dn",
            "-vf", "scale=w='min(1920,iw)':h='min(1920,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2",
            "-pix_fmt", "yuv420p", "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-crf", "19",
            "-c:a", "aac", "-b:a", "128k", "-ac", "2", file.lastPathComponent
        ]
        try Task.checkCancellation()
        try job.run()
        defer { if job.isRunning { job.terminate() } }
        let deadline = ContinuousClock.now.advanced(by: .seconds(600))
        while job.isRunning {
            try await Task.sleep(for: .milliseconds(200))
            guard ContinuousClock.now < deadline,
                  ((try? file.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0) <= maxBytes else { throw invalid }
        }
        try Task.checkCancellation()
        guard job.terminationReason == .exit, job.terminationStatus == 0,
              try Self.stamp(url) == stamp else { throw invalid }
        let clip = try await inspect(file)
        return clip
    }
}
