"""Modo conversa: depois de responder, a caixinha fica ouvindo alguns segundos, com o anel aceso,
e aceita a próxima frase sem precisar dizer "Kora". Roda na caixinha (static/device/firmware.js);
aqui ficam só o liga/desliga e o ajuste, que a caixinha lê em /api/health."""
from __future__ import annotations

from . import Ajuste, Skill


class Conversa(Skill):
    id = "conversa"
    nome = "Modo conversa"
    descricao = ("Depois de responder, ela fica ouvindo uns segundos (anel aceso) e você continua sem "
                 "dizer “Kora”. Silêncio e barulho são ignorados.")
    exemplos = ["Kora, vai chover hoje?  …  E amanhã?", "Kora, timer de 10 minutos  …  quanto falta?"]
    ordem = 200
    no_roteador = False
    ajustes = [
        Ajuste("quando", "Ficar ouvindo", "opcoes", padrao="sempre",
               opcoes=[("sempre", "depois de toda resposta"), ("pergunta", "só quando ela perguntar algo")]),
        Ajuste("segundos", "Por quanto tempo", "opcoes", padrao="6",
               opcoes=[("4", "4 segundos"), ("6", "6 segundos"), ("8", "8 segundos")]),
    ]

    def status(self):
        q = self.ajuste("quando")
        return {"pronta": True, "texto": f"ouvindo {self.ajuste('segundos')} s "
                                         f"{'depois de toda resposta' if q == 'sempre' else 'quando ela pergunta'}"}

    def para_caixinha(self) -> dict:
        return {"ativa": self.ativa(), "quando": self.ajuste("quando"), "segundos": int(self.ajuste("segundos") or 6)}


SKILL = Conversa()
