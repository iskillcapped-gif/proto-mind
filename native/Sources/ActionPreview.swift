import AppKit
import Combine
import ImageIO
import UniformTypeIdentifiers
import WebKit

/// One ephemeral surface per running conversation. In particular this is never
/// part of a message, tool result, activity item, work log or window layout.
@MainActor
final class ActionPreview: ObservableObject {
    enum Source: Equatable {
        case browser(UUID)
        case computer(pid_t?)
        case codex(String)
    }

    enum Action {
        case open, inspect, click, type, select, scroll, drag, move, key, zoom, wait, secondary

        var title: String {
            switch self {
            case .open: L10n.pick("Переход", "Navigation")
            case .inspect: L10n.pick("Просмотр", "Inspect")
            case .click: L10n.pick("Нажатие", "Click")
            case .type: L10n.pick("Ввод текста", "Typing")
            case .select: L10n.pick("Выбор", "Selection")
            case .scroll: L10n.pick("Прокрутка", "Scroll")
            case .drag: L10n.pick("Перетаскивание", "Drag")
            case .move: L10n.pick("Курсор", "Pointer")
            case .key: L10n.pick("Клавиши", "Keyboard")
            case .zoom: L10n.pick("Увеличение", "Zoom")
            case .wait: L10n.pick("Ожидание", "Waiting")
            case .secondary: L10n.pick("Действие", "Action")
            }
        }

        static func computer(_ name: String) -> Self? {
            switch name {
            case "get_app_state": .inspect
            case "click", "double_click", "triple_click", "right_click", "middle_click", "mouse_down", "mouse_up": .click
            case "move", "cursor_position": .move
            case "drag": .drag
            case "scroll": .scroll
            case "type_text", "type", "set_value": .type
            case "select_text": .select
            case "key", "hold_key", "press_key": .key
            case "perform_secondary_action": .secondary
            case "wait": .wait
            default: nil
            }
        }
    }

    struct Frame {
        let image: CGImage
        /// Bounds in the agent's full-resolution coordinates, before downsampling or zoom.
        let pixels: CGRect

        func unitPoint(_ point: CGPoint?) -> CGPoint? {
            guard let point, pixels.width > 0, pixels.height > 0, pixels.contains(point) else { return nil }
            return CGPoint(x: (point.x - pixels.minX) / pixels.width, y: (point.y - pixels.minY) / pixels.height)
        }

        nonisolated static func decode(_ encoded: String, region: CGRect? = nil) -> Frame? {
            guard !encoded.isEmpty, encoded.utf8.count <= 4 * 1024 * 1024,
                  let data = Data(base64Encoded: encoded),
                  let source = CGImageSourceCreateWithData(data as CFData, nil),
                  let type = CGImageSourceGetType(source) as String?,
                  [UTType.jpeg.identifier, UTType.png.identifier, UTType.webP.identifier].contains(type),
                  let info = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [String: Any],
                  let width = info[kCGImagePropertyPixelWidth as String] as? Int,
                  let height = info[kCGImagePropertyPixelHeight as String] as? Int,
                  (1...16384).contains(width), (1...16384).contains(height), width * height <= 40_000_000,
                  let image = CGImageSourceCreateThumbnailAtIndex(source, 0, [
                      kCGImageSourceCreateThumbnailFromImageAlways: true,
                      kCGImageSourceThumbnailMaxPixelSize: 1200,
                      kCGImageSourceShouldCacheImmediately: true
                  ] as CFDictionary) else { return nil }
            return Frame(image: image, pixels: region ?? CGRect(x: 0, y: 0, width: width, height: height))
        }
    }

    struct Item {
        let id: UUID
        let source: Source
        var title: String
        let action: Action
        var frame: Frame?
        var marker: CGPoint?
        var waiting: Bool
        var failed = false
        var pixelPoint: CGPoint?
        var browserHit: BrowserHit?
        var isBrowser: Bool { if case .browser = source { return true }; return false }
    }

    struct BrowserHit {
        let action: Action
        let marker: CGPoint
        let revision: Int
        let urlHash: Int?
        let bounds: CGRect
        let until = ContinuousClock.now.advanced(by: .seconds(2))
    }

    @Published private(set) var item: Item?
    private var expires: Task<Void, Never>?
    private var pending: Task<Void, Never>?
    private var decoding: Task<Void, Never>?

    @discardableResult
    func begin(_ source: Source, _ title: String, _ action: Action, point: CGPoint? = nil,
               waiting: Bool = false, reuse: Bool = true) -> UUID {
        pending?.cancel()
        expires?.cancel()
        if !reuse || item?.source != source { decoding?.cancel(); decoding = nil }
        let prior = reuse && item?.source == source ? item?.frame : nil
        let id = UUID()
        item = Item(id: id, source: source, title: title, action: action, frame: prior,
                    marker: prior?.unitPoint(point), waiting: waiting, pixelPoint: point)
        // Keep the latest observation while the agent reasons. A long-running
        // unrelated task must not leave private pixels on display indefinitely.
        expires = Task { @MainActor [weak self] in
            do { try await Task.sleep(for: .seconds(45)) } catch { return }
            if self?.item?.id == id { self?.clear() }
        }
        return id
    }

    func page(_ tab: NativeBrowserTab, action: Action, target: BrowserHit?) -> UUID {
        // An automatic inspect often arrives before WebKit has even painted
        // the click. Preserve its hint only on the same page and viewport.
        let source = Source.browser(tab.id)
        let recent = action == .inspect && item?.source == source ? item?.browserHit : nil
        let hit = (target ?? recent).flatMap { hit in
            hit.until > .now && hit.revision == tab.navigationRevision &&
                hit.urlHash == tab.webView.url?.hashValue &&
                tab.webView.bounds == hit.bounds && !tab.webView.isLoading ? hit : nil
        }
        let id = begin(source, tab.webView.url?.host ?? L10n.pick("Браузер", "Browser"),
                       hit?.action ?? action, waiting: true, reuse: action != .open && !tab.webView.isLoading)
        item?.browserHit = hit
        return id
    }

    func refresh(_ id: UUID, _ operation: @escaping @MainActor () async -> Void) {
        guard item?.id == id else { return }
        pending?.cancel()
        pending = Task { @MainActor in
            guard !Task.isCancelled else { return }
            await operation()
        }
    }

    func show(_ frame: Frame?, for id: UUID, title: String? = nil, marker: CGPoint? = nil) {
        guard var current = item, current.id == id else { return }
        current.waiting = false
        current.frame = frame
        current.marker = frame == nil ? nil : marker
        if let title { current.title = title }
        item = current
    }

    func clear() {
        decoding?.cancel(); decoding = nil
        pending?.cancel(); pending = nil
        expires?.cancel(); expires = nil
        if item != nil { item = nil }
    }

    func decode(_ encoded: String, for id: UUID, region: CGRect? = nil) {
        guard let current = item, current.id == id else { return }
        decoding?.cancel()
        let source = current.source
        decoding = Task { @MainActor [weak self] in
            guard !Task.isCancelled else { return }
            let frame = await Task.detached(priority: .utility) { Frame.decode(encoded, region: region) }.value
            // A quick click after a screenshot must not cancel that screenshot.
            // A later screenshot, another app or Stop invalidates the decoder.
            guard !Task.isCancelled, let self, let latest = self.item, latest.source == source else { return }
            self.show(frame, for: latest.id, marker: latest.id == id ? nil : frame?.unitPoint(latest.pixelPoint))
            self.decoding = nil
        }
    }

    func codex(_ event: JSONValue) {
        let app = event["app"].text
        guard !app.isEmpty, app.count <= 120, let action = Action.computer(event["action"].text),
              ["start", "done", "failed"].contains(event["phase"].text) else { return }
        var point: CGPoint?
        if action == .click || action == .drag, case .number(let x) = event["x"],
           case .number(let y) = event["y"] { point = CGPoint(x: x, y: y) }
        let failed = event["phase"].text == "failed"
        let id = begin(.codex(app), app, action, point: failed ? nil : point,
                       waiting: event["phase"].text == "start" || !event["frame"].text.isEmpty)
        if failed { item?.failed = true; return }
        if event["phase"].text == "done", !event["frame"].text.isEmpty {
            decode(event["frame"].text, for: id)
        }
    }

    func computerCapture(_ result: JSONValue, mapping: ComputerCapture, zoom: Bool = false) {
        let prefix = "data:image/jpeg;base64,"
        let url = result["image_url"].text
        guard url.hasPrefix(prefix) else { return }
        let region = result["region"].items.map(\.integer)
        let pixels = region.count == 4 ? CGRect(x: region[0], y: region[1],
                                               width: region[2] - region[0], height: region[3] - region[1]) : nil
        let id = begin(.computer(mapping.pid), mapping.app ?? L10n.pick("Экран", "Screen"),
                       zoom ? .zoom : .inspect, waiting: true)
        decode(String(url.dropFirst(prefix.count)), for: id, region: pixels)
    }

    func step(_ step: ComputerUseController.Step, at point: CGPoint?, mapping: ComputerCapture?) {
        guard let action = Action.computer(step.action) else { return }
        var pixel: CGPoint?
        if let point, let position = mapping?.pixel(point) { pixel = CGPoint(x: position.x, y: position.y) }
        begin(.computer(mapping?.pid), mapping?.app ?? L10n.pick("Экран", "Screen"), action, point: pixel)
    }
}

extension AppModel {
    func receiveComputerPreview(_ event: JSONValue, state: ConversationExecution) {
        let request = event["request_id"].text
        guard UUID(uuidString: event["conversation_id"].text) == state.conversationID,
              executions[state.conversationID] === state,
              let source = try? requireWorkspaceTurn(state, request), source.provider == "codex" else { return }
        let previous = state.preview.item?.id
        state.preview.codex(event)
        guard let walk = duck.walk, let item = state.preview.item, item.id != previous else { return }
        if item.failed { walk.release(request) }
        else if event["phase"].text == "start" { walk.codex(item, request: request) }
    }
}
