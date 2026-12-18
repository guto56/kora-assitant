import Foundation
import KoraCore

/// Ajustes do app. KORA_SERVIDOR (variável de ambiente) vence o que foi salvo no menu.
enum Config {
    static let chaveServidor = "servidor"
    static let chaveIlha = "mostrarIlha"

    static var servidor: URL {
        if let env = ProcessInfo.processInfo.environment["KORA_SERVIDOR"], let url = KoraURL.normalizar(env) {
            return url
        }
        if let salvo = UserDefaults.standard.string(forKey: chaveServidor), let url = KoraURL.normalizar(salvo) {
            return url
        }
        return KoraURL.padrao
    }

    static func salvarServidor(_ url: URL) {
        UserDefaults.standard.set(url.absoluteString, forKey: chaveServidor)
    }

    static var mostrarIlha: Bool {
        get { UserDefaults.standard.object(forKey: chaveIlha) as? Bool ?? true }
        set { UserDefaults.standard.set(newValue, forKey: chaveIlha) }
    }

    /// "1.0 (a1b2c3d4e5f6)": versão + impressão do código-fonte que o ./kora.sh usa para saber se precisa atualizar.
    static var versao: String {
        let info = Bundle.main.infoDictionary ?? [:]
        let curta = info["CFBundleShortVersionString"] as? String ?? "dev"
        if let fonte = info["KoraVersaoFonte"] as? String, !fonte.isEmpty, !fonte.hasPrefix("__") {
            return "\(curta) (\(fonte))"
        }
        return curta
    }

    static var nomeDoMac: String {
        Host.current().localizedName ?? "Mac"
    }

    static var estaNumPacote: Bool {
        Bundle.main.bundleURL.pathExtension == "app"
    }
}
