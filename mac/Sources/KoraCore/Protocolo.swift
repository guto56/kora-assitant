import Foundation

/// O que o servidor da Kora manda para o app (kora/computador.py). Uma mensagem JSON por quadro.
public enum MensagemServidor: Equatable {
    case ok(aparelho: String, nome: String, sessao: Bool)
    case tokenInvalido
    case codigo(String, expiraEm: Int)
    case codigoCancelado
    case pareado(token: String, aparelho: String)
    case sessao(ativa: Bool, origem: String)
    case pong
    case desvinculado
    case erro(String)
    case desconhecida(String)

    public static func ler(_ bruto: String) -> MensagemServidor? {
        guard let dados = bruto.data(using: .utf8),
              let obj = (try? JSONSerialization.jsonObject(with: dados)) as? [String: Any],
              let tipo = obj["t"] as? String else { return nil }
        func texto(_ chave: String) -> String { obj[chave] as? String ?? "" }
        func sim(_ chave: String) -> Bool {
            if let v = obj[chave] as? Bool { return v }
            if let n = obj[chave] as? NSNumber { return n.boolValue }
            return false
        }
        func numero(_ chave: String) -> Int? {
            if let n = obj[chave] as? NSNumber { return n.intValue }
            return obj[chave] as? Int
        }
        switch tipo {
        case "ok":
            return .ok(aparelho: texto("aparelho"), nome: texto("nome"), sessao: sim("sessao"))
        case "token_invalido":
            return .tokenInvalido
        case "codigo":
            let cod = texto("codigo")
            guard cod.count == 6, cod.allSatisfy({ $0.isASCII && $0.isNumber }) else { return nil }
            return .codigo(cod, expiraEm: max(1, numero("expira_em") ?? 300))
        case "codigo_cancelado":
            return .codigoCancelado
        case "pareado":
            let token = texto("token")
            guard !token.isEmpty else { return nil }
            return .pareado(token: token, aparelho: texto("aparelho"))
        case "sessao":
            return .sessao(ativa: sim("ativa"), origem: texto("origem"))
        case "pong":
            return .pong
        case "desvinculado":
            return .desvinculado
        case "erro":
            return .erro(texto("d"))
        default:
            return .desconhecida(tipo)
        }
    }
}

/// O que o app manda para o servidor.
public enum MensagemApp: Equatable {
    case oi(token: String, nome: String, versao: String)
    case parear(nome: String)
    case novoCodigo
    case sessao(Bool)
    case ping
    case desvincular

    public var objeto: [String: Any] {
        switch self {
        case let .oi(token, nome, versao): return ["t": "oi", "token": token, "nome": nome, "versao": versao]
        case let .parear(nome): return ["t": "parear", "nome": nome]
        case .novoCodigo: return ["t": "novo_codigo"]
        case let .sessao(ativa): return ["t": "sessao", "ativa": ativa]
        case .ping: return ["t": "ping"]
        case .desvincular: return ["t": "desvincular"]
        }
    }

    public var json: String {
        let dados = (try? JSONSerialization.data(withJSONObject: objeto, options: [.sortedKeys])) ?? Data("{}".utf8)
        return String(data: dados, encoding: .utf8) ?? "{}"
    }
}

/// Endereços: o que a pessoa digita ("localhost:8000") vira a base http e o WebSocket do app.
public enum KoraURL {
    public static let padrao = URL(string: "http://localhost:8000")!

    /// "localhost:8000", "http://127.0.0.1:8000/", "https://kora.casa" -> base sem caminho. nil se não der.
    public static func normalizar(_ texto: String) -> URL? {
        var t = texto.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !t.isEmpty else { return nil }
        if !t.contains("://") { t = "http://" + t }
        guard var partes = URLComponents(string: t),
              let esquema = partes.scheme?.lowercased(), ["http", "https"].contains(esquema),
              let host = partes.host, !host.isEmpty else { return nil }
        partes.scheme = esquema
        partes.host = host.lowercased()
        partes.path = ""
        partes.query = nil
        partes.fragment = nil
        partes.user = nil
        partes.password = nil
        return partes.url
    }

    /// http://localhost:8000 -> ws://localhost:8000/ws/computador (https -> wss)
    public static func webSocket(base: URL) -> URL? {
        guard var partes = URLComponents(url: base, resolvingAgainstBaseURL: false) else { return nil }
        switch partes.scheme?.lowercased() {
        case "https": partes.scheme = "wss"
        case "http": partes.scheme = "ws"
        default: return nil
        }
        partes.path = "/ws/computador"
        partes.query = nil
        partes.fragment = nil
        return partes.url
    }

    /// Chave do token no Keychain: um token por servidor (host:porta).
    public static func chave(_ base: URL) -> String {
        let host = base.host ?? "?"
        let porta = base.port ?? (base.scheme == "https" ? 443 : 80)
        return "\(host):\(porta)"
    }
}

/// "482913" -> "482 913"
public func formatarCodigo(_ codigo: String) -> String {
    guard codigo.count == 6 else { return codigo }
    let meio = codigo.index(codigo.startIndex, offsetBy: 3)
    return "\(codigo[..<meio]) \(codigo[meio...])"
}

/// 125 -> "2:05"
public func formatarTempo(_ segundos: Int) -> String {
    let s = max(0, segundos)
    return String(format: "%d:%02d", s / 60, s % 60)
}
