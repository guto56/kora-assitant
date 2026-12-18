"""Computador: liga e desliga a conexão da Kora com o app do Mac (pasta mac/, kora/computador.py).

"Kora, conecta no meu computador", "acessa meu computador" e parecidas ligam a sessão: o ícone da Kora
acende na barra de cima do Mac e aparece a ilha "Kora conectada". "Kora, desconecta" desliga.
"Conecta no meu computador e liga o modo conversa" faz as duas coisas.

Por enquanto o app só mostra que está conectado: ainda não executa nada no computador.
"""
from __future__ import annotations

import re

from .. import computador
from . import Ctx, Resposta, Skill, ativa as skill_ativa, get as skill_get
from .conversa import SEGUNDOS as CONVERSA_SEGUNDOS, ligada_agora as conversa_ligada

_PC = r"(?:computador|pc|mac|macbook|notebook|note|maquina)"
_CONECTA = re.compile(
    r"^(?:(?:pode|consegue|quero que voce|voce pode|da pra|preciso que voce) )?(?:se )?"
    r"(?:conecta|conectar|conecte|acessa|acessar|acesse|entra|entrar|entre|controla|controlar|controle|"
    r"assume|assumir|assuma)(?: se)?"
    r"(?: (?:no|ao|o|na|a|em|com o|com a|pelo|ate o|la no))? (?:meu |minha |o |esse |este )?" + _PC +
    r"(?: (?:agora|por favor|pra mim))*$")
_CONVERSA = re.compile(
    r"^(?:ja |tambem )?(?:liga|ligar|ativa|ativar|entra|entrar|inicia|iniciar|coloca|poe|bota|abre|abrir)"
    r"(?: o| no| em)? modo (?:de )?(?:conversa|livre)(?: livre)?"
    r"(?: (?:de|por) (?:3|tres) minutos)?(?: (?:tambem|agora|por favor))*$")
_DESCONECTA = re.compile(
    r"^(?:(?:pode |ja pode )?(?:desconecta|desconectar|desconecte)(?: se)?"
    r"(?:(?: d?o| d?a| de| do seu| do meu)? (?:meu |minha |o )?" + _PC + r")?"
    r"|(?:pode )?(?:sai|sair|saia|larga|solta|para de acessar|para de controlar)(?: d?o| de)? (?:meu |minha |o )?" + _PC +
    r"|(?:encerra|encerrar|termina|terminar|corta|cortar)(?: a)? conexao(?: com o (?:meu )?" + _PC + r")?"
    r")(?: (?:agora|por favor))*$")
_STATUS = re.compile(
    r"^(?:o )?(?:meu )?" + _PC + r" (?:esta|ta) conectado$"
    r"|^(?:voce )?(?:esta|ta) conectada (?:no|ao|com o|com) (?:meu )?" + _PC + r"$"
    r"|^(?:voce )?(?:esta|ta) (?:vendo|enxergando|acessando) (?:o )?(?:meu )?" + _PC + r"$")

SEM_PAREAR = ("Ainda não tem computador pareado. Abra o app Kora no Mac e digite o código dele "
              "nos Ajustes da Kora.")
APP_FECHADO = "O app Kora não está aberto no computador. Abra ele e me peça de novo."
JA_CONECTADA = "Já estou conectada no seu computador."
CONECTOU = "Conectei no seu computador."
DESCONECTOU = "Desconectei do computador."
NAO_CONECTADA = "Não estou conectada no computador."


def _limpo(ctx: Ctx) -> str:
    return re.sub(r"^(?:ei |oi |ok )?(?:kora|cora) (?:e )?", "", ctx.t).strip(" .,!?")


def _partes(t: str) -> tuple[bool, bool]:
    """(pede para conectar, pede o modo conversa junto)."""
    if _CONECTA.match(t):
        return True, False
    m = re.match(r"^(.+?) e (.+)$", t)
    if m and _CONECTA.match(m.group(1)) and _CONVERSA.match(m.group(2)):
        return True, True
    return False, False


class Computador(Skill):
    id = "computador"
    nome = "Computador (Mac)"
    descricao = ("Conecta a Kora no app dela no seu Mac: o ícone acende na barra de cima e aparece "
                 "“Kora conectada”. Pareie uma vez digitando o código do app nos Ajustes da caixinha. "
                 "Por enquanto ela só mostra que está conectada, ainda não mexe no computador.")
    exemplos = ["Kora, conecta no meu computador", "Kora, acessa meu computador",
                "Kora, conecta no meu computador e liga o modo conversa", "Kora, desconecta",
                "Kora, você está conectada no computador?"]
    ordem = 4                  # antes do modo conversa: "conecta ... e liga o modo conversa" é daqui

    def reconhece(self, ctx: Ctx) -> bool:
        t = _limpo(ctx)
        return _partes(t)[0] or bool(_DESCONECTA.match(t) or _STATUS.match(t))

    async def responder(self, ctx: Ctx) -> Resposta | None:
        t = _limpo(ctx)
        hub = computador.hub
        if _STATUS.match(t):
            if hub.sessao:
                return Resposta(f"Sim, estou conectada no {hub.nome_online() or 'seu computador'}.")
            if hub.online():
                return Resposta("O app está aberto, mas não estou conectada. É só pedir “conecta no meu computador”.")
            return Resposta(NAO_CONECTADA if hub.pareados() else SEM_PAREAR)
        if _DESCONECTA.match(t):
            if not hub.sessao:
                return Resposta(NAO_CONECTADA)
            await hub.definir_sessao(False, "voz")
            return Resposta(DESCONECTOU)
        conecta, com_conversa = _partes(t)
        if not conecta:
            return None
        if not hub.pareados():
            return Resposta(SEM_PAREAR)
        if not hub.online():
            return Resposta(APP_FECHADO)
        ja = hub.sessao
        if not ja:
            await hub.definir_sessao(True, "voz")
        fala = JA_CONECTADA if ja else CONECTOU
        if not com_conversa:
            return Resposta(fala)
        conversa = skill_get("conversa")
        if not skill_ativa("conversa"):
            return Resposta(f"{fala} O {conversa.nome if conversa else 'modo conversa'} está desligado no menu Skills.")
        if conversa_ligada(ctx):
            return Resposta(f"{fala} O modo conversa já está ligado.")
        return Resposta(f"{fala[:-1]} e liguei o modo conversa. Pode falar à vontade.",
                        acoes=[{"tipo": "conversa", "ligar": True, "segundos": CONVERSA_SEGUNDOS}])

    def status(self):
        hub = computador.hub
        if not hub.pareados():
            return {"pronta": False, "texto": "nenhum Mac pareado: abra o app Kora e digite o código nos Ajustes da caixinha"}
        if hub.sessao:
            return {"pronta": True, "texto": f"conectada no {hub.nome_online()}"}
        if hub.online():
            return {"pronta": True, "texto": f"app aberto no {hub.nome_online()}"}
        return {"pronta": True, "texto": "Mac pareado, app fechado agora"}


SKILL = Computador()
