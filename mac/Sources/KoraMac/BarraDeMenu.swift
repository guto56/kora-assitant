import AppKit
import ServiceManagement
import KoraCore

/// O ícone da Kora na barra de cima e o menu dele.
@MainActor
final class BarraDeMenu: NSObject, NSMenuDelegate {
    private let item: NSStatusItem
    private let menu = NSMenu()
    private var animacao: Timer?
    private var inicioAnimacao = Date()
    private var estado: EstadoKora = .conectando

    var aoNovoCodigo: () -> Void = {}
    var aoMostrarCodigo: () -> Void = {}
    var aoSessao: (Bool) -> Void = { _ in }
    var aoAbrirSite: () -> Void = {}
    var aoTrocarEndereco: () -> Void = {}
    var aoDesvincular: () -> Void = {}
    var aoIlha: (Bool) -> Void = { _ in }
    var servidor: () -> URL = { KoraURL.padrao }

    override init() {
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        super.init()
        item.autosaveName = "KoraMascote"
        menu.delegate = self
        menu.autoenablesItems = false
        item.menu = menu
        desenhar()
    }

    func mostrar(_ novo: EstadoKora) {
        estado = novo
        desenhar()
        montarMenu()
    }

    // MARK: ícone

    private func desenhar() {
        guard let botao = item.button else { return }
        switch estado {
        case let .pareado(nome, sessao):
            botao.appearsDisabled = false
            if sessao {
                botao.toolTip = "Kora conectada no \(nome)"
                iniciarAnimacao()
            } else {
                pararAnimacao()
                botao.image = Mascote.icone(.espera)
                botao.toolTip = "Kora pareada (em espera)"
            }
        case .mostrandoCodigo, .aguardandoCodigo:
            pararAnimacao()
            botao.image = Mascote.icone(.espera)
            botao.appearsDisabled = true
            botao.toolTip = "Kora: falta parear este Mac"
        case .semServidor, .conectando:
            pararAnimacao()
            botao.image = Mascote.icone(.apagado)
            botao.appearsDisabled = true
            botao.toolTip = "Kora desligada"
        }
    }

    private func iniciarAnimacao() {
        guard let botao = item.button else { return }
        if NSWorkspace.shared.accessibilityDisplayShouldReduceMotion {
            botao.image = Mascote.icone(.aceso)
            return
        }
        guard animacao == nil else { return }
        inicioAnimacao = Date()
        quadro()
        let t = Timer(timeInterval: 1.0 / 20.0, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.quadro() }
        }
        RunLoop.main.add(t, forMode: .common)
        animacao = t
    }

    /// Respiração de 2,6 s e uma piscada a cada 4 s.
    private func quadro() {
        let t = Date().timeIntervalSince(inicioAnimacao)
        let fase = CGFloat((sin(t * 2 * .pi / 2.6) + 1) / 2)
        let piscando = t.truncatingRemainder(dividingBy: 4.0) > 3.85
        item.button?.image = Mascote.icone(.aceso, fase: fase, piscando: piscando)
    }

    private func pararAnimacao() {
        animacao?.invalidate()
        animacao = nil
    }

    // MARK: menu

    func menuNeedsUpdate(_ menu: NSMenu) {
        montarMenu()
    }

    private func montarMenu() {
        menu.removeAllItems()
        let titulo = NSMenuItem(title: linhaDeStatus(), action: nil, keyEquivalent: "")
        titulo.isEnabled = false
        menu.addItem(titulo)

        switch estado {
        case let .mostrandoCodigo(codigo, _):
            let c = NSMenuItem(title: "Código: \(formatarCodigo(codigo))", action: nil, keyEquivalent: "")
            c.isEnabled = false
            menu.addItem(c)
            menu.addItem(acao("Mostrar código", #selector(mostrarCodigo)))
            menu.addItem(acao("Novo código", #selector(novoCodigo)))
        case .aguardandoCodigo:
            menu.addItem(acao("Novo código", #selector(novoCodigo)))
        case let .pareado(_, sessao):
            menu.addItem(sessao ? acao("Desconectar", #selector(desconectar)) : acao("Conectar agora", #selector(conectar)))
        default:
            break
        }

        menu.addItem(.separator())
        menu.addItem(acao("Abrir a Kora no navegador", #selector(abrirSite)))
        menu.addItem(acao("Endereço da Kora…", #selector(trocarEndereco)))
        if estado.estaPareado {
            menu.addItem(acao("Desvincular este Mac…", #selector(desvincular)))
        }

        menu.addItem(.separator())
        let ilha = acao("Mostrar a ilha ao conectar", #selector(alternarIlha))
        ilha.state = Config.mostrarIlha ? .on : .off
        menu.addItem(ilha)
        if Config.estaNumPacote {
            let login = acao("Abrir ao iniciar o Mac", #selector(alternarLogin))
            login.state = SMAppService.mainApp.status == .enabled ? .on : .off
            menu.addItem(login)
        }
        let versao = NSMenuItem(title: "Versão \(Config.versao)", action: nil, keyEquivalent: "")
        versao.isEnabled = false
        menu.addItem(versao)
        menu.addItem(.separator())
        let sair = NSMenuItem(title: "Sair da Kora", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        menu.addItem(sair)
    }

    private func linhaDeStatus() -> String {
        let onde = servidor().host.map { h in servidor().port.map { "\(h):\($0)" } ?? h } ?? "?"
        switch estado {
        case let .pareado(nome, sessao):
            return sessao ? "Kora conectada no \(nome)" : "Kora em espera (pareada)"
        case .mostrandoCodigo:
            return "Falta parear: digite o código na Kora"
        case .aguardandoCodigo:
            return "Pedindo código…"
        case .conectando:
            return "Conectando em \(onde)…"
        case .semServidor:
            return "Kora desligada (\(onde))"
        }
    }

    private func acao(_ titulo: String, _ seletor: Selector) -> NSMenuItem {
        let i = NSMenuItem(title: titulo, action: seletor, keyEquivalent: "")
        i.target = self
        return i
    }

    @objc private func mostrarCodigo() { aoMostrarCodigo() }
    @objc private func novoCodigo() { aoNovoCodigo() }
    @objc private func conectar() { aoSessao(true) }
    @objc private func desconectar() { aoSessao(false) }
    @objc private func abrirSite() { aoAbrirSite() }
    @objc private func trocarEndereco() { aoTrocarEndereco() }
    @objc private func desvincular() { aoDesvincular() }

    @objc private func alternarIlha() {
        Config.mostrarIlha.toggle()
        aoIlha(Config.mostrarIlha)
    }

    @objc private func alternarLogin() {
        do {
            if SMAppService.mainApp.status == .enabled {
                try SMAppService.mainApp.unregister()
            } else {
                try SMAppService.mainApp.register()
            }
        } catch {
            NSApp.activate(ignoringOtherApps: true)
            let alerta = NSAlert()
            alerta.messageText = "Não consegui mudar isso"
            alerta.informativeText = "Ajuste em Ajustes do Sistema › Geral › Itens de Início. (\(error.localizedDescription))"
            alerta.runModal()
        }
    }
}
