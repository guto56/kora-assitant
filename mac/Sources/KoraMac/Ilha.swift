import AppKit
import SwiftUI
import Combine

/// O que a ilha mostra.
final class IlhaModelo: ObservableObject {
    @Published var texto = "Kora conectada"
    @Published var expandida = true
    @Published var acesa = true
    @Published var visivel = false
}

/// A "ilha" embaixo do notch (estilo Dynamic Island): aparece quando a Kora conecta no Mac.
@MainActor
final class Ilha {
    let modelo = IlhaModelo()
    private let painel: NSPanel
    private var geracao = 0
    private(set) var aparecendo = false
    static let tamanho = NSSize(width: 300, height: 46)

    init() {
        painel = NSPanel(contentRect: NSRect(origin: .zero, size: Ilha.tamanho),
                         styleMask: [.borderless, .nonactivatingPanel],
                         backing: .buffered, defer: false)
        painel.isOpaque = false
        painel.backgroundColor = .clear
        painel.hasShadow = false
        painel.level = .statusBar
        painel.ignoresMouseEvents = true
        painel.isReleasedWhenClosed = false
        painel.hidesOnDeactivate = false
        painel.collectionBehavior = [.canJoinAllSpaces, .stationary, .fullScreenAuxiliary, .ignoresCycle]
        let vista = NSHostingView(rootView: IlhaVista(modelo: modelo))
        vista.frame = NSRect(origin: .zero, size: Ilha.tamanho)
        painel.contentView = vista
        NotificationCenter.default.addObserver(forName: NSApplication.didChangeScreenParametersNotification,
                                               object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.posicionar() }
        }
    }

    /// Bem embaixo do notch; em tela sem notch, logo abaixo da barra de menus.
    private func posicionar() {
        guard let tela = NSScreen.main ?? NSScreen.screens.first else { return }
        let quadro = tela.frame
        var topo = tela.visibleFrame.maxY
        if #available(macOS 12.0, *), tela.safeAreaInsets.top > 0 {
            topo = quadro.maxY - tela.safeAreaInsets.top
        }
        let x = quadro.midX - Ilha.tamanho.width / 2
        let y = topo - Ilha.tamanho.height - 2
        painel.setFrame(NSRect(x: x, y: y, width: Ilha.tamanho.width, height: Ilha.tamanho.height), display: true)
    }

    /// Kora conectou: "Kora conectada" grande por uns segundos, depois fica só a bolinha.
    func conectou() {
        geracao += 1
        let minha = geracao
        posicionar()
        modelo.texto = "Kora conectada"
        modelo.acesa = true
        modelo.expandida = true
        painel.orderFrontRegardless()
        aparecendo = true
        withAnimation(.easeOut(duration: 0.25)) { modelo.visivel = true }
        DispatchQueue.main.asyncAfter(deadline: .now() + 3.5) { [weak self] in
            guard let self, self.geracao == minha else { return }
            withAnimation(.spring(response: 0.4, dampingFraction: 0.85)) { self.modelo.expandida = false }
        }
    }

    /// Kora desconectou: mostra o aviso e some.
    func desconectou() {
        guard aparecendo else { return }
        geracao += 1
        let minha = geracao
        modelo.texto = "Kora desconectada"
        modelo.acesa = false
        withAnimation(.spring(response: 0.35, dampingFraction: 0.85)) { modelo.expandida = true }
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.8) { [weak self] in
            guard let self, self.geracao == minha else { return }
            withAnimation(.easeIn(duration: 0.3)) { self.modelo.visivel = false }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.35) { [weak self] in
                guard let self, self.geracao == minha else { return }
                self.painel.orderOut(nil)
                self.aparecendo = false
            }
        }
    }

    /// Some na hora (ex.: a pessoa desligou a ilha no menu).
    func esconder() {
        geracao += 1
        modelo.visivel = false
        painel.orderOut(nil)
        aparecendo = false
    }
}

struct IlhaVista: View {
    @ObservedObject var modelo: IlhaModelo

    var body: some View {
        HStack(spacing: 8) {
            MascoteVivo(acesa: modelo.acesa, tamanho: 16)
            if modelo.expandida {
                Text(modelo.texto)
                    .font(.system(size: 13, weight: .semibold, design: .rounded))
                    .foregroundColor(.white)
                    .lineLimit(1)
                    .fixedSize()
                    .transition(.opacity.combined(with: .scale(scale: 0.9)))
            }
        }
        .padding(.horizontal, modelo.expandida ? 14 : 9)
        .frame(height: 32)
        .background(Capsule().fill(Color.black))
        .overlay(Capsule().stroke(Color.white.opacity(0.08), lineWidth: 1))
        .shadow(color: Color.black.opacity(0.35), radius: 6, x: 0, y: 2)
        .opacity(modelo.visivel ? 1 : 0)
        .scaleEffect(modelo.visivel ? 1 : 0.85, anchor: .top)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        .padding(.top, 4)
    }
}

/// Mascote em SwiftUI: bolinha ciano que respira, com dois olhinhos que piscam.
struct MascoteVivo: View {
    let acesa: Bool
    let tamanho: CGFloat
    @State private var respirando = false
    @State private var piscando = false
    private let piscar = Timer.publish(every: 3.8, on: .main, in: .common).autoconnect()

    var body: some View {
        let cor = acesa ? Color(red: 0x2f / 255, green: 0xd3 / 255, blue: 1) : Color.gray
        ZStack {
            Circle()
                .fill(cor.opacity(acesa ? 0.35 : 0))
                .frame(width: tamanho * 1.35, height: tamanho * 1.35)
                .scaleEffect(respirando ? 1 : 0.75)
            Circle()
                .fill(cor)
                .frame(width: tamanho, height: tamanho)
                .scaleEffect(respirando ? 1 : 0.9)
            HStack(spacing: tamanho * 0.2) {
                ForEach(0..<2, id: \.self) { _ in
                    Capsule()
                        .fill(Color.black.opacity(0.85))
                        .frame(width: tamanho * 0.13, height: piscando ? tamanho * 0.04 : tamanho * 0.24)
                }
            }
        }
        .frame(width: tamanho * 1.4, height: tamanho * 1.4)
        .onAppear {
            guard acesa, !NSWorkspace.shared.accessibilityDisplayShouldReduceMotion else { return }
            withAnimation(.easeInOut(duration: 1.3).repeatForever(autoreverses: true)) { respirando = true }
        }
        .onReceive(piscar) { _ in
            guard acesa else { return }
            withAnimation(.easeInOut(duration: 0.08)) { piscando = true }
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.14) {
                withAnimation(.easeInOut(duration: 0.08)) { piscando = false }
            }
        }
    }
}
