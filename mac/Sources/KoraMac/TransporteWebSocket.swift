import Foundation
import KoraCore

/// WebSocket até o servidor da Kora (URLSessionWebSocketTask). Tudo é entregue na fila principal.
final class TransporteWebSocket: NSObject, Transporte, URLSessionWebSocketDelegate {
    var aoAbrir: (() -> Void)?
    var aoReceber: ((String) -> Void)?
    var aoFechar: ((String) -> Void)?

    private var sessao: URLSession?
    private var tarefa: URLSessionWebSocketTask?
    private var batimento: Timer?
    private var terminada = true

    func conectar(_ url: URL) {
        largar()
        let cfg = URLSessionConfiguration.ephemeral
        cfg.waitsForConnectivity = false
        cfg.timeoutIntervalForRequest = 10
        let s = URLSession(configuration: cfg, delegate: self, delegateQueue: OperationQueue.main)
        var pedido = URLRequest(url: url)
        pedido.timeoutInterval = 10
        let t = s.webSocketTask(with: pedido)
        t.maximumMessageSize = 64 * 1024
        sessao = s
        tarefa = t
        terminada = false
        t.resume()
        ouvir(t)
    }

    func enviar(_ texto: String) {
        guard let t = tarefa else { return }
        t.send(.string(texto)) { [weak self] erro in
            guard let erro else { return }
            DispatchQueue.main.async { self?.terminou(t, erro.localizedDescription) }
        }
    }

    func fechar() {
        largar()
    }

    /// Fecha sem avisar ninguém (quem pediu já sabe).
    private func largar() {
        batimento?.invalidate()
        batimento = nil
        terminada = true
        tarefa?.cancel(with: .normalClosure, reason: nil)
        tarefa = nil
        sessao?.invalidateAndCancel()
        sessao = nil
    }

    private func ouvir(_ t: URLSessionWebSocketTask) {
        t.receive { [weak self] resultado in
            DispatchQueue.main.async {
                guard let self, t === self.tarefa else { return }
                switch resultado {
                case let .success(mensagem):
                    switch mensagem {
                    case let .string(texto):
                        self.aoReceber?(texto)
                    case let .data(dados):
                        if let texto = String(data: dados, encoding: .utf8) { self.aoReceber?(texto) }
                    @unknown default:
                        break
                    }
                    if t === self.tarefa { self.ouvir(t) }
                case let .failure(erro):
                    self.terminou(t, erro.localizedDescription)
                }
            }
        }
    }

    private func terminou(_ t: URLSessionWebSocketTask, _ motivo: String) {
        guard t === tarefa, !terminada else { return }
        largar()
        aoFechar?(motivo)
    }

    // MARK: URLSessionWebSocketDelegate (fila principal)

    func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask, didOpenWithProtocol protocolo: String?) {
        guard webSocketTask === tarefa else { return }
        // ping de 15 em 15 s: se o servidor sumir sem fechar direito, a gente percebe e reconecta
        batimento?.invalidate()
        batimento = Timer.scheduledTimer(withTimeInterval: 15, repeats: true) { [weak self] _ in
            guard let self, let t = self.tarefa else { return }
            t.sendPing { erro in
                guard let erro else { return }
                DispatchQueue.main.async { self.terminou(t, erro.localizedDescription) }
            }
        }
        aoAbrir?()
    }

    func urlSession(_ session: URLSession, webSocketTask: URLSessionWebSocketTask,
                    didCloseWith closeCode: URLSessionWebSocketTask.CloseCode, reason: Data?) {
        let texto = reason.flatMap { String(data: $0, encoding: .utf8) } ?? ""
        terminou(webSocketTask, texto.isEmpty ? "conexão fechada (\(closeCode.rawValue))" : texto)
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        guard let t = task as? URLSessionWebSocketTask else { return }
        terminou(t, error?.localizedDescription ?? "conexão encerrada")
    }
}
