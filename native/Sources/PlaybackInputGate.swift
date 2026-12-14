import Foundation

/// Soft-spoken replies leaking from the speakers can dominate Apple Speech's
/// automatic gain between words. Use a short look-behind *only* while the Mac
/// is reading. An open gate is never itself evidence of a user command.
final class PlaybackInputGate {
    private var reference = 0.0
    private var peak = 0.0
    private var runnerUp = 0.0
    private var threshold = 0.0
    private var hold = 0
    private var pending = [Data]()
    private var bytes = 0
    private(set) var active = false

    func beginPlayback() {
        endPlayback()
        // Levels are normalized from -60 to 0 dBFS. Allow a quieter follow-up
        // than the last utterance, with a ceiling for very loud microphones.
        if runnerUp > 0 { reference = runnerUp }
        peak = 0
        runnerUp = 0
        threshold = min(0.61, max(0.14, reference - 0.19))
        active = true
    }

    func endPlayback() {
        active = false
        hold = 0
        pending.removeAll(keepingCapacity: true)
        bytes = 0
    }

    func reset() {
        endPlayback()
        reference = 0
        peak = 0
        runnerUp = 0
    }

    /// Mono Int16 at 24 kHz. Keep at most 120 ms of input in RAM, so a
    /// consonant preceding the first voiced vowel is not lost. Replace quiet
    /// gaps with silence, retaining the timing used by the recognizer.
    func feed(_ data: Data, level: Double, append: (Data) -> Void) {
        guard !data.isEmpty else { return }
        if !active {
            // A single peak (for example, a tap on the keyboard) should not
            // force the next person to speak as loudly.
            runnerUp = max(runnerUp, min(peak, level))
            peak = max(peak, level)
            append(data)
            return
        }
        if level >= threshold { hold = 9_600 }
        if hold > 0 {
            pending.forEach(append)
            pending.removeAll(keepingCapacity: true)
            bytes = 0
            append(data)
            hold -= data.count
        } else {
            pending.append(data)
            bytes += data.count
            while bytes > 5_760 {
                let count = pending.removeFirst().count
                bytes -= count
                append(Data(count: count))
            }
        }
    }
}
