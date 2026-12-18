"""Proteção do servidor HTTP da Kora (middleware ASGI puro, não atrapalha o streaming).

  - Host: só responde para localhost (e para os endereços de KORA_HOSTS, quando a caixinha de
    verdade estiver em outro aparelho da rede). Barra "DNS rebinding": um site que aponta o nome
    dele para 127.0.0.1 para falar com a Kora pelo navegador de quem está em casa.
  - Outros sites: pedido que muda alguma coisa (POST, DELETE...) com Origin de outro endereço, ou
    que o navegador marca como cross-site, é recusado (CSRF). A Kora não libera CORS para ninguém.
  - Tamanho: corpo grande demais é recusado antes de ler (áudio até ~2 MB, o resto bem menos).
  - Limite de pedidos: cada endereço tem um teto de pedidos por minuto (KORA_LIMITE_MINUTO).
  - Cabeçalhos: a página não abre dentro de outro site (clickjacking) e o navegador não adivinha tipo.
"""
from __future__ import annotations

import json
import os
import time
from collections import defaultdict, deque
from urllib.parse import urlsplit

HOSTS_LOCAIS = {"localhost", "127.0.0.1", "::1"}
HOSTS_EXTRAS = {h.strip().lower() for h in os.getenv("KORA_HOSTS", "").split(",") if h.strip()}

# Corpo máximo por rota (bytes). O resto dos POST: PADRAO.
LIMITES_CORPO = {
    "/api/kora/voz": 2_000_000,          # WAV de até ~30 s em base64 + histórico
    "/api/gravar": 600_000,              # até ~10 s
    "/api/aprender/perdido": 300_000,    # até ~6 s
}
CORPO_PADRAO = 256_000

SEGUROS = {"GET", "HEAD", "OPTIONS"}


def _host(netloc: str) -> str:
    h = netloc.strip().lower()
    if h.startswith("["):
        return h[1:].split("]", 1)[0]
    return h.rsplit(":", 1)[0] if h.count(":") == 1 else h


def host_permitido(netloc: str) -> bool:
    h = _host(netloc)
    return h in HOSTS_LOCAIS or h in HOSTS_EXTRAS


class Limite:
    """Janela deslizante de 60 s por endereço, só para pedidos que gastam (POST/DELETE em /api)."""

    def __init__(self, por_minuto: int) -> None:
        self.por_minuto = por_minuto
        self._vezes: dict[str, deque] = defaultdict(deque)

    def permite(self, quem: str) -> bool:
        agora = time.monotonic()
        fila = self._vezes[quem]
        while fila and agora - fila[0] > 60:
            fila.popleft()
        if len(fila) >= self.por_minuto:
            return False
        fila.append(agora)
        if len(self._vezes) > 1000:  # não cresce para sempre
            for k in [k for k, v in self._vezes.items() if not v]:
                self._vezes.pop(k, None)
        return True

    def reiniciar(self) -> None:
        self._vezes.clear()


limite = Limite(int(os.getenv("KORA_LIMITE_MINUTO", "60") or 60))

_CABECALHOS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"content-security-policy", b"frame-ancestors 'none'"),
]


async def _recusa(send, status: int, detalhe: str) -> None:
    corpo = json.dumps({"detail": detalhe}, ensure_ascii=False).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json; charset=utf-8"),
                            (b"content-length", str(len(corpo)).encode()), *_CABECALHOS]})
    await send({"type": "http.response.body", "body": corpo})


class _Grande(Exception):
    pass


class Guarda:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        metodo, caminho = scope.get("method", "GET").upper(), scope.get("path", "")
        host = headers.get("host", "")

        if not host_permitido(host):
            return await _recusa(send, 403, "a Kora só responde neste computador")

        if metodo not in SEGUROS:
            origin = headers.get("origin", "")
            if origin and (origin == "null" or urlsplit(origin).netloc.lower() != host.lower()):
                return await _recusa(send, 403, "pedido de outro site recusado")
            if headers.get("sec-fetch-site", "") in ("cross-site", "same-site"):
                return await _recusa(send, 403, "pedido de outro site recusado")
            if caminho.startswith("/api/"):
                cliente = (scope.get("client") or ("?", 0))[0]
                if not limite.permite(cliente):
                    return await _recusa(send, 429, "muitos pedidos, espere um pouco")

        maximo = LIMITES_CORPO.get(caminho, CORPO_PADRAO)
        try:
            tamanho = int(headers.get("content-length") or 0)
        except ValueError:
            return await _recusa(send, 400, "tamanho inválido")
        if tamanho > maximo:
            return await _recusa(send, 413, "pedido grande demais")

        lido = 0
        comecou = False

        async def receive_limitado():
            nonlocal lido
            msg = await receive()
            if msg["type"] == "http.request":
                lido += len(msg.get("body", b""))
                if lido > maximo:
                    raise _Grande()
            return msg

        async def send_com_cabecalhos(msg):
            nonlocal comecou
            if msg["type"] == "http.response.start":
                comecou = True
                existentes = {k.lower() for k, _ in msg.get("headers", [])}
                msg = {**msg, "headers": [*msg.get("headers", []),
                                          *[(k, v) for k, v in _CABECALHOS if k not in existentes]]}
            await send(msg)

        try:
            await self.app(scope, receive_limitado, send_com_cabecalhos)
        except _Grande:
            if not comecou:
                await _recusa(send, 413, "pedido grande demais")
