// Desenha o ícone do app (o mascote da Kora) em todos os tamanhos de um .iconset.
// Uso: swift Ferramentas/icone.swift <pasta.iconset>
import AppKit

let destino = CommandLine.arguments.dropFirst().first ?? "Kora.iconset"
try? FileManager.default.createDirectory(atPath: destino, withIntermediateDirectories: true)

func desenhar(_ lado: Int) -> Data? {
    let l = CGFloat(lado)
    guard let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: lado, pixelsHigh: lado,
                                     bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                     colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0) else { return nil }
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    let ciano = NSColor(srgbRed: 0x2f / 255.0, green: 0xd3 / 255.0, blue: 1, alpha: 1)
    // fundo: quadrado arredondado escuro, no padrão dos ícones do macOS
    let margem = l * 0.09
    let fundo = NSRect(x: margem, y: margem, width: l - 2 * margem, height: l - 2 * margem)
    let raioFundo = fundo.width * 0.225
    let gradiente = NSGradient(starting: NSColor(srgbRed: 0.10, green: 0.12, blue: 0.16, alpha: 1),
                               ending: NSColor(srgbRed: 0.03, green: 0.04, blue: 0.06, alpha: 1))
    gradiente?.draw(in: NSBezierPath(roundedRect: fundo, xRadius: raioFundo, yRadius: raioFundo), angle: -90)
    // brilho + mascote
    let c = NSPoint(x: l / 2, y: l / 2)
    for (escala, alfa) in [(0.36, 0.10), (0.30, 0.18), (0.255, 1.0)] as [(CGFloat, CGFloat)] {
        let r = l * escala
        ciano.withAlphaComponent(alfa).setFill()
        NSBezierPath(ovalIn: NSRect(x: c.x - r, y: c.y - r, width: 2 * r, height: 2 * r)).fill()
    }
    NSColor(white: 0.05, alpha: 1).setFill()
    let lo = l * 0.045, ao = l * 0.11, d = l * 0.075
    for dx in [-d, d] {
        let r = NSRect(x: c.x + dx - lo / 2, y: c.y - ao / 2 + l * 0.01, width: lo, height: ao)
        NSBezierPath(roundedRect: r, xRadius: lo / 2, yRadius: lo / 2).fill()
    }
    NSGraphicsContext.restoreGraphicsState()
    return rep.representation(using: .png, properties: [:])
}

for base in [16, 32, 128, 256, 512] {
    for escala in [1, 2] {
        let nome = escala == 1 ? "icon_\(base)x\(base).png" : "icon_\(base)x\(base)@2x.png"
        if let dados = desenhar(base * escala) {
            try dados.write(to: URL(fileURLWithPath: destino).appendingPathComponent(nome))
        }
    }
}
print("ícone em \(destino)")
