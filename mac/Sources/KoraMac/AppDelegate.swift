import AppKit
import KoraCore

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    private var controlador: ControladorKora!
    private let cofre = CofreKeychain()
    private var barra: BarraDeMenu!
    private let ilha = Ilha()
    private let janela = JanelaCodigo()
    private var relogio: Timer?
    /// Ao abrir (e depois de desvincular) a janela do código aparece sozinha uma vez.
    private var abrirJanelaQuandoTiverCodigo = true
    private var sessaoAnterior = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        controlador = ControladorKora(servidor: Config.servidor,
                                      nomeAparelho: Config.nomeDoMac,
                                      versao: Config.versao,
                                      transporte: TransporteWebSocket(),
                                      cofre: cofre)
        barra = BarraDeMenu()
        barra.servidor = { [weak self] in self?.controlador.servidor ?? KoraURL.padrao }
        barra.aoNovoCodigo = { [weak self] in self?.controlador.pedirNovoCodigo() }
        barra.aoMostrarCodigo = { [weak self] in self?.mostrarJanela() }
        barra.aoSessao = { [weak self] ativa in self?.controlador.definirSessao(ativa) }
        barra.aoAbrirSite = { [weak self] in self?.abrirSite() }
        barra.aoTrocarEndereco = { [weak self] in self?.trocarEndereco() }
        barra.aoDesvincular = { [weak self] in self?.confirmarDesvincular() }
        barra.aoIlha = { [weak self] ligada in
            guard let self else { return }
            if !ligada { self.ilha.esconder() } else if self.controlador.estado.sessaoAtiva { self.ilha.conectou() }
            self.registrar()
        }
        janela.modelo.novoCodigo = { [weak self] in self?.controlador.pedirNovoCodigo() }
        janela.modelo.abrirSite = { [weak self] in self?.abrirSite() }

        controlador.aoMudar = { [weak self] estado in
            MainActor.assumeIsolated { self?.mudou(estado) }
        }
        controlador.aoAvisar = { aviso in
            NSLog("Kora: %@", aviso)
        }

        relogio = Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.controlador.verificarValidade() }
        }
        barra.mostrar(controlador.estado)
        controlador.iniciar()
        registrar()
    }

    func applicationWillTerminate(_ notification: Notification) {
        controlador?.parar()
    }

    private func mudou(_ estado: EstadoKora) {
        barra.mostrar(estado)
        janela.atualizar(estado, servidor: controlador.servidor)
        if estado.codigo != nil, abrirJanelaQuandoTiverCodigo {
            abrirJanelaQuandoTiverCodigo = false
            mostrarJanela()
        }
        if estado.estaPareado { abrirJanelaQuandoTiverCodigo = false }

        let sessao = estado.sessaoAtiva
        if sessao != sessaoAnterior {
            sessaoAnterior = sessao
            if sessao {
                if Config.mostrarIlha { ilha.conectou() }
            } else {
                ilha.desconectou()
            }
        }
        registrar()
    }

    private func registrar() {
        Depuracao.registrar(controlador.estado, controlador: controlador,
                            ilhaVisivel: ilha.aparecendo,
                            cofre: controlador.tokenNaMemoria == nil ? "keychain" : "memoria")
    }

    private func mostrarJanela() {
        janela.atualizar(controlador.estado, servidor: controlador.servidor)
        janela.mostrar()
    }

    private func abrirSite() {
        NSWorkspace.shared.open(controlador.servidor)
    }

    private func trocarEndereco() {
        NSApp.activate(ignoringOtherApps: true)
        let alerta = NSAlert()
        alerta.messageText = "Endereço da Kora"
        alerta.informativeText = "Onde o servidor da Kora está rodando. O padrão é http://localhost:8000."
        let campo = NSTextField(frame: NSRect(x: 0, y: 0, width: 280, height: 24))
        campo.stringValue = controlador.servidor.absoluteString
        alerta.accessoryView = campo
        alerta.addButton(withTitle: "Salvar")
        alerta.addButton(withTitle: "Cancelar")
        alerta.window.initialFirstResponder = campo
        guard alerta.runModal() == .alertFirstButtonReturn else { return }
        guard let url = KoraURL.normalizar(campo.stringValue) else {
            let erro = NSAlert()
            erro.messageText = "Endereço inválido"
            erro.informativeText = "Use algo como http://localhost:8000"
            erro.runModal()
            return
        }
        Config.salvarServidor(url)
        abrirJanelaQuandoTiverCodigo = true
        controlador.trocarServidor(url)
    }

    private func confirmarDesvincular() {
        NSApp.activate(ignoringOtherApps: true)
        let alerta = NSAlert()
        alerta.messageText = "Desvincular este Mac da Kora?"
        alerta.informativeText = "A Kora esquece este Mac. Para usar de novo, é só digitar um código novo nos Ajustes."
        alerta.addButton(withTitle: "Desvincular")
        alerta.addButton(withTitle: "Cancelar")
        guard alerta.runModal() == .alertFirstButtonReturn else { return }
        abrirJanelaQuandoTiverCodigo = true
        controlador.desvincular()
    }
}
