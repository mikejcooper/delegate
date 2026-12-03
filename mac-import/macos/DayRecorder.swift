// Day Recorder: a menu-bar app that holds the macOS permissions (Screen
// Recording, Accessibility, Input Monitoring, Microphone, System Audio Recording)
// and runs the Python recorder as its child process, so the recorder works under
// this app's permissions, not Python's or a terminal's. It also records audio
// (videos, Looms, calls) itself: AudioRecorder.swift.
//
// Built by install.sh with:
//   swiftc -O -swift-version 5 -parse-as-library DayRecorder.swift AudioRecorder.swift Transcriber.swift
// Started at login by a LaunchAgent; restarted by it if it crashes.

import AVFoundation
import ApplicationServices
import Cocoa
import IOKit.hid

let base = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".day-recorder")
let dataDir = base.appendingPathComponent("data")
let logDir = base.appendingPathComponent("logs")
let agentLabel = "com.local.dayrecorder"

final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    var statusItem: NSStatusItem!
    var recorder: Process?
    var quitting = false
    var recentRestarts: [Date] = []
    var openedPanes: Set<String> = []

    var paused: Bool { FileManager.default.fileExists(atPath: dataDir.appendingPathComponent("paused").path) }
    var describeOn: Bool { FileManager.default.fileExists(atPath: dataDir.appendingPathComponent("describe-on").path) }
    var audioOn: Bool { !FileManager.default.fileExists(atPath: dataDir.appendingPathComponent("audio-off").path) }
    var audioWatcher: AnyObject?   // AudioWatcher on macOS 14.2+
    var termSource: DispatchSourceSignal?

    // MARK: permissions

    func screenOK() -> Bool { CGPreflightScreenCaptureAccess() }
    func accessibilityOK() -> Bool { AXIsProcessTrusted() }
    func inputOK() -> Bool { IOHIDCheckAccess(kIOHIDRequestTypeListenEvent) == kIOHIDAccessTypeGranted }
    // Only needed for audio, so not part of allOK: screens are recorded without it.
    func micOK() -> Bool { AVCaptureDevice.authorizationStatus(for: .audio) == .authorized }
    var allOK: Bool { screenOK() && accessibilityOK() && inputOK() }

    // Each permission is requested once ever: repeated requests make macOS show its prompt again
    // and again. After that, the setup window guides the person instead.
    func requestPermissions() {
        let askedScreen = base.appendingPathComponent("asked-screen-recording")
        if !screenOK() && !FileManager.default.fileExists(atPath: askedScreen.path) {
            FileManager.default.createFile(atPath: askedScreen.path, contents: nil)
            _ = CGRequestScreenCaptureAccess()
        }
        if !accessibilityOK() {
            let key = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
            _ = AXIsProcessTrustedWithOptions([key: true] as CFDictionary)
        }
        if !inputOK() { _ = IOHIDRequestAccess(kIOHIDRequestTypeListenEvent) }
    }

    // MARK: lifecycle

    func applicationDidFinishLaunching(_ notification: Notification) {
        try? FileManager.default.createDirectory(at: dataDir, withIntermediateDirectories: true)
        try? FileManager.default.createDirectory(at: logDir, withIntermediateDirectories: true)
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        let menu = NSMenu()
        menu.delegate = self
        statusItem.menu = menu
        requestPermissions()
        startRecorder()
        startAudioWatcher()
        // launchd stops us with SIGTERM (logout, `launchctl kickstart -k`, install.sh): finish the audio
        // files properly first. Without this they're cut off and can't be read.
        signal(SIGTERM, SIG_IGN)
        let term = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        term.setEventHandler { [weak self] in
            guard let self = self else { exit(0) }
            self.quitting = true
            self.stopAudioWatcher()
            if let r = self.recorder, r.isRunning { r.terminate() }
            exit(0)
        }
        term.resume()
        termSource = term
        refreshIcon()
        Timer.scheduledTimer(withTimeInterval: 5, repeats: true) { [weak self] _ in self?.refreshIcon() }
        if !allOK {
            DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in self?.showSetupWindow() }
        }
    }

    // Opening the app again (Finder, Spotlight, `open`) shows its menu at the pointer:
    // the menu-bar icon can be hidden by a full-screen app or behind the notch.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if allOK { showMenuAtPointer() } else { showSetupWindow() }
        return false
    }

    func showMenuAtPointer() {
        guard let menu = statusItem.menu else { return }
        menuNeedsUpdate(menu)
        NSApp.activate(ignoringOtherApps: true)
        menu.popUp(positioning: nil, at: NSEvent.mouseLocation, in: nil)
    }

    // MARK: setup window

    var setupActive = false      // the person is part-way through allowing permissions
    var inSettings = false       // System Settings is in front (we reshow the window when they leave it)
    var settingsObserver: NSObjectProtocol?

    // Accessibility and Input Monitoring are reported live. Screen Recording is only
    // reported as allowed after the app restarts, so it can't be confirmed here.
    func nextPermissionToAllow() -> (name: String, pane: String)? {
        if !accessibilityOK() && !openedPanes.contains("Privacy_Accessibility") {
            return ("Accessibility", "Privacy_Accessibility")
        }
        if !inputOK() && !openedPanes.contains("Privacy_ListenEvent") {
            return ("Input Monitoring", "Privacy_ListenEvent")
        }
        if !screenOK() && !openedPanes.contains("Privacy_ScreenCapture") {
            return ("Screen Recording", "Privacy_ScreenCapture")
        }
        return nil
    }

    func statusLines() -> String {
        let screen = screenOK() ? "✓  Screen Recording: allowed"
            : openedPanes.contains("Privacy_ScreenCapture")
                ? "…  Screen Recording: macOS confirms this after Restart"
                : "✗  Screen Recording: not confirmed yet (if you've already allowed it, it shows ✓ after Restart)"
        return [
            screen,
            accessibilityOK() ? "✓  Accessibility: allowed"
                : "✗  Accessibility: not allowed yet (if you've just switched it on, it shows ✓ after Restart)",
            inputOK() ? "✓  Input Monitoring: allowed"
                : "✗  Input Monitoring: not allowed yet (if you've just switched it on, it shows ✓ after Restart)",
        ].joined(separator: "\n")
    }

    func watchForReturnFromSettings() {
        settingsObserver = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: .main
        ) { [weak self] note in
            guard let self = self, self.setupActive else { return }
            let app = note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
            if app?.bundleIdentifier == "com.apple.systempreferences" {
                self.inSettings = true
            } else if self.inSettings {
                self.inSettings = false
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { self.showSetupWindow() }
            }
        }
    }

    func showSetupWindow() {
        guard !allOK else { setupActive = false; return }
        if settingsObserver == nil { watchForReturnFromSettings() }
        NSApp.activate(ignoringOtherApps: true)
        let next = nextPermissionToAllow()
        let alert = NSAlert()
        alert.messageText = next == nil ? "Almost done: restart Day Recorder" : "Day Recorder needs your permission"
        let step = next.map {
            "Next: click \"Open \($0.name)\". System Settings opens, with a Finder window showing " +
            "Day Recorder. If Day Recorder isn't in the list, drag it from Finder into the list. " +
            "Make sure its switch is on, then come back here."
        } ?? "Click Restart so macOS applies the permissions. Recording starts after that."
        alert.informativeText = """
            \(statusLines())

            \(step)

            Nothing is recorded until all three are allowed. Reopen this any time by opening \
            Day Recorder from Applications.

            Its menu-bar icon is a ● (⚠ until set up). If your menu bar is full, it can be hidden \
            behind the camera notch: hold ⌘ and drag other icons out of the menu bar to make room.
            """
        if let next = next {
            alert.addButton(withTitle: "Open \(next.name)")
            alert.addButton(withTitle: "Restart")
        } else {
            alert.addButton(withTitle: "Restart")
        }
        alert.addButton(withTitle: "Later")
        let choice = alert.runModal()
        if let next = next, choice == .alertFirstButtonReturn {
            openedPanes.insert(next.pane)
            setupActive = true
            if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?\(next.pane)") {
                NSWorkspace.shared.open(url)
            }
            // Show the app in Finder too, so it can be dragged into the list if macOS didn't add it.
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) {
                NSWorkspace.shared.activateFileViewerSelecting([Bundle.main.bundleURL])
            }
        } else if (next == nil && choice == .alertFirstButtonReturn) || (next != nil && choice == .alertSecondButtonReturn) {
            setupActive = false
            restart()
        } else {
            setupActive = false
        }
    }

    func applicationWillTerminate(_ notification: Notification) {
        quitting = true
        stopAudioWatcher()
        if let r = recorder, r.isRunning { r.terminate() }
    }

    // MARK: audio

    func startAudioWatcher() {
        guard #available(macOS 14.2, *) else { return }
        let w = AudioWatcher(root: dataDir.appendingPathComponent("audio")) { [weak self] in
            guard let self = self else { return false }
            return self.audioOn && !self.paused   // manual Pause stops audio too; being idle doesn't
        }
        w.start()
        audioWatcher = w
    }

    func stopAudioWatcher() {
        if #available(macOS 14.2, *) { (audioWatcher as? AudioWatcher)?.stop() }
    }

    /// "Google Chrome 12 min, Loom 1 min" while audio is being recorded.
    var currentAudio: String? {
        guard #available(macOS 14.2, *), let w = audioWatcher as? AudioWatcher, !w.current.isEmpty else { return nil }
        return w.current.map { "\($0.app) \(Int(Date().timeIntervalSince($0.started) / 60)) min" }.joined(separator: ", ")
    }

    // MARK: the Python recorder

    func environment() -> [String: String] {
        var env = ProcessInfo.processInfo.environment
        if let text = try? String(contentsOf: base.appendingPathComponent("env"), encoding: .utf8) {
            for line in text.split(separator: "\n") where !line.hasPrefix("#") {
                if let eq = line.firstIndex(of: "=") {
                    env[String(line[..<eq])] = String(line[line.index(after: eq)...])
                }
            }
        }
        env["DAY_RECORDER_DATA"] = dataDir.path
        env["DAY_RECORDER_APP"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        return env
    }

    func startRecorder() {
        guard !quitting, recorder == nil else { return }
        let p = Process()
        p.executableURL = base.appendingPathComponent(".venv/bin/python")
        p.arguments = [base.appendingPathComponent("app/recorder.py").path, "-v"]
        p.environment = environment()
        let logURL = logDir.appendingPathComponent("recorder.log")
        if !FileManager.default.fileExists(atPath: logURL.path) {
            FileManager.default.createFile(atPath: logURL.path, contents: nil)
        }
        if let handle = try? FileHandle(forWritingTo: logURL) {
            handle.seekToEndOfFile()
            p.standardOutput = handle
            p.standardError = handle
        }
        p.terminationHandler = { [weak self] _ in
            DispatchQueue.main.async { self?.recorderExited() }
        }
        do {
            try p.run()
            recorder = p
        } catch {
            NSLog("Day Recorder: could not start the recorder: \(error)")
        }
    }

    func recorderExited() {
        recorder = nil
        refreshIcon()
        guard !quitting else { return }
        // Restart it; back off if it keeps crashing (e.g. permissions missing).
        recentRestarts = recentRestarts.filter { $0.timeIntervalSinceNow > -300 } + [Date()]
        let delay: Double = recentRestarts.count > 5 ? 60 : 5
        DispatchQueue.main.asyncAfter(deadline: .now() + delay) { [weak self] in self?.startRecorder() }
    }

    // MARK: menu

    func refreshIcon() {
        let symbol: String
        let tip: String
        if !allOK { symbol = "exclamationmark.triangle"; tip = "Day Recorder needs permissions" }
        else if recorder == nil { symbol = "stop.circle"; tip = "Day Recorder: not running" }
        else if paused { symbol = "pause.circle"; tip = "Day Recorder: paused" }
        else if let audio = currentAudio { symbol = "waveform.circle"; tip = "Day Recorder: recording, with audio (\(audio))" }
        else { symbol = "record.circle"; tip = "Day Recorder: recording" }
        statusItem.button?.image = NSImage(systemSymbolName: symbol, accessibilityDescription: tip)
        statusItem.button?.toolTip = tip
    }

    func menuNeedsUpdate(_ menu: NSMenu) {
        menu.removeAllItems()
        let state = !allOK ? "needs permissions" : recorder == nil ? "not running" : paused ? "paused" : "recording"
        menu.addItem(withTitle: "Day Recorder: \(state)", action: nil, keyEquivalent: "")
        if let audio = currentAudio { menu.addItem(withTitle: "Recording audio: \(audio)", action: nil, keyEquivalent: "") }
        menu.addItem(.separator())
        add(menu, paused ? "Resume recording" : "Pause recording", #selector(togglePause))
        add(menu, "Describe screens with Claude", #selector(toggleDescribe)).state = describeOn ? .on : .off
        add(menu, "Record audio (videos, Looms, calls)", #selector(toggleAudio)).state = audioOn ? .on : .off
        menu.addItem(.separator())
        let checks: [(String, Bool, String)] = [
            ("Screen Recording", screenOK(), "Privacy_ScreenCapture"),
            ("Accessibility", accessibilityOK(), "Privacy_Accessibility"),
            ("Input Monitoring", inputOK(), "Privacy_ListenEvent"),
            ("Microphone (for audio)", micOK(), "Privacy_Microphone"),
        ]
        for (name, ok, pane) in checks {
            let item = add(menu, ok ? "✓ \(name)" : "✗ \(name): click to allow", ok ? nil : #selector(openPane(_:)))
            item.representedObject = pane
        }
        if !allOK { add(menu, "Restart Day Recorder (after allowing)", #selector(restart)) }
        menu.addItem(.separator())
        add(menu, "Open data folder", #selector(openData))
        add(menu, "Open log", #selector(openLog))
        add(menu, "Quit Day Recorder", #selector(quit))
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
        if FileManager.default.fileExists(atPath: url.path) {
            try? FileManager.default.removeItem(at: url)
        } else {
            FileManager.default.createFile(atPath: url.path, contents: nil)
        }
        refreshIcon()
    }

    @objc func togglePause() { toggleFlag("paused") }
    @objc func toggleDescribe() { toggleFlag("describe-on") }
    @objc func toggleAudio() { toggleFlag("audio-off") }

    @objc func openPane(_ sender: NSMenuItem) {
        guard let pane = sender.representedObject as? String,
              let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?\(pane)") else { return }
        NSWorkspace.shared.open(url)
    }

    @objc func openData() { NSWorkspace.shared.open(dataDir) }
    @objc func openLog() { NSWorkspace.shared.open(logDir.appendingPathComponent("recorder.log")) }

    @objc func restart() {
        // Permissions granted while running only apply after a restart. launchd restarts the
        // login agent; if we weren't started by it, reopen the app instead.
        quitting = true
        stopAudioWatcher()
        if let r = recorder, r.isRunning {
            r.terminate()
            r.waitUntilExit()
        }
        let kick = Process()
        kick.executableURL = URL(fileURLWithPath: "/bin/launchctl")
        kick.arguments = ["kickstart", "-k", "gui/\(getuid())/\(agentLabel)"]
        try? kick.run()
        kick.waitUntilExit()  // when the login agent is loaded, this stops us and starts a fresh copy
        let reopen = Process()
        reopen.executableURL = URL(fileURLWithPath: "/bin/sh")
        reopen.arguments = ["-c", "sleep 1; open \"\(Bundle.main.bundlePath)\""]
        try? reopen.run()
        NSApp.terminate(nil)
    }

    @objc func quit() {
        quitting = true
        stopAudioWatcher()
        if let r = recorder, r.isRunning {
            r.terminate()
            r.waitUntilExit()
        }
        NSApp.terminate(nil)
    }
}

@main
enum DayRecorderMain {
    static let delegate = AppDelegate()
    static func main() {
        let app = NSApplication.shared
        app.delegate = delegate
        app.setActivationPolicy(.accessory)
        app.run()
    }
}
