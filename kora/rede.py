"""Conexões HTTP da Kora com a internet (OpenRouter, voz, clima, Spotify, Google, casa...).

Cada httpx.AsyncClient criado do jeito padrão monta o seu próprio contexto TLS e lê de novo
todos os certificados: ~30 ms e ~1,7 MB por cliente, e a Kora tem uns oito. Aqui todos usam um
contexto só (o servidor liga ~0,2 s mais rápido e usa ~13 MB a menos), guardam a conexão aberta
por 2 minutos entre um pedido e outro (o padrão do httpx é 5 s, e cada conexão nova custa um
handshake TLS, ~0,2-0,3 s daqui até os servidores lá fora).
"""
from __future__ import annotations

import ssl

import httpx

KEEPALIVE_S = 120

_tls: ssl.SSLContext | None = None


def contexto_tls() -> ssl.SSLContext:
    """O mesmo contexto que o httpx montaria sozinho (certifi, ou SSL_CERT_FILE/SSL_CERT_DIR), criado uma vez."""
    global _tls
    if _tls is None:
        criar = getattr(httpx, "create_ssl_context", None)
        if criar is not None:
            _tls = criar()
        else:  # httpx antigo
            import certifi
            _tls = ssl.create_default_context(cafile=certifi.where())
    return _tls


def cliente(**kw) -> httpx.AsyncClient:
    """httpx.AsyncClient com o contexto TLS compartilhado e keep-alive de 2 min.
    Aceita os mesmos argumentos do httpx (timeout, base_url, auth, transport...)."""
    kw.setdefault("verify", contexto_tls())
    kw.setdefault("limits", httpx.Limits(max_keepalive_connections=10, keepalive_expiry=KEEPALIVE_S))
    return httpx.AsyncClient(**kw)

