import AppKit
import SwiftUI
import Combine
import KoraCore

final class CodigoModelo: ObservableObject {
    @Published var estado: EstadoKora = .conectando
    @Published var agora = Date()
    @Published var servidor = ""
    var novoCodigo: () -> Void = {}
    var abrirSite: () -> Void = {}
}

/// Janela que aparece ao abrir o app sem pareamento: mostra o código para digitar nos Ajustes da Kora.
@MainActor
final class JanelaCodigo: NSObject, NSWindowDelegate {
    let modelo = CodigoModelo()
    private var janela: NSWindow?
    private var relogio: Timer?
    private var fecharMarcado = false

    var estaAberta: Bool { janela?.isVisible ?? false }

    func mostrar() {
        if janela == nil {
            let j = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 380, height: 330),
                             styleMask: [.titled, .closable, .fullSizeContentView],
                             backing: .buffered, defer: false)
            j.title = "Kora"
            j.titlebarAppearsTransparent = true
            j.isReleasedWhenClosed = false
            j.level = .floating
            j.delegate = self
            j.contentView = NSHostingView(rootView: CodigoVista(modelo: modelo))
            j.center()
            janela = j
        }
        fecharMarcado = false
        relogio?.invalidate()
        relogio = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.modelo.agora = Date() }
        }
        NSApp.activate(ignoringOtherApps: true)
        janela?.makeKeyAndOrderFront(nil)
    }

    func atualizar(_ estado: EstadoKora, servidor: URL) {
        modelo.estado = estado
        modelo.servidor = servidor.absoluteString
        modelo.agora = Date()
        if estado.estaPareado, estaAberta, !fecharMarcado {
            // "Pareado!" fica um instante e a janela fecha sozinha
            fecharMarcado = true
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.6) { [weak self] in
                guard let self, self.modelo.estado.estaPareado else { return }
                self.fechar()
            }
        }
    }

    func fechar() {
        relogio?.invalidate()
        relogio = nil
        janela?.orderOut(nil)
    }

    func windowWillClose(_ notification: Notification) {
        relogio?.invalidate()
        relogio = nil
    }
}

struct CodigoVista: View {
    @ObservedObject var modelo: CodigoModelo

    var body: some View {
        VStack(spacing: 14) {
            MascoteVivo(acesa: modelo.estado.estaPareado || modelo.estado.codigo != nil, tamanho: 38)
                .padding(.top, 26)
            conteudo
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 28)
        .padding(.bottom, 22)
        .frame(width: 380, height: 330)
    }

    @ViewBuilder private var conteudo: some View {
        switch modelo.estado {
        case let .mostrandoCodigo(codigo, expira):
            Text("Conecte este Mac na Kora")
                .font(.system(size: 17, weight: .semibold))
            Text(formatarCodigo(codigo))
                .font(.system(size: 44, weight: .bold, design: .monospaced))
                .textSelection(.enabled)
                .accessibilityLabel("Código \(codigo.map { String($0) }.joined(separator: " "))")
            Text("No site da Kora, abra Ajustes › Computador e digite este código.")
                .font(.system(size: 12.5))
                .foregroundColor(.secondary)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
            let resta = Int(expira.timeIntervalSince(modelo.agora).rounded(.up))
            Text(resta > 0 ? "Vale por \(formatarTempo(resta))" : "Venceu, pedindo outro…")
                .font(.system(size: 12, weight: .medium).monospacedDigit())
                .foregroundColor(resta > 30 ? .secondary : .orange)
            HStack(spacing: 10) {
                Button("Novo código") { modelo.novoCodigo() }
                Button("Abrir a Kora") { modelo.abrirSite() }
                    .keyboardShortcut(.defaultAction)
            }
            .padding(.top, 4)
        case .pareado:
            Text("Pareado!")
                .font(.system(size: 22, weight: .bold))
            Text("Agora é só pedir: \u{201C}Kora, conecta no meu computador\u{201D}.")
                .font(.system(size: 12.5))
                .foregroundColor(.secondary)
                .multilineTextAlignment(.center)
        case let .semServidor(motivo):
            Text("Não achei a Kora")
                .font(.system(size: 17, weight: .semibold))
            Text("Procurei em \(modelo.servidor). Ligue a Kora com ./kora.sh e o app conecta sozinho.")
                .font(.system(size: 12.5))
                .foregroundColor(.secondary)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
            Text(motivo)
                .font(.system(size: 11))
                .foregroundColor(.secondary)
                .lineLimit(2)
            ProgressView().controlSize(.small)
        case .conectando, .aguardandoCodigo:
            Text("Pedindo um código para a Kora…")
                .font(.system(size: 15, weight: .medium))
            ProgressView().controlSize(.small)
        }
    }
}
