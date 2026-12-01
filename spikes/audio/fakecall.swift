// fakecall: stands in for a meeting app in the callrec tests. It opens a microphone (like Zoom
// does) and plays an audio file (the "participants") for N seconds. Like a real meeting app it
// follows the default output device when that changes.
//   fakecall FILE SECONDS [INPUT_DEVICE_ID]   (no device id: the default mic)
import AVFoundation
import AudioToolbox

setvbuf(stdout, nil, _IOLBF, 0)
let args = CommandLine.arguments
let path = args[1]
let seconds = Double(args.count > 2 ? args[2] : "8") ?? 8
let inputDevice = args.count > 3 ? AudioDeviceID(args[3]) : nil

var micEngine = AVAudioEngine()
func startMic() {
    micEngine = AVAudioEngine()
    let input = micEngine.inputNode
    if var dev = inputDevice, let unit = input.audioUnit {
        AudioUnitSetProperty(unit, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global, 0,
                             &dev, UInt32(MemoryLayout<AudioDeviceID>.size))
    }
    input.installTap(onBus: 0, bufferSize: 4096, format: input.outputFormat(forBus: 0)) { _, _ in }
    do { try micEngine.start() } catch { print("fakecall: mic failed: \(error)") }
}

let file = try! AVAudioFile(forReading: URL(fileURLWithPath: path))
var playEngine = AVAudioEngine()
func startPlayback() {
    playEngine = AVAudioEngine()
    let player = AVAudioPlayerNode()
    playEngine.attach(player)
    playEngine.connect(player, to: playEngine.mainMixerNode, format: file.processingFormat)
    file.framePosition = 0
    player.scheduleFile(file, at: nil)
    player.volume = 0.3
    do { try playEngine.start(); player.play() } catch { print("fakecall: playback failed: \(error)") }
}

startMic()
startPlayback()
// The engines stop when the device under them changes: restart on the new one.
NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: nil, queue: .main) { n in
    if (n.object as AnyObject?) === playEngine { print("fakecall: output device changed, restarting playback"); startPlayback() }
    else if inputDevice == nil { print("fakecall: input device changed, restarting mic"); startMic() }
}

print("fakecall[\(getpid())]: mic open\(inputDevice.map { " on device \($0)" } ?? ""), "
      + "playing \(URL(fileURLWithPath: path).lastPathComponent) for \(seconds)s")
RunLoop.main.run(until: Date().addingTimeInterval(seconds))
playEngine.stop()
micEngine.stop()
print("fakecall: hung up")
