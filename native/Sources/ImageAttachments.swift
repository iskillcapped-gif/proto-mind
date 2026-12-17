import AppKit
import CryptoKit
import ImageIO
import SwiftUI

struct NativeImageAttachment: Equatable {
    static let maximumCount = 3
    static let maximumBytes = 4 * 1024 * 1024
    static let maximumTotalBytes = 8 * 1024 * 1024
    static let fields: Set<String> = ["schema", "path", "name", "sha256", "mime_type", "size_bytes", "width", "height"]
    let value: JSONValue
    var name: String { value["name"].text }
    var path: String { value["path"].text }
    var sha256: String { value["sha256"].text }

    init(_ value: JSONValue) throws {
        guard case .object(let fields) = value, Set(fields.keys) == Self.fields,
              value["schema"].text == "proto_mind.native_image.v1",
              value["path"].text.hasPrefix("/"), value["path"].text.utf8.count <= 16_384,
              !value["path"].text.unicodeScalars.contains(where: { $0.value < 32 }),
              !value["path"].text.split(separator: "/").contains(".."),
              value["name"].text == URL(fileURLWithPath: value["path"].text).lastPathComponent,
              value["sha256"].text.count == 64,
              value["sha256"].text.allSatisfy({ "0123456789abcdef".contains($0) }),
              ["image/png", "image/jpeg"].contains(value["mime_type"].text),
              value["size_bytes"] == .number(Double(value["size_bytes"].integer)),
              (1...Self.maximumBytes).contains(value["size_bytes"].integer),
              value["width"] == .number(Double(value["width"].integer)),
              value["height"] == .number(Double(value["height"].integer)),
              (1...16_384).contains(value["width"].integer), (1...16_384).contains(value["height"].integer),
              value["width"].integer * value["height"].integer <= 24_000_000 else {
            throw NativeError.message(L10n.text("Описание изображения не прошло проверку. Ничего не прикреплено."))
        }
        self.value = value
    }

    static func validate(_ values: [JSONValue]) throws {
        guard values.count <= maximumCount else { throw NativeError.message(L10n.text("Можно выбрать до трёх изображений.")) }
        let images = try values.map(Self.init)
        guard Set(images.map(\.path)).count == images.count,
              images.reduce(0, { $0 + $1.value["size_bytes"].integer }) <= maximumTotalBytes else {
            throw NativeError.message(L10n.text("Повторяющиеся изображения или превышен общий лимит 8 МиБ."))
        }
    }
}

struct NativeImagePreview: Identifiable {
    let id = UUID()
    let conversationID: UUID
    let source: NativeImageAttachment
    let thumbnail: NSImage
    /// The verified original, decoded in full only when the picture is magnified past the thumbnail.
    let bytes: Data
    /// The picture's size at 100%, upright: pixels at its recorded DPI (a Retina screenshot is half its pixels).
    let pointSize: CGSize
    let canAttach: Bool
    // Main-chat previews expire on navigation; explicitly bound panel previews retain their owner.
    let requiresSelectedConversation: Bool
    let workspace: String?

    init(_ value: JSONValue, conversationID: UUID, canAttach: Bool, requiresSelectedConversation: Bool = true, workspace: String? = nil) throws {
        guard value["schema"].text == "proto_mind.native_image_preview.v1",
              value["read_only"] == .bool(true), value["no_execution"] == .bool(true) else {
            throw NativeError.message(L10n.text("Предпросмотр изображения не прошёл проверку."))
        }
        let source = try NativeImageAttachment(value["image"])
        let encoded = value["data_base64"].text
        guard encoded.utf8.count <= (NativeImageAttachment.maximumBytes + 2) / 3 * 4,
              let bytes = Data(base64Encoded: encoded), bytes.count == source.value["size_bytes"].integer,
              SHA256.hash(data: bytes).map({ String(format: "%02x", $0) }).joined() == source.sha256,
              let image = CGImageSourceCreateWithData(bytes as CFData, [kCGImageSourceShouldCache: false] as CFDictionary),
              CGImageSourceGetType(image) as String? == (source.value["mime_type"].text == "image/png" ? "public.png" : "public.jpeg"),
              CGImageSourceGetStatus(image) == .statusComplete, CGImageSourceGetCount(image) == 1,
              let properties = CGImageSourceCopyPropertiesAtIndex(image, 0, nil) as? [CFString: Any],
              (properties[kCGImagePropertyPixelWidth] as? Int) == source.value["width"].integer,
              (properties[kCGImagePropertyPixelHeight] as? Int) == source.value["height"].integer,
              let thumbnail = CGImageSourceCreateThumbnailAtIndex(image, 0, [
                kCGImageSourceCreateThumbnailFromImageAlways: true,
                kCGImageSourceCreateThumbnailWithTransform: true,
                kCGImageSourceThumbnailMaxPixelSize: 1440,
                kCGImageSourceShouldCacheImmediately: true
              ] as CFDictionary) else {
            throw NativeError.message(L10n.text("Изображение не декодируется или его SHA-256/размер изменился. Ничего не отправлено."))
        }
        self.source = source
        self.workspace = workspace
        self.thumbnail = NSImage(cgImage: thumbnail, size: .zero)
        self.bytes = bytes
        let turned = (5...8).contains(properties[kCGImagePropertyOrientation] as? Int ?? 1)
        let pixels = CGSize(width: source.value[turned ? "height" : "width"].integer, height: source.value[turned ? "width" : "height"].integer)
        let dpi = (properties[kCGImagePropertyDPIWidth] as? Double).flatMap { (36...720).contains($0) ? $0 : nil } ?? 72
        self.pointSize = CGSize(width: pixels.width * 72 / dpi, height: pixels.height * 72 / dpi)
        self.conversationID = conversationID
        self.canAttach = canAttach
        self.requiresSelectedConversation = requiresSelectedConversation
    }

    /// A preview of bytes PM already holds, such as a library copy, checked like one from the bridge.
    init(bytes: Data, metadata: JSONValue, conversationID: UUID) throws {
        try self.init(.object(["schema": .string("proto_mind.native_image_preview.v1"), "read_only": .bool(true), "no_execution": .bool(true),
                               "image": metadata, "data_base64": .string(bytes.base64EncodedString())]),
                      conversationID: conversationID, canAttach: false, requiresSelectedConversation: false)
    }

    /// The whole picture at full resolution and upright, from bytes this preview already verified.
    static func fullResolution(_ bytes: Data) -> CGImage? {
        guard let source = CGImageSourceCreateWithData(bytes as CFData, [kCGImageSourceShouldCache: false] as CFDictionary),
              let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
              let width = properties[kCGImagePropertyPixelWidth] as? Int, let height = properties[kCGImagePropertyPixelHeight] as? Int else { return nil }
        return CGImageSourceCreateThumbnailAtIndex(source, 0, [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceThumbnailMaxPixelSize: max(width, height),
            kCGImageSourceShouldCacheImmediately: true,
        ] as CFDictionary)
    }
}

struct ImageAttachmentPreviewView: View {
    @ObservedObject var model: AppModel
    let preview: NativeImagePreview
    @WorkspaceDismiss private var dismiss
    @State private var error: String?
    @StateObject private var zoom = ImageZoomModel()

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            GeometryReader { box in
                ScrollView {
                    VStack(alignment: .leading, spacing: 12) {
                        AttachmentHeading(name: preview.source.name, symbol: "photo", summary:
                            "\(preview.source.value["width"].integer) × \(preview.source.value["height"].integer) · \(ByteCountFormatter.string(fromByteCount: Int64(preview.source.value["size_bytes"].integer), countStyle: .binary))",
                            path: preview.source.path, sha: preview.source.sha256)
                        ZoomableImage(preview: preview, zoom: zoom, inset: 10, label: L10n.format("Локальный предпросмотр \(preview.source.name)"))
                            .frame(maxWidth: .infinity).frame(height: max(160, box.size.height - (box.size.width < 440 ? 236 : 194)))
                            .background(PanelDesign.fill, in: RoundedRectangle(cornerRadius: 12))
                            .clipShape(RoundedRectangle(cornerRadius: 12))
                        ImageZoomControls(zoom: zoom).frame(maxWidth: .infinity)
                        Text(preview.canAttach ? model.imageDestinationNotice(for: preview.conversationID) : L10n.pick("Оригинал проверен по контрольной сумме. Это локальный просмотр.", "The original matches the saved checksum. This is a local preview."))
                            .font(.callout).foregroundStyle(.secondary)
                        if preview.canAttach {
                            Text(L10n.pick("При отправке модель получит оригинал с метаданными. Проверьте, нет ли в нём личных данных.", "The model receives the original image with its metadata when you send. Check for sensitive details."))
                                .font(.caption).foregroundStyle(.secondary)
                            Text(L10n.pick("PNG или JPEG · до 4 МиБ на файл · до 3 файлов и 8 МиБ всего", "PNG or JPEG · up to 4 MiB per file · 3 files and 8 MiB total"))
                                .font(.caption).foregroundStyle(.secondary)
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading)
                }.scrollBounceBehavior(.basedOnSize)
            }
            if let error { Text(error).font(.callout).foregroundStyle(.orange) }
            Divider()
            PanelWrap(trailing: true) {
                Button(preview.canAttach ? L10n.text("Отмена") : L10n.text("Готово")) { dismiss() }.keyboardShortcut(.cancelAction)
                    .buttonStyle(PanelActionStyle())
                if preview.canAttach {
                    Button(L10n.pick("Прикрепить", "Attach")) {
                        do { try model.attachImage(preview); dismiss() }
                        catch { self.error = error.localizedDescription }
                    }.keyboardShortcut(.defaultAction).buttonStyle(PanelActionStyle(prominent: true))
                        .disabled(!model.canEditAttachments(for: preview.conversationID))
                }
            }
        }.padding(18).workspacePageSize(width: 740, height: 620)
    }
}

/// Images attached to the draft, shown as pictures the way chat apps show them: a click opens the
/// checked local preview, the round corner button takes the image out of the message.
struct PendingImageAttachmentsView: View {
    @ObservedObject var model: AppModel
    var conversationID: UUID? = nil
    @Environment(\.workspacePresentations) private var presentations
    private var context: ConversationComposerContext { ConversationComposerContext(app: model, id: conversationID ?? model.selectedID) }
    static let tileHeight: CGFloat = 64

    var body: some View {
        let destination = model.imageDestination(for: context.id)
        let editable = context.canEditAttachments && !model.loadingImagePreview && !model.checkingAttachments(context.id)
        VStack(alignment: .leading, spacing: 6) {
            ScrollView(.horizontal) {
                HStack(spacing: 8) {
                    ForEach(Array((context.conversation?.pendingImages ?? []).enumerated()), id: \.offset) { _, image in
                        AttachedImageThumbnail(image: image, existing: model.imageThumbnails[image["sha256"].text], tileHeight: Self.tileHeight,
                                               help: "\(image["name"].text) · \(image["width"].integer) × \(image["height"].integer)\n\(destination.notice)") {
                            Task { await model.previewImage(image["path"].text, expectedSHA: image["sha256"].text, canAttach: false, conversationID: context.id, in: presentations) }
                        }
                        .overlay(alignment: .topTrailing) {
                            PictureRemoveButton(label: L10n.format("Убрать изображение \(image["name"].text)")) {
                                model.removeConversationAttachment(image["path"].text, kind: .image, conversationID: context.id)
                            }.padding(4)
                        }
                    }
                }
            }.frame(height: Self.tileHeight).scrollIndicators(.hidden)
            // Where images go on Send is in each picture's tooltip; only a reason they would not
            // reach the model is spelled out. Split-view minimum-width probes must not turn this
            // notice into a tall fixedSize column and push the whole window outside its bounds.
            if !destination.ready {
                Text(destination.notice).font(.caption).foregroundStyle(.orange)
                    .lineLimit(3).help(destination.notice)
            }
        }.disabled(!editable).opacity(editable ? 1 : 0.6).padding(.horizontal, 12).padding(.top, 12)
    }
}

/// The small round button in a picture's corner that takes it out of the message.
private struct PictureRemoveButton: View {
    let label: String
    let action: () -> Void
    @State private var hovering = false

    var body: some View {
        Button(action: action) {
            Image(systemName: "xmark").font(.system(size: 8, weight: .bold)).foregroundStyle(.white)
                .frame(width: 18, height: 18)
                .background(Circle().fill(Color.black.opacity(hovering ? 0.85 : 0.6)))
                .overlay(Circle().strokeBorder(Color.white.opacity(0.35), lineWidth: 0.5))
                .contentShape(Circle())
        }
        .buttonStyle(.plain).onHover { hovering = $0 }
        .help(L10n.text("Убрать изображение из сообщения")).accessibilityLabel(label)
    }
}

/// Pictures of attached images for the transcript. A picture is read from the original file only
/// while it still has the size and SHA-256 recorded at attachment, otherwise from PM's library copy,
/// and is kept in memory.
@MainActor
enum AttachmentThumbnails {
    private static var cache: [String: NSImage] = [:]
    private static var order: [String] = []
    /// PM's copies of sent attachments (`AttachmentLibraryStore`), for originals moved or deleted since.
    static var library: URL?

    static func cached(_ sha: String) -> NSImage? { cache[sha] }

    static func forget(_ sha: String) {
        cache[sha] = nil
        order.removeAll { $0 == sha }
    }

    static func load(_ metadata: JSONValue) async -> NSImage? {
        let sha = metadata["sha256"].text
        if let image = cache[sha] { return image }
        let path = metadata["path"].text, size = metadata["size_bytes"].integer, library = library
        let type = metadata["mime_type"].text == "image/png" ? "public.png" : "public.jpeg"
        let picture = await Task.detached(priority: .utility) { () -> CGImage? in
            func picture(_ url: URL) -> CGImage? {
                guard (1...NativeImageAttachment.maximumBytes).contains(size),
                      let values = try? url.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey]),
                      values.isRegularFile == true, values.isSymbolicLink != true, values.fileSize == size,
                      let data = try? Data(contentsOf: url), data.count == size,
                      SHA256.hash(data: data).map({ String(format: "%02x", $0) }).joined() == sha,
                      let source = CGImageSourceCreateWithData(data as CFData, [kCGImageSourceShouldCache: false] as CFDictionary),
                      CGImageSourceGetType(source) as String? == type else { return nil }
                return CGImageSourceCreateThumbnailAtIndex(source, 0, [
                    kCGImageSourceCreateThumbnailFromImageAlways: true,
                    kCGImageSourceCreateThumbnailWithTransform: true,
                    kCGImageSourceThumbnailMaxPixelSize: 640,
                    kCGImageSourceShouldCacheImmediately: true,
                ] as CFDictionary)
            }
            return picture(URL(fileURLWithPath: path)) ?? library.flatMap { AttachmentLibraryStore.copy(of: sha, in: $0) }.flatMap(picture)
        }.value
        guard let picture else { return nil }
        let image = NSImage(cgImage: picture, size: .zero)
        cache[sha] = image
        order.append(sha)
        if order.count > 40 { cache[order.removeFirst()] = nil }
        return image
    }
}

/// A message's attached images as a row of pictures, like other chat apps show them.
struct AttachedImagesRow: View {
    let images: [JSONValue]
    var existing: (String) -> NSImage? = { _ in nil }
    let open: (JSONValue) -> Void

    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            ForEach(Array(images.enumerated()), id: \.offset) { _, image in
                AttachedImageThumbnail(image: image, existing: existing(image["sha256"].text),
                                       maxSize: images.count > 1 ? CGSize(width: 180, height: 130) : CGSize(width: 260, height: 180)) { open(image) }
            }
        }
    }
}

/// An attached image shown as a picture in its message; a click opens the checked local preview.
/// Its size comes from the recorded dimensions, so the transcript does not jump while it loads.
struct AttachedImageThumbnail: View {
    let image: JSONValue
    var existing: NSImage? = nil
    var maxSize = CGSize(width: 260, height: 180)
    /// A fixed height, as in the composer's row of pictures; the width follows the picture's proportions within bounds.
    var tileHeight: CGFloat? = nil
    var help: String? = nil
    let open: () -> Void
    @State private var picture: NSImage?

    private var size: CGSize {
        let width = Double(max(1, image["width"].integer)), height = Double(max(1, image["height"].integer))
        if let tileHeight {
            return CGSize(width: min(tileHeight * 2, max(tileHeight * 0.75, tileHeight * width / height)), height: tileHeight)
        }
        let scale = min(1, maxSize.width / width, maxSize.height / height)
        return CGSize(width: max(40, width * scale), height: max(30, height * scale))
    }

    var body: some View {
        Button(action: open) {
            ZStack {
                if let shown = picture ?? existing ?? AttachmentThumbnails.cached(image["sha256"].text) {
                    Image(nsImage: shown).resizable().scaledToFill()
                } else {
                    Color.primary.opacity(0.06)
                    Image(systemName: "photo").font(.system(size: 18)).foregroundStyle(.tertiary)
                }
            }
            .frame(width: size.width, height: size.height)
            .clipShape(RoundedRectangle(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(Color.primary.opacity(0.1)))
            .contentShape(RoundedRectangle(cornerRadius: 10))
        }
        .buttonStyle(.plain)
        .help(help ?? "\(image["name"].text) · \(image["width"].integer) × \(image["height"].integer)")
        .accessibilityLabel(image["name"].text)
        .task(id: image["sha256"].text) {
            if existing == nil, picture == nil, AttachmentThumbnails.cached(image["sha256"].text) == nil { picture = await AttachmentThumbnails.load(image) }
        }
    }
}
