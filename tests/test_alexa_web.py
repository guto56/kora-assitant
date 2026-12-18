"""Skills tipo Alexa que usam serviços grátis e sem chave, todos simulados (sem internet):
cotação de moedas (AwesomeAPI), Wikipédia em português e notícias por RSS (Agência Brasil).

Rodar:  python tests/test_alexa_web.py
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

from kora import config, router, skills  # noqa: E402
from kora.skills import moedas, noticias, wikipedia  # noqa: E402

estado = {"falhar": False, "lento": False, "chamadas": []}

COTACOES = {
    "USDBRL": {"code": "USD", "codein": "BRL", "bid": "5.4321", "pctChange": "0.35"},
    "USDBRLT": {"code": "USD", "codein": "BRLT", "bid": "5.6012", "pctChange": "0.01"},
    "EURBRL": {"code": "EUR", "codein": "BRL", "bid": "6.3510", "pctChange": "-0.42"},
    "GBPBRL": {"code": "GBP", "codein": "BRL", "bid": "7.2004", "pctChange": "0"},
    "BTCBRL": {"code": "BTC", "codein": "BRL", "bid": "512345.6", "pctChange": "-2.1"},
    "JPYBRL": {"code": "JPY", "codein": "BRL", "bid": "0.0352", "pctChange": "0"},
    "ARSBRL": {"code": "ARS", "codein": "BRL", "bid": "0.0052", "pctChange": "0"},
}

VERBETES = {
    "santos dumont": {"title": "Alberto Santos-Dumont", "extract": (
        "Alberto Santos-Dumont (Palmira, 20 de julho de 1873 — Guarujá, 23 de julho de 1932) foi um aeronauta, "
        "esportista e inventor brasileiro. Santos-Dumont projetou, construiu e voou os primeiros balões dirigíveis "
        "com motor a gasolina. Recebeu o Prêmio Deutsch em 1901.")},
    "caetano veloso": {"title": "Caetano Veloso", "extract": (
        "Caetano Emanuel Viana Teles Veloso (Santo Amaro, 7 de agosto de 1942) é um músico, produtor, arranjador e "
        "escritor brasileiro. Com uma carreira que já ultrapassa cinco décadas, construiu uma obra marcada pela "
        "releitura e renovação.")},
    "a revolução francesa": {"title": "Revolução Francesa", "extract": (
        "A Revolução Francesa (em francês: Révolution française) foi um período de intensa agitação política e "
        "social na França, que teve um impacto duradouro na história do país e de todo o continente europeu.")},
    "mercurio": {"title": "Mercúrio", "extract": "Mercúrio pode referir-se a: Mercúrio (planeta); Mercúrio (elemento).",
                 "pageprops": {"disambiguation": ""}},
    "fulano beltrano": {"title": "Banana", "extract": "A banana é uma fruta."},
}

RSS = b"""<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0"><channel><title>Agencia Brasil</title>
<item><title>Governo anuncia novo programa de habitacao</title><link>https://x/1</link></item>
<item><title><![CDATA[Chuvas devem continuar no Centro-Oeste &amp; Norte]]></title></item>
<item><title>Selecao feminina vence amistoso</title></item>
<item><title>Selecao feminina vence amistoso</title></item>
<item><title>Inflacao fica abaixo do esperado em novembro.</title></item>
<item><title>Quinta manchete</title></item>
<item><title>Sexta manchete</title></item>
</channel></rss>"""

ATOM = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Meu feed</title>
<entry><title>Primeira do atom</title></entry><entry><title type="html">Segunda &lt;b&gt;do&lt;/b&gt; atom</title></entry>
</feed>"""


def servico(req: httpx.Request) -> httpx.Response:
    estado["chamadas"].append(str(req.url))
    if estado["falhar"]:
        return httpx.Response(503)
    if estado["lento"]:
        raise httpx.ReadTimeout("lento", request=req)
    host = req.url.host
    if host == "economia.awesomeapi.com.br":
        pares = req.url.path.rsplit("/", 1)[-1].split(",")
        out = {p.replace("-", ""): COTACOES[p.replace("-", "")] for p in pares if p.replace("-", "") in COTACOES}
        if len(out) != len(pares):
            return httpx.Response(404, json={"status": 404, "code": "CoinNotExists"})
        return httpx.Response(200, json=out)
    if host == "pt.wikipedia.org":
        assert req.headers.get("user-agent", "").startswith("Kora/"), "a Wikipédia pede um User-Agent"
        busca = req.url.params["gsrsearch"].lower()
        v = VERBETES.get(busca)
        if not v:
            return httpx.Response(200, json={"batchcomplete": True})
        return httpx.Response(200, json={"query": {"pages": [{"pageid": 1, **v}]}})
    if host == "agenciabrasil.ebc.com.br":
        return httpx.Response(200, content=RSS, headers={"content-type": "application/rss+xml"})
    if host == "meu.feed.exemplo":
        return httpx.Response(200, content=ATOM)
    return httpx.Response(404)


for mod in (moedas, wikipedia, noticias):
    mod._http = httpx.AsyncClient(transport=httpx.MockTransport(servico),
                                  headers=dict(mod._http.headers))


def rota(text: str) -> router.Route:
    return asyncio.run(router.route(text, [], {}))


def fala(text: str) -> str:
    r = rota(text)
    assert r.kind == "local", (text, r.kind, r.reply)
    return r.reply or ""


def limpa() -> None:
    estado.update(falhar=False, lento=False, chamadas=[])
    moedas._cache.clear()
    wikipedia._cache.clear()
    noticias._cache.clear()


# ---------------------------------------------------------------- moedas
def test_cotacao() -> None:
    limpa()
    assert fala("quanto tá o dólar?") == "O dólar está a 5 reais e 43 centavos, subiu 0,35 por cento no dia."
    assert fala("quanto ta o dolar hoje") == "O dólar está a 5 reais e 43 centavos, subiu 0,35 por cento no dia."
    assert fala("cotação do euro") == "O euro está a 6 reais e 35 centavos, caiu 0,42 por cento no dia."
    assert fala("quanto vale o bitcoin") == "O bitcoin está a 512346 reais, caiu 2,1 por cento no dia."
    assert fala("a libra tá quanto") == "A libra está a 7 reais e 20 centavos."
    assert fala("dólar turismo") == "O dólar turismo está a 5 reais e 60 centavos."
    assert fala("quanto tá o iene") == "O iene está a 3,5 centavos."
    assert fala("dólar") == "O dólar está a 5 reais e 43 centavos, subiu 0,35 por cento no dia."


def test_conversao_de_moedas() -> None:
    limpa()
    assert fala("converte 50 dólares em reais") == "50 dólares são 271 reais e 61 centavos."
    assert fala("quantos reais são 50 dólares") == "50 dólares são 271 reais e 61 centavos."
    assert fala("100 reais em euro") == "100 reais são 15,75 euros."
    assert fala("quanto é 20 euros em reais") == "20 euros são 127 reais e 2 centavos."
    assert fala("quanto é 30 dólares") == "30 dólares são 162 reais e 96 centavos."
    assert fala("100 euros em dólares") == "100 euros são 116,92 dólares."
    assert fala("mil pesos argentinos em reais") == "1000 pesos argentinos são 5 reais e 20 centavos."


def test_guarda_a_cotacao_um_minuto() -> None:
    limpa()
    fala("quanto tá o dólar")
    fala("cotação do dólar")
    assert len(estado["chamadas"]) == 1, estado["chamadas"]


def test_moedas_sem_internet() -> None:
    limpa()
    estado["falhar"] = True
    assert fala("quanto tá o dólar") == moedas.FALHOU   # sem pesquisa configurada: diz que não conseguiu
    limpa()
    estado["lento"] = True
    assert fala("cotação do euro") == moedas.FALHOU
    # com a pesquisa na web pronta, tenta por ela em vez de desistir
    limpa()
    estado["falhar"] = True
    config.OPENROUTER_API_KEY = "teste"
    try:
        assert rota("quanto tá o dólar").kind == "web"
    finally:
        config.OPENROUTER_API_KEY = ""


def test_moedas_nao_rouba() -> None:
    m = skills.get("moedas")
    for t in ["o Real Madrid ganhou", "quanto custa 1 libra de carne", "quem inventou o bitcoin", "na real eu acho",
              "quanto tá a gasolina", "peso ideal", "1 libra em quilos", "realmente", "qual o meu peso"]:
        assert not m.reconhece(skills.Ctx(t)), t
    assert fala("1 libra em quilos") == "1 libra é 0,454 quilo."   # conversão de peso, não de moeda


# ---------------------------------------------------------------- Wikipédia
def test_wikipedia() -> None:
    limpa()
    assert fala("quem foi Santos Dumont?") == ("Segundo a Wikipédia: Alberto Santos-Dumont foi um aeronauta, esportista "
                                               "e inventor brasileiro. Santos-Dumont projetou, construiu e voou os "
                                               "primeiros balões dirigíveis com motor a gasolina.")
    assert fala("Quem é Caetano Veloso").startswith("Segundo a Wikipédia: Caetano Emanuel Viana Teles Veloso é um músico")
    assert fala("o que foi a Revolução Francesa").startswith("Segundo a Wikipédia: A Revolução Francesa foi um período")
    n = len(estado["chamadas"])
    fala("quem foi santos dumont")
    assert len(estado["chamadas"]) == n, "o mesmo verbete fica guardado"


def test_wikipedia_nao_inventa_nem_trava() -> None:
    limpa()
    # desambiguação, verbete que não bate com o pedido, nada achado: segue para a IA (sem resposta local)
    for t in ["quem foi Mercurio", "quem foi Fulano Beltrano", "quem foi Zzyzx Qwerty"]:
        assert rota(t).kind == "llm", t
    estado["falhar"] = True
    assert rota("quem foi Pedro Álvares Cabral").kind == "llm"
    limpa()
    estado["lento"] = True
    assert rota("quem foi Tiradentes").kind == "llm"


def test_wikipedia_nao_rouba() -> None:
    w = skills.get("wikipedia")
    for t in ["quem é você", "quem te criou", "quem é o presidente do Brasil", "quem ganhou o jogo",
              "quem foi que ligou", "me fala sobre você", "me conta sobre o seu dia", "o que foi isso",
              "quem é o cara", "quem foi o melhor jogador", "o que é inflação", "qual a capital da França"]:
        assert not w.reconhece(skills.Ctx(t)), t
    assert w.reconhece(skills.Ctx("quem é a Anitta")) and not w.reconhece(skills.Ctx("quem é a moça"))
    limpa()
    assert rota("quem é o presidente do Brasil").kind in ("llm", "web") and not estado["chamadas"]


def test_limpa_texto() -> None:
    assert wikipedia.limpa("Fulano (1900 — 1980) [1] foi um escritor (de Minas). Fez livros. Outra frase.") == \
        "Fulano foi um escritor. Fez livros."
    longo = "Palavra " * 100
    assert len(wikipedia.limpa(longo + ".")) <= 361


# ---------------------------------------------------------------- notícias
def test_noticias() -> None:
    limpa()
    esperado = ("Notícias da Agência Brasil. Primeira: Governo anuncia novo programa de habitacao. "
                "Segunda: Chuvas devem continuar no Centro-Oeste & Norte. Terceira: Selecao feminina vence amistoso.")
    for t in ["quais as notícias?", "últimas notícias", "quais são as últimas notícias", "me dá as notícias de hoje",
              "manchetes de hoje", "noticias", "o que tá acontecendo no Brasil?"]:
        assert fala(t) == esperado, (t, fala(t))
    assert len(estado["chamadas"]) == 1, "o feed fica guardado por 10 minutos"


def test_noticias_ajustes_e_atom() -> None:
    limpa()
    sk = skills.get("noticias")
    skills.guardar_ajustes(sk, {"quantas": "5"})
    try:
        r = fala("quais as notícias")
        assert "Quarta: Inflacao fica abaixo do esperado em novembro." in r and "Quinta: Quinta manchete." in r, r
        assert "Sexta" not in r
        skills.guardar_ajustes(sk, {"rss": "https://meu.feed.exemplo/rss"})
        asyncio.run(sk.ao_mudar())
        assert fala("últimas notícias") == "Notícias do seu feed. Primeira: Primeira do atom. Segunda: Segunda do atom."
        assert sk.para_menu()["status"]["texto"] == "fonte: seu feed RSS"
    finally:
        skills.guardar_ajustes(sk, {"_limpar": ["rss", "quantas"]})


def test_noticias_sem_internet() -> None:
    limpa()
    estado["falhar"] = True
    assert fala("quais as notícias") == noticias.FALHOU
    config.OPENROUTER_API_KEY = "teste"
    try:
        assert rota("quais as notícias").kind == "web"
    finally:
        config.OPENROUTER_API_KEY = ""


def test_noticia_de_assunto_vai_para_a_web() -> None:
    n = skills.get("noticias")
    for t in ["notícias do Flamengo", "notícias sobre a eleição", "qual a notícia do jogo", "me conta uma piada"]:
        assert not n.reconhece(skills.Ctx(t)), t


def test_registro_e_desligadas() -> None:
    limpa()
    for sid, frase in (("moedas", "quanto tá o dólar"), ("wikipedia", "quem foi Santos Dumont"),
                       ("noticias", "quais as notícias")):
        m = skills.get(sid).para_menu()
        assert m["nome"] and m["descricao"] and len(m["exemplos"]) >= 3
        skills.ligar(sid, False)
        try:
            r = rota(frase)
            assert r.kind == "local" and "desligada" in r.reply, (sid, r)
        finally:
            skills.ligar(sid, True)
    assert not estado["chamadas"], "desligada não chama o serviço"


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
