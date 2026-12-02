import AppKit

// A picture of what to do on each setup step: small drawn copies of the macOS pop-up and the
// System Settings switch the person will see, with the thing to click highlighted and the switch
// animating on. Drawn (not screenshots) so it matches light/dark mode and any macOS version.

enum GuideCard {
    case button(String)                         // a button in this window, e.g. "Continue"
    case popup(title: String, choose: String, other: String, chooseOnRight: Bool)   // macOS's own box
    case toggle(pane: String)                   // System Settings list with this app's switch
    case later                                  // "Quit & Reopen" box: choose Later
}

struct GuideStep {
    let card: GuideCard
    let caption: String
}

final class GuideView: NSView {
    var steps: [GuideStep] = [] { didSet { isHidden = steps.isEmpty; invalidateIntrinsicContentSize(); needsDisplay = true } }
    private var phase = false
    private var timer: Timer?

    static let cardH: CGFloat = 112
    static let captionH: CGFloat = 36

    override init(frame: NSRect) {
        super.init(frame: frame)
        timer = Timer.scheduledTimer(withTimeInterval: 1.1, repeats: true) { [weak self] _ in
            guard let self = self, !self.isHidden, self.window?.isVisible == true else { return }
            self.phase.toggle(); self.needsDisplay = true
        }
    }
    required init?(coder: NSCoder) { fatalError() }
    deinit { timer?.invalidate() }

    override var isFlipped: Bool { true }
    override var intrinsicContentSize: NSSize { NSSize(width: 560, height: steps.isEmpty ? 0 : Self.cardH + 8 + Self.captionH) }

    override func draw(_ dirty: NSRect) {
        guard !steps.isEmpty else { return }
        let gap: CGFloat = 14
        let n = CGFloat(steps.count)
        let w = min(210, (bounds.width - gap * (n - 1)) / n)
        let start = (bounds.width - (w * n + gap * (n - 1))) / 2   // centred
        for (i, s) in steps.enumerated() {
            let x = start + CGFloat(i) * (w + gap)
            let card = NSRect(x: x, y: 0, width: w, height: Self.cardH)
            drawCardBackground(card)
            switch s.card {
            case .button(let t): drawOurButton(card, t)
            case .popup(let title, let choose, let other, let right): drawPopup(card, title: title, choose: choose, other: other, chooseOnRight: right)
            case .toggle(let pane): drawToggle(card, pane: pane)
            case .later: drawPopup(card, title: "Quit & Reopen?", choose: "Later", other: "Quit & Reopen", chooseOnRight: false)
            }
            // number badge
            let badge = NSRect(x: card.minX + 8, y: card.minY + 8, width: 18, height: 18)
            NSColor.controlAccentColor.setFill()
            NSBezierPath(ovalIn: badge).fill()
            text("\(i + 1)", in: badge.offsetBy(dx: 0, dy: 1.5), size: 11, weight: .bold, color: .white, align: .center)
            // caption
            text(s.caption, in: NSRect(x: x, y: card.maxY + 7, width: w, height: Self.captionH),
                 size: 12, weight: .regular, color: .secondaryLabelColor, align: .center)
            // arrow to the next card
            if i < steps.count - 1 {
                text("›", in: NSRect(x: card.maxX, y: card.midY - 12, width: gap, height: 22),
                     size: 18, weight: .semibold, color: .tertiaryLabelColor, align: .center)
            }
        }
    }

    // MARK: pieces

    private func drawCardBackground(_ r: NSRect) {
        let p = NSBezierPath(roundedRect: r, xRadius: 10, yRadius: 10)
        NSColor.quaternaryLabelColor.withAlphaComponent(0.12).setFill()
        p.fill()
        NSColor.separatorColor.setStroke()
        p.lineWidth = 0.5
        p.stroke()
    }

    /// The thing to click: accent ring that pulses.
    private func highlight(_ r: NSRect, radius: CGFloat = 6) {
        let ring = NSBezierPath(roundedRect: r.insetBy(dx: -3, dy: -3), xRadius: radius + 3, yRadius: radius + 3)
        NSColor.controlAccentColor.withAlphaComponent(phase ? 0.9 : 0.35).setStroke()
        ring.lineWidth = 2.5
        ring.stroke()
    }

    private func pill(_ r: NSRect, _ title: String, filled: Bool, size: CGFloat = 10) {
        let p = NSBezierPath(roundedRect: r, xRadius: 5, yRadius: 5)
        (filled ? NSColor.controlAccentColor : NSColor.controlBackgroundColor).setFill()
        p.fill()
        if !filled { NSColor.separatorColor.setStroke(); p.lineWidth = 0.5; p.stroke() }
        text(title, in: r.offsetBy(dx: 0, dy: (r.height - size - 4) / 2), size: size, weight: .medium,
             color: filled ? .white : .labelColor, align: .center)
    }

    private func drawOurButton(_ c: NSRect, _ title: String) {
        let bw = min(c.width - 28, CGFloat(title.count) * 7 + 24)
        let b = NSRect(x: c.midX - bw / 2, y: c.midY - 9, width: bw, height: 26)
        pill(b, title, filled: true, size: 11)
        highlight(b)
    }

    private func drawPopup(_ c: NSRect, title: String, choose: String, other: String, chooseOnRight: Bool) {
        let box = NSRect(x: c.minX + 14, y: c.minY + 14, width: c.width - 28, height: c.height - 24)
        let p = NSBezierPath(roundedRect: box, xRadius: 8, yRadius: 8)
        NSColor.windowBackgroundColor.setFill(); p.fill()
        NSColor.separatorColor.setStroke(); p.lineWidth = 0.5; p.stroke()
        // lock + text lines
        if let lock = NSImage(systemSymbolName: "lock.fill", accessibilityDescription: nil)?
            .withSymbolConfiguration(NSImage.SymbolConfiguration(pointSize: 13, weight: .regular)
                .applying(NSImage.SymbolConfiguration(paletteColors: [.systemOrange]))) {
            lock.draw(in: NSRect(x: box.minX + 10, y: box.minY + 10, width: 13, height: 16))
        }
        text(title, in: NSRect(x: box.minX + 30, y: box.minY + 8, width: box.width - 36, height: 38),
             size: 9.5, weight: .semibold, color: .labelColor, align: .left)
        // buttons: the one to choose is on the left, highlighted
        let bw = (box.width - 26) / 2
        let right = NSRect(x: box.maxX - 8 - bw, y: box.maxY - 26, width: bw, height: 18)
        let left = NSRect(x: right.minX - 8 - bw, y: right.minY, width: bw, height: 18)
        let pick = chooseOnRight ? right : left
        pill(chooseOnRight ? left : right, short(other), filled: false, size: 8.5)
        pill(pick, short(choose), filled: false, size: 8.5)
        highlight(pick, radius: 5)
    }

    private func short(_ s: String) -> String { s == "Open System Settings" ? "Open Settings" : s }

    private func drawToggle(_ c: NSRect, pane: String) {
        let list = NSRect(x: c.minX + 14, y: c.minY + 12, width: c.width - 28, height: c.height - 22)
        let p = NSBezierPath(roundedRect: list, xRadius: 7, yRadius: 7)
        NSColor.windowBackgroundColor.setFill(); p.fill()
        NSColor.separatorColor.setStroke(); p.lineWidth = 0.5; p.stroke()
        text(pane, in: NSRect(x: list.minX + 26, y: list.minY + 5, width: list.width - 30, height: 14),
             size: 8.5, weight: .semibold, color: .secondaryLabelColor, align: .left)
        let rowH: CGFloat = 20
        for i in 0..<3 {
            let row = NSRect(x: list.minX + 6, y: list.minY + 22 + CGFloat(i) * rowH, width: list.width - 12, height: rowH - 2)
            let ours = i == 1
            if ours {
                NSColor.controlAccentColor.withAlphaComponent(0.10).setFill()
                NSBezierPath(roundedRect: row, xRadius: 4, yRadius: 4).fill()
            }
            // app icon
            let iconR = NSRect(x: row.minX + 4, y: row.midY - 6, width: 12, height: 12)
            (ours ? NSColor.systemRed : NSColor.tertiaryLabelColor.withAlphaComponent(0.4)).setFill()
            NSBezierPath(ovalIn: iconR).fill()
            if ours {
                NSColor.white.setFill(); NSBezierPath(ovalIn: iconR.insetBy(dx: 3.5, dy: 3.5)).fill()
                text(appName, in: NSRect(x: iconR.maxX + 6, y: row.minY + 3, width: row.width - 60, height: 13),
                     size: 9.5, weight: .medium, color: .labelColor, align: .left)
            } else {
                NSColor.tertiaryLabelColor.withAlphaComponent(0.35).setFill()
                NSBezierPath(roundedRect: NSRect(x: iconR.maxX + 6, y: row.midY - 2, width: 46 + CGFloat(i) * 8, height: 4), xRadius: 2, yRadius: 2).fill()
            }
            // switch
            let sw = NSRect(x: row.maxX - 28, y: row.midY - 6, width: 24, height: 12)
            let on = ours ? phase : (i == 0)
            (on ? NSColor.controlAccentColor : NSColor.tertiaryLabelColor.withAlphaComponent(0.4)).setFill()
            NSBezierPath(roundedRect: sw, xRadius: 6, yRadius: 6).fill()
            NSColor.white.setFill()
            NSBezierPath(ovalIn: NSRect(x: on ? sw.maxX - 11 : sw.minX + 1, y: sw.minY + 1, width: 10, height: 10)).fill()
            if ours { highlight(sw, radius: 6) }
        }
    }

    private func text(_ s: String, in r: NSRect, size: CGFloat, weight: NSFont.Weight, color: NSColor, align: NSTextAlignment) {
        let para = NSMutableParagraphStyle()
        para.alignment = align
        para.lineBreakMode = .byWordWrapping
        (s as NSString).draw(with: r, options: [.usesLineFragmentOrigin, .truncatesLastVisibleLine], attributes: [
            .font: NSFont.systemFont(ofSize: size, weight: weight), .foregroundColor: color, .paragraphStyle: para])
    }
}
