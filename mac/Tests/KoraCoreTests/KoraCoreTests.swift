import XCTest
@testable import KoraCore

/// Cano de mentira: guarda o que o app mandou e deixa o teste fingir ser o servidor.
final class TransporteFalso: Transporte {
    var aoAbrir: (() -> Void)?
    var aoReceber: ((String) -> Void)?
    var aoFechar: ((String) -> Void)?
    var conectados: [URL] = []
    var enviados: [[String: Any]] = []
    var fechamentos = 0

    func conectar(_ url: URL) { conectados.append(url) }
    func enviar(_ texto: String) {
        let obj = (try? JSONSerialization.jsonObject(with: Data(texto.utf8))) as? [String: Any] ?? [:]
        enviados.append(obj)
    }
    func fechar() { fechamentos += 1 }

    var tipos: [String] { enviados.compactMap { $0["t"] as? String } }
    func abrir() { aoAbrir?() }
    func servidor(_ json: String) { aoReceber?(json) }
    func cair(_ motivo: String = "caiu") { aoFechar?(motivo) }
}

final class CofreQueFalha: CofreToken {
    func ler(_ chave: String) -> String? { nil }
    func gravar(_ token: String, chave: String) -> Bool { false }
    func apagar(_ chave: String) {}
}

final class ProtocoloTests: XCTestCase {
    func testLeMensagensDoServidor() {
        XCTAssertEqual(MensagemServidor.ler(#"{"t":"ok","aparelho":"ab12","nome":"MacBook","sessao":true}"#),
                       .ok(aparelho: "ab12", nome: "MacBook", sessao: true))
        XCTAssertEqual(MensagemServidor.ler(#"{"t":"codigo","codigo":"482913","expira_em":300}"#),
                       .codigo("482913", expiraEm: 300))
        XCTAssertEqual(MensagemServidor.ler(#"{"t":"pareado","token":"tok","aparelho":"ab"}"#),
                       .pareado(token: "tok", aparelho: "ab"))
        XCTAssertEqual(MensagemServidor.ler(#"{"t":"sessao","ativa":false,"origem":"voz"}"#),
                       .sessao(ativa: false, origem: "voz"))
        XCTAssertEqual(MensagemServidor.ler(#"{"t":"token_invalido"}"#), .tokenInvalido)
        XCTAssertEqual(MensagemServidor.ler(#"{"t":"desvinculado"}"#), .desvinculado)
        XCTAssertEqual(MensagemServidor.ler(#"{"t":"novidade"}"#), .desconhecida("novidade"))
    }

    func testRecusaLixo() {
        XCTAssertNil(MensagemServidor.ler("não é json"))
        XCTAssertNil(MensagemServidor.ler(#"{"sem":"tipo"}"#))
        XCTAssertNil(MensagemServidor.ler(#"{"t":"codigo","codigo":"12ab56"}"#))
        XCTAssertNil(MensagemServidor.ler(#"{"t":"codigo","codigo":"1234567"}"#))
        XCTAssertNil(MensagemServidor.ler(#"{"t":"pareado","token":""}"#))
    }

    func testMensagensDoApp() {
        let oi = MensagemApp.oi(token: "t", nome: "Mac", versao: "1").objeto
        XCTAssertEqual(oi["t"] as? String, "oi")
        XCTAssertEqual(oi["token"] as? String, "t")
        XCTAssertTrue(MensagemApp.sessao(true).json.contains(#""ativa":true"#))
        XCTAssertEqual(MensagemApp.novoCodigo.json, #"{"t":"novo_codigo"}"#)
    }

    func testEnderecos() {
        XCTAssertEqual(KoraURL.normalizar("localhost:8000")?.absoluteString, "http://localhost:8000")
        XCTAssertEqual(KoraURL.normalizar(" http://127.0.0.1:8765/qualquer?x=1 ")?.absoluteString, "http://127.0.0.1:8765")
        XCTAssertEqual(KoraURL.normalizar("https://Kora.Casa")?.absoluteString, "https://kora.casa")
        XCTAssertNil(KoraURL.normalizar(""))
        XCTAssertNil(KoraURL.normalizar("ftp://x"))
        XCTAssertEqual(KoraURL.webSocket(base: URL(string: "http://localhost:8000")!)?.absoluteString,
                       "ws://localhost:8000/ws/computador")
        XCTAssertEqual(KoraURL.webSocket(base: URL(string: "https://kora.casa")!)?.absoluteString,
                       "wss://kora.casa/ws/computador")
        XCTAssertEqual(KoraURL.chave(URL(string: "http://localhost:8000")!), "localhost:8000")
        XCTAssertEqual(KoraURL.chave(URL(string: "https://kora.casa")!), "kora.casa:443")
    }

    func testFormatos() {
        XCTAssertEqual(formatarCodigo("482913"), "482 913")
        XCTAssertEqual(formatarCodigo("12"), "12")
        XCTAssertEqual(formatarTempo(125), "2:05")
        XCTAssertEqual(formatarTempo(-3), "0:00")
    }

    func testEsperaDeReconexao() {
        XCTAssertEqual(ControladorKora.atrasoReconexao(1), 1)
        XCTAssertEqual(ControladorKora.atrasoReconexao(2), 2)
        XCTAssertEqual(ControladorKora.atrasoReconexao(4), 8)
        XCTAssertEqual(ControladorKora.atrasoReconexao(9), 10)
    }
}

final class ControladorTests: XCTestCase {
    var transporte: TransporteFalso!
    var cofre: CofreMemoria!
    var agora: Date!
    var agendados: [(TimeInterval, () -> Void)] = []
    var controlador: ControladorKora!
    var estados: [EstadoKora] = []

    override func setUp() {
        transporte = TransporteFalso()
        cofre = CofreMemoria()
        agora = Date(timeIntervalSince1970: 1_000_000)
        agendados = []
        estados = []
        controlador = novo(cofre: cofre)
    }

    func novo(cofre: CofreToken) -> ControladorKora {
        let c = ControladorKora(servidor: URL(string: "http://localhost:8000")!,
                                nomeAparelho: "MacBook do Augusto", versao: "1.0",
                                transporte: transporte, cofre: cofre,
                                relogio: { [unowned self] in self.agora },
                                agendar: { [unowned self] atraso, bloco in self.agendados.append((atraso, bloco)) })
        c.aoMudar = { [unowned self] e in self.estados.append(e) }
        return c
    }

    /// Faz o pareamento completo e devolve o token.
    @discardableResult
    func parear() -> String {
        controlador.iniciar()
        transporte.abrir()
        transporte.servidor(#"{"t":"codigo","codigo":"123456","expira_em":300}"#)
        transporte.servidor(#"{"t":"pareado","token":"segredo","aparelho":"ab12"}"#)
        transporte.servidor(#"{"t":"ok","aparelho":"ab12","nome":"MacBook do Augusto","sessao":false}"#)
        return "segredo"
    }

    func testSemTokenPedeCodigoEMostra() {
        controlador.iniciar()
        XCTAssertEqual(transporte.conectados.last?.absoluteString, "ws://localhost:8000/ws/computador")
        XCTAssertEqual(controlador.estado, .conectando)
        transporte.abrir()
        XCTAssertEqual(transporte.tipos, ["parear"])
        XCTAssertEqual(transporte.enviados[0]["nome"] as? String, "MacBook do Augusto")
        XCTAssertEqual(controlador.estado, .aguardandoCodigo)
        transporte.servidor(#"{"t":"codigo","codigo":"123456","expira_em":300}"#)
        XCTAssertEqual(controlador.estado, .mostrandoCodigo(codigo: "123456", expira: agora.addingTimeInterval(300)))
    }

    func testPareiaGuardaTokenEDepoisUsa() {
        var avisos: [String] = []
        controlador.aoAvisar = { avisos.append($0) }
        parear()
        XCTAssertEqual(cofre.ler("localhost:8000"), "segredo")
        XCTAssertEqual(controlador.estado, .pareado(nomeAparelho: "MacBook do Augusto", sessao: false))
        XCTAssertEqual(avisos, ["Pareado!"])

        // abre de novo (app reiniciado): apresenta o token, sem pedir código
        transporte = TransporteFalso()
        controlador = novo(cofre: cofre)
        controlador.iniciar()
        transporte.abrir()
        XCTAssertEqual(transporte.tipos, ["oi"])
        XCTAssertEqual(transporte.enviados[0]["token"] as? String, "segredo")
        XCTAssertEqual(transporte.enviados[0]["versao"] as? String, "1.0")
        transporte.servidor(#"{"t":"ok","aparelho":"ab12","nome":"MacBook do Augusto","sessao":true}"#)
        XCTAssertTrue(controlador.estado.sessaoAtiva)
    }

    func testSessaoLigaEDesliga() {
        parear()
        transporte.servidor(#"{"t":"sessao","ativa":true,"origem":"voz"}"#)
        XCTAssertTrue(controlador.estado.sessaoAtiva)
        transporte.servidor(#"{"t":"sessao","ativa":false,"origem":"voz"}"#)
        XCTAssertFalse(controlador.estado.sessaoAtiva)
        controlador.definirSessao(true)
        XCTAssertEqual(transporte.enviados.last?["t"] as? String, "sessao")
        XCTAssertEqual(transporte.enviados.last?["ativa"] as? Bool, true)
    }

    func testSessaoAntesDeParearEhIgnorada() {
        controlador.iniciar()
        transporte.abrir()
        transporte.servidor(#"{"t":"sessao","ativa":true,"origem":"voz"}"#)
        XCTAssertFalse(controlador.estado.sessaoAtiva)
        let antes = transporte.enviados.count
        controlador.definirSessao(true)
        XCTAssertEqual(transporte.enviados.count, antes)
    }

    func testTokenInvalidoApagaEPedeCodigo() {
        cofre.gravar("velho", chave: "localhost:8000")
        controlador.iniciar()
        transporte.abrir()
        transporte.servidor(#"{"t":"token_invalido"}"#)
        XCTAssertNil(cofre.ler("localhost:8000"))
        XCTAssertEqual(transporte.tipos, ["oi", "parear"])
        XCTAssertEqual(controlador.estado, .aguardandoCodigo)
    }

    func testCodigoVencidoPedeOutro() {
        controlador.iniciar()
        transporte.abrir()
        transporte.servidor(#"{"t":"codigo","codigo":"123456","expira_em":300}"#)
        agora = agora.addingTimeInterval(299)
        controlador.verificarValidade()
        XCTAssertEqual(transporte.tipos, ["parear"])
        agora = agora.addingTimeInterval(2)
        controlador.verificarValidade()
        XCTAssertEqual(transporte.tipos, ["parear", "novo_codigo"])
        XCTAssertEqual(controlador.estado, .aguardandoCodigo)
    }

    func testCodigoCanceladoAvisa() {
        var avisos: [String] = []
        controlador.aoAvisar = { avisos.append($0) }
        controlador.iniciar()
        transporte.abrir()
        transporte.servidor(#"{"t":"codigo","codigo":"123456","expira_em":300}"#)
        transporte.servidor(#"{"t":"codigo_cancelado"}"#)
        XCTAssertEqual(controlador.estado, .aguardandoCodigo)
        XCTAssertEqual(avisos.count, 1)
    }

    func testCaiuReconectaComEsperaCrescente() {
        parear()
        transporte.servidor(#"{"t":"sessao","ativa":true,"origem":"voz"}"#)
        transporte.cair("servidor desligou")
        XCTAssertEqual(controlador.estado, .semServidor(motivo: "servidor desligou"))
        XCTAssertEqual(agendados.count, 1)
        XCTAssertEqual(agendados[0].0, 1)

        // tenta de novo e falha: espera 2 s
        agendados.removeFirst().1()
        XCTAssertEqual(transporte.conectados.count, 2)
        transporte.cair("recusada")
        XCTAssertEqual(agendados.last?.0, 2)

        // volta: apresenta o token guardado e zera as tentativas
        agendados.removeFirst().1()
        transporte.abrir()
        XCTAssertEqual(controlador.tentativas, 0)
        XCTAssertEqual(transporte.tipos.last, "oi")
        transporte.servidor(#"{"t":"ok","aparelho":"ab12","nome":"MacBook do Augusto","sessao":false}"#)
        XCTAssertTrue(controlador.estado.estaPareado)
    }

    func testAvisosDeConexaoVelhaSaoIgnorados() {
        controlador.iniciar()
        let aoReceberVelho = transporte.aoReceber
        let aoFecharVelho = transporte.aoFechar
        controlador.trocarServidor(URL(string: "http://127.0.0.1:9000")!)
        XCTAssertEqual(transporte.conectados.last?.absoluteString, "ws://127.0.0.1:9000/ws/computador")
        aoReceberVelho?(#"{"t":"codigo","codigo":"999999","expira_em":300}"#)
        aoFecharVelho?("velha")
        XCTAssertEqual(controlador.estado, .conectando)
        XCTAssertTrue(agendados.isEmpty)
    }

    func testPararNaoReconecta() {
        parear()
        controlador.parar()
        transporte.cair("fechei")
        XCTAssertTrue(agendados.isEmpty)
        XCTAssertGreaterThanOrEqual(transporte.fechamentos, 1)
    }

    func testDesvincularApagaTokenEPedeCodigo() {
        parear()
        controlador.desvincular()
        XCTAssertNil(cofre.ler("localhost:8000"))
        XCTAssertEqual(Array(transporte.tipos.suffix(2)), ["desvincular", "parear"])
        XCTAssertEqual(controlador.estado, .aguardandoCodigo)
    }

    func testDesvinculadoPeloSite() {
        parear()
        transporte.servidor(#"{"t":"desvinculado"}"#)
        XCTAssertNil(cofre.ler("localhost:8000"))
        XCTAssertFalse(controlador.estado.estaPareado)
    }

    func testCofreQueFalhaGuardaNaMemoria() {
        controlador = novo(cofre: CofreQueFalha())
        parear()
        XCTAssertEqual(controlador.tokenNaMemoria, "segredo")
        transporte.cair()
        agendados.removeFirst().1()
        transporte.abrir()
        XCTAssertEqual(transporte.enviados.last?["token"] as? String, "segredo")
    }

    func testUmTokenPorServidor() {
        parear()
        controlador.trocarServidor(URL(string: "http://outra:8000")!)
        transporte.abrir()
        XCTAssertEqual(transporte.tipos.last, "parear")
        XCTAssertEqual(cofre.ler("localhost:8000"), "segredo")
    }
}
