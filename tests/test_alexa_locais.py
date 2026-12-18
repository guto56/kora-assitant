"""Skills tipo Alexa calculadas aqui, sem internet: contas e conversões, datas e feriados,
sorteios e hora em outras cidades. O geocoding (cidade que não está na tabela) é simulado.

Rodar:  python tests/test_alexa_locais.py
"""
from __future__ import annotations

import asyncio
import os
import random
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["KORA_DADOS"] = tempfile.mkdtemp(prefix="kora-teste-")
for k in ("OPENROUTER_API_KEY", "HA_URL", "HA_TOKEN", "KORA_CIDADE", "ELEVENLABS_API_KEY", "CARTESIA_API_KEY"):
    os.environ[k] = ""
os.environ["KORA_TZ"] = "America/Cuiaba"

import httpx  # noqa: E402

from kora import router, skills  # noqa: E402
from kora.skills import clima, contas, datas, hora, sorteios  # noqa: E402

TZ = ZoneInfo("America/Cuiaba")
geo = {"falhar": False, "chamadas": 0}


def _geo(req: httpx.Request) -> httpx.Response:
    geo["chamadas"] += 1
    if geo["falhar"]:
        return httpx.Response(503)
    if "ulan" in req.url.params.get("name", "").lower():
        return httpx.Response(200, json={"results": [{"name": "Ulan Bator", "latitude": 47.9, "longitude": 106.9,
                                                      "country_code": "MN", "timezone": "Asia/Ulaanbaatar"}]})
    return httpx.Response(200, json={})


clima._http = httpx.AsyncClient(transport=httpx.MockTransport(_geo))


def rota(text: str, estado: dict | None = None, history: list | None = None) -> router.Route:
    return asyncio.run(router.route(text, history or [], estado or {}))


def fala(text: str) -> str:
    r = rota(text)
    assert r.kind == "local", (text, r.kind)
    return r.reply or ""


# ---------------------------------------------------------------- contas
def test_contas() -> None:
    casos = {
        "Quanto é 7 vezes 8?": "7 vezes 8 é 56.",
        "quanto e 7 x 8": "7 vezes 8 é 56.",
        "quanto é sete vezes oito": "7 vezes 8 é 56.",
        "quanto é 15% de 80": "15 por cento de 80 é 12.",
        "quinze por cento de oitenta": "15 por cento de 80 é 12.",
        "raiz quadrada de 144": "A raiz quadrada de 144 é 12.",
        "quanto é 2,5 + 3,25": "2,5 mais 3,25 é 5,75.",
        "100 dividido por 3": "100 dividido por 3 é 33,33.",
        "calcula 2 elevado a 10": "2 elevado a 10 é 1024.",
        "quanto é 5 ao quadrado": "5 ao quadrado é 25.",
        "quanto é dois mil e quinhentos menos quinhentos": "2500 menos 500 é 2000.",
        "quanto é 1.000 vezes 3": "1000 vezes 3 é 3000.",
        "quanto da 10 menos 15": "10 menos 15 é menos 5.",
        "quanto é 2 mais 3 vezes 4": "2 mais 3 vezes 4 é 14.",
        "200 com 10% de desconto": "200 com 10 por cento de desconto fica 180.",
        "quanto é 25 é quantos por cento de 200": "25 é 12,5 por cento de 200.",
        "quanto é 10 dividido por 0": "Não dá pra dividir por zero.",
        "quanto e 7 vezes 8 por favor": "7 vezes 8 é 56.",
    }
    for dito, esperado in casos.items():
        assert fala(dito) == esperado, (dito, fala(dito))


def test_conversoes() -> None:
    casos = {
        "quantos centímetros tem um metro?": "1 metro tem 100 centímetros.",
        "quantos centimetros tem 1 metro": "1 metro tem 100 centímetros.",
        "converte 10 km em milhas": "10 quilômetros são 6,21 milhas.",
        "30 graus Celsius em Fahrenheit": "30 graus Celsius são 86 graus Fahrenheit.",
        "100 fahrenheit em celsius": "100 graus Fahrenheit são 37,78 graus Celsius.",
        "quantas colheres de sopa tem uma xícara": "1 xícara tem 16 colheres de sopa.",
        "quantos gramas tem meio quilo": "0,5 quilo tem 500 gramas.",
        "quantos minutos tem uma hora e meia": "1,5 hora tem 90 minutos.",
        "5 pés em metros": "5 pés são 1,52 metro.",
        "quantas xícaras são 500 ml": "500 mililitros são 2,08 xícaras.",
        "quantos megas tem um giga": "1 gigabyte tem 1024 megabytes.",
        "120 km por hora em milhas por hora": "120 quilômetros por hora são 74,56 milhas por hora.",
        "1 arroba são quantos quilos": "1 arroba é 15 quilos.",
    }
    for dito, esperado in casos.items():
        assert fala(dito) == esperado, (dito, fala(dito))


def test_contas_nao_rouba_outras_frases() -> None:
    c = skills.get("contas")
    for t in ["quanto é o dólar", "quanto custa um iPhone", "quanto falta pro natal", "qual é a capital da França",
              "quantos graus em São Paulo", "timer de 10 minutos", "coloca 2 quilos de arroz na lista",
              "me lembra daqui a 20 minutos de tirar o bolo", "volume 5", "quanto falta no timer",
              "quantos anos tem o Pelé", "toca 2 músicas do Queen"]:
        assert not c.reconhece(skills.Ctx(t)), t
    assert skills.get("clima").reconhece(skills.Ctx("quantos graus em São Paulo"))
    assert rota("timer de 10 minutos").acoes[0]["tipo"] == "timer"
    assert rota("coloca 2 quilos de arroz na lista").reply.startswith("Coloquei")


def test_numero_falado() -> None:
    assert contas.numero(56) == "56" and contas.numero(2.5) == "2,5" and contas.numero(-3) == "menos 3"
    assert contas.numero(1 / 3) == "0,333" and contas.numero(1234.56) == "1234,6"


# ---------------------------------------------------------------- datas e feriados
def _hoje(d: date, h: int = 10) -> None:
    datas.now = lambda: datetime(d.year, d.month, d.day, h, 0, tzinfo=TZ)


def test_pascoa_e_feriados() -> None:
    assert datas.pascoa(2025) == date(2025, 4, 20)
    assert datas.pascoa(2026) == date(2026, 4, 5)
    assert datas.pascoa(2027) == date(2027, 3, 28)
    nomes = {n for _, n, _ in datas.feriados(2026)}
    assert "o Dia da Consciência Negra" in nomes and "Tiradentes" in nomes
    assert "o Dia da Consciência Negra" not in {n for _, n, _ in datas.feriados(2023)}
    carnaval = [d for d, n, f in datas.feriados(2026) if "Carnaval" in n]
    assert carnaval == [date(2026, 2, 16), date(2026, 2, 17)]


def test_quantos_dias_faltam() -> None:
    _hoje(date(2026, 12, 18))
    assert fala("quantos dias faltam pro Natal?") == "Faltam 7 dias para o Natal, que cai numa sexta-feira."
    assert fala("quantos dias faltam pro natal") == "Faltam 7 dias para o Natal, que cai numa sexta-feira."
    assert fala("quanto tempo falta pro ano novo") == "Faltam 14 dias para o Ano Novo, que cai numa sexta-feira."
    assert fala("quantos dias faltam para 25 de dezembro") == "Faltam 7 dias para 25 de dezembro, que cai numa sexta-feira."
    assert fala("quantos dias faltam pra 25/12") == "Faltam 7 dias para 25 de dezembro, que cai numa sexta-feira."
    assert fala("quantas semanas faltam pro carnaval") == "Faltam 7 semanas e 4 dias para o Carnaval."
    _hoje(date(2026, 12, 24))
    assert fala("quantos dias faltam pro natal") == "Falta só 1 dia: o Natal é amanhã."
    _hoje(date(2026, 12, 25))
    assert fala("quantos dias faltam pro natal") == "É hoje! Hoje é o Natal."
    _hoje(date(2026, 12, 26))
    assert fala("quantos dias faltam pro natal").startswith("Faltam 364 dias para o Natal")


def test_quando_e() -> None:
    _hoje(date(2026, 12, 18))
    assert fala("quando é o carnaval?") == "O Carnaval de 2027 é segunda e terça, 8 e 9 de fevereiro, daqui a 52 dias."
    assert fala("quando é a páscoa") == "A Páscoa é domingo, 28 de março de 2027, daqui a 100 dias."
    assert fala("quando é o dia das mães") == "O Dia das Mães é domingo, 9 de maio de 2027, daqui a 142 dias."
    assert fala("que dia da semana cai o natal") == "O Natal cai numa sexta-feira."
    assert fala("7 de outubro cai em que dia da semana") == "7 de outubro de 2027 cai numa quinta-feira."


def test_feriados() -> None:
    _hoje(date(2026, 12, 18))
    assert fala("qual o próximo feriado") == ("O próximo feriado nacional é o Natal, sexta-feira, 25 de dezembro, "
                                             "daqui a 7 dias.")
    assert fala("amanhã é feriado?") == "Amanhã não é feriado nacional."
    assert fala("dia 25 de dezembro é feriado?") == "Sim, dia 25 de dezembro é feriado: o Natal."
    assert fala("quais os feriados de abril") == "Em abril de 2027: Tiradentes, quarta, dia 21."
    assert fala("tem feriado esse mês?") == "Em dezembro: o Natal, sexta, dia 25."
    _hoje(date(2026, 2, 15))
    assert fala("amanhã é feriado") == "Amanhã é a segunda de Carnaval, ponto facultativo."
    _hoje(date(2026, 4, 20))
    assert fala("amanhã é feriado?") == "Sim, amanhã é feriado: Tiradentes."


def test_aniversario_nos_ajustes() -> None:
    _hoje(date(2026, 12, 18))
    assert "não sei o seu aniversário" in fala("quantos dias faltam pro meu aniversário")
    skills.guardar_ajustes(skills.get("datas"), {"aniversario": "07/10"})
    try:
        assert fala("quantos dias faltam pro meu aniversário?") == \
            "Faltam 293 dias para o seu aniversário, que cai numa quinta-feira."
        assert "aniversário: 07/10" in skills.get("datas").para_menu()["status"]["texto"]
    finally:
        skills.guardar_ajustes(skills.get("datas"), {"_limpar": ["aniversario"]})


def test_lua() -> None:
    lua_cheia = datetime(2026, 12, 24, 12, 0, tzinfo=TZ)   # lua cheia de verdade: 24/12/2026
    assert datas.fase_da_lua(lua_cheia) == "lua cheia"
    assert datas.fase_da_lua(datetime(2026, 12, 9, 12, 0, tzinfo=TZ)) == "lua nova"   # nova: 9/12/2026
    datas.now = lambda: datetime(2026, 12, 18, 10, 0, tzinfo=TZ)
    assert fala("quando é a próxima lua cheia?") == "A próxima lua cheia é por volta de quinta-feira, 24 de dezembro."
    assert fala("qual a fase da lua").startswith("Hoje é lua crescente")


def test_datas_nao_rouba() -> None:
    d = skills.get("datas")
    for t in ["que dia é hoje", "quanto falta no timer", "quanto falta pro arroz", "que horas são",
              "quanto tempo dura um jogo de futebol", "quanto custa o natal luz"]:
        assert not d.reconhece(skills.Ctx(t)), t
    estado = {"timers": [{"id": "a", "nome": "arroz", "alarme": False, "fim": int(datetime.now().timestamp() * 1000) + 60000}]}
    assert "arroz" in rota("quanto falta pro arroz", estado).reply


# ---------------------------------------------------------------- sorteios
def test_sorteios() -> None:
    sorteios._rng = random.Random(7)
    assert fala("cara ou coroa") in ("Deu cara.", "Deu coroa.")
    assert fala("joga uma moeda") in ("Deu cara.", "Deu coroa.")
    r = fala("rola um dado")
    assert r.startswith("Deu ") and 1 <= int(r[4:-1]) <= 6, r
    r = fala("rola dois dados")
    assert "Total" in r, r
    assert fala("rola um dado de 20 lados").startswith("No dado de 20 lados deu ")
    for _ in range(20):
        n = int(fala("escolhe um número de 1 a 3").rstrip("."))
        assert 1 <= n <= 3
    assert 1 <= int(fala("número aleatório até 5").rstrip(".")) <= 5
    for _ in range(10):
        assert fala("sorteia entre João, Maria e Pedro") in ("João.", "Maria.", "Pedro.")
        assert fala("escolhe entre pizza ou hambúrguer") in ("Pizza.", "Hambúrguer.")
    assert fala("pedra, papel e tesoura").startswith("Eu escolho ")
    r = fala("pedra papel tesoura, eu vou de pedra")
    assert any(x in r for x in ("Empate", "Você ganhou", "Ganhei")), r


def test_sorteios_nao_rouba() -> None:
    s = skills.get("sorteios")
    for t in ["escolhe uma música pra mim", "qual o número do telefone", "dados do celular", "toca uma música",
              "sorteia entre Ana", "qual a capital da França", "me fala um número de telefone"]:
        assert not s.reconhece(skills.Ctx(t)), t


# ---------------------------------------------------------------- hora em outras cidades
def test_hora_em_outras_cidades() -> None:
    aqui = datetime(2026, 12, 17, 23, 11, tzinfo=TZ)
    assert hora.frase_hora_em("Asia/Tokyo", "em Tóquio", aqui) == "Em Tóquio são 12:11, já de sexta, 13 horas a mais que aqui."
    assert hora.frase_hora_em("America/New_York", "em Nova York", aqui) == "Em Nova York são 22:11, 1 hora a menos que aqui."
    assert hora.frase_hora_em("America/Manaus", "em Manaus", aqui) == "Em Manaus são 23:11, o mesmo horário daqui."
    assert hora.frase_hora_em("America/Sao_Paulo", "em Brasília", aqui) == "Em Brasília é 0:11, já de sexta, 1 hora a mais que aqui."
    geo["chamadas"] = 0
    for t in ["que horas são em Tóquio?", "que horas sao em toquio", "qual o horário de Lisboa", "que horas são no Japão",
              "que horas são agora em Nova York"]:
        r = rota(t)
        assert r.kind == "local" and r.reply and "hora" in r.reply, (t, r)
    assert rota("que horas são no Japão").reply.startswith(("No Japão são ", "No Japão é "))  # "é 1:05", "é meio-dia"
    assert geo["chamadas"] == 0, "as cidades da tabela não usam a internet"
    assert rota("que horas são em Ulan Bator").reply.startswith(("Em Ulan Bator são ", "Em Ulan Bator é "))  # "é meia-noite"


def test_hora_cidade_desconhecida_ou_sem_internet() -> None:
    clima._geo.clear()
    geo["falhar"] = True
    try:
        r = rota("que horas são em Ulan Bator")
        assert r.kind != "local", r      # não inventa: segue para a pesquisa (ou para a IA)
    finally:
        geo["falhar"] = False
    assert rota("que horas são").reply.startswith(("Agora", "São", "É"))
    assert rota("que horas são em casa").reply.startswith(("Agora", "São", "É"))
    h = skills.get("hora")
    for t in ["hora de dormir", "qual o horário de funcionamento do mercado", "qual o horário de verão"]:
        assert not h.reconhece(skills.Ctx(t)), t


# ---------------------------------------------------------------- menu
def test_registro_e_desligadas() -> None:
    ids = [s.id for s in skills.REGISTRO]
    for esperado in ("contas", "datas", "sorteios"):
        assert esperado in ids, ids
        m = skills.get(esperado).para_menu()
        assert m["nome"] and m["descricao"] and len(m["exemplos"]) >= 3 and m["status"]["pronta"]
    for sid, frase in (("contas", "quanto é 7 vezes 8"), ("datas", "quantos dias faltam pro natal"),
                       ("sorteios", "cara ou coroa")):
        skills.ligar(sid, False)
        try:
            r = rota(frase)
            assert r.kind == "local" and "desligada" in r.reply, (sid, r)
        finally:
            skills.ligar(sid, True)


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
