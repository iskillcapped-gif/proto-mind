import Foundation

/// One ordered writer per process. A full pipe must never stall the main actor.
/// Invalidating a generation discards frames that have not begun writing.
private final class BridgeWriter: @unchecked Sendable {
    private let queue = DispatchQueue(label: "ProtoMind.bridge.stdin", qos: .userInitiated)
    private let lock = NSLock()
    private var closed = false
    private var queued = Set<String>()
    private let handle: FileHandle

    init(_ handle: FileHandle) { self.handle = handle }

    func send(_ data: Data, id: String, failed: @escaping @MainActor @Sendable () -> Void) {
        _ = lock.withLock { queued.insert(id) }
        queue.async { [self] in
            guard lock.withLock({ !closed && queued.remove(id) != nil }) else { return }
            do { try handle.write(contentsOf: data) }
            catch {
                close()
                Task { @MainActor in failed() }
            }
        }
    }

    func discard(_ id: String) { _ = lock.withLock { queued.remove(id) } }

    func close() {
        let wasOpen = lock.withLock {
            defer { closed = true; queued.removeAll() }
            return !closed
        }
        if wasOpen { queue.async { [handle] in try? handle.close() } }
    }
}

@MainActor
final class BridgeClient: ObservableObject {
    @Published private(set) var connected = false
    @Published private(set) var turnOutstanding = false
    let configuration: LaunchConfiguration
    let codexAccountID: UUID?
    var onEvent: ((JSONValue) -> Void)?
    private var process: Process?
    var bridgeIsRunning: Bool { process?.isRunning == true }
    private var input: BridgeWriter?
    private(set) var lastActivity = Date()
    var idle: Bool { pending.isEmpty && !turnOutstanding }
    func disconnectIfIdle() {
        guard idle, process != nil else { return }
        generation = UUID()
        output?.readabilityHandler = nil
        input?.close()
        input = nil
        output = nil
        process = nil
        connected = false
    }
    private var output: FileHandle?
    private var buffer = Data()
    private var pending: [String: CheckedContinuation<JSONValue, Error>] = [:]
    private var deadlines: [String: Task<Void, Never>] = [:]
    private var turnRequestID: String?
    private var shuttingDown = false
    private var generation = UUID()
    var connectionGeneration: UUID { generation }

    init(configuration: LaunchConfiguration, codexAccountID: UUID? = nil) {
        self.configuration = configuration
        self.codexAccountID = codexAccountID
    }

    func start() throws {
        guard !shuttingDown else { throw NativeError.message(L10n.text("Мост завершает работу. Перезапустите приложение; запросы не повторялись автоматически.")) }
        if process?.isRunning == true {
            guard connected else { throw NativeError.message(L10n.text("Соединение закрыто.")) }
            return
        }
        if process != nil {
            output?.readabilityHandler = nil
            input?.close()
            failAll(L10n.text("Предыдущее соединение завершилось. Запросы не повторялись автоматически."))
        }
        generation = UUID()
        let generation = generation
        buffer.removeAll()
        guard FileManager.default.isExecutableFile(atPath: configuration.python.path),
              FileManager.default.fileExists(atPath: configuration.codeRoot.appendingPathComponent("proto_mind/main.py").path) else {
            throw NativeError.message(configuration.isPortable
                ? L10n.text("Не найдено встроенное ядро. Установите полную копию Proto-Mind.app заново; личные данные хранятся отдельно.")
                : L10n.text("Не найден Python 3.11+ или проект Proto-Mind. Пересобери native launcher."))
        }
        if let codex = configuration.codexExecutable, !FileManager.default.isExecutableFile(atPath: codex.path) {
            throw NativeError.message(L10n.text("Не найден встроенный Codex. Установите полную копию Proto-Mind.app заново."))
        }
        if configuration.isPortable {
            // Some core logs inherit their parent permissions. Protect both owned
            // namespaces before any child can create a store, log or account file.
            for directory in [configuration.projectRoot, configuration.stateDirectory] {
                try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                        attributes: [.posixPermissions: 0o700])
                let attributes = try FileManager.default.attributesOfItem(atPath: directory.path)
                guard attributes[.type] as? FileAttributeType == .typeDirectory else {
                    throw NativeError.message(L10n.text("Папка профиля должна быть обычным каталогом, а не ссылкой."))
                }
                try FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: directory.path)
            }
        }
        let process = Process()
        let stdin = Pipe(), stdout = Pipe()
        process.executableURL = configuration.python
        process.arguments = ["-u", "-m", "proto_mind.native_bridge", "--project-root", configuration.projectRoot.path,
                             "--state-dir", configuration.stateDirectory.path]
        if let id = codexAccountID { process.arguments?.append(contentsOf: ["--codex-account", id.uuidString.lowercased()]) }
        if configuration.sourceRoot != nil {
            process.arguments?.append(contentsOf: ["--code-root", configuration.codeRoot.path])
        }
        if let helper = configuration.pdfHelper { process.arguments?.append(contentsOf: ["--pdf-helper", helper.path]) }
        process.currentDirectoryURL = configuration.codeRoot
        var environment = ProcessInfo.processInfo.environment
        if configuration.isGuest {
            environment = environment.filter {
                ["HOME", "USER", "LANG", "LC_ALL", "LOGNAME", "SHELL", "TMPDIR", "PATH"].contains($0.key)
            }
        }
        environment["PYTHONPATH"] = configuration.codeRoot.path
        environment["PYTHONNOUSERSITE"] = "1"
        environment.removeValue(forKey: "PYTHONHOME")
        environment.removeValue(forKey: "PYTHONSTARTUP")
        if configuration.isPortable {
            environment = environment.filter { !$0.key.hasPrefix("PROTO_MIND_") }
            environment["PROTO_MIND_DATA_DIR"] = configuration.projectRoot.appendingPathComponent("proto_mind/data").path
        }
        if let codex = configuration.codexExecutable { environment["PROTO_MIND_CODEX_EXECUTABLE"] = codex.path }
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        environment["PYTHONIOENCODING"] = "utf-8"
        process.environment = environment
        process.standardInput = stdin
        process.standardOutput = stdout
        process.standardError = FileHandle.nullDevice
        stdout.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            if data.isEmpty { handle.readabilityHandler = nil; return }
            Task { @MainActor in
                guard let self, self.generation == generation, !self.shuttingDown else { return }
                self.receive(data)
            }
        }
        process.terminationHandler = { [weak self] _ in
            Task { @MainActor in
                guard let self, self.generation == generation else { return }
                self.failAll(L10n.text("Локальное ядро остановлено. Автоматический повтор запросов отключён."))
            }
        }
        try process.run()
        self.process = process
        self.input = BridgeWriter(stdin.fileHandleForWriting)
        self.output = stdout.fileHandleForReading
        connected = true
    }

    static func usesShortDeadline(_ method: String, _ params: [String: JSONValue]) -> Bool {
        // Automation execution has its own provider deadlines (e.g. a 240s
        // local model). Losing the final receipt here would pause a valid job.
        if method == "automation", params["op"]?.text == "execute" { return false }
        return !["process", "studio", "codex_live", "codex_manage", "show_me_apply", "show_me_worktree",
                 "workspace_worktree", "private_backup_create", "private_backup_restore",
                 "private_backup_resume", "private_backup_rollback"].contains(method)
    }

    func request(_ method: String, _ params: [String: JSONValue] = [:], id: String = UUID().uuidString, onID: ((String) -> Void)? = nil) async throws -> JSONValue {
        if configuration.isGuest && (method.hasPrefix("personal_archive_") || params["personal_archive"] != nil) {
            throw NativeError.message(L10n.pick("Личный архив недоступен в гостевом окне.", "Personal history is unavailable in a guest window."))
        }
        if configuration.isGuest && (["workspace_worktree", "show_me_worktree", "acp_agents"].contains(method) || params["provider"]?.text == "acp") {
            throw NativeError.message(L10n.pick("Откройте обычное окно для создания постоянной копии Git.",
                                               "Use a regular window to create a persistent Git checkout."))
        }
        try start()
        lastActivity = Date()
        let connection = generation
        guard let input else { throw NativeError.message(L10n.text("Соединение закрыто.")) }
        if method == "process" && turnOutstanding {
            throw NativeError.message(L10n.text("Предыдущий запрос ещё не завершился в ядре. Повтор отключён во избежание двойной записи."))
        }
        guard pending[id] == nil else { throw NativeError.message(L10n.text("Запрос уже выполняется.")) }
        let message = JSONValue.object(["id": .string(id), "method": .string(method), "params": .object(params)])
        var data = try JSONEncoder().encode(message)
        // Claude's one-time history bootstrap can contain 300k Unicode scalars.
        // Keep the wire ceiling aligned with NativeBackend, including JSON escapes.
        guard data.count <= 4 * 1024 * 1024 else { throw NativeError.message(L10n.text("Запрос превышает локальный лимит.")) }
        data.append(10)
        return try await withCheckedThrowingContinuation { continuation in
            pending[id] = continuation
            if method == "process" { turnRequestID = id; turnOutstanding = true }
            onID?(id)
            input.send(data, id: id) { [weak self] in
                guard let self, generation == connection else { return }
                failAll(L10n.pick("Связь с ядром прервана. Проверьте результат перед повтором.",
                                  "Connection lost. Check the outcome before retrying."))
            }
            // A live turn stays pending until the bounded provider finishes or the bridge exits.
            // Timing out only the UI could make an unfinished mutation appear safe to retry.
            if Self.usesShortDeadline(method, params) {
                deadlines[id] = Task { [weak self] in
                    do { try await Task.sleep(for: .seconds(120)) } catch { return }
                    guard let self, !Task.isCancelled, self.generation == connection else { return }
                    self.deadlines.removeValue(forKey: id)
                    self.input?.discard(id)
                    self.pending.removeValue(forKey: id)?.resume(throwing: NativeError.message(L10n.text("Ядро не ответило вовремя. Запрос не был повторён автоматически.")))
                }
            }
        }
    }

    private func receive(_ data: Data) {
        guard connected, !data.isEmpty else { return }
        lastActivity = Date()
        buffer.append(data)
        let limit = 8 * 1024 * 1024
        while !buffer.isEmpty {
            let newline = buffer.firstIndex(of: 10)
            guard buffer.distance(from: buffer.startIndex, to: newline ?? buffer.endIndex) <= limit else {
                retireInvalidConnection(L10n.text("Ответ ядра превышает лимит."))
                return
            }
            guard let newline else { return }
            let line = buffer.prefix(upTo: newline)
            buffer.removeSubrange(...newline)
            do {
                let message = try JSONDecoder().decode(JSONValue.self, from: line)
                if !message["event"].text.isEmpty { onEvent?(message); continue }
                guard case .string(let id) = message["id"], case .object(let fields) = message,
                      fields["result"] != nil || !message["error"].isNull else { throw CocoaError(.coderReadCorrupt) }
                if id == turnRequestID { turnOutstanding = false; turnRequestID = nil }
                deadlines.removeValue(forKey: id)?.cancel()
                guard let continuation = pending.removeValue(forKey: id) else { continue }
                if !message["error"].isNull {
                    let text = L10n.text(message["error"]["message"].text)
                    if message["error"]["cancelled"].flag && message["error"]["before_dispatch"].flag {
                        continuation.resume(throwing: NativeError.message(L10n.pick("Остановлено до отправки основного запроса.",
                                                                                  "Stopped before sending the main request.")))
                    } else if case .number(let resets) = message["error"]["resets_at"], resets.isFinite, resets > 0 {
                        continuation.resume(throwing: ClaudeLimitError(message: text, resetsAt: Date(timeIntervalSince1970: resets)))
                    } else { continuation.resume(throwing: NativeError.message(text)) }
                } else { continuation.resume(returning: message["result"]) }
            } catch {
                retireInvalidConnection(L10n.text("Неверный ответ локального протокола. Автоматический повтор отключён."))
                return
            }
        }
    }

    private func retireInvalidConnection(_ message: String) {
        // Drain stdout until exit. This connection is unusable, but a future
        // explicit request can start a new process once this one has closed.
        input?.close()
        input = nil
        buffer.removeAll()
        failAll(message)
    }

    private func failAll(_ message: String) {
        connected = false
        for timer in deadlines.values { timer.cancel() }
        deadlines.removeAll()
        if process?.isRunning != true { turnOutstanding = false; turnRequestID = nil }
        let continuations = pending.values
        pending.removeAll()
        for continuation in continuations { continuation.resume(throwing: NativeError.message(message)) }
    }

    /// Studio has its own pipe. EOF cancels the worker, but keep reading its final receipt.
    func finishStudioWork() { input?.close(); input = nil }

    func shutdown() {
        shuttingDown = true
        // Keep draining stdout until EOF, without forwarding events. The bridge joins its
        // workers on stdin EOF and a final bootstrap reply can exceed the pipe capacity.
        if !bridgeIsRunning { output?.readabilityHandler = nil }
        input?.close()
        input = nil
        // EOF interrupts model turns, lets core writes finish, and closes Codex.
        // Killing the bridge here would orphan that child or interrupt a store write.
        failAll(L10n.text("Соединение закрыто."))
    }
}
