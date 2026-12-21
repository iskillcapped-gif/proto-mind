import AppKit
import SwiftUI

private struct DesktopGlassKey: EnvironmentKey { static let defaultValue = false }
extension EnvironmentValues {
    var desktopGlass: Bool {
        get { self[DesktopGlassKey.self] }
        set { self[DesktopGlassKey.self] = newValue }
    }
}

struct FloatingWorkspaceView: View {
    @ObservedObject var app: AppModel
    @ObservedObject var desktop: DesktopPresentation
    private func openSettings() { app.openSettings() }
    @State private var libraryExpanded = false

    var body: some View {
        GeometryReader { geometry in
            HStack(spacing: 10) {
                SidebarView(model: app, libraryExpanded: $libraryExpanded, openSettings: { openSettings() })
                    .frame(width: DesktopGeometry.sidebarWidth(total: geometry.size.width))
                    .background(DesktopGlassBackground(transparency: desktop.sidebarTransparency, tint: NativeTheme.sidebar))
                    .clipShape(RoundedRectangle(cornerRadius: 22, style: .continuous))
                    .overlay(glassBorder(radius: 22))
                VStack(spacing: 0) {
                    header
                    Rectangle().fill(Color.primary.opacity(0.07)).frame(height: 1).padding(.horizontal, 20)
                    HistoryPersistenceNotice(model: app)
                    if let error = app.error, error != app.historyPersistence.failure {
                        HStack(alignment: .top) {
                            Image(systemName: "exclamationmark.circle").foregroundStyle(.orange)
                            Text(error).font(.callout).textSelection(.enabled)
                            Spacer()
                            Button { app.clearError() } label: { Image(systemName: "xmark") }
                        }.padding(14).background(Color.orange.opacity(0.08))
                    }
                    WorkspaceContentHost(app: app, presentations: app.presentations)
                }
                .background(DesktopGlassBackground(transparency: desktop.chatTransparency, tint: NativeTheme.canvas))
                .clipShape(RoundedRectangle(cornerRadius: 26, style: .continuous))
                .overlay(glassBorder(radius: 26))
            }
        }
        .background(DesktopWorkspaceHoverRegion(desktop: desktop))
        .environment(\.desktopGlass, true)
        .ignoresSafeArea()
        .toolbar(.hidden, for: .windowToolbar)
        .onChange(of: app.section) { _, next in if next.libraryCollection != nil { libraryExpanded = true } }
        .onExitCommand { if app.presentations.pages.isEmpty { desktop.collapse() } else { app.presentations.dismissTop() } }
    }

    private func glassBorder(radius: CGFloat) -> some View {
        RoundedRectangle(cornerRadius: radius, style: .continuous)
            .strokeBorder(LinearGradient(colors: [.white.opacity(0.25), .white.opacity(0.04), .white.opacity(0.12)],
                                         startPoint: .topLeading, endPoint: .bottomTrailing), lineWidth: 1)
            .allowsHitTesting(false)
    }

    private var header: some View {
        HStack(spacing: 8) {
            Text(app.selected?.displayTitle ?? L10n.text("Новый диалог"))
                .font(.system(size: 13, weight: .medium)).lineLimit(1)
                .frame(maxWidth: 260, alignment: .leading)
            // Only the empty header area drags the window; buttons and text keep their own input.
            DesktopWindowDragArea().frame(height: 36).frame(maxWidth: .infinity)
            headerButton(L10n.text("Рабочие панели"), icon: "rectangle.split.2x2") { app.workspacePanels.toggle() }
            headerButton(L10n.text("Свернуть в ядро · Esc"), icon: "minus") { desktop.collapse() }
                .accessibilityLabel(L10n.text("Свернуть в ядро"))
        }.padding(.horizontal, 20).padding(.vertical, 14)
    }

    private func headerButton(_ title: String, icon: String, action: @escaping () -> Void) -> some View {
        Button(action: action) { Image(systemName: icon).font(.system(size: 13)).frame(width: 28, height: 30) }
            .buttonStyle(.nativeHover).foregroundStyle(.secondary).help(title).accessibilityLabel(title)
    }

}

struct FloatingWelcomeView: View {
    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            CubeEmblem().frame(width: 44, height: 51).padding(.bottom, 8)
            Text(L10n.text("Я рядом.")).font(.system(size: 30, weight: .medium))
            Text(L10n.text("Продолжим работу или начнём с новой идеи?"))
                .font(.system(size: 15)).foregroundStyle(.secondary)
            HStack(spacing: 7) {
                Image(systemName: "waveform")
                Text(L10n.text("Можно написать или включить голос"))
            }.font(.system(size: 11)).foregroundStyle(.tertiary).padding(.top, 5)
        }.frame(maxWidth: .infinity, alignment: .leading).padding(.vertical, 28).padding(.horizontal, 24)
    }
}

private struct VoiceCubeEmblem: View {
    @ObservedObject var levels: VoiceLevels
    let connected: Bool
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        let level = max(levels.input, levels.output)
        CubeEmblem().frame(width: 51, height: 60)
            .shadow(color: PanelDesign.tint.opacity(connected ? 0.16 + level * 0.5 : 0.1), radius: 8)
            .scaleEffect(reduceMotion ? 1 : 1 + level * 0.045)
            .animation(reduceMotion ? nil : .easeOut(duration: 0.1), value: level)
    }
}

struct DesktopCoreView: View {
    @ObservedObject var app: AppModel
    @ObservedObject var voice: LiveVoiceModel
    @ObservedObject var desktop: DesktopPresentation
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    @ObservedObject var duck: DesktopDuck
    init(app: AppModel, voice: LiveVoiceModel, desktop: DesktopPresentation) {
        self.app = app; self.voice = voice; self.desktop = desktop; self.duck = app.duck
    }
    private var working: Bool { app.executions.values.contains { $0.running } }
    private var active: Bool { working || voice.inCall }
    private var foldedLive: Bool { desktop.voiceFolded && voice.mode == .live }
    private var coreHint: String {
        if voice.repliesMuted { return voice.silentLabel }
        if desktop.voiceFolded { return voice.statusLabel }
        if voice.connected { return voice.muted ? L10n.text("Микрофон выключен") : L10n.text("Голос включён") }
        if voice.inCall { return L10n.text("Подключение или завершение разговора…") }
        if duck.walking { return L10n.pick("Правая кнопка мыши — позвать Уточку", "Right-click to call Duck") }
        if duck.onDesktop {
            return duck.resting
                ? L10n.pick("Нажмите, чтобы разбудить Уточку", "Click to wake Duck")
                : L10n.pick("Правая кнопка мыши — «Утиные дела»", "Right-click for Duck antics")
        }
        return L10n.text("Proto-Mind · микрофон выключен")
    }

    var body: some View {
        HStack(spacing: 4) {
            // Small controls; their groups keep the former slots, so the cube itself never moves.
            VStack(spacing: 2) {
                ForEach(DesktopCompanionID.allCases) { id in
                    Button { desktop.companions.toggle(id) } label: {
                        Text(id == .first ? "1" : "2").font(.system(size: 10, weight: .medium))
                            .frame(width: 22, height: 22).contentShape(Rectangle())
                            .background(desktop.companions.surface(id).visible ? PanelDesign.tint.opacity(0.22) : .clear, in: RoundedRectangle(cornerRadius: 6))
                    }.buttonStyle(.nativeHover(minSize: 22)).foregroundStyle(.primary)
                        .help(L10n.text("Показать или скрыть · ") + id.title)
                        .accessibilityLabel(L10n.text("Боковое ") + id.title.lowercased())
                        .accessibilityValue(desktop.companions.surface(id).visible ? L10n.text("Показано") : L10n.text("Скрыто"))
                }
            }.padding(2).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 8))
                .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(.white.opacity(0.15)).allowsHitTesting(false))
                .frame(width: 40, alignment: .trailing)
                .padding(.bottom, 38)
                .overlay(alignment: .bottomTrailing) {
                    Button { app.showMe.open(app.selectedID) } label: {
                        Image(systemName: "play.rectangle.on.rectangle").font(.system(size: 12, weight: .medium))
                            .foregroundStyle(PanelDesign.tint).frame(width: 26, height: 27)
                            .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 8)).contentShape(Rectangle())
                    }.buttonStyle(.nativeHover(minSize: 26)).help(L10n.pick("Show Me · записать экран, видео или звук", "Show Me · screen recording, video or audio"))
                        .accessibilityLabel("Show Me")
                        .offset(x: foldedLive ? -12 : 0)
                }
                .opacity(desktop.coreHovered ? 1 : 0).allowsHitTesting(desktop.coreHovered)
                .animation(reduceMotion ? nil : .easeOut(duration: 0.15), value: desktop.coreHovered)
        VStack(spacing: 4) {
            ZStack {
                if duck.onDesktop && (desktop.enabled || desktop.voiceFolded) {
                    DuckSurface(compact: true, russian: L10n.language.rawValue == "ru", sample: { duck.sample() })
                        .frame(width: 80, height: 78)
                } else if (desktop.voiceFolded && !duck.walking) || duck.style == .sphere {
                    VoiceOrb(state: voice.orbState, levels: voice.levels, visible: desktop.enabled || desktop.voiceFolded).equatable()
                        .frame(width: 79, height: 79)
                        .background(Circle().fill(Color(red: 0.026, green: 0.043, blue: 0.083).opacity(0.94)).padding(5))
                        .clipShape(Circle())
                        .shadow(color: voice.orbState.accent.opacity(0.28), radius: 4)
                } else {
                    Ellipse().fill(PanelDesign.tint.opacity(active ? 0.18 : 0.07)).frame(width: 57, height: 29).blur(radius: 10).offset(y: 27)
                    VoiceCubeEmblem(levels: voice.levels, connected: voice.connected)
                }
                if working {
                    TimelineView(.animation(minimumInterval: 1 / 20, paused: reduceMotion)) { context in
                        let angle = reduceMotion ? 0 : context.date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: 3) / 3 * 360
                        Circle().trim(from: 0.05, to: 0.75).stroke(AngularGradient(colors: [.clear, PanelDesign.tint.opacity(0.3), .white.opacity(0.8)], center: .center), style: StrokeStyle(lineWidth: 1.5, lineCap: .round))
                            .frame(width: 72, height: 72).rotationEffect(.degrees(angle))
                    }
                }
                if voice.inCall {
                    Circle().fill(voice.micListening ? Color.mint : .secondary)
                        .frame(width: 7, height: 7)
                        .overlay(Circle().stroke(.black.opacity(0.58), lineWidth: 1))
                        .offset(x: 25, y: 26)
                }
            }.frame(width: 80, height: 78)
                .overlay(DesktopCoreHandle(desktop: desktop))
                .overlay(alignment: .topLeading) { CoreQuestionBadge(app: app).offset(x: -2, y: -2) }
                .overlay(alignment: .topTrailing) { CoreResponseBadge(app: app).offset(x: 3, y: -2) }
            if desktop.voiceFolded {
                // Reserve the original spot so toggling audio never moves the core.
                Color.clear.frame(height: 38).allowsHitTesting(false)
            } else {
                workspaceControls
            }
        }.frame(width: 88, height: DesktopGeometry.coreSize.height)
        }.frame(width: DesktopGeometry.coreSize.width, height: DesktopGeometry.coreSize.height)
            .overlay(alignment: .bottomTrailing) {
                if desktop.voiceFolded {
                    FoldedVoiceControls(app: app, voice: voice)
                        .padding(.trailing, 2).padding(.bottom, 8)
                }
            }
            .overlay(alignment: .bottomLeading) {
                LiveScreenStopBadge(screen: voice.screen).padding(.leading, foldedLive ? 2 : 8).padding(.bottom, 9)
            }
            .contentShape(Rectangle())
            .help(coreHint)
    }

    private var workspaceControls: some View {
            HStack(spacing: 1) {
                Button { desktop.openVoice() } label: {
                    Image(systemName: voice.inCall ? (voice.micListening ? "mic.fill" : "mic.slash.fill") : (voice.repliesMuted ? "speaker.slash.fill" : "mic"))
                        .foregroundStyle(voice.inCall ? PanelDesign.tint : .primary)
                        .frame(width: 26, height: 22).contentShape(Rectangle())
                }.help(voice.repliesMuted ? voice.silentLabel : voice.inCall ? L10n.text("Управление разговором") : L10n.text("Начать голосовой разговор"))
                    .contextMenu { LiveSoundOption(voice: voice) }
                    .accessibilityLabel(L10n.text("Голос Proto-Mind"))
                CoreTaskButton(app: app)
                Button { desktop.restoreWindow() } label: {
                    Image(systemName: "arrow.up.left.and.arrow.down.right").frame(width: 26, height: 22).contentShape(Rectangle())
                }.help(L10n.text("Обычное окно")).accessibilityLabel(L10n.text("Обычное окно"))
            }.font(.system(size: 10, weight: .medium)).buttonStyle(.nativeHover(minSize: 22, cornerRadius: 11)).padding(2)
                .background(.regularMaterial, in: Capsule())
                .overlay(Capsule().strokeBorder(.white.opacity(0.15)).allowsHitTesting(false))
                .frame(height: 38, alignment: .top)
                .opacity(desktop.coreHovered ? 1 : 0)
                .allowsHitTesting(desktop.coreHovered)
                .animation(reduceMotion ? nil : .easeOut(duration: 0.15), value: desktop.coreHovered)
    }
}

private struct FoldedVoiceControls: View {
    @ObservedObject var app: AppModel
    @ObservedObject var voice: LiveVoiceModel

    var body: some View {
        HStack(spacing: 0) {
            control("arrow.up.left.and.arrow.down.right", L10n.pick("Развернуть разговор", "Expand conversation"),
                    voice.orbState == .review ? .mint : .white) { app.showLiveVoice = true }
            control(voice.muted ? "mic.slash.fill" : "mic.fill", voice.muteAction,
                    voice.muted ? .orange : voice.micListening ? .mint : .white) { voice.toggleMute() }
                .disabled(!voice.connected)
            if voice.mode == .live {
                control(voice.replySymbol, voice.replySoundAction, voice.repliesMuted ? .orange : .white) {
                    voice.toggleReplies()
                }
                .disabled(voice.phase == .closing)
                .accessibilityIdentifier("voice.foldedReplySound")
            }
            control("phone.down.fill", L10n.pick("Завершить разговор", "End conversation"),
                    Color(red: 1, green: 0.39, blue: 0.44)) { voice.stop() }
        }
        .buttonStyle(.nativeHover(minSize: voice.mode == .live ? 24 : 28, cornerRadius: 14))
        .padding(2).background(Color(red: 0.06, green: 0.08, blue: 0.13).opacity(0.96), in: Capsule())
        .overlay(Capsule().strokeBorder(.white.opacity(0.2)).allowsHitTesting(false))
        .environment(\.colorScheme, .dark)
    }

    private func control(_ image: String, _ hint: String, _ tint: Color, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: image).font(.system(size: 12, weight: .semibold))
                .foregroundStyle(tint).frame(width: voice.mode == .live ? 24 : 28, height: 28).contentShape(Rectangle())
        }.help(hint).accessibilityLabel(hint)
    }
}

/// A vector counterpart of the app's cube, crisp at small desktop sizes.
/// The same glass prism at sidebar, welcome and floating-control sizes. No
/// animation or texture work is needed when the surrounding workspace is idle.
struct CubeEmblem: View {
    var body: some View {
        let palette = WorkspacePalette.current
        Canvas { context, size in
            let scale = min(size.width / 100, size.height / 114)
            guard scale > 0 else { return }
            context.translateBy(x: (size.width - 100 * scale) / 2, y: (size.height - 114 * scale) / 2)
            context.scaleBy(x: scale, y: scale)
            func point(_ x: CGFloat, _ y: CGFloat) -> CGPoint { CGPoint(x: x, y: y) }
            func rgb(_ value: Int) -> Color {
                palette.glass(value)
            }
            func polygon(_ points: [CGPoint]) -> Path {
                var path = Path()
                path.addLines(points)
                path.closeSubpath()
                return path
            }
            func gradient(_ colors: [Int], from start: CGPoint, to end: CGPoint) -> GraphicsContext.Shading {
                .linearGradient(Gradient(colors: colors.map(rgb)), startPoint: start, endPoint: end)
            }
            let top = point(50, 5), left = point(5, 30), right = point(95, 30)
            let lowerLeft = point(5, 83), lowerRight = point(95, 83), base = point(50, 109), center = point(50, 54)
            let corners = [left, top, right, lowerRight, base, lowerLeft]
            var glass = Path()
            glass.move(to: point(5, 58))
            for i in corners.indices {
                glass.addArc(tangent1End: corners[i], tangent2End: corners[(i + 1) % corners.count], radius: 4.8)
            }
            glass.closeSubpath()
            context.drawLayer { layer in
                layer.clip(to: glass)
                layer.fill(glass, with: gradient([0x22f2eb, 0x04baca, 0x006380, 0x14dbe9], from: point(50, 42), to: point(16, 91)))
                layer.fill(polygon([center, right, lowerRight, base]), with: gradient([0x009ac6, 0x005380, 0x002749, 0x075888, 0x34deec], from: point(51, 51), to: point(79, 98)))
                layer.fill(polygon([left, top, right, center]), with: gradient([0xbafffa, 0xf5ffff, 0x77c7dc, 0xc5fdff], from: point(27, 12), to: point(64, 48)))
                let bottom = point(50, 60)
                layer.fill(polygon([lowerLeft, bottom, lowerRight, base]), with: gradient([0x98fff2, 0x10e1f4, 0x038bbf], from: lowerLeft, to: lowerRight))
                layer.fill(polygon([lowerLeft, bottom, lowerRight, base]), with: .linearGradient(Gradient(colors: [rgb(0x054058), .clear]), startPoint: bottom, endPoint: base))
                func light(_ position: CGPoint, _ radius: CGFloat, _ color: Color) {
                    layer.fill(glass, with: .radialGradient(Gradient(colors: [color, color.opacity(0)]), center: position, startRadius: 0, endRadius: radius))
                }
                light(point(81, 55), 34, rgb(0x001138).opacity(0.65))
                light(point(33, 68), 28, rgb(0x014565).opacity(0.8))
                light(point(6, 77), 20, rgb(0x46ffec))
                light(point(50, 100), 24, rgb(0x56ffff).opacity(0.85))
                light(point(94, 75), 16, rgb(0x20b6ff).opacity(0.6))
                light(center, 20, rgb(0x00f4ff))
                light(center, 9, .white)
                let seam = max(1.35, 0.6 / scale)
                for vertex in [left, right, base] {
                    var line = Path()
                    line.move(to: center)
                    line.addLine(to: vertex)
                    layer.stroke(line, with: .linearGradient(Gradient(colors: [.white, .white.opacity(0.51)]),
                                                           startPoint: center, endPoint: vertex),
                                 style: StrokeStyle(lineWidth: seam, lineCap: .round))
                }
                if scale >= 0.34 {
                    var reflection = Path()
                    reflection.move(to: point(11, 29))
                    reflection.addLine(to: point(49, 9))
                    reflection.addLine(to: point(89, 29))
                    layer.stroke(reflection, with: .linearGradient(Gradient(colors: [.white, .white.opacity(0.14)]),
                                                                 startPoint: left, endPoint: right),
                                 style: StrokeStyle(lineWidth: 1.8, lineCap: .round, lineJoin: .round))
                }
            }
            context.stroke(glass, with: .linearGradient(Gradient(colors: [.white, rgb(0x5debf5), rgb(0x026995), rgb(0x67fff2)]),
                                                      startPoint: top, endPoint: base), lineWidth: max(1.1, 0.55 / scale))
        }.accessibilityHidden(true)
    }
}

struct DesktopGlassBackground: View {
    let transparency: Double
    let tint: Color
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency

    var body: some View {
        ZStack {
            if reduceTransparency { tint }
            else {
                DesktopGlassMaterial().opacity(1 - transparency)
                tint.opacity(1 - transparency)
                LinearGradient(colors: [.white.opacity(0.045), .clear, PanelDesign.tint.opacity(0.025)],
                               startPoint: .topLeading, endPoint: .bottomTrailing)
                    .opacity(1 - transparency)
            }
        }.allowsHitTesting(false).accessibilityHidden(true)
    }
}

private struct DesktopGlassMaterial: NSViewRepresentable {
    func makeNSView(context: Context) -> NSVisualEffectView {
        let view = NSVisualEffectView()
        view.material = .hudWindow; view.blendingMode = .behindWindow; view.state = .active
        return view
    }
    func updateNSView(_ view: NSVisualEffectView, context: Context) {}
}

struct DesktopWindowDragArea: NSViewRepresentable {
    func makeNSView(context: Context) -> DragArea { DragArea() }
    func updateNSView(_ view: DragArea, context: Context) {}
    final class DragArea: NSView {
        override var mouseDownCanMoveWindow: Bool { false }
        override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
        override func mouseDown(with event: NSEvent) {
            // WindowServer tracks the pointer and moves the parent/child group.
            // Re-converting queued mouse events through an already moved window
            // feeds its previous movement back into the next frame and causes jumps.
            window?.performDrag(with: event)
        }
    }
}

enum DesktopPointer {
    static func screenLocation(of event: NSEvent, in window: NSWindow?) -> NSPoint {
        // Unlike locationInWindow, this coordinate belongs to the event itself
        // and does not change when a previous drag/resize event moves the window.
        event.cgEvent?.unflippedLocation ?? window?.convertPoint(toScreen: event.locationInWindow) ?? event.locationInWindow
    }
}
