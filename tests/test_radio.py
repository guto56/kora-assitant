"""Rádio online (radio-browser.info, simulado, sem internet) e sons para dormir.

Rodar:  python tests/test_radio.py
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
for k in ("OPENROUTER_API_KEY", "HA_URL", "HA_TOKEN", "KORA_CIDADE", "ELEVENLABS_API_KEY", "CARTESIA_API_KEY",
          "SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET"):
    os.environ[k] = ""
os.environ["KORA_TZ"] = "America/Cuiaba"

import httpx  # noqa: E402

from kora import router, skills  # noqa: E402
from kora.skills import radio  # noqa: E402

estado = {"falhar": set(), "lento": False, "chamadas": []}


def est(nome: str, url: str, cliques: int, uuid: str = "", **extra) -> dict:
    return {"name": nome, "url": url, "url_resolved": url, "clickcount": cliques, "codec": "MP3", "hls": 0,
            "stationuuid": uuid or f"0000000{cliques}-aaaa-bbbb-cccc-000000000000", **extra}


ESTACOES = [
    est("Jovem Pan FM São Paulo", "https://jp.exemplo/live", 900),
    est("Jovem Pan News", "https://jpnews.exemplo/live", 800),
    est("Rádio Antena 1", "http://antena1.exemplo/stream", 700),
    est("Nova Brasil FM", "https://novabrasil.exemplo/mp3", 650),
    est("Rock Total", "https://rock.exemplo/a", 300, tags="rock"),
    est("Kiss FM", "https://kiss.exemplo/a", 200, tags="rock"),
    est("Rádio HLS", "https://hls.exemplo/live.m3u8", 999, hls=1),
    est("Rádio Estranha", "rtmp://x.exemplo/a", 998),
]


def servico(req: httpx.Request) -> httpx.Response:
    estado["chamadas"].append(str(req.url))
    host = req.url.host
    if host in estado["falhar"]:
        return httpx.Response(503)
    if estado["lento"]:
        raise httpx.ReadTimeout("lento", request=req)
    assert host.endswith(".api.radio-browser.info"), host
    assert req.headers.get("user-agent", "").startswith("Kora/"), "o radio-browser pede um User-Agent"
    if req.url.path.startswith("/json/url/"):
        return httpx.Response(200, json={"ok": True})
    assert req.url.path == "/json/stations/search"
    p = req.url.params
    assert p.get("hidebroken") == "true"
    lista = ESTACOES
    if p.get("name"):
        lista = [e for e in lista if p["name"].lower() in e["name"].lower()]
    if p.get("tag"):
        lista = [e for e in lista if p["tag"] in e.get("tags", "")]
    return httpx.Response(200, json=lista)


radio._http = httpx.AsyncClient(transport=httpx.MockTransport(servico), headers=dict(radio._http.headers))
TOCANDO = {"midia": {"tipo": "radio", "nome": "Jovem Pan FM São Paulo", "som": "", "ate": 0}}


def rota(text: str, est: dict | None = None) -> router.Route:
    return asyncio.run(router.route(text, [], est or {}))


def local(text: str, est: dict | None = None) -> router.Route:
    r = rota(text, est)
    assert r.kind == "local", (text, r.kind, r.reply)
    return r


def limpa() -> None:
    estado.update(falhar=set(), lento=False, chamadas=[])
    radio._cache.clear()


# ---------------------------------------------------------------- rádio
def test_radio_pelo_nome() -> None:
    limpa()
    r = local("Kora, toca a rádio Jovem Pan")
    assert r.reply == "Tocando a rádio Jovem Pan FM São Paulo.", r.reply
    a = r.acoes[0]
    assert a["tipo"] == "midia" and a["ordem"] == "radio" and a["urls"] == ["https://jp.exemplo/live"], a
    assert a["segundos"] == 0
    assert "name=jovem+pan" in estado["chamadas"][0].lower(), estado["chamadas"]
    assert "countrycode=BR" in estado["chamadas"][0]
    assert local("toca radio antena 1").reply == "Tocando a Rádio Antena 1."
    assert local("coloca a rádio nova brasil fm").acoes[0]["urls"] == ["https://novabrasil.exemplo/mp3"]
    assert local("liga na radio Kiss").acoes[0]["urls"] == ["https://kiss.exemplo/a"]
    assert local("toca nova brasil fm").reply == "Tocando a rádio Nova Brasil FM."     # sem dizer "rádio"


def test_radio_desliga_sozinha() -> None:
    limpa()
    r = local("toca a rádio jovem pan por 30 minutos")
    assert r.reply == "Tocando a rádio Jovem Pan FM São Paulo por 30 minutos.", r.reply
    assert r.acoes[0]["segundos"] == 1800
    assert local("toca a radio antena 1 por uma hora").acoes[0]["segundos"] == 3600


def test_radio_por_estilo_e_qualquer() -> None:
    limpa()
    r = local("toca uma rádio de rock")
    assert r.reply == "Tocando a rádio Rock Total.", r.reply
    assert r.acoes[0]["urls"][:2] == ["https://rock.exemplo/a", "https://kiss.exemplo/a"], r.acoes   # reservas
    assert any("tag=rock" in c for c in estado["chamadas"])
    r = local("liga o rádio")
    # sem nome: a mais ouvida do Brasil que a caixinha consegue tocar (pula HLS e rtmp)
    assert r.reply == "Tocando a rádio Jovem Pan FM São Paulo.", r.reply
    assert all(u.startswith(("http://", "https://")) and not u.endswith(".m3u8") for u in r.acoes[0]["urls"])


def test_radio_favorita() -> None:
    limpa()
    skills.guardar_ajustes(radio.SKILL, {"favorita": "Antena 1"})
    try:
        assert local("liga o radio").reply == "Tocando a Rádio Antena 1."
        assert local("toca a rádio").reply == "Tocando a Rádio Antena 1."
    finally:
        skills.guardar_ajustes(radio.SKILL, {"favorita": ""})


def test_radio_nao_achou_e_sem_internet() -> None:
    limpa()
    assert local("toca a rádio Inventada do Nada").reply == "Não achei a rádio inventada do nada."
    limpa()
    estado["falhar"] = {"de1.api.radio-browser.info"}
    r = local("toca a rádio jovem pan")
    assert r.reply.startswith("Tocando"), "servidor fora: tenta o próximo"
    assert any("de2.api" in c for c in estado["chamadas"])
    limpa()
    estado["lento"] = True
    r = local("toca a rádio jovem pan")
    assert r.reply == radio.FALHOU and not r.acoes, r.reply
    limpa()
    estado["falhar"] = {"de1.api.radio-browser.info", "de2.api.radio-browser.info", "fi1.api.radio-browser.info"}
    assert local("toca uma radio de rock").reply == radio.FALHOU


def test_cache() -> None:
    limpa()
    local("toca a rádio jovem pan")
    n = len([c for c in estado["chamadas"] if "/search" in c])
    local("toca a rádio jovem pan")
    assert len([c for c in estado["chamadas"] if "/search" in c]) == n, "segunda vez vem do cache"


# ---------------------------------------------------------------- sons
def test_sons_para_dormir() -> None:
    limpa()
    r = local("Kora, som de chuva")
    assert r.reply == "Tocando som de chuva por 1 hora.", r.reply
    assert r.acoes == [{"tipo": "midia", "ordem": "som", "som": "chuva", "nome": "som de chuva", "segundos": 3600}]
    r = local("toca barulho de chuva por 30 minutos")
    assert r.acoes[0]["segundos"] == 1800 and r.reply == "Tocando som de chuva por 30 minutos."
    r = local("ruído branco a noite toda")
    assert r.acoes[0]["som"] == "branco" and r.acoes[0]["segundos"] == 0 and r.reply == "Tocando ruído branco a noite toda."
    assert local("coloca o som do mar").acoes[0]["som"] == "mar"
    assert local("toca som das ondas pra dormir").acoes[0]["som"] == "mar"
    assert local("liga o barulho do ventilador").acoes[0]["som"] == "ventilador"
    assert local("toca sons relaxantes").acoes[0]["som"] == "chuva"
    assert local("som pra dormir").acoes[0]["som"] == "chuva"
    assert local("ruido marrom").acoes[0]["som"] == "marrom"
    assert not estado["chamadas"], "sons não usam internet"


# ---------------------------------------------------------------- desligar e parar
def test_desligar_em() -> None:
    limpa()
    r = local("desliga a rádio em 20 minutos", TOCANDO)
    assert r.reply == "Combinado, desligo daqui a 20 minutos." and r.acoes == [
        {"tipo": "midia", "ordem": "desligar_em", "segundos": 1200}], (r.reply, r.acoes)
    assert local("timer de sono de 1 hora", TOCANDO).acoes[0]["segundos"] == 3600
    assert local("para de tocar daqui a meia hora", TOCANDO).acoes[0]["segundos"] == 1800
    assert local("desliga o som em 45 minutos", TOCANDO).acoes[0]["segundos"] == 2700
    r = local("desliga a rádio em 20 minutos")
    assert r.reply == "Não tem rádio nem som tocando na caixinha agora." and not r.acoes


def test_parar_e_o_que_toca() -> None:
    limpa()
    assert local("desliga a rádio", TOCANDO).acoes == [{"tipo": "midia", "ordem": "parar"}]
    assert local("para o som de chuva", TOCANDO).acoes == [{"tipo": "midia", "ordem": "parar"}]
    assert local("que rádio é essa?", TOCANDO).reply == "Está tocando a rádio Jovem Pan FM São Paulo."
    som = {"midia": {"tipo": "som", "nome": "som de chuva", "som": "chuva", "ate": 0}}
    assert local("o que tá tocando", som).reply == "Está tocando som de chuva."
    # "Kora, para" continua com os comandos rápidos (a caixinha para a rádio)
    r = rota("para", TOCANDO)
    assert r.acoes == [{"tipo": "parar"}], r.acoes


# ---------------------------------------------------------------- não rouba
def test_nao_rouba() -> None:
    limpa()
    from kora.skills import Ctx
    pedidos_dos_outros = [
        "liga o ventilador", "vai chover amanhã", "chuva amanhã", "toca Anitta", "toca música para dormir",
        "timer de 10 minutos", "desliga a luz em 10 minutos", "desliga o ar em 30 minutos", "para", "que horas são",
        "o que tá tocando", "que música é essa", "desliga o som", "tá chovendo?", "o mar está calmo hoje?",
        "me fala da história do rádio", "quanto é 7 vezes 8", "liga o ar", "previsão de chuva",
    ]
    for p in pedidos_dos_outros:
        ctx = Ctx(text=p, history=[], estado={})
        assert not radio.SKILL.reconhece(ctx), p
    assert not estado["chamadas"]


def test_desligada() -> None:
    limpa()
    skills.ligar("radio", False)
    try:
        r = rota("toca a rádio jovem pan")
        assert "desligada" in (r.reply or ""), r.reply
        assert "desligada" not in (rota("desliga o som").reply or "")   # nada tocando: não avisa “skill desligada”
        assert not estado["chamadas"]
    finally:
        skills.ligar("radio", True)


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
