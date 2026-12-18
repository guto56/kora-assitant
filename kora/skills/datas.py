"""Datas, feriados e lua, calculados aqui mesmo (sem internet), como a Alexa:

  "quantos dias faltam pro Natal?", "quando é o Carnaval?", "qual o próximo feriado?",
  "amanhã é feriado?", "quais os feriados de abril?", "que dia da semana cai o dia 7 de outubro?",
  "quantos dias faltam pro meu aniversário?" (data nos ajustes), "qual a fase da lua?",
  "quando é a próxima lua cheia?".

Feriados nacionais pela lei (Lei 662/1949 e Lei 14.759/2023, Consciência Negra), com Páscoa,
Carnaval, Sexta-feira Santa e Corpus Christi pelo cálculo da Páscoa. Carnaval e Corpus Christi são
pontos facultativos e ela diz isso. Feriados estaduais e municipais não entram.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

from ..text import MESES_PT, norm, now
from . import Ajuste, Ctx, Resposta, Skill
from .numeros import numeros_em_digitos

_MES = {norm(m): i + 1 for i, m in enumerate(MESES_PT)}
_MES_RE = "|".join(_MES)
_DIA_SEM = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]


def pascoa(ano: int) -> date:
    """Domingo de Páscoa (algoritmo de Meeus/Jones/Butcher, calendário gregoriano)."""
    a, b, c = ano % 19, ano // 100, ano % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    lv = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * lv) // 451
    mes = (h + lv - 7 * m + 114) // 31
    dia = (h + lv - 7 * m + 114) % 31 + 1
    return date(ano, mes, dia)


def _n_domingo(ano: int, mes: int, n: int) -> date:
    d = date(ano, mes, 1)
    d += timedelta(days=(6 - d.weekday()) % 7)
    return d + timedelta(weeks=n - 1)


def feriados(ano: int) -> list[tuple[date, str, bool]]:
    """[(data, nome com artigo, facultativo)] do ano, em ordem."""
    p = pascoa(ano)
    lista = [
        (date(ano, 1, 1), "o Ano Novo", False),
        (p - timedelta(days=48), "a segunda de Carnaval", True),
        (p - timedelta(days=47), "a terça de Carnaval", True),
        (p - timedelta(days=2), "a Sexta-feira Santa", False),
        (date(ano, 4, 21), "Tiradentes", False),
        (date(ano, 5, 1), "o Dia do Trabalho", False),
        (p + timedelta(days=60), "Corpus Christi", True),
        (date(ano, 9, 7), "a Independência", False),
        (date(ano, 10, 12), "Nossa Senhora Aparecida", False),
        (date(ano, 11, 2), "Finados", False),
        (date(ano, 11, 15), "a Proclamação da República", False),
        (date(ano, 12, 25), "o Natal", False),
    ]
    if ano >= 2024:
        lista.append((date(ano, 11, 20), "o Dia da Consciência Negra", False))
    return sorted(lista)


def _black_friday(ano: int) -> date:
    d = date(ano, 11, 1)
    quinta = d + timedelta(days=(3 - d.weekday()) % 7) + timedelta(weeks=3)
    return quinta + timedelta(days=1)


# Datas com nome: (formas faladas, nome com artigo, função do ano)
_NOMEADAS = [
    (r"natal", "o Natal", lambda a: date(a, 12, 25)),
    (r"vespera de natal|noite de natal|ceia de natal", "a véspera de Natal", lambda a: date(a, 12, 24)),
    (r"ano novo|reveillon|virada( do ano)?|primeiro do ano", "o Ano Novo", lambda a: date(a, 1, 1)),
    (r"fim do ano|ultimo dia do ano|final do ano", "o fim do ano", lambda a: date(a, 12, 31)),
    (r"carnaval", "o Carnaval", lambda a: pascoa(a) - timedelta(days=47)),
    (r"quarta feira de cinzas|quarta de cinzas|cinzas", "a Quarta-feira de Cinzas", lambda a: pascoa(a) - timedelta(days=46)),
    (r"pascoa", "a Páscoa", pascoa),
    (r"sexta feira santa|sexta santa|paixao de cristo|sexta feira da paixao", "a Sexta-feira Santa",
     lambda a: pascoa(a) - timedelta(days=2)),
    (r"corpus christi|corpus cristi", "Corpus Christi", lambda a: pascoa(a) + timedelta(days=60)),
    (r"tiradentes", "Tiradentes", lambda a: date(a, 4, 21)),
    (r"dia do trabalho|dia do trabalhador", "o Dia do Trabalho", lambda a: date(a, 5, 1)),
    (r"dia das maes", "o Dia das Mães", lambda a: _n_domingo(a, 5, 2)),
    (r"dia dos namorados", "o Dia dos Namorados", lambda a: date(a, 6, 12)),
    (r"sao joao|festa junina", "o São João", lambda a: date(a, 6, 24)),
    (r"dia dos pais", "o Dia dos Pais", lambda a: _n_domingo(a, 8, 2)),
    (r"independencia|sete de setembro|7 de setembro", "a Independência", lambda a: date(a, 9, 7)),
    (r"dia das criancas", "o Dia das Crianças", lambda a: date(a, 10, 12)),
    (r"nossa senhora aparecida|dia da padroeira", "Nossa Senhora Aparecida", lambda a: date(a, 10, 12)),
    (r"halloween|dia das bruxas", "o Halloween", lambda a: date(a, 10, 31)),
    (r"finados|dia dos mortos", "Finados", lambda a: date(a, 11, 2)),
    (r"proclamacao da republica", "a Proclamação da República", lambda a: date(a, 11, 15)),
    (r"consciencia negra", "o Dia da Consciência Negra", lambda a: date(a, 11, 20)),
    (r"black friday", "a Black Friday", _black_friday),
]


def _artigo_contraido(nome: str, prep: str) -> str:
    """('o Natal', 'para') -> 'para o Natal'; ('o Natal', 'de') -> 'do Natal'; 'Tiradentes' fica igual."""
    if prep == "de":
        if nome.startswith("o "):
            return "do " + nome[2:]
        if nome.startswith("a "):
            return "da " + nome[2:]
        return "de " + nome
    return f"{prep} {nome}"


def data_falada(d: date, ano: bool = False, hoje: date | None = None) -> str:
    s = f"{_DIA_SEM[d.weekday()]}, {d.day} de {MESES_PT[d.month - 1]}"
    hoje = hoje or now().date()
    if ano or d.year != hoje.year:
        s += f" de {d.year}"
    return s


def _maiuscula(s: str) -> str:
    return s[:1].upper() + s[1:]


# ---------------------------------------------------------------- entender datas
def _prepara(texto: str) -> str:
    s = re.sub(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b",
               lambda m: f"{m.group(1)} de {MESES_PT[int(m.group(2)) - 1]}"
               + (f" de {m.group(3) if len(m.group(3)) == 4 else '20' + m.group(3)}" if m.group(3) else "")
               if 1 <= int(m.group(2)) <= 12 else m.group(0), texto)
    s = norm(s)
    s = re.sub(r"\bprimeiro de\b", "1 de", s)
    s = numeros_em_digitos(s)
    s = re.sub(r"\b(\d+) mil e (\d+)\b", lambda m: str(int(m.group(1)) * 1000 + int(m.group(2))), s)
    s = re.sub(r"\b(\d+) mil\b", lambda m: str(int(m.group(1)) * 1000), s)
    return s


def _proxima(fn, hoje: date) -> date:
    d = fn(hoje.year)
    return d if d >= hoje else fn(hoje.year + 1)


def acha_data(s: str, hoje: date, aniversario: str = "") -> tuple[date, str] | None | str:
    """Uma data dita no texto preparado: (data, nome para falar). 'sem_aniversario' quando falta o ajuste."""
    if re.search(r"\b(meu aniversario|meu niver|aniversario)\b", s) and "de " not in s.split("aniversario")[-1][:4]:
        m = re.fullmatch(r"\s*(\d{1,2})\s*[/.-]\s*(\d{1,2})\s*", aniversario or "")
        if not m:
            return "sem_aniversario"
        dia, mes = int(m.group(1)), int(m.group(2))
        try:
            fn = lambda a: date(a, mes, dia) if not (mes == 2 and dia == 29) or a % 4 == 0 else date(a, 3, 1)  # noqa: E731
            return _proxima(fn, hoje), "o seu aniversário"
        except ValueError:
            return "sem_aniversario"
    for formas, nome, fn in _NOMEADAS:
        if re.search(rf"\b({formas})\b", s):
            a = re.search(r"\bde (20\d\d)\b", s)
            return (fn(int(a.group(1))) if a else _proxima(fn, hoje)), nome
    m = re.search(rf"\b(\d{{1,2}}) de ({_MES_RE})(?: de (\d{{4}}))?\b", s)
    if m:
        dia, mes = int(m.group(1)), _MES[m.group(2)]
        try:
            if m.group(3):
                d = date(int(m.group(3)), mes, dia)
            elif (dia, mes) == (29, 2):   # 29 de fevereiro: o próximo ano bissexto
                ano = hoje.year
                while not (ano % 4 == 0 and (ano % 100 != 0 or ano % 400 == 0)) or date(ano, 2, 29) < hoje:
                    ano += 1
                return date(ano, 2, 29), f"29 de fevereiro de {ano}"
            else:
                d = date(hoje.year, mes, dia)
                if d < hoje:
                    d = date(hoje.year + 1, mes, dia)
        except ValueError:
            return "nao_existe"
        return d, f"{dia} de {MESES_PT[mes - 1]}" + (f" de {d.year}" if m.group(3) else "")
    m = re.search(r"\bdia (\d{1,2})\b", s)
    if m:
        dia = int(m.group(1))
        ano, mes = hoje.year, hoje.month
        for _ in range(3):
            try:
                d = date(ano, mes, dia)
                if d >= hoje:
                    return d, f"dia {dia}"
            except ValueError:
                pass
            mes += 1
            if mes > 12:
                mes, ano = 1, ano + 1
        return None
    for palavra, delta in (("depois de amanha", 2), ("amanha", 1), ("hoje", 0), ("ontem", -1)):
        if re.search(rf"\b{palavra}\b", s):
            return hoje + timedelta(days=delta), palavra.replace("amanha", "amanhã")
    return None


# ---------------------------------------------------------------- lua
_SINODICO = 29.530588853
_LUA_NOVA_REF = datetime(2000, 1, 6, 18, 14, tzinfo=timezone.utc)


def idade_da_lua(quando: datetime) -> float:
    """Dias desde a última lua nova (aproximação pelo mês sinódico médio: erra menos de um dia)."""
    return ((quando - _LUA_NOVA_REF).total_seconds() / 86400) % _SINODICO


def fase_da_lua(quando: datetime) -> str:
    i = idade_da_lua(quando)
    if i < 1.5 or i >= _SINODICO - 1.5:
        return "lua nova"
    if i < 6.4:
        return "lua crescente"
    if i < 8.4:
        return "quarto crescente"
    if i < 13.8:
        return "lua crescente, quase cheia"
    if i < 15.8:
        return "lua cheia"
    if i < 21.1:
        return "lua minguante, logo depois da cheia"
    if i < 23.1:
        return "quarto minguante"
    return "lua minguante"


def proxima_fase(quando: datetime, alvo: float) -> datetime:
    """Próximo momento em que a idade da lua passa por `alvo` (0 = nova, metade = cheia)."""
    i = idade_da_lua(quando)
    falta = (alvo - i) % _SINODICO
    if falta < 0.5:
        falta += _SINODICO
    return quando + timedelta(days=falta)


# ---------------------------------------------------------------- frases
_FALTAM = re.compile(r"\b(quantos dias|quanto tempo|quanto falta|quantos dias falta|falta quanto|faltam quantos|"
                     r"quantas semanas|falta muito)\b")
_QUANDO = re.compile(r"^(?:(?:me (?:diz|fala)|voce sabe|sabe) )?(?:quando|que dia|qual (?:e )?(?:o )?dia|em que dia|"
                     r"qual (?:a )?data)(?: (?:e|vai ser|cai|sera|que cai|que e))?(?: (?:o|a|os|as|do|da))? ")
_SEMANA = re.compile(r"\b(que|qual) dia da semana\b|\bcai (em |numa |num )?que dia\b|\bcai (em )?qual dia\b")
_PROX_FERIADO = re.compile(r"\b(proximo|proxima) feriado\b|\bquando (e|vai ser|sera) o (proximo )?feriado\b|"
                           r"\btem feriado (essa|esta|nessa|nesta|na) semana\b")
_E_FERIADO = re.compile(r"\b(e|vai ser|sera|tem) feriado\b|\bferiado (hoje|amanha)\b")
_LISTA_FERIADOS = re.compile(r"\b(quais|que) (sao )?(os )?feriados\b|\bferiados (de|do|da|desse|deste|em) |"
                             r"\btem feriado (esse|este|nesse|neste|no|em) (mes|ano)\b|\btem feriado (em|no mes de) ")
_LUA = re.compile(r"\b(fase da lua|lua (de )?hoje|como (esta|ta) a lua|(a )?lua (ta|esta) (cheia|nova|crescente|minguante)|"
                  r"(proxima|quando e a|quando vai ser a|quando tem) lua (cheia|nova))\b")


def _dias_ate(d: date, hoje: date) -> int:
    return (d - hoje).days


def _quando_e(d: date, nome: str, hoje: date) -> str:
    dias = _dias_ate(d, hoje)
    if nome == "o Carnaval":
        seg = d - timedelta(days=1)
        inicio = f"O Carnaval de {d.year} {'foi' if dias < 0 else 'é'} segunda e terça, {seg.day} e {d.day} de {MESES_PT[d.month - 1]}"
        return inicio + (f", daqui a {dias - 1} dias." if dias > 1 else ".")
    quando = "hoje" if dias == 0 else "amanhã" if dias == 1 else data_falada(d, hoje=hoje)
    verbo = "é" if dias >= 0 else "foi"
    base = f"{_maiuscula(nome)} {verbo} {quando}"
    if dias > 1:
        base += f", daqui a {dias} dias"
    return base + "."


def _faltam(d: date, nome: str, hoje: date) -> str:
    dias = _dias_ate(d, hoje)
    if dias == 0:
        return f"É hoje! Hoje é {nome}." if nome not in ("hoje",) else "É hoje."
    if dias == 1:
        return f"Falta só 1 dia: {nome} é amanhã."
    if dias < 0:
        return f"Isso já passou, foi há {-dias} dia{'s' if -dias > 1 else ''}."
    sem = f", que cai numa {_DIA_SEM[d.weekday()]}" if d.weekday() < 5 else f", que cai num {_DIA_SEM[d.weekday()]}"
    alvo = f"para o {nome}" if nome.startswith("dia ") else f"para {nome}" if nome[0].isdigit() else _artigo_contraido(nome, "para")
    return f"Faltam {dias} dias {alvo}{sem}."


_RELATIVO = {"hoje": "Hoje é", "amanhã": "Amanhã é", "depois de amanhã": "Depois de amanhã é", "ontem": "Ontem foi"}


def _cai(d: date, nome: str, hoje: date) -> str:
    dias = _dias_ate(d, hoje)
    dia_sem = _DIA_SEM[d.weekday()]
    if nome in _RELATIVO:   # "que dia da semana é amanhã?" -> "Amanhã é sábado."
        return f"{_RELATIVO[nome]} {dia_sem}."
    verbo = "cai" if dias >= 0 else "caiu"
    alvo = nome if (nome[0].isdigit() or nome.startswith("dia ")) else nome
    if alvo[0].isdigit() and d.year != hoje.year and not alvo.endswith(str(d.year)):
        alvo = f"{alvo} de {d.year}"
    return f"{_maiuscula(alvo)} {verbo} {'numa' if d.weekday() < 5 else 'num'} {dia_sem}."


def _proximo_feriado(hoje: date) -> str:
    todos = [f for f in feriados(hoje.year) + feriados(hoje.year + 1) if f[0] >= hoje]
    d, nome, facult = todos[0]
    dias = _dias_ate(d, hoje)
    quando = "hoje" if dias == 0 else "amanhã" if dias == 1 else f"{data_falada(d, hoje=hoje)}, daqui a {dias} dias"
    extra = " É ponto facultativo." if facult else ""
    return f"O próximo feriado nacional é {nome}, {quando}.{extra}"


def _e_feriado(d: date, rotulo: str, hoje: date) -> str:
    achado = next((f for f in feriados(d.year) if f[0] == d), None)
    sujeito = rotulo if rotulo in ("hoje", "amanhã", "ontem", "depois de amanhã") else f"dia {d.day} de {MESES_PT[d.month - 1]}"
    verbo = "foi" if d < hoje else "é"
    if not achado:
        return f"{_maiuscula(sujeito)} não {verbo} feriado nacional."
    _, nome, facult = achado
    if facult:
        return f"{_maiuscula(sujeito)} {verbo} {nome}, ponto facultativo."
    return f"Sim, {sujeito} {verbo} feriado: {nome}."


def _lista_feriados(s: str, hoje: date) -> str:
    mes, ano = None, hoje.year
    m = re.search(rf"\b({_MES_RE})\b", s)
    if m:
        mes = _MES[m.group(1)]
        if mes < hoje.month and not re.search(r"\b\d{4}\b", s):
            ano += 1
    elif re.search(r"\b(desse|deste|esse|este|nesse|neste) mes\b|\bdo mes\b", s):
        mes = hoje.month
    elif re.search(r"\bmes que vem\b|\bproximo mes\b", s):
        mes = hoje.month % 12 + 1
        ano = hoje.year + (1 if hoje.month == 12 else 0)
    if mes is None and re.search(r"\bano que vem\b|\bproximo ano\b", s):
        ano = hoje.year + 1
    a = re.search(r"\b(20\d\d)\b", s)
    if a:
        ano = int(a.group(1))
    if mes is None:
        lista = [f for f in feriados(ano) if not f[2] and (ano != hoje.year or f[0] >= hoje)]
        if not lista:
            return f"Não tem mais feriado nacional em {ano}."
        nomes = [f"{n}, {d.day}/{d.month}" for d, n, _ in lista]
        rotulo = f"Os próximos feriados nacionais de {ano}" if ano == hoje.year else f"Os feriados nacionais de {ano}"
        return f"{rotulo}: " + "; ".join(nomes) + "."
    lista = [f for f in feriados(ano) if f[0].month == mes]
    nome_mes = f"{MESES_PT[mes - 1]}" + (f" de {ano}" if ano != hoje.year else "")
    if not lista:
        return f"Não tem feriado nacional em {nome_mes}."
    partes = [f"{n}, {_DIA_SEM[d.weekday()].split('-')[0]}, dia {d.day}" + (" (ponto facultativo)" if fac else "")
              for d, n, fac in lista]
    return f"Em {nome_mes}: " + "; ".join(partes) + "."


def _lua(s: str, agora: datetime) -> str:
    if re.search(r"\blua cheia\b", s) and re.search(r"\b(proxima|quando)\b", s):
        d = proxima_fase(agora, _SINODICO / 2)
        return f"A próxima lua cheia é por volta de {data_falada(d.date(), hoje=agora.date())}."
    if re.search(r"\blua nova\b", s) and re.search(r"\b(proxima|quando)\b", s):
        d = proxima_fase(agora, 0.0)
        return f"A próxima lua nova é por volta de {data_falada(d.date(), hoje=agora.date())}."
    return f"Hoje é {fase_da_lua(agora)}."


class Datas(Skill):
    id = "datas"
    nome = "Datas e feriados"
    descricao = ("Quantos dias faltam para uma data, feriados nacionais, que dia da semana cai uma data e a fase "
                 "da lua. Tudo calculado aqui, sem internet.")
    exemplos = ["Kora, quantos dias faltam pro Natal?", "Kora, quando é o Carnaval?", "Kora, qual o próximo feriado?",
                "Kora, amanhã é feriado?", "Kora, quais os feriados de abril?",
                "Kora, que dia da semana cai 7 de outubro?", "Kora, quantos dias faltam pro meu aniversário?",
                "Kora, qual a fase da lua?"]
    ordem = 66
    ajustes = [Ajuste("aniversario", "Seu aniversário (dia/mês)", padrao="",
                      ajuda="Ex.: 07/10. Para \"quantos dias faltam pro meu aniversário?\". Fica só neste computador.")]

    def _entende(self, ctx: Ctx) -> str | None:
        s = _prepara(ctx.text)
        agora = now()
        hoje = agora.date()
        if _LUA.search(s):
            return _lua(s, agora)
        if _PROX_FERIADO.search(s):
            return _proximo_feriado(hoje)
        dia_certo = re.search(rf"\b(hoje|amanha|ontem|dia \d+|\d+ de ({_MES_RE}))\b", s)
        if _LISTA_FERIADOS.search(s) and not dia_certo:
            return _lista_feriados(s, hoje)
        achado = None
        if _FALTAM.search(s) or _QUANDO.search(s) or _SEMANA.search(s) or _E_FERIADO.search(s):
            achado = acha_data(s, hoje, self.ajuste("aniversario"))
        if achado == "sem_aniversario":
            return "Ainda não sei o seu aniversário. Dá pra colocar no menu Skills, em Datas e feriados."
        if achado == "nao_existe":   # "31 de fevereiro"
            return "Essa data não existe."
        if not achado:
            return None
        d, nome = achado
        if _E_FERIADO.search(s) and not _FALTAM.search(s):
            return _e_feriado(d, nome, hoje)
        if _SEMANA.search(s):
            return _cai(d, nome, hoje)
        if _FALTAM.search(s):
            if re.search(r"\bquantas semanas\b", s) and _dias_ate(d, hoje) >= 7:
                sem, dias = divmod(_dias_ate(d, hoje), 7)
                resto = f" e {dias} dia{'s' if dias > 1 else ''}" if dias else ""
                return f"Faltam {sem} semana{'s' if sem > 1 else ''}{resto} {_artigo_contraido(nome, 'para')}."
            return _faltam(d, nome, hoje)
        if nome in ("hoje", "amanhã", "ontem", "depois de amanhã"):
            return None   # "que dia é amanhã" e afins ficam com a skill Hora / a IA
        return _quando_e(d, nome, hoje)

    def reconhece(self, ctx: Ctx) -> bool:
        try:
            return self._entende(ctx) is not None
        except Exception:
            return False

    async def responder(self, ctx: Ctx) -> Resposta | None:
        r = self._entende(ctx)
        return Resposta(r) if r else None

    def status(self):
        aniv = self.ajuste("aniversario")
        return {"pronta": True, "texto": "funciona sem internet" + (f" · aniversário: {aniv}" if aniv else "")}


SKILL = Datas()
