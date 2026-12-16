// vpmic: records the microphone with Apple's voice processing on (echo cancellation), the way the
// recorder would do it live, for the echo-cancellation spike.
//   vpmic OUT.wav SECONDS [--ducking min|default] [--no-vp]
// Writes channel 0 as mono 16-bit wav at the input's rate. Voice processing gives the input node several
// channels (seen: 9); channel 0 is the processed voice.
import AVFoundation

setvbuf(stdout, nil, _IOLBF, 0)
let args = CommandLine.arguments
let out = URL(fileURLWithPath: args[1])
let seconds = Double(args.count > 2 ? args[2] : "10") ?? 10
let vp = !args.contains("--no-vp")
let minDucking = !(args.firstIndex(of: "--ducking").map { args[$0 + 1] == "default" } ?? false)

let engine = AVAudioEngine()
let input = engine.inputNode
if vp {
    do { try input.setVoiceProcessingEnabled(true) } catch { print("vpmic: voice processing failed: \(error)"); exit(1) }
    if minDucking {
        input.voiceProcessingOtherAudioDuckingConfiguration =
            AVAudioVoiceProcessingOtherAudioDuckingConfiguration(enableAdvancedDucking: false, duckingLevel: .min)
    }
}
let fmt = input.outputFormat(forBus: 0)
print("vpmic: voice processing \(vp ? "on" : "off")\(vp ? (minDucking ? ", minimal ducking" : ", default ducking") : ""); input \(fmt)")
let mono = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: fmt.sampleRate, channels: 1, interleaved: false)!
let file = try! AVAudioFile(forWriting: out, settings: [AVFormatIDKey: kAudioFormatLinearPCM, AVSampleRateKey: fmt.sampleRate,
                                                        AVNumberOfChannelsKey: 1, AVLinearPCMBitDepthKey: 16],
                            commonFormat: .pcmFormatFloat32, interleaved: false)
let q = DispatchQueue(label: "vpmic.write")
var firstHost: UInt64 = 0
input.installTap(onBus: 0, bufferSize: 4096, format: fmt) { buf, when in
    guard let src = buf.floatChannelData, buf.frameLength > 0,
          let copy = AVAudioPCMBuffer(pcmFormat: mono, frameCapacity: buf.frameLength) else { return }
    copy.frameLength = buf.frameLength
    memcpy(copy.floatChannelData![0], src[0], Int(buf.frameLength) * MemoryLayout<Float>.size)
    let host = when.hostTime
    q.async { if firstHost == 0 { firstHost = host }; try? file.write(from: copy) }
}
do { try engine.start() } catch { print("vpmic: start failed: \(error)"); exit(1) }
let startHost = mach_absolute_time()
print("vpmic: recording \(seconds)s to \(out.lastPathComponent)")
RunLoop.main.run(until: Date().addingTimeInterval(seconds))
input.removeTap(onBus: 0)
engine.stop()
q.sync { file.close() }
var tb = mach_timebase_info_data_t(); mach_timebase_info(&tb)
let lag = firstHost > startHost ? Double(firstHost - startHost) * Double(tb.numer) / Double(tb.denom) / 1e9 : 0
print("vpmic: done; first sample \(String(format: "%.3f", lag))s after start")
