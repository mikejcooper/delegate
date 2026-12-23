// Audio recording for Day Recorder (macOS 14.2+): everything you hear and say on this Mac.
//
// Each app that plays or records sound gets its own session: a YouTube or Loom video, a Loom you
// record, a Zoom/Meet/Teams call. Per session (a folder in data/audio/):
//   out.caf    what that app played, and only that app (a Core Audio process tap)
//   mic.caf    your microphone, while that app was using it
//   meta.json  app, kind (call = mic + sound, recording = mic only, playback = sound only),
//              start/end times, devices, when each file starts
// A session ends HANGOVER_S after its app goes quiet. Sessions under MIN_S, and tracks that were
// silent throughout, are thrown away. Never recorded: macOS's own sounds, Siri/dictation
// listeners, and the private apps in EXCLUDED_APPS.
//
// Each track is cut into ~1 minute files (at a pause in the sound, so words aren't split). As each
// file is finished it's turned into text on this Mac (Transcriber.swift), saved next to it as
// <file>.lines.json (times from the session's start), and its audio deleted: recorder.py logs those
// lines while the session is still going. On a call, a mic file first has the app's own sound taken out
// (echo_cancel.py, see Transcripts), so it waits for that sound over its time. When a session ends, the rest is turned into text and
// everything is saved as transcript.json (each line: when, who = you / them / audio, text).
// If that fails the audio is kept and retried (up to 3 times, also at the next start).
// meta.json is written at the start, at the end (ended_ts) and once transcribed ("transcript":
// done / failed / unavailable); recorder.py then logs the session and each spoken line as events
// (audio.py). A session cut off by a crash is ended at its last write when the app starts again.
// While recording, audio is AAC in CAF files (~20 MB per hour per track; CAF survives a crash).

import AVFoundation
import AppKit
import AudioToolbox
import CoreAudio
import Darwin

private let HANGOVER_S = 15.0   // a session ends this long after its app stops playing and recording
private let MIN_S = 2.0         // shorter sessions (alert sounds, blips) are thrown away
private let SILENT = Float(0.001)  // a track whose loudest sample is below this (-60 dBFS) is thrown away
private let MIC_START_S = 8.0   // a mic that doesn't start within this is given up on (some devices hang)
private let MIC_RETRY_S = 5.0   // a mic that couldn't be switched to the app's device is retried after this...
private let MIC_RETRY_MAX_S = 120.0   // ...doubling each time, up to this
private let OUT_SETTLE_S = 6.0  // after the output device changes, wait this long before re-hooking the app's sound
private let STUCK_S = 10.0     // a tick that couldn't run for this long: macOS's audio service was stuck
/// Every Core Audio call, and all session state, lives on this queue, never the main thread: Core Audio
/// calls can hang for minutes (seen when AirPods connect: coreaudiod stuck), and the app must not.
private let audioQueue = DispatchQueue(label: "dayrecorder.audio.watch", qos: .userInitiated)
private let MIC_DEAD_WARN = 0.25      // a call whose mic gave no sound at all for this share of it (and 2+ min) is flagged
private let TICK_S = 0.25      // how often apps are checked: sound before the first check is lost
private let BITRATE = 48_000    // AAC, mono, per track
private let ROTATE_S = 60.0     // start a new file after a minute, at the next pause in the sound...
private let MIC_WAIT_MAX_S = 120.0   // on a call, a mic file waits at most this long for the app's sound over its time
private let ROTATE_MAX_S = 75.0 // ...or at this, if there's no pause. Each file is turned into text as
                                // soon as it's finished, so text appears ~1 min after it was said
private let PAUSE_LEVEL = Float(0.01)   // quieter than this (-40 dBFS), or than PAUSE_DIP of the recent level
                                        // (a gap between words over background music)...
private let PAUSE_S = 0.25              // ...for this long is a pause: a good place to cut
private let PAUSE_DIP_FROM = Float(0.25), PAUSE_DIP_TO = Float(0.65)   // -12 dB at ROTATE_S, easing to -4 dB by ROTATE_MAX_S

/// Processes whose audio is never recorded: macOS's own sounds, Siri and dictation listeners.
private let IGNORED_FAMILIES: Set<String> = [
    "com.apple.CoreSpeech", "com.apple.assistantd", "com.apple.SiriNCService",
    "com.apple.accessibility.heard", "com.apple.universalaccessd", "com.apple.controlcenter",
    "com.apple.loginwindow", "com.apple.PowerChime", "com.apple.systemsoundserverd",
    "com.apple.audio.Core-Audio-Driver-Service", "com.apple.notificationcenterui",
    "com.apple.UserNotificationCenter", "com.apple.coreaudiod",
]
/// The same, for processes that don't report a bundle id (matched by executable name).
private let IGNORED_EXES: Set<String> = [
    "systemsoundserverd", "coreaudiod", "corespeechd", "PowerChime", "loginwindow", "heard",
    "universalaccessd", "assistantd", "SiriNCService", "audiomxd", "avconferenced_helper",
]
/// Private apps, as in recorder.py's EXCLUDE_APPS: never recorded (by app name).
private let EXCLUDED_APPS: Set<String> = ["Messages", "WhatsApp", "Signal"]

// MARK: Core Audio helpers

private let systemObject = AudioObjectID(kAudioObjectSystemObject)

private func address(_ sel: AudioObjectPropertySelector,
                     _ scope: AudioObjectPropertyScope = kAudioObjectPropertyScopeGlobal) -> AudioObjectPropertyAddress {
    AudioObjectPropertyAddress(mSelector: sel, mScope: scope, mElement: kAudioObjectPropertyElementMain)
}

private func prop<T>(_ obj: AudioObjectID, _ sel: AudioObjectPropertySelector, _ fallback: T) -> T {
    var addr = address(sel)
    var size = UInt32(MemoryLayout<T>.size)
    var value = fallback
    let err = withUnsafeMutablePointer(to: &value) { AudioObjectGetPropertyData(obj, &addr, 0, nil, &size, $0) }
    return err == noErr ? value : fallback
}

private func stringProp(_ obj: AudioObjectID, _ sel: AudioObjectPropertySelector) -> String {
    var addr = address(sel)
    var size = UInt32(MemoryLayout<CFString?>.size)
    var value: CFString? = nil
    let err = withUnsafeMutablePointer(to: &value) { AudioObjectGetPropertyData(obj, &addr, 0, nil, &size, $0) }
    return err == noErr ? ((value as String?) ?? "") : ""
}

private func objectList(_ obj: AudioObjectID, _ sel: AudioObjectPropertySelector,
                        _ scope: AudioObjectPropertyScope = kAudioObjectPropertyScopeGlobal) -> [AudioObjectID] {
    var addr = address(sel, scope)
    var size: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(obj, &addr, 0, nil, &size) == noErr, size > 0 else { return [] }
    var ids = [AudioObjectID](repeating: 0, count: Int(size) / MemoryLayout<AudioObjectID>.size)
    guard AudioObjectGetPropertyData(obj, &addr, 0, nil, &size, &ids) == noErr else { return [] }
    return ids
}

private func deviceName(_ d: AudioObjectID) -> String { stringProp(d, kAudioObjectPropertyName) }
private func deviceUID(_ d: AudioObjectID) -> String { stringProp(d, kAudioDevicePropertyDeviceUID) }

/// "MacBook Pro Microphone (built-in, uid BuiltInMicrophoneDevice)": for logs about a device.
private func deviceDescription(_ d: AudioObjectID) -> String {
    let t: UInt32 = prop(d, kAudioDevicePropertyTransportType, UInt32(0))
    let kind: String
    switch t {
    case kAudioDeviceTransportTypeBuiltIn: kind = "built-in"
    case kAudioDeviceTransportTypeUSB: kind = "USB"
    case kAudioDeviceTransportTypeBluetooth, kAudioDeviceTransportTypeBluetoothLE: kind = "Bluetooth"
    case kAudioDeviceTransportTypeVirtual: kind = "virtual"
    case kAudioDeviceTransportTypeAggregate: kind = "aggregate"
    case kAudioDeviceTransportTypeAutoAggregate: kind = "auto-aggregate"
    default: kind = "transport \(t)"
    }
    return "\(deviceName(d)) (\(kind), uid \(deviceUID(d)), id \(d))"
}

/// The device an engine's input really records now (0 if unknown).
private func currentDevice(_ engine: AVAudioEngine) -> AudioDeviceID {
    guard let unit = engine.inputNode.audioUnit else { return 0 }
    var got = AudioDeviceID(0)
    var size = UInt32(MemoryLayout<AudioDeviceID>.size)
    return AudioUnitGetProperty(unit, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global, 0, &got, &size) == noErr ? got : 0
}

/// "Microsoft Teams on MacBook Pro Microphone; Vowen on Microsoft Teams Audio": every app using a mic now,
/// and the default input. For the mic log (a dead mic: is something else holding it?).
private func micUsers() -> String {
    let users = audioProcesses().filter(\.input).map { p -> String in
        let d = inputDevice(of: [p]).map(deviceName) ?? "?"
        return "\(p.owner.name) on \(d)"
    }
    return "default input \(deviceName(defaultInput)); using a mic: " + (users.isEmpty ? "none" : users.joined(separator: "; "))
}

/// Text another thread fills in, read under a lock (what we learned about a device before it hung).
private final class Shared<T>: @unchecked Sendable {
    private let lock = NSLock()
    private var v: T
    init(_ v: T) { self.v = v }
    var value: T { get { lock.lock(); defer { lock.unlock() }; return v } set { lock.lock(); v = newValue; lock.unlock() } }
}
private var defaultInput: AudioObjectID { prop(systemObject, kAudioHardwarePropertyDefaultInputDevice, AudioObjectID(0)) }
private var defaultOutput: AudioObjectID { prop(systemObject, kAudioHardwarePropertyDefaultOutputDevice, AudioObjectID(0)) }

private func inputChannels(_ d: AudioObjectID) -> Int {
    var addr = address(kAudioDevicePropertyStreamConfiguration, kAudioObjectPropertyScopeInput)
    var size: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(d, &addr, 0, nil, &size) == noErr, size > 0 else { return 0 }
    let raw = UnsafeMutableRawPointer.allocate(byteCount: Int(size), alignment: 16)
    defer { raw.deallocate() }
    guard AudioObjectGetPropertyData(d, &addr, 0, nil, &size, raw) == noErr else { return 0 }
    return UnsafeMutableAudioBufferListPointer(raw.assumingMemoryBound(to: AudioBufferList.self))
        .reduce(0) { $0 + Int($1.mNumberChannels) }
}

private func exeName(_ pid: pid_t) -> String {
    var buf = [CChar](repeating: 0, count: 4096)
    guard proc_pidpath(pid, &buf, UInt32(buf.count)) > 0 else { return "pid\(pid)" }
    return URL(fileURLWithPath: String(cString: buf)).lastPathComponent
}

private func hostSeconds(_ t: UInt64) -> Double {
    var tb = mach_timebase_info_data_t()
    mach_timebase_info(&tb)
    return Double(t) * Double(tb.numer) / Double(tb.denom) / 1e9
}

/// The app a process makes sound for.
private struct Owner {
    let pid: pid_t       // the app's main process (its windows belong to this one)
    let family: String   // bundle id (or executable name for command-line tools): one session per family
    let name: String     // e.g. "Google Chrome"
}

private typealias ResponsibleFn = @convention(c) (pid_t) -> pid_t
/// macOS knows which app each helper works for (Chrome's helpers -> Chrome, Safari's / Outlook's
/// WebKit.GPU -> that app). Long-standing but undocumented, so looked up at run time.
private let responsibleFor: ResponsibleFn? = {
    guard let sym = dlsym(dlopen(nil, RTLD_NOW), "responsibility_get_pid_responsible_for_pid") else { return nil }
    return unsafeBitCast(sym, to: ResponsibleFn.self)
}()
private var ownerCache: [pid_t: Owner] = [:]

private func exePath(_ pid: pid_t) -> String {
    var buf = [CChar](repeating: 0, count: 4096)
    return proc_pidpath(pid, &buf, UInt32(buf.count)) > 0 ? String(cString: buf) : ""
}

/// Itself if it's an app; else the app responsible for it, when it's a helper inside that app's
/// bundle or a WebKit process; else itself (command-line tools such as afplay).
private func owner(of pid: pid_t, bundle: String, exe: String) -> Owner {
    if let o = ownerCache[pid] { return o }
    var result = Owner(pid: pid, family: bundle.isEmpty ? exe : bundle, name: exe)
    if let me = NSRunningApplication(processIdentifier: pid), me.activationPolicy == .regular,
       let id = me.bundleIdentifier {
        result = Owner(pid: pid, family: id, name: me.localizedName ?? exe)
    } else if let resp = responsibleFor?(pid), resp > 0, resp != pid,
              let app = NSRunningApplication(processIdentifier: resp), let id = app.bundleIdentifier,
              let appPath = app.bundleURL?.path,
              exePath(pid).hasPrefix(appPath + "/") || bundle.hasPrefix("com.apple.WebKit.") {
        result = Owner(pid: resp, family: id, name: app.localizedName ?? id)
    } else if !bundle.isEmpty, let r = bundle.range(of: ".helper", options: .caseInsensitive) {
        result = Owner(pid: pid, family: String(bundle[..<r.lowerBound]), name: exe)   // older fallback
    }
    if ownerCache.count > 500 { ownerCache.removeAll() }
    ownerCache[pid] = result
    return result
}

private struct AudioProc {
    let obj: AudioObjectID
    let pid: pid_t
    let bundle: String
    let exe: String
    let input: Bool
    let output: Bool
    let owner: Owner

    var family: String { owner.family }
}

private func audioProcesses() -> [AudioProc] {
    objectList(systemObject, kAudioHardwarePropertyProcessObjectList).map { o in
        let pid: pid_t = prop(o, kAudioProcessPropertyPID, -1)
        let bundle = stringProp(o, kAudioProcessPropertyBundleID), exe = exeName(pid)
        return AudioProc(obj: o, pid: pid, bundle: bundle, exe: exe,
                         input: prop(o, kAudioProcessPropertyIsRunningInput, UInt32(0)) != 0,
                         output: prop(o, kAudioProcessPropertyIsRunningOutput, UInt32(0)) != 0,
                         owner: owner(of: pid, bundle: bundle, exe: exe))
    }
}

/// The mic the call app is actually using (it may not be the system default).
private func inputDevice(of procs: [AudioProc]) -> AudioObjectID? {
    for p in procs where p.input {
        if let d = objectList(p.obj, kAudioProcessPropertyDevices, kAudioObjectPropertyScopeInput)
            .first(where: { inputChannels($0) > 0 }) { return d }
    }
    return nil
}

private struct AudioError: Error, CustomStringConvertible {
    let description: String
    init(_ what: String, _ status: OSStatus = 0) { description = status == 0 ? what : "\(what) (OSStatus \(status))" }
}

/// In ObjCCatch.m.
@_silgen_name("delegateObjCCatch")
private func objCCatch(_ body: @convention(block) () -> Void, _ caught: @convention(block) (NSString) -> Void)

/// Runs one AVAudioEngine call, turning an Objective-C exception (which would end the app) into a Swift error.
/// Keep `body` to that single call: an exception skips the rest of it without cleaning up.
private func guarded<T>(_ what: String, _ body: () throws -> T) throws -> T {
    var result: Result<T, Error>?
    var why = "no result"
    objCCatch({ result = Result(catching: body) }, { why = $0 as String })
    guard let result else { throw AudioError("\(what): \(why)") }
    return try result.get()
}

// MARK: one track file

/// Writes one continuous piece of a track (one device) as mono AAC, off the audio thread.
private final class TrackFile {
    let url: URL
    let device: String
    let input: AVAudioFormat
    let created = Date()
    private(set) var firstHost: UInt64 = 0
    private(set) var peak: Float = 0      // loudest sample written: silent tracks are thrown away
    private var recent: [(t: Date, rms: Float, level: Float)] = []   // the last second: loudness, and the recent level
    private var level: Float = 0          // slow average of the loudness (~4 s)
    private var frames: Int64 = 0         // written so far
    private var file: AVAudioFile?
    private let converter: AVAudioConverter?
    private let queue = DispatchQueue(label: "dayrecorder.audio.write")

    var name: String { url.lastPathComponent }

    init(url: URL, device: String, input: AVAudioFormat) throws {
        self.url = url
        self.device = device
        self.input = input
        let settings: [String: Any] = [
            AVFormatIDKey: kAudioFormatMPEG4AAC, AVSampleRateKey: input.sampleRate,
            AVNumberOfChannelsKey: 1, AVEncoderBitRateKey: BITRATE,
        ]
        let f = try AVAudioFile(forWriting: url, settings: settings, commonFormat: .pcmFormatFloat32, interleaved: false)
        file = f
        if input == f.processingFormat {
            converter = nil
        } else {
            guard let c = AVAudioConverter(from: input, to: f.processingFormat) else { throw AudioError("no converter for \(input)") }
            c.downmix = true   // stereo -> mono: mix both channels, don't drop one
            converter = c
        }
    }

    /// Called on audio threads: copy now (the buffer is only valid during the callback), write later.
    func append(_ buf: AVAudioPCMBuffer, host: UInt64) {
        guard buf.frameLength > 0, let copy = AVAudioPCMBuffer(pcmFormat: buf.format, frameCapacity: buf.frameLength) else { return }
        copy.frameLength = buf.frameLength
        let src = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: buf.audioBufferList))
        let dst = UnsafeMutableAudioBufferListPointer(copy.mutableAudioBufferList)
        for i in 0..<min(src.count, dst.count) {
            guard let s = src[i].mData, let d = dst[i].mData else { continue }
            let n = min(src[i].mDataByteSize, dst[i].mDataByteSize)
            memcpy(d, s, Int(n))
            dst[i].mDataByteSize = n
        }
        queue.async { [self] in
            guard let file else { return }
            if firstHost == 0 { firstHost = host }
            let out: AVAudioPCMBuffer
            if let converter {
                guard let o = AVAudioPCMBuffer(pcmFormat: file.processingFormat, frameCapacity: copy.frameLength) else { return }
                do { try converter.convert(to: o, from: copy) } catch { return }
                out = o
            } else {
                out = copy
            }
            if let samples = out.floatChannelData?[0], out.frameLength > 0 {
                var loudest: Float = 0, sum: Float = 0
                for i in 0..<Int(out.frameLength) {
                    let v = abs(samples[i])
                    if v > loudest { loudest = v }
                    sum += v * v
                }
                peak = max(peak, loudest)
                let rms = (sum / Float(out.frameLength)).squareRoot()
                let secs = Float(out.frameLength) / Float(out.format.sampleRate)
                level += (rms - level) * min(1, secs / 4)
                let now = Date()
                recent.append((now, rms, level))
                if let k = recent.firstIndex(where: { now.timeIntervalSince($0.t) <= 1 }), k > 0 { recent.removeFirst(k) }
            }
            frames += Int64(out.frameLength)
            try? file.write(from: out)
        }
    }

    /// Write what's queued and close the file.
    func close() {
        queue.sync { file = nil }
    }

    /// A pause in the sound now: for the last PAUSE_S, quieter than PAUSE_LEVEL or than `dip` of the recent level.
    func inPause(dip: Float) -> Bool {
        queue.sync {
            let now = Date()
            let last = recent.filter { now.timeIntervalSince($0.t) <= PAUSE_S }
            guard last.count >= 2, let first = last.first, now.timeIntervalSince(first.t) >= PAUSE_S * 0.6 else { return false }
            return last.allSatisfy { $0.rms < PAUSE_LEVEL || $0.rms < dip * $0.level }
        }
    }

    /// Seconds of audio written (call after close()).
    var seconds: Double { queue.sync { input.sampleRate > 0 ? Double(frames) / input.sampleRate : 0 } }
}

// MARK: process tap -> private aggregate device -> IOProc

@available(macOS 14.2, *)
private final class ProcessTap {
    private var tapID = AudioObjectID(kAudioObjectUnknown)
    private var aggID = AudioObjectID(kAudioObjectUnknown)
    private var procID: AudioDeviceIOProcID?
    let format: AVAudioFormat

    convenience init(processes: [AudioObjectID], onBuffer: @escaping (AVAudioPCMBuffer, UInt64) -> Void) throws {
        try self.init(CATapDescription(stereoMixdownOfProcesses: processes), onBuffer: onBuffer)
    }

    /// The first tap after launch takes ~2s to start delivering audio (macOS's first permission
    /// check), which would cut the start of the first session. Do it once at launch instead.
    static func warmUp() {
        DispatchQueue.global(qos: .utility).async {
            guard let t = try? ProcessTap(CATapDescription(stereoGlobalTapButExcludeProcesses: []), onBuffer: { _, _ in }) else { return }
            Thread.sleep(forTimeInterval: 3)
            t.stop()   // nothing is kept: the buffers above are dropped
        }
    }

    init(_ desc: CATapDescription, onBuffer: @escaping (AVAudioPCMBuffer, UInt64) -> Void) throws {
        desc.uuid = UUID()
        desc.name = "Day Recorder audio"
        desc.isPrivate = true
        desc.muteBehavior = .unmuted
        var tap = AudioObjectID(kAudioObjectUnknown)
        var err = AudioHardwareCreateProcessTap(desc, &tap)
        guard err == noErr else { throw AudioError("create process tap", err) }
        tapID = tap

        var asbd: AudioStreamBasicDescription = prop(tap, kAudioTapPropertyFormat, AudioStreamBasicDescription())
        guard let fmt = AVAudioFormat(streamDescription: &asbd) else {
            AudioHardwareDestroyProcessTap(tap)
            tapID = AudioObjectID(kAudioObjectUnknown)
            throw AudioError("read tap format")
        }
        format = fmt

        let outUID = deviceUID(defaultOutput)   // only the clock: the tap gets the app's audio wherever it plays
        let agg: [String: Any] = [
            kAudioAggregateDeviceNameKey: "Day Recorder audio",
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
        guard err == noErr else { stop(); throw AudioError("create aggregate device", err) }
        aggID = aggregate

        var proc: AudioDeviceIOProcID?
        err = AudioDeviceCreateIOProcIDWithBlock(&proc, aggregate, DispatchQueue(label: "dayrecorder.audio.tap")) { _, inData, inTime, _, _ in
            guard let buf = AVAudioPCMBuffer(pcmFormat: fmt, bufferListNoCopy: inData, deallocator: nil) else { return }
            onBuffer(buf, inTime.pointee.mHostTime)
        }
        guard err == noErr, let proc else { stop(); throw AudioError("create IOProc", err) }
        procID = proc
        err = AudioDeviceStart(aggregate, proc)
        guard err == noErr else { stop(); throw AudioError("start tap device", err) }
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

// MARK: one session

/// One app's audio, from when it starts playing or recording until it has stopped for HANGOVER_S.
///   out.caf  what the app played (its own audio only, via a process tap)
///   mic.caf  the microphone, while the app is using it (the mic the app chose, not just the default)
/// A device change (headphones in/out) starts out-2.caf / mic-2.caf, each with the time its first
/// sample was recorded, so all of them can be lined up.
@available(macOS 14.2, *)
private final class Session {
    let family: String
    let appName: String
    let dir: URL
    let started = Date()
    let startHost = mach_absolute_time()
    private var micEngine: AVAudioEngine?
    private var micDevice = AudioObjectID(0)
    private var micFailedOn: AudioObjectID?
    private var micStarting: UUID?   // a mic start in progress (off the main thread)
    private var micRetryAt: Date?    // restart the mic then: it couldn't switch to the app's mic, or went dead
    private var micRetryGap = MIC_RETRY_S
    private var micSelectFailures = 0
    private var micDeadS = 0.0       // seconds of mic files with no sound at all (dropped as silent)
    private var micDeadRestarts = 0
    private var micLog: [String] = []   // what happened to the mic, with seconds from the start (meta.json "mic_log")
    private var tapRetryAt: Date?    // the app's sound couldn't be tapped: try again then
    private var tapFailures = 0
    private var clockSeen = ""       // the output device, and since when it has been that
    private var clockSeenAt = Date.distantPast
    private var stuckS = 0.0          // seconds macOS's audio service didn't answer during this session
    private var micUsed = false      // the app used a mic at some point (even if it gave no sound)
    private var tap: ProcessTap?
    private var tapped: [AudioObjectID] = []
    private var tapClock = ""
    private var mic: [TrackFile] = []
    private var out: [TrackFile] = []
    private var micNow: TrackFile?   // the file being written; swapped when rotating (audio threads read it)
    private var outNow: TrackFile?
    private let lock = NSLock()
    private var pids = Set<pid_t>()
    private var errors: [String] = []

    init(family: String, appName: String, root: URL) {
        self.family = family
        self.appName = appName
        let stamp = ISO8601DateFormatter.string(from: started, timeZone: .current,
                                                formatOptions: [.withFullDate, .withTime, .withTimeZone])
        let safe = appName.replacingOccurrences(of: "[^A-Za-z0-9._-]+", with: "-", options: .regularExpression)
        dir = root.appendingPathComponent("\(stamp)_\(safe)")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        writeMeta(ended: nil)
    }

    fileprivate func logMic(_ what: String) {
        let line = "\(Int(Date().timeIntervalSince(started)))s \(what)"
        if micLog.count < 200 { micLog.append(line) }
        NSLog("Day Recorder: audio mic (\(appName)) \(what)")
    }

    private func fileName(_ base: String, _ n: Int) -> String { n == 0 ? "\(base).caf" : "\(base)-\(n + 1).caf" }

    /// Record `device` while the app uses a mic (nil: it stopped using one). Restarts on a device
    /// change, when the engine stopped (device unplugged), when it couldn't be switched to `device`
    /// (it then records the default input: retried with a growing gap), and after a whole file with
    /// no sound at all (a dead mic: a live one always hears some room noise).
    /// Setting up the engine talks to the device, and some devices never answer (seen: AVAudioEngine stuck
    /// in GetHWFormat / GetSubDevices for good). So it's done off the main thread with a watchdog: a device
    /// that doesn't start within MIC_START_S is given up on, and everything else keeps running.
    /// A device that fails to start is retried with a growing gap: while the mic is changing (AirPods connecting),
    /// macOS changes the engine's format between our reading it and using it, and AVAudioEngine raises an
    /// exception for that (it ended the app, 2026-12-23), hence guarded().
    func recordMic(_ device: AudioObjectID?) {
        guard let device else { stopMic(); return }
        if device == micDevice, let engine = micEngine, engine.isRunning {
            // macOS moves a running engine to the new default input when it changes (AirPods connecting),
            // without saying so: it then records the AirPods while the app uses the built-in mic, and gets
            // nothing (2026-12-10). Check the device it really records, every tick, and move it back.
            let actual = currentDevice(engine)
            if actual != 0 && actual != device && micSelectFailures == 0 {
                logMic("moved to \(deviceName(actual)) by macOS; switching back to \(deviceName(device))")
            } else {
                guard let at = micRetryAt, Date() >= at else { return }
                logMic("restarting")
            }
        }
        if micStarting != nil { return }
        if device == micFailedOn {   // failed on this device: wait for its retry (none if it hung)
            guard let at = micRetryAt, Date() >= at else { return }
        }
        micRetryAt = nil
        stopMic()
        micDevice = device
        let attempt = UUID()
        micStarting = attempt
        let url = dir.appendingPathComponent(fileName("mic", mic.count))
        let described = Shared("device id \(device)")   // filled in off the main thread, before the step that can hang
        let actual = Shared("?"), users = Shared("?")   // the device it really records, and who else uses a mic
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            described.value = deviceDescription(device)
            let name = deviceName(device)
            let engine = AVAudioEngine()
            var result: Result<TrackFile, Error>
            var note: String?
            do {
                let input = try guarded("open the mic") { engine.inputNode }
                var dev = device
                if let unit = input.audioUnit {
                    let err = AudioUnitSetProperty(unit, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global, 0,
                                                   &dev, UInt32(MemoryLayout<AudioDeviceID>.size))
                    if err != noErr { note = "mic: select \(name) (OSStatus \(err))" }
                }
                let fmt = input.outputFormat(forBus: 0)
                guard fmt.sampleRate > 0 else { throw AudioError("\(name) gives no audio format") }
                let track = try TrackFile(url: url, device: name, input: fmt)
                let onBuffer: AVAudioNodeTapBlock = { [weak self] buf, when in
                    guard let self else { return }
                    self.lock.lock(); let t = self.micNow; self.lock.unlock()
                    t?.append(buf, host: when.hostTime)
                }
                try guarded("listen to the mic") { input.installTap(onBus: 0, bufferSize: 4096, format: fmt, block: onBuffer) }
                try guarded("start the mic") { try engine.start() }
                if let unit = input.audioUnit {
                    var got = AudioDeviceID(0)
                    var size = UInt32(MemoryLayout<AudioDeviceID>.size)
                    if AudioUnitGetProperty(unit, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global, 0, &got, &size) == noErr {
                        actual.value = deviceName(got)
                    }
                }
                users.value = micUsers()
                result = .success(track)
            } catch {
                result = .failure(error)
            }
            audioQueue.async {
                guard let self, self.micStarting == attempt else {   // gave up on it meanwhile: undo
                    if case .success(let t) = result { engine.stop(); t.close(); try? FileManager.default.removeItem(at: t.url) }
                    return
                }
                self.micStarting = nil
                if let note {
                    // Recording anyway (the default input), but not the mic the app uses: try again later.
                    self.micSelectFailures += 1
                    if self.micSelectFailures <= 3 { self.errors.append(note) }
                    self.micRetryAt = Date().addingTimeInterval(self.micRetryGap)
                    self.micRetryGap = min(self.micRetryGap * 2, MIC_RETRY_MAX_S)
                    NSLog("Day Recorder: audio \(note); retrying in \(Int(self.micRetryGap / 2))s")
                } else if case .success = result {
                    self.micRetryGap = MIC_RETRY_S
                    self.micSelectFailures = 0
                }
                switch result {
                case .success(let track):
                    self.logMic("started \(track.name): wanted \(described.value), recording \(actual.value)"
                                + (note.map { " [\($0)]" } ?? "") + "; \(users.value)")
                    self.mic.append(track)
                    self.lock.lock(); self.micNow = track; self.lock.unlock()
                    self.micEngine = engine
                    self.micFailedOn = nil
                    self.micUsed = true
                case .failure(let error):
                    self.micFailedOn = device
                    try? FileManager.default.removeItem(at: url)   // made before it failed: empty
                    if self.micRetryAt == nil {   // (set above when the mic couldn't be selected either)
                        self.micRetryAt = Date().addingTimeInterval(self.micRetryGap)
                        self.micRetryGap = min(self.micRetryGap * 2, MIC_RETRY_MAX_S)
                    }
                    if self.errors.count < 20 { self.errors.append("mic on \(name): \(error)") }
                    self.logMic("failed on \(described.value): \(error); trying again in "
                                + "\(Int(self.micRetryAt!.timeIntervalSinceNow.rounded()))s")
                }
            }
        }
        audioQueue.asyncAfter(deadline: .now() + MIC_START_S) { [weak self] in
            guard let self, self.micStarting == attempt else { return }
            self.micStarting = nil
            self.micFailedOn = device
            // (no Core Audio calls here: the device may be the thing that's stuck)
            self.errors.append("mic: \(described.value) didn't start within \(Int(MIC_START_S))s; not recorded")
            NSLog("Day Recorder: audio mic hung: \(described.value) didn't start within \(Int(MIC_START_S))s; giving up on it until the mic changes")
        }
    }

    private func stopMic() {
        if let engine = micEngine {
            engine.inputNode.removeTap(onBus: 0)
            engine.stop()
            micEngine = nil
        }
        lock.lock(); micNow = nil; lock.unlock()
        mic.last?.close()
    }

    /// Tap the app's processes. Retaps when its helpers change or the output device changes
    /// (the tap's aggregate device runs on the output device's clock).
    func recordOut(_ procs: [AudioProc]) {
        let objs = procs.map(\.obj).sorted()
        let clock = deviceUID(defaultOutput)
        // The output just changed (AirPods connecting): wait until it has stayed the same for OUT_SETTLE_S.
        // Rebuilding the tap's aggregate device on a Bluetooth device mid-connection hung macOS's audio
        // service for minutes (2026-12-10). The old tap keeps running meanwhile.
        if clock != clockSeen { clockSeen = clock; clockSeenAt = Date() }
        if let at = tapRetryAt {
            guard Date() >= at else { return }
            tapRetryAt = nil
            tapped = []   // try again
        }
        guard !objs.isEmpty, objs != tapped || clock != tapClock else { return }
        if tap != nil || tapFailures > 0, Date().timeIntervalSince(clockSeenAt) < OUT_SETTLE_S { return }
        stopTap()
        procs.forEach { pids.insert($0.pid) }
        tapped = objs
        tapClock = clock
        do {
            let t = try ProcessTap(processes: objs) { [weak self] buf, host in
                guard let self else { return }
                self.lock.lock(); let track = self.outNow; self.lock.unlock()
                track?.append(buf, host: host)   // nil for the first few ms, until the file exists
            }
            let file = try TrackFile(url: dir.appendingPathComponent(fileName("out", out.count)),
                                     device: deviceName(defaultOutput), input: t.format)
            out.append(file)
            lock.lock(); outNow = file; lock.unlock()
            tap = t
            tapFailures = 0
        } catch {
            // Back off: each try talks to macOS's audio service, which may be struggling.
            let wait = [5.0, 30, 120][min(tapFailures, 2)]
            tapFailures += 1
            if tapFailures <= 3 { errors.append("tap: \(error)") }
            logMic("app sound: \(error); trying again in \(Int(wait))s")
            tapRetryAt = Date().addingTimeInterval(wait)
        }
    }

    /// macOS's audio service didn't answer for `seconds` (nothing could be recorded meanwhile): note it,
    /// and start the mic and the app's sound again, as both may have been left dead.
    fileprivate func recoverFromStall(_ seconds: Double) {
        let note = "audio: macOS's audio service was stuck for \(Int(seconds))s; nothing was recorded then"
        if errors.filter({ $0.hasPrefix("audio: macOS") }).count < 5 { errors.append(note) }
        stuckS += seconds
        logMic("audio service stuck for \(Int(seconds))s; restarting mic and app sound")
        if micEngine != nil { micRetryAt = Date() }
        tapped = []
        tapRetryAt = nil
    }

    private func stopTap() {
        tap?.stop()
        tap = nil
        lock.lock(); outNow = nil; lock.unlock()
        out.last?.close()
    }

    /// After ROTATE_S, at the next pause (at most ROTATE_MAX_S), continue each track in a new file
    /// (same device and format), and turn the finished one into text.
    func rotateIfDue() {
        for isMic in [true, false] {
            lock.lock(); let current = isMic ? micNow : outNow; lock.unlock()
            guard let current else { continue }
            let age = Date().timeIntervalSince(current.created)
            guard age >= ROTATE_S else { continue }
            let eased = Float(min(1, (age - ROTATE_S) / (ROTATE_MAX_S - ROTATE_S)))
            guard age >= ROTATE_MAX_S || current.inPause(dip: PAUSE_DIP_FROM + (PAUSE_DIP_TO - PAUSE_DIP_FROM) * eased) else { continue }
            let n = isMic ? mic.count : out.count
            guard let next = try? TrackFile(url: dir.appendingPathComponent(fileName(isMic ? "mic" : "out", n)),
                                            device: current.device, input: current.input) else { continue }
            if isMic { mic.append(next) } else { out.append(next) }
            lock.lock()
            if isMic { micNow = next } else { outNow = next }
            lock.unlock()
            current.close()
            if isMic && current.peak < SILENT {
                // A whole file with no sound at all: the mic is dead (wrong device, taken over, muted
                // in hardware). Restart it; harmless if it's really silent.
                micDeadS += age
                micDeadRestarts += 1
                if micRetryAt == nil { micRetryAt = Date() }
                logMic("\(current.name) gave no sound for \(Int(age))s"
                       + (current.firstHost == 0 ? " (no audio at all came in)" : " (audio came in, all silent)")
                       + "; \(micUsers()); restarting it")
            }
            writeMeta(ended: nil)   // the files so far, for recorder.py
            if current.firstHost != 0 && current.peak >= SILENT {
                Transcripts.shared.addPiece(dir, file: current.name, track: isMic ? "mic" : "out",
                                            offset: hostSeconds(current.firstHost) - hostSeconds(startHost),
                                            seconds: current.seconds)
            }
        }
    }

    /// Stop, throw away silent tracks, and either keep the session (meta.json gets ended_ts, which
    /// tells recorder.py to log it) or delete it when it was too short or silent throughout.
    /// `ended`: when the app went quiet (not when we noticed, HANGOVER_S later).
    func stop(ended: Date = Date()) {
        micStarting = nil   // a mic still starting is undone when it finishes
        stopTap()
        stopMic()
        if let last = mic.last, last.peak < SILENT { micDeadS += ended.timeIntervalSince(last.created) }
        let length = ended.timeIntervalSince(started)
        if !mic.isEmpty && !out.isEmpty && micDeadS >= 120 && micDeadS >= MIC_DEAD_WARN * length {
            errors.append("mic: no sound at all for \(Int(micDeadS / 60)) of \(Int(length / 60)) min "
                          + "(restarted \(micDeadRestarts) times): your side of this call may be missing")
        }
        for t in mic + out where t.peak < SILENT { try? FileManager.default.removeItem(at: t.url) }
        mic.removeAll { $0.peak < SILENT }
        out.removeAll { $0.peak < SILENT }
        if (mic.isEmpty && out.isEmpty) || ended.timeIntervalSince(started) < MIN_S {
            try? FileManager.default.removeItem(at: dir)
            return
        }
        writeMeta(ended: ended)
        Transcripts.shared.add(dir)
    }

    /// call: the app used the mic and played sound; recording: mic only (e.g. recording a Loom);
    /// playback: sound only (a video, a Loom, music).
    /// (A mic that was used but gave no sound, so its files were thrown away, still makes it a call or recording.)
    private var kind: String {
        let usedMic = !mic.isEmpty || micUsed
        return usedMic && !out.isEmpty ? "call" : usedMic ? "recording" : "playback"
    }

    private func writeMeta(ended: Date?) {
        func list(_ tracks: [TrackFile]) -> [[String: Any]] {
            tracks.map { t in
                // starts_at_s: seconds after the session started that the file's first sample was recorded
                ["file": t.name, "device": t.device,
                 "starts_at_s": t.firstHost == 0 ? NSNull() : hostSeconds(t.firstHost) - hostSeconds(startHost)]
            }
        }
        var meta: [String: Any] = [
            "app": appName, "bundle": family, "pids": pids.sorted(),
            "started_ts": started.timeIntervalSince1970,
            "mic": list(mic), "out": list(out), "errors": errors, "mic_log": micLog,
        ]
        if stuckS > 0 { meta["stuck_s"] = Int(stuckS) }
        if let ended {
            meta["kind"] = kind
            meta["ended_ts"] = ended.timeIntervalSince1970
            meta["seconds"] = ended.timeIntervalSince(started)
        }
        if let data = try? JSONSerialization.data(withJSONObject: meta, options: [.prettyPrinted, .sortedKeys]) {
            try? data.write(to: dir.appendingPathComponent("meta.json"), options: .atomic)
        }
    }
}

// MARK: watcher (used by the app)

/// Watches every app's audio and records each one that plays or records sound, as its own
/// session. `allowed` is checked every tick (Pause / switched off).
@available(macOS 14.2, *)
final class AudioWatcher {
    private let root: URL
    private let allowed: () -> Bool
    private let only: Set<String>?   // tests: record only these apps (family or executable name)
    private var sessions: [String: Session] = [:]   // by app family
    private var quietSince: [String: Date] = [:]
    private var timer: DispatchSourceTimer?
    private var watchdog: DispatchSourceTimer?
    private let stateLock = NSLock()
    private var currentNow: [(app: String, started: Date)] = []   // `current`, for other threads
    private var tickStarted: Date?     // the tick running now (the watchdog reads it)
    private var lastTick = Date()      // when the last tick started: a long gap means the queue was stuck
    private var stuckLogged = 0.0      // the watchdog's last "stuck for" note, in seconds
    private let me = getpid()
    private let myExe = exeName(getpid())
    private var nowURL: URL { root.deletingLastPathComponent().appendingPathComponent("audio-now.json") }
    private var lastNowWrite = Date.distantPast
    private var lastDevices = ""   // default input / output: a change is noted in each session's mic log

    /// e.g. ["Google Chrome", "Loom"]: apps being recorded now, with when each started.
    var current: [(app: String, started: Date)] { stateLock.lock(); defer { stateLock.unlock() }; return currentNow }

    init(root: URL, only: Set<String>? = nil, allowed: @escaping () -> Bool) {
        self.root = root
        self.only = only
        self.allowed = allowed
    }

    func start() {
        if AVCaptureDevice.authorizationStatus(for: .audio) == .notDetermined {
            AVCaptureDevice.requestAccess(for: .audio) { _ in }
        }
        audioQueue.async { [self] in
            ProcessTap.warmUp()
            finishInterrupted()
            Transcripts.shared.addUnfinished(in: root)
            lastTick = Date()
        }
        let t = DispatchSource.makeTimerSource(queue: audioQueue)
        t.schedule(deadline: .now() + TICK_S, repeating: TICK_S)
        t.setEventHandler { [weak self] in self?.tickTimed() }
        t.resume()
        timer = t
        // Says so in the log while a tick is stuck in Core Audio (nothing else can, the queue is busy).
        let w = DispatchSource.makeTimerSource(queue: .global(qos: .utility))
        w.schedule(deadline: .now() + STUCK_S, repeating: STUCK_S)
        w.setEventHandler { [weak self] in
            guard let self else { return }
            self.stateLock.lock(); let since = self.tickStarted; self.stateLock.unlock()
            guard let since, Date().timeIntervalSince(since) >= STUCK_S else { self.stuckLogged = 0; return }
            let s = Date().timeIntervalSince(since)
            if s - self.stuckLogged >= 30 || self.stuckLogged == 0 {
                self.stuckLogged = s
                NSLog("Day Recorder: audio stuck for \(Int(s))s waiting on macOS's audio service")
            }
        }
        w.resume()
        watchdog = w
    }

    /// End every session (Quit, Pause). Waits at most a few seconds: the queue may be stuck in Core Audio.
    func stop() {
        let done = DispatchSemaphore(value: 0)
        audioQueue.async { [self] in
            endAll()
            done.signal()
        }
        if done.wait(timeout: .now() + 5) == .timedOut {
            NSLog("Day Recorder: audio stop timed out (macOS's audio service is stuck); sessions end when it answers")
        }
    }

    private func endAll() {   // on audioQueue
        sessions.values.forEach { $0.stop() }
        sessions.removeAll()
        quietSince.removeAll()
        writeNow([:])
        publish()
    }

    private func publish() {
        let list = sessions.values.map { ($0.appName, $0.started) }.sorted { $0.1 < $1.1 }
        stateLock.lock(); currentNow = list.map { (app: $0.0, started: $0.1) }; stateLock.unlock()
    }

    /// One tick, timed: a gap since the last one means the queue was stuck (in Core Audio), and every
    /// session is told, so it restarts its mic and app sound and notes the gap.
    private func tickTimed() {
        let now = Date()
        let gap = now.timeIntervalSince(lastTick)
        lastTick = now
        if gap >= STUCK_S {
            NSLog("Day Recorder: audio was stuck for \(Int(gap))s; recovering")
            sessions.values.forEach { $0.recoverFromStall(gap) }
        }
        stateLock.lock(); tickStarted = now; stateLock.unlock()
        tick()
        stateLock.lock(); tickStarted = nil; stateLock.unlock()
        publish()
    }

    /// Sessions cut off by a crash or a forced quit have no ended_ts: end them at their last write.
    private func finishInterrupted() {
        let fm = FileManager.default
        for dir in (try? fm.contentsOfDirectory(at: root, includingPropertiesForKeys: nil)) ?? [] {
            let metaURL = dir.appendingPathComponent("meta.json")
            guard let data = try? Data(contentsOf: metaURL),
                  var meta = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  meta["ended_ts"] == nil, let started = meta["started_ts"] as? Double else { continue }
            // audio files, and pieces already turned into text (their audio is gone)
            let files = ((try? fm.contentsOfDirectory(at: dir, includingPropertiesForKeys: [.contentModificationDateKey])) ?? [])
                .filter { $0.pathExtension == "caf" || $0.lastPathComponent.hasSuffix(".lines.json") }
            let last = files.compactMap { try? $0.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate }
                .max()?.timeIntervalSince1970 ?? started
            if files.isEmpty || last - started < MIN_S { try? fm.removeItem(at: dir); continue }
            // meta.json was last written at the start: list the files actually there. Their start
            // times weren't saved; the first of each track started with the session.
            func tracks(_ base: String) -> [[String: Any]] {
                Set(files.map { $0.lastPathComponent.replacingOccurrences(of: ".lines.json", with: ".caf") })
                    .filter { $0.hasPrefix(base) }.sorted()
                    .map { ["file": $0, "device": "", "starts_at_s": $0 == "\(base).caf" ? 0.0 : NSNull()] }
            }
            let mic = tracks("mic"), out = tracks("out")
            meta["mic"] = mic
            meta["out"] = out
            meta["ended_ts"] = last
            meta["seconds"] = last - started
            meta["kind"] = !mic.isEmpty && !out.isEmpty ? "call" : !mic.isEmpty ? "recording" : "playback"
            meta["errors"] = ((meta["errors"] as? [String]) ?? []) + ["interrupted: Day Recorder stopped during this session"]
            if let out = try? JSONSerialization.data(withJSONObject: meta, options: [.prettyPrinted, .sortedKeys]) {
                try? out.write(to: metaURL, options: .atomic)
            }
        }
    }

    /// Live state for recorder.py (audio_context.py): which apps are making sound now. Rewritten
    /// every 2s, so a stale file means the app has stopped.
    private func writeNow(_ byFamily: [String: [AudioProc]]) {
        let list: [[String: Any]] = sessions.map { family, s in
            let ps = byFamily[family] ?? []
            return ["id": s.dir.lastPathComponent, "app": s.appName, "bundle": family,
                    // the copy actually making sound (two copies of one app, e.g. two Chrome profiles)
                    "owner_pid": (ps.first { $0.output || $0.input } ?? ps.first)?.owner.pid ?? 0,
                    "owner_pids": Array(Set(ps.filter { $0.output || $0.input }.map(\.owner.pid))).sorted(),
                    "pids": Array(Set(ps.map(\.pid) + ps.map(\.owner.pid))).sorted(),
                    "mic": ps.contains(where: \.input), "sound": ps.contains(where: \.output),
                    "started_ts": s.started.timeIntervalSince1970]
        }
        let doc: [String: Any] = ["ts": Date().timeIntervalSince1970, "sessions": list]
        if let data = try? JSONSerialization.data(withJSONObject: doc, options: [.prettyPrinted, .sortedKeys]) {
            try? data.write(to: nowURL, options: .atomic)
        }
        lastNowWrite = Date()
    }

    private func tick() {
        guard allowed() else { endAll(); return }
        let procs = audioProcesses().filter {
            $0.pid != me && $0.exe != myExe && !IGNORED_FAMILIES.contains($0.family) && !IGNORED_EXES.contains($0.exe)
                && (only == nil || only!.contains($0.family) || only!.contains($0.exe))
        }
        let byFamily = Dictionary(grouping: procs, by: \.family)
        let now = Date()
        let before = Set(sessions.keys)
        defer {
            if Set(sessions.keys) != before || now.timeIntervalSince(lastNowWrite) >= 2 { writeNow(byFamily) }
        }

        // Start a session for each app that begins playing or recording.
        for (family, ps) in byFamily where sessions[family] == nil && ps.contains(where: { $0.input || $0.output }) {
            let name = ps.first { $0.input || $0.output }!.owner.name
            if EXCLUDED_APPS.contains(name) || IGNORED_FAMILIES.contains(family) { continue }
            NSLog("Day Recorder: audio from \(name)")
            sessions[family] = Session(family: family, appName: name, root: root)
        }

        let devices = "default input \(deviceName(defaultInput)), output \(deviceName(defaultOutput))"
        if devices != lastDevices {
            if !lastDevices.isEmpty { sessions.values.forEach { $0.logMic("now \(devices)") } }
            lastDevices = devices
        }
        for (family, s) in sessions {
            let ps = byFamily[family] ?? []
            let active = ps.contains { $0.input || $0.output }
            if active && quietSince[family] != nil { NSLog("Day Recorder: audio from \(s.appName) again") }
            if !active && quietSince[family] == nil { NSLog("Day Recorder: audio from \(s.appName) went quiet") }
            quietSince[family] = active ? nil : (quietSince[family] ?? now)
            if let q = quietSince[family], now.timeIntervalSince(q) >= HANGOVER_S {
                NSLog("Day Recorder: audio from \(s.appName) ended")
                s.stop(ended: q)
                sessions[family] = nil
                quietSince[family] = nil
                continue
            }
            s.recordMic(ps.contains(where: \.input) ? (inputDevice(of: ps) ?? defaultInput) : nil)
            s.recordOut(ps)
            s.rotateIfDue()
        }
    }
}

// MARK: speech to text, then delete the audio

/// Turns finished sessions into transcript.json, one at a time in the background, then deletes their
/// audio. Audio is only deleted once its text is saved.
///
/// On a call, your mic also hears the other side from the speakers. Before a mic file is turned into text,
/// echo_cancel.py takes the app's own sound (the out files over the same time) out of it with WebRTC's echo
/// canceller, on this Mac. It only does so when it finds that sound in the mic (not with headphones); otherwise,
/// or if anything fails, the mic is transcribed as it is, as before. So while a session has app sound, each mic
/// file waits until the app's sound over its time is finished too (up to ~1 min longer), and the app's audio is
/// kept until the session ends. What it did is noted per file (<file>.echo.json, then meta.json "echo_cancel").
final class Transcripts {
    static let shared = Transcripts()
    static let maxAttempts = 3
    private var chain: Task<Void, Never>?
    private let lock = NSLock()
    /// Mic files of a session still recording, waiting for the app's sound over their time: by folder.
    private var waiting: [String: [(file: String, offset: Double, seconds: Double)]] = [:]
    private var outUntil: [String: Double] = [:]   // up to when (seconds from its start) a session's app sound is finished

    /// Queue a finished session (meta.json has ended_ts).
    func add(_ dir: URL) {
        lock.lock(); defer { lock.unlock() }
        waiting[dir.path] = nil   // its waiting mic files are done with the rest, below
        outUntil[dir.path] = nil
        let previous = chain
        chain = Task.detached(priority: .utility) {
            await previous?.value
            await Transcripts.run(dir)
        }
    }

    /// Queue one finished ~1 min file of a session still recording: its text goes to
    /// <file>.lines.json (times from the session's start), then its audio is deleted. If that fails
    /// the audio stays, and is turned into text with the rest when the session ends.
    func addPiece(_ dir: URL, file: String, track: String, offset: Double, seconds: Double) {
        lock.lock(); defer { lock.unlock() }
        let key = dir.path
        var ready: [(file: String, offset: Double, seconds: Double)] = []
        if track == "mic" && Transcripts.hasAppSound(dir) {
            // a call: wait for the app's sound over this file's time, to take it out first
            waiting[key, default: []].append((file, offset, seconds))
        } else if track == "mic" {
            ready = [(file, offset, seconds)]
        } else {
            outUntil[key] = max(outUntil[key] ?? 0, offset + seconds)
        }
        if let w = waiting[key] {
            // ready: the app's sound over its time is finished, or it has waited 2 min (the app went quiet:
            // its silent files aren't kept, so nothing more is coming for a while)
            let until = outUntil[key] ?? -1, now = track == "mic" ? offset + seconds : until
            let isReady = { (m: (file: String, offset: Double, seconds: Double)) in
                m.offset + m.seconds <= until + 1 || m.offset + m.seconds + MIC_WAIT_MAX_S <= now }
            ready += w.filter(isReady)
            waiting[key] = w.filter { !isReady($0) }
        }
        let previous = chain
        chain = Task.detached(priority: .utility) {
            await previous?.value
            guard #available(macOS 26.0, *) else { return }
            if track == "out" {
                // its audio is kept while the session may be a call: the mic files are cleaned with it
                await Transcripts.piece(dir, file: file, track: track, offset: offset, seconds: seconds,
                                        keepAudio: Transcripts.hasMic(dir))
            }
            for m in ready {
                await Transcripts.piece(dir, file: m.file, track: "mic", offset: m.offset, seconds: m.seconds, keepAudio: false)
            }
        }
    }

    /// One finished file to text (<file>.lines.json), its audio then deleted unless `keepAudio`. A mic file
    /// is first cleaned of the app's sound when there is some. Fails quietly: the end of the session retries.
    @available(macOS 26.0, *)
    private static func piece(_ dir: URL, file: String, track: String, offset: Double, seconds: Double, keepAudio: Bool) async {
        let url = dir.appendingPathComponent(file)
        guard FileManager.default.fileExists(atPath: url.path) else { return }
        let clean = track == "mic" && hasAppSound(dir) ? cleanMic(dir, file) : nil
        var spoken: [SpokenLine]?
        for attempt in 1...2 where spoken == nil {   // a one-off stall: try once more; else with the rest at the end
            do { spoken = try await Transcriber.transcribe(clean ?? url) } catch {
                NSLog("Day Recorder: text of \(dir.lastPathComponent)/\(file) failed (\(attempt)): \(error)")
            }
        }
        if let clean, !keepCallAudio(dir) { try? FileManager.default.removeItem(at: clean) }
        guard let spoken else { return }
        var piece: [String: Any] = [
            "file": file, "track": track, "start": offset, "until": offset + seconds,
            "lines": spoken.map { ["start": offset + $0.start, "end": offset + $0.end, "text": $0.text] },
        ]
        if clean != nil { piece["echo_cancelled"] = true }
        guard let data = try? JSONSerialization.data(withJSONObject: piece, options: [.prettyPrinted, .sortedKeys]),
              (try? data.write(to: Transcripts.pieceURL(dir, file), options: .atomic)) != nil else { return }
        if !keepAudio && !(track == "mic" && keepCallAudio(dir)) { try? FileManager.default.removeItem(at: url) }
    }

    /// Debugging the echo canceller: while data/keep-call-audio exists, a call's audio (mic, the app's sound and the
    /// cleaned mic) is kept after it's turned into text, not deleted. Remove the file to go back to deleting it.
    static func keepCallAudio(_ dir: URL) -> Bool {
        FileManager.default.fileExists(atPath: dir.deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("keep-call-audio").path)
    }

    /// The session has the app's sound to clean a mic file with.
    static func hasAppSound(_ dir: URL) -> Bool {
        ((try? FileManager.default.contentsOfDirectory(atPath: dir.path)) ?? [])
            .contains { $0.hasPrefix("out") && $0.hasSuffix(".caf") }
    }

    static func hasMic(_ dir: URL) -> Bool {
        ((try? FileManager.default.contentsOfDirectory(atPath: dir.path)) ?? []).contains { $0.hasPrefix("mic") }
    }

    /// The mic file with the app's sound taken out (echo_cancel.py, in the app's Python), or nil to use it as it
    /// is: no echo found (headphones), or the script, Python or its packages are missing, or it failed or hung.
    /// What happened goes in <file>.echo.json.
    static func cleanMic(_ dir: URL, _ file: String) -> URL? {
        let base = dir.deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()   // ~/.delegate
        let python = base.appendingPathComponent(".venv/bin/python"), script = base.appendingPathComponent("app/echo_cancel.py")
        let out = dir.appendingPathComponent(file.replacingOccurrences(of: ".caf", with: ".clean.wav"))
        let note = dir.appendingPathComponent(file.replacingOccurrences(of: ".caf", with: ".echo.json"))
        func done(_ r: [String: Any]) -> URL? {
            if let data = try? JSONSerialization.data(withJSONObject: r, options: [.sortedKeys]) { try? data.write(to: note, options: .atomic) }
            return (r["cleaned"] as? Bool == true && FileManager.default.fileExists(atPath: out.path)) ? out : nil
        }
        guard FileManager.default.isExecutableFile(atPath: python.path), FileManager.default.fileExists(atPath: script.path) else {
            return done(["cleaned": false, "why": "echo_cancel.py or its Python is missing"])
        }
        let p = Process()
        p.executableURL = python
        p.arguments = [script.path, dir.path, file, out.path]
        let pipe = Pipe()
        p.standardOutput = pipe
        p.standardError = FileHandle.nullDevice
        do { try p.run() } catch { return done(["cleaned": false, "why": "couldn't start: \(error)"]) }
        let deadline = Date().addingTimeInterval(120)   // a minute of audio takes ~1 s: anything this long is stuck
        while p.isRunning && Date() < deadline { Thread.sleep(forTimeInterval: 0.1) }
        if p.isRunning { p.terminate(); return done(["cleaned": false, "why": "took over 120 s"]) }
        let text = String(data: pipe.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""
        guard let r = (try? JSONSerialization.jsonObject(with: Data(text.utf8))) as? [String: Any] else {
            return done(["cleaned": false, "why": "no answer (exit \(p.terminationStatus))"])
        }
        return done(r)
    }

    static func pieceURL(_ dir: URL, _ file: String) -> URL {
        dir.appendingPathComponent(file.replacingOccurrences(of: ".caf", with: ".lines.json"))
    }

    /// Queue finished sessions still waiting for text (the app quit, crashed, or it failed before).
    func addUnfinished(in root: URL) {
        for dir in (try? FileManager.default.contentsOfDirectory(at: root, includingPropertiesForKeys: nil)) ?? [] {
            guard let meta = Transcripts.readMeta(dir), meta["ended_ts"] != nil, meta["transcript"] == nil else { continue }
            add(dir)
        }
    }

    private static func run(_ dir: URL) async {
        guard var meta = readMeta(dir), meta["transcript"] == nil else { return }
        guard #available(macOS 26.0, *) else {
            meta["transcript"] = "unavailable"   // needs macOS 26: keep the audio
            writeMeta(dir, meta)
            return
        }
        let kind = meta["kind"] as? String ?? ""
        var lines: [[String: Any]] = []
        var micLines: [(Double, Double, String)] = []
        var appLines: [(Double, Double, String)] = []
        var unreadable: [String] = []
        var errorsSeen: [String] = []
        // Pieces already turned into text while recording (their audio is deleted).
        var done = Set<String>()
        let fm = FileManager.default
        for f in (try? fm.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)) ?? []
        where f.lastPathComponent.hasSuffix(".lines.json") {
            guard let data = try? Data(contentsOf: f),
                  let piece = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else { continue }
            done.insert(piece["file"] as? String ?? "")
            for l in piece["lines"] as? [[String: Any]] ?? [] {
                guard let a = l["start"] as? Double, let b = l["end"] as? Double, let t = l["text"] as? String else { continue }
                if piece["track"] as? String == "mic" { micLines.append((a, b, t)) } else { appLines.append((a, b, t)) }
            }
        }
        do {
            for (key, who) in [("mic", "you"), ("out", kind == "call" ? "them" : "audio")] {
                for track in meta[key] as? [[String: Any]] ?? [] {
                    guard let name = track["file"] as? String, !done.contains(name) else { continue }
                    let offset = track["starts_at_s"] as? Double ?? 0
                    let spoken: [SpokenLine]
                    let clean = key == "mic" && hasAppSound(dir) ? cleanMic(dir, name) : nil
                    defer { if let clean, !keepCallAudio(dir) { try? fm.removeItem(at: clean) } }
                    do {
                        spoken = try await Transcriber.transcribe(clean ?? dir.appendingPathComponent(name))
                    } catch TranscribeError.unreadable(let why) {
                        unreadable.append(name)   // e.g. cut off by a crash: nothing to read, try the rest
                        errorsSeen.append("\(name): \(why)")
                        continue
                    }
                    for l in spoken {
                        let line = (offset + l.start, offset + l.end, l.text)
                        if who == "you" { micLines.append(line) } else { appLines.append(line) }
                    }
                }
            }
        } catch {
            let attempts = (meta["transcribe_attempts"] as? Int ?? 0) + 1
            meta["transcribe_attempts"] = attempts
            meta["transcribe_error"] = "\(error)"
            if attempts >= maxAttempts { meta["transcript"] = "failed" }   // give up: keep the audio
            writeMeta(dir, meta)
            NSLog("Day Recorder: transcribing \(dir.lastPathComponent) failed (\(attempts)): \(error)")
            return
        }
        // All lines, including mic lines that are only the speakers' sound picked up again: audio.py
        // drops those, comparing with every app that was playing at the time.
        let appWho = kind == "call" ? "them" : "audio"
        for (a, b, t) in micLines { lines.append(["start": a, "end": b, "who": "you", "text": t]) }
        for (a, b, t) in appLines { lines.append(["start": a, "end": b, "who": appWho, "text": t]) }
        lines.sort { ($0["start"] as! Double) < ($1["start"] as! Double) }
        let transcript: [String: Any] = ["lines": lines]
        guard let data = try? JSONSerialization.data(withJSONObject: transcript, options: [.prettyPrinted, .sortedKeys]),
              (try? data.write(to: dir.appendingPathComponent("transcript.json"), options: .atomic)) != nil else { return }
        // What the echo canceller did to each mic file, for meta.json (its notes go with the audio).
        var echo: [[String: Any]] = []
        for f in ((try? fm.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)) ?? [])
            .sorted(by: { $0.lastPathComponent < $1.lastPathComponent })
        where f.lastPathComponent.hasSuffix(".echo.json") {
            if let data = try? Data(contentsOf: f), var r = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] {
                r["file"] = f.lastPathComponent.replacingOccurrences(of: ".echo.json", with: ".caf")
                echo.append(r)
            }
        }
        // The text is saved: now the audio can go. Unreadable files are kept (and listed): there was
        // no text to save from them. A call's audio is kept while data/keep-call-audio exists (debugging).
        let keep = kind == "call" && keepCallAudio(dir)
        for f in (try? FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)) ?? []
        where (!keep || f.lastPathComponent.hasSuffix(".lines.json") || f.lastPathComponent.hasSuffix(".echo.json"))
            && ((f.pathExtension == "caf" && !unreadable.contains(f.lastPathComponent)) || f.lastPathComponent.hasSuffix(".lines.json")
                || f.lastPathComponent.hasSuffix(".echo.json") || f.lastPathComponent.hasSuffix(".clean.wav")) {
            try? FileManager.default.removeItem(at: f)
        }
        if !echo.isEmpty { meta["echo_cancel"] = echo }
        if !unreadable.isEmpty {
            meta["unreadable"] = unreadable
            meta["errors"] = ((meta["errors"] as? [String]) ?? []) + errorsSeen
        }
        // A call where they spoke at length and you hardly at all: most likely your mic wasn't heard.
        if kind == "call" && appLines.count >= 40 && micLines.count * 20 < appLines.count {
            meta["one_sided"] = true
            meta["errors"] = ((meta["errors"] as? [String]) ?? []) + [
                "transcript: \(micLines.count) of your lines against \(appLines.count) of theirs: your side may be missing"]
        }
        meta["transcript"] = "done"
        meta["audio_deleted"] = !keep
        meta["spoken_lines"] = lines.count
        writeMeta(dir, meta)
    }

    static func readMeta(_ dir: URL) -> [String: Any]? {
        guard let data = try? Data(contentsOf: dir.appendingPathComponent("meta.json")) else { return nil }
        return (try? JSONSerialization.jsonObject(with: data)) as? [String: Any]
    }

    static func writeMeta(_ dir: URL, _ meta: [String: Any]) {
        if let data = try? JSONSerialization.data(withJSONObject: meta, options: [.prettyPrinted, .sortedKeys]) {
            try? data.write(to: dir.appendingPathComponent("meta.json"), options: .atomic)
        }
    }
}
