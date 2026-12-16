// pipeline: runs the recorder's own Transcripts (plugin/mac/macos/AudioRecorder.swift) on prepared call folders,
// to check the echo-cancel wiring end to end without a live call (pipeline.sh builds the folders).
//   pipeline ended DIR     a finished call: Transcripts.add, as at the end of a session
//   pipeline pieces DIR    a call still going: its mic file finishes first (must wait), then the app's sound
//                          file (both then turned into text), then the session ends
import Foundation

@main
struct Main {
    static func wait(_ dir: URL, for name: String, _ s: Double = 180) {
        let end = Date().addingTimeInterval(s)
        while !FileManager.default.fileExists(atPath: dir.appendingPathComponent(name).path) && Date() < end {
            Thread.sleep(forTimeInterval: 0.5)
        }
    }

    static func main() {
        let mode = CommandLine.arguments[1], dir = URL(fileURLWithPath: CommandLine.arguments[2])
        let fm = FileManager.default
        if mode == "pieces" {
            Transcripts.shared.addPiece(dir, file: "mic.caf", track: "mic", offset: 0, seconds: 36.5)
            Thread.sleep(forTimeInterval: 3)
            print("mic waited for the app's sound: \(!fm.fileExists(atPath: dir.appendingPathComponent("mic.lines.json").path))")
            Transcripts.shared.addPiece(dir, file: "out.caf", track: "out", offset: 0.85, seconds: 37)
            wait(dir, for: "mic.lines.json")
            print("after both: mic text \(fm.fileExists(atPath: dir.appendingPathComponent("mic.lines.json").path)), "
                  + "mic audio deleted \(!fm.fileExists(atPath: dir.appendingPathComponent("mic.caf").path)), "
                  + "app audio kept \(fm.fileExists(atPath: dir.appendingPathComponent("out.caf").path))")
        }
        Transcripts.shared.add(dir)
        let end = Date().addingTimeInterval(240)
        while Date() < end {
            if let m = Transcripts.readMeta(dir), m["transcript"] != nil { break }
            Thread.sleep(forTimeInterval: 0.5)
        }
        print("left in the folder: \(((try? fm.contentsOfDirectory(atPath: dir.path)) ?? []).sorted())")
    }
}
