import AppKit
import CoreImage
import ScreenCaptureKit

/// A region is always expressed relative to the *displayed* image, top left.
enum LiveCrop {
    static func fitted(_ image: CGSize, in area: CGSize) -> CGRect {
        guard image.width > 0, image.height > 0, area.width > 0, area.height > 0 else { return .zero }
        let scale = min(area.width / image.width, area.height / image.height)
        let w = image.width * scale, h = image.height * scale
        return CGRect(x: (area.width - w) / 2, y: (area.height - h) / 2, width: w, height: h)
    }

    static func selection(_ start: CGPoint, _ end: CGPoint, in frame: CGRect) -> CGRect? {
        let rect = CGRect(x: min(start.x, end.x), y: min(start.y, end.y),
                          width: abs(end.x - start.x), height: abs(end.y - start.y)).intersection(frame)
        guard !rect.isNull, rect.width >= 10, rect.height >= 10 else { return nil }
        return CGRect(x: (rect.minX - frame.minX) / frame.width, y: (rect.minY - frame.minY) / frame.height,
                      width: rect.width / frame.width, height: rect.height / frame.height)
    }

    static func apply(_ region: CGRect?, to image: CGImage) -> CGImage? {
        guard let region else { return image }
        let w = CGFloat(image.width), h = CGFloat(image.height)
        let x = ceil(max(0, region.minX) * w), y = ceil(max(0, region.minY) * h)
        let width = floor(min(1, region.maxX) * w) - x
        let height = floor(min(1, region.maxY) * h) - y
        guard width >= 2, height >= 2 else { return nil }
        return image.cropping(to: CGRect(x: x, y: y, width: width, height: height))
    }
}

@MainActor
final class LiveScreenImage: ObservableObject {
    @Published var frame: CGImage?
}

@MainActor
protocol LiveScreenFeed: AnyObject {
    var onSelect: (@MainActor (Bool) -> Void)? { get set }
    var onCancel: (@MainActor (Bool) -> Void)? { get set }
    var onFrame: (@MainActor (CGImage) -> Void)? { get set }
    func present(excluding windows: [Int])
    func stop()
}

@MainActor
final class LiveScreenShare: ObservableObject {
    enum Stage: Equatable { case off, choosing, preview, starting, live }
    @Published private(set) var stage: Stage = .off
    @Published private(set) var available = false
    @Published private(set) var notice: String?
    @Published private(set) var window = false
    @Published var crop: CGRect?
    let preview = LiveScreenImage()
    var authorize: ((UUID?) -> Void)?
    var transmit: ((Data, UUID) -> Void)?
    var allowed: () -> Bool = { false }
    private var source: LiveScreenFeed?
    private var captureID = UUID()
    private var deadline: Task<Void, Never>?
    private var busy: UUID?
    private let encoder = DispatchQueue(label: "pm.screen.jpeg", qos: .userInitiated)
    private(set) var token: UUID?
    var sharing: Bool { stage == .starting || stage == .live }
    var sourceTitle: String {
        if crop != nil { return L10n.pick("Область", "Region") }
        return window ? L10n.pick("Окно", "Window") : L10n.pick("Экран", "Screen")
    }
    var actionLabel: String {
        if sharing { return L10n.pick("Остановить показ", "Stop sharing") }
        return stage == .off ? L10n.pick("Показать экран или окно", "Share a screen or window")
                             : L10n.pick("Отменить показ", "Cancel sharing")
    }

    func choose(excluding windows: [Int], input: LiveScreenFeed? = nil) {
        guard available, allowed(), stage == .off else { return }
        let id = UUID()
        captureID = id
        stage = .choosing
        notice = nil
        let picker = input ?? LiveScreenSource()
        source = picker
        picker.onCancel = { [weak self] error in
            guard let self, self.captureID == id else { return }
            self.end(error: error)
        }
        picker.onSelect = { [weak self] window in
            guard let self, self.captureID == id, self.stage == .choosing else { return }
            self.window = window
            self.limit(id: id, stage: .choosing, seconds: 12)
        }
        picker.onFrame = { [weak self] image in
            guard let self, self.captureID == id else { return }
            self.receive(image)
        }
        picker.present(excluding: windows)
    }

    /// Local preview is the only entry point to a video track. No model or
    /// WebRTC event has a route to begin a screen capture.
    private func receive(_ image: CGImage) {
        guard allowed(), available else { end(); return }
        if stage == .choosing {
            deadline?.cancel()
            stage = .preview
        }
        if stage == .preview {
            preview.frame = image
            return
        }
        guard sharing, let token, busy == nil else { return }
        guard let selected = LiveCrop.apply(crop, to: image) else { end(error: true); return }
        preview.frame = selected
        busy = token
        encoder.async { [weak self] in
            let data = NSBitmapImageRep(cgImage: selected).representation(using: .jpeg, properties: [.compressionFactor: 0.82])
            DispatchQueue.main.async { [weak self] in
                guard let self, self.token == token, self.busy == token else { return }
                self.busy = nil
                guard self.allowed(), let data, data.count <= 1_500_000 else { self.end(error: true); return }
                self.transmit?(data, token)
            }
        }
    }

    func confirm() {
        guard available, allowed(), stage == .preview, let first = preview.frame else { return }
        let token = UUID()
        self.token = token
        stage = .starting
        limit(id: captureID, stage: .starting, seconds: 8)
        authorize?(token)
        receive(first)
    }

    func feedback(_ event: JSONValue) {
        switch event["op"].text {
        case "video":
            available = event["available"].flag
            if !available { end(error: true) }
        case "sharing":
            guard stage == .starting, token?.uuidString == event["id"].text else { return }
            deadline?.cancel()
            stage = .live
        case "unavailable":
            if token?.uuidString == event["id"].text { end(error: true) }
        default: break
        }
    }

    func folded() {
        if stage == .preview || stage == .choosing { end() }
    }

    func end(error: Bool = false) {
        let wasSharing = token != nil
        captureID = UUID()
        token = nil; busy = nil
        deadline?.cancel(); deadline = nil
        if wasSharing { authorize?(nil) }
        source?.stop(); source = nil
        preview.frame = nil; crop = nil
        if stage != .off { stage = .off }
        if error {
            notice = L10n.pick("Показ недоступен. Разговор продолжается.", "Sharing unavailable. You can keep talking.")
        } else if wasSharing {
            notice = L10n.pick("Показ остановлен. Голос работает.", "Sharing stopped. Voice is still on.")
        } else { notice = nil }
    }

    func reset() {
        end()
        available = false
        notice = nil
    }

    private func limit(id: UUID, stage: Stage, seconds: Int) {
        deadline?.cancel()
        deadline = Task { [weak self] in
            do { try await Task.sleep(for: .seconds(seconds)) } catch { return }
            guard let self, self.captureID == id, self.stage == stage else { return }
            self.end(error: true)
        }
    }
}

/// macOS owns the chooser and its permission grant. No titles or window list
/// are sent to the peer. Each picker and stream belongs to exactly one call.
// Only the serial sample queue touches last/lastAt. Lifecycle and UI callbacks
// stay on the main actor, with at most one frame awaiting presentation.
final class LiveScreenSource: NSObject, SCContentSharingPickerObserver, SCStreamOutput, SCStreamDelegate, @unchecked Sendable {
    var onSelect: (@MainActor (Bool) -> Void)?
    var onCancel: (@MainActor (Bool) -> Void)?
    var onFrame: (@MainActor (CGImage) -> Void)?
    @MainActor private var active = false
    @MainActor private var capture: SCStream?
    private let queue = DispatchQueue(label: "pm.screen.capture", qos: .userInitiated)
    private let context = CIContext(options: [.cacheIntermediates: false])
    private let delivery = DispatchSemaphore(value: 1)
    private var last: CGImage?
    private var lastAt: TimeInterval = 0

    static func configuration(_ filter: SCContentFilter) -> SCStreamConfiguration? {
        let area = filter.contentRect.size
        guard area.width >= 2, area.height >= 2 else { return nil }
        let config = SCStreamConfiguration()
        let scale = min(CGFloat(filter.pointPixelScale), 1280 / max(area.width, area.height),
                        720 / min(area.width, area.height))
        config.width = max(2, Int(area.width * scale) & ~1)
        config.height = max(2, Int(area.height * scale) & ~1)
        config.minimumFrameInterval = CMTime(value: 1, timescale: 4)
        config.queueDepth = 3
        config.pixelFormat = kCVPixelFormatType_32BGRA
        config.capturesAudio = false
        config.showsCursor = true
        config.scalesToFit = true
        return config
    }

    @MainActor func present(excluding windows: [Int]) {
        let picker = SCContentSharingPicker.shared
        var config = SCContentSharingPickerConfiguration()
        config.allowedPickerModes = [.singleWindow, .singleDisplay]
        config.excludedWindowIDs = windows.filter { $0 > 0 }
        config.allowsChangingSelectedContent = false
        picker.defaultConfiguration = config
        picker.add(self)
        picker.isActive = true
        active = true
        picker.present()
    }

    @MainActor func stop() {
        guard active else { return }
        active = false
        let picker = SCContentSharingPicker.shared
        picker.remove(self)
        picker.isActive = false
        if let stream = capture {
            capture = nil
            stream.stopCapture { _ in }
        }
        queue.async { [weak self] in self?.last = nil }
    }

    func contentSharingPicker(_ picker: SCContentSharingPicker, didCancelFor stream: SCStream?) {
        DispatchQueue.main.async { [weak self] in self?.onCancel?(false) }
    }
    func contentSharingPickerStartDidFailWithError(_ error: Error) { failed() }

    func contentSharingPicker(_ picker: SCContentSharingPicker, didUpdateWith filter: SCContentFilter, for stream: SCStream?) {
        DispatchQueue.main.async { [weak self] in
            guard let self, self.active else { return }
            guard self.capture == nil, stream == nil, filter.style == .window || filter.style == .display else {
                self.onCancel?(true); return
            }
            guard let config = Self.configuration(filter) else { self.onCancel?(true); return }
            let source = SCStream(filter: filter, configuration: config, delegate: self)
            self.capture = source
            self.onSelect?(filter.style == .window)
            do {
                try source.addStreamOutput(self, type: .screen, sampleHandlerQueue: self.queue)
                source.startCapture { [weak self] error in
                    if error != nil { self?.failed() }
                }
            } catch { self.onCancel?(true) }
        }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) { failed() }

    private func failed() {
        DispatchQueue.main.async { [weak self] in self?.onCancel?(true) }
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sampleBuffer: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .screen, sampleBuffer.isValid,
              let details = CMSampleBufferGetSampleAttachmentsArray(sampleBuffer, createIfNecessary: false)
                as? [[SCStreamFrameInfo: Any]], let raw = details.first?[.status] as? Int,
              let status = SCFrameStatus(rawValue: raw) else { return }
        switch status {
        // ScreenCaptureKit can emit a transient suspension while the picker
        // hands off a new window. No preview or video is possible yet and
        // there is a first-frame timeout. Fail closed on a later suspension.
        case .suspended where last == nil: return
        case .blank, .suspended, .stopped: last = nil; failed(); return
        case .idle where ProcessInfo.processInfo.systemUptime - lastAt < 1: return
        case .idle, .complete, .started: break
        @unknown default: return
        }
        guard delivery.wait(timeout: .now()) == .success else { return }
        if status != .idle, let buffer = sampleBuffer.imageBuffer {
            let image = CIImage(cvPixelBuffer: buffer)
            last = context.createCGImage(image, from: image.extent)
        }
        guard let last else { delivery.signal(); return }
        lastAt = ProcessInfo.processInfo.systemUptime
        DispatchQueue.main.async { [weak self, delivery] in
            defer { delivery.signal() }
            self?.onFrame?(last)
        }
    }
}

extension LiveScreenSource: LiveScreenFeed {}
