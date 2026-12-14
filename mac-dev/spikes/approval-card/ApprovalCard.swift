// Prototype: a translucent decision card at the top left that you can push back to a small tab at the screen edge.
// Usage: approval-card <spec.json> <lifetime seconds> [tuck-after seconds, default 30]
// - Push it left (drag, or a two-finger swipe left) and it tucks away, leaving a small tab on the edge; click the tab
//   (or drag it right) to bring it back.
// - Left alone for 30s while you're using the computer, it tucks itself. While you're away it stays open, so it's
//   there when you come back.
// - The ✕ (on hover, on the card or the tab) closes it.
// Prints one line per change ("shown", "tucked:pushed", "tucked:auto"), then the choice ("send", "edit", "later",
// "dismissed") or "timeout" when its lifetime ends, and exits.
import AppKit
import Combine
import SwiftUI

struct Step: Decodable { let label: String; let state: String }
struct Choice: Decodable { let key: String; let label: String; let style: String? }
struct Spec: Decodable {
    let workflow: String; let caseName: String; let kind: String; let learned: String
    let steps: [Step]; let question: String; let draftTo: String; let draft: String
    let facts: [String]; let choices: [Choice]; let note: String?
}

let args = CommandLine.arguments
let spec = try! JSONDecoder().decode(Spec.self, from: Data(contentsOf: URL(fileURLWithPath: args[1])))
let lifetime = args.count > 2 ? Double(args[2]) ?? 120 : 120
let tuckAfter = args.count > 3 ? Double(args[3]) ?? 30 : 30
let activeWithin = 5.0          // you count as active when you've typed, clicked or moved in the last 5 seconds
let tabWidth: CGFloat = 34      // what stays on screen when tucked
let pad: CGFloat = 8            // transparent margin around the card, for its shadow

func say(_ s: String) { print(s); fflush(stdout) }
func finish(_ s: String) { say(s); NSApp.terminate(nil) }
func secondsSinceYouLastDidAnything() -> Double {
    CGEventSource.secondsSinceLastEventType(.combinedSessionState, eventType: CGEventType(rawValue: ~0)!)
}

final class Controller: ObservableObject {
    @Published var tucked = false
    @Published var hover = false
    @Published var dragX: CGFloat = 0           // how far it's being pulled while you drag
    @Published var activeLeft = tuckAfter        // seconds of your activity left before it tucks itself
    var move: ((Bool, String) -> Void)!          // (tuck?, why)
    func tuck(_ why: String) { if !tucked { move(true, why) } }
    func show() { if tucked { move(false, "shown") } }
}
let ctl = Controller()

final class Panel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}
final class Host<V: View>: NSHostingView<V> {
    var swipe: CGFloat = 0
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    // a two-finger swipe left tucks it, right brings it back
    override func scrollWheel(with e: NSEvent) {
        guard abs(e.scrollingDeltaX) > abs(e.scrollingDeltaY) else { return super.scrollWheel(with: e) }
        let finger = e.isDirectionInvertedFromDevice ? e.scrollingDeltaX : -e.scrollingDeltaX
        if e.phase == .began { swipe = 0 }
        swipe += finger
        if swipe < -50 { ctl.tuck("tucked:pushed"); swipe = 0 }
        if swipe > 50 { ctl.show(); swipe = 0 }
    }
}

struct Glass: ViewModifier {
    var radius: CGFloat = 24
    func body(content: Content) -> some View {
        if #available(macOS 26.0, *) {
            content.glassEffect(.regular, in: .rect(cornerRadius: radius))
        } else {
            content.background(VisualEffect().clipShape(RoundedRectangle(cornerRadius: radius)))
        }
    }
}
struct VisualEffect: NSViewRepresentable {
    func makeNSView(context: Context) -> NSVisualEffectView {
        let v = NSVisualEffectView(); v.material = .popover; v.blendingMode = .behindWindow; v.state = .active; return v
    }
    func updateNSView(_ v: NSVisualEffectView, context: Context) {}
}

struct Route: View {
    let steps: [Step]
    @State private var pulse = false
    var body: some View {
        HStack(alignment: .top, spacing: 0) {
            ForEach(Array(steps.enumerated()), id: \.offset) { i, s in
                VStack(spacing: 5) {
                    ZStack {
                        HStack(spacing: 0) {
                            Rectangle().fill(i == 0 ? .clear : line(steps[i - 1])).frame(height: 2)
                            Rectangle().fill(i == steps.count - 1 ? .clear : line(s)).frame(height: 2)
                        }
                        dot(s)
                    }.frame(height: 26)
                    Text(s.label)
                        .font(.system(size: 9.5, weight: s.state == "now" ? .semibold : .regular))
                        .foregroundStyle(s.state == "next" ? .secondary : .primary)
                        .multilineTextAlignment(.center).lineLimit(2).fixedSize(horizontal: false, vertical: true)
                }.frame(maxWidth: .infinity)
            }
        }
        .onAppear { withAnimation(.easeInOut(duration: 1.1).repeatForever(autoreverses: true)) { pulse = true } }
    }
    func line(_ a: Step) -> Color { a.state == "done" ? Color.accentColor : Color.secondary.opacity(0.3) }
    @ViewBuilder func dot(_ s: Step) -> some View {
        switch s.state {
        case "done":
            Circle().fill(Color.accentColor).frame(width: 16, height: 16)
                .overlay(Image(systemName: "checkmark").font(.system(size: 8, weight: .bold)).foregroundStyle(.white))
        case "now":
            NowDot(pulse: pulse, size: 20)
        default:
            Circle().strokeBorder(Color.secondary.opacity(0.45), lineWidth: 1.5).frame(width: 14, height: 14)
        }
    }
}
struct NowDot: View {
    let pulse: Bool; let size: CGFloat
    var body: some View {
        ZStack {
            Circle().stroke(Color.orange.opacity(0.35), lineWidth: 6).frame(width: size + 4, height: size + 4).scaleEffect(pulse ? 1.15 : 0.9)
            Circle().fill(Color.orange).frame(width: size, height: size)
            Image(systemName: "hand.raised.fill").font(.system(size: size * 0.45, weight: .bold)).foregroundStyle(.white)
        }
    }
}

struct CloseButton: View {
    var body: some View {
        Button { finish("dismissed") } label: {
            Image(systemName: "xmark.circle.fill").font(.system(size: 17)).symbolRenderingMode(.hierarchical)
        }.buttonStyle(.plain).help("Close")
    }
}

// The card itself, as before.
struct CardBody: View {
    @ObservedObject var c: Controller
    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 10) {
                ZStack {
                    RoundedRectangle(cornerRadius: 8).fill(Color.accentColor.gradient)
                    Image(systemName: "point.3.connected.trianglepath.dotted").foregroundStyle(.white).font(.system(size: 14, weight: .semibold))
                }.frame(width: 32, height: 32)
                VStack(alignment: .leading, spacing: 1) {
                    HStack(spacing: 6) {
                        Text(spec.workflow).font(.system(size: 11, weight: .medium)).foregroundStyle(.secondary)
                        Text("·").foregroundStyle(.tertiary)
                        Text(spec.kind).font(.system(size: 11)).foregroundStyle(.secondary)
                        Spacer()
                        Button { c.tuck("tucked:pushed") } label: {
                            Image(systemName: "chevron.left.2").font(.system(size: 10, weight: .semibold)).foregroundStyle(.secondary)
                        }.buttonStyle(.plain).help("Tuck it away")
                    }
                    Text(spec.caseName).font(.system(size: 14, weight: .semibold))
                }
            }
            Route(steps: spec.steps).padding(.horizontal, -2)
            VStack(alignment: .leading, spacing: 6) {
                Label { Text(spec.question).font(.system(size: 13, weight: .semibold)) }
                    icon: { Image(systemName: "questionmark.circle.fill").foregroundStyle(.orange) }
                HStack(spacing: 10) {
                    ForEach(spec.facts, id: \.self) { f in
                        Text(f).font(.system(size: 10.5, weight: .medium))
                            .padding(.horizontal, 7).padding(.vertical, 3)
                            .background(Capsule().fill(Color.primary.opacity(0.07)))
                    }
                }
            }
            VStack(alignment: .leading, spacing: 4) {
                Text("To \(spec.draftTo)").font(.system(size: 10.5)).foregroundStyle(.secondary)
                Text(spec.draft).font(.system(size: 11.5)).lineLimit(4).fixedSize(horizontal: false, vertical: true)
            }
            .padding(10).frame(maxWidth: .infinity, alignment: .leading)
            .background(RoundedRectangle(cornerRadius: 10).fill(Color.primary.opacity(0.05)))
            .overlay(alignment: .leading) { RoundedRectangle(cornerRadius: 2).fill(Color.accentColor).frame(width: 3).padding(.vertical, 8) }
            HStack(spacing: 8) {
                Text(spec.note ?? spec.learned).font(.system(size: 10)).foregroundStyle(.tertiary).lineLimit(2)
                Spacer()
                ForEach(spec.choices, id: \.key) { ch in
                    if ch.style == "primary" { Button(ch.label) { finish(ch.key) }.buttonStyle(.borderedProminent) }
                    else { Button(ch.label) { finish(ch.key) } }
                }
            }
            // time before it tucks itself: counts only while you're active elsewhere, paused while you hover
            GeometryReader { g in
                Capsule().fill(Color.primary.opacity(0.08)).overlay(alignment: .leading) {
                    Capsule().fill(Color.accentColor.opacity(0.5)).frame(width: g.size.width * max(0, c.activeLeft / tuckAfter))
                        .animation(.linear(duration: 1), value: c.activeLeft)
                }
            }.frame(height: 3)
        }
        .padding(16)
        .frame(width: 420)
        .modifier(Glass())
    }
}

// The tab left on the edge when tucked: the waiting step's dot, a count, and a ✕ on hover.
struct Tab: View {
    @ObservedObject var c: Controller
    @State private var pulse = false
    @State private var hover = false
    var body: some View {
        VStack(spacing: 8) {
            NowDot(pulse: pulse, size: 18)
            Text("1").font(.system(size: 11, weight: .bold)).foregroundStyle(.secondary)
            Image(systemName: "chevron.right").font(.system(size: 9, weight: .bold)).foregroundStyle(.tertiary)
        }
        .padding(.vertical, 12).frame(width: tabWidth)
        .modifier(Glass(radius: 14))
        .overlay(alignment: .top) { if hover { CloseButton().offset(y: -14) } }
        .contentShape(Rectangle())
        .onTapGesture { c.show() }
        .onHover { hover = $0 }
        .help("\(spec.workflow): \(spec.question)")
        .onAppear { withAnimation(.easeInOut(duration: 1.1).repeatForever(autoreverses: true)) { pulse = true } }
    }
}

struct Root: View {
    @ObservedObject var c: Controller
    let tick = Timer.publish(every: 1, on: .main, in: .common).autoconnect()
    var body: some View {
        ZStack(alignment: .topTrailing) {
            CardBody(c: c)
                .opacity(c.tucked ? 0 : 1)
                .overlay(alignment: .topLeading) { if c.hover && !c.tucked { CloseButton().offset(x: -6, y: -6) } }
                .allowsHitTesting(!c.tucked)
            Tab(c: c)
                .opacity(c.tucked ? 1 : 0)
                .allowsHitTesting(c.tucked)
                .padding(.top, 6)
        }
        .animation(.easeInOut(duration: 0.25), value: c.tucked)
        .padding(pad)
        .onHover { c.hover = $0 }
        // push it left with a drag; it follows your pointer, and tucks if you let go past 60 points
        .gesture(DragGesture(minimumDistance: 6, coordinateSpace: .global)
            .onChanged { v in c.dragX = c.tucked ? max(0, v.translation.width) : min(0, v.translation.width) }
            .onEnded { v in
                let dx = v.translation.width
                c.dragX = 0
                if !c.tucked && dx < -60 { c.tuck("tucked:pushed") }
                else if c.tucked && dx > 30 { c.show() }
                else { c.move(c.tucked, "") }       // spring back
            })
        .onReceive(tick) { _ in
            guard !c.tucked, !c.hover else { return }
            // only your time at the computer counts: away, it stays open for when you're back
            if secondsSinceYouLastDidAnything() < activeWithin { c.activeLeft -= 1 }
            if c.activeLeft <= 0 { c.tuck("tucked:auto") }
        }
    }
}

class Delegate: NSObject, NSApplicationDelegate {
    var panel: Panel!
    var size = NSSize.zero
    var vf = NSRect.zero
    var timer: Timer?
    var drag: AnyCancellable?

    var shownX: CGFloat { vf.minX + 6 - pad }
    // tucked: only the tab (on the card's right edge) stays on screen, its edge a little past the screen's
    var tuckedX: CGFloat { vf.minX - (size.width - pad - tabWidth) - 4 }
    var y: CGFloat { vf.maxY - size.height - 6 + pad }

    func applicationDidFinishLaunching(_ n: Notification) {
        let host = Host(rootView: Root(c: ctl))
        host.layoutSubtreeIfNeeded()
        size = host.fittingSize
        vf = (NSScreen.main ?? NSScreen.screens[0]).visibleFrame
        panel = Panel(contentRect: NSRect(origin: .zero, size: size),
                      styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        panel.isOpaque = false; panel.backgroundColor = .clear; panel.hasShadow = false   // the glass draws its own
        panel.level = .statusBar
        panel.becomesKeyOnlyIfNeeded = true
        panel.hidesOnDeactivate = false
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
        panel.contentView = host

        ctl.move = { [weak self] tuck, why in
            guard let self else { return }
            ctl.tucked = tuck
            if !tuck { ctl.activeLeft = tuckAfter }      // brought back: a fresh 30 seconds
            if !why.isEmpty { say(why) }
            self.slide(to: tuck ? self.tuckedX : self.shownX, duration: 0.4)
        }
        // while you drag, the card follows the pointer
        drag = ctl.$dragX.sink { [weak self] dx in
            guard let self, dx != 0 else { return }
            self.timer?.invalidate()
            self.panel.setFrameOrigin(NSPoint(x: (ctl.tucked ? self.tuckedX : self.shownX) + dx, y: self.y))
        }

        panel.setFrameOrigin(NSPoint(x: vf.minX - size.width - 8, y: y))
        panel.orderFrontRegardless()
        say("shown")
        slide(to: shownX, duration: 0.45)
        DispatchQueue.main.asyncAfter(deadline: .now() + lifetime) { finish("timeout") }
    }

    // frame by frame, so it always plays; ease-out-back gives a small settle at the end
    func slide(to x1: CGFloat, duration: Double) {
        timer?.invalidate()
        let x0 = panel.frame.origin.x, t0 = CACurrentMediaTime()
        timer = Timer.scheduledTimer(withTimeInterval: 1.0 / 60, repeats: true) { [weak self] t in
            guard let self else { t.invalidate(); return }
            let p = min(1, (CACurrentMediaTime() - t0) / duration)
            let c1 = 1.2, c3 = c1 + 1
            let e = 1 + c3 * pow(p - 1, 3) + c1 * pow(p - 1, 2)
            self.panel.setFrameOrigin(NSPoint(x: x0 + (x1 - x0) * CGFloat(e), y: self.y))
            if p >= 1 { t.invalidate(); self.panel.setFrameOrigin(NSPoint(x: x1, y: self.y)) }
        }
        RunLoop.main.add(timer!, forMode: .common)
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.prohibited)
let d = Delegate()
app.delegate = d
app.run()
