import AppKit
import SwiftUI

enum WorkspaceMenuDirection { case above, below }

// Composer menus stay above their button; header menus stay below it. Both use
// the available part of their owning surface, with scrolling for long lists.
enum ComposerPopoverPlacement {
    static func frame(anchor: CGRect, screen: CGRect, size: CGSize, trailing: Bool, confinedToColumn: Bool = false, columnWidth: CGFloat? = nil,
                      direction: WorkspaceMenuDirection = .above) -> CGRect {
        guard !screen.isNull, screen.width > 16, screen.height > 16 else { return .zero }
        let bounds = screen.insetBy(dx: 8, dy: 8)
        let column = confinedToColumn ? bounds.intersection(CGRect(x: anchor.minX, y: bounds.minY, width: columnWidth ?? anchor.width, height: bounds.height)) : bounds
        guard !column.isNull, column.width > 0 else { return .zero }
        let width = min(size.width, column.width)
        let edge = direction == .above ? min(bounds.maxY, max(bounds.minY, anchor.maxY + 8))
            : max(bounds.minY, min(bounds.maxY, anchor.minY - 8))
        let height = max(0, min(size.height, direction == .above ? bounds.maxY - edge : edge - bounds.minY))
        let bottom = direction == .above ? edge : edge - height
        let left = trailing ? anchor.maxX - width : anchor.minX
        return CGRect(x: min(max(left, column.minX), column.maxX - width), y: bottom, width: width, height: height)
    }
}

extension View {
    func composerPopover<Content: View>(isPresented: Binding<Bool>, width: CGFloat = 300, trailing: Bool = false, confinedToColumn: Bool = false, columnWidth: CGFloat? = nil,
                                       direction: WorkspaceMenuDirection = .above,
                                       @ViewBuilder content: @escaping () -> Content) -> some View {
        background(ComposerPopoverAnchor(isPresented: isPresented, width: width, trailing: trailing, confinedToColumn: confinedToColumn, columnWidth: columnWidth, direction: direction, content: content))
    }
}

private struct ComposerPopoverAnchor<Content: View>: NSViewRepresentable {
    @Binding var isPresented: Bool
    @Environment(\.workspacePresentations) private var presentations
    @Environment(\.desktopGlass) private var desktopGlass
    @Environment(\.workspaceMenuBounds) private var menuBounds
    @Environment(\.workspaceChrome) private var chrome
    @Environment(\.isEnabled) private var enabled
    let width: CGFloat
    let trailing: Bool
    let confinedToColumn: Bool
    let columnWidth: CGFloat?
    let direction: WorkspaceMenuDirection
    @ViewBuilder let content: () -> Content

    func makeCoordinator() -> Coordinator { Coordinator() }
    func makeNSView(context: Context) -> NSView { NSView() }
    func updateNSView(_ view: NSView, context: Context) {
        let coordinator = context.coordinator
        coordinator.dismiss = { isPresented = false }
        if isPresented && enabled {
            // Hosting updates cannot synchronously change the source SwiftUI tree.
            DispatchQueue.main.async { [weak view, weak coordinator] in
                guard let view, let coordinator, isPresented else { return }
                coordinator.show(anchor: view, width: width, trailing: trailing, confinedToColumn: confinedToColumn, columnWidth: columnWidth,
                                 direction: direction, menuBounds: menuBounds, chrome: chrome,
                                 content: AnyView(content().environment(\.workspacePresentations, presentations).environment(\.desktopGlass, desktopGlass)
                                    .environment(\.workspaceMenuBounds, menuBounds).environment(\.workspaceChrome, chrome)))
            }
        } else {
            coordinator.close()
            if isPresented { DispatchQueue.main.async { coordinator.dismiss?() } }
        }
    }
    static func dismantleNSView(_ view: NSView, coordinator: Coordinator) { coordinator.close() }

    final class Panel: NSPanel {
        override var canBecomeKey: Bool { true }
        override var canBecomeMain: Bool { false }
    }

    @MainActor final class Coordinator {
        var dismiss: (() -> Void)?
        private var panel: Panel?
        private var monitor: Any?
        private var observers: [NSObjectProtocol] = []
        private weak var priorResponder: NSResponder?
        private weak var owner: NSWindow?
        private weak var chrome: WorkspacePanelChrome?
        private let chromeHold = UUID()

        func show(anchor: NSView, width: CGFloat, trailing: Bool, confinedToColumn: Bool, columnWidth: CGFloat?,
                  direction: WorkspaceMenuDirection, menuBounds: WorkspaceMenuBounds?, chrome: WorkspacePanelChrome?, content: AnyView) {
            guard let window = anchor.window, let screen = window.screen else { return }
            let rect = window.convertToScreen(anchor.convert(anchor.bounds, to: nil))
            let bounds = screen.visibleFrame.intersection(window.convertToScreen(window.contentLayoutRect))
                .intersection(menuBounds?.frame(in: window) ?? window.frame)
            let fittedWidth = min(width, confinedToColumn ? (columnWidth ?? rect.width) : width, max(0, bounds.width - 16))
            // Reuse the measured height while the menu is open. Measuring a new, unselected
            // copy here on each AppModel change would resize an open tab to the default tab.
            let height = panel?.frame.height ?? NSHostingController(rootView: content.frame(width: fittedWidth))
                .sizeThatFits(in: CGSize(width: fittedWidth, height: 10000)).height
            func placement(_ height: CGFloat) -> CGRect {
                ComposerPopoverPlacement.frame(anchor: rect, screen: bounds,
                    size: CGSize(width: fittedWidth, height: ceil(height)), trailing: trailing,
                    confinedToColumn: confinedToColumn, columnWidth: columnWidth, direction: direction)
            }
            let frame = placement(height)
            guard frame.width > 0, frame.height > 0 else { dismiss?(); return }
            let shape = RoundedRectangle(cornerRadius: 15, style: .continuous)
            let root = AnyView(
                ScrollView {
                    content.frame(maxWidth: .infinity, alignment: .leading)
                        .background { [weak self] in
                            GeometryReader { [weak self] proxy in
                                Color.clear.onChange(of: proxy.size, initial: true) { [weak self] _, size in
                                    guard let panel = self?.panel else { return }
                                    let next = placement(size.height)
                                    guard next.height > 0, abs(next.height - panel.frame.height) >= 0.5 else { return }
                                    DispatchQueue.main.async { [weak self, weak panel] in
                                        guard let panel, self?.panel === panel else { return }
                                        panel.setFrame(next, display: true)
                                    }
                                }
                            }
                        }
                }.scrollBounceBehavior(.basedOnSize)
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                    .background(.regularMaterial, in: shape)
                    .overlay(shape.strokeBorder(PanelDesign.border).allowsHitTesting(false))
                    .clipShape(shape)
            )
            if let panel {
                (panel.contentView as? NSHostingView<AnyView>)?.rootView = root
                if panel.frame != frame { panel.setFrame(frame, display: true) }
                return
            }
            let panel = Panel(contentRect: frame, styleMask: [.borderless], backing: .buffered, defer: false)
            panel.isReleasedWhenClosed = false
            panel.isOpaque = false
            panel.backgroundColor = .clear
            panel.hasShadow = true
            panel.level = .popUpMenu
            let host = NSHostingView(rootView: root)
            host.sizingOptions = []
            panel.contentView = host
            self.panel = panel
            owner = window
            self.chrome = chrome; chrome?.hold(chromeHold, while: true)
            priorResponder = window.firstResponder
            window.addChildWindow(panel, ordered: .above)
            panel.makeKeyAndOrderFront(nil)
            monitor = NSEvent.addLocalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown, .otherMouseDown, .keyDown]) { [weak self] event in
                guard let self, let panel = self.panel else { return event }
                if event.type == .keyDown {
                    if event.keyCode == 53 { self.dismiss?(); self.close(); return nil }
                } else if event.window !== panel {
                    let anchorClicked = event.window === window && rect.contains(window.convertPoint(toScreen: event.locationInWindow))
                    self.dismiss?(); self.close()
                    if anchorClicked { return nil }
                }
                return event
            }
            for name in [NSWindow.didResizeNotification, NSWindow.didMoveNotification, NSWindow.willCloseNotification] {
                observers.append(NotificationCenter.default.addObserver(forName: name, object: window, queue: .main) { [weak self] _ in
                    MainActor.assumeIsolated { self?.dismiss?(); self?.close() }
                })
            }
            observers.append(NotificationCenter.default.addObserver(forName: NSApplication.didResignActiveNotification, object: nil, queue: .main) { [weak self] _ in
                MainActor.assumeIsolated { self?.dismiss?(); self?.close() }
            })
            observers.append(NotificationCenter.default.addObserver(forName: .interfaceLanguageChanged, object: nil, queue: .main) { [weak self] _ in
                MainActor.assumeIsolated { self?.dismiss?(); self?.close() }
            })
            observers.append(NotificationCenter.default.addObserver(forName: NSWindow.didChangeOcclusionStateNotification, object: window, queue: .main) { [weak self, weak window] _ in
                MainActor.assumeIsolated {
                    if window?.isVisible != true { self?.dismiss?(); self?.close() }
                }
            })
        }

        func close() {
            if let monitor { NSEvent.removeMonitor(monitor) }; monitor = nil
            observers.forEach(NotificationCenter.default.removeObserver); observers = []
            chrome?.hold(chromeHold, while: false); chrome = nil
            guard let panel else { return }
            let wasKey = panel.isKeyWindow
            self.panel = nil
            owner?.removeChildWindow(panel)
            panel.orderOut(nil)
            panel.close()
            if wasKey, NSApp.isActive, let owner, owner.isVisible, owner.attachedSheet == nil {
                owner.makeKeyAndOrderFront(nil)
                if let priorResponder { owner.makeFirstResponder(priorResponder) }
            }
        }
    }
}

struct ComposerMenuRow: View {
    let title: String
    var icon: String? = nil
    var selected = false
    var detail: String? = nil
    var forward = false
    let action: () -> Void

    var body: some View {
        Button(action: action) {
            HStack(spacing: 10) {
                if let icon {
                    Image(systemName: icon).frame(width: 19)
                        .foregroundStyle(selected ? PanelDesign.tint : NativeTheme.accent.opacity(0.77)).accessibilityHidden(true)
                }
                VStack(alignment: .leading, spacing: 3) {
                    Text(title).fontWeight(selected ? .medium : .regular).lineLimit(2)
                    if let detail { Text(detail).font(.system(size: 11.5)).foregroundStyle(.secondary).lineLimit(3) }
                }
                Spacer(minLength: 6)
                if selected { Image(systemName: "checkmark.circle.fill").font(.system(size: 14)).foregroundStyle(PanelDesign.tint) }
                else if forward { Image(systemName: "chevron.right").font(.system(size: 10, weight: .semibold)).foregroundStyle(.secondary) }
            }.font(.system(size: 13)).multilineTextAlignment(.leading).padding(.horizontal, 10).padding(.vertical, 7)
                .frame(minHeight: 33)
                .background(selected ? PanelDesign.tint.opacity(0.1) : .clear, in: RoundedRectangle(cornerRadius: 8))
                .frame(maxWidth: .infinity, alignment: .leading).contentShape(Rectangle())
        }.buttonStyle(.nativeHover).accessibilityAddTraits(selected ? [.isSelected] : [])
    }
}
