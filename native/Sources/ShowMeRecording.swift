import AppKit
import AVFoundation
import ScreenCaptureKit

/// A recording has one destination and one completion, including permission
/// errors, system stop, panel close and the automatic time limit.
@MainActor
final class ShowMeRecording {
    private var handle: AnyObject?
    private var timer: Task<Void, Never>?
    private var stopping = false
    private var finished: Result<URL, Error>?
    private var observers = [CheckedContinuation<URL, Error>]()
    var onFinish: ((Result<URL, Error>) -> Void)?

    static var supported: Bool {
        if #available(macOS 15, *) { return true }
        return false
    }

    static var unavailable: Error {
        NativeError.message(L10n.pick("Для встроенной записи нужна macOS 15. Можно открыть готовый файл.",
                                       "Built-in capture requires macOS 15. You can import an existing file."))
    }

    static func displayID(_ screen: NSScreen?) -> CGDirectDisplayID? {
        (screen?.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber)?.uint32Value
    }

    private func complete(_ result: Result<URL, Error>) {
        guard finished == nil else { return }
        finished = result
        timer?.cancel()
        handle = nil
        for observer in observers { observer.resume(with: result) }
        observers.removeAll()
        onFinish?(result)
        onFinish = nil
    }

    private func start(_ filter: SCContentFilter, file: URL, microphone: Bool, limit: Int) async throws {
        guard #available(macOS 15, *) else { throw Self.unavailable }
        try Task.checkCancellation()
        guard !stopping, finished == nil, handle == nil else { throw CancellationError() }
        let output = ShowMeRecorder(filter: filter, file: file, microphone: microphone) { [weak self] in self?.complete($0) }
        handle = output
        do {
            try await output.start()
            guard !stopping, finished == nil, !Task.isCancelled else {
                try? await output.stop()
                throw CancellationError()
            }
            timer = Task { [weak self] in
                do { try await Task.sleep(for: .seconds(limit)) } catch { return }
                _ = try? await self?.stop()
            }
        } catch {
            complete(.failure(error))
            throw error
        }
    }

    func recordDisplay(id: CGDirectDisplayID, excluding controls: Int, file: URL, microphone: Bool) async throws {
        guard #available(macOS 15, *) else { throw Self.unavailable }
        if microphone, !(await AVCaptureDevice.requestAccess(for: .audio)) {
            throw NativeError.message(L10n.pick("Для записи голоса разрешите микрофон в настройках Mac или выключите его здесь.",
                                                 "Allow microphone access in System Settings or turn it off here."))
        }
        try Task.checkCancellation()
        let shareable = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        guard let display = shareable.displays.first(where: { $0.displayID == id }) else {
            throw NativeError.message(L10n.pick("Экран отключён. Выберите другой.", "The display disconnected. Choose another one."))
        }
        let excluded = shareable.windows.filter { Int($0.windowID) == controls }
        let filter = SCContentFilter(display: display, excludingWindows: excluded)
        try await start(filter, file: file, microphone: microphone, limit: ShowMeClip.maxInterval / 1000)
    }

    /// The agent never chooses the display or a personal app. Resolve the
    /// owning process again at start, even if a window id has been recycled.
    static func eligible(executable: URL?, checkout: URL) -> Bool {
        guard let executable else { return false }
        return executable.resolvingSymlinksInPath().standardizedFileURL.path.hasPrefix(checkout.resolvingSymlinksInPath().standardizedFileURL.path + "/")
    }

    static func windows(in checkout: URL) async throws -> [SCWindow] {
        guard #available(macOS 15, *) else { throw unavailable }
        let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: true)
        return content.windows.filter { window in
            guard let pid = window.owningApplication?.processID, pid != getpid(), window.isOnScreen,
                  window.frame.width >= 24, window.frame.height >= 24,
                  let app = NSRunningApplication(processIdentifier: pid), !app.isTerminated else { return false }
            return eligible(executable: app.executableURL, checkout: checkout)
        }
    }

    func recordTestWindow(id: Int, in checkout: URL, file: URL) async throws {
        guard let window = try await Self.windows(in: checkout).first(where: { Int($0.windowID) == id }) else {
            throw NativeError.message("Choose a visible window belonging to a test executable built inside this checkout.")
        }
        try await start(SCContentFilter(desktopIndependentWindow: window), file: file, microphone: false, limit: 30)
    }

    func stop() async throws -> URL {
        if let finished { return try finished.get() }
        if !stopping {
            stopping = true
            timer?.cancel()
            guard #available(macOS 15, *), let output = handle as? ShowMeRecorder else {
                complete(.failure(CancellationError()))
                throw CancellationError()
            }
            timer = Task { [weak self] in
                do { try await Task.sleep(for: .seconds(10)) } catch { return }
                self?.complete(.failure(ShowMeClip.invalid))
            }
            do { try await output.stop() }
            catch { complete(.failure(error)) }
        }
        if let finished { return try finished.get() }
        return try await withCheckedThrowingContinuation { observers.append($0) }
    }
}

@available(macOS 15, *)
private final class ShowMeRecorder: NSObject, SCRecordingOutputDelegate, SCStreamDelegate {
    let file: URL
    private let completion: @MainActor (Result<URL, Error>) -> Void
    private var stream: SCStream!
    private var recording: SCRecordingOutput!

    init(filter: SCContentFilter, file: URL, microphone: Bool, completion: @escaping @MainActor (Result<URL, Error>) -> Void) {
        self.file = file
        self.completion = completion
        super.init()
        let settings = SCStreamConfiguration()
        let size = filter.contentRect.size
        let factor = min(CGFloat(filter.pointPixelScale), 2560 / max(1, size.width, size.height))
        settings.width = max(2, Int(size.width * factor / 2) * 2)
        settings.height = max(2, Int(size.height * factor / 2) * 2)
        settings.minimumFrameInterval = CMTime(value: 1, timescale: 30)
        settings.pixelFormat = kCVPixelFormatType_32BGRA
        settings.showsCursor = true
        settings.showMouseClicks = true
        settings.captureMicrophone = microphone
        settings.capturesAudio = false
        stream = SCStream(filter: filter, configuration: settings, delegate: self)
        let config = SCRecordingOutputConfiguration()
        config.outputURL = file
        config.outputFileType = .mp4
        config.videoCodecType = .h264
        recording = SCRecordingOutput(configuration: config, delegate: self)
    }

    func start() async throws {
        try stream.addRecordingOutput(recording)
        try await stream.startCapture()
    }
    func stop() async throws { try await stream.stopCapture() }

    func recordingOutputDidFinishRecording(_ recordingOutput: SCRecordingOutput) {
        Task { @MainActor in completion(.success(file)) }
    }
    func recordingOutput(_ recordingOutput: SCRecordingOutput, didFailWithError error: Error) {
        let current = stream
        Task { @MainActor in
            try? await current?.stopCapture()
            completion(.failure(error))
        }
    }
    func stream(_ stream: SCStream, didStopWithError error: Error) {
        Task { @MainActor in completion(.failure(error)) }
    }
}
