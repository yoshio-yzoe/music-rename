// Draws the app icon. Usage: swift scripts/make_icon.swift <out.iconset>
import AppKit

let out = URL(fileURLWithPath: CommandLine.arguments[1])
try FileManager.default.createDirectory(at: out, withIntermediateDirectories: true)

func draw(_ size: Int) -> Data {
    let rep = NSBitmapImageRep(
        bitmapDataPlanes: nil, pixelsWide: size, pixelsHigh: size, bitsPerSample: 8, samplesPerPixel: 4,
        hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    let s = CGFloat(size) / 1024
    let body = NSBezierPath(
        roundedRect: NSRect(x: 100 * s, y: 100 * s, width: 824 * s, height: 824 * s),
        xRadius: 186 * s, yRadius: 186 * s)
    body.addClip()
    let ink = NSColor(srgbRed: 0.09, green: 0.17, blue: 0.24, alpha: 1)
    let paper = NSColor(srgbRed: 0.97, green: 0.95, blue: 0.90, alpha: 1)
    let orange = NSColor(srgbRed: 1.0, green: 0.62, blue: 0.26, alpha: 1)
    ink.setFill()
    body.fill()

    // A pair of eighth notes: the first head says ア, the second says A.
    let radius: CGFloat = 132
    let stem: CGFloat = 46
    let heads = [(x: CGFloat(352), y: CGFloat(344)), (x: CGFloat(660), y: CGFloat(400))]
    let top: CGFloat = 754
    func point(_ x: CGFloat, _ y: CGFloat) -> NSPoint { NSPoint(x: x * s, y: y * s) }
    func right(_ i: Int) -> CGFloat { heads[i].x + radius }
    paper.setFill()
    for (i, head) in heads.enumerated() {
        let height = top - 40 + CGFloat(i) * 60 - head.y  // ends inside the beam
        NSBezierPath(
            rect: NSRect(x: (right(i) - stem) * s, y: head.y * s, width: stem * s, height: height * s)
        ).fill()
    }
    let beam = NSBezierPath()
    beam.move(to: point(right(0) - stem, top))
    beam.line(to: point(right(1), top + 60))
    beam.line(to: point(right(1), top - 50))
    beam.line(to: point(right(0) - stem, top - 110))
    beam.close()
    beam.fill()
    for (head, color) in zip(heads, [paper, orange]) {
        color.setFill()
        NSBezierPath(
            ovalIn: NSRect(
                x: (head.x - radius) * s, y: (head.y - radius) * s, width: 2 * radius * s,
                height: 2 * radius * s)
        ).fill()
    }

    /// Centers the drawn shape of the letter, not its line box.
    func glyph(_ text: String, _ font: NSFont, _ center: (x: CGFloat, y: CGFloat)) {
        let line = CTLineCreateWithAttributedString(
            NSAttributedString(string: text, attributes: [.font: font, .foregroundColor: ink]))
        guard let context = NSGraphicsContext.current?.cgContext else { return }
        let box = CTLineGetBoundsWithOptions(line, .useGlyphPathBounds)
        context.textPosition = CGPoint(x: center.x * s - box.midX, y: center.y * s - box.midY)
        CTLineDraw(line, context)
    }
    if size >= 64 {  // below this the letters are only specks
        let kana = NSFont(name: "HiraginoSans-W7", size: 164 * s) ?? .boldSystemFont(ofSize: 164 * s)
        glyph("ア", kana, heads[0])
        glyph("A", .systemFont(ofSize: 198 * s, weight: .heavy), heads[1])
    }
    NSGraphicsContext.restoreGraphicsState()
    return rep.representation(using: .png, properties: [:])!
}

for base in [16, 32, 128, 256, 512] {
    try draw(base).write(to: out.appendingPathComponent("icon_\(base)x\(base).png"))
    try draw(base * 2).write(to: out.appendingPathComponent("icon_\(base)x\(base)@2x.png"))
}
