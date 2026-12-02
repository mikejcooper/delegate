// Draws Day Recorder's app icon (a red record dot on a light rounded square)
// into an .iconset folder; install.sh turns it into AppIcon.icns with iconutil.
//   swift make_icon.swift <out.iconset>
import Cocoa

let out = CommandLine.arguments[1]
try? FileManager.default.createDirectory(atPath: out, withIntermediateDirectories: true)
let red = NSColor(calibratedRed: 0.89, green: 0.19, blue: 0.19, alpha: 1)

func render(_ px: Int) -> Data {
    let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: px, pixelsHigh: px, bitsPerSample: 8,
                               samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                               colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    let s = CGFloat(px), inset = s * 0.1
    let tile = NSBezierPath(roundedRect: NSRect(x: inset, y: inset, width: s - 2 * inset, height: s - 2 * inset),
                            xRadius: s * 0.2, yRadius: s * 0.2)
    NSColor(calibratedWhite: 0.97, alpha: 1).setFill()
    tile.fill()
    let c = NSPoint(x: s / 2, y: s / 2), r = s * 0.27, r2 = s * 0.16
    let ring = NSBezierPath(ovalIn: NSRect(x: c.x - r, y: c.y - r, width: 2 * r, height: 2 * r))
    ring.lineWidth = s * 0.05
    red.setStroke()
    ring.stroke()
    red.setFill()
    NSBezierPath(ovalIn: NSRect(x: c.x - r2, y: c.y - r2, width: 2 * r2, height: 2 * r2)).fill()
    NSGraphicsContext.restoreGraphicsState()
    return rep.representation(using: .png, properties: [:])!
}

for (name, px) in [("16x16", 16), ("16x16@2x", 32), ("32x32", 32), ("32x32@2x", 64), ("128x128", 128),
                   ("128x128@2x", 256), ("256x256", 256), ("256x256@2x", 512), ("512x512", 512),
                   ("512x512@2x", 1024)] {
    try! render(px).write(to: URL(fileURLWithPath: "\(out)/icon_\(name).png"))
}
