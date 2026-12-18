"""Hora e data, respondidas aqui mesmo com o relógio de KORA_TZ. Zero custo, zero espera."""
from __future__ import annotations

import re

from ..text import data_extenso, hora_falada, now
from . import Ctx, Resposta, Skill

_HORA = re.compile(r"(^|\b(sabe|me diz|me fala|diz|fala|voce sabe|kora|cora) )(que|q) ?horas?( (sao|e))?( agora)?( por favor)?$"
                   r"|^(me )?(diz|fala) (as|a) horas?( por favor)?$|^horas?$|^(que|qual) (e )?a hora( agora)?$")
_DATA = re.compile(r"^(que|qual) (dia|data) (e|eh) hoje$|^(qual )?(a )?data de hoje$|^hoje e (que|qual) dia$|^que dia (e )?hoje$")
_SEMANA = re.compile(r"^(que|qual) dia da semana (e )?hoje$")


def frase_hora() -> str:
    dt = now()
    if dt.hour == 0 and dt.minute == 0:
        return "É meia-noite."
    if dt.minute == 0:
        return "É uma hora." if dt.hour == 1 else f"São {dt.hour} horas."
    return f"Agora é {hora_falada(dt)}." if dt.hour in (0, 1) else f"Agora são {hora_falada(dt)}."


class Hora(Skill):
    id = "hora"
    nome = "Hora e data"
    descricao = "Diz a hora, a data e o dia da semana pelo relógio daqui, sem internet."
    exemplos = ["Kora, que horas são?", "Kora, que dia é hoje?", "Kora, que dia da semana é hoje?"]
    ordem = 70

    def reconhece(self, ctx: Ctx) -> bool:
        return bool(_HORA.search(ctx.t) or _DATA.search(ctx.t) or _SEMANA.search(ctx.t))

    async def responder(self, ctx: Ctx) -> Resposta | None:
        t = ctx.t
        if _HORA.search(t):
            return Resposta(frase_hora())
        if _DATA.search(t):
            return Resposta(f"Hoje é {data_extenso()}.")
        if _SEMANA.search(t):
            return Resposta(f"Hoje é {data_extenso().split(',')[0]}.")
        return None

    def status(self):
        return {"pronta": True, "texto": "funciona sem internet"}


SKILL = Hora()
