import Foundation
import UniformTypeIdentifiers

enum ShowMeLink {
    static func validated(_ text: String) throws -> URL {
        let cleaned = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard cleaned.utf8.count <= 8192, let url = URL(string: cleaned),
              url.scheme?.lowercased() == "https", url.user == nil, url.password == nil,
              let host = url.host, !host.isEmpty, !host.contains("%"), !host.contains("\\"),
              !host.contains("@"), !cleaned.contains("\n") else {
            throw NativeError.message(L10n.pick("Нужна HTTPS-ссылка без логина и пароля.", "Enter an HTTPS link without a username or password."))
        }
        return url
    }

    static func isWebPlayer(_ url: URL) -> Bool {
        let host = url.host?.lowercased() ?? ""
        return ["youtube.com", "youtu.be", "vimeo.com", "soundcloud.com"].contains { host == $0 || host.hasSuffix("." + $0) }
    }

    static func load(_ text: String, in directory: URL) async throws -> ShowMeClip {
        let url = try validated(text)
        do {
            let file: URL
            if isWebPlayer(url) { file = try await publicClip(url, in: directory) }
            else { file = try await ShowMeTransfer().fetch(url, in: directory) }
            try Task.checkCancellation()
            return try await ShowMeClip.imported(file)
        } catch let error as NativeError { throw error }
        catch {
            try Task.checkCancellation()
            // URLSession errors may include a signed query string.
            throw NativeError.message(L10n.pick("Не удалось загрузить запись. Проверьте прямую ссылку или выберите файл.",
                                                 "Couldn't load this recording. Check the direct link or choose a file."))
        }
    }

    /// Optional Homebrew helper. No shell, browser credentials, user configs,
    /// plugins or playlists. Only a single public, finite, progressive file.
    private static func publicClip(_ url: URL, in directory: URL) async throws -> URL {
        guard let executable = ["/opt/homebrew/bin/yt-dlp", "/usr/local/bin/yt-dlp"].first(where: FileManager.default.isExecutableFile(atPath:)) else {
            throw NativeError.message(L10n.pick("Для страниц видеосервисов нужен yt-dlp. Можно открыть файл или прямую ссылку на него.",
                                                 "Player pages need yt-dlp. You can choose a local file or a direct media link."))
        }
        let process = Process()
        process.executableURL = URL(fileURLWithPath: executable)
        process.currentDirectoryURL = directory
        process.environment = ["HOME": directory.path, "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin", "LANG": "en_US.UTF-8"]
        process.arguments = ["--ignore-config", "--no-plugin-dirs", "--no-playlist", "--playlist-items", "1", "--no-cache-dir",
                             "--no-progress", "--no-colors", "--retries", "1", "--socket-timeout", "18", "--no-part",
                             "--max-filesize", String(ShowMeClip.maxBytes), "--match-filters", "!is_live",
                             "--fixup", "never", "--output", "source.%(ext)s",
                             "--format", "b[ext=mp4][protocol=https]/ba[ext=m4a][protocol=https]/ba[ext=mp3][protocol=https]", "--", url.absoluteString]
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        try Task.checkCancellation()
        try process.run()
        defer { if process.isRunning { process.terminate() } }
        let deadline = ContinuousClock.now.advanced(by: .seconds(300))
        while process.isRunning {
            try await Task.sleep(for: .milliseconds(250))
            let files = try FileManager.default.contentsOfDirectory(at: directory, includingPropertiesForKeys: [.fileSizeKey])
            for file in files where file.lastPathComponent.hasPrefix("source.") {
                if (try? file.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? 0) ?? 0 > ShowMeClip.maxBytes { throw ShowMeClip.invalid }
            }
            if ContinuousClock.now >= deadline { throw ShowMeClip.invalid }
        }
        let files = try FileManager.default.contentsOfDirectory(at: directory, includingPropertiesForKeys: nil)
        guard process.terminationStatus == 0, let source = files.first(where: { $0.lastPathComponent.hasPrefix("source.") && ShowMeClip.isMedia($0) }) else {
            throw NativeError.message(L10n.pick("У сервиса нет доступного открытого файла. Вход и cookies браузера не используются. Выберите файл или прямую ссылку.",
                                                 "No accessible public file was found. Browser login and cookies aren't used. Choose a file or a direct link."))
        }
        return source
    }
}

/// One ephemeral session, with serial delegate callbacks. No background
/// fetching after Cancel, no cookies, no ambient credentials or HTTP redirects.
private final class ShowMeTransfer: NSObject, URLSessionDownloadDelegate, @unchecked Sendable {
    private var completion: CheckedContinuation<URL, Error>?
    private var target: URL!
    private var redirects = 0
    private var tooLarge = false

    func fetch(_ url: URL, in directory: URL) async throws -> URL {
        target = directory
        let configuration = URLSessionConfiguration.ephemeral
        configuration.httpShouldSetCookies = false
        configuration.httpCookieStorage = nil
        configuration.urlCredentialStorage = nil
        configuration.urlCache = nil
        configuration.timeoutIntervalForRequest = 30
        configuration.timeoutIntervalForResource = 300
        let session = URLSession(configuration: configuration, delegate: self, delegateQueue: nil)
        let task = session.downloadTask(with: url)
        defer { session.invalidateAndCancel() }
        return try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { continuation in
                completion = continuation
                task.resume()
                if Task.isCancelled { task.cancel() }
            }
        } onCancel: { task.cancel() }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        redirects += 1
        guard redirects <= 5, let next = request.url, (try? ShowMeLink.validated(next.absoluteString)) != nil else {
            completionHandler(nil); return
        }
        completionHandler(request)
    }

    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didWriteData bytesWritten: Int64,
                    totalBytesWritten: Int64, totalBytesExpectedToWrite: Int64) {
        if max(totalBytesExpectedToWrite, totalBytesWritten) > ShowMeClip.maxBytes {
            tooLarge = true
            downloadTask.cancel()
        }
    }

    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didFinishDownloadingTo location: URL) {
        guard let completion else { return }
        self.completion = nil
        do {
            guard let response = downloadTask.response as? HTTPURLResponse,
                  let url = response.url, !tooLarge else { throw ShowMeClip.invalid }
            guard (200...299).contains(response.statusCode) else {
                let code = response.statusCode
                throw NativeError.message(L10n.pick("Запись недоступна (HTTP \(code)). Проверьте срок действия и доступ по ссылке или выберите файл.",
                                                     "Recording unavailable (HTTP \(code)). Check link access and expiration or choose a file."))
            }
            let mime = response.mimeType ?? ""
            let type = UTType(mimeType: mime)
            let ext: String
            if ShowMeClip.isMedia(url), !mime.hasPrefix("text/") { ext = url.pathExtension.lowercased() }
            else if let type, type.conforms(to: .movie) || type.conforms(to: .audio), let suffix = type.preferredFilenameExtension { ext = suffix }
            else { throw NativeError.message(L10n.pick("Эта ссылка ведёт на страницу. Нужна прямая ссылка на видео или аудио.",
                                                          "This link points to a page. Use a direct video or audio link.")) }
            _ = try ShowMeClip.stamp(location)
            let file = target.appendingPathComponent("source." + ext)
            try FileManager.default.moveItem(at: location, to: file)
            completion.resume(returning: file)
        } catch { completion.resume(throwing: error) }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        completion?.resume(throwing: tooLarge ? ShowMeClip.invalid : error ?? ShowMeClip.invalid)
        completion = nil
    }
}
