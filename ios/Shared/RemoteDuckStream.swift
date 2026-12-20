import Foundation

/// One SSE subscription on the existing paired endpoint. Only presentation
/// frames are repeatable. No task POST, code or chat text belongs to this path.
struct RemoteDuckStream {
    let target: RemoteConnection
    let seat: DuckSeat
    var allowLoopback = false

    private final class NoRedirect: NSObject, URLSessionTaskDelegate {
        func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                        newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) { completionHandler(nil) }
    }

    func follow(_ consume: @escaping @MainActor (DuckFrame) -> Void) async throws {
        guard let base = MobileWire.endpoint(target.endpoint, allowLoopback: allowLoopback),
              MobileWire.validSecret(target.token),
              let url = URL(string: "/v1/duck?seat=" + seat.rawValue, relativeTo: base)?.absoluteURL,
              url.host == base.host, url.scheme == base.scheme, url.port == base.port else { throw MobileClientError.disconnected }
        var request = URLRequest(url: url)
        request.setValue("Bearer " + target.token, forHTTPHeaderField: "Authorization")
        request.setValue("text/event-stream", forHTTPHeaderField: "Accept")
        request.setValue("identity", forHTTPHeaderField: "Accept-Encoding")
        let config = URLSessionConfiguration.ephemeral
        config.httpShouldSetCookies = false; config.httpCookieStorage = nil
        config.urlCredentialStorage = nil; config.urlCache = nil
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        config.timeoutIntervalForRequest = 6
        config.timeoutIntervalForResource = 24 * 60 * 60
        let session = URLSession(configuration: config, delegate: NoRedirect(), delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        try await withTaskCancellationHandler {
            let (bytes, response) = try await session.bytes(for: request)
            guard let http = response as? HTTPURLResponse else { throw MobileClientError.disconnected }
            guard http.statusCode == 200, http.mimeType?.lowercased() == "text/event-stream" else {
                var data = Data()
                for try await byte in bytes { if data.count > 1024 { break }; data.append(byte) }
                let code = (try? MobileWire.decoder().decode(MobileAPIError.self, from: data))?.error ?? "duck_unavailable"
                throw RemoteHTTPError(status: http.statusCode, code: code)
            }
            var line = Data()
            for try await byte in bytes {
                if byte == 10 {
                    try Task.checkCancellation()
                    if !line.isEmpty {
                        let frame = try DuckFrame.decodeLine(line)
                        await consume(frame)
                        line.removeAll(keepingCapacity: true)
                    }
                } else {
                    guard line.count < 512 else { throw MobileClientError.disconnected }
                    if byte != 13 { line.append(byte) }
                }
            }
            throw MobileClientError.disconnected
        } onCancel: {
            session.invalidateAndCancel()
        }
    }
}

/// Never read a backlog or a replacement chat out loud. Keep only the
/// pending request's text and the IDs seen just before its explicit submission.
struct DuckReplyTarget {
    let chat: UUID
    let seen: Set<UUID>
    let text: String
    init(page: MobileTranscript, text: String) {
        self.chat = page.chat.id
        self.seen = Set(page.messages.map(\.id))
        self.text = text.trimmingCharacters(in: .whitespacesAndNewlines)
    }
    enum Outcome: Equatable {
        case waiting, ambiguous, response(MobileMessage)
    }
    func resolve(_ page: MobileTranscript) -> Outcome {
        guard page.chat.id == chat else { return .ambiguous }
        let fresh = page.messages.filter { !seen.contains($0.id) }
        guard !fresh.isEmpty else { return .waiting }
        guard fresh.first?.role == "user", fresh.first?.text.trimmingCharacters(in: .whitespacesAndNewlines) == text,
              fresh.filter({ $0.role == "user" }).count == 1 else { return .ambiguous }
        guard page.chat.runID == nil, page.chat.status != "running" else { return .waiting }
        let answers = fresh.filter { $0.role == "assistant" && !$0.isError }
        guard answers.count == 1, let reply = answers.first, !reply.text.isEmpty else { return .ambiguous }
        return .response(reply)
    }
}
