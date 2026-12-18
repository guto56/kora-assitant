"""Conexões HTTP compartilhadas (kora/rede.py): um contexto TLS só e keep-alive de 2 min.

Rodar:  python tests/test_rede.py
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path

os.environ["KORA_DADOS"] = tempfile.mkdtemp(prefix="kora-teste-")
os.environ.update({"OPENROUTER_API_KEY": "", "ELEVENLABS_API_KEY": "", "CARTESIA_API_KEY": "", "HA_URL": "",
                   "KORA_APRENDER": "off"})
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402

fail = 0


def check(ok: bool, nome: str, extra: str = "") -> None:
    global fail
    fail += not ok
    print("ok  " if ok else "FAIL", nome, extra)


def pool(c: httpx.AsyncClient):
    return getattr(getattr(c, "_transport", None), "_pool", None)


async def main() -> None:
    import server  # noqa: F401  (importa tudo, como na vida real)
    from kora import llm, rede, tts
    from kora.integrations import webhooks
    from kora.integrations.homeassistant import ha
    from kora.skills import agenda, casa, clima, musica

    clientes = {"llm": llm.http, "tts": tts.http, "clima": clima._http, "musica": musica._http,
                "agenda": agenda._http, "casa": casa._http, "webhooks": webhooks.http, "casa (HA)": ha.http}
    ctx = rede.contexto_tls()
    if pool(llm.http) is not None and hasattr(pool(llm.http), "_ssl_context"):
        outros = [n for n, c in clientes.items() if pool(c)._ssl_context is not ctx]
        check(not outros, "todos os clientes usam o mesmo contexto TLS", str(outros))
        check(pool(clima._http)._keepalive_expiry == rede.KEEPALIVE_S, "skills guardam a conexão por 2 min")
        check(pool(llm.http)._keepalive_expiry == 300, "IA e voz continuam com 5 min")
    else:
        print("pula a conferência por dentro do httpx (versão diferente)")
    check(rede.contexto_tls() is ctx, "o contexto TLS é criado uma vez só")

    # cliente com transporte próprio (testes, casa) continua funcionando
    m = rede.cliente(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="oi")))
    r = await m.get("https://exemplo.invalid/")
    check(r.text == "oi", "aceita transporte próprio")
    await m.aclose()


asyncio.run(main())
print(f"{fail} falharam" if fail else "todos passaram")
sys.exit(1 if fail else 0)
