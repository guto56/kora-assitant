import Foundation
import KoraCore

/// Só para os testes ponta a ponta: com KORA_ESTADO_ARQUIVO, o app escreve o estado num JSON a cada mudança.
enum Depuracao {
    static let arquivo: URL? = ProcessInfo.processInfo.environment["KORA_ESTADO_ARQUIVO"].map { URL(fileURLWithPath: $0) }

    static func registrar(_ estado: EstadoKora, controlador: ControladorKora, ilhaVisivel: Bool, cofre: String) {
        guard let arquivo else { return }
        var obj: [String: Any] = [
            "estado": estado.nome,
            "resumo": estado.resumo,
            "sessao": estado.sessaoAtiva,
            "ilha": ilhaVisivel,
            "cofre": cofre,
            "servidor": controlador.servidor.absoluteString,
            "pid": Int(ProcessInfo.processInfo.processIdentifier),
            "tentativas": controlador.tentativas,
        ]
        if let codigo = estado.codigo { obj["codigo"] = codigo }
        if let dados = try? JSONSerialization.data(withJSONObject: obj, options: [.sortedKeys]) {
            try? dados.write(to: arquivo, options: .atomic)
        }
    }
}
