import AppKit

/// O mascote da Kora desenhado em código: um círculo (a caixinha vista de cima) com dois olhinhos.
enum Mascote {
    /// Ciano da Kora (#2fd3ff).
    static let ciano = NSColor(srgbRed: 0x2f / 255.0, green: 0xd3 / 255.0, blue: 0xff / 255.0, alpha: 1)

    enum Estilo {
        /// Cinza/parado: sem servidor ou sem parear (o botão também fica "apagado").
        case apagado
        /// Pareado, Kora em espera: desenho de contorno, na cor da barra (claro/escuro).
        case espera
        /// Kora conectada no computador: aceso em ciano, respirando.
        case aceso
    }

    /// `fase` 0...1 (respiração), `piscando` fecha os olhos.
    static func icone(_ estilo: Estilo, fase: CGFloat = 1, piscando: Bool = false, tamanho: CGFloat = 18) -> NSImage {
        let img = NSImage(size: NSSize(width: tamanho, height: tamanho), flipped: false) { rect in
            let lado = rect.width
            let centro = NSPoint(x: rect.midX, y: rect.midY)
            switch estilo {
            case .apagado, .espera:
                let raio = lado * 0.40
                let anel = NSBezierPath(ovalIn: NSRect(x: centro.x - raio, y: centro.y - raio, width: raio * 2, height: raio * 2))
                anel.lineWidth = max(1.2, lado * 0.09)
                NSColor.black.setStroke()
                anel.stroke()
                desenharOlhos(centro: centro, lado: lado, cor: .black, piscando: piscando)
            case .aceso:
                let f = max(0, min(1, fase))
                // brilho em volta, que cresce e diminui
                let brilho = lado * (0.40 + 0.08 * f)
                ciano.withAlphaComponent(0.20 + 0.25 * f).setFill()
                NSBezierPath(ovalIn: NSRect(x: centro.x - brilho, y: centro.y - brilho, width: brilho * 2, height: brilho * 2)).fill()
                let raio = lado * (0.33 + 0.03 * f)
                ciano.withAlphaComponent(0.75 + 0.25 * f).setFill()
                NSBezierPath(ovalIn: NSRect(x: centro.x - raio, y: centro.y - raio, width: raio * 2, height: raio * 2)).fill()
                desenharOlhos(centro: centro, lado: lado, cor: NSColor(white: 0.06, alpha: 1), piscando: piscando)
            }
            return true
        }
        img.isTemplate = (estilo != .aceso)
        img.accessibilityDescription = estilo == .aceso ? "Kora conectada" : "Kora"
        return img
    }

    private static func desenharOlhos(centro: NSPoint, lado: CGFloat, cor: NSColor, piscando: Bool) {
        cor.setFill()
        let largura = lado * 0.11
        let altura = piscando ? lado * 0.035 : lado * 0.19
        let distancia = lado * 0.13
        for dx in [-distancia, distancia] {
            let r = NSRect(x: centro.x + dx - largura / 2, y: centro.y - altura / 2 + lado * 0.02,
                           width: largura, height: altura)
            NSBezierPath(roundedRect: r, xRadius: largura / 2, yRadius: min(largura, altura) / 2).fill()
        }
    }
}
