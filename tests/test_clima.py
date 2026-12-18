"""Skill Clima (Open-Meteo) sem internet: as respostas do Open-Meteo são simuladas.

Rodar:  python tests/test_clima.py
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["KORA_DADOS"] = tempfile.mkdtemp(prefix="kora-teste-")
for k in ("OPENROUTER_API_KEY", "HA_URL", "HA_TOKEN", "KORA_CIDADE"):
    os.environ[k] = ""

import httpx  # noqa: E402

from kora import router, skills  # noqa: E402
from kora.text import norm  # noqa: E402
from kora.skills import clima  # noqa: E402

CIDADES = {
    "cuiaba": [{"name": "Cuiabá", "latitude": -15.6, "longitude": -56.1, "country_code": "BR"}],
    "sao paulo": [{"name": "São Paulo", "latitude": -23.5, "longitude": -46.6, "country_code": "BR"}],
    "natal": [{"name": "Natal", "latitude": -29.0, "longitude": 31.0, "country_code": "ZA"},
              {"name": "Natal", "latitude": -5.8, "longitude": -35.2, "country_code": "BR"}],
}
chamadas: list[str] = []
falhar = {"on": False}


def responder(req: httpx.Request) -> httpx.Response:
    chamadas.append(str(req.url))
    if falhar["on"]:
        return httpx.Response(503)
    if req.url.host.startswith("geocoding"):
        nome = norm(req.url.params["name"])
        return httpx.Response(200, json={"results": CIDADES[nome]} if nome in CIDADES else {})
    lat = float(req.url.params["latitude"])
    quente = lat > -20
    return httpx.Response(200, json={
        "current": {"temperature_2m": 31.4 if quente else 22.2, "apparent_temperature": 35.0 if quente else 22.0,
                    "weather_code": 2, "relative_humidity_2m": 50},
        "daily": {"time": ["d0", "d1", "d2"], "weather_code": [2, 63, 0],
                  "temperature_2m_max": [35.2, 33.0, 34.0], "temperature_2m_min": [23.1, 22.0, 21.6],
                  "precipitation_probability_max": [40, 80, 5]},
    })


clima._http = httpx.AsyncClient(transport=httpx.MockTransport(responder))


def rota(text: str) -> router.Route:
    return asyncio.run(router.route(text, [], {}))


def limpa() -> None:
    clima._geo.clear()
    clima._prev.clear()
    chamadas.clear()
    falhar["on"] = False


def test_tempo_agora_na_cidade_padrao() -> None:
    limpa()
    r = rota("Kora, como tá o tempo?")
    assert r.kind == "local", r
    assert r.reply == ("Em Cuiabá agora faz 31 graus, parcialmente nublado. "
                       "Hoje a máxima é 35 e a mínima 23, com 40 por cento de chance de chuva."), r.reply


def test_chuva_amanha_e_outra_cidade() -> None:
    limpa()
    assert rota("vai chover amanhã?").reply == "Amanhã em Cuiabá a chance de chuva é de 80 por cento."
    assert rota("vai chover depois de amanhã em Cuiabá").reply == "Depois de amanhã em Cuiabá não deve chover, só 5 por cento de chance."
    assert rota("quantos graus em São Paulo").reply == "Agora faz 22 graus em São Paulo."
    assert rota("qual a temperatura agora").reply == "Agora faz 31 graus em Cuiabá, com sensação de 35."
    assert rota("como vai estar o tempo amanhã").reply == "Amanhã em Cuiabá: chuva, máxima de 33 e mínima de 22, com 80 por cento de chance de chuva."
    assert "Natal" in rota("como tá o tempo em Natal").reply
    assert any("latitude=-5.8" in c for c in chamadas), "Natal do Brasil primeiro"


def test_guarda_a_previsao() -> None:
    limpa()
    rota("como tá o tempo")
    n = len(chamadas)
    rota("vai chover hoje")
    assert len(chamadas) == n, "segunda pergunta usa a previsão guardada"


def test_nao_inventa_quando_falha() -> None:
    limpa()
    falhar["on"] = True
    assert rota("como tá o tempo").reply == clima.FALHOU
    falhar["on"] = False
    assert rota("como tá o tempo em Xyzlândia").reply == "Não achei a cidade xyzlandia."


def test_nao_vai_para_a_web_e_nem_pega_o_que_nao_e_clima() -> None:
    limpa()
    for t in ["vai chover amanhã em Cuiabá", "qual a previsão do tempo pra hoje", "qual a temperatura agora"]:
        assert rota(t).kind == "local", t
    for t in ["explica o que é clima", "qual a temperatura do forno pra bolo", "previsão de entrega do pedido"]:
        assert not skills.get("clima").reconhece(skills.Ctx(t)), t


def test_cidade_nos_ajustes() -> None:
    limpa()
    skills.guardar_ajustes(skills.get("clima"), {"cidade": "São Paulo"})
    try:
        assert "São Paulo" in rota("como tá o tempo").reply
        assert skills.get("clima").para_menu()["status"]["texto"] == "cidade padrão: São Paulo"
    finally:
        skills.guardar_ajustes(skills.get("clima"), {"_limpar": ["cidade"]})


def test_desligada() -> None:
    limpa()
    skills.ligar("clima", False)
    try:
        assert rota("vai chover amanhã").reply == "A skill Clima está desligada. Dá pra ligar no menu Skills."
        assert not chamadas
    finally:
        skills.ligar("clima", True)


def test_resumo_do_bom_dia() -> None:
    limpa()
    assert asyncio.run(clima.resumo_de_hoje()).startswith("Em Cuiabá agora faz 31 graus")
    falhar["on"] = True
    clima._prev.clear()
    assert asyncio.run(clima.resumo_de_hoje()) == ""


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
