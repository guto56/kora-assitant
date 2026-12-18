"""Rotina de bom dia e Google Agenda, com o Google e o Open-Meteo simulados. Sem internet.

Rodar:  python tests/test_bomdia_agenda.py
"""
from __future__ import annotations

import asyncio
import re
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["KORA_DADOS"] = tempfile.mkdtemp(prefix="kora-teste-")
for k in ("OPENROUTER_API_KEY", "HA_URL", "HA_TOKEN", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "KORA_CIDADE"):
    os.environ[k] = ""
os.environ["KORA_TZ"] = "America/Cuiaba"

import httpx  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import server  # noqa: E402
from kora import config, dados, router, skills  # noqa: E402
from kora.skills import agenda, clima  # noqa: E402

TZ = config.tz()
A = skills.get("agenda")
cena = {"clima_ok": True, "eventos": []}


def tempo(req: httpx.Request) -> httpx.Response:
    if not cena["clima_ok"]:
        return httpx.Response(503)
    if req.url.host.startswith("geocoding"):
        return httpx.Response(200, json={"results": [{"name": "Cuiabá", "latitude": -15.6, "longitude": -56.1, "country_code": "BR"}]})
    return httpx.Response(200, json={"current": {"temperature_2m": 26, "apparent_temperature": 27, "weather_code": 0},
                                     "daily": {"weather_code": [0], "temperature_2m_max": [34], "temperature_2m_min": [22],
                                               "precipitation_probability_max": [10]}})


def google(req: httpx.Request) -> httpx.Response:
    if req.url.host == "oauth2.googleapis.com" and req.url.path == "/revoke":
        cena["revogado"] = parse_qs(req.content.decode())["token"][0]
        return httpx.Response(200)
    if req.url.host == "oauth2.googleapis.com":
        f = parse_qs(req.content.decode())
        assert f["client_secret"] == ["segredo"] and f["client_id"] == ["gid"]
        if f["grant_type"] == ["authorization_code"]:
            assert f["code_verifier"][0]
            return httpx.Response(200, json={"access_token": "GA1", "refresh_token": "GR1", "expires_in": 3600})
        return httpx.Response(200, json={"access_token": "GA2", "expires_in": 3600})
    assert req.headers["authorization"].startswith("Bearer GA")
    if req.url.path.endswith("/calendars/primary"):
        return httpx.Response(200, json={"id": "augusto@exemplo.com", "summary": "augusto@exemplo.com"})
    assert req.url.params["singleEvents"] == "true"
    return httpx.Response(200, json={"items": cena["eventos"]})


clima._http = httpx.AsyncClient(transport=httpx.MockTransport(tempo))
agenda._http = httpx.AsyncClient(transport=httpx.MockTransport(google))


def fala(t: str) -> str:
    r = asyncio.run(router.route(t, [], {}))
    assert r.kind == "local", (t, r.kind)
    return r.reply or ""


def ev(nome: str, horas: float) -> dict:
    ini = datetime.now(TZ) + timedelta(hours=horas)
    return {"summary": nome, "start": {"dateTime": ini.isoformat()}, "end": {"dateTime": (ini + timedelta(hours=1)).isoformat()}}


def test_bom_dia_sem_agenda() -> None:
    clima._prev.clear()
    r = fala("Kora, bom dia")
    assert r.startswith(("Bom dia! ", "Oi! ")), r
    assert ("Agora são" in r or "Agora é" in r or "meia-noite" in r or "meio-dia" in r or "São " in r or "É uma" in r), r
    assert "Em Cuiabá agora faz 26 graus, céu limpo." in r, r
    assert "compromisso" not in r
    cena["clima_ok"] = False
    clima._prev.clear()
    try:
        r = fala("bom dia")
        assert "graus" not in r and "Não consegui" not in r, r   # clima falhou: pula, não inventa
    finally:
        cena["clima_ok"] = True


def test_agenda_desconectada() -> None:
    assert fala("o que eu tenho hoje?") == agenda.NAO_CONECTADA
    m = A.para_menu()
    assert m["conta"] == "oauth" and m["conectada"] is False and m["disponivel"] is False
    assert m["status"]["texto"] == skills.INDISPONIVEL
    assert "agenda" in [s.id for s in skills.REGISTRO]


def test_conectar_google() -> None:
    with TestClient(server.app, base_url="http://127.0.0.1:8000") as client:
        m = client.get("/api/skills").json()["skills"]
        ag = next(s for s in m if s["id"] == "agenda")
        assert ag["disponivel"] is False and ag["ajustes"] == [] and ag["status"]["texto"] == skills.INDISPONIVEL
        os.environ["GOOGLE_CLIENT_ID"], os.environ["GOOGLE_CLIENT_SECRET"] = "gid", "segredo"   # .env do dono
        url = client.post("/api/skills/agenda/conectar").json()["url"]
        q = parse_qs(urlsplit(url).query)
        assert q["redirect_uri"] == ["http://127.0.0.1:8000/oauth/agenda/callback"]
        assert q["scope"] == ["https://www.googleapis.com/auth/calendar.readonly"]
        assert q["access_type"] == ["offline"] and q["code_challenge_method"] == ["S256"]
        r = client.get(f"/oauth/agenda/callback?code=C&state={q['state'][0]}", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/skills?ok=agenda#agenda"
        tudo = json.dumps(client.get("/api/skills").json())
        assert "segredo" not in tudo and "GA1" not in tudo and "GR1" not in tudo
    assert A.conectada() and A.status()["pronta"]
    assert A.para_menu()["conta_nome"] == "augusto@exemplo.com"
    assert oct(dados.caminho("google.json").stat().st_mode & 0o777) == "0o600"


def test_agenda_e_bom_dia_com_compromissos() -> None:
    cena["eventos"] = [ev("Reunião da FIAP", 2), ev("Dentista", 5)]
    r = fala("o que eu tenho hoje")
    assert re.match(r"^Hoje ainda tem 2 compromissos: Reunião da FIAP (à|às|ao) .+ e Dentista (à|às|ao) .+\.$", r), r
    clima._prev.clear()
    r = fala("bom dia")
    assert "Em Cuiabá agora faz 26 graus" in r and "Hoje ainda tem 2 compromissos: Reunião da FIAP" in r, r
    cena["eventos"] = []
    assert fala("bom dia").endswith("Você não tem mais nenhum compromisso hoje.")
    assert fala("minha agenda de amanhã") == "Amanhã você não tem nenhum compromisso na agenda."
    cena["eventos"] = [{"summary": "Aniversário da mãe", "start": {"date": (datetime.now(TZ) + timedelta(days=1)).date().isoformat()}}]
    assert fala("qual meu próximo compromisso?") == "Seu próximo compromisso é Aniversário da mãe, o dia todo, amanhã."


def test_renova_token_e_desliga_no_bom_dia() -> None:
    d = dados.ler("google.json", {})
    d["expira"] = time.time() - 5
    dados.gravar("google.json", d)
    cena["eventos"] = [ev("Treino", 1)]
    assert "Treino" in fala("o que eu tenho hoje")
    assert dados.ler("google.json", {})["access_token"] == "GA2"
    skills.guardar_ajustes(skills.get("bomdia"), {"agenda": "nao", "clima": "nao"})
    try:
        r = fala("bom dia")
        assert "Treino" not in r and "graus" not in r, r
    finally:
        skills.guardar_ajustes(skills.get("bomdia"), {"agenda": "sim", "clima": "sim"})


def test_desconectar() -> None:
    with TestClient(server.app, base_url="http://127.0.0.1:8000") as client:
        assert client.post("/api/skills/agenda/desconectar").json()["conectada"] is False
    assert cena.get("revogado") == "GR1"   # tirou o acesso na conta Google também
    assert fala("o que eu tenho hoje") == agenda.NAO_CONECTADA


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
