"""Segurança do servidor da Kora (kora/protecao.py e o filtro de log de kora/seguranca.py).

  - só responde para localhost (barra DNS rebinding: Host de outro site);
  - recusa pedidos de outros sites (Origin diferente, Sec-Fetch-Site cross-site);
  - recusa corpo grande demais e histórico enorme; limite de pedidos por minuto;
  - cabeçalhos contra clickjacking; nenhuma chave no /api/health;
  - log sem chaves, tokens, códigos de login nem o que a pessoa falou.

Rodar:  python tests/test_seguranca_servidor.py
"""
from __future__ import annotations

import asyncio
import io
import logging
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("KORA_DADOS", tempfile.mkdtemp(prefix="kora-teste-"))
os.environ.setdefault("KORA_DADOS_APRENDER", tempfile.mkdtemp(prefix="kora-teste-aprender-"))
sys.path.insert(0, str(ROOT))
for k in ("ELEVENLABS_API_KEY", "CARTESIA_API_KEY", "HA_URL", "HA_TOKEN"):
    os.environ[k] = ""
os.environ["OPENROUTER_API_KEY"] = "sk-or-v1-chavedeteste0123456789abcdef"

import httpx  # noqa: E402

import server  # noqa: E402
from kora import aprender, seguranca  # noqa: E402

aprender.disparar_treino = lambda motivo="": False  # o teste não treina de verdade


def _cliente(host: str = "localhost"):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url=f"http://{host}")


def test_servidor_so_local_e_sem_outros_sites() -> None:
    async def go():
        async with _cliente() as c:
            r = await c.post("/api/kora", json={"text": "oi", "tts": "browser"},
                             headers={"Origin": "https://site-malicioso.com"})
            assert r.status_code == 403, r.status_code
            r = await c.post("/api/kora", json={"text": "oi", "tts": "browser"}, headers={"Sec-Fetch-Site": "cross-site"})
            assert r.status_code == 403, r.status_code
            r = await c.delete("/api/aprender", headers={"Origin": "http://evil.localhost.com"})
            assert r.status_code == 403
            r = await c.post("/api/aprender/treinar", headers={"Origin": "http://localhost", "Sec-Fetch-Site": "same-origin"})
            assert r.status_code == 200, r.text
            r = await c.get("/api/health")
            assert r.headers.get("x-frame-options") == "DENY" and r.headers.get("x-content-type-options") == "nosniff"
            assert "sk-or" not in r.text and os.environ["OPENROUTER_API_KEY"] not in r.text
        async with _cliente("kora.atacante.com") as c:  # DNS rebinding: Host de outro site
            assert (await c.get("/api/health")).status_code == 403
            assert (await c.get("/")).status_code == 403
    asyncio.run(go())


def test_limites_de_tamanho_e_de_pedidos() -> None:
    async def go():
        async with _cliente() as c:
            r = await c.post("/api/kora", content=b'{"text":"' + b"a" * 300_000 + b'"}',
                             headers={"content-type": "application/json"})
            assert r.status_code == 413, r.status_code
            r = await c.post("/api/kora", json={"text": "a" * 2001, "tts": "browser"})
            assert r.status_code == 422
            r = await c.post("/api/kora", json={"text": "oi", "history": [{"role": "user", "content": "x"}] * 200})
            assert r.status_code == 422, r.status_code
            server.limite.reiniciar()
            codigos = [(await c.post("/api/aprender/treinar")).status_code for _ in range(server.limite.por_minuto + 5)]
            assert codigos.count(429) >= 5, codigos
            server.limite.reiniciar()
    asyncio.run(go())


def test_log_sem_segredos() -> None:
    buf = io.StringIO()
    h = logging.StreamHandler(buf)
    lg = logging.getLogger("kora.teste")
    lg.addHandler(h)
    seguranca.proteger_log()
    h.addFilter(seguranca.FiltroLog())
    chave = os.environ["OPENROUTER_API_KEY"]
    lg.warning("falhou com %s", chave)
    lg.warning('GET /oauth/musica/callback?code=abc123segredo&state=xyz789 HTTP/1.1')
    lg.warning("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.x")
    out = buf.getvalue()
    assert chave not in out and "abc123segredo" not in out and "xyz789" not in out and "eyJhbGci" not in out, out
    assert seguranca.fala_log("minha senha é 1234") == "<18 letras>"  # o que a pessoa fala fica fora do log
    lg.removeHandler(h)


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok  ", name)
            except AssertionError as exc:
                failed += 1
                print("FALHOU", name, exc)
    print("todos passaram" if not failed else f"{failed} falharam")
    sys.exit(1 if failed else 0)
