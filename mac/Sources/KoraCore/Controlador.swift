import Foundation

/// Em que pé o app está. A tela (ícone, ilha, janela do código) só desenha isto.
public enum EstadoKora: Equatable {
    /// Sem conexão com o servidor da Kora (ele está desligado, ou o endereço está errado).
    case semServidor(motivo: String)
    /// Abrindo a conexão / apresentando o token.
    case conectando
    /// Conectado mas sem token: pedimos um código e estamos esperando ele chegar.
    case aguardandoCodigo
    /// Código na tela, esperando a pessoa digitar nos Ajustes da Kora.
    case mostrandoCodigo(codigo: String, expira: Date)
    /// Pareado. `sessao` = a Kora está "conectada no computador" agora (mascote aceso).
    case pareado(nomeAparelho: String, sessao: Bool)

    public var sessaoAtiva: Bool {
        if case let .pareado(_, sessao) = self { return sessao }
        return false
    }

    public var estaPareado: Bool {
        if case .pareado = self { return true }
        return false
    }

    public var codigo: String? {
        if case let .mostrandoCodigo(codigo, _) = self { return codigo }
        return nil
    }

    /// Texto curto para o menu e para depuração.
    public var resumo: String {
        switch self {
        case let .semServidor(motivo): return "sem servidor: \(motivo)"
        case .conectando: return "conectando"
        case .aguardandoCodigo: return "aguardando código"
        case let .mostrandoCodigo(codigo, _): return "código \(codigo)"
        case let .pareado(_, sessao): return sessao ? "conectada" : "pareado"
        }
    }

    /// Nome curto do estado (usado no arquivo de depuração dos testes ponta a ponta).
    public var nome: String {
        switch self {
        case .semServidor: return "sem_servidor"
        case .conectando: return "conectando"
        case .aguardandoCodigo: return "aguardando_codigo"
        case .mostrandoCodigo: return "codigo"
        case let .pareado(_, sessao): return sessao ? "sessao" : "pareado"
        }
    }
}

/// Onde o token do pareamento fica guardado (no app: Keychain).
public protocol CofreToken: AnyObject {
    func ler(_ chave: String) -> String?
    @discardableResult func gravar(_ token: String, chave: String) -> Bool
    func apagar(_ chave: String)
}

/// Guarda em memória. Usado nos testes e como reserva se o Keychain recusar.
public final class CofreMemoria: CofreToken {
    public private(set) var itens: [String: String] = [:]
    public init() {}
    public func ler(_ chave: String) -> String? { itens[chave] }
    @discardableResult public func gravar(_ token: String, chave: String) -> Bool {
        itens[chave] = token
        return true
    }
    public func apagar(_ chave: String) { itens[chave] = nil }
}

/// O cano até o servidor (no app: URLSessionWebSocketTask). Todos os avisos chegam na fila principal.
public protocol Transporte: AnyObject {
    var aoAbrir: (() -> Void)? { get set }
    var aoReceber: ((String) -> Void)? { get set }
    var aoFechar: ((String) -> Void)? { get set }
    func conectar(_ url: URL)
    func enviar(_ texto: String)
    func fechar()
}

/// Cérebro do app: conecta, pareia, guarda o token, reconecta sozinho e acompanha a sessão.
/// Não sabe nada de tela; quem desenha escuta `aoMudar`.
public final class ControladorKora {
    public private(set) var estado: EstadoKora = .semServidor(motivo: "ainda não conectou") {
        didSet { if estado != oldValue { aoMudar?(estado) } }
    }
    public var aoMudar: ((EstadoKora) -> Void)?
    /// Avisos de uma vez só (ex.: "Pareado!", "Código cancelado"), para a tela mostrar.
    public var aoAvisar: ((String) -> Void)?

    public private(set) var servidor: URL
    public let nomeAparelho: String
    public let versao: String
    public private(set) var tentativas = 0
    /// Vem do Keychain; se ele falhar, fica só aqui até o app fechar.
    public private(set) var tokenNaMemoria: String?
    public private(set) var aparelho: String?

    private let transporte: Transporte
    private let cofre: CofreToken
    private let relogio: () -> Date
    private let agendar: (TimeInterval, @escaping () -> Void) -> Void
    private var ativo = false
    private var conectado = false
    /// Sobe a cada conexão nova; avisos de conexões velhas são ignorados.
    private var geracao = 0
    private var reconexaoMarcada = false

    public init(servidor: URL,
                nomeAparelho: String,
                versao: String,
                transporte: Transporte,
                cofre: CofreToken,
                relogio: @escaping () -> Date = Date.init,
                agendar: @escaping (TimeInterval, @escaping () -> Void) -> Void = { atraso, bloco in
                    DispatchQueue.main.asyncAfter(deadline: .now() + atraso, execute: bloco)
                }) {
        self.servidor = servidor
        self.nomeAparelho = nomeAparelho
        self.versao = versao
        self.transporte = transporte
        self.cofre = cofre
        self.relogio = relogio
        self.agendar = agendar
    }

    /// Espera entre tentativas: 1, 2, 4, 8 e depois 10 segundos.
    public static func atrasoReconexao(_ tentativa: Int) -> TimeInterval {
        let t = max(1, tentativa)
        return min(10, pow(2, Double(t - 1)))
    }

    private var chave: String { KoraURL.chave(servidor) }

    public var token: String? { cofre.ler(chave) ?? tokenNaMemoria }

    public func iniciar() {
        ativo = true
        abrir()
    }

    public func parar() {
        ativo = false
        geracao += 1
        conectado = false
        transporte.fechar()
        estado = .semServidor(motivo: "app parado")
    }

    /// Troca o endereço da Kora (menu "Endereço da Kora…"). Cada servidor tem seu próprio token.
    public func trocarServidor(_ novo: URL) {
        servidor = novo
        tokenNaMemoria = nil
        aparelho = nil
        tentativas = 0
        geracao += 1
        conectado = false
        transporte.fechar()
        if ativo { abrir() }
    }

    public func pedirNovoCodigo() {
        guard conectado, token == nil else { return }
        enviar(.novoCodigo)
        estado = .aguardandoCodigo
    }

    /// Menu "Conectar agora" / "Desconectar".
    public func definirSessao(_ ativa: Bool) {
        guard conectado, estado.estaPareado else { return }
        enviar(.sessao(ativa))
    }

    /// Menu "Desvincular este Mac": o servidor esquece este app e ele volta a mostrar código.
    public func desvincular() {
        if conectado, estado.estaPareado {
            enviar(.desvincular)
        }
        esquecerToken()
        if conectado {
            enviar(.parear(nome: nomeAparelho))
            estado = .aguardandoCodigo
        }
    }

    /// Chamado de tempo em tempo pela tela: código vencido vira pedido de código novo.
    public func verificarValidade() {
        if case let .mostrandoCodigo(_, expira) = estado, relogio() >= expira {
            pedirNovoCodigo()
        }
    }

    // MARK: - conexão

    private func abrir() {
        guard ativo, let url = KoraURL.webSocket(base: servidor) else {
            estado = .semServidor(motivo: "endereço inválido")
            return
        }
        geracao += 1
        let minha = geracao
        conectado = false
        reconexaoMarcada = false
        if case .semServidor = estado, tentativas == 0 { estado = .conectando }
        transporte.aoAbrir = { [weak self] in
            guard let self, self.geracao == minha else { return }
            self.aberto()
        }
        transporte.aoReceber = { [weak self] texto in
            guard let self, self.geracao == minha else { return }
            self.receber(texto)
        }
        transporte.aoFechar = { [weak self] motivo in
            guard let self, self.geracao == minha else { return }
            self.fechou(motivo)
        }
        transporte.conectar(url)
    }

    private func aberto() {
        conectado = true
        tentativas = 0
        if let token {
            estado = .conectando
            enviar(.oi(token: token, nome: nomeAparelho, versao: versao))
        } else {
            estado = .aguardandoCodigo
            enviar(.parear(nome: nomeAparelho))
        }
    }

    private func fechou(_ motivo: String) {
        conectado = false
        geracao += 1  // nada mais desta conexão conta
        guard ativo else { return }
        tentativas += 1
        estado = .semServidor(motivo: motivo.isEmpty ? "sem conexão" : motivo)
        marcarReconexao()
    }

    private func marcarReconexao() {
        guard !reconexaoMarcada else { return }
        reconexaoMarcada = true
        let espera = ControladorKora.atrasoReconexao(tentativas)
        let minha = geracao
        agendar(espera) { [weak self] in
            guard let self, self.ativo, self.geracao == minha else { return }
            self.abrir()
        }
    }

    private func enviar(_ m: MensagemApp) {
        transporte.enviar(m.json)
    }

    private func esquecerToken() {
        cofre.apagar(chave)
        tokenNaMemoria = nil
        aparelho = nil
    }

    // MARK: - mensagens do servidor

    private func receber(_ texto: String) {
        guard let m = MensagemServidor.ler(texto) else { return }
        switch m {
        case let .ok(aparelho, nome, sessao):
            self.aparelho = aparelho
            estado = .pareado(nomeAparelho: nome.isEmpty ? nomeAparelho : nome, sessao: sessao)
        case .tokenInvalido:
            // O servidor esqueceu este Mac (desvinculado pelo site, ou dados apagados): volta pro código.
            esquecerToken()
            estado = .aguardandoCodigo
            enviar(.parear(nome: nomeAparelho))
        case let .codigo(codigo, expiraEm):
            if !estado.estaPareado {
                estado = .mostrandoCodigo(codigo: codigo, expira: relogio().addingTimeInterval(TimeInterval(expiraEm)))
            }
        case .codigoCancelado:
            if !estado.estaPareado {
                estado = .aguardandoCodigo
                aoAvisar?("Código cancelado. Peça um novo no menu.")
            }
        case let .pareado(token, aparelho):
            if !cofre.gravar(token, chave: chave) { tokenNaMemoria = token }
            self.aparelho = aparelho
            aoAvisar?("Pareado!")
        case let .sessao(ativa, _):
            if case let .pareado(nome, _) = estado {
                estado = .pareado(nomeAparelho: nome, sessao: ativa)
            }
        case .desvinculado:
            esquecerToken()
            estado = .aguardandoCodigo
            aoAvisar?("Este Mac foi desvinculado da Kora.")
            // o servidor fecha a conexão; ao reconectar sem token, pedimos código
        case .pong, .erro, .desconhecida:
            break
        }
    }
}
