"""Skill Música (Spotify) com a API do Spotify simulada: login PKCE, tocar, pausar, pular,
"que música é essa?", sem aparelho, sem Premium e renovação do token. Sem internet.

Rodar:  python tests/test_musica.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["KORA_DADOS"] = tempfile.mkdtemp(prefix="kora-teste-")
for k in ("OPENROUTER_API_KEY", "HA_URL", "HA_TOKEN", "SPOTIFY_CLIENT_ID"):
    os.environ[k] = ""

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import server  # noqa: E402
from kora import dados, router, skills  # noqa: E402
from kora.skills import musica  # noqa: E402

M = skills.get("musica")
pedidos: list[tuple[str, str, dict]] = []
cena = {"aparelho_ativo": True, "premium": True, "tocando": True, "token_valido": "AT1"}


def spotify(req: httpx.Request) -> httpx.Response:
    path = req.url.path
    params = dict(req.url.params)
    corpo = req.content.decode() if req.content else ""
    pedidos.append((req.method, path, params))
    if req.url.host == "accounts.spotify.com":
        form = parse_qs(corpo)
        if form["grant_type"] == ["authorization_code"]:
            assert form["code"] == ["COD"] and form["code_verifier"][0] and form["client_id"] == ["cid123"]
            return httpx.Response(200, json={"access_token": "AT1", "refresh_token": "RT1", "expires_in": 3600})
        assert form["grant_type"] == ["refresh_token"] and form["refresh_token"] == ["RT1"]
        cena["token_valido"] = "AT2"
        return httpx.Response(200, json={"access_token": "AT2", "expires_in": 3600})
    if req.headers.get("authorization") != f"Bearer {cena['token_valido']}":
        return httpx.Response(401)
    if path == "/v1/me" and req.method == "GET":
        return httpx.Response(200, json={"display_name": "Augusto", "id": "guto56"})
    if path == "/v1/me/player/devices":
        return httpx.Response(200, json={"devices": [{"id": "pc1", "name": "PC do Augusto", "is_active": False},
                                                     {"id": "cel1", "name": "Celular", "is_active": False}]})
    if path.startswith("/v1/me/player/") and req.method in ("PUT", "POST"):
        if not cena["premium"]:
            return httpx.Response(403, json={"error": {"status": 403, "reason": "PREMIUM_REQUIRED"}})
        if not cena["aparelho_ativo"] and "device_id" not in params:
            return httpx.Response(404, json={"error": {"status": 404, "reason": "NO_ACTIVE_DEVICE"}})
        return httpx.Response(204)
    if path == "/v1/search":
        q = params["q"].lower()
        if "xyz" in q:
            return httpx.Response(200, json={"tracks": {"items": []}, "artists": {"items": []}})
        if params["type"] == "playlist":
            return httpx.Response(200, json={"playlists": {"items": [{"name": "Rock Clássico", "uri": "spotify:playlist:1"}]}})
        return httpx.Response(200, json={
            "tracks": {"items": [{"name": "Tempo Perdido", "uri": "spotify:track:9", "artists": [{"name": "Legião Urbana"}]}]},
            "artists": {"items": [{"name": "Legião Urbana", "uri": "spotify:artist:7"}]}})
    if path == "/v1/me/player/currently-playing":
        if not cena["tocando"]:
            return httpx.Response(204)
        return httpx.Response(200, json={"is_playing": True, "item": {
            "type": "track", "name": "Índios", "artists": [{"name": "Legião Urbana"}]}})
    if path == "/v1/me/player":
        return httpx.Response(200, json={"is_playing": cena["tocando"]})
    return httpx.Response(404)


musica._http = httpx.AsyncClient(transport=httpx.MockTransport(spotify))


def fala(t: str, estado: dict | None = None) -> str:
    r = asyncio.run(router.route(t, [], estado or {}))
    assert r.kind == "local", (t, r.kind)
    return r.reply or ""


def conectar(client: TestClient) -> None:
    os.environ["SPOTIFY_CLIENT_ID"] = "cid123"   # o app da Kora, no .env do dono
    url = client.post("/api/skills/musica/conectar").json()["url"]
    q = parse_qs(urlsplit(url).query)
    assert url.startswith("https://accounts.spotify.com/authorize?")
    assert q["redirect_uri"] == ["http://127.0.0.1:8000/oauth/musica/callback"]
    assert q["code_challenge_method"] == ["S256"] and len(q["code_challenge"][0]) >= 43
    assert "user-modify-playback-state" in q["scope"][0]
    r = client.get(f"/oauth/musica/callback?code=COD&state={q['state'][0]}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/skills?ok=musica#musica", r.headers


def test_sem_configurar() -> None:
    assert fala("toca Legião Urbana") == musica.NAO_CONECTADO
    m = M.para_menu()
    assert m["conta"] == "oauth" and m["conectada"] is False and m["disponivel"] is False
    assert m["status"]["texto"] == skills.INDISPONIVEL               # nada técnico na tela
    assert [a["id"] for a in m["ajustes"]] == ["dispositivo"]       # sem campo de Client ID
    with TestClient(server.app, base_url="http://127.0.0.1:8000") as client:
        r = client.post("/api/skills/musica/conectar")
        assert r.status_code == 400 and r.json()["detail"] == skills.INDISPONIVEL
        # o Client ID não muda pelo menu, só pelo .env
        client.post("/api/skills/musica", json={"ajustes": {"client_id": "pelo-menu"}})
        assert M.ajuste("client_id") == ""


def test_login_e_token_so_aqui() -> None:
    with TestClient(server.app, base_url="http://127.0.0.1:8000") as client:
        conectar(client)
        # state usado uma vez só
        r = client.get("/oauth/musica/callback?code=COD&state=qualquer", follow_redirects=False)
        assert r.status_code == 303 and "erro=" in r.headers["location"]
        r = client.get("/oauth/musica/callback?error=access_denied", follow_redirects=False)
        assert "erro=Login+cancelado" in r.headers["location"]
        lista = client.get("/api/skills").json()
        assert "AT1" not in json.dumps(lista) and "RT1" not in json.dumps(lista)
    assert M.conectada() is True and M.status()["pronta"]
    menu = M.para_menu()
    assert menu["disponivel"] and menu["conta_nome"] == "Augusto"
    arq = dados.caminho("spotify.json")
    assert oct(arq.stat().st_mode & 0o777) == "0o600"


def test_comandos() -> None:
    pedidos.clear()
    assert fala("toca Legião Urbana") == "Tocando Legião Urbana."
    assert ("PUT", "/v1/me/player/play", {}) in pedidos
    assert fala("toca tempo perdido") == "Tocando Tempo Perdido, de Legião Urbana."
    assert fala("toca a playlist de rock") == "Tocando a playlist Rock Clássico."
    assert fala("toca xyzabc") == "Não achei xyzabc no Spotify."
    assert fala("pausa a música") == "Pausei."
    assert fala("continua") == "Voltando."
    assert fala("próxima") == "Próxima."
    assert fala("volta a música") == "Voltei uma."
    assert fala("que música é essa?") == "Tá tocando Índios, de Legião Urbana."
    cena["tocando"] = False
    assert fala("o que tá tocando") == "Não tem nada tocando no Spotify."
    cena["tocando"] = True


def test_sem_aparelho_escolhe_um() -> None:
    cena["aparelho_ativo"] = False
    pedidos.clear()
    try:
        assert fala("pausa") == "Pausei."
        assert ("PUT", "/v1/me/player/pause", {"device_id": "pc1"}) in pedidos
        skills.guardar_ajustes(M, {"dispositivo": "celular"})
        pedidos.clear()
        assert fala("toca Legião Urbana") == "Tocando Legião Urbana."
        assert ("PUT", "/v1/me/player/play", {"device_id": "cel1"}) in pedidos
    finally:
        cena["aparelho_ativo"] = True
        skills.guardar_ajustes(M, {"_limpar": ["dispositivo"]})


def test_sem_premium() -> None:
    cena["premium"] = False
    try:
        assert fala("próxima") == musica.SEM_PREMIUM
    finally:
        cena["premium"] = True


def test_renova_token() -> None:
    d = dados.ler("spotify.json", {})
    d["expira"] = time.time() - 10
    dados.gravar("spotify.json", d)
    assert fala("pausa") == "Pausei."
    assert dados.ler("spotify.json", {})["access_token"] == "AT2"
    assert dados.ler("spotify.json", {})["refresh_token"] == "RT1"   # renovação sem refresh_token mantém o antigo


def test_para_tambem_pausa() -> None:
    pedidos.clear()
    r = asyncio.run(router.route("para", [], {"tocando": False, "falando": False}))
    assert r.acoes == [{"tipo": "parar"}]
    assert any(p[:2] == ("PUT", "/v1/me/player/pause") for p in pedidos)
    pedidos.clear()
    asyncio.run(router.route("para", [], {"tocando": True}))   # com alarme tocando, só para o alarme
    assert not any(p[1].endswith("/pause") for p in pedidos)


def test_nao_pega_outros_pedidos() -> None:
    for t in ["coloca arroz na lista", "toca o alarme às 7", "coloca a luz no azul", "qual a capital da França"]:
        assert not M.reconhece(skills.Ctx(t)), t


def test_desconectar() -> None:
    with TestClient(server.app, base_url="http://127.0.0.1:8000") as client:
        m = client.post("/api/skills/musica/desconectar").json()
    assert m["conectada"] is False
    assert not dados.caminho("spotify.json").exists()
    assert fala("pausa") == musica.NAO_CONECTADO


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
