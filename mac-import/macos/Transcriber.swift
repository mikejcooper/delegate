// Speech to text for Day Recorder's audio, on this Mac (Apple's SpeechAnalyzer, macOS 26+).
// Nothing is sent anywhere. The speech model for the language is downloaded by macOS once.

import AVFoundation
import Foundation
import Speech

struct SpokenLine: Codable {
    let start: Double   // seconds from the start of the audio file
    let end: Double
    let text: String
}

enum TranscribeError: Error, CustomStringConvertible {
    case noLanguage(String)
    case unreadable(String)    // nothing to read, e.g. a file cut off by a crash
    case timedOut(Double)
    var description: String {
        switch self {
        case .noLanguage(let l): return "no speech model for \(l)"
        case .unreadable(let why): return "unreadable audio file (\(why))"
        case .timedOut(let s): return "speech recognition took over \(Int(s))s"
        }
    }
}

/// Resumes once: with whichever finishes first, the work or the time limit.
private final class Once<T>: @unchecked Sendable {
    private let lock = NSLock()
    private var done = false
    private let cont: CheckedContinuation<T, Error>
    init(_ cont: CheckedContinuation<T, Error>) { self.cont = cont }
    func finish(_ r: Result<T, Error>) {
        lock.lock(); defer { lock.unlock() }
        guard !done else { return }
        done = true
        cont.resume(with: r)
    }
}

@available(macOS 26.0, *)
enum Transcriber {
    /// The user's language if speech recognition supports it, else US English.
    static func locale() async throws -> Locale {
        if let l = await SpeechTranscriber.supportedLocale(equivalentTo: Locale.current) { return l }
        if let l = await SpeechTranscriber.supportedLocale(equivalentTo: Locale(identifier: "en_US")) { return l }
        throw TranscribeError.noLanguage(Locale.current.identifier)
    }

    /// Text of an audio file, line by line with times. Empty when nobody spoke. Never hangs: gives up
    /// after 1.5x the audio's length (at least 2 min). Speech recognition can wait forever on a broken
    /// file, which would block every session queued after it.
    static func transcribe(_ url: URL) async throws -> [SpokenLine] {
        let length: AVAudioFramePosition
        let rate: Double
        do {
            let f = try AVAudioFile(forReading: url)
            length = f.length
            rate = f.processingFormat.sampleRate
        } catch {
            throw TranscribeError.unreadable("\(error)")
        }
        guard length > 0, rate > 0 else { throw TranscribeError.unreadable("no audio in it") }
        let limit = max(120, Double(length) / rate * 1.5)
        return try await withCheckedThrowingContinuation { cont in
            let once = Once(cont)
            let work = Task { do { once.finish(.success(try await run(url))) } catch { once.finish(.failure(error)) } }
            DispatchQueue.global().asyncAfter(deadline: .now() + limit) {
                work.cancel()   // a hung recogniser may ignore this; we stop waiting for it anyway
                once.finish(.failure(TranscribeError.timedOut(limit)))
            }
        }
    }

    private static func run(_ url: URL) async throws -> [SpokenLine] {
        let transcriber = SpeechTranscriber(locale: try await locale(), preset: .transcription)
        if let install = try await AssetInventory.assetInstallationRequest(supporting: [transcriber]) {
            try await install.downloadAndInstall()   // first use of this language only
        }
        let collect = Task { () -> [SpokenLine] in
            var lines: [SpokenLine] = []
            for try await r in transcriber.results {
                let text = String(r.text.characters).trimmingCharacters(in: .whitespacesAndNewlines)
                guard !text.isEmpty else { continue }
                lines.append(SpokenLine(start: r.range.start.seconds, end: r.range.end.seconds, text: text))
            }
            return lines
        }
        let file = try AVAudioFile(forReading: url)
        let analyzer = SpeechAnalyzer(modules: [transcriber])
        if let last = try await analyzer.analyzeSequence(from: file) {
            try await analyzer.finalizeAndFinish(through: last)
        } else {
            await analyzer.cancelAndFinishNow()
        }
        return try await collect.value
    }
}
