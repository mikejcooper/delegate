// Delegate's setup window: one step per screen, in order
//   Welcome → Accessibility → Input Monitoring → Screen Recording → Audio (optional) → Browsers → Opens at login → Done
// It also brings up macOS's one-off follow-up prompts (screen re-check, system audio, one per browser) here,
// with an explanation, so they don't appear out of the blue later.
// Each permission step opens the right System Settings page, shows a small helper beside it
// (with the steps to add the app to the list), checks every second and moves on by itself with a ✓
// as soon as the switch is on. Screen Recording only counts after a restart, so the app restarts
// itself and comes back to the same step. The step is saved in ~/.delegate/setup-step.

import AVFoundation
import ApplicationServices
import Cocoa
import IOKit.hid
import ScreenCaptureKit

enum Step: Int, CaseIterable {
    case welcome, accessibility, input, screen, audio, browsers, login, done

    var pane: String? {
        switch self {
        case .accessibility: return "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
        case .input: return "x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent"
        case .screen: return "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"
        case .audio: return "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone"
        case .login: return "x-apple.systempreferences:com.apple.LoginItems-Settings.extension"
        case .browsers: return "x-apple.systempreferences:com.apple.preference.security?Privacy_Automation"
        default: return nil
        }
    }

    /// Numbered for the person; Welcome and Done aren't.
    static let numbered: [Step] = [.accessibility, .input, .screen, .audio, .browsers, .login]

    var settingsName: String {
        switch self {
        case .accessibility: return "Accessibility"
        case .input: return "Input Monitoring"
        case .screen: return "Screen & System Audio Recording"
        case .audio: return "Microphone"
        case .login: return "Login Items"
        case .browsers: return "Automation"
        default: return ""
        }
    }
}

func flagPath(_ name: String) -> String { base.appendingPathComponent(name).path }
func hasFlag(_ name: String) -> Bool { FileManager.default.fileExists(atPath: flagPath(name)) }
func setFlag(_ name: String) { FileManager.default.createFile(atPath: flagPath(name), contents: nil) }

final class SetupController: NSObject, NSWindowDelegate {
    let onFinish: () -> Void
    let relaunch: () -> Void
    let recorderRunning: () -> Bool
    let startAudio: () -> Void
    var asking = false   // a browser prompt is up

    var window: NSWindow!
    let helper = HelperPanel()
    var step: Step = .welcome
    var timer: Timer?
    var advancing = false
    var openedSettingsThisRun = false   // this step's Settings page was opened since the app started
    var inSettings = false
    var observer: NSObjectProtocol?

    // views
    let progressLabel = NSTextField(labelWithString: "")
    let progress = NSProgressIndicator()
    let icon = NSImageView()
    let titleLabel = NSTextField(labelWithString: "")
    let bodyLabel = NSTextField(wrappingLabelWithString: "")
    let howLabel = NSTextField(wrappingLabelWithString: "")
    let statusIcon = NSImageView()
    let statusLabel = NSTextField(labelWithString: "")
    var awaitingPopup = false
    var preview = false   // --preview-setup: show a step as-is, never move on or save anything
    let spinner = NSProgressIndicator()
    let primary = NSButton(title: "", target: nil, action: nil)
    let secondary = NSButton(title: "", target: nil, action: nil)
    let tracker = NSTextField(wrappingLabelWithString: "")   // every stage and approval, at the bottom
    let guide = GuideView(frame: .zero)                      // pictures of what to click
    let skipButton = NSButton(title: "Skip for now", target: nil, action: nil)
    var stepShownAt = Date()
    static let skipAfter: TimeInterval = 20

    init(onFinish: @escaping () -> Void, relaunch: @escaping () -> Void, startAudio: @escaping () -> Void,
         recorderRunning: @escaping () -> Bool) {
        self.onFinish = onFinish
        self.relaunch = relaunch
        self.startAudio = startAudio
        self.recorderRunning = recorderRunning
        super.init()
        build()
        // Resume where the person was (e.g. after the Screen Recording restart), but never on a step
        // that's already done.
        let saved = (try? String(contentsOfFile: flagPath("setup-step"), encoding: .utf8))
            .flatMap { Int($0.trimmingCharacters(in: .whitespacesAndNewlines)) }.flatMap(Step.init(rawValue:))
        // Reopened after setup was finished (from the menu, or because a permission was lost): go to
        // the first thing that's missing, or the checklist.
        let finished = hasFlag("setup-done")
        go(saved ?? (finished ? .accessibility : .welcome), skippingDone: finished || (saved != nil && saved != .welcome))
        observer = NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: .main
        ) { [weak self] note in
            let app = note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
            self?.otherAppActivated(app?.bundleIdentifier)
        }
    }

    deinit {
        if let o = observer { NSWorkspace.shared.notificationCenter.removeObserver(o) }
    }

    // MARK: layout

    func build() {
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 640, height: 580),
                          styleMask: [.titled, .closable, .fullSizeContentView], backing: .buffered, defer: false)
        window.title = "Set up \(appName)"
        window.titlebarAppearsTransparent = true
        window.isReleasedWhenClosed = false
        window.delegate = self
        // Always come to the desktop (Space) the person is on, never jump them to another one.
        window.collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary]
        window.center()

        progressLabel.font = .systemFont(ofSize: 12, weight: .medium)
        progressLabel.textColor = .secondaryLabelColor
        progress.isIndeterminate = false
        progress.style = .bar
        progress.minValue = 0
        progress.maxValue = Double(Step.numbered.count)
        progress.controlSize = .small

        icon.symbolConfiguration = .init(pointSize: 40, weight: .regular)
        icon.contentTintColor = .controlAccentColor
        titleLabel.font = .systemFont(ofSize: 24, weight: .bold)
        bodyLabel.font = .systemFont(ofSize: 14)
        bodyLabel.textColor = .secondaryLabelColor
        howLabel.font = .systemFont(ofSize: 13.5)
        for l in [bodyLabel, howLabel] { l.preferredMaxLayoutWidth = 500 }

        statusIcon.symbolConfiguration = .init(pointSize: 15, weight: .semibold)
        statusLabel.font = .systemFont(ofSize: 13.5, weight: .medium)
        // Long status text wraps instead of widening the window.
        statusLabel.cell?.wraps = true
        statusLabel.cell?.isScrollable = false
        statusLabel.usesSingleLineMode = false
        statusLabel.lineBreakMode = .byWordWrapping
        statusLabel.maximumNumberOfLines = 2
        statusLabel.preferredMaxLayoutWidth = 250
        statusLabel.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
        spinner.style = .spinning
        spinner.controlSize = .small
        spinner.isDisplayedWhenStopped = false
        let statusRow = NSStackView(views: [spinner, statusIcon, statusLabel])
        statusRow.spacing = 8

        primary.bezelStyle = .rounded
        primary.keyEquivalent = "\r"
        primary.controlSize = .large
        primary.target = self
        primary.action = #selector(primaryClicked)
        secondary.bezelStyle = .rounded
        secondary.controlSize = .large
        secondary.target = self
        secondary.action = #selector(secondaryClicked)
        let spacer = NSView()
        spacer.setContentHuggingPriority(.init(1), for: .horizontal)
        // Offered only once a step has been showing a while, so nobody skips by reflex.
        skipButton.isBordered = false
        skipButton.contentTintColor = .secondaryLabelColor
        skipButton.font = .systemFont(ofSize: 13)
        skipButton.target = self
        skipButton.action = #selector(skipClicked)
        skipButton.isHidden = true
        let buttons = NSStackView(views: [statusRow, spacer, skipButton, secondary, primary])
        buttons.spacing = 10

        let header = NSStackView(views: [progressLabel, progress])
        header.orientation = .vertical
        header.alignment = .leading
        header.spacing = 6
        progress.widthAnchor.constraint(equalToConstant: 500).isActive = true

        let filler = NSView()
        filler.setContentHuggingPriority(.init(1), for: .vertical)
        let line = NSBox()
        line.boxType = .separator
        tracker.preferredMaxLayoutWidth = 560
        tracker.isSelectable = false
        guide.widthAnchor.constraint(equalToConstant: 560).isActive = true
        let stack = NSStackView(views: [header, icon, titleLabel, bodyLabel, guide, howLabel, filler, buttons, line, tracker])
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 14
        stack.setCustomSpacing(26, after: header)
        stack.setCustomSpacing(8, after: icon)
        stack.setCustomSpacing(8, after: titleLabel)
        stack.edgeInsets = NSEdgeInsets(top: 44, left: 40, bottom: 28, right: 40)
        stack.translatesAutoresizingMaskIntoConstraints = false
        buttons.widthAnchor.constraint(equalTo: stack.widthAnchor, constant: -80).isActive = true
        line.widthAnchor.constraint(equalTo: stack.widthAnchor, constant: -80).isActive = true
        stack.setCustomSpacing(18, after: buttons)
        stack.setCustomSpacing(10, after: line)

        let content = NSView()
        content.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: content.leadingAnchor),
            stack.trailingAnchor.constraint(equalTo: content.trailingAnchor),
            stack.topAnchor.constraint(equalTo: content.topAnchor),
            stack.bottomAnchor.constraint(equalTo: content.bottomAnchor),
        ])
        window.contentView = content
    }

    // MARK: showing

    func show() {
        if !window.isVisible && hasFlag("setup-done") {
            for s in Step.numbered { try? FileManager.default.removeItem(atPath: flagPath("skipped-\(s.rawValue)")) }
            go(.accessibility)
        }   // first missing, or the checklist
        // While setup is open the app is in the Dock and ⌘-Tab, so its window can't get lost behind
        // System Settings. Back to menu-bar only when the window closes.
        NSApp.setActivationPolicy(.regular)
        NSApp.activate(ignoringOtherApps: true)
        window.makeKeyAndOrderFront(nil)
        startPolling()
    }

    func windowWillClose(_ notification: Notification) {
        timer?.invalidate()
        timer = nil
        helper.orderOut(nil)
        NSApp.setActivationPolicy(.accessory)
    }

    func startPolling() {
        timer?.invalidate()
        timer = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in self?.poll() }
    }

    // MARK: steps

    func isDone(_ s: Step) -> Bool {
        switch s {
        case .welcome: return false
        case .accessibility: return Perms.accessibility()
        case .input: return Perms.input()
        case .screen: return Perms.screen()
        case .audio: return Perms.mic() || hasFlag("data/audio-off")
        // Done when every browser is allowed (a turned-down one stays here, with a button to fix it,
        // until the person chooses Continue / Skip).
        case .browsers: return hasFlag("browsers-skipped") || Perms.installedBrowsers().allSatisfy { Perms.browserStatus($0) == .allowed }
        case .login: return Perms.loginItem()
        case .done: return false
        }
    }

    func go(_ s: Step, skippingDone: Bool = true) {
        var s = s
        while skippingDone, s != .done, s != .welcome, isDone(s) || hasFlag("skipped-\(s.rawValue)") { s = Step(rawValue: s.rawValue + 1)! }
        if s != step { openedSettingsThisRun = false; stepShownAt = Date(); skipButton.isHidden = true }
        step = s
        advancing = false
        if !preview { try? String(s.rawValue).write(toFile: flagPath("setup-step"), atomically: true, encoding: .utf8) }
        helper.orderOut(nil)
        render()
    }

    func next() { go(Step(rawValue: step.rawValue + 1) ?? .done) }

    func render() {
        defer { renderTracker(); applyGuide(); updateSkip() }
        let n = Step.numbered.firstIndex(of: step)
        progressLabel.stringValue = n.map { "Step \($0 + 1) of \(Step.numbered.count)" }
            ?? (step == .welcome ? "About 2 minutes" : "Setup complete")
        progress.doubleValue = Double(n ?? (step == .done ? Step.numbered.count : 0))
        secondary.isHidden = true
        primary.isHidden = false
        howLabel.isHidden = false
        let quoted = "“\(appName)”"

        switch step {
        case .welcome:
            setIcon("sparkles")
            titleLabel.stringValue = "Welcome to \(appName)"
            setBody("A few quick settings, and you’re ready.", macName: nil)
            howLabel.attributedStringValue = privacyPoints()
            primary.title = "Get started"
            setStatus(nil, "")
        case .accessibility:
            setIcon("square.grid.2x2")
            titleLabel.stringValue = "Work alongside your apps"
            setBody("Sees which app and button you use.", macName: "Accessibility")
            howLabel.stringValue = howText()
            primary.title = firstAsk ? "Continue" : openedSettingsThisRun ? "Open System Settings again" : "Open System Settings"
            if awaitingPopup { primary.isHidden = true; setStatus(.waiting, "Choose Open System Settings in macOS’s box.") }
            else { setStatus(.waiting, "Waiting for the switch…") }
        case .input:
            setIcon("keyboard")
            titleLabel.stringValue = "Stay in step with you"
            setBody("Notices typing and shortcuts.", macName: "Input Monitoring")
            howLabel.stringValue = howText()
            primary.title = openedSettingsThisRun ? "Open System Settings again" : "Open System Settings"
            setStatus(.waiting, "Waiting for the switch…")
        case .screen:
            setIcon("text.viewfinder")
            titleLabel.stringValue = "Keep things in context"
            setBody("Reads the text on your screen.", macName: "Screen & System Audio Recording")
            // The app only gets into this list by asking macOS, which shows its pop-up (once per app).
            // So: Continue -> macOS's pop-up alone -> its button opens the page with the app listed.
            howLabel.stringValue = (firstAsk || awaitingPopup
                ? "1.  Click Continue.\n2.  macOS asks about recording the screen: choose Open System Settings.\n3.  Turn on “\(appName)”’s switch. macOS may ask for Touch ID or your password.\n"
                : "1.  Click Open System Settings.\n2.  Turn on “\(appName)”’s switch. macOS may ask for Touch ID or your password.\n") +
                "\nIf macOS then offers “Quit & Reopen”, choose Later: \(appName) restarts by itself and comes back here." +
                (firstAsk || awaitingPopup ? "" : "\n\n" + notListedHint)
            primary.title = firstAsk ? "Continue" : openedSettingsThisRun ? "Open System Settings again" : "Open System Settings"
            secondary.title = "I turned it on"
            secondary.isHidden = firstAsk || !(openedSettingsThisRun || hasFlag("asked-\(Step.screen.rawValue)"))
            if awaitingPopup {
                primary.isHidden = true; secondary.isHidden = true
                setStatus(.waiting, "Choose Open System Settings in macOS’s box.")
            } else if hasFlag("screen-checked") && !Perms.screen() {
                setStatus(.problem, "Not on yet: turn on its switch.")
            } else {
                setStatus(.waiting, "Waiting for the switch…")
            }
        case .audio:
            setIcon("phone.bubble")
            titleLabel.stringValue = "Capture call notes"
            setBody("Turns calls into notes. Optional.", macName: "Microphone")
            howLabel.stringValue = "1.  Click Allow microphone, then Allow in the box macOS shows.\n2.  macOS then asks to let \(appName) record the sound apps play: choose Allow.\n\nYou can switch audio off any time from the menu-bar icon."
            primary.title = AVCaptureDevice.authorizationStatus(for: .audio) == .denied ? "Open System Settings" : "Allow microphone"
            secondary.isHidden = true
            setStatus(nil, "")
        case .browsers:
            setIcon("globe")
            titleLabel.stringValue = "Connect your browser"
            setBody("Sees which site you’re on.", macName: "Automation")
            let list = Perms.installedBrowsers().map { b -> String in
                switch Perms.browserStatus(b) {
                case .allowed: return "✓  \(b.name)"
                case .denied: return "✗  \(b.name): turned down"
                default: return "•  \(b.name)"
                }
            }.joined(separator: "\n")
            howLabel.stringValue = list
            let next = Perms.installedBrowsers().first { Perms.browserStatus($0) == .notAsked }
            let denied = Perms.installedBrowsers().contains { Perms.browserStatus($0) == .denied }
            primary.title = next.map { "Allow \($0.name)" } ?? (denied ? "Open System Settings" : "Continue")
            secondary.title = "Continue"
            secondary.isHidden = !(next == nil && denied)
            if asking { setStatus(.waiting, "Waiting for your answer in the macOS box…") }
            else if Perms.installedBrowsers().contains(where: { Perms.browserStatus($0) == .denied }) {
                setStatus(.problem, "Turned down: allow it in System Settings.")
            } else { setStatus(nil, "") }
        case .login:
            setIcon("power")
            titleLabel.stringValue = "Ready when you are"
            setBody("Opens with your Mac.", macName: "Login Items")
            howLabel.stringValue = ""
            primary.title = "Turn on"
            setStatus(.waiting, "Checking…")
        case .done:
            setIcon("checkmark.circle.fill", color: .systemGreen)
            titleLabel.stringValue = "You’re all set"
            setBody("Change this anytime in the menu bar.", macName: nil)
            howLabel.attributedStringValue = doneText()
            secondary.title = "Show folder"
            secondary.isHidden = false
            primary.title = "Finish"
            setStatus(nil, "")
        }
    }

    /// The strip at the bottom: each stage and each macOS approval, with where it stands. The current
    /// stage is bold. ✓ allowed · ✗ turned down or off · • not yet · – skipped.
    func renderTracker() {
        typealias Item = (name: String, state: String, steps: [Step])
        let audioOff = hasFlag("data/audio-off")
        func st(_ ok: Bool, asked: Bool = true) -> String { ok ? "✓" : asked ? "✗" : "•" }
        func skipped(_ s: Step) -> Bool { hasFlag("skipped-\(s.rawValue)") }
        var items: [Item] = [
            ("Apps", skipped(.accessibility) && !Perms.accessibility() ? "–" : st(Perms.accessibility(), asked: hasFlag("asked-\(Step.accessibility.rawValue)")), [.accessibility]),
            ("Typing", skipped(.input) && !Perms.input() ? "–" : st(Perms.input(), asked: false), [.input]),
            ("Screen", skipped(.screen) && !Perms.screen() ? "–" : st(Perms.screen(), asked: hasFlag("asked-\(Step.screen.rawValue)")), [.screen]),
            ("Calls", audioOff && !Perms.mic() ? "–" : Perms.mic() ? "✓" : Perms.micAsked() ? "✗" : "•", [.audio]),
        ]
        for b in Perms.installedBrowsers() {
            let a = Perms.browserStatus(b)
            items.append((b.name, a == .allowed ? "✓" : a == .denied ? "✗" : hasFlag("browsers-skipped") ? "–" : "•", [.browsers]))
        }
        items.append(("Start-up", Perms.loginItem() ? "✓" : "•", [.login]))
        let out = NSMutableAttributedString()
        let dim = NSFont.systemFont(ofSize: 11.5), bold = NSFont.systemFont(ofSize: 11.5, weight: .semibold)
        for (i, it) in items.enumerated() {
            if i > 0 { out.append(NSAttributedString(string: "   ", attributes: [.font: dim])) }
            let color: NSColor = it.state == "✓" ? .systemGreen : it.state == "✗" ? .systemOrange : .tertiaryLabelColor
            let here = it.steps.contains(step)
            out.append(NSAttributedString(string: it.state + " ", attributes: [.font: bold, .foregroundColor: color]))
            out.append(NSAttributedString(string: it.name, attributes: [
                .font: here ? bold : dim, .foregroundColor: here ? NSColor.labelColor : NSColor.secondaryLabelColor]))
        }
        tracker.attributedStringValue = out
    }

    /// One plain line, and under it (small, grey) what macOS calls this setting, so its own wording
    /// in the pop-up and System Settings isn't a surprise.
    func setBody(_ line: String, macName: String?) {
        let out = NSMutableAttributedString(string: line, attributes: [
            .font: NSFont.systemFont(ofSize: 15), .foregroundColor: NSColor.secondaryLabelColor])
        if let m = macName {
            out.append(NSAttributedString(string: "\nIn System Settings: \(m)", attributes: [
                .font: NSFont.systemFont(ofSize: 11.5), .foregroundColor: NSColor.tertiaryLabelColor]))
        }
        bodyLabel.attributedStringValue = out
    }

    /// The welcome page: where the data lives, what leaves the Mac and who controls it. Recordings stay under ~/.delegate;
    /// the text goes to Claude through the user's own Claude Code. Never say nothing is sent. Same facts as memory.html's privacy().
    func privacyPoints() -> NSAttributedString {
        let points: [(String, String, String)] = [
            ("lock.fill", "Recordings kept on this Mac", "Audio is deleted once it’s turned into text."),
            ("text.bubble.fill", "Text goes to Claude", "Through your own Claude Code, to find your routines."),
            ("slider.horizontal.3", "You’re in control", "Pause it or change any setting from the menu bar."),
        ]
        let out = NSMutableAttributedString()
        let para = NSMutableParagraphStyle()
        para.paragraphSpacing = 12
        para.headIndent = 30
        para.firstLineHeadIndent = 0
        para.tabStops = [NSTextTab(textAlignment: .left, location: 30)]
        for (i, p) in points.enumerated() {
            if i > 0 { out.append(NSAttributedString(string: "\n")) }
            if let img = NSImage(systemSymbolName: p.0, accessibilityDescription: nil)?
                .withSymbolConfiguration(NSImage.SymbolConfiguration(pointSize: 15, weight: .medium)
                    .applying(NSImage.SymbolConfiguration(paletteColors: [.controlAccentColor]))) {
                let a = NSTextAttachment()
                a.image = img
                a.bounds = NSRect(x: 0, y: -3, width: img.size.width, height: img.size.height)
                out.append(NSAttributedString(attachment: a))
            }
            out.append(NSAttributedString(string: "\t" + p.1 + "\n", attributes: [
                .font: NSFont.systemFont(ofSize: 14, weight: .semibold), .foregroundColor: NSColor.labelColor, .paragraphStyle: para]))
            out.append(NSAttributedString(string: "\t" + p.2, attributes: [
                .font: NSFont.systemFont(ofSize: 13), .foregroundColor: NSColor.secondaryLabelColor, .paragraphStyle: para]))
        }
        out.addAttribute(.paragraphStyle, value: para, range: NSRange(location: 0, length: out.length))
        return out
    }

    /// Pictures of what to click on this step; the written steps shrink to whatever the pictures can't say.
    func applyGuide() {
        let me = "“\(appName)”"
        let ask = firstAsk || awaitingPopup
        let osBox = { (what: String) in GuideStep(card: .popup(title: "\(me) would like to \(what)", choose: "Open System Settings", other: "Deny", chooseOnRight: false),
                                                  caption: "Choose Open Settings") }
        let turnOn = { (pane: String) in GuideStep(card: .toggle(pane: pane), caption: "Turn it on") }
        let openIt = GuideStep(card: .button("Open System Settings"), caption: "Open Settings")
        var steps: [GuideStep] = []
        var extra: String? = nil
        switch step {
        case .accessibility:
            steps = (ask ? [osBox("control this computer")] : [openIt]) + [turnOn("Accessibility")]
            extra = ask ? nil : notListedHint
        case .input:
            steps = [openIt, turnOn("Input Monitoring")]
            extra = notListedHint
        case .screen:
            steps = (ask ? [osBox("record the screen")] : [openIt]) + [turnOn("Screen Recording"),
                     GuideStep(card: .later, caption: "If asked, choose Later")]
            extra = ask ? nil : notListedHint
        case .audio:
            steps = [GuideStep(card: .button("Allow microphone"), caption: "Click the button"),
                     GuideStep(card: .popup(title: "\(me) would like to access the microphone", choose: "Allow", other: "Don’t Allow", chooseOnRight: true),
                               caption: "Allow"),
                     GuideStep(card: .popup(title: "\(me) would like to record audio from other apps", choose: "Allow", other: "Don’t Allow", chooseOnRight: true),
                               caption: "Allow again")]
            extra = nil
        case .browsers:
            let next = Perms.installedBrowsers().first { Perms.browserStatus($0) == .notAsked }
            if let b = next {
                steps = [GuideStep(card: .button("Allow \(b.name)"), caption: "Click the button"),
                         GuideStep(card: .popup(title: "\(me) wants to control “\(b.name)”", choose: "Allow", other: "Don’t Allow", chooseOnRight: true),
                                   caption: "Allow")]
            }
            extra = howLabel.stringValue   // the per-browser list
        case .login:
            steps = [GuideStep(card: .button("Turn on"), caption: "Click the button"),
                     GuideStep(card: .toggle(pane: "Allow in the Background"), caption: "If Settings opens, turn it on")]
        default: break
        }
        guide.steps = steps
        if !steps.isEmpty {
            howLabel.stringValue = extra ?? ""
            howLabel.isHidden = (extra ?? "").isEmpty
        }
    }

    /// Accessibility / Screen Recording before macOS's pop-up has been shown: the button only brings it up.
    var firstAsk: Bool { (step == .accessibility || step == .screen) && (previewFirst || !hasFlag("asked-\(step.rawValue)")) }
    var previewFirst = false

    func howText() -> String {
        if firstAsk || awaitingPopup {
            return "1.  Click Continue.\n2.  macOS asks about \(step.settingsName): choose Open System Settings.\n" +
                "3.  Turn on “\(appName)”’s switch. macOS may ask for Touch ID or your password."
        }
        return "1.  Click Open System Settings.\n2.  In \(step.settingsName), turn on “\(appName)”’s switch. " +
            "macOS may ask for Touch ID or your password.\n\n" + notListedHint
    }

    /// Only needed if macOS's pop-up was dismissed before the app got into the list.
    var notListedHint: String {
        "Not listed? Click +, press ⇧⌘G, ⌘V, Return, then Open."
    }

    func waitForPopupToClose(_ thisStep: Step) {
        guard step == thisStep else { awaitingPopup = false; return }
        if macOSPermissionPopupShowing() {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { [weak self] in self?.waitForPopupToClose(thisStep) }
            return
        }
        awaitingPopup = false
        openedSettingsThisRun = true   // its "Open System Settings" opened the page (or Deny: the button reopens it)
        render()
    }

    /// Put the app's location on the clipboard, for the file picker behind the "+" button (⇧⌘G, ⌘V).
    func copyAppPath() {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(Bundle.main.bundlePath, forType: .string)
    }

    func checklist() -> String {
        func line(_ ok: Bool, _ s: String) -> String { (ok ? "✓  " : "–  ") + s }
        let br = Perms.installedBrowsers()
        return [
            line(Perms.accessibility(), "Apps"),
            line(Perms.input(), "Typing"),
            line(Perms.screen(), "Screen"),
            line(Perms.mic(), "Call notes"),
            br.isEmpty ? nil : line(br.allSatisfy { Perms.browserStatus($0) == .allowed }, "Browser"),
            line(Perms.loginItem(), "Opens with your Mac"),
            recorderRunning() ? "\n\(appName) is running." : "\n\(appName) is starting…",
        ].compactMap { $0 }.joined(separator: "\n")
    }

    /// The checklist, then a reminder of where everything is kept.
    func doneText() -> NSAttributedString {
        let out = NSMutableAttributedString(string: checklist() + "\n\n", attributes: [
            .font: NSFont.systemFont(ofSize: 13.5), .foregroundColor: NSColor.labelColor])
        let path = dataDir.path.replacingOccurrences(of: NSHomeDirectory(), with: "~")
        if let img = NSImage(systemSymbolName: "lock.fill", accessibilityDescription: nil)?
            .withSymbolConfiguration(NSImage.SymbolConfiguration(pointSize: 13, weight: .medium)
                .applying(NSImage.SymbolConfiguration(paletteColors: [.controlAccentColor]))) {
            let a = NSTextAttachment(); a.image = img
            a.bounds = NSRect(x: 0, y: -2, width: img.size.width, height: img.size.height)
            out.append(NSAttributedString(attachment: a))
        }
        out.append(NSAttributedString(string: "  Your recordings are kept on this Mac, in:\n", attributes: [
            .font: NSFont.systemFont(ofSize: 13.5, weight: .semibold), .foregroundColor: NSColor.labelColor]))
        out.append(NSAttributedString(string: path, attributes: [
            .font: NSFont.monospacedSystemFont(ofSize: 12.5, weight: .regular), .foregroundColor: NSColor.secondaryLabelColor]))
        return out
    }

    enum Status { case waiting, ok, problem }

    func setIcon(_ name: String, color: NSColor = .controlAccentColor) {
        icon.image = NSImage(systemSymbolName: name, accessibilityDescription: nil)
        icon.contentTintColor = color
    }

    func setStatus(_ s: Status?, _ text: String) {
        statusLabel.stringValue = text
        switch s {
        case .waiting?:
            spinner.startAnimation(nil); statusIcon.isHidden = true; statusLabel.textColor = .secondaryLabelColor
        case .ok?:
            spinner.stopAnimation(nil); statusIcon.isHidden = false
            statusIcon.image = NSImage(systemSymbolName: "checkmark.circle.fill", accessibilityDescription: "Done")
            statusIcon.contentTintColor = .systemGreen; statusLabel.textColor = .systemGreen
        case .problem?:
            spinner.stopAnimation(nil); statusIcon.isHidden = false
            statusIcon.image = NSImage(systemSymbolName: "exclamationmark.circle.fill", accessibilityDescription: "Not yet")
            statusIcon.contentTintColor = .systemOrange; statusLabel.textColor = .systemOrange
        case nil:
            spinner.stopAnimation(nil); statusIcon.isHidden = true
        }
    }

    // MARK: actions

    @objc func primaryClicked() {
        switch step {
        case .welcome: next()
        case .accessibility, .input, .screen: openSettings()
        case .browsers:
            if let b = Perms.installedBrowsers().first(where: { Perms.browserStatus($0) == .notAsked }) { ask(b) }
            else if Perms.installedBrowsers().contains(where: { Perms.browserStatus($0) == .denied }) { openSettings() }
            else { next() }
        case .audio:
            if AVCaptureDevice.authorizationStatus(for: .audio) == .denied { openSettings(); return }
            AVCaptureDevice.requestAccess(for: .audio) { _ in
                DispatchQueue.main.async { [weak self] in self?.poll() }
            }
        case .login:
            Perms.turnOnLoginItem()
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) { [weak self] in
                guard let self = self, self.step == .login, !Perms.loginItem() else { return }
                self.openSettings()
            }
        case .done:
            try? FileManager.default.removeItem(atPath: flagPath("setup-step"))
            window.close()
            onFinish()
        }
    }

    @objc func skipClicked() {
        setFlag("skipped-\(step.rawValue)")
        if step == .browsers { setFlag("browsers-skipped") }
        if step == .audio { FileManager.default.createFile(atPath: dataDir.appendingPathComponent("audio-off").path, contents: nil) }
        log("setup: skipped \(step)")
        next()
    }

    func updateSkip() {
        let show = Step.numbered.contains(step) && (preview || !isDone(step)) && !advancing && !awaitingPopup && !asking
            && Date().timeIntervalSince(stepShownAt) >= Self.skipAfter
        if skipButton.isHidden == show { skipButton.isHidden = !show }
    }

    @objc func secondaryClicked() {
        if step == .done {
            NSWorkspace.shared.activateFileViewerSelecting([dataDir])
            return
        }
        if step == .screen { restartForScreen(); return }
        if step == .browsers {
            setFlag("browsers-skipped")
            next(); return
        }
        if step == .audio {
            FileManager.default.createFile(atPath: dataDir.appendingPathComponent("audio-off").path, contents: nil)
            next()
        }
    }

    /// The first time, ask macOS (that adds the app to the list, switched off); always open the page.
    func openSettings() {
        let asked = "asked-\(step.rawValue)"
        // Accessibility and Screen Recording: the first click only brings up macOS's own pop-up, whose
        // "Open System Settings" button opens the right page with the app already listed. Opening the
        // page ourselves at the same time put the two on top of each other. If no pop-up shows (macOS
        // asks only once per app), the page is opened as usual.
        if !hasFlag(asked) && (step == .accessibility || step == .screen) {
            setFlag(asked)
            copyAppPath()
            // A System Settings window left open from an earlier step would sit behind macOS's pop-up on the
            // wrong page; close it so the pop-up is the only thing showing and its button opens the right page.
            NSRunningApplication.runningApplications(withBundleIdentifier: "com.apple.systempreferences").forEach { $0.terminate() }
            if step == .accessibility {
                let key = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
                _ = AXIsProcessTrustedWithOptions([key: true] as CFDictionary)
            } else {
                _ = CGRequestScreenCaptureAccess()
            }
            awaitingPopup = true
            render()
            let thisStep = step
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { [weak self] in
                guard let self = self, self.step == thisStep else { return }
                if macOSPermissionPopupShowing() { self.waitForPopupToClose(thisStep) }
                else { self.awaitingPopup = false; self.openSettings() }
            }
            return
        }
        if !hasFlag(asked) {
            setFlag(asked)
            switch step {
            case .accessibility:
                let key = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
                _ = AXIsProcessTrustedWithOptions([key: true] as CFDictionary)
            case .screen: _ = CGRequestScreenCaptureAccess()
            default: break
            }
        }
        // Silent, so done every time: puts the app in the list before the page opens, so nobody
        // has to find it with "+".
        if step == .input { addToInputMonitoringList() }
        if step == .screen { addToScreenRecordingList() }
        openedSettingsThisRun = true
        if [.accessibility, .input, .screen].contains(step) { copyAppPath() }
        let pane = step.pane
        DispatchQueue.main.asyncAfter(deadline: .now() + (step == .input || step == .screen ? 0.8 : 0)) {
            if let p = pane, let url = URL(string: p) { openSettingsHere(url) }
        }
        render()
    }

    // MARK: watching

    func poll() {
        renderTracker()
        updateSkip()
        guard !advancing, !preview else { return }
        if step == .done { howLabel.attributedStringValue = doneText(); return }
        if step == .browsers && !asking {
            Perms.browserQueue.async { Perms.refreshBrowsers() }
            render()
        }
        if step == .screen && !Perms.screen() && openedSettingsThisRun && Perms.screenLooksOn() {
            restartForScreen()
            return
        }
        guard step != .welcome, !asking, isDone(step) else { return }
        advancing = true
        var label = step == .audio ? "Microphone allowed" : step == .login ? "On" : "Allowed"
        var wait = 1.2
        // macOS's one-off follow-up prompts: bring them up now, while this window explains them.
        if step == .screen && !hasFlag("screen-test") {
            setFlag("screen-test")
            testScreenshot()
            label = "Allowed. If macOS asks once more about the “private window picker”, choose Allow."
            wait = 6
        }
        if step == .audio && Perms.mic() && !hasFlag("data/audio-off") {
            startAudio()
            setFlag("audio-asked")
            label = "Microphone allowed. If macOS asks about recording system audio, choose Allow."
            wait = 6
        }
        if step == .browsers { label = "Done" }
        setStatus(.ok, label)
        primary.isEnabled = false
        helper.orderOut(nil)
        // Bring the window back in front of System Settings to show the ✓, then move on.
        NSApp.activate(ignoringOtherApps: true)
        window.makeKeyAndOrderFront(nil)
        DispatchQueue.main.asyncAfter(deadline: .now() + wait) { [weak self] in
            self?.primary.isEnabled = true
            self?.next()
        }
    }

    /// The same kind of screenshot the recorder takes (screencapture, as this app's child), so macOS's
    /// "bypass the private window picker" check comes up now rather than at some random moment.
    func testScreenshot() {
        let out = FileManager.default.temporaryDirectory.appendingPathComponent("dr2-test.png")
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/sbin/screencapture")
        p.arguments = ["-x", "-t", "png", "-R", "0,0,40,40", out.path]
        p.terminationHandler = { _ in try? FileManager.default.removeItem(at: out) }
        try? p.run()
    }

    /// Ask macOS for one browser (it shows its "wants to control" box). macOS can only ask while the
    /// browser is running, so open it in the background first if needed.
    func ask(_ b: (name: String, id: String)) {
        asking = true
        render()
        let doAsk = {
            DispatchQueue.global(qos: .userInitiated).async {
                var result = Perms.automation(b.id, ask: true)
                for _ in 0..<20 where result == .notRunning {   // just launched: give it a moment
                    Thread.sleep(forTimeInterval: 0.5)
                    result = Perms.automation(b.id, ask: true)
                }
                log("browser \(b.name): \(result.rawValue)")
                Perms.refreshBrowsers()   // remember it
                DispatchQueue.main.async { [weak self] in
                    self?.asking = false
                    self?.render()
                    self?.poll()
                }
            }
        }
        if NSRunningApplication.runningApplications(withBundleIdentifier: b.id).isEmpty,
           let url = NSWorkspace.shared.urlForApplication(withBundleIdentifier: b.id) {
            let cfg = NSWorkspace.OpenConfiguration()
            cfg.activates = false
            cfg.hides = true
            NSWorkspace.shared.openApplication(at: url, configuration: cfg) { _, _ in doAsk() }
        } else {
            doAsk()
        }
    }

    /// Get "Delegate" into the Input Monitoring list (switched off) so nobody has to find it with "+".
    /// On macOS 26 IOHIDRequestAccess alone may not add it; actually trying to listen to keys does.
    func addToInputMonitoringList() {
        _ = IOHIDRequestAccess(kIOHIDRequestTypeListenEvent)
        _ = CGRequestListenEventAccess()
        let mask = CGEventMask(1 << CGEventType.keyDown.rawValue)
        if let tap = CGEvent.tapCreate(tap: .cgSessionEventTap, place: .headInsertEventTap, options: .listenOnly,
                                       eventsOfInterest: mask, callback: { _, _, e, _ in Unmanaged.passUnretained(e) },
                                       userInfo: nil) {
            CGEvent.tapEnable(tap: tap, enable: false)
            CFMachPortInvalidate(tap)
        }
    }

    /// On macOS 26 CGRequestScreenCaptureAccess may not add the app to the list; asking ScreenCaptureKit
    /// for what's on screen does (it fails without the permission, which is fine).
    func addToScreenRecordingList() {
        SCShareableContent.getExcludingDesktopWindows(false, onScreenWindowsOnly: true) { _, _ in }
    }

    func restartForScreen() {
        advancing = true
        setFlag("screen-checked")
        setStatus(.waiting, "Turned on. Restarting \(appName) to use it…")
        helper.orderOut(nil)
        NSApp.activate(ignoringOtherApps: true)
        window.makeKeyAndOrderFront(nil)
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { [weak self] in self?.relaunch() }
    }

    func otherAppActivated(_ bundleID: String?) {
        guard window.isVisible else { return }
        let permissionStep = [.accessibility, .input, .screen, .login].contains(step)
        if bundleID == "com.apple.systempreferences" {
            inSettings = true
            // Sit beside System Settings, tops lined up, instead of a separate helper on top of it: the
            // steps stay readable while the person works in Settings. (Settings' window can't be moved
            // without permissions we don't have yet, so this window moves.)
            if permissionStep && !isDone(step) {
                window.level = .floating
                // Settings may be on another desktop (or full screen): show this window on every desktop
                // while the person is in Settings, so it's beside Settings wherever that is.
                window.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
                for d in [0.0, 0.4, 1.0, 1.8] {
                    DispatchQueue.main.asyncAfter(deadline: .now() + d) { [weak self] in self?.sitBesideSettings() }
                }
            }
        } else {
            if inSettings && step == .screen && openedSettingsThisRun && !Perms.screen() {
                // Came back from Settings: restart only if the switch looks on (macOS confirms it after
                // a restart); otherwise say it's still off. "I turned it on" restarts by hand.
                inSettings = false
                if Perms.screenLooksOn() { restartForScreen(); return }
                setStatus(.problem, "Not on yet: turn on its switch.")
            }
            inSettings = false
            window.level = .normal
            window.collectionBehavior = [.moveToActiveSpace, .fullScreenAuxiliary]
            if bundleID != agentLabel { helper.orderOut(nil) }
        }
    }

    func sitBesideSettings() {
        guard inSettings, let pid = NSRunningApplication.runningApplications(withBundleIdentifier: "com.apple.systempreferences").first?.processIdentifier,
              let info = (CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]])?
                .first(where: { ($0[kCGWindowOwnerPID as String] as? Int32) == pid && ($0[kCGWindowLayer as String] as? Int) == 0 }),
              let b = info[kCGWindowBounds as String] as? [String: Any],
              let sx = b["X"] as? Double, let sy = b["Y"] as? Double, let sw = b["Width"] as? Double, let sh = b["Height"] as? Double,
              let primary = NSScreen.screens.first else { return }
        // Window-list bounds are top-left based on the primary display; AppKit's are bottom-left.
        let settings = NSRect(x: sx, y: primary.frame.maxY - sy - sh, width: sw, height: sh)
        // Mid-way through a desktop switch the window list reports Settings sliding past; skip those.
        guard let screen = NSScreen.screens.first(where: { $0.frame.insetBy(dx: -2, dy: -2).contains(settings) }) else { return }
        let area = screen.visibleFrame
        let gap: CGFloat = 16
        var f = window.frame
        if settings.maxX + gap + f.width <= area.maxX { f.origin.x = settings.maxX + gap }
        else if settings.minX - gap - f.width >= area.minX { f.origin.x = settings.minX - gap - f.width }
        else { f.origin.x = area.maxX - f.width }
        f.origin.y = min(max(settings.maxY - f.height, area.minY), area.maxY - f.height)
        f.origin.x = min(max(f.origin.x, area.minX), area.maxX - f.width)
        log("beside System Settings: settings \(Int(settings.minX)),\(Int(settings.minY)) \(Int(settings.width))x\(Int(settings.height)) -> window \(Int(f.minX)),\(Int(f.minY))")
        if abs(f.origin.x - window.frame.origin.x) > 1 || abs(f.origin.y - window.frame.origin.y) > 1 {
            window.setFrame(f, display: true, animate: true)
        }
    }
}

// MARK: - System Settings on the person's current desktop

/// System Settings opens wherever its window already is, which may be another desktop (Space): macOS
/// then switches the person there, away from this window. If it's open but has no window on this desktop,
/// quit it first so it opens here.
/// macOS's "would like to …" permission pop-up (shown by universalAccessAuthWarn) is on screen.
func macOSPermissionPopupShowing() -> Bool {
    (CGWindowListCopyWindowInfo([.optionOnScreenOnly], kCGNullWindowID) as? [[String: Any]] ?? []).contains {
        ($0[kCGWindowOwnerName as String] as? String) == "universalAccessAuthWarn"
            && (($0[kCGWindowBounds as String] as? [String: Any])?["Height"] as? Double ?? 0) > 60
    }
}

func openSettingsHere(_ url: URL) {
    let id = "com.apple.systempreferences"
    guard let running = NSRunningApplication.runningApplications(withBundleIdentifier: id).first else {
        NSWorkspace.shared.open(url); return
    }
    let here = (CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
                as? [[String: Any]] ?? [])
        .contains { ($0[kCGWindowOwnerPID as String] as? Int32) == running.processIdentifier && ($0[kCGWindowLayer as String] as? Int) == 0 }
    if here { NSWorkspace.shared.open(url); return }
    // Only reopen it when a real window is sitting on another desktop. Not when it's just starting (macOS's
    // own "Open System Settings" button may have launched it a moment ago) or has no window at all: closing
    // it then makes the page the person was looking at vanish.
    let justStarted = (running.launchDate.map { Date().timeIntervalSince($0) } ?? 99) < 5
    let elsewhere = (CGWindowListCopyWindowInfo([.optionAll, .excludeDesktopElements], kCGNullWindowID)
                     as? [[String: Any]] ?? [])
        .contains { ($0[kCGWindowOwnerPID as String] as? Int32) == running.processIdentifier
            && ($0[kCGWindowLayer as String] as? Int) == 0
            && (($0[kCGWindowBounds as String] as? [String: Any])?["Height"] as? Double ?? 0) > 100 }
    if justStarted || !elsewhere { NSWorkspace.shared.open(url); return }
    log("System Settings is on another desktop: reopening it here")
    running.terminate()
    func openWhenGone(_ tries: Int) {
        if running.isTerminated || tries > 30 { NSWorkspace.shared.open(url); return }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { openWhenGone(tries + 1) }
    }
    openWhenGone(0)
}

// MARK: - the helper beside System Settings

final class HelperPanel: NSPanel {
    let text = NSTextField(wrappingLabelWithString: "")

    init() {
        super.init(contentRect: NSRect(x: 0, y: 0, width: 300, height: 128),
                   styleMask: [.titled, .nonactivatingPanel, .utilityWindow, .hudWindow],
                   backing: .buffered, defer: false)
        title = appName
        level = .floating
        hidesOnDeactivate = false
        isReleasedWhenClosed = false
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        let drag = DragIconView()
        text.font = .systemFont(ofSize: 13)
        text.preferredMaxLayoutWidth = 200
        let row = NSStackView(views: [drag, text])
        row.spacing = 12
        row.alignment = .centerY
        row.edgeInsets = NSEdgeInsets(top: 12, left: 14, bottom: 12, right: 14)
        contentView = row
    }

    func show(for step: Step) {
        if step == .login {
            text.stringValue = "Under “Allow in the Background”, turn on “\(appName)”."
        } else {
            text.stringValue = "Turn on “\(appName)”’s switch, then come back."
        }
        if let screen = NSScreen.main {
            let f = screen.visibleFrame
            setFrameTopLeftPoint(NSPoint(x: f.maxX - frame.width - 20, y: f.maxY - 20))
        }
        orderFrontRegardless()
    }
}

/// The app's icon, draggable like a file in Finder, so it can be dropped into a Settings list.
final class DragIconView: NSImageView, NSDraggingSource {
    init() {
        super.init(frame: NSRect(x: 0, y: 0, width: 64, height: 64))
        image = NSWorkspace.shared.icon(forFile: Bundle.main.bundlePath)
        imageScaling = .scaleProportionallyUpOrDown
        widthAnchor.constraint(equalToConstant: 64).isActive = true
        heightAnchor.constraint(equalToConstant: 64).isActive = true
        toolTip = "Drag into the list in System Settings"
        unregisterDraggedTypes()
    }
    required init?(coder: NSCoder) { fatalError() }

    override func mouseDown(with event: NSEvent) {
        let item = NSDraggingItem(pasteboardWriter: Bundle.main.bundleURL as NSURL)
        item.setDraggingFrame(bounds, contents: image)
        beginDraggingSession(with: [item], event: event, source: self)
    }

    func draggingSession(_ session: NSDraggingSession, sourceOperationMaskFor context: NSDraggingContext) -> NSDragOperation {
        .copy
    }
}
