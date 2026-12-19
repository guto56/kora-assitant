"""Achados da bateria de frases reais de 19/12 (QA do backend): seguimento do clima, respostas curtas sem IA,
"pausa" com rádio, listas novas, contas de dobro e desconto, duas ações com vírgula e pergunta, e o estilo
da IA. Sem internet: o Open-Meteo é simulado.

Rodar:  python tests/test_kora_qa.py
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
for k in ("OPENROUTER_API_KEY", "HA_URL", "HA_TOKEN", "KORA_CIDADE", "ELEVENLABS_API_KEY", "CARTESIA_API_KEY"):
    os.environ[k] = ""
os.environ["KORA_TZ"] = "America/Cuiaba"

import httpx  # noqa: E402

from kora import router, skills  # noqa: E402
from kora.skills import clima, contas, wikipedia  # noqa: E402
from kora.text import norm  # noqa: E402

CIDADES = {
    "cuiaba": [{"name": "Cuiabá", "latitude": -15.6, "longitude": -56.1, "country_code": "BR"}],
    "sao paulo": [{"name": "São Paulo", "latitude": -23.5, "longitude": -46.6, "country_code": "BR"}],
}


def _clima(req: httpx.Request) -> httpx.Response:
    if req.url.host.startswith("geocoding"):
        nome = norm(req.url.params["name"])
        return httpx.Response(200, json={"results": CIDADES[nome]} if nome in CIDADES else {})
    quente = float(req.url.params["latitude"]) > -20
    return httpx.Response(200, json={
        "current": {"temperature_2m": 31.4 if quente else 22.2, "apparent_temperature": 35.0 if quente else 22.0,
                    "weather_code": 2, "relative_humidity_2m": 50},
        "daily": {"time": ["d0", "d1", "d2"], "weather_code": [2, 63, 0],
                  "temperature_2m_max": [35.2, 33.0 if quente else 25.0, 34.0], "temperature_2m_min": [23.1, 22.0, 21.6],
                  "precipitation_probability_max": [40, 80, 5]},
    })


clima._http = httpx.AsyncClient(transport=httpx.MockTransport(_clima))
RADIO = {"midia": {"tipo": "radio", "nome": "Jovem Pan", "som": "", "ate": 0}}


def rota(text: str, history: list | None = None, estado: dict | None = None) -> router.Route:
    return asyncio.run(router.route(text, history or [], estado or {}))


def hist(*pares: str) -> list[dict[str, str]]:
    out = []
    for i, c in enumerate(pares):
        out.append({"role": "user" if i % 2 == 0 else "assistant", "content": c})
    return out


# ---------------------------------------------------------------- clima: "e amanhã?" não vai para a IA (inventava)
def test_clima_seguida() -> None:
    antes = rota("como tá o tempo hoje").reply
    assert antes.startswith("Em Cuiabá agora faz 31 graus")
    r = rota("e amanhã", hist("como tá o tempo hoje", antes))
    assert r.kind == "local" and r.reply.startswith("Amanhã em Cuiabá"), r
    sp = rota("qual a temperatura em são paulo").reply
    assert "São Paulo" in sp
    r = rota("e amanhã?", hist("qual a temperatura em são paulo", sp))
    assert "São Paulo" in r.reply and "25" in r.reply, r.reply
    chuva = rota("vai chover amanhã").reply
    r = rota("e depois de amanhã", hist("vai chover amanhã", chuva))
    assert r.reply.startswith("Depois de amanhã") and "chance" in r.reply and "máxima" not in r.reply, r.reply
    r = rota("e em são paulo", hist("como tá o tempo hoje", antes))
    assert "São Paulo" in r.reply


def test_clima_seguida_so_depois_do_clima() -> None:
    assert rota("e amanhã", hist("que horas são", "Agora são 10:00.")).kind == "llm"
    assert rota("e amanhã").kind == "llm"


# ---------------------------------------------------------------- respostas curtas sem IA
def test_obrigado_tchau_sem_ia() -> None:
    for t in ("obrigado", "obrigada cora", "valeu kora", "muito obrigado"):
        r = rota(t)
        assert r.kind == "local" and r.reply == "De nada!", (t, r)
    assert rota("tchau").reply == "Até mais!"
    assert rota("nada não").reply == "Tá bom."
    # no modo conversa, "tchau" continua encerrando a conversa
    r = rota("tchau", estado={"conversa": True})
    assert r.acoes == [{"tipo": "conversa", "ligar": False}]


def test_para_tudo() -> None:
    r = rota("para tudo")
    assert r.kind == "local" and r.acoes == [{"tipo": "parar"}]


def test_pausa_com_radio() -> None:
    r = rota("pausa", estado=RADIO)
    assert r.kind == "local" and r.acoes == [{"tipo": "parar"}] and not r.reply
    assert "Spotify" in (rota("pausa").reply or "")   # sem nada na caixinha, segue para o Spotify


# ---------------------------------------------------------------- listas e contas
def test_cria_lista() -> None:
    assert rota("cria uma lista de presentes").reply == "Pronto. É só dizer o que colocar na lista de presentes."
    rota("adiciona bicicleta na lista de presentes")
    assert rota("cria a lista de presentes").reply == "Você já tem a lista de presentes, com 1 item."


def test_contas_novas() -> None:
    assert contas.conta("qual o dobro de 37") == "O dobro de 37 é 74."
    assert contas.conta("a metade de 90") == "A metade de 90 é 45."
    assert contas.conta("quanto é 30 por cento de desconto em 250") == "250 com 30 por cento de desconto fica 175."
    assert rota("qual o dobro de 37").kind == "local"


# ---------------------------------------------------------------- duas ações
def test_duas_acoes_com_virgula_e_pergunta() -> None:
    r = rota("coloca um timer de 3 minutos, toca jazz e aumenta o volume")
    assert [a["tipo"] for a in r.acoes] == ["timer", "volume"] and "Spotify" in r.reply, r
    r = rota("que horas são e como tá o tempo")
    assert r.reply.startswith("Agora são") and "Cuiabá" in r.reply, r.reply
    r = rota("quanto é 2 mais 2 e quanto é 3 vezes 3")
    assert r.reply == "2 mais 2 é 4. 3 vezes 3 é 9.", r.reply
    # a segunda parte enxerga a rádio que a primeira ligou
    assert skills.dividir("toca radio e depois desliga daqui 30 minutos") == ["toca radio", "desliga daqui 30 minutos"]
    for t in ("liga a luz da sala e da cozinha", "toca rock e pop"):
        assert skills.dividir(norm(t)) == [norm(t)]


def test_parte_seguinte_ve_a_midia() -> None:
    r = asyncio.run(skills.atender_partes(skills.Ctx("toca um som de chuva e desliga daqui 30 minutos")))
    assert r is not None and [a.get("ordem") for a in r.acoes] == ["som", "desligar_em"], r
    assert "Não tem rádio" not in r.fala


# ---------------------------------------------------------------- estilo da IA e Wikipédia
def test_estilo_curto() -> None:
    assert "Não termine oferecendo ajuda" in router.STYLE_SHORT
    assert "6 frases" in router.STYLE_LONG
    assert "algarismos" in router.SYSTEM_PROMPT
    r = rota("me conta uma piada")
    assert r.kind == "llm" and router.PIADA_DICA in r.context
    assert router.PIADA_DICA not in rota("qual a capital da frança").context


def test_wikipedia_curta() -> None:
    longo = "Fulano foi um " + "muito " * 40 + "grande escritor. " + "Segunda frase bem longa " * 10 + "."
    assert len(wikipedia.limpa(longo)) <= 241


def test_populacao_vai_para_a_web() -> None:
    import kora.config as config
    config.WEB_SEARCH = True
    assert router.needs_web("quantos habitantes tem o brasil")
    assert router.needs_web("qual a população do brasil")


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
