import Foundation
import Security
import KoraCore

/// Guarda o token do pareamento no Keychain do Mac (um item por servidor).
/// O app é assinado "ad-hoc" (sem conta paga da Apple), e cada versão nova tem outra assinatura.
/// Para o Keychain não perguntar "permitir acesso?" a cada atualização, o item libera leitura
/// para qualquer app da sua conta — na prática igual a um arquivo só seu, como o resto da Kora.
final class CofreKeychain: CofreToken {
    static let servico = "com.kora.mac.token"
    private(set) var ultimoErro: OSStatus = errSecSuccess

    private func base(_ chave: String) -> [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: CofreKeychain.servico,
            kSecAttrAccount as String: chave,
        ]
    }

    func ler(_ chave: String) -> String? {
        var q = base(chave)
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var saida: CFTypeRef?
        let st = SecItemCopyMatching(q as CFDictionary, &saida)
        ultimoErro = st
        guard st == errSecSuccess, let dados = saida as? Data else { return nil }
        return String(data: dados, encoding: .utf8)
    }

    @discardableResult
    func gravar(_ token: String, chave: String) -> Bool {
        apagar(chave)
        var q = base(chave)
        q[kSecValueData as String] = Data(token.utf8)
        q[kSecAttrLabel as String] = "Kora (pareamento do Mac)"
        if let acesso = CofreKeychain.acessoLivre() {
            q[kSecAttrAccess as String] = acesso
        }
        var st = SecItemAdd(q as CFDictionary, nil)
        if st != errSecSuccess {
            // sem o acesso livre (ex.: Keychain antigo recusou); tenta o padrão
            q.removeValue(forKey: kSecAttrAccess as String)
            st = SecItemAdd(q as CFDictionary, nil)
        }
        ultimoErro = st
        return st == errSecSuccess
    }

    func apagar(_ chave: String) {
        SecItemDelete(base(chave) as CFDictionary)
    }

    /// Acesso que não depende da assinatura do app (sobrevive às atualizações sem perguntar).
    private static func acessoLivre() -> SecAccess? {
        var acesso: SecAccess?
        guard SecAccessCreate("Kora" as CFString, nil, &acesso) == errSecSuccess, let acesso else { return nil }
        guard let lista = SecAccessCopyMatchingACLList(acesso, kSecACLAuthorizationDecrypt) as? [SecACL] else {
            return acesso
        }
        for acl in lista {
            _ = SecACLSetContents(acl, nil, "Kora" as CFString, [])
        }
        return acesso
    }
}
