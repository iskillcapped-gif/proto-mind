import AppKit
import Darwin
import WebKit

struct BrowserDownload: Identifiable, Codable {
    enum Status: String, Codable { case receiving, finished, interrupted, cancelled }
    let id: UUID
    let file: URL
    let date: Date
    var status: Status
    var bytes: Int64
    var expected: Int64
    var canOpen: Bool {
        ["txt","md","log","csv","json","pdf","webp","jpg","jpeg","png","gif","heic",
         "wav","mp3","m4a","mp4","mov","webm"].contains(file.pathExtension.lowercased())
    }
    var available: Bool {
        guard file.isFileURL, status == .finished,
              let values = try? file.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey]) else { return false }
        return values.isRegularFile == true && values.isSymbolicLink != true
    }
    static func display(_ bytes: Int64) -> String {
        max(0, bytes).formatted(.byteCount(style: .file, spellsOutZero: false).locale(L10n.locale))
    }
}

/// Keep the original extension and WebKit metadata, but never expose partial bytes at the final path.
/// The temporary directory is adjacent so publication needs no cross-volume copy.
struct BrowserDownloadStage {
    let target: URL
    let partial: URL
    private let directory: URL
    private let identity: UInt64

    init(_ target: URL) throws {
        self.target = target
        let parent = target.deletingLastPathComponent()
        directory = parent.appendingPathComponent(".ProtoMind-Transfer-" + UUID().uuidString, isDirectory: true)
        partial = directory.appendingPathComponent(target.lastPathComponent)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false,
                                                attributes: [.posixPermissions: 0o700])
        var info = stat()
        guard lstat(directory.path, &info) == 0, info.st_mode & S_IFMT == S_IFDIR else {
            throw CocoaError(.fileWriteUnknown)
        }
        identity = info.st_ino
    }

    private var valid: Bool {
        var info = stat()
        return lstat(directory.path, &info) == 0 && info.st_mode & S_IFMT == S_IFDIR && info.st_ino == identity
    }

    func publish() throws {
        var info = stat()
        guard valid, lstat(partial.path, &info) == 0, info.st_mode & S_IFMT == S_IFREG, info.st_nlink == 1,
              renamex_np(partial.path, target.path, UInt32(RENAME_EXCL)) == 0 else {
            throw CocoaError(.fileWriteUnknown)
        }
    }

    func discard() {
        guard valid else { return }
        // Never recurse, and never remove a file at the user's chosen destination.
        _ = unlink(partial.path)
        _ = rmdir(directory.path)
    }
}

@MainActor
final class BrowserDownloads: NSObject, ObservableObject, WKDownloadDelegate {
    typealias Destination = (NSWindow?, String, @escaping (URL?) -> Void) -> Void
    private let choose: Destination
    private let defaults: UserDefaults
    private let name: String
    private let restricted: [URL]
    private var live: [UUID: WKDownload] = [:]
    private var staging: [UUID: BrowserDownloadStage] = [:]
    private var cancelling = Set<UUID>()
    private var timer: Timer?
    @Published private(set) var rows: [BrowserDownload] = []
    @Published private(set) var notice: String?
    var busy: Bool { !live.isEmpty }
    var count: Int { live.count }

    init(directory: URL, memory: URL? = nil, defaults: UserDefaults, destination: Destination? = nil) {
        self.defaults = defaults
        name = NativeUIPreference.key("browserDownloads", stateDirectory: directory)
        restricted = [directory, memory].compactMap { $0?.resolvingSymlinksInPath().standardizedFileURL }
        choose = destination ?? { window, name, finish in
            guard let window, window.isVisible, window.attachedSheet == nil else { finish(nil); return }
            let save = NSSavePanel()
            save.nameFieldStringValue = name
            save.canCreateDirectories = true
            save.isExtensionHidden = false
            save.title = L10n.pick("Сохранить загрузку", "Save download")
            save.message = L10n.pick("Выберите новое имя файла. Существующие файлы не заменяются.",
                                     "Choose a new filename. Existing files will be kept.")
            save.beginSheetModal(for: window) { result in finish(result == .OK ? save.url : nil) }
        }
        super.init()
        if let data = defaults.data(forKey: name), data.count <= 1_048_576,
           let saved = try? JSONDecoder().decode([BrowserDownload].self, from: data) {
            rows = Array(saved.prefix(100)).filter { $0.file.isFileURL }
            for i in rows.indices where rows[i].status == .receiving { rows[i].status = .interrupted }
        }
    }

    static func suggested(_ name: String) -> String {
        let leaf = (name.replacingOccurrences(of: "\\", with: "/") as NSString).lastPathComponent
        let invalid = CharacterSet.controlCharacters.union(CharacterSet(charactersIn: "/:\\\u{202a}\u{202b}\u{202c}\u{202d}\u{202e}\u{2066}\u{2067}\u{2068}\u{2069}"))
        let value = leaf.components(separatedBy: invalid).joined(separator: "_")
            .trimmingCharacters(in: CharacterSet.whitespacesAndNewlines.union(CharacterSet(charactersIn: ".")))
        return value.isEmpty ? "download" : value
    }

    static func accepts(_ url: URL?, from source: URL?) -> Bool {
        guard let url else { return false }
        if NativeBrowserURL.isWebURL(url) { return true }
        guard url.scheme == "blob", let source, NativeBrowserURL.isWebURL(source),
              let nested = URL(string: String(url.absoluteString.dropFirst(5))),
              NativeBrowserURL.isWebURL(nested) else { return false }
        return source.scheme?.lowercased() == nested.scheme?.lowercased()
            && source.host?.lowercased() == nested.host?.lowercased()
            && (source.port ?? (source.scheme == "https" ? 443 : 80)) == (nested.port ?? (nested.scheme == "https" ? 443 : 80))
    }

    // A WKDownload keeps the original response, authentication and blob handle.
    // No second GET, cookie export or invocation of JavaScript from PM is needed.
    func start(_ download: WKDownload) {
        guard live.count < 10 else { download.cancel { _ in }; return }
        live[UUID()] = download
        download.delegate = self
        objectWillChange.send()
    }
    private func id(_ download: WKDownload) -> UUID? { live.first(where: { $0.value === download })?.key }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse,
                  suggestedFilename: String, completionHandler: @escaping (URL?) -> Void) {
        guard let key = id(download) else { completionHandler(nil); return }
        choose(download.webView?.window, Self.suggested(suggestedFilename)) { [weak self] url in
            guard let self, self.live[key] === download else { completionHandler(nil); return }
            guard let url, url.isFileURL else {
                self.end(key, .cancelled); completionHandler(nil); return
            }
            let path = url.resolvingSymlinksInPath().standardizedFileURL.path
            guard !self.restricted.contains(where: { path == $0.path || path.hasPrefix($0.path + "/") }),
                  !FileManager.default.fileExists(atPath: url.path),
                  (try? FileManager.default.destinationOfSymbolicLink(atPath: url.path)) == nil,
                  !self.rows.contains(where: { $0.file == url && $0.status == .receiving }) else {
                self.notice = L10n.pick("Выберите другое имя вне папки данных ПМ.", "Choose another filename outside PM storage.")
                self.end(key, .interrupted); completionHandler(nil); return
            }
            guard let stage = try? BrowserDownloadStage(url) else {
                self.notice = L10n.pick("Нет доступа для сохранения. Выберите другую папку.", "Cannot save here. Choose another folder.")
                self.end(key, .interrupted); completionHandler(nil); return
            }
            self.staging[key] = stage
            self.notice = nil
            self.rows.insert(BrowserDownload(id: key, file: url, date: .now, status: .receiving,
                                             bytes: 0, expected: response.expectedContentLength), at: 0)
            self.save()
            self.monitor()
            completionHandler(stage.partial)
        }
    }
    func download(_ download: WKDownload, willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
                  decisionHandler: @escaping (WKDownload.RedirectPolicy) -> Void) {
        guard let url = request.url, NativeBrowserURL.isWebURL(url) else {
            decisionHandler(.cancel)
            if let key = id(download) { end(key, .interrupted) }
            return
        }
        decisionHandler(.allow)
    }

    private func monitor() {
        guard timer == nil else { return }
        timer = Timer.scheduledTimer(withTimeInterval: 0.25, repeats: true) { [weak self] timer in
            MainActor.assumeIsolated {
                guard let self else { timer.invalidate(); return }
                for (key, item) in self.live {
                    guard let index = self.rows.firstIndex(where: { $0.id == key }) else { continue }
                    let bytes = max(0, item.progress.completedUnitCount)
                    if bytes != self.rows[index].bytes { self.rows[index].bytes = bytes }
                    let total = item.progress.totalUnitCount
                    if total > 0 && total != self.rows[index].expected { self.rows[index].expected = total }
                }
            }
        }
    }
    private func end(_ key: UUID, _ outcome: BrowserDownload.Status) {
        guard live.removeValue(forKey: key) != nil else { return }
        var state = cancelling.remove(key) != nil ? BrowserDownload.Status.cancelled : outcome
        let stage = staging.removeValue(forKey: key)
        if state == .finished {
            do {
                guard let stage else { throw CocoaError(.fileNoSuchFile) }
                try stage.publish()
            } catch {
                state = .interrupted
                notice = L10n.pick("Не удалось сохранить файл. Проверьте папку и выберите свободное имя.",
                                   "Could not save the file. Check the folder and choose an unused name.")
            }
        }
        stage?.discard()
        if live.isEmpty { timer?.invalidate(); timer = nil }
        if let i = rows.firstIndex(where: { $0.id == key }) {
            rows[i].status = state
            if state == .finished {
                rows[i].bytes = Int64((try? rows[i].file.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0)
            }
            save()
        } else { objectWillChange.send() }
    }
    func downloadDidFinish(_ download: WKDownload) {
        if let key = id(download) { end(key, .finished) }
    }
    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        if let key = id(download) { end(key, .interrupted) }
    }
    func cancel(_ key: UUID) {
        guard let item = live[key], cancelling.insert(key).inserted else { return }
        item.cancel { [weak self] _ in
            Task { @MainActor in self?.end(key, .cancelled) }
        }
    }
    func clear() {
        rows.removeAll { $0.status != .receiving }
        notice = nil
        save()
    }
    private func save() {
        if rows.count > 100 { rows = rows.filter { $0.status == .receiving } + rows.filter { $0.status != .receiving }.prefix(100) }
        if rows.isEmpty { defaults.removeObject(forKey: name) }
        else if let data = try? JSONEncoder().encode(Array(rows.prefix(100))) { defaults.set(data, forKey: name) }
    }
}
