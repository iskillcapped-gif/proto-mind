import Foundation

/// Stored with the original operator message. No copies of progress text or
/// commands are needed to put a correction back at its submission boundary.
struct TaskUpdateAnchor: Codable, Equatable {
    let logID: String?
    let afterID: String?
    let duringAnswer: Bool

    init(log: JSONValue, streaming: Bool) {
        let logID = log["id"].text
        let after = log["entries"].items.last?["id"].text ?? ""
        self.logID = logID.isEmpty || logID.utf8.count > 200 ? nil : logID
        afterID = after.isEmpty || after.unicodeScalars.count > 220 ? nil : after
        duringAnswer = streaming
    }

    var isValid: Bool {
        (logID?.utf8.count ?? 0) <= 200 && (afterID?.unicodeScalars.count ?? 0) <= 220
            && logID?.contains("\0") != true && afterID?.contains("\0") != true
    }

    /// Progress retains a rolling window. A dropped predecessor belongs
    /// before the oldest remaining row, never at the end of a lengthy job.
    func boundary(in entries: [JSONValue]) -> Int {
        var index = afterID.flatMap { id in entries.lastIndex { $0["id"].text == id }.map { $0 + 1 } } ?? 0
        if duringAnswer, index < entries.count, entries[index]["id"].text.hasPrefix("commentary:earlier-answer:") {
            index += 1
        }
        return index
    }
}

/// The UI joins the two sides of a turn without modifying provider history or
/// moving attachment ownership. Adjacent messages outside the current page
/// may still contain the source for the first visible reply.
struct TaskUpdatePlacement {
    private(set) var inline: [UUID: [TaskUpdate]] = [:]
    private(set) var original: [UUID: [TaskUpdate]] = [:]
    private(set) var live: [TaskUpdate] = []

    static func streamBoundary(_ updates: [TaskUpdate], log: JSONValue, streaming: Bool) -> Int {
        guard streaming else { return updates.count }
        let last = log["entries"].items.last?["id"].text
        return updates.firstIndex { $0.anchor?.duringAnswer == true && $0.anchor?.afterID == last } ?? updates.count
    }

    init(messages: [ChatMessage], visible: Range<Int>, activeSource: UUID?) {
        guard !messages.isEmpty else { return }
        let start = max(0, visible.lowerBound - 1)
        let end = min(messages.count, visible.upperBound)
        if let activeSource, let source = messages.last, source.id == activeSource {
            live = source.taskUpdates ?? []
        }
        guard start < end else { return }
        for index in start..<end {
            let source = messages[index]
            guard source.role == "user", let updates = source.taskUpdates, !updates.isEmpty else { continue }
            let next = index + 1
            if next < end, messages[next].role != "user",
               let log = messages[next].workLog, log["schema"].text == "proto_mind.native_work_log.v1",
               log["public_only"].flag {
                let reply = messages[next]
                let bound = reply.turnReference.map { UUID(uuidString: $0["source_message_id"].text) == source.id } ?? true
                if bound {
                    for update in updates {
                        if let anchor = update.anchor, anchor.logID == nil || anchor.logID == log["id"].text {
                            inline[reply.id, default: []].append(update)
                        } else if visible.contains(index) {
                            // Older archives have no placement information.
                            original[source.id, default: []].append(update)
                        }
                    }
                    if source.id == activeSource { live = [] }
                    continue
                }
            }
            if source.id == activeSource {
                live = updates
            } else {
                original[source.id] = updates
            }
        }
    }
}
