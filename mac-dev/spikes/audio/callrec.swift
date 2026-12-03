// callrec: spike for call recording in Day Recorder.
//
// Watches Core Audio's per-process state. When any other process starts using the
// microphone, a "call" starts: we record
//   mic.caf     the default microphone          (you)
//   others.caf  only that app's audio output    (the participants), via a Core Audio process tap
// and stop `--hangover` seconds after that app releases the mic. Each call goes in its own
// folder with meta.json (app, times, formats, first-sample offsets to line the tracks up).
//
//   callrec --list                       print processes using audio, then exit
//   callrec [--out DIR] [--hangover S] [--exit-after-call]
//
// Build: see run_test.sh (needs macOS 14.2+ for process taps).

import AVFoundation
import AudioToolbox
import CoreAudio
import Darwin
import Foundation

setvbuf(stdout, nil, _IOLBF, 0)

// MARK: Core Audio helpers

func address(_ sel: AudioObjectPropertySelector,
             _ scope: AudioObjectPropertyScope = kAudioObjectPropertyScopeGlobal) -> AudioObjectPropertyAddress {
    AudioObjectPropertyAddress(mSelector: sel, mScope: scope, mElement: kAudioObjectPropertyElementMain)
}

func prop<T>(_ obj: AudioObjectID, _ sel: AudioObjectPropertySelector, _ fallback: T) -> T {
    var addr = address(sel)
    var size = UInt32(MemoryLayout<T>.size)
    var value = fallback
    let err = withUnsafeMutablePointer(to: &value) { AudioObjectGetPropertyData(obj, &addr, 0, nil, &size, $0) }
    return err == noErr ? value : fallback
}

func stringProp(_ obj: AudioObjectID, _ sel: AudioObjectPropertySelector) -> String {
    var addr = address(sel)
    var size = UInt32(MemoryLayout<CFString?>.size)
    var value: CFString? = nil
    let err = withUnsafeMutablePointer(to: &value) { AudioObjectGetPropertyData(obj, &addr, 0, nil, &size, $0) }
    return err == noErr ? ((value as String?) ?? "") : ""
}

func objectList(_ obj: AudioObjectID, _ sel: AudioObjectPropertySelector,
                _ scope: AudioObjectPropertyScope = kAudioObjectPropertyScopeGlobal) -> [AudioObjectID] {
    var addr = address(sel, scope)
    var size: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(obj, &addr, 0, nil, &size) == noErr, size > 0 else { return [] }
    var ids = [AudioObjectID](repeating: 0, count: Int(size) / MemoryLayout<AudioObjectID>.size)
    guard AudioObjectGetPropertyData(obj, &addr, 0, nil, &size, &ids) == noErr else { return [] }
    return ids
}

let systemObject = AudioObjectID(kAudioObjectSystemObject)

struct AudioProc {
    let obj: AudioObjectID
    let pid: pid_t
    let bundle: String
    let exe: String
    let input: Bool
    let output: Bool

    /// Groups an app with its helper processes (Chrome/Teams/Slack do audio in helpers).
    var family: String {
        if !bundle.isEmpty {
            if let r = bundle.range(of: ".helper", options: .caseInsensitive) { return String(bundle[..<r.lowerBound]) }
            return bundle
        }
        return exe
    }
}

func exeName(_ pid: pid_t) -> String {
    var buf = [CChar](repeating: 0, count: 4096)
    guard proc_pidpath(pid, &buf, UInt32(buf.count)) > 0 else { return "pid\(pid)" }
    return URL(fileURLWithPath: String(cString: buf)).lastPathComponent
}

func audioProcesses() -> [AudioProc] {
    objectList(systemObject, kAudioHardwarePropertyProcessObjectList).map { o in
        let pid: pid_t = prop(o, kAudioProcessPropertyPID, -1)
        return AudioProc(obj: o, pid: pid,
                         bundle: stringProp(o, kAudioProcessPropertyBundleID),
                         exe: exeName(pid),
                         input: prop(o, kAudioProcessPropertyIsRunningInput, UInt32(0)) != 0,
                         output: prop(o, kAudioProcessPropertyIsRunningOutput, UInt32(0)) != 0)
    }
}

// MARK: devices

func deviceName(_ d: AudioObjectID) -> String { stringProp(d, kAudioObjectPropertyName) }
func deviceUID(_ d: AudioObjectID) -> String { stringProp(d, kAudioDevicePropertyDeviceUID) }

func channels(_ d: AudioObjectID, _ scope: AudioObjectPropertyScope) -> Int {
    var addr = address(kAudioDevicePropertyStreamConfiguration, scope)
    var size: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(d, &addr, 0, nil, &size) == noErr, size > 0 else { return 0 }
    let raw = UnsafeMutableRawPointer.allocate(byteCount: Int(size), alignment: 16)
    defer { raw.deallocate() }
    guard AudioObjectGetPropertyData(d, &addr, 0, nil, &size, raw) == noErr else { return 0 }
    return UnsafeMutableAudioBufferListPointer(raw.assumingMemoryBound(to: AudioBufferList.self))
        .reduce(0) { $0 + Int($1.mNumberChannels) }
}

func defaultDevice(_ sel: AudioObjectPropertySelector) -> AudioObjectID { prop(systemObject, sel, AudioObjectID(0)) }
var defaultInput: AudioObjectID { defaultDevice(kAudioHardwarePropertyDefaultInputDevice) }
var defaultOutput: AudioObjectID { defaultDevice(kAudioHardwarePropertyDefaultOutputDevice) }

func setDefault(_ sel: AudioObjectPropertySelector, _ device: AudioObjectID) -> OSStatus {
    var addr = address(sel)
    var d = device
    return AudioObjectSetPropertyData(systemObject, &addr, 0, nil, UInt32(MemoryLayout<AudioObjectID>.size), &d)
}

/// The mic the call app is actually using (it may not be the system default).
func inputDeviceOf(_ procs: [AudioProc]) -> AudioObjectID? {
    for p in procs where p.input {
        if let d = objectList(p.obj, kAudioProcessPropertyDevices, kAudioObjectPropertyScopeInput)
            .first(where: { channels($0, kAudioObjectPropertyScopeInput) > 0 }) { return d }
    }
    return nil
}

func hostSeconds(_ t: UInt64) -> Double {
    var tb = mach_timebase_info_data_t()
    mach_timebase_info(&tb)
    return Double(t) * Double(tb.numer) / Double(tb.denom) / 1e9
}

struct SpikeError: Error, CustomStringConvertible {
    let description: String
    init(_ what: String, _ status: OSStatus = 0) { description = status == 0 ? what : "\(what) (OSStatus \(status))" }
}

// MARK: process tap -> private aggregate device -> IOProc

final class ProcessTap {
    private var tapID = AudioObjectID(kAudioObjectUnknown)
    private var aggID = AudioObjectID(kAudioObjectUnknown)
    private var procID: AudioDeviceIOProcID?
    let format: AVAudioFormat

    init(processes: [AudioObjectID], onBuffer: @escaping (AVAudioPCMBuffer, UInt64) -> Void) throws {
        let desc = CATapDescription(stereoMixdownOfProcesses: processes)
        desc.uuid = UUID()
        desc.name = "callrec"
        desc.isPrivate = true
        desc.muteBehavior = .unmuted
        var tap = AudioObjectID(kAudioObjectUnknown)
        var err = AudioHardwareCreateProcessTap(desc, &tap)
        guard err == noErr else { throw SpikeError("create process tap", err) }
        tapID = tap

        var asbd: AudioStreamBasicDescription = prop(tap, kAudioTapPropertyFormat, AudioStreamBasicDescription())
        guard let fmt = AVAudioFormat(streamDescription: &asbd) else {
            AudioHardwareDestroyProcessTap(tap)
            throw SpikeError("read tap format")
        }
        format = fmt

        let outUID = deviceUID(defaultOutput)   // only the clock: the tap gets the app's audio wherever it plays
        let agg: [String: Any] = [
            kAudioAggregateDeviceNameKey: "callrec-tap",
            kAudioAggregateDeviceUIDKey: UUID().uuidString,
            kAudioAggregateDeviceMainSubDeviceKey: outUID,
            kAudioAggregateDeviceIsPrivateKey: true,
            kAudioAggregateDeviceIsStackedKey: false,
            kAudioAggregateDeviceTapAutoStartKey: true,
            kAudioAggregateDeviceSubDeviceListKey: [[kAudioSubDeviceUIDKey: outUID]],
            kAudioAggregateDeviceTapListKey: [[kAudioSubTapDriftCompensationKey: true,
                                               kAudioSubTapUIDKey: desc.uuid.uuidString]],
        ]
        var aggregate = AudioObjectID(kAudioObjectUnknown)
        err = AudioHardwareCreateAggregateDevice(agg as CFDictionary, &aggregate)
        guard err == noErr else { AudioHardwareDestroyProcessTap(tap); throw SpikeError("create aggregate device", err) }
        aggID = aggregate

        var proc: AudioDeviceIOProcID?
        err = AudioDeviceCreateIOProcIDWithBlock(&proc, aggregate, DispatchQueue(label: "callrec.tap")) { _, inData, inTime, _, _ in
            guard let buf = AVAudioPCMBuffer(pcmFormat: fmt, bufferListNoCopy: inData, deallocator: nil) else { return }
            onBuffer(buf, inTime.pointee.mHostTime)
        }
        guard err == noErr, let proc else { stop(); throw SpikeError("create IOProc", err) }
        procID = proc
        err = AudioDeviceStart(aggregate, proc)
        guard err == noErr else { stop(); throw SpikeError("start tap device", err) }
    }

    func stop() {
        if let procID {
            AudioDeviceStop(aggID, procID)
            AudioDeviceDestroyIOProcID(aggID, procID)
            self.procID = nil
        }
        if aggID != kAudioObjectUnknown { AudioHardwareDestroyAggregateDevice(aggID); aggID = AudioObjectID(kAudioObjectUnknown) }
        if tapID != kAudioObjectUnknown { AudioHardwareDestroyProcessTap(tapID); tapID = AudioObjectID(kAudioObjectUnknown) }
    }
}

// MARK: one call

/// One continuous recording on one device. A device switch ends it and starts the next one.
final class Segment {
    let file: String
    let device: String
    let format: String
    var firstHost: UInt64 = 0
    var writer: AVAudioFile?
    init(dir: URL, file: String, device: String, format: AVAudioFormat) throws {
        self.file = file
        self.device = device
        self.format = "\(Int(format.sampleRate)) Hz \(format.channelCount) ch"
        writer = try AVAudioFile(forWriting: dir.appendingPathComponent(file), settings: format.settings,
                                 commonFormat: format.commonFormat, interleaved: format.isInterleaved)
    }
}

final class Call {
    let family: String
    let dir: URL
    let started = Date()
    let startHost = mach_absolute_time()
    private let lock = NSLock()
    private var micEngine: AVAudioEngine?
    private(set) var micDevice = AudioObjectID(0)
    private var tap: ProcessTap?
    private(set) var tapped: [AudioObjectID] = []
    private(set) var tapClock = ""
    private var mic: [Segment] = []
    private var others: [Segment] = []
    private var pids = Set<pid_t>()
    private var errors: [String] = []

    init(family: String, root: URL) {
        self.family = family
        let stamp = ISO8601DateFormatter.string(from: started, timeZone: .current, formatOptions: [.withFullDate, .withTime])
        dir = root.appendingPathComponent("\(stamp)_\(family.replacingOccurrences(of: "/", with: "_"))")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    }

    var micRunning: Bool { micEngine?.isRunning ?? false }

    private func name(_ base: String, _ n: Int) -> String { n == 0 ? "\(base).caf" : "\(base)-\(n + 1).caf" }

    /// Record `device` (the mic the call app uses). Restarts on a device change, or if the engine
    /// stopped (device unplugged).
    func recordMic(_ device: AudioObjectID) {
        if device == micDevice && micRunning { return }
        stopMic()
        let engine = AVAudioEngine()
        let input = engine.inputNode
        var dev = device
        if let unit = input.audioUnit {
            let err = AudioUnitSetProperty(unit, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global, 0,
                                           &dev, UInt32(MemoryLayout<AudioDeviceID>.size))
            if err != noErr { errors.append("mic: select \(deviceName(device)) (OSStatus \(err))") }
        }
        let fmt = input.outputFormat(forBus: 0)
        do {
            guard fmt.sampleRate > 0 else { throw SpikeError("\(deviceName(device)) has no input format") }
            let seg = try Segment(dir: dir, file: name("mic", mic.count), device: deviceName(device), format: fmt)
            lock.lock(); mic.append(seg); lock.unlock()
            input.installTap(onBus: 0, bufferSize: 4096, format: fmt) { [weak self] buf, when in
                guard let self else { return }
                self.lock.lock(); defer { self.lock.unlock() }
                if seg.firstHost == 0 { seg.firstHost = when.hostTime }
                try? seg.writer?.write(from: buf)
            }
            try engine.start()
            micEngine = engine
            micDevice = device
            print("  mic: \(deviceName(device)) -> \(seg.file) (\(seg.format))")
        } catch {
            errors.append("mic: \(error)")
            print("  mic: FAILED on \(deviceName(device)): \(error)")
            micDevice = device   // don't retry every tick; a later device change retries
        }
    }

    private func stopMic() {
        guard let engine = micEngine else { return }
        engine.inputNode.removeTap(onBus: 0)
        engine.stop()
        micEngine = nil
        lock.lock(); mic.last?.writer = nil; lock.unlock()
    }

    /// Tap the app's processes. Retaps when its helpers change or the output device changes
    /// (the tap's aggregate device is clocked by the output device).
    func recordOthers(_ procs: [AudioProc]) {
        let objs = procs.map(\.obj).sorted()
        let clock = deviceUID(defaultOutput)
        guard !objs.isEmpty, objs != tapped || clock != tapClock else { return }
        stopTap()
        procs.forEach { pids.insert($0.pid) }
        tapped = objs
        tapClock = clock
        var seg: Segment?
        do {
            let t = try ProcessTap(processes: objs) { [weak self] buf, host in
                guard let self else { return }
                self.lock.lock(); defer { self.lock.unlock() }
                guard let seg else { return }
                if seg.firstHost == 0 { seg.firstHost = host }
                try? seg.writer?.write(from: buf)
            }
            let s = try Segment(dir: dir, file: name("others", others.count), device: deviceName(defaultOutput), format: t.format)
            lock.lock(); others.append(s); seg = s; lock.unlock()
            tap = t
            print("  others: \(procs.map { "\($0.exe)[\($0.pid)]" }.joined(separator: ", ")), playing to "
                  + "\(deviceName(defaultOutput)) -> \(s.file) (\(s.format))")
        } catch {
            errors.append("tap: \(error)")
            print("  others: FAILED \(error)")
        }
    }

    private func stopTap() {
        tap?.stop()
        tap = nil
        lock.lock(); others.last?.writer = nil; lock.unlock()
    }

    func stop() {
        stopTap()
        stopMic()
        let ended = Date()
        func list(_ segs: [Segment]) -> [[String: Any]] {
            segs.map { s in
                var d: [String: Any] = ["file": s.file, "device": s.device, "format": s.format]
                // seconds after the call started that this file's first sample was recorded
                d["starts_at_s"] = s.firstHost == 0 ? NSNull() : hostSeconds(s.firstHost) - hostSeconds(startHost)
                return d
            }
        }
        lock.lock()
        let meta: [String: Any] = [
            "app": family, "pids": pids.sorted(),
            "started": ISO8601DateFormatter().string(from: started), "ended": ISO8601DateFormatter().string(from: ended),
            "seconds": ended.timeIntervalSince(started),
            "mic": list(mic), "others": list(others), "errors": errors,
        ]
        lock.unlock()
        if let data = try? JSONSerialization.data(withJSONObject: meta, options: [.prettyPrinted, .sortedKeys]) {
            try? data.write(to: dir.appendingPathComponent("meta.json"))
        }
        print("call ended: \(family), \(Int(ended.timeIntervalSince(started)))s, \(mic.count) mic + \(others.count) others files -> \(dir.path)")
    }
}

// MARK: main

let args = CommandLine.arguments
func option(_ name: String) -> String? {
    guard let i = args.firstIndex(of: name), i + 1 < args.count else { return nil }
    return args[i + 1]
}
let me = getpid()
let myExe = exeName(me)

if args.contains("--list") {
    for p in audioProcesses() where p.pid != me {
        print(String(format: "%5d  in:%@ out:%@  %@  (%@)", p.pid, p.input ? "Y" : "-", p.output ? "Y" : "-",
                     p.exe, p.bundle.isEmpty ? "no bundle id" : p.bundle))
    }
    exit(0)
}

if args.contains("--devices") {
    for d in objectList(systemObject, kAudioHardwarePropertyDevices) {
        let i = channels(d, kAudioObjectPropertyScopeInput), o = channels(d, kAudioObjectPropertyScopeOutput)
        print("\(d)\tin:\(i) out:\(o)\t\(deviceName(d))\(d == defaultInput ? "  [default input]" : "")"
              + "\(d == defaultOutput ? "  [default output]" : "")")
    }
    exit(0)
}

// Test helper: callrec --set-default input|output DEVICE_ID
if let which = option("--set-default"), let id = UInt32(args.last ?? "") {
    let sel = which == "input" ? kAudioHardwarePropertyDefaultInputDevice : kAudioHardwarePropertyDefaultOutputDevice
    let err = setDefault(sel, id)
    print(err == noErr ? "default \(which) -> \(deviceName(id))" : "failed (OSStatus \(err))")
    exit(err == noErr ? 0 : 1)
}

let root = URL(fileURLWithPath: option("--out") ?? "calls")
let hangover = Double(option("--hangover") ?? "10") ?? 10
let exitAfterCall = args.contains("--exit-after-call")

switch AVCaptureDevice.authorizationStatus(for: .audio) {
case .authorized: print("microphone permission: granted")
case .notDetermined:
    print("microphone permission: asking")
    AVCaptureDevice.requestAccess(for: .audio) { ok in print("microphone permission: \(ok ? "granted" : "denied")") }
default: print("microphone permission: DENIED (mic track will be silent)")
}

/// System processes that use the mic but are never a call (FaceTime's avconferenced is not here).
let ignoredFamilies: Set<String> = [
    "com.apple.CoreSpeech", "com.apple.assistantd", "com.apple.SiriNCService",
    "com.apple.accessibility.heard", "com.apple.universalaccessd", "com.apple.controlcenter",
]

var call: Call?
var quietSince: Date?

func finish() {
    call?.stop()
    call = nil
    quietSince = nil
}

for sig in [SIGINT, SIGTERM] {
    signal(sig, SIG_IGN)
    let src = DispatchSource.makeSignalSource(signal: sig, queue: .main)
    src.setEventHandler { finish(); exit(0) }
    src.resume()
    _ = Unmanaged.passRetained(src)  // keep alive
}

print("watching for calls (hangover \(hangover)s), output in \(root.path)")
let timer = Timer(timeInterval: 0.5, repeats: true) { _ in
    // Never record ourselves, or another copy of the recorder.
    let procs = audioProcesses().filter { $0.pid != me && $0.exe != myExe }
    if call == nil, let p = procs.first(where: { p in
        // A call = one app (with its helpers) both using the mic and playing audio. Mic-only users
        // (dictation, Siri's corespeechd, other recorders) aren't calls.
        p.input && !ignoredFamilies.contains(p.family)
            && procs.contains { $0.family == p.family && $0.output }
    }) {
        print("call started: \(p.family) (\(p.exe)[\(p.pid)] is using the microphone and playing audio)")
        call = Call(family: p.family, root: root)
    }
    guard let c = call else { return }
    let family = procs.filter { $0.family == c.family }
    quietSince = family.contains(where: \.input) ? nil : (quietSince ?? Date())
    if let q = quietSince, Date().timeIntervalSince(q) >= hangover {
        finish()
        if exitAfterCall { exit(0) }
        return
    }
    if quietSince == nil { c.recordMic(inputDeviceOf(family) ?? defaultInput) }
    c.recordOthers(family)
}
RunLoop.main.add(timer, forMode: .common)
RunLoop.main.run()
