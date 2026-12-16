// transcribe: the recorder's own on-device speech to text (plugin/mac/macos/Transcriber.swift) on one file.
//   transcribe FILE   prints [{start, end, text}] as JSON
import Foundation

@main
struct Main {
    static func main() async {
        guard #available(macOS 26.0, *) else { print("needs macOS 26"); exit(1) }
        do {
            let lines = try await Transcriber.transcribe(URL(fileURLWithPath: CommandLine.arguments[1]))
            let data = try JSONEncoder().encode(lines)
            print(String(data: data, encoding: .utf8)!)
        } catch {
            FileHandle.standardError.write("transcribe: \(error)\n".data(using: .utf8)!)
            exit(1)
        }
    }
}
