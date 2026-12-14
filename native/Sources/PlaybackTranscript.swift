import Foundation

/// Voice Processing I/O handles acoustic echo first. Apple Speech may still
/// include part of a spoken answer in a revisable, cumulative hypothesis.
/// Match only its leading words and retain the user's original spelling.
struct PlaybackTranscript {
    private struct Word {
        let key: String
        let start: String.Index
    }

    private let spoken: [String]
    private let starts: [String: [Int]]
    private let numbers: NumberFormatter
    private var prefixCount = 0
    private var heardUser = false
    private var finishedAt: ContinuousClock.Instant?
    private(set) var tentative = false

    init(reply: String, locale: Locale = Locale(identifier: "ru-RU")) {
        let numbers = NumberFormatter()
        numbers.locale = locale
        numbers.numberStyle = .spellOut
        self.numbers = numbers
        let words = Self.words(reply, numbers: numbers).map(\.key)
        spoken = words
        starts = Dictionary(grouping: words.indices, by: { words[$0] })
    }

    mutating func finished(now: ContinuousClock.Instant = .now) { finishedAt = now }

    /// nil means no reliable user speech yet. A single unfamiliar word gets
    /// a short settling period. Common interjections cut playback immediately.
    mutating func userText(_ raw: String, final: Bool, settled: Bool = false,
                           now: ContinuousClock.Instant = .now) -> String? {
        tentative = false
        if !heardUser, prefixCount == 0, let finishedAt, now - finishedAt > .milliseconds(650) {
            return raw.isEmpty ? nil : raw
        }
        let words = Self.words(raw, numbers: numbers)
        guard !words.isEmpty else { return nil }
        let matched = match(words, partial: !final)
        if matched == words.count {
            prefixCount = matched
            return nil
        }
        // "I" or "но" can occur in both phrases. Avoid eating the first
        // word of the user's sentence on that evidence alone.
        let trim = matched >= 2 || (matched == 1 && prefixCount > 0 && words[0].key.count >= 4) ? matched : 0
        let firstNew = words[trim]
        if !heardUser, !final, !settled, words.count - trim == 1,
           !Self.interjections.contains(firstNew.key), finishedAt == nil || trim > 0 {
            tentative = firstNew.key.count > 1
            return nil
        }
        prefixCount = trim
        heardUser = true
        return trim == 0 ? raw : String(raw[firstNew.start...])
    }

    private static func key(_ word: Substring) -> String {
        let folded = word.lowercased().replacingOccurrences(of: "ё", with: "е")
        switch folded {
        case "две": return "два"
        case "одна", "одну", "одно": return "один"
        case "дві": return "два"
        default: return folded
        }
    }

    private static func words(_ text: String, numbers: NumberFormatter) -> [Word] {
        var result: [Word] = []
        for word in text.split(whereSeparator: { !$0.isLetter && !$0.isNumber }) {
            // The model may write "twenty two" and Speech return "22", or
            // vice versa. Keep all expanded words mapped to the same index.
            if word.first?.isNumber == true, word.count <= 9, let value = Int(word),
               let spelling = numbers.string(from: NSNumber(value: value)) {
                for part in spelling.split(whereSeparator: { !$0.isLetter && !$0.isNumber }) {
                    result.append(Word(key: key(part), start: word.startIndex))
                }
            } else {
                result.append(Word(key: key(word), start: word.startIndex))
            }
        }
        return result
    }

    private static let interjections: Set<String> = [
        "стоп", "хватит", "постой", "стой", "подожди", "секунду", "погоди", "нет", "тише", "пауза",
        "зачекай", "почекай", "досить", "зупинись", "ні", "stop", "hold", "pause", "wait", "no"
    ]

    static func onlyStopsPlayback(_ raw: String) -> Bool {
        let words = raw.split(whereSeparator: { !$0.isLetter && !$0.isNumber })
        guard words.count == 1 else { return false }
        return ["стоп", "хватит", "тише", "пауза", "подожди", "погоди", "постой", "стой", "секунду",
                "зачекай", "почекай", "досить", "зупинись", "stop", "pause", "wait"].contains(key(words[0]))
    }

    /// A number by itself (or mixed with words from the reply) can be a
    /// misheard interruption, e.g. Russian "стоп" transcribed as "100".
    /// Preserve the original for the operator rather than guessing intent.
    func needsReview(_ raw: String) -> Bool {
        let parts = raw.split(whereSeparator: { !$0.isLetter && !$0.isNumber })
        guard let first = parts.first, first.allSatisfy(\.isNumber) else { return false }
        return parts.dropFirst().allSatisfy { $0.allSatisfy(\.isNumber) || starts[Self.key($0)] != nil }
    }

    private func match(_ heard: [Word], partial: Bool) -> Int {
        // Recognition revises incomplete last words ("зада" → "задачи").
        // Do not barge in on the unfinished syllable.
        if partial, heard.count == 1, spoken.contains(where: { $0.hasPrefix(heard[0].key) }) { return 1 }
        var best = 0
        for start in starts[heard[0].key] ?? [] {
            var i = 1, j = start + 1
            while i < heard.count, j < spoken.count {
                let word = heard[i].key
                if word == spoken[j] {
                    i += 1; j += 1
                } else if partial && i == heard.count - 1 && spoken[j].hasPrefix(word) {
                    return heard.count
                } else if i >= 2, j + 1 < spoken.count, spoken[j].count <= 3,
                          partial, i == heard.count - 1, spoken[j + 1].hasPrefix(word) {
                    return heard.count
                } else if i >= 2, j + 1 < spoken.count, spoken[j].count <= 3,
                          !Self.interjections.contains(word), spoken[j + 1] == word {
                    // Apple sometimes skips a short preposition or pronoun.
                    i += 1; j += 2
                } else if i >= 2, !Self.interjections.contains(word), i + 1 < heard.count,
                          j + 1 < spoken.count, heard[i + 1].key == spoken[j + 1],
                          word.prefix(3) == spoken[j].prefix(3) {
                    // An inflection was revised inside otherwise matching speech.
                    i += 2; j += 2
                } else if (i >= 2 || heard[0].key.count >= 5), !Self.interjections.contains(word),
                          let later = ((j + 1)..<min(spoken.count, j + 6)).first(where: { k in
                              guard spoken[k] == word else { return false }
                              if i + 1 == heard.count { return word.count >= 5 }
                              return k + 1 < spoken.count && spoken[k + 1] == heard[i + 1].key
                          }) {
                    // The microphone can lose several words under a louder voice.
                    // Rejoin the same sentence only at a recognizable continuation.
                    i += 1; j = later + 1
                } else { break }
            }
            best = max(best, i)
            if best == heard.count { break }
        }
        return best
    }
}
