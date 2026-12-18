"""Casa (Home Assistant) conectada como nos apps: endereço + "Conectar", login oficial do Home
Assistant, volta conectada, token renovado sozinho e desconectar revogando o acesso.
O Home Assistant é simulado. Sem internet.

Rodar:  python tests/test_casa_login.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["KORA_DADOS"] = tempfile.mkdtemp(prefix="kora-teste-")
for k in ("OPENROUTER_API_KEY", "HA_URL", "HA_TOKEN"):
    os.environ[k] = ""

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import server  # noqa: E402
from kora import dados, router, skills  # noqa: E402
from kora.integrations.homeassistant import ha  # noqa: E402
from kora.skills import casa  # noqa: E402

C = skills.get("casa")
HA = "http://homeassistant.local:8123"
cena: dict = {"token": "HA1", "recusar_login": False, "chamadas": [], "revogado": None, "renovou": 0}


def home_assistant(req: httpx.Request) -> httpx.Response:
    assert f"{req.url.scheme}://{req.url.host}:{req.url.port}" == HA, req.url
    path = req.url.path
    if path == "/auth/token":
        f = parse_qs(req.content.decode())
        assert f["client_id"] == ["http://127.0.0.1:8000/"]
        if f["grant_type"] == ["authorization_code"]:
            if cena["recusar_login"]:
                return httpx.Response(400, json={"error": "invalid_request"})
            assert f["code"] == ["HC"] and f["code_verifier"][0]
            return httpx.Response(200, json={"access_token": "HA1", "refresh_token": "HR1", "expires_in": 1800,
                                             "token_type": "Bearer"})
        assert f["grant_type"] == ["refresh_token"] and f["refresh_token"] == ["HR1"]
        cena["renovou"] += 1
        cena["token"] = "HA2"
        return httpx.Response(200, json={"access_token": "HA2", "expires_in": 1800, "token_type": "Bearer"})
    if path == "/auth/revoke":
        cena["revogado"] = parse_qs(req.content.decode())["token"][0]
        return httpx.Response(200)
    if req.headers.get("authorization") != f"Bearer {cena['token']}":
        return httpx.Response(401)
    if path == "/api/config":
        return httpx.Response(200, json={"location_name": "Casa do Augusto"})
    if path == "/api/states":
        return httpx.Response(200, json=[{"entity_id": "light.sala", "state": "off",
                                          "attributes": {"friendly_name": "Luz da Sala"}}])
    if path.startswith("/api/services/"):
        cena["chamadas"].append((path, req.headers["authorization"]))
        return httpx.Response(200, json=[{"entity_id": "light.sala", "state": "on"}])
    return httpx.Response(404)


transporte = httpx.MockTransport(home_assistant)
casa._http = httpx.AsyncClient(transport=transporte)
ha.transporte = transporte


def fala(t: str) -> str:
    return asyncio.run(router.route(t, [], {})).reply or ""


def conectar(client: TestClient) -> dict:
    r = client.post("/api/skills/casa/conectar", json={"url": "homeassistant.local:8123/"})
    assert r.status_code == 200, r.text
    url = r.json()["url"]
    assert url.startswith(HA + "/auth/authorize?"), url
    q = parse_qs(urlsplit(url).query)
    assert q["client_id"] == ["http://127.0.0.1:8000/"]
    assert q["redirect_uri"] == ["http://127.0.0.1:8000/oauth/casa/callback"]
    assert q["code_challenge_method"] == ["S256"] and len(q["code_challenge"][0]) >= 43
    return q


def test_endereco() -> None:
    assert casa.endereco("homeassistant.local:8123") == HA
    assert casa.endereco("https://casa.exemplo.com/") == "https://casa.exemplo.com"
    assert casa.endereco("") == "" and casa.endereco("não é endereço") == ""
    assert casa.endereco("ftp://x") == ""


def test_sem_conexao_pede_so_o_endereco() -> None:
    m = C.para_menu()
    assert m["conectada"] is False and m["disponivel"] is True and m["ajustes"] == []
    assert m["conta_campo"] == {"id": "url", "rotulo": "Endereço da casa", "placeholder": HA}
    assert fala("acende a luz da sala") == casa.NAO_CONECTADA


def test_login_cancelado_ou_recusado() -> None:
    with TestClient(server.app, base_url="http://127.0.0.1:8000") as client:
        q = conectar(client)
        cena["recusar_login"] = True
        r = client.get(f"/oauth/casa/callback?code=HC&state={q['state'][0]}", follow_redirects=False)
        cena["recusar_login"] = False
        assert r.status_code == 303 and "erro=" in r.headers["location"] and r.headers["location"].endswith("#casa")
        r = client.get("/oauth/casa/callback?error=access_denied", follow_redirects=False)
        assert "Login+cancelado" in r.headers["location"]
    assert not ha.enabled


def test_conecta_e_volta_conectada() -> None:
    with TestClient(server.app, base_url="http://127.0.0.1:8000") as client:
        q = conectar(client)
        r = client.get(f"/oauth/casa/callback?code=HC&state={q['state'][0]}", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/skills?ok=casa#casa"
        lista = client.get("/api/skills").json()
        assert "HA1" not in json.dumps(lista) and "HR1" not in json.dumps(lista)
    m = C.para_menu()
    assert m["conectada"] is True and m["conta_nome"] == "Casa do Augusto"
    assert m["status"]["texto"] == "Conectada, 1 aparelhos."
    assert oct(dados.caminho("homeassistant.json").stat().st_mode & 0o777) == "0o600"


def test_renova_o_token_sozinho() -> None:
    d = casa.tokens.ler()
    d["expira"] = 0
    dados.gravar(casa.tokens.arquivo, d)
    resposta = fala("acende a luz da sala")
    assert resposta and resposta != casa.NAO_CONECTADA, resposta
    assert cena["renovou"] == 1
    assert cena["chamadas"] and cena["chamadas"][-1][1] == "Bearer HA2"


def test_reinicio_continua_conectado() -> None:
    asyncio.run(ha.configurar("", ""))     # simula a Kora reiniciando
    assert not ha.enabled
    asyncio.run(skills.iniciar())
    assert ha.enabled and C.conectada()


def test_desconectar_revoga() -> None:
    with TestClient(server.app, base_url="http://127.0.0.1:8000") as client:
        m = client.post("/api/skills/casa/desconectar").json()
    assert m["conectada"] is False and cena["revogado"] == "HR1"
    assert not dados.caminho("homeassistant.json").exists()
    assert fala("acende a luz da sala") == casa.NAO_CONECTADA


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok  ", name)
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print("FALHOU", name, type(exc).__name__, exc)
    sys.exit(1 if failed else 0)
