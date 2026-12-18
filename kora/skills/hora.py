"""Hora e data, respondidas aqui mesmo com o relógio de KORA_TZ. Zero custo, zero espera.

Também a hora em outras cidades ("que horas são em Tóquio?"): as mais comuns estão na tabela abaixo
(sem internet); as outras, pelo fuso que o geocoding do Open-Meteo devolve (o mesmo do Clima).
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from ..text import data_extenso, hora_falada, now
from . import Ctx, Resposta, Skill

log = logging.getLogger("kora.hora")

_HORA = re.compile(r"(^|\b(sabe|me diz|me fala|diz|fala|voce sabe|kora|cora) )(que|q) ?horas?( (sao|e))?( agora)?( por favor)?$"
                   r"|^(me )?(diz|fala) (as|a) horas?( por favor)?$|^horas?$|^(que|qual) (e )?a hora( agora)?$")
_DATA = re.compile(r"^(que|qual) (dia|data) (e|eh) hoje$|^(qual )?(a )?data de hoje$|^hoje e (que|qual) dia$|^que dia (e )?hoje$")
_SEMANA = re.compile(r"^(que|qual) dia da semana (e )?hoje$")
# "que dia é amanhã?", "que dia foi ontem?", "que dia da semana é amanhã?"
_OUTRO_DIA = re.compile(r"^(?:que|qual) (dia|data|dia da semana) (?:e|eh|sera|vai ser|foi|era) (depois de amanha|amanha|ontem)$|"
                        r"^(depois de amanha|amanha|ontem) (?:e|sera|vai ser|foi|era) (?:que|qual) (dia|data|dia da semana)$")
_DESLOCA = {"amanha": (1, "Amanhã é"), "depois de amanha": (2, "Depois de amanhã é"), "ontem": (-1, "Ontem foi")}
_HORA_EM = re.compile(r"^(?:(?:me )?(?:diz|fala) |voce sabe |sabe )?(?:que|q|quantas) ?horas? (?:sao|e|esta|ta)(?: agora)? "
                      r"(?:em|no|na|nos|nas|la em|la no|la na|la nos) (.+?)(?: agora)?(?: por favor)?$|"
                      r"^(?:qual (?:e )?)?(?:o )?(?:horario|fuso(?: horario)?) (?:de|do|da|dos|das|em|no|na)(?: agora)? (.+?)(?: agora)?$|"
                      r"^(?:qual (?:e )?)?a hora (?:em|no|na) (.+?)(?: agora)?$")
_NAO_E_LUGAR = re.compile(r"\b(funcionamento|verao|almoco|trabalho|atendimento|aula|pico|dormir|acordar|missa|jogo|voo|"
                          r"onibus|consulta|reuniao|remedio|novela|filme|show|abertura|loja|mercado|banco|farmacia)\b")
_AQUI = {"casa", "minha casa", "aqui", "ai", "la em casa"}


def _cidade_pedida(t: str) -> str | None:
    m = _HORA_EM.search(t)
    if not m:
        return None
    cidade = (m.group(1) or m.group(2) or m.group(3) or "").strip()
    if not cidade or _NAO_E_LUGAR.search(cidade):
        return None
    return cidade


# Cidades e países comuns -> fuso (IANA). O resto vai pelo geocoding.
FUSOS = {
    "brasilia": "America/Sao_Paulo", "sao paulo": "America/Sao_Paulo", "rio de janeiro": "America/Sao_Paulo",
    "rio": "America/Sao_Paulo", "belo horizonte": "America/Sao_Paulo", "curitiba": "America/Sao_Paulo",
    "porto alegre": "America/Sao_Paulo", "florianopolis": "America/Sao_Paulo", "salvador": "America/Bahia",
    "recife": "America/Recife", "fortaleza": "America/Fortaleza", "natal": "America/Fortaleza",
    "joao pessoa": "America/Fortaleza", "maceio": "America/Maceio", "aracaju": "America/Maceio",
    "teresina": "America/Fortaleza", "sao luis": "America/Fortaleza", "belem": "America/Belem",
    "macapa": "America/Belem", "palmas": "America/Araguaina", "goiania": "America/Sao_Paulo",
    "vitoria": "America/Sao_Paulo", "manaus": "America/Manaus", "boa vista": "America/Boa_Vista",
    "porto velho": "America/Porto_Velho", "rio branco": "America/Rio_Branco", "acre": "America/Rio_Branco",
    "cuiaba": "America/Cuiaba", "varzea grande": "America/Cuiaba", "campo grande": "America/Campo_Grande",
    "fernando de noronha": "America/Noronha", "noronha": "America/Noronha",
    "lisboa": "Europe/Lisbon", "portugal": "Europe/Lisbon", "porto": "Europe/Lisbon", "londres": "Europe/London",
    "inglaterra": "Europe/London", "dublin": "Europe/Dublin", "paris": "Europe/Paris", "franca": "Europe/Paris",
    "madri": "Europe/Madrid", "madrid": "Europe/Madrid", "barcelona": "Europe/Madrid", "espanha": "Europe/Madrid",
    "roma": "Europe/Rome", "milao": "Europe/Rome", "italia": "Europe/Rome", "berlim": "Europe/Berlin",
    "alemanha": "Europe/Berlin", "amsterda": "Europe/Amsterdam", "holanda": "Europe/Amsterdam",
    "bruxelas": "Europe/Brussels", "zurique": "Europe/Zurich", "suica": "Europe/Zurich", "viena": "Europe/Vienna",
    "moscou": "Europe/Moscow", "russia": "Europe/Moscow", "atenas": "Europe/Athens", "istambul": "Europe/Istanbul",
    "turquia": "Europe/Istanbul", "nova york": "America/New_York", "nova iorque": "America/New_York",
    "new york": "America/New_York", "miami": "America/New_York", "orlando": "America/New_York",
    "washington": "America/New_York", "boston": "America/New_York", "chicago": "America/Chicago",
    "los angeles": "America/Los_Angeles", "san francisco": "America/Los_Angeles", "las vegas": "America/Los_Angeles",
    "toronto": "America/Toronto", "vancouver": "America/Vancouver", "cidade do mexico": "America/Mexico_City",
    "mexico": "America/Mexico_City", "buenos aires": "America/Argentina/Buenos_Aires",
    "argentina": "America/Argentina/Buenos_Aires", "santiago": "America/Santiago", "chile": "America/Santiago",
    "montevideu": "America/Montevideo", "uruguai": "America/Montevideo", "assuncao": "America/Asuncion",
    "paraguai": "America/Asuncion", "lima": "America/Lima", "peru": "America/Lima", "bogota": "America/Bogota",
    "colombia": "America/Bogota", "la paz": "America/La_Paz", "bolivia": "America/La_Paz",
    "caracas": "America/Caracas", "havana": "America/Havana", "toquio": "Asia/Tokyo", "japao": "Asia/Tokyo",
    "pequim": "Asia/Shanghai", "xangai": "Asia/Shanghai", "china": "Asia/Shanghai", "hong kong": "Asia/Hong_Kong",
    "seul": "Asia/Seoul", "coreia": "Asia/Seoul", "coreia do sul": "Asia/Seoul", "singapura": "Asia/Singapore",
    "bangkok": "Asia/Bangkok", "tailandia": "Asia/Bangkok", "dubai": "Asia/Dubai", "india": "Asia/Kolkata",
    "nova delhi": "Asia/Kolkata", "mumbai": "Asia/Kolkata", "jerusalem": "Asia/Jerusalem", "israel": "Asia/Jerusalem",
    "tel aviv": "Asia/Jerusalem", "sydney": "Australia/Sydney", "australia": "Australia/Sydney",
    "melbourne": "Australia/Melbourne", "auckland": "Pacific/Auckland", "nova zelandia": "Pacific/Auckland",
    "cairo": "Africa/Cairo", "egito": "Africa/Cairo", "joanesburgo": "Africa/Johannesburg",
    "africa do sul": "Africa/Johannesburg", "luanda": "Africa/Luanda", "angola": "Africa/Luanda",
    "maputo": "Africa/Maputo", "mocambique": "Africa/Maputo", "lagos": "Africa/Lagos", "nigeria": "Africa/Lagos",
    "honolulu": "Pacific/Honolulu", "havai": "Pacific/Honolulu", "estados unidos": "America/New_York",
    "eua": "America/New_York", "canada": "America/Toronto",
}
_NOME_BONITO = {"sao paulo": "São Paulo", "toquio": "Tóquio", "nova york": "Nova York", "nova iorque": "Nova York",
                "brasilia": "Brasília", "cuiaba": "Cuiabá", "belem": "Belém", "macapa": "Macapá", "goiania": "Goiânia",
                "vitoria": "Vitória", "maceio": "Maceió", "joao pessoa": "João Pessoa", "sao luis": "São Luís",
                "florianopolis": "Florianópolis", "franca": "França", "madri": "Madri", "milao": "Milão",
                "italia": "Itália", "suica": "Suíça", "russia": "Rússia", "amsterda": "Amsterdã",
                "cidade do mexico": "Cidade do México", "mexico": "México", "montevideu": "Montevidéu",
                "assuncao": "Assunção", "bogota": "Bogotá", "colombia": "Colômbia", "bolivia": "Bolívia",
                "japao": "Japão", "india": "Índia", "australia": "Austrália", "nova zelandia": "Nova Zelândia",
                "africa do sul": "África do Sul", "mocambique": "Moçambique", "nigeria": "Nigéria", "havai": "Havaí",
                "tailandia": "Tailândia", "coreia": "Coreia", "coreia do sul": "Coreia do Sul", "eua": "Estados Unidos",
                "canada": "Canadá", "seul": "Seul", "pequim": "Pequim", "xangai": "Xangai"}


_PAIS_NO = {"japao", "mexico", "canada", "peru", "chile", "paraguai", "uruguai", "egito", "havai"}
_PAIS_NA = {"franca", "italia", "espanha", "alemanha", "holanda", "suica", "russia", "turquia", "argentina", "colombia",
            "bolivia", "china", "coreia", "coreia do sul", "tailandia", "india", "australia", "nova zelandia",
            "africa do sul", "inglaterra", "nigeria"}


async def _fuso_da_cidade(nome: str) -> tuple[str, str] | None:
    """(fuso IANA, "em Tóquio" / "no Japão") de uma cidade ou país, ou None."""
    n = re.sub(r"^(o|a|os|as) ", "", nome).strip()
    if n in FUSOS:
        bonito = _NOME_BONITO.get(n, " ".join(w.capitalize() if len(w) > 2 else w for w in n.split()))
        prep = "no" if n in _PAIS_NO else "na" if n in _PAIS_NA else "nos" if n in ("estados unidos", "eua") else "em"
        return FUSOS[n], f"{prep} {bonito}"
    try:
        from .clima import achar_cidade
        lugar = await achar_cidade(n)
    except Exception:
        log.warning("hora: geocoding falhou", exc_info=True)
        return None
    if lugar and lugar.get("timezone"):
        return lugar["timezone"], f"em {lugar.get('name') or n}"
    return None


def frase_hora_em(fuso: str, onde: str, aqui: datetime | None = None) -> str:
    aqui = aqui or now()
    la = aqui.astimezone(ZoneInfo(fuso))
    hora = "meia-noite" if (la.hour, la.minute) == (0, 0) else "meio-dia" if (la.hour, la.minute) == (12, 0) \
        else f"{la.hour}:{la.minute:02d}"
    verbo = "é" if la.hour in (0, 1) or hora in ("meia-noite", "meio-dia") else "são"
    partes = [f"{onde[:1].upper() + onde[1:]} {verbo} {hora}"]
    dif_dias = (la.date() - aqui.date()).days
    if dif_dias == 1:
        partes.append(f"já de {_DIAS[la.weekday()]}")
    elif dif_dias == -1:
        partes.append(f"ainda de {_DIAS[la.weekday()]}")
    off = (la.utcoffset() - aqui.utcoffset()).total_seconds() / 3600
    if off:
        h = abs(off)
        qtd = f"{int(h)}" if h == int(h) else f"{h:.1f}".replace(".", ",")
        partes.append(f"{qtd} hora{'s' if h >= 2 else ''} {'a mais' if off > 0 else 'a menos'} que aqui")
    else:
        partes.append("o mesmo horário daqui")
    return ", ".join(partes) + "."


_DIAS = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]


def frase_hora(dt=None) -> str:
    dt = dt or now()
    if dt.hour == 0 and dt.minute == 0:
        return "É meia-noite."
    if dt.hour == 12 and dt.minute == 0:
        return "É meio-dia."
    if dt.minute == 0:
        return "É uma hora." if dt.hour == 1 else f"São {dt.hour} horas."
    if dt.hour == 0:
        return f"Agora é meia-noite e {dt.minute}."
    return f"Agora é {hora_falada(dt)}." if dt.hour == 1 else f"Agora são {hora_falada(dt)}."


class Hora(Skill):
    id = "hora"
    nome = "Hora e data"
    descricao = "Diz a hora, a data e o dia da semana pelo relógio daqui, sem internet. E a hora em outras cidades."
    exemplos = ["Kora, que horas são?", "Kora, que dia é hoje?", "Kora, que dia da semana é hoje?",
                "Kora, que horas são em Tóquio?", "Kora, qual o horário de Lisboa?"]
    ordem = 70

    def reconhece(self, ctx: Ctx) -> bool:
        return bool(_HORA.search(ctx.t) or _DATA.search(ctx.t) or _SEMANA.search(ctx.t) or _OUTRO_DIA.search(ctx.t)
                    or _cidade_pedida(ctx.t))

    async def responder(self, ctx: Ctx) -> Resposta | None:
        t = ctx.t
        cidade = _cidade_pedida(t)
        if cidade in _AQUI:
            return Resposta(frase_hora())
        if cidade:
            lugar = await _fuso_da_cidade(cidade)
            if lugar:
                return Resposta(frase_hora_em(*lugar))
            return None   # cidade que não achei: segue para a pesquisa
        if _HORA.search(t):
            return Resposta(frase_hora())
        if _DATA.search(t):
            return Resposta(f"Hoje é {data_extenso()}.")
        if _SEMANA.search(t):
            return Resposta(f"Hoje é {data_extenso().split(',')[0]}.")
        m = _OUTRO_DIA.search(t)
        if m:
            qual, quando = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
            delta, comeco = _DESLOCA[quando]
            texto = data_extenso(now() + timedelta(days=delta))
            return Resposta(f"{comeco} {texto.split(',')[0] if qual == 'dia da semana' else texto}.")
        return None

    def status(self):
        return {"pronta": True, "texto": "funciona sem internet"}


SKILL = Hora()
