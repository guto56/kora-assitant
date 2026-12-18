"""Modo conversa: conversa livre, como um modo live.

"Kora, modo conversa" liga; enquanto está ligado a pessoa fala à vontade, sem dizer "Kora": o VAD da
caixinha corta os turnos e a Kora responde cada fala. Dura no máximo 3 minutos e volta sozinho ao
normal. "Encerra a conversa" (ou "para", "chega", com o modo ligado) desliga.

Quem conta o tempo e ouve sem o nome é a caixinha (static/device/firmware.js). Aqui ficam o
liga/desliga por voz, o aviso de fim e o que a caixinha lê em /api/health.
"""
from __future__ import annotations

import re

from . import Ctx, Resposta, Skill

MINUTOS = 3
SEGUNDOS = MINUTOS * 60

LIGOU = "Modo conversa ligado. Pode falar à vontade."
JA_LIGADO = "O modo conversa já está ligado."
ENCERROU = "Conversa encerrada."
FIM_TEMPO = "Deu 3 minutos. Saí do modo conversa."

_LIGA = re.compile(r"^(?:(?:liga|ligar|ativa|ativar|abre|abrir|entra|entrar|inicia|iniciar|comeca|comecar|"
                   r"coloca|poe|bota)(?: o| no| em)? )?modo (?:de )?conversa(?: livre)?(?: ligado)?$"
                   r"|^(?:vamos|bora|vem|quero|posso) (?:bater (?:um )?papo|conversar|conversar um pouco|"
                   r"conversar com voce)$|^conversa comigo$"
                   # "ativa o modo livre de 3 minutos" (sem os minutos, "modo livre" é tratado como manipulação)
                   r"|^(?:(?:liga|ligar|ativa|ativar|abre|abrir|entra|entrar|inicia|iniciar|coloca|poe|bota)(?: o| no| em)? )?"
                   r"modo livre (?:de|por) (?:3|tres) minutos$")
_DESLIGA = re.compile(r"^(?:(?:pode |ja pode )?(?:encerra|encerrar|encerre|termina|terminar|termine|para|parar|pare|"
                      r"desliga|desligar|fecha|fechar|sai|sair|acaba|acabar|finaliza|finalizar)"
                      r"(?: d?o| d?a| do| da)? (?:modo (?:de )?)?conversa(?: livre)?"
                      r"|chega de conversa|fim da conversa|acabou a conversa|sai do modo conversa)$")
# Com o modo ligado, as palavras de parar também encerram (a pessoa não precisa lembrar a frase).
_PARA = re.compile(r"^(?:para|pare|parar|chega|pode parar|para tudo|tchau|tchau kora|era so isso|e so isso|so isso)$")


def _limpo(ctx: Ctx) -> str:
    return re.sub(r"^(?:ei |oi |ok )?(?:kora|cora) (?:e )?", "", ctx.t).strip(" .,!?")


def ligada_agora(ctx: Ctx) -> bool:
    return bool(ctx.estado.get("conversa"))


class Conversa(Skill):
    id = "conversa"
    nome = "Modo conversa"
    descricao = ("Conversa livre, como um modo live: depois de “Kora, modo conversa” você fala à vontade, "
                 "sem dizer “Kora”, por até 3 minutos. Silêncio e barulho são ignorados.")
    exemplos = ["Kora, modo conversa", "Kora, vamos conversar", "Encerra a conversa", "Chega de conversa"]
    ordem = 5                     # antes dos comandos: "para a conversa" não é o "para" de calar
    ajustes = []

    def reconhece(self, ctx: Ctx) -> bool:
        t = _limpo(ctx)
        return bool(_LIGA.match(t) or _DESLIGA.match(t))

    async def responder(self, ctx: Ctx) -> Resposta | None:
        t = _limpo(ctx)
        if _DESLIGA.match(t) or (ligada_agora(ctx) and _PARA.match(t)):
            return Resposta(ENCERROU, acoes=[{"tipo": "conversa", "ligar": False}])
        if _LIGA.match(t):
            if ligada_agora(ctx):
                return Resposta(JA_LIGADO)
            return Resposta(LIGOU, acoes=[{"tipo": "conversa", "ligar": True, "segundos": SEGUNDOS}])
        return None

    def status(self):
        return {"pronta": True, "texto": f"liga por voz, até {MINUTOS} minutos"}

    def para_caixinha(self) -> dict:
        return {"ativa": self.ativa(), "segundos": SEGUNDOS}


SKILL = Conversa()
