import SwiftUI
import UIKit

@main
@MainActor
struct ProtoMindRemoteApp: App {
    @StateObject private var model = makeRemoteModel()
    var body: some Scene {
        WindowGroup { RemoteRootView(model: model).tint(.cyan) }
    }
}

struct RemoteRootView: View {
    @ObservedObject var model: RemoteModel
    @Environment(\.scenePhase) private var scene
    @State private var pairingLink = ""
    @State private var settings = false
    @State private var search = ""
    @State private var duck = false
    @State private var invited = false
    @AppStorage("duck.auto") private var autoDuck = UIDevice.current.userInterfaceIdiom == .pad
    var body: some View {
        NavigationStack {
            Group {
                if !model.storageReady {
                    ContentUnavailableView {
                        Label(R("Данные недоступны", "Local data unavailable"), systemImage: "lock.doc")
                    } description: {
                        Text(RemoteModel.message("storage_unreadable"))
                    } actions: {
                        Button(R("Повторить загрузку", "Retry loading")) { Task { await model.refresh() } }
                    }
                } else if model.connection == nil { RemotePairView(model: model, link: $pairingLink) }
                else { chats }
            }
            .navigationTitle(model.connection == nil ? "" : "Proto-Mind")
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Button { duck = true } label: { Label(R("Уточка", "Duck"), systemImage: "bird.fill").labelStyle(.titleAndIcon) }
                        .accessibilityIdentifier("openDuck")
                        .disabled(!model.storageReady)
                }
                if model.connection != nil {
                    ToolbarItem(placement: .topBarTrailing) {
                        Button { settings = true } label: { Image(systemName: "slider.horizontal.3") }
                            .accessibilityLabel(R("Подключение", "Connection"))
                    }
                }
            }
            .navigationDestination(item: $model.selected) { id in RemoteChatView(model: model, id: id, showDuck: { duck = true }) }
        }
        .sheet(isPresented: $settings) { RemoteConnectionView(model: model) }
        .fullScreenCover(isPresented: $duck) { TabletDuckView(model: model) }
        .onChange(of: model.connected && model.duckAvailable) { _, ready in
            if ready && !invited && model.selected == nil && !settings {
                invited = true
                if autoDuck { duck = true }
            }
        }
        .onChange(of: model.connection) { _, _ in invited = false }
        .onAppear {
            #if DEBUG && targetEnvironment(simulator)
            if CommandLine.arguments.contains("--duck-preview") { duck = true }
            #endif
        }
        .task(id: scene == .active && !duck) {
            guard scene == .active && !duck else { return }
            while !Task.isCancelled {
                await model.refresh()
                do { try await Task.sleep(for: .seconds(model.selected == nil ? 4 : 2)) } catch { return }
            }
        }
        .onOpenURL { url in if model.connection == nil { pairingLink = url.absoluteString } }
    }
    private var chats: some View {
        List {
            Section {
                HStack(spacing: 10) {
                    Image(systemName: model.connected ? "desktopcomputer" : "wifi.slash").foregroundStyle(model.connected ? .cyan : .secondary)
                    VStack(alignment: .leading, spacing: 3) {
                        Text(model.waitingForApproval ? R("Подтвердите на компьютере", "Approve on your computer") : model.connected ? R("На связи с ПМ", "Connected to PM") : R("Ждём ПМ", "Waiting for PM")).font(.subheadline.weight(.medium))
                        Text(model.waitingForApproval ? R("Настройки PM → Подключения → PM Remote", "PM Settings → Connections → PM Remote") : R("Задачи продолжаются, даже когда вы закрываете приложение", "Tasks keep running when you close this app"))
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }.padding(.vertical, 6)
            }
            if let error = model.error { Section { Text(error).font(.callout).foregroundStyle(.orange) } }
            let filtered = model.chats.filter { search.isEmpty || ($0.title + " " + $0.projectName).localizedCaseInsensitiveContains(search) }
            let groups = Dictionary(grouping: filtered, by: \.projectID)
            ForEach(groups.keys.sorted { (groups[$0]?.first?.projectName ?? "") < (groups[$1]?.first?.projectName ?? "") }, id: \.self) { key in
                Section(groups[key]?.first?.projectName ?? "") {
                    ForEach(groups[key] ?? []) { chat in
                        Button { model.selected = chat.id } label: {
                            HStack(spacing: 12) {
                                VStack(alignment: .leading, spacing: 6) {
                                    Text(chat.title).font(.body).foregroundStyle(.primary).lineLimit(2)
                                    Text(chat.model.isEmpty ? chat.provider : chat.model).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                                }
                                Spacer(minLength: 8)
                                if chat.status == "running" { ProgressView().controlSize(.small) }
                                else { Image(systemName: chat.status == "needs_attention" ? "exclamationmark.circle" : "chevron.right").font(.caption).foregroundStyle(.secondary) }
                            }.padding(.vertical, 5)
                        }
                    }
                }
            }
            if filtered.isEmpty && !model.waitingForApproval {
                ContentUnavailableView(R("Здесь будут ваши чаты", "Your chats will appear here"), systemImage: "bubble.left.and.bubble.right",
                    description: Text(R("На компьютере откройте настройки PM Remote и выберите доступные чаты.", "Open PM Remote settings on your computer and choose which chats to share.")))
                    .listRowBackground(Color.clear)
            }
        }.listStyle(.insetGrouped)
            .searchable(text: $search, prompt: R("Проект или чат", "Project or chat"))
            .refreshable { await model.refresh() }
    }
}

struct RemotePairView: View {
    @ObservedObject var model: RemoteModel
    @Binding var link: String
    @State private var scan = false
    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 24) {
                Image(systemName: "cube.transparent.fill").font(.system(size: 62, weight: .light)).foregroundStyle(.cyan).padding(.top, 32)
                VStack(alignment: .leading, spacing: 12) {
                    Text(R("Ваш компьютер.\nВаша команда.\nВсегда рядом.", "Your computer.\nYour team.\nWithin reach.")).font(.largeTitle.bold())
                    Text(R("Управляйте чатами и пригласите Уточку на iPad или iPhone. Задачи работают на вашем компьютере.", "Manage chats and invite Duck to your iPhone or iPad. Tasks run on your Mac or PC."))
                        .font(.body).foregroundStyle(.secondary)
                }
                VStack(alignment: .leading, spacing: 12) {
                    Label(R("Подключите Tailscale на обоих устройствах", "Connect Tailscale on both devices"), systemImage: "network")
                    Label(R("В ПМ откройте Настройки → Подключения → PM Remote", "In PM, open Settings → Connections → PM Remote"), systemImage: "desktopcomputer")
                    Label(R("Сканируйте код и подтвердите устройство на компьютере", "Scan the code and approve the device on your computer"), systemImage: "qrcode.viewfinder")
                }.font(.subheadline).foregroundStyle(.secondary)
                Button { scan = true } label: { Label(R("Сканировать QR-код", "Scan QR code"), systemImage: "qrcode.viewfinder").frame(maxWidth: .infinity).padding(.vertical, 6) }
                    .buttonStyle(.borderedProminent).controlSize(.large)
                DisclosureGroup(R("Или вставьте ссылку подключения", "Or paste a pairing link")) {
                    TextField("protomind-remote://…", text: $link, axis: .vertical)
                        .textInputAutocapitalization(.never).autocorrectionDisabled().lineLimit(2...4).textFieldStyle(.roundedBorder)
                    PasteButton(payloadType: String.self) { strings in link = strings.first ?? "" }
                }.font(.subheadline)
                if !link.isEmpty {
                    Button(R("Подключиться", "Connect")) {
                        Task { if let token = try? RemoteStorage.token() { await model.pair(link, name: UIDevice.current.name, token: token) }; link = "" }
                    }.buttonStyle(.borderedProminent).disabled(model.busy)
                }
                if let error = model.error { Text(error).font(.callout).foregroundStyle(.orange) }
            }.padding(28).frame(maxWidth: 560)
        }.sheet(isPresented: $scan) {
            RemoteQRScanner { result in link = result; scan = false }
                .ignoresSafeArea().overlay(alignment: .topTrailing) {
                    Button(R("Закрыть", "Close")) { scan = false }.buttonStyle(.borderedProminent).padding()
                }
        }
    }
}

struct RemoteConnectionView: View {
    @ObservedObject var model: RemoteModel
    @Environment(\.dismiss) private var dismiss
    @State private var confirm = false
    var body: some View {
        NavigationStack {
            Form {
                Section(R("Ваш компьютер", "Your computer")) {
                    Text(model.connection?.endpoint ?? "").font(.callout).textSelection(.enabled)
                    Label(model.connected ? R("Подключён", "Connected") : R("Нет связи", "Not connected"), systemImage: model.connected ? "checkmark.circle" : "wifi.slash")
                    Text(R("Компьютер должен бодрствовать, ПМ и PM Remote должны быть включены. Закрытие этого приложения не останавливает задачи.", "Keep your computer awake, PM open and PM Remote enabled. Closing this app does not stop tasks."))
                        .font(.caption).foregroundStyle(.secondary)
                    Button(R("Обновить подключение", "Refresh connection")) { Task { await model.refresh() } }
                }
                Section {
                    Text(R("Переписка и права на задачи определяются выбранными чатами на компьютере. Полный доступ новому чату выдают отдельно.", "Conversation access and task permissions come from the chats you share on your computer. Grant full access to new chats separately on the computer."))
                        .font(.caption).foregroundStyle(.secondary)
                    Button(R("Отключить устройство", "Disconnect this device"), role: .destructive) { confirm = true }.disabled(model.busy)
                }
                Section { Text("PM Remote · 0.3.0").foregroundStyle(.secondary) }
            }.navigationTitle(R("Подключение", "Connection"))
                .toolbar { ToolbarItem(placement: .confirmationAction) { Button(R("Готово", "Done")) { dismiss() } } }
                .confirmationDialog(R("Удалить подключение и черновики с устройства?", "Remove this connection and local drafts?"), isPresented: $confirm, titleVisibility: .visible) {
                    Button(R("Отключить", "Disconnect"), role: .destructive) { model.disconnect(); if model.connection == nil { dismiss() } }
                } message: { Text(R("Чаты и принятые задачи сохранятся. Для отзыва доступа удалите устройство в ПМ на компьютере.", "Chats and accepted tasks stay on the computer. Also revoke this device in PM settings on the computer.")) }
        }
    }
}
