"""Rotina de bom dia: "Kora, bom dia" -> hora, clima de hoje e os compromissos que faltam hoje
(Google Agenda). Sem a agenda conectada, fala só a hora e o clima. Se o clima falhar, pula."""
from __future__ import annotations

import asyncio
import re

from . import Ajuste, Ctx, Resposta, Skill, get

_GATILHO = re.compile(r"^(?:(?:ei|oi|ola) )?(?:kora |cora )?(bom dia|bon dia|bom diaa+|rotina da manha|rotina de bom dia|"
                      r"como (ta|esta|vai ser) (o )?meu dia|resumo do (meu )?dia|meu dia)(?: kora| cora)?(?: tudo bem| tudo bom)?$")


class BomDia(Skill):
    id = "bomdia"
    nome = "Rotina bom dia"
    descricao = "Diga \"bom dia\" e ela fala a hora, o clima de hoje e seus compromissos do dia."
    exemplos = ["Kora, bom dia", "Kora, como tá meu dia?"]
    ordem = 60
    ajustes = [
        Ajuste("clima", "Falar o clima", tipo="opcoes", padrao="sim", opcoes=[("sim", "Sim"), ("nao", "Não")]),
        Ajuste("agenda", "Falar os compromissos (Google Agenda)", tipo="opcoes", padrao="sim",
               opcoes=[("sim", "Sim"), ("nao", "Não")]),
    ]

    def reconhece(self, ctx: Ctx) -> bool:
        return bool(_GATILHO.match(ctx.t))

    async def responder(self, ctx: Ctx) -> Resposta | None:
        if not self.reconhece(ctx):
            return None
        from .hora import frase_hora
        from ..text import now
        abre = "Bom dia!" if now().hour < 12 else "Oi!"
        partes = [abre, frase_hora()]

        async def clima() -> str:
            c = get("clima")
            if self.ajuste("clima") != "sim" or not c or not c.ativa():
                return ""
            from .clima import resumo_de_hoje
            return await resumo_de_hoje()

        async def agenda() -> str:
            a = get("agenda")
            if self.ajuste("agenda") != "sim" or not a:
                return ""
            evs = await a.hoje()
            if evs is None:
                return ""
            from .agenda import frase_do_dia
            return frase_do_dia(evs).replace("Hoje você tem", "Hoje ainda tem") if evs else \
                "Você não tem mais nenhum compromisso hoje."

        c, a = await asyncio.gather(clima(), agenda())
        partes += [p for p in (c, a) if p]
        return Resposta(" ".join(partes))

    def status(self):
        a = get("agenda")
        if a and a.ativa() and a.pronta():
            return {"pronta": True, "texto": "hora, clima e compromissos"}
        return {"pronta": True, "texto": "hora e clima (conecte a Google Agenda para os compromissos)"}


SKILL = BomDia()
