"""Números, durações e horários falados em português ("dez minutos", "uma hora e meia",
"às 7 e meia da noite", "amanhã às 9", "daqui a 20 minutos"). Tudo local, sem custo.

Recebe texto já normalizado por kora.text.norm (minúsculo, sem acento nem pontuação).
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from ..text import norm

UNIDADES = {"zero": 0, "um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5,
            "seis": 6, "sete": 7, "oito": 8, "nove": 9}
DEZ_A_DEZENOVE = {"dez": 10, "onze": 11, "doze": 12, "treze": 13, "quatorze": 14, "catorze": 14, "quinze": 15,
                  "dezesseis": 16, "dezasseis": 16, "dezessete": 17, "dezoito": 18, "dezenove": 19}
DEZENAS = {"vinte": 20, "trinta": 30, "quarenta": 40, "cinquenta": 50, "sessenta": 60, "setenta": 70,
           "oitenta": 80, "noventa": 90}
CENTENAS = {"cem": 100, "cento": 100, "duzentos": 200, "duzentas": 200, "trezentos": 300, "trezentas": 300,
            "quatrocentos": 400, "quinhentos": 500, "seiscentos": 600, "setecentos": 700, "oitocentos": 800,
            "novecentos": 900}
_TODOS = {**UNIDADES, **DEZ_A_DEZENOVE, **DEZENAS, **CENTENAS}


def _cabe(total: int, w: str) -> bool:
    """A palavra pode continuar o número que já está sendo lido? ("vinte" + "cinco" sim, "dois" + "trinta" não)"""
    if w in CENTENAS:
        return total == 0
    if w in DEZENAS or w in DEZ_A_DEZENOVE:
        return total % 100 == 0
    if w in UNIDADES:
        return total % 10 == 0 and not 10 <= total % 100 <= 19 and w != "zero"
    return False


def numeros_em_digitos(t: str) -> str:
    """'vinte e cinco minutos' -> '25 minutos'; 'uma hora e meia' -> '1 hora e meia'."""
    words = t.split()
    out: list[str] = []
    i = 0
    while i < len(words):
        w = words[i]
        if w not in _TODOS:
            out.append(w)
            i += 1
            continue
        total = _TODOS[w]
        j = i + 1
        while j < len(words):
            if words[j] in _TODOS and _cabe(total, words[j]):
                total += _TODOS[words[j]]
                j += 1
            elif words[j] == "e" and j + 1 < len(words) and words[j + 1] in _TODOS and _cabe(total, words[j + 1]):
                total += _TODOS[words[j + 1]]
                j += 2
            else:
                break
        out.append(str(total))
        i = j
    return " ".join(out)


def _prepara(t: str) -> str:
    t = numeros_em_digitos(norm(t))   # "às 21:45" -> "as 21 45"
    t = re.sub(r"\b(\d{1,2})h(\d{2})\b", r"\1 h \2", t)            # 1h30, 18h30
    t = re.sub(r"\b(\d+)(h|min|seg|s)\b", r"\1 \2", t)             # 18h, 10min
    return re.sub(r"\s+", " ", t).strip()


_UNIDADE = {"h": 3600, "hr": 3600, "hrs": 3600, "hora": 3600, "horas": 3600,
            "min": 60, "mins": 60, "minuto": 60, "minutos": 60,
            "s": 1, "seg": 1, "segs": 1, "segundo": 1, "segundos": 1}
_DUR_RE = re.compile(r"\b(\d+)\s*(horas?|hrs?|h|minutos?|mins?|min|segundos?|segs?|seg|s)\b"
                     r"(?:\s+e\s+(meia|meio)\b|\s+(?:e\s+)?(\d+)\b(?!\s*(?:horas?|hrs?|h|minutos?|mins?|min|segundos?|segs?|seg|s)\b))?")
_MEIA_HORA_RE = re.compile(r"\bmeia hora\b")


def duracao(t: str) -> tuple[int, list[tuple[int, int]]] | None:
    """Segundos de uma duração falada e onde ela está no texto preparado (para tirar do resto).
    None quando não há duração."""
    s = _prepara(t)
    total = 0
    spans: list[tuple[int, int]] = []
    for m in _MEIA_HORA_RE.finditer(s):
        total += 1800
        spans.append(m.span())
    for m in _DUR_RE.finditer(s):
        mult = _UNIDADE[m.group(2)]
        total += int(m.group(1)) * mult
        if m.group(3):
            total += mult // 2
        elif m.group(4):
            total += int(m.group(4)) * (60 if mult == 3600 else 1 if mult == 60 else 0)
        spans.append(m.span())
    return (total, spans) if total > 0 else None


def sem_duracao(t: str) -> str:
    """O texto preparado sem as durações ("timer do arroz de 10 minutos" -> "timer do arroz de")."""
    s = _prepara(t)
    d = duracao(t)
    if not d:
        return s
    for a, b in sorted(d[1], reverse=True):
        s = s[:a] + " \x00 " + s[b:]
    s = re.sub(r"\x00(\s+e\s+\x00)+", "\x00", s).replace("\x00", " ")
    return re.sub(r"\s+", " ", s).strip()


def falar_duracao(seg: int) -> str:
    """600 -> '10 minutos'; 5400 -> '1 hora e 30 minutos'; 90 -> '1 minuto e 30 segundos'."""
    seg = max(0, int(round(seg)))
    h, resto = divmod(seg, 3600)
    m, s = divmod(resto, 60)
    partes = []
    if h:
        partes.append(f"{h} hora" + ("s" if h > 1 else ""))
    if m:
        partes.append(f"{m} minuto" + ("s" if m > 1 else ""))
    if s and not h:
        partes.append(f"{s} segundo" + ("s" if s > 1 else ""))
    if not partes:
        return "menos de 1 segundo"
    return " e ".join(partes) if len(partes) <= 2 else f"{partes[0]}, {partes[1]} e {partes[2]}"


DIAS_SEMANA = {"segunda": 0, "terca": 1, "quarta": 2, "quinta": 3, "sexta": 4, "sabado": 5, "domingo": 6}
_REL_RE = re.compile(r"\b(daqui a|daqui|em|dentro de|depois de)\s+(.*)")
_HORA_RE = re.compile(
    r"\b(?:as|a|pras|para as|pra|ate as)\s+(\d{1,2})(?:\s*(?:h|horas?))?(?:\s+(?:e\s+)?(meia|\d{1,2}))?(?:\s*minutos?)?"
    r"(?:\s+(da manha|da tarde|da noite|da madrugada))?\b")
_HORA_SOLTA_RE = re.compile(
    r"\b(\d{1,2})\s*(?:h|horas)(?:\s+(?:e\s+)?(meia|\d{2}))?(?:\s+(da manha|da tarde|da noite|da madrugada))?\b")
_MEIO_RE = re.compile(r"\b(?:ao |a |o )?(meio dia|meia noite)(?: e (meia|\d{1,2})(?: minutos?)?)?\b")
# "15 pras 8", "às dez para as oito", "vinte pro meio dia" e "às 8 menos 15": minutos antes da hora
_ANTES_RE = re.compile(
    r"\b(?:(?:as|a) )?(\d{1,2})(?: minutos?)? (?:pras|pra|para as|para a|para|pro|pros|para o) (?:as |a )?"
    r"(\d{1,2}|meio dia|meia noite)(?: (?:h|horas?))?(?: (da manha|da tarde|da noite|da madrugada))?\b")
_MENOS_RE = re.compile(
    r"\b(?:(?:as|a) )?(\d{1,2})(?: (?:h|horas?))? menos (\d{1,2})(?: minutos?)?"
    r"(?: (da manha|da tarde|da noite|da madrugada))?\b")


def _com_periodo(h: int, periodo: str | None) -> int:
    if periodo in ("da tarde", "da noite") and h < 12:
        h += 12
    if periodo in ("da manha", "da madrugada") and h == 12:
        h = 0
    if periodo == "da noite" and h == 12:   # "meia-noite" dita como "12 da noite"
        h = 0
    return h


def _candidatos(s: str):
    """Cada jeito de dizer a hora que aparece no texto: (início, -tamanho, resultado)."""
    m = _ANTES_RE.search(s)
    if m and 1 <= int(m.group(1)) <= 30:
        alvo = m.group(2)
        h = 12 if alvo == "meio dia" else 0 if alvo == "meia noite" else int(alvo)
        explicito = alvo in ("meio dia", "meia noite") or bool(m.group(3)) or h == 0 or h > 12
        h = _com_periodo(h, m.group(3))
        if h <= 24:
            total = (h % 24) * 60 - int(m.group(1))
            yield m.start(), -len(m.group()), ((total // 60) % 24, total % 60, m.span(), explicito)
    m = _MENOS_RE.search(s)
    if m and 1 <= int(m.group(2)) <= 30 and int(m.group(1)) <= 24:
        h = _com_periodo(int(m.group(1)), m.group(3))
        total = (h % 24) * 60 - int(m.group(2))
        yield m.start(), -len(m.group()), ((total // 60) % 24, total % 60, m.span(),
                                          bool(m.group(3)) or h == 0 or h > 12)
    m = _MEIO_RE.search(s)
    if m:
        mins = m.group(2)
        mi = 30 if mins == "meia" else int(mins) if mins else 0
        if mi <= 59:
            yield m.start(), -len(m.group()), ((12 if m.group(1) == "meio dia" else 0), mi, m.span(), True)
    m = _HORA_RE.search(s) or _HORA_SOLTA_RE.search(s)
    if m and not (m.group(2) is None and re.search(r"minutos?$", m.group())):   # "a 5 minutos" é duração
        h = int(m.group(1))
        mins = m.group(2)
        periodo = m.group(3)
        mi = 30 if mins == "meia" else int(mins) if mins else 0
        explicito = bool(periodo) or h == 0 or h > 12
        h = _com_periodo(h, periodo)
        if h == 24 and mi == 0:   # "às 24 horas" é meia-noite
            h = 0
        if h <= 23 and mi <= 59:
            yield m.start(), -len(m.group()), (h, mi, m.span(), explicito)


def horario_invalido(t: str) -> tuple[int, int] | None:
    """Onde, no texto preparado, há uma hora que não existe ("às 25 horas", "às 7 e 70")."""
    s = _prepara(t)
    for rx in (_HORA_RE, _HORA_SOLTA_RE):
        for m in rx.finditer(s):
            if m.group(2) is None and re.search(r"minutos?$", m.group()):
                continue
            h, mins = int(m.group(1)), m.group(2)
            mi = 30 if mins == "meia" else int(mins) if mins else 0
            if h > 24 or mi > 59 or (h == 24 and mi):
                return m.span()
    return None


def _hora_do_texto(s: str) -> tuple[int, int, tuple[int, int], bool] | None:
    """(hora, minuto, onde está no texto, se a pessoa deixou claro manhã/tarde). Vale o primeiro
    horário do texto ("às 9 de levar 2 pra 3" é 9 horas, não 2 pras 3)."""
    achados = sorted(_candidatos(s), key=lambda c: (c[0], c[1]))
    return achados[0][2] if achados else None


_MESES = {m: i + 1 for i, m in enumerate(("janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho", "agosto",
                                           "setembro", "outubro", "novembro", "dezembro"))}


def _dia_do_mes(dia: int, mes: int | None, agora: datetime, hm: tuple[int, int]):
    """A próxima vez que cai o dia `dia` (do mês `mes`, se disse), contando a hora: o dia de hoje
    com a hora já passada vai para o próximo mês (ou ano)."""
    ano, m = agora.year, mes or agora.month
    for _ in range(14):
        try:
            d = agora.replace(year=ano, month=m, day=dia).date()
        except ValueError:
            d = None
        if d and (d > agora.date() or (d == agora.date() and hm > (agora.hour, agora.minute))):
            return d
        if mes:
            ano += 1
        else:
            m, ano = (1, ano + 1) if m == 12 else (m + 1, ano)
    return None


def onde_esta_a_hora(t: str) -> tuple[int, int] | None:
    """Onde está a hora no texto preparado (para tirar do assunto do lembrete), mesmo sem dia válido."""
    hh = _hora_do_texto(_prepara(t))
    return hh[2] if hh else None


_DIA_FALADO = re.compile(rf"\b(depois de amanha|amanha|hoje)\b|"
                        rf"\b(?:n[oa] |n[oa]s? proxim[oa]s? |proxim[oa] )?(segunda|terca|quarta|quinta|sexta|sabado|domingo)(?: feira)?\b|"
                        rf"\b(?:n?o )?(dia \d{{1,2}}(?: de (?:{'|'.join(_MESES)}))?)\b")
_COM_ACENTO = {"amanha": "amanhã", "depois de amanha": "depois de amanhã", "terca": "terça", "sabado": "sábado",
               "marco": "março"}


def dia_sem_hora(t: str) -> tuple[tuple[int, int], str] | None:
    """O dia dito sem hora ("me lembra amanhã de…"): onde está no texto preparado e como falar
    ("amanhã", "sexta", "dia 25")."""
    m = _DIA_FALADO.search(_prepara(t))
    if not m:
        return None
    falado = " ".join(_COM_ACENTO.get(w, w) for w in next(g for g in m.groups() if g).split())
    return m.span(), falado.replace("depois de amanha", "depois de amanhã")


def data_invalida(t: str) -> tuple[int, int] | None:
    """Onde, no texto preparado, há um dia que não existe ("dia 30 de fevereiro", "dia 32")."""
    s = _prepara(t)
    for m in re.finditer(rf"\b(?:n?o )?dia (\d{{1,2}})(?: de ({'|'.join(_MESES)}))?\b", s):
        dia, mes = int(m.group(1)), _MESES.get(m.group(2) or "")
        maximo = {2: 29, 4: 30, 6: 30, 9: 30, 11: 30}.get(mes, 31) if mes else 31
        if not 1 <= dia <= maximo:
            return m.span()
    return None


def horario(t: str, agora: datetime, noite_se_passou: bool = False) -> tuple[datetime, list[tuple[int, int]]] | None:
    """Quando, no futuro, a pessoa quer algo: 'daqui a 20 minutos', 'às 18h', 'amanhã às 7 e meia',
    'sábado às 10'. Devolve a hora (com o fuso de 'agora') e onde isso estava no texto preparado.

    Como a gente fala em 12 horas, "hoje às 8" depois das 8 da manhã é 8 da noite. Com
    noite_se_passou (lembretes), "às 8" sem dia também: vira 20 h de hoje se as 8 já passaram."""
    s = _prepara(t)
    rel = _REL_RE.search(s)
    if rel:
        d = duracao(rel.group(2))
        if d:
            # o trecho da duração dentro de s: do "daqui a" até o fim da última duração achada
            fim = rel.start(2) + max(b for _, b in d[1])
            return agora + timedelta(seconds=d[0]), [(rel.start(), fim)]
        if rel.group(1) in ("daqui a", "daqui", "dentro de") and not _hora_do_texto(s[:rel.start()]):
            return None   # "daqui a 0 minutos": não vira "à 0 hora" (meia-noite)
    hh = _hora_do_texto(s)
    if not hh:
        return None
    h, mi, span, explicito = hh
    spans = [span]
    dia = None
    hoje = False
    for palavra, delta in (("depois de amanha", 2), ("amanha", 1), ("hoje", 0)):
        m = re.search(rf"\b{palavra}\b", s)
        if m:
            dia = agora.date() + timedelta(days=delta)
            hoje = delta == 0
            spans.append(m.span())
            break
    if dia is None:
        m = re.search(r"\b(?:n[oa] |n[oa]s? proxim[oa]s? |proxim[oa] )?(segunda|terca|quarta|quinta|sexta|sabado|domingo)(?: feira)?\b", s)
        if m:
            alvo = DIAS_SEMANA[m.group(1)]
            delta = (alvo - agora.weekday()) % 7
            dia = agora.date() + timedelta(days=delta)
            spans.append(m.span())
            if delta == 0 and (h, mi) <= (agora.hour, agora.minute):
                dia += timedelta(days=7)
    if dia is None:   # "no dia 25 às 10", "dia 3 de janeiro às 9"
        m = re.search(rf"\b(?:n?o )?dia (\d{{1,2}})(?: de ({'|'.join(_MESES)}))?\b", s)
        if m:
            n, mes = int(m.group(1)), _MESES.get(m.group(2) or "")
            if n == agora.day and mes in (None, agora.month):
                hoje = True          # "dia 18 às 9" no próprio dia 18 é como "hoje às 9"
            dia = _dia_do_mes(n, mes, agora, (h, mi))
            if dia is None:
                return None
            spans.append(m.span())
    quando = agora.replace(hour=h, minute=mi, second=0, microsecond=0)
    if (hoje or (dia is None and noite_se_passou)) and not explicito and 1 <= h <= 11 and quando <= agora:
        noite = quando + timedelta(hours=12)
        if noite > agora:
            return noite, spans
    if dia is not None:
        quando = quando.replace(year=dia.year, month=dia.month, day=dia.day)
    elif quando <= agora:
        quando += timedelta(days=1)
    return quando, spans


def texto_preparado(t: str) -> str:
    return _prepara(t)


def falar_quando(quando: datetime, agora: datetime) -> str:
    """'hoje às 18 horas', 'amanhã às 7:30', 'sábado às 10 horas', 'amanhã à meia-noite e 10'."""
    if quando.minute == 0 and quando.hour in (0, 12):
        prefixo, hora = ("à", "meia-noite") if quando.hour == 0 else ("ao", "meio-dia")
    elif quando.hour == 0:
        prefixo, hora = "à", f"meia-noite e {quando.minute}"
    else:
        hora = f"{quando.hour} horas" if quando.minute == 0 else f"{quando.hour}:{quando.minute:02d}"
        prefixo = "à" if quando.hour == 1 else "às"
        if quando.hour == 1 and quando.minute == 0:
            hora = "1 hora"
    dias = (quando.date() - agora.date()).days
    if dias == 0:
        dia = "hoje"
    elif dias == 1:
        dia = "amanhã"
    elif dias == -1:
        dia = "ontem"
    elif 0 < dias < 7:
        dia = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"][quando.weekday()]
    else:
        meses = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
                 "novembro", "dezembro")
        dia = f"dia {quando.day} de {meses[quando.month - 1]}"   # falado: "25/12" viraria "25 barra 12"
        if quando.year != agora.year and (quando.date() - agora.date()).days > 180:
            dia += f" de {quando.year}"
    return f"{dia} {prefixo} {hora}"
