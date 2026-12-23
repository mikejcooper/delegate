// The pop-ups at the top left: a workflow started (6s), finished or needs you (until you click or close it).
//
// Delegate's board writes one file per moment into ~/.delegate/notices/ (dashboard/scripts/notices.py); each is shown
// and deleted. The current one is in front; past ones you haven't seen are tucked in behind it. Click those, or "Show
// notifications" in the menu bar icon's menu, for the last week's: the newest in front, the rest inset below. The icon
// has a dot while there's one you haven't seen. The window never takes the keyboard: it can't become key. Click a card
// to open the conversation its run is in, hover to keep it. A new one about the same run takes the old one's place. The look is
// the approval card's (mac-dev/spikes/approval-card); the logo and name are the board's (dashboard/topbar.js).

import AppKit
import SwiftUI

struct Notice: Codable {
    let kind: String, key: String, title: String, text: String, url: String, at: Double
    var steps: [String]? = nil
    var chat: String? = nil
    var seconds: Double? { kind == "started" ? 6 : nil }
    var state: String { ["started": "Running", "needs": "Needs you", "failed": "Stopped"][kind] ?? "Finished" }
    var symbol: String { ["started": "arrow.right.circle.fill", "needs": "questionmark.circle.fill", "failed": "exclamationmark.circle.fill"][kind] ?? "checkmark.circle.fill" }
    var color: Color { ["started": .accentColor, "needs": .orange, "failed": .red][kind] ?? .green }
    /// 12:40, Yesterday 21:01, Mon 09:03
    var when: String {
        let d = Date(timeIntervalSince1970: at), f = DateFormatter()
        f.dateStyle = .none; f.timeStyle = .short
        let t = f.string(from: d)
        if Calendar.current.isDateInToday(d) { return t }
        if Calendar.current.isDateInYesterday(d) { return "Yesterday \(t)" }
        f.dateFormat = "EEE"
        return "\(f.string(from: d)) \(t)"
    }
    /// Only ever a page of a board on this Mac.
    var page: URL? {
        guard let u = URL(string: url), u.scheme == "http", u.host == "127.0.0.1" else { return nil }
        return u
    }
    /// The Claude app's own link to the conversation the run is in; nil when it ran elsewhere.
    var conversation: URL? {
        guard let c = chat, c.range(of: "^local_[A-Za-z0-9-]{1,64}$", options: .regularExpression) != nil else { return nil }
        return URL(string: "claude://claude.ai/epitaxy/\(c)")
    }
}

final class NoticePanel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

final class NoticeHost<V: View>: NSHostingView<V> {
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
}

/// The time a pop-up has left; nil: it stays.
final class NoticeClock: ObservableObject {
    @Published var left: Double?
    init(_ s: Double?) { left = s }
}

struct NoticeGlass: ViewModifier {
    var corner: CGFloat = 22
    func body(content: Content) -> some View {
        if #available(macOS 26.0, *) {
            content.background { Color.clear.glassEffect(.regular, in: .rect(cornerRadius: corner)) }   // behind, so colors stay true
        } else {
            content.background(.regularMaterial, in: RoundedRectangle(cornerRadius: corner))
                .overlay(RoundedRectangle(cornerRadius: corner).strokeBorder(Color.primary.opacity(0.12)))
        }
    }
}

/// The workflow's steps as dots on a line: done ones ticked, the one it's on pulsing, the rest open.
struct NoticeRoute: View {
    let steps: [String], needs: Bool
    @Environment(\.accessibilityReduceMotion) private var still
    @State private var pulse = false
    var body: some View {
        HStack(spacing: 0) {
            ForEach(Array(steps.enumerated()), id: \.offset) { i, s in
                if i > 0 {
                    Rectangle().fill(steps[i - 1] == "done" && s != "next" ? Color.accentColor : Color.secondary.opacity(0.3)).frame(height: 2)
                }
                dot(s)
            }
        }
        .frame(height: 22)
        .onAppear { if !still { withAnimation(.easeInOut(duration: 1.1).repeatForever(autoreverses: true)) { pulse = true } } }
        .accessibilityElement().accessibilityLabel("\(steps.filter { $0 == "done" }.count) of \(steps.count) steps done")
    }
    @ViewBuilder func dot(_ s: String) -> some View {
        switch s {
        case "done":
            Circle().fill(Color.accentColor).frame(width: 14, height: 14)
                .overlay(Image(systemName: "checkmark").font(.system(size: 7, weight: .bold)).foregroundStyle(.white))
        case "now":
            let c = needs ? Color.orange : Color.accentColor
            ZStack {
                Circle().stroke(c.opacity(0.3), lineWidth: 4).frame(width: 18, height: 18).scaleEffect(pulse ? 1.12 : 0.9)
                Circle().fill(c).frame(width: 15, height: 15)
                if needs { Image(systemName: "hand.raised.fill").font(.system(size: 7.5, weight: .bold)).foregroundStyle(.white) }
                else { Circle().fill(.white).frame(width: 5, height: 5) }
            }
            .frame(width: 22)
        default:
            Circle().strokeBorder(Color.secondary.opacity(0.45), lineWidth: 1.5).frame(width: 12, height: 12)
        }
    }
}

/// Delegate's logo, two things in and one result: topbar.js's, on the same 24-point grid.
struct DelegateLogo: Shape {
    func path(in r: CGRect) -> Path {
        var p = Path()
        for (x, y) in [(5.0, 6.0), (5, 18), (19, 12)] { p.addEllipse(in: CGRect(x: x - 2, y: y - 2, width: 4, height: 4)) }
        for y in [6.0, 18] {
            p.move(to: CGPoint(x: 7, y: y))
            p.addArc(tangent1End: CGPoint(x: 13, y: y), tangent2End: CGPoint(x: 13, y: 12), radius: 3)
            p.addArc(tangent1End: CGPoint(x: 13, y: 12), tangent2End: CGPoint(x: 17, y: 12), radius: 3)
            p.addLine(to: CGPoint(x: 17, y: 12))
        }
        return p.applying(CGAffineTransform(scaleX: r.width / 24, y: r.height / 24)).offsetBy(dx: r.minX, dy: r.minY)
    }
}

/// The main button, blue by itself: the system's own turns gray in a window that never takes focus.
struct NoticeButton: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(.system(size: 12, weight: .medium)).foregroundStyle(.white)
            .padding(.horizontal, 11).padding(.vertical, 4)
            .background(RoundedRectangle(cornerRadius: 7).fill(Color.accentColor.opacity(configuration.isPressed ? 0.75 : 1)))
    }
}

struct NoticeView: View {
    let n: Notice
    @ObservedObject var clock: NoticeClock
    var past = false                     // in the list: says when, and has no ✕ or countdown
    let open: () -> Void, close: () -> Void, hover: (Bool) -> Void
    @State private var over = false
    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            HStack(spacing: 10) {
                RoundedRectangle(cornerRadius: 8).fill(Color.accentColor.gradient).frame(width: 32, height: 32)
                    .overlay(DelegateLogo().stroke(.white, style: StrokeStyle(lineWidth: 1.7, lineCap: .round, lineJoin: .round)).frame(width: 20, height: 20))
                VStack(alignment: .leading, spacing: 1) {
                    HStack(spacing: 5) {
                        Text("Delegate").fontWeight(.semibold).foregroundStyle(.primary)
                        Text("·").foregroundStyle(.tertiary)
                        Text(n.state).foregroundStyle(n.kind == "needs" || n.kind == "failed" ? AnyShapeStyle(n.color) : AnyShapeStyle(.secondary))
                    }
                    .font(.system(size: 11, weight: .medium)).foregroundStyle(.secondary)
                    Text(n.title).font(.system(size: 14, weight: .semibold)).lineLimit(1)
                }
                Spacer(minLength: 0)
                if past { Text(n.when).font(.system(size: 11)).foregroundStyle(.secondary) }
                else { Button(action: close) {
                    Image(systemName: "xmark").font(.system(size: 10, weight: .semibold)).foregroundStyle(.secondary)
                        .frame(width: 22, height: 22).contentShape(Rectangle())
                }
                .buttonStyle(.plain).help("Close").accessibilityLabel("Close")
                .opacity(over || n.seconds == nil ? 1 : 0) }
            }
            if let s = n.steps, s.count > 1 { NoticeRoute(steps: s, needs: n.kind == "needs") }
            HStack(alignment: .center, spacing: 8) {
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Image(systemName: n.symbol).foregroundStyle(n.color)
                    Text(n.text).lineLimit(2).fixedSize(horizontal: false, vertical: true)
                }
                .font(.system(size: 12, weight: n.kind == "needs" ? .semibold : .regular))
                .frame(maxWidth: .infinity, alignment: .leading)
                Button(n.kind == "needs" ? "Review" : "Open", action: open).buttonStyle(NoticeButton()).fixedSize()
            }
            if !past, let all = n.seconds {
                GeometryReader { g in
                    Capsule().fill(Color.primary.opacity(0.08)).overlay(alignment: .leading) {
                        Capsule().fill(Color.accentColor.opacity(0.5)).frame(width: g.size.width * max(0, (clock.left ?? 0) / all))
                            .animation(.linear(duration: 0.5), value: clock.left)
                    }
                }
                .frame(height: 3).accessibilityHidden(true)
            }
        }
        .padding(14)
        .frame(width: 340)
        .modifier(NoticeGlass())
        .contentShape(Rectangle())
        .onTapGesture(perform: open)
        .onHover { over = $0; hover($0) }
    }
}

/// One of the past ones: smaller, inset and faded until the mouse is on it.
struct PastCard: View {
    let n: Notice, new: Bool
    let open: () -> Void
    @State private var over = false
    var body: some View {
        Button(action: open) {
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 6) {
                    if new { Circle().fill(Color.accentColor).frame(width: 7, height: 7).accessibilityLabel("New") }
                    Text(n.title).font(.system(size: 13, weight: .semibold)).lineLimit(1)
                    Spacer(minLength: 8)
                    Text(n.when).font(.system(size: 11)).foregroundStyle(.secondary)
                }
                HStack(alignment: .firstTextBaseline, spacing: 6) {
                    Image(systemName: n.symbol).foregroundStyle(n.color).accessibilityLabel(n.state)
                    Text(n.text).lineLimit(1)
                }
                .font(.system(size: 12))
            }
            .padding(.horizontal, 14).padding(.vertical, 10)
            .frame(maxWidth: .infinity, minHeight: 58, alignment: .leading)
            .modifier(NoticeGlass(corner: 18))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain).help(n.text)
        .opacity(over ? 1 : 0.72)
        .padding(.horizontal, over ? 6 : 14)
        .animation(.easeOut(duration: 0.15), value: over)
        .onHover { over = $0 }
    }
}

/// The edges of the unseen ones, under the current one.
struct TuckedEdges: View {
    let count: Int, open: () -> Void
    var body: some View {
        Button(action: open) {
            VStack(spacing: 0) {
                ForEach(1...min(count, 2), id: \.self) { i in
                    UnevenRoundedRectangle(bottomLeadingRadius: 14, bottomTrailingRadius: 14)
                        .fill(.regularMaterial)
                        .overlay(UnevenRoundedRectangle(bottomLeadingRadius: 14, bottomTrailingRadius: 14).strokeBorder(Color.primary.opacity(0.1)))
                        .frame(height: 11).padding(.horizontal, CGFloat(i) * 16)
                        .opacity(i == 1 ? 0.9 : 0.6)
                }
            }
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain).help("Show \(count) more").accessibilityLabel("Show \(count) more")
    }
}

final class Notices {
    static let pad: CGFloat = 8          // clear margin around the cards, for their shadow
    static let old = 300.0               // one written this long ago (the app was closed) is no longer news
    static let week = 7 * 86400.0, most = 50

    struct Past: Codable { let n: Notice; var seen: Bool }

    private var folder: URL!
    private(set) var past: [Past] = []       // newest first, one per run; never "started"
    private(set) var front: Notice?          // the current one
    private(set) var listing = false         // the past ones are open
    private var waiting: [Notice] = []       // their turn comes when the current one's time is up
    private var asking: [Notice] = []        // not closed yet: every "needs you", else the newest finished one. Back in front whenever nothing else is
    private var new: Set<String> = []        // unseen when the list was opened
    private var clock = NoticeClock(nil), over = false, last = Date()
    private var panel: NoticePanel?, host: NoticeHost<AnyView>?, clicks: Any?, visible = false
    var changed: () -> Void = {}

    var unseen: Int { past.filter { !$0.seen && $0.n.key != front?.key }.count }
    private var store: URL { folder.appendingPathComponent("past.list") }

    func start(_ dir: URL) {
        folder = dir
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        past = (try? Data(contentsOf: store)).flatMap { try? JSONDecoder().decode([Past].self, from: $0) } ?? []
        trim()
        let t = Timer(timeInterval: 0.5, repeats: true) { [weak self] _ in self?.tick() }
        RunLoop.main.add(t, forMode: .common)
        changed()
    }

    // MARK: what comes in

    private func tick() {
        let gone = min(Date().timeIntervalSince(last), 1)
        last = Date()
        let before = front
        let came = read()
        if !listing {
            if !over, let left = clock.left {
                clock.left = min(left - gone, waiting.isEmpty ? .infinity : 4)     // others wait: don't hold them up
                if left - gone <= 0 { front = nil }
            }
            if front == nil || front?.seconds == nil, !waiting.isEmpty { bring(waiting.removeFirst()) }
            if front == nil, let n = asking.first { bring(n) }
        }
        if came || front?.key != before?.key || front?.kind != before?.kind || front?.at != before?.at { update() }
    }

    private func bring(_ n: Notice) {
        front = n; over = false
        // one that finished doesn't stand in front of one that needs you for good
        clock = NoticeClock(n.kind != "needs" && asking.contains { $0.kind == "needs" } ? n.seconds ?? 10 : n.seconds)
    }

    /// Takes in what the board wrote; true when there was something.
    private func read() -> Bool {
        let files = ((try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)) ?? [])
            .filter { $0.pathExtension == "json" }
        guard !files.isEmpty else { return false }
        var got: [Notice] = []
        for f in files {
            let n = (try? Data(contentsOf: f)).flatMap { try? JSONDecoder().decode(Notice.self, from: $0) }
            try? FileManager.default.removeItem(at: f)
            if let n, Date().timeIntervalSince1970 - n.at < Self.old { got.append(n) }
        }
        for n in got.sorted(by: { $0.at < $1.at }) { take(n) }
        if !got.isEmpty { save() }
        return !got.isEmpty
    }

    private func take(_ n: Notice) {
        past.removeAll { $0.n.key == n.key }
        waiting.removeAll { $0.key == n.key }
        asking.removeAll { $0.key == n.key }
        if front?.key == n.key { front = nil; clock = NoticeClock(nil) }
        if n.kind != "started" { past.insert(Past(n: n, seen: listing), at: 0); trim() }
        if listing { new.insert(n.key); return }
        if n.kind != "started" {
            asking.removeAll { $0.kind != "needs" }     // older finished ones are tucked in behind
            if n.kind == "needs" || asking.isEmpty { asking.insert(n, at: 0) }
        }
        waiting.append(n)
    }

    private func trim() {
        let from = Date().timeIntervalSince1970 - Self.week
        past = Array(past.filter { $0.n.at > from }.prefix(Self.most))
    }

    private func save() {
        guard let d = try? JSONEncoder().encode(past) else { return }
        try? d.write(to: store, options: .atomic)
    }

    // MARK: what you do

    /// Seen: clicked, which opens its run's conversation in the Claude app (its page, when it has none), or closed by hand.
    func done(_ n: Notice, open: Bool) {
        let chat = n.conversation.flatMap { NSWorkspace.shared.urlForApplication(toOpen: $0) == nil ? nil : $0 }
        if open, let u = chat ?? n.page {
            NSWorkspace.shared.open(u)
            if u == chat { jump(n) }
        }
        if let i = past.firstIndex(where: { $0.n.key == n.key }) { past[i].seen = true }
        asking.removeAll { $0.key == n.key }
        if front?.key == n.key { front = nil; clock = NoticeClock(nil) }
        save()
        if listing { list(false) } else { update() }
    }

    /// Tells the board, so its page beside that chat (if one is open) goes to the run. Nothing depends on it.
    private func jump(_ n: Notice) {
        guard let p = n.page, let port = p.port, let u = URL(string: "http://127.0.0.1:\(port)/jump"), let chat = n.chat else { return }
        var r = URLRequest(url: u, timeoutInterval: 3)
        r.httpMethod = "POST"
        r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        r.setValue("http://127.0.0.1:\(port)", forHTTPHeaderField: "Origin")
        r.httpBody = try? JSONEncoder().encode(["chat": chat, "to": p.path + (p.query.map { "?" + $0 } ?? "")])
        URLSession.shared.dataTask(with: r) { _, a, e in
            let code = (a as? HTTPURLResponse)?.statusCode ?? 0
            if code != 200 { NSLog("Delegate: the board didn't take the click (\(e?.localizedDescription ?? "\(code)"))") }
        }.resume()
    }

    /// Opens or closes the past ones. Opening them is seeing them.
    func list(_ on: Bool) {
        trim()
        listing = on && !past.isEmpty
        if listing {
            new = Set(past.filter { !$0.seen }.map { $0.n.key })
            for i in past.indices { past[i].seen = true }
            front = nil; clock = NoticeClock(nil); waiting = []; asking = []; over = false
            save()
            if clicks == nil {   // a click anywhere else closes them
                clicks = NSEvent.addGlobalMonitorForEvents(matching: [.leftMouseDown, .rightMouseDown]) { [weak self] _ in self?.list(false) }
            }
        } else if let c = clicks { NSEvent.removeMonitor(c); clicks = nil }
        update()
    }

    // MARK: the window

    @ViewBuilder func cards() -> some View {
        if listing {
            VStack(spacing: 8) {
                ForEach(Array(past.enumerated()), id: \.element.n.key) { i, p in
                    let open = { [weak self] in _ = self?.done(p.n, open: true) }
                    if i == 0 { NoticeView(n: p.n, clock: NoticeClock(nil), past: true, open: open, close: {}, hover: { _ in }) }
                    else { PastCard(n: p.n, new: self.new.contains(p.n.key), open: open) }
                }
            }
            .frame(width: 340).padding(Self.pad)
        } else if let n = front {
            VStack(spacing: 0) {
                NoticeView(n: n, clock: clock,
                           open: { [weak self] in self?.done(n, open: true) },
                           close: { [weak self] in self?.done(n, open: false) },
                           hover: { [weak self] in self?.over = $0 })
                    .id(n.key + n.kind)
                if unseen > 0 { TuckedEdges(count: unseen) { [weak self] in self?.list(true) } }
            }
            .frame(width: 340).padding(Self.pad)
        }
    }

    private func update() {
        changed()
        guard let screen = NSScreen.main ?? NSScreen.screens.first else { return }
        let v = screen.visibleFrame
        guard listing || front != nil else { return hide() }
        let p = panel ?? make()
        var size = NSHostingView(rootView: cards()).fittingSize
        let most = v.height - 8
        if size.height > most {
            size.height = most
            host?.rootView = AnyView(ScrollView(showsIndicators: false) { cards() }.frame(width: size.width, height: most))
        } else {
            host?.rootView = AnyView(cards().frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading))
        }
        let end = NSRect(x: v.minX + 4, y: v.maxY - 4 + Self.pad - size.height, width: size.width, height: size.height)
        if visible { p.setFrame(end, display: true); p.alphaValue = 1; return }
        visible = true
        let still = NSWorkspace.shared.accessibilityDisplayShouldReduceMotion
        p.setFrame(still ? end : end.offsetBy(dx: -end.width - 4, dy: 0), display: true)
        p.alphaValue = 0
        p.orderFrontRegardless()
        NSAnimationContext.runAnimationGroup { c in     // in from the edge, with a small settle
            c.duration = 0.45
            c.timingFunction = CAMediaTimingFunction(controlPoints: 0.3, 1.25, 0.6, 1)
            p.animator().setFrame(end, display: true)
            p.animator().alphaValue = 1
        }
    }

    private func make() -> NoticePanel {
        let p = NoticePanel(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        p.isReleasedWhenClosed = false
        p.isOpaque = false; p.backgroundColor = .clear; p.hasShadow = false
        p.level = .statusBar
        p.hidesOnDeactivate = false
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
        let h = NoticeHost(rootView: AnyView(EmptyView()))
        h.sizingOptions = []     // the window's size is set here, not by the view
        p.contentView = h
        panel = p; host = h
        return p
    }

    private func hide() {
        guard visible, let p = panel else { return }
        visible = false
        NSAnimationContext.runAnimationGroup({ c in
            c.duration = 0.25
            p.animator().alphaValue = 0
        }, completionHandler: { [weak self] in
            guard let self, !self.visible else { return }
            p.orderOut(nil)
            self.host?.rootView = AnyView(EmptyView())
        })
    }
}
