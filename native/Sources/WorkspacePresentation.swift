import AppKit
import Combine
import SwiftUI

/// Transient navigation only. Each source binding retains ownership of its operation.
@MainActor
final class WorkspacePresentations: ObservableObject {
    struct Page: Identifiable {
        let id: UUID
        var content: AnyView
        let clearBinding: () -> Void
        let onDismiss: () -> Void
        let dismiss: () -> Void
        var dismissalDisabled = false
    }
    @Published private(set) var pages: [Page] = []
    weak var window: NSWindow?
    var reveal: () -> Void = {}
    var destination: () -> WorkspacePresentations? = { nil }
    private weak var priorResponder: NSResponder?
    private var children: [WorkspacePresentations] = []
    private var observations: [AnyCancellable] = []
    private var forwarded: [UUID: WorkspacePresentations] = [:]
    private var activeKeys: [AnyHashable: UUID] = [:]
    private final class WeakDestination {
        weak var value: WorkspacePresentations?
        init(_ value: WorkspacePresentations) { self.value = value }
    }
    private var prepared: [AnyHashable: WeakDestination] = [:]
    var locked: Bool { pages.contains { $0.dismissalDisabled } || children.contains { $0.locked } }
    var currentDestination: WorkspacePresentations { destination() ?? self }

    func register(_ child: WorkspacePresentations) {
        guard child !== self, !children.contains(where: { $0 === child }) else { return }
        children.append(child)
        observations.append(child.objectWillChange.sink { [weak self] in self?.objectWillChange.send() })
    }

    /// Capture an operation's origin before awaiting. Consume it when its binding opens.
    /// A page already open for this key in another window moves there with its binding still set.
    func prepare(_ key: AnyHashable, in destination: WorkspacePresentations) {
        if let id = activeKeys[key], (forwarded[id] ?? self) !== destination {
            if relocate(id: id, to: destination) { prepared[key] = nil; return }
            remove(id: id)
        }
        prepared[key] = WeakDestination(destination)
    }

    /// Closing and reopening the binding in one turn is a change SwiftUI may never report, so a
    /// move keeps the page itself: no cleared binding and no onDismiss. Pages above it close.
    private func relocate(id: UUID, to destination: WorkspacePresentations) -> Bool {
        guard let page = (forwarded[id] ?? self).detach(id: id) else { return false }
        forwarded[id] = destination === self ? nil : destination
        destination.attach(page)
        return true
    }

    private func detach(id: UUID) -> Page? {
        guard let index = pages.firstIndex(where: { $0.id == id }) else { return nil }
        let page = pages[index]
        let above = Array(pages[(index + 1)...].reversed())
        pages.removeSubrange(index...)
        for child in above { child.clearBinding(); child.onDismiss() }
        if pages.isEmpty, window?.isKeyWindow == true, let priorResponder { window?.makeFirstResponder(priorResponder) }
        return page
    }

    private func attach(_ page: Page) {
        if pages.isEmpty { priorResponder = window?.firstResponder }
        pages.append(Page(id: page.id, content: page.content, clearBinding: page.clearBinding, onDismiss: page.onDismiss,
                          dismiss: { [weak self] in self?.dismiss(id: page.id) }, dismissalDisabled: page.dismissalDisabled))
        reveal()
        window?.makeFirstResponder(nil)
    }

    func present(id: UUID, content: AnyView, clearBinding: @escaping () -> Void, onDismiss: @escaping () -> Void = {}, routingKey: AnyHashable? = nil) {
        guard !pages.contains(where: { $0.id == id }), forwarded[id] == nil else {
            if let routingKey { prepared[routingKey] = nil }
            return
        }
        let target = routingKey.flatMap { prepared.removeValue(forKey: $0)?.value } ?? currentDestination
        if let routingKey { activeKeys[routingKey] = id }
        let clear = { [weak self] in
            self?.activeKeys = self?.activeKeys.filter { $0.value != id } ?? [:]
            self?.forwarded[id] = nil
            clearBinding()
        }
        if target !== self {
            forwarded[id] = target
            target.present(id: id, content: content, clearBinding: clear, onDismiss: onDismiss)
            return
        }
        if pages.isEmpty { priorResponder = window?.firstResponder }
        pages.append(Page(id: id, content: content, clearBinding: clear, onDismiss: onDismiss,
                          dismiss: { [weak self] in self?.dismiss(id: id) }))
        reveal()
        window?.makeFirstResponder(nil)
    }

    func update(id: UUID, content: AnyView) {
        if let target = forwarded[id] { target.update(id: id, content: content); return }
        guard let index = pages.firstIndex(where: { $0.id == id }) else { return }
        pages[index].content = content
    }

    func setDismissalDisabled(_ disabled: Bool, id: UUID) {
        if let target = forwarded[id] { target.setDismissalDisabled(disabled, id: id); return }
        guard let index = pages.firstIndex(where: { $0.id == id }), pages[index].dismissalDisabled != disabled else { return }
        pages[index].dismissalDisabled = disabled
    }

    func dismissTop() {
        guard !locked, let id = pages.last?.id else { return }
        remove(id: id)
    }

    func dismiss(id: UUID) {
        guard !locked, pages.last?.id == id else { return }
        remove(id: id)
    }

    @discardableResult func dismissAll() -> Bool {
        guard !locked else { return false }
        if let first = pages.first { remove(id: first.id) }
        for child in children { child.dismissAll() }
        return true
    }

    /// A model can close its own finished/invalidated page, including any child previews.
    func remove(id: UUID) {
        if let target = forwarded.removeValue(forKey: id) { target.remove(id: id); return }
        guard let index = pages.firstIndex(where: { $0.id == id }) else { return }
        let removed = Array(pages[index...].reversed())
        pages.removeSubrange(index...)
        for page in removed { page.clearBinding(); page.onDismiss() }
        if pages.isEmpty, window?.isKeyWindow == true, let priorResponder { window?.makeFirstResponder(priorResponder) }
    }

    func shutdown() {
        observations = []; children.forEach { $0.shutdown() }; children = []
        forwarded = [:]; activeKeys = [:]; prepared = [:]; pages = []; priorResponder = nil; window = nil; reveal = {}; destination = { nil }
    }
}

private struct WorkspacePresentationsKey: EnvironmentKey { static let defaultValue: WorkspacePresentations? = nil }
private struct WorkspaceInlineKey: EnvironmentKey { static let defaultValue = false }
private struct WorkspaceDismissKey: EnvironmentKey { static let defaultValue: (() -> Void)? = nil }
extension EnvironmentValues {
    var workspacePresentations: WorkspacePresentations? {
        get { self[WorkspacePresentationsKey.self] }
        set { self[WorkspacePresentationsKey.self] = newValue }
    }
    var workspaceInline: Bool {
        get { self[WorkspaceInlineKey.self] }
        set { self[WorkspaceInlineKey.self] = newValue }
    }
    var workspaceDismiss: (() -> Void)? {
        get { self[WorkspaceDismissKey.self] }
        set { self[WorkspaceDismissKey.self] = newValue }
    }
}

@propertyWrapper struct WorkspaceDismiss: DynamicProperty {
    @Environment(\.dismiss) private var systemDismiss
    @Environment(\.workspaceDismiss) private var inlineDismiss
    var wrappedValue: () -> Void { inlineDismiss ?? { systemDismiss() } }
}

private struct WorkspaceDismissalPreference: PreferenceKey {
    static let defaultValue = false
    static func reduce(value: inout Bool, nextValue: () -> Bool) { value = value || nextValue() }
}

extension View {
    func workspaceSheet<Page: View>(isPresented: Binding<Bool>, routingKey: String? = nil, onDismiss: (() -> Void)? = nil,
                                   @ViewBuilder content: @escaping () -> Page) -> some View {
        modifier(WorkspaceSheetModifier(isPresented: isPresented, routingKey: routingKey, onDismiss: onDismiss, page: content))
    }
    func workspaceSheet<Item: Identifiable, Page: View>(item: Binding<Item?>, onDismiss: (() -> Void)? = nil,
                                                       @ViewBuilder content: @escaping (Item) -> Page) -> some View {
        modifier(WorkspaceItemSheetModifier(item: item, onDismiss: onDismiss, page: content))
    }
    func workspaceDismissDisabled(_ disabled: Bool) -> some View {
        preference(key: WorkspaceDismissalPreference.self, value: disabled).interactiveDismissDisabled(disabled)
    }
    func workspacePageSize(width: CGFloat, height: CGFloat? = nil) -> some View {
        modifier(WorkspacePageSize(width: width, height: height))
    }
    func workspaceBackground(_ color: Color) -> some View { modifier(WorkspaceBackground(color: color)) }
    func workspaceConfirmationDialog<Actions: View, Message: View>(_ title: String, isPresented: Binding<Bool>,
            titleVisibility: Visibility = .visible, @ViewBuilder actions: @escaping () -> Actions,
            @ViewBuilder message: @escaping () -> Message) -> some View {
        workspaceSheet(isPresented: isPresented) {
            WorkspacePrompt(title: title, symbol: "questionmark.circle") { message() } actions: { actions() }
        }
    }
    func workspaceAlert<Value, Actions: View, Message: View>(_ title: String, isPresented: Binding<Bool>, presenting value: Value?,
            @ViewBuilder actions: @escaping (Value) -> Actions, @ViewBuilder message: @escaping (Value) -> Message) -> some View {
        workspaceSheet(isPresented: isPresented) {
            if let value {
                WorkspacePrompt(title: title, symbol: "exclamationmark.triangle") { message(value) } actions: { actions(value) }
            }
        }
    }
}

private struct WorkspaceSheetModifier<Page: View>: ViewModifier {
    @Environment(\.workspacePresentations) private var presentations
    @Binding var isPresented: Bool
    let routingKey: String?
    let onDismiss: (() -> Void)?
    @ViewBuilder let page: () -> Page
    @State private var id = UUID()
    func body(content: Content) -> some View {
        // Refresh derived content when its source re-renders (for example a confirmation's
        // busy state). The source does not observe the destination's page collection.
        let sourceRevision = UUID()
        // Build in the SwiftUI body so reads of the source's @State are tracked.
        let renderedPage = isPresented ? AnyView(page()) : nil
        if let presentations {
            content.onChange(of: isPresented, initial: true) { _, shown in
                if shown, let renderedPage { presentations.present(id: id, content: renderedPage, clearBinding: { isPresented = false }, onDismiss: onDismiss ?? {}, routingKey: routingKey) }
                else { presentations.remove(id: id) }
            }.onChange(of: sourceRevision) { _, _ in
                if isPresented, let renderedPage {
                    // A model may dismiss and reopen the same binding in one run-loop turn.
                    presentations.present(id: id, content: renderedPage, clearBinding: { isPresented = false }, onDismiss: onDismiss ?? {}, routingKey: routingKey)
                    presentations.update(id: id, content: renderedPage)
                }
            }.onDisappear { presentations.remove(id: id) }
        } else { content.sheet(isPresented: $isPresented, onDismiss: onDismiss, content: page) }
    }
}

private struct WorkspaceItemSheetModifier<Item: Identifiable, Page: View>: ViewModifier {
    @Environment(\.workspacePresentations) private var presentations
    @Binding var item: Item?
    let onDismiss: (() -> Void)?
    @ViewBuilder let page: (Item) -> Page
    @State private var id = UUID()
    func body(content: Content) -> some View {
        let sourceRevision = UUID()
        let value = item
        let renderedPage = value.map { AnyView(page($0)) }
        if let presentations {
            content.onChange(of: item?.id, initial: true) { old, new in
                // Clear only the item represented by this page; never erase its replacement.
                if old != nil { presentations.remove(id: id); id = UUID() }
                if let value, let renderedPage {
                    let expected = value.id
                    presentations.present(id: id, content: renderedPage, clearBinding: {
                        if item?.id == expected { item = nil }
                    }, onDismiss: onDismiss ?? {}, routingKey: AnyHashable(value.id))
                }
            }.onChange(of: sourceRevision) { _, _ in
                if let value, let renderedPage {
                    let expected = value.id
                    presentations.present(id: id, content: renderedPage, clearBinding: {
                        if item?.id == expected { item = nil }
                    }, onDismiss: onDismiss ?? {}, routingKey: AnyHashable(value.id))
                    presentations.update(id: id, content: renderedPage)
                }
            }.onDisappear { presentations.remove(id: id) }
        } else { content.sheet(item: $item, onDismiss: onDismiss, content: page) }
    }
}

struct WorkspacePrompt<Message: View, Actions: View>: View {
    let title: String
    let symbol: String
    @ViewBuilder var message: () -> Message
    @ViewBuilder var actions: () -> Actions

    var body: some View {
        VStack(alignment: .leading, spacing: 17) {
            PanelHeading(title: title, symbol: symbol)
            message().font(.system(size: 14)).foregroundStyle(NativeTheme.responseText)
                .lineSpacing(4).fixedSize(horizontal: false, vertical: true)
            Divider().opacity(0.55)
            PanelWrap(spacing: 10, trailing: true) { actions() }.buttonStyle(PanelActionStyle())
        }.padding(24).workspacePageSize(width: 550)
    }
}

private struct WorkspacePageSize: ViewModifier {
    @Environment(\.workspaceInline) private var inline
    let width: CGFloat
    let height: CGFloat?
    @ViewBuilder func body(content: Content) -> some View {
        if inline {
            if height == nil {
                GeometryReader { bounds in
                    ScrollView {
                        content.frame(maxWidth: width, alignment: .leading)
                            .background(PanelDesign.fill, in: RoundedRectangle(cornerRadius: 18, style: .continuous))
                            .overlay(RoundedRectangle(cornerRadius: 18).strokeBorder(PanelDesign.border).allowsHitTesting(false))
                            .padding(bounds.size.width < 440 ? 8 : 22)
                            .frame(maxWidth: .infinity, minHeight: bounds.size.height)
                    }.scrollBounceBehavior(.basedOnSize)
                }
            }
            else { content.frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading) }
        } else { content.frame(width: width, height: height) }
    }
}

private struct WorkspaceBackground: ViewModifier {
    @Environment(\.desktopGlass) private var glass
    let color: Color
    func body(content: Content) -> some View { content.background(glass ? Color.clear : color) }
}

struct WorkspaceContentHost: View {
    @ObservedObject var app: AppModel
    @ObservedObject var presentations: WorkspacePresentations
    var body: some View {
        WorkspacePresentationHost(presentations: presentations, backTitle: L10n.pick("К чату", "Back to chat")) {
            WorkspaceSplitView(model: app, panel: app.workspacePanel)
        }
    }
}

struct WorkspacePresentationHost<Content: View>: View {
    @ObservedObject var presentations: WorkspacePresentations
    let backTitle: String
    @ViewBuilder var content: () -> Content
    var body: some View {
        ZStack {
            content()
                .opacity(presentations.pages.isEmpty ? 1 : 0)
                .allowsHitTesting(presentations.pages.isEmpty)
                .disabled(!presentations.pages.isEmpty)
                .accessibilityHidden(!presentations.pages.isEmpty)
            ForEach(presentations.pages) { page in
                VStack(spacing: 0) {
                    HStack {
                        Button { presentations.dismissTop() } label: {
                            Label(presentations.pages.count == 1 ? backTitle : L10n.pick("Назад", "Back"), systemImage: "chevron.left")
                                .font(.system(size: 13, weight: .medium)).padding(.horizontal, 9)
                        }.buttonStyle(.nativeHover).disabled(presentations.locked)
                        Spacer()
                        if !presentations.locked {
                            Text("Esc").font(.system(size: 11, weight: .medium)).foregroundStyle(.secondary)
                                .padding(.horizontal, 6).padding(.vertical, 3).background(PanelDesign.fill, in: RoundedRectangle(cornerRadius: 5))
                                .accessibilityHidden(true)
                        }
                    }.padding(.horizontal, 12).padding(.vertical, 7)
                    Divider().opacity(0.55)
                    page.content
                        .environment(\.workspacePresentations, presentations)
                        .environment(\.workspaceChromeVisible, true)
                        .environment(\.workspaceInline, true)
                        .environment(\.workspaceDismiss, page.dismiss)
                        .onPreferenceChange(WorkspaceDismissalPreference.self) { presentations.setDismissalDisabled($0, id: page.id) }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .opacity(page.id == presentations.pages.last?.id ? 1 : 0)
                .allowsHitTesting(page.id == presentations.pages.last?.id)
                .disabled(page.id != presentations.pages.last?.id)
                .accessibilityHidden(page.id != presentations.pages.last?.id)
                .onExitCommand { presentations.dismissTop() }
            }
        }
    }
}

extension AppModel {
    func openSettings(in source: WorkspacePresentations? = nil, conversationID: UUID? = nil) {
        guard !presentations.locked else { return }
        settingsConversationID = conversationID
        presentations.prepare("settings", in: source ?? presentations.currentDestination)
        showSettings = true
    }

    /// Capture the source now; a later completion must never fall back to the selected window.
    func presentFilePicker(_ panel: NSSavePanel, in source: WorkspacePresentations? = nil, completion: @escaping (NSApplication.ModalResponse) -> Void) {
        let source = source ?? presentations.currentDestination
        source.reveal()
        if let window = source.window {
            guard window.attachedSheet == nil else { completion(.cancel); return }
            window.makeKeyAndOrderFront(nil)
            panel.beginSheetModal(for: window, completionHandler: completion)
        } else { panel.begin(completionHandler: completion) }
    }
}
