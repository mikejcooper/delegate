// Delegate: the v1 menu-bar app (holds the permissions, runs the Python recorder,
// records audio) with a step-by-step setup window (SetupWindow.swift) instead of alerts.
//
// Runs beside v1: its own app ID (com.local.delegate), data (~/.delegate) and
// login item. Built by v2/install.sh with ../macos/AudioRecorder.swift and Transcriber.swift.

import AVFoundation
import ApplicationServices
import Cocoa
import IOKit.hid

let appName = "Delegate"
let agentLabel = "com.local.delegate"
let base = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".delegate")
let dataDir = base.appendingPathComponent("data")
let logDir = base.appendingPathComponent("logs")
let agentPlist = FileManager.default.homeDirectoryForCurrentUser
    .appendingPathComponent("Library/LaunchAgents/\(agentLabel).plist")

func log(_ s: String) { NSLog("\(appName): \(s)") }

// MARK: - permission checks

enum Perms {
    static func accessibility() -> Bool { AXIsProcessTrusted() }
    static func inputHere() -> Bool { IOHIDCheckAccess(kIOHIDRequestTypeListenEvent) == kIOHIDAccessTypeGranted }
    /// macOS caches this answer for the life of the process, and on macOS 26 turning on Accessibility
    /// also covers Input Monitoring (its list stays empty). So when it says no here, ask a fresh copy
    /// of this app (`--check-input`), at most every 2 seconds.
    static var lastInputCheck = Date.distantPast
    static var inputFresh = false
    static func input() -> Bool {
        if inputHere() || inputFresh { return true }
        if Date().timeIntervalSince(lastInputCheck) > 2 {
            lastInputCheck = Date()
            inputFresh = run(Bundle.main.executablePath ?? "", ["--check-input"]).hasPrefix("yes")
        }
        return inputFresh
    }
    /// On a Mac that has never seen this app, even *checking* Screen Recording makes macOS show its
    /// "would like to record this computer's screen" pop-up, out of the blue on an earlier step. So it
    /// isn't checked until setup reaches Screen Recording (or has been finished before).
    static var screenMayCheck: Bool { hasFlag("asked-\(Step.screen.rawValue)") || hasFlag("setup-done") }
    static func screen() -> Bool { screenMayCheck && CGPreflightScreenCaptureAccess() }
    /// CGPreflight keeps its first answer for the life of the process, so a permission taken back later
    /// (by the person, or a declined periodic re-check) isn't seen. A fresh copy of this app is asked instead.
    static func screenNow() -> Bool { screenMayCheck && run(Bundle.main.executablePath ?? "", ["--check-screen"]).hasPrefix("yes") }
    static func mic() -> Bool { AVCaptureDevice.authorizationStatus(for: .audio) == .authorized }
    static func micAsked() -> Bool { AVCaptureDevice.authorizationStatus(for: .audio) != .notDetermined }
    static var required: Bool { accessibility() && input() && screen() }

    /// Screen Recording is only reported by CGPreflight after the app restarts. Other apps' window
    /// titles become readable as soon as the switch is on, so this sees it live: used only to decide
    /// when to restart, never as the final answer.
    static func screenLooksOn() -> Bool {
        if screen() { return true }
        guard let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
                as? [[String: Any]] else { return false }
        let me = getpid()
        for w in list {
            guard let pid = w[kCGWindowOwnerPID as String] as? Int32, pid != me,
                  (w[kCGWindowLayer as String] as? Int) == 0 else { continue }
            if let name = w[kCGWindowName as String] as? String, !name.isEmpty { return true }
        }
        return false
    }

    /// The login item: its plist is there, launchd has it loaded, and it isn't switched off.
    static func loginItem() -> Bool {
        guard FileManager.default.fileExists(atPath: agentPlist.path) else { return false }
        let disabled = run("/bin/launchctl", ["print-disabled", "gui/\(getuid())"])
        if disabled.contains("\"\(agentLabel)\" => disabled") || disabled.contains("\"\(agentLabel)\" => true") { return false }
        return !run("/bin/launchctl", ["print", "gui/\(getuid())/\(agentLabel)"]).isEmpty
    }

    static func turnOnLoginItem() {
        _ = run("/bin/launchctl", ["enable", "gui/\(getuid())/\(agentLabel)"])
        if run("/bin/launchctl", ["print", "gui/\(getuid())/\(agentLabel)"]).isEmpty {
            _ = run("/bin/launchctl", ["bootstrap", "gui/\(getuid())", agentPlist.path])
        }
    }

    // MARK: browsers (Automation: the recorder asks each one for its current tab's address)

    /// The browsers recorder.py reads the tab address from (BROWSER_URL_SCRIPTS).
    static let browsers: [(name: String, id: String)] = [
        ("Google Chrome", "com.google.Chrome"), ("Safari", "com.apple.Safari"), ("Arc", "company.thebrowser.Browser"),
        ("Brave Browser", "com.brave.Browser"), ("Microsoft Edge", "com.microsoft.edgemac"),
    ]
    static func installedBrowsers() -> [(name: String, id: String)] {
        browsers.filter { NSWorkspace.shared.urlForApplication(withBundleIdentifier: $0.id) != nil }
    }

    enum Automation: String { case allowed, denied, notAsked = "not asked", notRunning = "not running", unknown }

    /// Never shows a prompt. macOS can only answer while the browser is running.
    static func automation(_ bundleID: String, ask: Bool = false) -> Automation {
        let target = NSAppleEventDescriptor(bundleIdentifier: bundleID)
        guard let desc = target.aeDesc else { return .unknown }
        let status = AEDeterminePermissionToAutomateTarget(desc, typeWildCard, typeWildCard, ask)
        switch status {
        case noErr: return .allowed
        case OSStatus(errAEEventNotPermitted): return .denied
        case OSStatus(errAEEventWouldRequireUserConsent): return .notAsked
        case OSStatus(procNotFound): return .notRunning
        default: return .unknown
        }
    }

    /// Asking macOS can take seconds per browser, so it's never done on the main thread: refreshBrowsers()
    /// runs in the background and this reads what it found (kept on disk, since macOS can't say while
    /// a browser isn't running).
    static let browserQueue = DispatchQueue(label: "browsers")
    static func browserStatus(_ b: (name: String, id: String)) -> Automation {
        let file = base.appendingPathComponent("browser-\(b.id)")
        if let saved = try? String(contentsOf: file, encoding: .utf8), let a = Automation(rawValue: saved) { return a }
        return .notAsked
    }
    static func refreshBrowsers() {   // call off the main thread
        for b in installedBrowsers() {
            let now = automation(b.id)
            if now == .allowed || now == .denied || now == .notAsked {
                try? now.rawValue.write(to: base.appendingPathComponent("browser-\(b.id)"), atomically: true, encoding: .utf8)
            }
        }
    }

    // MARK: everything, for permissions.json and the menu

    static func snapshot() -> [String: String] {
        var s: [String: String] = [
            "accessibility": accessibility() ? "allowed" : "off",
            "input_monitoring": input() ? "allowed" : "off",
            "screen_recording": screenNow() ? "allowed" : "off",
            "microphone": mic() ? "allowed" : micAsked() ? "denied" : "not asked",
            "audio_switch": FileManager.default.fileExists(atPath: dataDir.appendingPathComponent("audio-off").path) ? "off" : "on",
            "opens_at_login": loginItem() ? "on" : "off",
        ]
        for b in installedBrowsers() { s["browser: \(b.name)"] = browserStatus(b).rawValue }
        return s
    }

    @discardableResult
    static func run(_ exe: String, _ args: [String]) -> String {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: exe)
        p.arguments = args
        let pipe = Pipe()
        p.standardOutput = pipe
        p.standardError = FileHandle.nullDevice
        do { try p.run() } catch { return "" }
        let out = pipe.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()
        return p.terminationStatus == 0 ? (String(data: out, encoding: .utf8) ?? "") : ""
    }
}

// MARK: - app

final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    var statusItem: NSStatusItem!
    var recorder: Process?
    var quitting = false
    var recentRestarts: [Date] = []
    var setup: SetupController?

    var pausedFile: URL { dataDir.appendingPathComponent("paused") }
    var paused: Bool { FileManager.default.fileExists(atPath: pausedFile.path) }
    /// When a timed pause ends; nil while not paused or paused until resumed by hand.
    var pausedUntil: Date? {
        guard let t = try? String(contentsOf: pausedFile, encoding: .utf8), let secs = Double(t.trimmingCharacters(in: .whitespacesAndNewlines)) else { return nil }
        return Date(timeIntervalSince1970: secs)
    }
    var describeOn: Bool { FileManager.default.fileExists(atPath: dataDir.appendingPathComponent("describe-on").path) }
    var audioOn: Bool { !FileManager.default.fileExists(atPath: dataDir.appendingPathComponent("audio-off").path) }
    var setupDone: Bool { FileManager.default.fileExists(atPath: base.appendingPathComponent("setup-done").path) }
    var audioWatcher: AnyObject?
    var audioStepReached = false
    var lastPerms: [String: String] = [:]
    var termSource: DispatchSourceSignal?

    var previewController: SetupController?

    func applicationDidFinishLaunching(_ notification: Notification) {
        // For checking the setup screens on a Mac that's already set up: shows one step, records nothing.
        if let i = CommandLine.arguments.firstIndex(of: "--preview-setup"), i + 1 < CommandLine.arguments.count,
           let raw = Int(CommandLine.arguments[i + 1]), let s = Step(rawValue: raw) {
            let c = SetupController(onFinish: { exit(0) }, relaunch: {}, startAudio: {}, recorderRunning: { false })
            c.preview = true
            c.previewFirst = CommandLine.arguments.contains("--first")
            c.show()
            c.go(s, skippingDone: false)
            c.stepShownAt = Date().addingTimeInterval(-60)
            c.updateSkip()
            previewController = c
            return
        }
        // One copy only (e.g. launchd started one while another was opened from Finder).
        let others = NSRunningApplication.runningApplications(withBundleIdentifier: agentLabel)
            .filter { $0.processIdentifier != getpid() }
            // a --preview-setup copy (for checking screens) isn't the app
            .filter { !Perms.run("/bin/ps", ["-o", "args=", "-p", String($0.processIdentifier)]).contains("--preview-setup") }
        if let other = others.first {
            other.activate(options: [])
            exit(0)
        }
        try? FileManager.default.createDirectory(at: dataDir, withIntermediateDirectories: true)
        try? FileManager.default.removeItem(at: dataDir.appendingPathComponent("describe-on"))   // Delegate never sends screens anywhere
        try? FileManager.default.createDirectory(at: logDir, withIntermediateDirectories: true)
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        let menu = NSMenu()
        menu.delegate = self
        statusItem.menu = menu

        signal(SIGTERM, SIG_IGN)
        let term = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        term.setEventHandler { [weak self] in
            self?.stopEverything()
            exit(0)
        }
        term.resume()
        termSource = term

        log("started; accessibility=\(Perms.accessibility()) input=\(Perms.input()) screen=\(Perms.screen()) mic=\(Perms.mic())")
        refresh()
        Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in self?.refresh() }
        watchPermissions()
        Timer.scheduledTimer(withTimeInterval: 30, repeats: true) { [weak self] _ in self?.watchPermissions() }
        // A restart asked for by setup (to apply a permission) comes back to setup, even when setup was
        // already finished, so the person sees the ✓ instead of the window just vanishing.
        let reopen = base.appendingPathComponent("reopen-setup").path
        let cameBack = FileManager.default.fileExists(atPath: reopen)
        try? FileManager.default.removeItem(atPath: reopen)
        if cameBack || !setupDone || !Perms.required {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { [weak self] in self?.showSetup() }
        }
    }

    /// Opening the app again (Finder, Spotlight, Launchpad) shows setup: whatever is missing, or the checklist.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        showSetup()
        return false
    }

    func applicationWillTerminate(_ notification: Notification) { stopEverything() }

    func refresh() {
        // A timed pause ends by itself (the recorder only looks at whether the file exists).
        if let until = pausedUntil, until <= Date() {
            try? FileManager.default.removeItem(at: pausedFile)
            log("pause ended")
        }
        // Recording starts by itself once the three required permissions are on.
        if Perms.required && recorder == nil && !quitting { startRecorder() }
        // Audio starts after setup's audio step (or once setup is done), so macOS's system-audio prompt
        // shows up there with an explanation, not out of the blue; and not at all if audio was skipped.
        if Perms.required && audioWatcher == nil && audioOn && (setupDone || audioStepReached) { startAudioWatcher() }
        if dashboard == nil && !quitting { startDashboard() }
        refreshIcon()
        saveState()
    }

    @objc func showSetup() {
        if setup == nil {
            setup = SetupController(
                onFinish: { [weak self] in
                    FileManager.default.createFile(atPath: base.appendingPathComponent("setup-done").path, contents: nil)
                    self?.setup = nil
                    self?.refresh()
                },
                relaunch: { [weak self] in self?.relaunch() },
                startAudio: { [weak self] in self?.audioStepReached = true; self?.refresh() },
                recorderRunning: { [weak self] in self?.recorder?.isRunning == true })
        }
        setup?.show()
    }

    // MARK: watching permissions

    /// Every 30s: what's allowed, saved to permissions.json with a history of changes (so a permission
    /// that macOS takes back, e.g. a periodic screen re-check that was declined, is noticed). If one
    /// that recording needs is lost after setup, setup reopens at that step.
    func watchPermissions() {
        Perms.browserQueue.async {
            Perms.refreshBrowsers()
            DispatchQueue.main.async { [weak self] in self?.savePermissions() }
        }
    }

    func savePermissions() {
        let now = Perms.snapshot()
        let file = base.appendingPathComponent("permissions.json")
        var doc = (try? JSONSerialization.jsonObject(with: Data(contentsOf: file))) as? [String: Any] ?? [:]
        let stamp = ISO8601DateFormatter().string(from: Date())
        var changes = doc["changes"] as? [[String: String]] ?? []
        let before = lastPerms.isEmpty ? (doc["now"] as? [String: String] ?? [:]) : lastPerms
        for (k, v) in now.sorted(by: { $0.key < $1.key }) where before[k] != v {
            changes.append(["time": stamp, "permission": k, "from": before[k] ?? "-", "to": v])
            log("permission \(k): \(before[k] ?? "-") -> \(v)")
        }
        doc["checked"] = stamp
        doc["now"] = now
        doc["changes"] = Array(changes.suffix(200))
        if let data = try? JSONSerialization.data(withJSONObject: doc, options: [.prettyPrinted, .sortedKeys]) {
            try? data.write(to: file)
        }
        let lost = ["accessibility", "screen_recording", "input_monitoring"].contains { lastPerms[$0] == "allowed" && now[$0] != "allowed" }
        lastPerms = now
        if lost && setupDone {
            log("a permission recording needs was turned off: reopening setup")
            if now["screen_recording"] != "allowed" {
                // This copy still believes it's allowed (and so does the recorder): restart so both see
                // it's off, and come back to setup at Screen Recording.
                try? String(Step.screen.rawValue).write(toFile: base.appendingPathComponent("setup-step").path, atomically: true, encoding: .utf8)
                try? FileManager.default.removeItem(at: base.appendingPathComponent("setup-done"))
                relaunch()
                return
            }
            showSetup()
        }
    }

    func showMenuAtPointer() {
        guard let menu = statusItem.menu else { return }
        menuNeedsUpdate(menu)
        NSApp.activate(ignoringOtherApps: true)
        menu.popUp(positioning: nil, at: NSEvent.mouseLocation, in: nil)
    }

    /// Restart so macOS applies permissions given while running (Screen Recording). Under launchd,
    /// exiting and kickstarting gives a fresh copy; opened by hand, `open` does.
    func relaunch() {
        log("restarting to apply permissions")
        FileManager.default.createFile(atPath: base.appendingPathComponent("reopen-setup").path, contents: nil)
        stopEverything()
        let script = "sleep 1; /bin/launchctl kickstart gui/\(getuid())/\(agentLabel) >/dev/null 2>&1 || open \"\(Bundle.main.bundlePath)\""
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/sh")
        p.arguments = ["-c", script]
        try? p.run()
        exit(0)
    }

    func stopEverything() {
        quitting = true
        if #available(macOS 14.2, *) { (audioWatcher as? AudioWatcher)?.stop() }
        if let r = recorder, r.isRunning { r.terminate(); r.waitUntilExit() }
        if let d = dashboard, d.isRunning { d.terminate(); d.waitUntilExit() }
    }

    // MARK: audio

    func startAudioWatcher() {
        guard #available(macOS 14.2, *) else { return }
        let w = AudioWatcher(root: dataDir.appendingPathComponent("audio")) { [weak self] in
            guard let self = self else { return false }
            return self.audioOn && !self.paused
        }
        w.start()
        audioWatcher = w
    }

    var currentAudio: String? {
        guard #available(macOS 14.2, *), let w = audioWatcher as? AudioWatcher, !w.current.isEmpty else { return nil }
        return w.current.map { "\($0.app) \(Int(Date().timeIntervalSince($0.started) / 60)) min" }.joined(separator: ", ")
    }

    // MARK: the Python recorder

    func environment() -> [String: String] {
        var env = ProcessInfo.processInfo.environment
        if let text = try? String(contentsOf: base.appendingPathComponent("env"), encoding: .utf8) {
            for line in text.split(separator: "\n") where !line.hasPrefix("#") {
                if let eq = line.firstIndex(of: "=") { env[String(line[..<eq])] = String(line[line.index(after: eq)...]) }
            }
        }
        env["DAY_RECORDER_DATA"] = dataDir.path
        env["DAY_RECORDER_APP"] = "1"
        env["DAY_RECORDER_BROWSER_GATE"] = base.path   // only ask browsers allowed in setup (recorder.py)
        env["PYTHONUNBUFFERED"] = "1"
        return env
    }

    func startRecorder() {
        guard !quitting, recorder == nil else { return }
        if let last = recentRestarts.last, recentRestarts.count > 5, last.timeIntervalSinceNow > -60 { return }
        let p = Process()
        p.executableURL = base.appendingPathComponent(".venv/bin/python")
        p.arguments = [base.appendingPathComponent("app/recorder.py").path, "-v"]
        p.environment = environment()
        let logURL = logDir.appendingPathComponent("recorder.log")
        if !FileManager.default.fileExists(atPath: logURL.path) { FileManager.default.createFile(atPath: logURL.path, contents: nil) }
        if let handle = try? FileHandle(forWritingTo: logURL) {
            handle.seekToEndOfFile()
            p.standardOutput = handle
            p.standardError = handle
        }
        p.terminationHandler = { [weak self] _ in DispatchQueue.main.async { self?.recorderExited() } }
        do {
            try p.run()
            recorder = p
            log("recorder started")
        } catch {
            log("could not start the recorder: \(error)")
        }
    }

    func recorderExited() {
        recorder = nil
        guard !quitting else { return }
        recentRestarts = recentRestarts.filter { $0.timeIntervalSinceNow > -300 } + [Date()]
        refreshIcon()
    }

    // MARK: the dashboard server (ai_tasks_page.py: /today on 127.0.0.1:8971, embedded by Delegate's board)

    var dashboard: Process?
    var dashboardRestarts: [Date] = []

    /// Runs whether or not recording is allowed yet: it only reads what's stored. It writes
    /// ~/.delegate/dashboard.json once it's listening; started again (at most 5 times in 5 minutes) if it stops.
    func startDashboard() {
        guard !quitting, dashboard == nil else { return }
        dashboardRestarts = dashboardRestarts.filter { $0.timeIntervalSinceNow > -300 }
        if dashboardRestarts.count > 5 { return }
        let script = base.appendingPathComponent("app/ai_tasks_page.py")
        guard FileManager.default.fileExists(atPath: script.path) else { return }
        let p = Process()
        p.executableURL = base.appendingPathComponent(".venv/bin/python")
        p.arguments = [script.path, "serve"]
        p.currentDirectoryURL = base.appendingPathComponent("app")
        p.environment = environment()
        let logURL = logDir.appendingPathComponent("dashboard.log")
        if !FileManager.default.fileExists(atPath: logURL.path) { FileManager.default.createFile(atPath: logURL.path, contents: nil) }
        if let handle = try? FileHandle(forWritingTo: logURL) {
            handle.seekToEndOfFile()
            p.standardOutput = handle
            p.standardError = handle
        }
        p.terminationHandler = { [weak self] _ in DispatchQueue.main.async {
            guard let self = self else { return }
            self.dashboard = nil
            if !self.quitting { self.dashboardRestarts.append(Date()) }
        } }
        do {
            try p.run()
            dashboard = p
            log("dashboard started")
        } catch {
            dashboardRestarts.append(Date())
            log("could not start the dashboard: \(error)")
        }
    }

    // MARK: state.json, for Delegate's board (what the menu-bar icon shows, as data)

    var lastState = ""

    /// ~/.delegate/state.json: {version, state, setup_done, audio, paused_until, updated}. state is
    /// "needs setup" | "not running" | "paused" | "recording". Rewritten only when something in it changes.
    func saveState() {
        let state = !Perms.required ? "needs setup" : recorder == nil ? "not running" : paused ? "paused" : "recording"
        var doc: [String: Any] = [
            "version": Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "",
            "state": state,
            "setup_done": setupDone,
            "audio": audioOn ? "on" : "off",
            "paused_until": pausedUntil.map { Int($0.timeIntervalSince1970) as Any } ?? NSNull(),
        ]
        guard let key = try? JSONSerialization.data(withJSONObject: doc, options: [.sortedKeys]),
              let keyText = String(data: key, encoding: .utf8), keyText != lastState else { return }
        lastState = keyText
        doc["updated"] = Int(Date().timeIntervalSince1970)
        if let data = try? JSONSerialization.data(withJSONObject: doc, options: [.prettyPrinted, .sortedKeys]) {
            try? data.write(to: base.appendingPathComponent("state.json"), options: .atomic)
        }
    }

    // MARK: menu

    func refreshIcon() {
        let symbol: String, tip: String
        if !Perms.required { symbol = "exclamationmark.triangle"; tip = "\(appName): finish setup" }
        else if recorder == nil { symbol = "stop.circle"; tip = "\(appName): not running" }
        else if paused { symbol = "pause.circle"; tip = pausedUntil.map { "\(appName): paused until \(Self.timeText($0))" } ?? "\(appName): paused" }
        else if let audio = currentAudio { symbol = "waveform.circle"; tip = "\(appName): recording, with audio (\(audio))" }
        else { symbol = "record.circle"; tip = "\(appName): recording" }
        statusItem.button?.image = NSImage(systemSymbolName: symbol, accessibilityDescription: tip)
        statusItem.button?.toolTip = tip
    }

    func menuNeedsUpdate(_ menu: NSMenu) {
        menu.removeAllItems()
        let missing = !Perms.required || lastPerms.contains { ($0.value == "off" || $0.value == "denied")
            && $0.key != "audio_switch" && !($0.key == "microphone" && !audioOn) && !$0.key.hasPrefix("browser") }
        let state: String
        if !Perms.required { state = "\(appName) needs setup" }
        else if paused { state = pausedUntil.map { "Paused until \(Self.timeText($0))" } ?? "Paused" }
        else if recorder == nil { state = "\(appName) is starting…" }
        else { state = "\(appName) is on" }
        menu.addItem(withTitle: state, action: nil, keyEquivalent: "")
        if let audio = currentAudio { menu.addItem(withTitle: "Taking call notes: \(audio)", action: nil, keyEquivalent: "") }
        menu.addItem(.separator())
        if Perms.required { add(menu, paused ? "Resume" : "Pause…", #selector(togglePause)) }
        add(menu, "Call notes", #selector(toggleAudio)).state = audioOn ? .on : .off
        menu.addItem(.separator())
        add(menu, missing ? "⚠ Finish setup…" : "Setup…", #selector(showSetup))
        add(menu, "Show data folder", #selector(openData))
        // Hold ⌥ while opening the menu for the log (for troubleshooting).
        if NSEvent.modifierFlags.contains(.option) { add(menu, "Open log", #selector(openLog)) }
        add(menu, "Quit \(appName)", #selector(quit))
    }

    static func timeText(_ d: Date) -> String {
        let f = DateFormatter()
        f.dateFormat = Calendar.current.isDateInToday(d) ? "h:mm a" : "EEE h:mm a"
        return f.string(from: d)
    }

    @discardableResult
    func add(_ menu: NSMenu, _ title: String, _ action: Selector?) -> NSMenuItem {
        let item = NSMenuItem(title: title, action: action, keyEquivalent: "")
        item.target = self
        menu.addItem(item)
        return item
    }

    func toggleFlag(_ name: String) {
        let url = dataDir.appendingPathComponent(name)
        if FileManager.default.fileExists(atPath: url.path) { try? FileManager.default.removeItem(at: url) }
        else { FileManager.default.createFile(atPath: url.path, contents: nil) }
        refreshIcon()
    }

    /// Pause asks for how long: 1 hour is preselected, "Until I resume" is last.
    @objc func togglePause() {
        if paused {
            try? FileManager.default.removeItem(at: pausedFile)
            log("resumed")
            refreshIcon(); return
        }
        let tomorrow8 = Calendar.current.date(bySettingHour: 8, minute: 0, second: 0,
            of: Date().addingTimeInterval(86400)) ?? Date().addingTimeInterval(86400)
        let choices: [(String, Date?)] = [
            ("15 minutes", Date().addingTimeInterval(15 * 60)), ("1 hour", Date().addingTimeInterval(3600)),
            ("4 hours", Date().addingTimeInterval(4 * 3600)), ("Until tomorrow morning", tomorrow8),
            ("Until I resume", nil),
        ]
        let alert = NSAlert()
        alert.messageText = "Pause \(appName)?"
        alert.informativeText = "Nothing is noted while it’s paused."
        let pop = NSPopUpButton(frame: NSRect(x: 0, y: 0, width: 220, height: 26), pullsDown: false)
        pop.addItems(withTitles: choices.map { $0.0 })
        pop.selectItem(at: 1)
        alert.accessoryView = pop
        alert.addButton(withTitle: "Pause")
        alert.addButton(withTitle: "Cancel")
        NSApp.activate(ignoringOtherApps: true)
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        let pick = choices[pop.indexOfSelectedItem]
        let body = pick.1.map { String(Int($0.timeIntervalSince1970)) } ?? ""
        try? body.write(to: pausedFile, atomically: true, encoding: .utf8)
        log("paused: \(pick.0)")
        refreshIcon()
    }
    @objc func toggleAudio() { toggleFlag("audio-off"); refresh() }
    @objc func openData() { NSWorkspace.shared.open(dataDir) }
    @objc func openLog() { NSWorkspace.shared.open(logDir.appendingPathComponent("recorder.log")) }
    @objc func quit() { stopEverything(); NSApp.terminate(nil) }
}

@main
enum DayRecorder2Main {
    static let delegate = AppDelegate()
    static func main() {
        if CommandLine.arguments.contains("--check-screen") {
            print(CGPreflightScreenCaptureAccess() ? "yes" : "no")
            exit(0)
        }
        if CommandLine.arguments.contains("--check-input") {
            print(Perms.inputHere() ? "yes" : "no")
            exit(0)
        }
        let app = NSApplication.shared
        app.delegate = delegate
        app.setActivationPolicy(.accessory)
        app.run()
    }
}
